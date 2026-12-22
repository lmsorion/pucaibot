"""按采样时序识别CPU突变，不把进程排名当作异常。作者：连茂森（AI）。

只依赖标准库，逐行读取日志。所有百分数差均为百分点；top进程100%通常约一核，
不是整机100%。只在核数有证据时换算整机占比。未出现在top列表不等于0。
"""
from __future__ import annotations

from collections import Counter, deque
from datetime import datetime, timedelta
import heapq
import json
import math
from pathlib import Path
import re
import statistics

_DATE = re.compile(r'^(?:\[[^\]\r\n]{1,100}\])?\[?(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})(?=$|[^0-9])')
_TOP = re.compile(r'^top\s+-\s+(\d{2}:\d{2}:\d{2})\b')
_CPU = re.compile(r'([0-9]+(?:[.,][0-9]+)?)\s+(us|sy|ni|id|wa|hi|si|st)\b')
_CORE = re.compile(r'\((\d+)\s+CPUs?\)', re.I)
_TAIL_DATE = re.compile(r'(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2}:\d{2})\s*$')
_BASELINE_SAMPLES = 12
_MIN_BASELINE = 3
_MAX_GAP = 60.0
_MAX_PROCESS_TRACKED = 20000


def _stamp(value):
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    if value is None or value == '':
        return None
    return datetime.strptime(str(value).replace('T', ' ')[:19], '%Y-%m-%d %H:%M:%S')


def _text(stamp):
    return stamp.strftime('%Y-%m-%d %H:%M:%S') if stamp else None


def _number(value):
    try:
        result = float(str(value).replace(',', '.'))
        return result if math.isfinite(result) else None
    except (ValueError, TypeError):
        return None


def _rounded(value):
    return round(value, 3) if isinstance(value, (int, float)) else value


def _executable(command):
    # 仅保留可执行文件/内核线程名称，不泄露完整参数或日志payload。
    first = str(command or '').strip().split(' ', 1)[0][:180]
    return ''.join(char for char in first if ord(char) >= 32)


def _source(directory, name):
    if not isinstance(name, str) or not name or Path(name).name != name:
        raise ValueError('Manifest log path must be a direct child of the input directory')
    path = directory / name
    if path.is_symlink() or path.resolve().parent != directory or not path.is_file():
        raise ValueError('Manifest log path is unavailable or outside the input directory')
    return path


def _discover(directory, cpu_count):
    path = directory / 'manifest.json'
    if path.is_file():
        metadata = json.loads(path.read_text(encoding='utf-8-sig'))
        if not isinstance(metadata, list):
            raise ValueError('manifest.json must contain a file list')
    else:
        metadata = [{'file': item.name, 'name': item.name} for item in sorted(directory.glob('*.log'))]
    top, vmstat, counts, errors = [], [], [], []
    for item in metadata:
        if not isinstance(item, dict):
            continue
        try:
            source = _source(directory, item.get('file'))
            lines = []
            with source.open(encoding='utf-8-sig', errors='replace') as handle:
                for _, line in zip(range(160), handle):
                    lines.append(line.rstrip('\r\n'))
            for line in lines:
                match = _CORE.search(line)
                if match:
                    counts.append(int(match[1]))
            name = str(item.get('name') or item['file'])
            lower = name.lower()
            row = {'path': source, 'file': item['file'], 'name': name}
            if any(_TOP.match(line) for line in lines):
                row['priority'] = 2 if any(token in lower for token in ('bymen', 'bymem', 'sort_mem')) else 0 if 'top40process_' in lower else 1
                top.append(row)
            elif 'vmstat' in lower or any(_TAIL_DATE.search(line) and len(line.split()) >= 19 for line in lines):
                vmstat.append(row)
        except (OSError, ValueError, TypeError) as exc:
            errors.append({'file': item.get('file'), 'error': str(exc)[:200]})
    detected = set(counts)
    if cpu_count is not None and (isinstance(cpu_count, bool) or not isinstance(cpu_count, int) or cpu_count < 1):
        raise ValueError('cpu_count must be a positive integer or None')
    if cpu_count is None and len(detected) == 1:
        cpu_count = next(iter(detected))
    if len(detected) > 1:
        errors.append({'error': '日志中的CPU核数不一致；未提供cpu_count时不换算整机进程占比'})
    return top, vmstat, cpu_count, errors


def _iter_top(source, start_at, end_at):
    outer, current, header = None, None, None
    lower = start_at - timedelta(seconds=180) if start_at else None
    upper = end_at + timedelta(seconds=120) if end_at else None
    def valid(sample):
        return sample is not None and sample.get('metrics') and sample.get('at') and (lower is None or sample['at'] >= lower) and (upper is None or sample['at'] <= upper)
    with source['path'].open(encoding='utf-8-sig', errors='replace') as handle:
        for line_number, raw in enumerate(handle, 1):
            line = raw.rstrip('\r\n')
            date = _DATE.match(line)
            if date:
                if valid(current):
                    yield current
                try:
                    outer = _stamp(date[1] + ' ' + date[2])
                except ValueError:
                    outer = None
                current, header = None, None
                continue
            clock = _TOP.match(line)
            if clock:
                if valid(current):
                    yield current
                header = None
                if outer is None:
                    current = None
                    continue
                try:
                    at = datetime.combine(outer.date(), datetime.strptime(clock[1], '%H:%M:%S').time())
                    if at - outer > timedelta(hours=12):
                        at -= timedelta(days=1)
                    elif outer - at > timedelta(hours=12):
                        at += timedelta(days=1)
                except ValueError:
                    current = None
                    continue
                # 异常时钟不与外层时间混算，仍保留外层采样标记并说明。
                actual_valid = abs((at - outer).total_seconds()) <= 120
                load = re.search(r'load average:\s*([0-9.,]+),?\s+([0-9.,]+),?\s+([0-9.,]+)', line)
                current = {'at': at, 'outer_at': outer, 'clock_consistent': actual_valid, 'file': source['file'], 'source': source['name'],
                           'top_line': line_number, 'priority': source['priority'], 'metrics': {}, 'processes': [],
                           'load': [_number(load[i].rstrip(',')) for i in (1, 2, 3)] if load else None}
                continue
            if current is None:
                continue
            if line.lstrip().startswith(('%Cpu(s)', 'Cpu(s)')):
                values = {key: _number(value) for value, key in _CPU.findall(line)}
                if 'id' in values and all(value is not None and 0 <= value <= 100 for value in values.values()):
                    current['metrics'] = values
                    current['cpu_line'] = line_number
                    current['cpu_raw'] = line[:260]
                continue
            fields = line.split()
            if fields and fields[0] == 'PID' and '%CPU' in fields and 'COMMAND' in fields:
                header = {key: index for index, key in enumerate(fields)}
                continue
            if header is None or not fields or not fields[0].isdigit():
                continue
            try:
                tokens = line.split(None, header['COMMAND'])
                value = _number(tokens[header['%CPU']])
                if value is None or value < 0:
                    continue
                current['processes'].append({'pid': int(tokens[header['PID']]), 'cpu': value, 'command': _executable(tokens[header['COMMAND']]),
                                             'file': source['file'], 'line': line_number})
            except (IndexError, KeyError, ValueError):
                continue
    if valid(current):
        yield current


def _top_samples(sources, start_at, end_at):
    # 合并顺序流，重叠时间优先CPU排序日志；内存排序日志不会重复计算整机样本。
    streams = [_iter_top(source, start_at, end_at) for source in sources]
    merged = heapq.merge(*streams, key=lambda sample: sample['at'])
    pending = None
    for sample in merged:
        if pending is not None and sample['at'] == pending['at']:
            if sample['priority'] < pending['priority']:
                pending = sample
            continue
        if pending is not None:
            yield pending
        pending = sample
    if pending is not None:
        yield pending


def _sample(sample):
    return {'time': _text(sample['at']), 'outer_time': _text(sample.get('outer_at')),
            'idle_pct': sample['metrics'].get('id'), 'user_pct': sample['metrics'].get('us'),
            'system_pct': sample['metrics'].get('sy'), 'iowait_pct': sample['metrics'].get('wa'),
            'load_average': sample.get('load'), 'evidence': sample['file'] + ':' + str(sample['cpu_line'])}


def _weighted(histogram, quantile):
    count = sum(histogram.values())
    if not count:
        return None
    index = (count - 1) * quantile
    lower, upper = math.floor(index), math.ceil(index)
    offset, values = 0, {}
    for value, frequency in sorted(histogram.items()):
        for position in (lower, upper):
            if position not in values and offset <= position < offset + frequency:
                values[position] = value
        offset += frequency
    return _rounded(values[lower] * (upper-index) + values[upper] * (index-lower)) if lower != upper else values[lower]


def _ranked(records, limit):
    return sorted(sorted(records, key=lambda record: record['score'], reverse=True)[:limit], key=lambda record: record['time'])


def _diverse_spikes(records, limit):
    """先保留不同命令的可比PID突增，再保留重复尖峰；不让新PID洪峰垄断摘要。"""
    groups = {}
    rank = lambda item: (item.get('classification') == 'observed_cpu_jump', item.get('score', 0))
    for record in records:
        groups.setdefault(record['command'], []).append(record)
    ordered = [sorted(group, key=rank, reverse=True) for group in groups.values()]
    ordered.sort(key=lambda group: rank(group[0]), reverse=True)
    chosen = [group[0] for group in ordered[:limit]]
    if len(chosen) < limit:
        # 每命令最多两条，重复次数另见repeated_spike_commands，不冒充独立突变种类。
        remaining = sorted((group[1] for group in ordered if len(group) > 1), key=rank, reverse=True)
        chosen.extend(remaining[:limit-len(chosen)])
    return sorted(chosen, key=lambda item: item['time'])


def _compact_summary(result, target=20000):
    """先压重复上下文再缩数量，摘要预算不能把已知突增进程全部挤掉。"""
    result['summary_limited'] = False
    size = lambda: len(json.dumps(result, ensure_ascii=False))
    if size() <= target:
        return
    result['summary_limited'] = True
    result['summary_compaction'] = '重复CPU原文/附近样本被压缩；突增命令优先保留可比PID且每命令最多两条'
    sample_keys = ('time', 'idle_pct', 'user_pct', 'system_pct', 'iowait_pct', 'evidence')
    vm_keys = ('time', 'idle_pct', 'context_switches_per_sec', 'r', 'b', 'evidence')
    process_keys = ('time', 'pid', 'command', 'cpu_pct', 'equivalent_cores', 'machine_cpu_pct',
                    'previous_time', 'previous_cpu_pct', 'previous_delta_pp', 'baseline_median_cpu_pct',
                    'baseline_samples', 'baseline_delta_pp', 'classification', 'evidence', 'previous_evidence', 'score')
    for event in result['idle_drop_events']:
        event.pop('raw_cpu_before', None)
        event.pop('raw_cpu_current', None)
        event['preceding_samples'] = [{key: item.get(key) for key in sample_keys} for item in event.get('preceding_samples', [])[-1:]]
        event['following_samples'] = [{key: item.get(key) for key in sample_keys} for item in event.get('following_samples', [])[:1]]
        event['process_spikes'] = [{key: item.get(key) for key in process_keys if item.get(key) is not None}
                                   for item in _diverse_spikes(event.get('process_spikes', []), 3)]
        if event.get('vmstat_nearby'):
            event['vmstat_nearby'] = {key: event['vmstat_nearby'].get(key) for key in vm_keys}
    for event in result['process_cpu_spikes']:
        host = event.pop('host_cpu', {})
        event['host_idle_pct'] = host.get('idle_pct')
        event['host_iowait_pct'] = host.get('iowait_pct')
        event['host_cpu_evidence'] = host.get('evidence')
        if event.get('vmstat_nearby'):
            event['vmstat_nearby'] = {key: event['vmstat_nearby'].get(key) for key in vm_keys}
    if size() <= target:
        return
    for event in result['idle_drop_events']:
        # before_time/before_idle/evidence已足够回查前一采样，避免重复preceding大对象。
        event.pop('preceding_samples', None)
        event['process_spikes'] = _diverse_spikes(event.get('process_spikes', []), 2)
    vm_events=result['vmstat']['idle_drop_events']
    if len(vm_events)>3:
        result['vmstat']['idle_drop_events']=_ranked(vm_events,3)
    result['process_observed_baselines']=result['process_observed_baselines'][:6]
    if size() <= target:
        return
    # 最后才缩时间线；CPU事件、不同命令的进程事件至少保留最多6条，不能按字节只剩一条。
    while size()>target:
        choices = [result['idle_drop_events'], result['process_cpu_spikes']]
        removable = [items for items in choices if len(items)>6]
        if removable:
            items=max(removable,key=lambda items:len(json.dumps(items,ensure_ascii=False)))
            if items is result['process_cpu_spikes']:
                reduced=_diverse_spikes(items,len(items)-1)
                items[:]=reduced
            else:
                items[:]=_ranked(items,len(items)-1)
            continue
        if len(result['process_observed_baselines'])>3:
            result['process_observed_baselines'].pop()
            continue
        for event in result['idle_drop_events']:
            event.pop('vmstat_nearby',None)
            event.pop('following_samples',None)
            event.pop('process_spikes',None)
        for event in result['process_cpu_spikes']:
            event.pop('vmstat_nearby',None)
        break


def _process_change(process, history, at, cpu_count):
    contiguous = [item for item in history if 0 < (at-item[0]).total_seconds() <= 120]
    previous = contiguous[-1] if contiguous else None
    if previous and (at-previous[0]).total_seconds() > _MAX_GAP:
        contiguous, previous = [], None
    values = [item[1] for item in contiguous][- _BASELINE_SAMPLES:]
    baseline = statistics.median(values) if len(values) >= _MIN_BASELINE else None
    previous_cpu = previous[1] if previous else None
    previous_delta = process['cpu'] - previous_cpu if previous_cpu is not None else None
    baseline_delta = process['cpu'] - baseline if baseline is not None else None
    differences = [value for value in (previous_delta, baseline_delta) if value is not None]
    change = max(differences) if differences else None
    reference = baseline if baseline is not None else previous_cpu
    comparable = reference is not None
    adjacent_rise = previous_delta is not None and (previous_delta >= 100 or (previous_delta >= 30 and process['cpu'] >= max(1, previous_cpu) * 3))
    baseline_rise = (baseline_delta is not None and previous_cpu is not None and process['cpu'] > previous_cpu
                     and previous_cpu < baseline + max(30, baseline*.5)
                     and (baseline_delta >= 100 or (baseline_delta >= 30 and process['cpu'] >= max(1, baseline)*3)))
    rise = comparable and (adjacent_rise or baseline_rise)
    new_high = not comparable and process['cpu'] >= 150
    if not (rise or new_high):
        return None
    return {'time': _text(at), 'pid': process['pid'], 'command': process['command'], 'cpu_pct': process['cpu'],
            'equivalent_cores': _rounded(process['cpu']/100), 'machine_cpu_pct': _rounded(process['cpu']/cpu_count) if cpu_count else None,
            'previous_time': _text(previous[0]) if previous else None, 'previous_cpu_pct': previous_cpu,
            'previous_delta_pp': _rounded(previous_delta), 'baseline_median_cpu_pct': baseline,
            'baseline_samples': len(values), 'baseline_delta_pp': _rounded(baseline_delta),
            'classification': 'newly_observed_high_cpu' if new_high else 'observed_cpu_jump',
            'baseline_missing_reason': '首次观察或超过60秒缺失，未在榜单中不代表0' if new_high else None,
            'evidence': process['file'] + ':' + str(process['line']),
            'previous_evidence': previous[2] if previous else None,
            'score': _rounded((change if change is not None else process['cpu']) + process['cpu']/10)}


def _cpu_events(samples, start_at, end_at, cpu_count, max_events):
    history = deque(maxlen=_BASELINE_SAMPLES)
    process_history, process_totals = {}, {}
    events, spikes, pending = [], [], []
    idle_hist, sample_count, duplicate_baseline = Counter(), 0, 0
    active = None
    first = last = None
    skipped_pids = 0
    command_peaks = {}
    gap_records, delay_records = [], []
    gap_count = delayed_count = largest_gap = max_delay = 0
    previous_observed = None
    event_count = spike_count = 0
    for current in samples:
        at = current['at']
        in_window = (start_at is None or at >= start_at) and (end_at is None or at <= end_at)
        brief = _sample(current)
        if in_window:
            first, last = first or at, at
            sample_count += 1
            idle_hist[current['metrics']['id']] += 1
            if previous_observed is not None:
                difference=(at-previous_observed['at']).total_seconds()
                if difference > _MAX_GAP:
                    gap_count += 1;largest_gap=max(largest_gap,difference)
                    gap_records.append({'before_time':_text(previous_observed['at']),'time':_text(at),'gap_seconds':difference,
                                        'evidence':[previous_observed['file']+':'+str(previous_observed['top_line']),current['file']+':'+str(current['top_line'])],
                                        'baseline_comparison_skipped':True})
                    gap_records=sorted(gap_records,key=lambda item:item['gap_seconds'],reverse=True)[:6]
            delay=(at-current['outer_at']).total_seconds()
            max_delay=max(max_delay,abs(delay))
            if abs(delay)>2:
                delayed_count += 1
                delay_records.append({'outer_time':_text(current['outer_at']),'actual_top_time':_text(at),'delay_seconds':delay,
                                      'evidence':current['file']+':'+str(current['top_line'])})
                delay_records=sorted(delay_records,key=lambda item:abs(item['delay_seconds']),reverse=True)[:4]
        previous_observed=current
        # 下一采样信息只记录实际观测，不填补缺失时间，也不认定期间连续满载。
        for event in pending[:]:
            if at > event['_at'] and len(event['following_samples']) < 2:
                event['following_samples'].append(brief)
            if len(event['following_samples']) >= 2:
                pending.remove(event)
        prior = [sample for sample in history if 0 < (at-sample['at']).total_seconds() <= 120]
        previous = prior[-1] if prior else None
        gap = (at-previous['at']).total_seconds() if previous else None
        if gap is not None and gap > _MAX_GAP:
            prior, previous, active = [], None, None
        baseline = statistics.median(sample['metrics']['id'] for sample in prior) if len(prior) >= _MIN_BASELINE else None
        local_spikes = []
        for process in current['processes']:
            key = (process['pid'], process['command'])
            observations = process_history.get(key, deque(maxlen=_BASELINE_SAMPLES))
            change = _process_change(process, observations, at, cpu_count)
            if change and in_window:
                change['host_cpu'] = brief
                local_spikes.append(change)
                spikes.append(change)
                spike_count += 1
                command = process['command']
                peak = command_peaks.setdefault(command, {'command': command, 'events': 0, 'peak_cpu_pct': 0})
                peak['events'] += 1
                peak['peak_cpu_pct'] = max(peak['peak_cpu_pct'], process['cpu'])
            observations.append((at, process['cpu'], process['file'] + ':' + str(process['line'])))
            process_history[key] = observations
            if in_window and (key in process_totals or len(process_totals) < _MAX_PROCESS_TRACKED):
                total = process_totals.setdefault(key, {'pid': process['pid'], 'command': process['command'], 'histogram': Counter(), 'count': 0})
                total['histogram'][process['cpu']] += 1
                total['count'] += 1
            elif in_window:
                skipped_pids += 1
        # 逐采样清除过期PID基线，避免短生命周期PID无限累积；总量统计单独有界。
        process_history = {key: values for key, values in process_history.items() if (at-values[-1][0]).total_seconds() <= 120}
        if len(spikes) > max_events * 8:
            spikes = _diverse_spikes(spikes, max_events * 4)
        if baseline is not None and previous is not None:
            idle = current['metrics']['id']
            previous_idle = previous['metrics']['id']
            drop = max(previous_idle-idle, baseline-idle)
            trigger = drop >= 15 or (idle < 10 and drop >= 10)
            if in_window and trigger and active is None:
                changes = {key: _rounded(current['metrics'].get(key, 0)-previous['metrics'].get(key, 0)) for key in ('us', 'sy', 'wa')}
                event = {'time': _text(at), '_at': at, 'before_time': _text(previous['at']), 'idle_before_pct': previous_idle,
                         'idle_pct': idle, 'idle_adjacent_delta_pp': _rounded(idle-previous_idle), 'idle_baseline_median_pct': baseline,
                         'idle_baseline_delta_pp': _rounded(idle-baseline), 'baseline_samples': len(prior),
                         'user_delta_pp': changes['us'], 'system_delta_pp': changes['sy'], 'iowait_delta_pp': changes['wa'],
                         'sample_gap_seconds': _rounded((at-previous['at']).total_seconds()),
                         'evidence': [previous['file']+':'+str(previous['cpu_line']), current['file']+':'+str(current['cpu_line'])],
                         'raw_cpu_before': previous['cpu_raw'], 'raw_cpu_current': current['cpu_raw'],
                         'load_average': current.get('load'), 'preceding_samples': [_sample(sample) for sample in prior[-2:]],
                         'following_samples': [], 'process_spikes': _diverse_spikes(local_spikes, 5),
                         'recovery': None, 'score': _rounded(drop)}
                events.append(event);pending.append(event);active=event;event_count+=1
                if len(events)>max_events*6:
                    events=sorted(events,key=lambda item:item['score'],reverse=True)[:max_events*3]
            elif active is not None and idle >= active['idle_baseline_median_pct']-10:
                active['recovery'] = {'time': _text(at), 'idle_pct': idle, 'observed_seconds_after_drop': _rounded((at-active['_at']).total_seconds()),
                                      'evidence': current['file']+':'+str(current['cpu_line']), 'continuous_duration_confirmed': False}
                active = None
            elif active is not None and in_window and trigger and idle < active['idle_pct']:
                active['lowest_following_idle'] = {'time': _text(at), 'idle_pct': idle, 'evidence': current['file']+':'+str(current['cpu_line'])}
        history.append(current)
    stable = []
    for total in process_totals.values():
        histogram = total.pop('histogram')
        median, p05, p95 = _weighted(histogram, .5), _weighted(histogram, .05), _weighted(histogram, .95)
        maximum, minimum = max(histogram), min(histogram)
        coverage = total['count']/sample_count if sample_count else 0
        steady = total['count'] >= 3 and coverage >= .5 and p95-p05 <= max(20, median*.5) and maximum-median < max(100,median*2)
        if maximum < 20:
            continue
        total.update(median_cpu_pct=median, p95_cpu_pct=p95, min_cpu_pct=minimum, max_cpu_pct=maximum,
                     equivalent_cores_at_median=_rounded(median/100), machine_cpu_pct_at_median=_rounded(median/cpu_count) if cpu_count else None,
                     observation_coverage_pct=_rounded(coverage*100), classification='stable_observed_load' if steady else 'variable_or_intermittently_observed',
                     anomaly_from_rank_alone=False)
        stable.append(total)
    stable.sort(key=lambda item:(item['count']*item['median_cpu_pct']), reverse=True)
    chosen = _ranked(events, max_events)
    for event in chosen:
        event.pop('_at', None)
    selected_spikes = _diverse_spikes(spikes, max_events)
    return {'sample_count':sample_count, 'observed_start':_text(first), 'observed_end':_text(last),
            'idle_pct':{'min':min(idle_hist) if idle_hist else None, 'median':_weighted(idle_hist,.5), 'max':max(idle_hist) if idle_hist else None},
            'idle_drop_events':chosen, 'process_cpu_spikes':selected_spikes, 'process_observed_baselines':stable[:10],
            'repeated_spike_commands':sorted(command_peaks.values(), key=lambda item:item['peak_cpu_pct'], reverse=True)[:8],
            'tracking_limit_reached':bool(skipped_pids),
            'detected_idle_drop_events':event_count,'detected_process_spikes':spike_count,
            'sampling_quality':{'largest_gap_seconds':largest_gap,'gap_count':gap_count,'gaps':sorted(gap_records,key=lambda item:item['time']),
                                'max_top_clock_delay_seconds':max_delay,'delayed_top_samples':delayed_count,
                                'top_clock_delays':sorted(delay_records,key=lambda item:item['actual_top_time']),
                                'time_basis':'top内时钟用于实际观测，外层时间保留；超过60秒缺口不跨段计算基线',
                                'intervals_confirm_continuous_load':False}}


def _iter_vmstat(source, start_at, end_at):
    lower = start_at-timedelta(seconds=30) if start_at else None
    upper = end_at+timedelta(seconds=30) if end_at else None
    with source['path'].open(encoding='utf-8-sig', errors='replace') as handle:
        for line_number, raw in enumerate(handle,1):
            line = raw.rstrip('\r\n')
            match = _TAIL_DATE.search(line)
            if not match:
                continue
            fields = line[:match.start()].split()
            if len(fields) < 17:
                continue
            values = [_number(value) for value in fields[:17]]
            if any(value is None for value in values):
                continue
            try:
                at = _stamp(match[1]+' '+match[2])
            except ValueError:
                continue
            if (lower and at<lower) or (upper and at>upper):
                continue
            yield {'at':at,'file':source['file'],'line':line_number,'r':values[0],'b':values[1],'interrupts_per_sec':values[10],
                   'context_switches_per_sec':values[11],'user_pct':values[12],'system_pct':values[13],'idle_pct':values[14],
                   'iowait_pct':values[15],'steal_pct':values[16]}


def _vmstat(sources,start_at,end_at,result,max_events):
    samples = heapq.merge(*[_iter_vmstat(source,start_at,end_at) for source in sources], key=lambda row:row['at'])
    history=deque(maxlen=_BASELINE_SAMPLES);events=[];count=0;ids=Counter();cs=Counter();maximum_r=maximum_b=None;last_time=None
    targets = result['idle_drop_events']+result['process_cpu_spikes']
    for row in samples:
        at=row['at']
        if last_time==at:
            continue
        last_time=at
        brief={key:value for key,value in row.items() if key not in ('at','file','line')}
        brief.update(time=_text(at),evidence=row['file']+':'+str(row['line']))
        for target in targets:
            distance=abs((at-_stamp(target['time'])).total_seconds())
            if distance<=15 and distance<target.get('_vm_distance',float('inf')):
                target['vmstat_nearby']=brief;target['_vm_distance']=distance
        if (start_at and at<start_at) or (end_at and at>end_at):
            history.append(row);continue
        count+=1;ids[row['idle_pct']]+=1;cs[row['context_switches_per_sec']]+=1
        maximum_r=max(maximum_r or 0,row['r']);maximum_b=max(maximum_b or 0,row['b'])
        previous=history[-1] if history else None
        recent=[item for item in history if 0<(at-item['at']).total_seconds()<=120]
        baseline=statistics.median(item['idle_pct'] for item in recent) if len(recent)>=_MIN_BASELINE else None
        if previous and baseline is not None and (at-previous['at']).total_seconds()<=_MAX_GAP:
            drop=max(previous['idle_pct']-row['idle_pct'],baseline-row['idle_pct'])
            if drop>=15 or (row['idle_pct']<10 and drop>=10):
                events.append({**brief,'before_time':_text(previous['at']),'idle_before_pct':previous['idle_pct'],
                               'idle_adjacent_delta_pp':_rounded(row['idle_pct']-previous['idle_pct']),
                               'idle_baseline_median_pct':baseline,'baseline_samples':len(recent),
                               'context_switches_before_per_sec':previous['context_switches_per_sec'],
                               'context_switches_delta_per_sec':row['context_switches_per_sec']-previous['context_switches_per_sec'],
                               'previous_evidence':previous['file']+':'+str(previous['line']),'score':_rounded(drop)})
        if len(events)>max_events*8:
            events=sorted(events,key=lambda event:event['score'],reverse=True)[:max_events*4]
        history.append(row)
    for target in targets:target.pop('_vm_distance',None)
    return {'sample_count':count,'idle_pct':{'min':min(ids) if ids else None,'median':_weighted(ids,.5),'max':max(ids) if ids else None},
            'context_switches_per_sec':{'median':_weighted(cs,.5),'p95':_weighted(cs,.95),'max':max(cs) if cs else None},
            'max_r':maximum_r,'max_b':maximum_b,'idle_drop_events':_ranked(events,max_events)}


def analyze_cpu_logs(directory, start_time=None, end_time=None, max_events=12, cpu_count=None):
    """返回突变时间线、进程对比和证据。文件名来自manifest，结果不含原始命令参数。

    相邻/基线CPU差值均为百分点(pp)。发现事件表示采样中的资源波动，不能单独证明
    服务故障原因。有限top榜单缺失进程不填0，进程百分比换算假设top默认Irix模式。
    """
    directory=Path(directory).resolve()
    start_at,end_at=_stamp(start_time),_stamp(end_time)
    if start_at and end_at and start_at>end_at:
        raise ValueError('start_time must not be after end_time')
    if isinstance(max_events,bool) or not isinstance(max_events,int) or not 1<=max_events<=50:
        raise ValueError('max_events must be between 1 and 50')
    sources,vm_sources,cpu_count,errors=_discover(directory,cpu_count)
    result=_cpu_events(_top_samples(sources,start_at,end_at),start_at,end_at,cpu_count,max_events)
    result['vmstat']=_vmstat(vm_sources,start_at,end_at,result,max_events)
    result.update(cpu_count=cpu_count,cpu_count_source='explicit_or_log_header' if cpu_count else 'unknown',
                  sources=[{'file':item['file'],'name':item['name']} for item in sources], errors=errors,
                  thresholds={'idle_drop_pp':15,'low_idle_pct':10,'low_idle_drop_pp':10,'process_jump_pp':100,
                              'process_relative_jump_pp':30,'process_relative_multiplier':3,'new_process_high_cpu_pct':150,
                              'baseline_min_samples':_MIN_BASELINE,'baseline_max_samples':_BASELINE_SAMPLES,'baseline_lookback_seconds':120,'max_comparable_gap_seconds':_MAX_GAP},
                  limitations=['事件来自相邻采样与过去观测中位数；边界处不足3个基线样本时不能确认基线突变。',
                               'top进程100%通常约一核（默认Irix模式）；未证实核数时不换算整机占比，top可切换模式须结合采集参数确认。',
                               'top榜单未显示某PID不代表其CPU为0；首次观察高CPU只标记新出现，不能冒充从0激增。',
                               '采样CPU是区间/瞬时观测，不能证明两次采样间一直异常；top -b -n1短时采样还需vmstat等交叉验证。',
                               '稳定高排名进程只作为观察基线，不能仅凭排名或单核百分比判断异常；突变同现不等于服务故障因果。'])
    _compact_summary(result)
    result['reported_idle_drop_events']=len(result['idle_drop_events'])
    result['reported_process_spikes']=len(result['process_cpu_spikes'])
    return result
