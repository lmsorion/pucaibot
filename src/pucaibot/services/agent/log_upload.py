"""完整时间窗口的分块日志上传。作者：连茂森（AI）。"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import threading
import time
import uuid

from pucaibot.common.errors import conflict, forbidden, invalid, too_large, unavailable
from pucaibot.services.agent import log_analysis as analysis

MAX_FRAME_BYTES = 128 * 1024
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_TASK_BYTES = 256 * 1024 * 1024
# 固定数量的条带锁，串行化同一任务上传/启动，不随历史任务累积锁对象。
_TASK_LOCKS = tuple(threading.RLock() for _ in range(32))


def _lock(task_id):
    analysis.path_for(task_id)
    return _TASK_LOCKS[int(task_id[:2], 16) % len(_TASK_LOCKS)]


def _selected_files(body):
    from pucaibot.services.puc_version.wire_range import validate_filename
    names = body.get('selected_files') or body.get('files')
    if not isinstance(names, list) or not 1 <= len(names) <= 32:
        raise invalid('自动匹配日志数量必须为1—32份')
    try:
        cleaned = [validate_filename(name) for name in names]
    except (TypeError, ValueError) as exc:
        raise invalid(str(exc)) from exc
    if len(set(cleaned)) != len(cleaned):
        raise invalid('日志文件不能重复选择')
    return cleaned


def prepare(body, owner):
    if not owner:
        raise forbidden('缺少用户身份')
    names = _selected_files(body)
    if not isinstance(body.get('source_names') or {},dict):
        raise invalid('日志来源名称映射无效')
    from pucaibot.services.puc_version.wire_range import validate_time_range
    time_range = body.get('time_range')
    if not isinstance(time_range, dict):
        raise invalid('缺少分析时间范围')
    try:
        start_at, end_at = validate_time_range(time_range.get('start'), time_range.get('end'))
    except (TypeError, ValueError) as exc:
        raise invalid(str(exc)) from exc
    with analysis.LOCK:
        if len(analysis.ACTIVE) >= 2:
            raise unavailable('已有两个日志分析任务运行，请稍后重试')
        task_id = uuid.uuid4().hex
        analysis.ACTIVE.add(task_id)
    path = analysis.path_for(task_id)
    try:
        for part in ('input', 'work', 'code'):
            (path / part).mkdir(parents=True, exist_ok=True)
        os.chmod(path / 'work', 0o777)
        state = {
            'id': task_id, 'owner': owner, 'ip': str(body.get('ip') or ''),
            'question': str(body.get('question') or '')[:2000],
            'focus': body.get('focus') or [],
            'time_range': {'start': start_at, 'end': end_at, 'timezone': 'Asia/Shanghai'},
            'selected_files': names, 'processed_files': [], 'manifest': [],
            'source_names': {name:str((body.get('source_names') or {}).get(name) or name)[:500] for name in names},
            'collection_notes': [], 'collected_bytes': 0, 'collection_complete': False,
            'status': 'collecting', 'stage': '正在采集完整时间窗口（0/%d份）' % len(names),
            'report': '', 'error': '', 'steps': [], 'environment': '', 'updated_at': time.time(),
        }
        analysis.save(path, state)
        return state
    except Exception:
        with analysis.LOCK:
            analysis.ACTIVE.discard(task_id)
        raise


def _fail(path, state, message):
    state.update(status='failed', stage='采集未完成，未启动分析',
                 error=str(message)[:1200], collection_complete=False, updated_at=time.time())
    state.pop('upload_progress', None)
    analysis.save(path, state)
    with analysis.LOCK:
        analysis.ACTIVE.discard(state['id'])
    return state


def collection_failed(body, owner):
    task_id = body.get('task_id')
    with _lock(task_id):
        state = analysis.read(task_id, owner)
        if state['status'] not in ('collecting', 'interrupted'):
            return state
        return _fail(analysis.path_for(task_id), state, body.get('error') or '日志采集失败')


def _decode(frame):
    raw = frame.payload if hasattr(frame, 'payload') else frame
    if isinstance(raw, dict):
        raw = json.dumps(raw, ensure_ascii=False)
    if not isinstance(raw, str) or len(raw.encode('utf-8')) > MAX_FRAME_BYTES:
        raise too_large('单个日志分块超过128KiB限制')
    try:
        value = json.loads(raw)
    except ValueError as exc:
        raise invalid('日志分块JSON无效') from exc
    if not isinstance(value, dict):
        raise invalid('日志分块必须为JSON对象')
    return value


def _positive_integer(value):
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def receive(frames, owner):
    """每次流上传一份文件；未收到完整done或任意超限时整个任务失败。"""
    iterator = iter(frames)
    try:
        header = _decode(next(iterator))
    except StopIteration as exc:
        raise invalid('缺少上传头') from exc
    task_id, name = header.get('task_id'), header.get('name')
    with _lock(task_id):
        # 身份检查必须先于错误标记，其他用户不能破坏原任务。
        state = analysis.read(task_id, owner)
        path = analysis.path_for(task_id)
        if state['status'] != 'collecting':
            raise conflict('任务不在日志采集阶段')
        try:
            if name not in state['selected_files']:
                raise invalid('日志不属于本任务选定文件')
            if name in state['processed_files']:
                raise conflict('该日志已经上传完成')
            if set(header) != {'task_id', 'name'}:
                raise invalid('上传头只能包含任务和文件名')
            index = state['selected_files'].index(name)
            filename = 'log_%d.log' % index
            mapping = 'log_%d.lines' % index
            partial = path / 'input' / (filename + '.part')
            map_partial = path / 'input' / (mapping + '.part')
            digest = hashlib.sha256()
            line_count = byte_count = previous_line = 0
            first_source = None
            done = None
            heartbeat = 0.0
            with partial.open('xb') as output, map_partial.open('x', encoding='ascii') as source_map:
                for raw in iterator:
                    frame = _decode(raw)
                    if done is not None:
                        raise invalid('完成标记后仍有日志数据')
                    if 'error' in frame:
                        raise invalid('日志采集失败：' + str(frame['error'])[:1000])
                    if 'done' in frame:
                        if set(frame) != {'done'} or not isinstance(frame['done'], dict):
                            raise invalid('日志完成标记格式无效')
                        done = frame['done']
                        if done.get('truncated', False) is not False:
                            raise too_large('采集日志被截断，不能作为完整时间窗口分析')
                        if done.get('lines') != line_count or done.get('bytes') != byte_count:
                            raise invalid('日志完成统计与实际上传不一致')
                        total = done.get('total')
                        if not isinstance(total, int) or isinstance(total, bool) or total < previous_line:
                            raise invalid('原日志总行数无效')
                        continue
                    if set(frame) != {'lines', 'line_numbers'}:
                        raise invalid('日志数据分块格式无效')
                    lines, numbers = frame['lines'], frame['line_numbers']
                    if not isinstance(lines, list) or not lines or not isinstance(numbers, list) or len(lines) != len(numbers):
                        raise invalid('日志内容与原始行号数量不一致')
                    for line, number in zip(lines, numbers):
                        if not isinstance(line, str) or '\n' in line or '\r' in line:
                            raise invalid('日志分块必须包含完整物理行，不得包含换行符')
                        if not _positive_integer(number) or number <= previous_line:
                            raise invalid('原始行号必须为严格递增的正整数')
                        data = (line + '\n').encode('utf-8')
                        if byte_count + len(data) > MAX_FILE_BYTES:
                            raise too_large('单份日志超过64MiB，请缩小分析时间范围')
                        if state['collected_bytes'] + byte_count + len(data) > MAX_TASK_BYTES:
                            raise too_large('任务日志超过256MiB，请缩小时间范围或减少文件')
                        output.write(data)
                        source_map.write(str(number) + '\n')
                        digest.update(data)
                        line_count += 1
                        byte_count += len(data)
                        previous_line = number
                        first_source = first_source or number
                    if time.monotonic() - heartbeat >= 0.5:
                        state.update(stage='正在采集 %s（%d行，%.1fMiB）' % (name, line_count, byte_count / 1048576),
                                     upload_progress={'name': name, 'lines': line_count, 'bytes': byte_count},
                                     updated_at=time.time())
                        analysis.save(path, state)
                        heartbeat = time.monotonic()
            if done is None:
                raise invalid('日志流中断，未收到完整时间窗口完成标记')
            if line_count:
                meta = {
                    'name': state.get('source_names',{}).get(name) or name, 'upload_name':name, 'file': filename, 'mapping_file': mapping,
                    'start': first_source, 'total': done['total'], 'lines': line_count,
                    'bytes': byte_count, 'sha256': digest.hexdigest(), 'truncated': False,
                    'observed_start': str(done.get('observed_start') or '')[:100],
                    'observed_end': str(done.get('observed_end') or '')[:100],
                    'range_start': state['time_range']['start'], 'range_end': state['time_range']['end'],
                    'complete': True,
                }
                partial.replace(path / 'input' / filename)
                map_partial.replace(path / 'input' / mapping)
                state['manifest'].append(meta)
                state['collected_bytes'] += byte_count
            else:
                state['collection_notes'].append({'name': name, 'message': '所选时间范围内没有匹配记录'})
            state['processed_files'].append(name)
            state.update(stage='已采集完整窗口（%d/%d份）' % (len(state['processed_files']), len(state['selected_files'])), updated_at=time.time())
            state.pop('upload_progress', None)
            analysis.save(path, state)
            return state
        except Exception as exc:
            _fail(path, state, exc)
            raise


def launch(body, owner):
    task_id = body.get('task_id')
    with _lock(task_id):
        state = analysis.read(task_id, owner)
        path = analysis.path_for(task_id)
        if state['status'] != 'collecting':
            raise conflict('任务不在日志采集阶段')
        if set(state['processed_files']) != set(state['selected_files']):
            raise conflict('尚有日志未完成采集，不能开始分析')
        if not state['manifest']:
            return _fail(path, state, '所选时间范围内没有可分析记录')
        if any(item.get('truncated') or not item.get('complete') for item in state['manifest']):
            return _fail(path, state, '存在未完整采集日志，未启动分析')
        state['manifest'].sort(key=lambda item: item['file'])
        (path / 'input' / 'manifest.json').write_text(json.dumps(state['manifest'], ensure_ascii=False), encoding='utf-8')
        state.update(status='queued', stage='完整窗口采集完成，等待分析', collection_complete=True, updated_at=time.time())
        analysis.save(path, state)
        try:
            analysis.POOL.submit(analysis.run, path, state)
        except Exception as exc:
            return _fail(path, state, exc)
        return state


def original_line(task_id, metadata, line):
    """只扫描小型行号映射文件，不把完整映射载入模型上下文或任务状态。"""
    mapping = metadata.get('mapping_file')
    if not isinstance(mapping, str) or not re.fullmatch(r'log_\d+\.lines', mapping):
        raise ValueError('Invalid original line map')
    path = analysis.path_for(task_id) / 'input' / mapping
    with path.open(encoding='ascii') as source:
        for number, value in enumerate(source, 1):
            if number == line:
                original = int(value.strip())
                if original > 0:
                    return original
                break
    raise ValueError('Original line map missing or incomplete')
