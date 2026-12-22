"""日志时间目录：每页20份，按文件名快速定位与自动匹配。作者：连茂森（AI）。"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import math
import re
import threading
import time
from pucaibot.services.puc_version import wire_catalog
from pucaibot.services.puc_version.wire_range import validate_time_range

_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix='log-range')
_LOCK = threading.RLock()
_FETCH_LOCKS = tuple(threading.RLock() for _ in range(16))
_HOSTS = {}
_CACHE = {}
_JOBS = {}
_ACTIVE_STARTS = {}
_PAGE_SIZE = 20
_CATALOG_TTL = 30
_FILENAME_TIME = re.compile(r'^(?P<kind>.+)_(?P<stamp>\d{8}_\d{6})\.log(?:\.zst)?$')
_CHINA = timezone(timedelta(hours=8))
_TOLERANCE = timedelta(seconds=30)


def _key(ip, item):
    return ip, item['name'], str(item.get('fingerprint') or (item.get('size'), item.get('mtime'))), bool(item.get('sampling'))


def _time(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone(_CHINA).replace(tzinfo=None)
        return parsed
    except ValueError:
        return None


def _filename(name):
    """文件名仅作定位提示；真实内容时间另存start_time/end_time。"""
    match = _FILENAME_TIME.fullmatch(str(name or ''))
    if match is None:
        return None, None
    try:
        return match['kind'], datetime.strptime(match['stamp'], '%Y%m%d_%H%M%S')
    except ValueError:
        return None, None


def _dated(item):
    kind, stamp = _filename(item.get('name'))
    if stamp is not None:
        return kind, stamp
    actual = _time(item.get('start_time'))
    if actual is None:
        return None, None
    name = str(item.get('name') or '')
    return re.sub(r'\.log(?:\.zst)?$', '', name), actual


def _sort_key(item):
    _, stamp = _filename(item.get('name'))
    # 不使用mtime定位采样时段，未知命名文件排在最后。
    seconds = (stamp.toordinal() * 86400 + stamp.hour * 3600 + stamp.minute * 60 + stamp.second) if stamp is not None else None
    return -seconds if seconds is not None else float('inf'), str(item.get('name') or '')


def _variant_rank(item):
    # 同类型同开始时间同时出现原文件和归档：仍写入的原文件优先，否则归档优先。
    return bool(item.get('sampling')), bool(item.get('name', '').endswith('.zst')), bool(item.get('size', 0)), item.get('name', '')


def select_candidates(files, start_time, end_time):
    """以文件名近似覆盖选候选，内容扫描仍负责最终确认；不静默限数量。"""
    start_text, end_text = validate_time_range(start_time, end_time)
    start_at, end_at = _time(start_text), _time(end_text)
    lower, upper = start_at - _TOLERANCE, end_at + _TOLERANCE
    groups = {}
    for raw in files:
        item = dict(raw)
        kind, stamp = _dated(item)
        if stamp is None:
            continue
        item['filename_start_time'] = stamp.strftime('%Y-%m-%d %H:%M:%S') if _filename(item.get('name'))[1] is not None else ''
        item['filename_estimate'] = bool(item['filename_start_time'])
        groups.setdefault(kind, {}).setdefault(stamp, []).append(item)
    selected = {}
    for by_time in groups.values():
        unique = [(stamp, max(variants, key=_variant_rank)) for stamp, variants in sorted(by_time.items())]
        before = [(stamp, item) for stamp, item in unique if stamp < lower]
        plausible = [(stamp, item) for stamp, item in unique if lower <= stamp <= upper]
        if before:
            plausible.append(before[-1])
        # 长期运行日志可能与同类后启动归档重叠，不能用下一份文件的开始时间截掉它。
        plausible.extend((stamp, item) for stamp, item in unique if item.get('sampling') and stamp <= upper)
        for stamp, item in plausible:
            content_start, content_end = _time(item.get('start_time')), _time(item.get('end_time'))
            if content_start is not None and content_start > end_at:
                continue
            if not item.get('sampling') and content_end is not None and content_end < start_at:
                continue
            selected[item['name']] = item
    return sorted(selected.values(), key=_sort_key)


def _inspect(ip, config, item, key):
    try:
        data = wire_catalog.inspect_wire_file(ip, config, item['name'])
        if not isinstance(data, dict):
            raise ValueError('时间范围返回格式无效')
    except Exception as exc:
        data = {'name': item['name'], 'range_status': 'error', 'error': str(exc)[:300]}
    with _LOCK:
        _CACHE[key] = (time.monotonic(), data)
        if data.get('sampling') and data.get('start_time') and data.get('identity'):
            _ACTIVE_STARTS[(ip, data['name'], data['identity'])] = data['start_time']
        _JOBS.pop(key, None)
        if len(_CACHE) > 2000:
            for old in sorted(_CACHE, key=lambda value: _CACHE[value][0])[:500]:
                _CACHE.pop(old, None)
        if len(_ACTIVE_STARTS) > 2000:
            for old in list(_ACTIVE_STARTS)[:500]:
                _ACTIVE_STARTS.pop(old, None)


def _queue(ip, entry, items):
    for item in items:
        if item.get('range_status') not in (None, 'pending'):
            continue
        key = _key(ip, item)
        if key not in _CACHE and key not in _JOBS:
            _JOBS[key] = True
            try:
                _POOL.submit(_inspect, ip, dict(entry['config']), dict(item), key)
            except Exception:
                _JOBS.pop(key, None)
                raise


def _all_files(ip, entry):
    files = []
    for raw in entry['data'].get('files', []):
        item = dict(raw)
        cached = _CACHE.get(_key(ip, item))
        if cached:
            item.update(cached[1])
            item.setdefault('range_status', 'error' if item.get('error') else 'ready')
        _, stamp = _filename(item.get('name'))
        item['filename_start_time'] = stamp.strftime('%Y-%m-%d %H:%M:%S') if stamp else ''
        files.append(item)
    return sorted(files, key=_sort_key)


def _locate_page(files, candidates, start_time):
    """优先定位范围内最接近开始时间的新分段，长期日志作为额外候选保留。"""
    if not files:
        return 1
    start_at = _time(start_time)
    dated = [(item, _dated(item)[1]) for item in candidates]
    dated = [(item, stamp) for item, stamp in dated if stamp is not None]
    inside = [(item, stamp) for item, stamp in dated if stamp >= start_at - _TOLERANCE]
    if inside:
        target = min(inside, key=lambda value: abs(value[1] - start_at))[0]['name']
    elif dated:
        target = max(dated, key=lambda value: value[1])[0]['name']
    else:
        known = [(item, _dated(item)[1]) for item in files]
        known = [(item, stamp) for item, stamp in known if stamp is not None]
        if not known:
            return 1
        target = min(known, key=lambda value: abs(value[1] - start_at))[0]['name']
    return next((index // _PAGE_SIZE + 1 for index, item in enumerate(files) if item['name'] == target), 1)


def _view(ip, entry, page=None, start_time=None, end_time=None, locate=False):
    source = _all_files(ip, entry)
    result = {key: deepcopy(value) for key, value in entry['data'].items() if key != 'files'}
    candidates = select_candidates(source, start_time, end_time) if start_time is not None or end_time is not None else []
    target_page = _locate_page(source, candidates, validate_time_range(start_time, end_time)[0]) if locate and start_time is not None else None
    total_pages = max(1, math.ceil(len(source) / _PAGE_SIZE))
    page = target_page or (1 if page is None else int(page))
    page = max(1, min(page, total_pages))
    first = (page - 1) * _PAGE_SIZE
    visible = source[first:first + _PAGE_SIZE]
    _queue(ip, entry, visible)
    names = {item['name'] for item in candidates}
    for item in visible:
        item['auto_match'] = item['name'] in names
    result.update(files=visible, current_page=page, page_size=_PAGE_SIZE, total_pages=total_pages,
                  total_files=len(source), complete=all(item.get('range_status') != 'pending' for item in visible),
                  auto_files=[item['name'] for item in candidates], candidate_count=len(candidates), filename_estimate=True,
                  has_previous=page > 1, has_next=page < total_pages)
    return result


def _refresh(ip, config, force=False):
    fetch_lock = _FETCH_LOCKS[hash(ip) % len(_FETCH_LOCKS)]
    with fetch_lock:
        with _LOCK:
            entry = _HOSTS.get(ip)
            if entry and not force and time.monotonic() - entry['at'] < _CATALOG_TTL:
                return entry
        data = wire_catalog.collect_wire_catalog(ip, config)
        entry = {'data': data, 'at': time.monotonic(), 'config': dict(config)}
        with _LOCK:
            if len(_HOSTS) >= 128 and ip not in _HOSTS:
                oldest = min(_HOSTS, key=lambda key: _HOSTS[key]['at'])
                _HOSTS.pop(oldest, None)
            previous = {item['name']: item for item in _HOSTS.get(ip, {}).get('data', {}).get('files', [])}
            _HOSTS[ip] = entry
            for item in data.get('files', []):
                old = previous.get(item['name'], {})
                if not item.get('compressed') and old.get('identity') == item.get('identity') and item.get('size', 0) > old.get('size', 0):
                    item['sampling'] = True
                item.setdefault('range_status', 'pending')
                key = _key(ip, item)
                saved = _CACHE.get(key)
                identity = (ip, item['name'], item.get('identity'))
                if item.get('sampling') and _ACTIVE_STARTS.get(identity):
                    _CACHE[key] = (time.monotonic(), {**item, 'start_time': _ACTIVE_STARTS[identity], 'end_time': '', 'range_status': 'ready', 'error': ''})
                    saved = _CACHE[key]
                ttl = 30 if item.get('sampling') or (saved and saved[1].get('error')) else 3600
                if saved and time.monotonic() - saved[0] > ttl:
                    _CACHE.pop(key, None)
        return entry


def load(ip, config, start_time=None, end_time=None):
    entry = _refresh(ip, config, force=True)
    with _LOCK:
        return _view(ip, entry, start_time=start_time, end_time=end_time, locate=start_time is not None)


def status(ip, config, page=None, start_time=None, end_time=None, locate=False):
    entry = _refresh(ip, config)
    with _LOCK:
        return _view(ip, entry, page=page, start_time=start_time, end_time=end_time, locate=locate)


def match_files(ip, config, start_time, end_time):
    """返回自动候选metadata，不触发任何日志内容扫描，不限制候选数量。"""
    validate_time_range(start_time, end_time)
    entry = _refresh(ip, config)
    with _LOCK:
        if entry['data'].get('error'):
            raise RuntimeError('日志目录读取失败：' + str(entry['data']['error'])[:300])
        return select_candidates(_all_files(ip, entry), start_time, end_time)
