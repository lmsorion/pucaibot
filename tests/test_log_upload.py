"""作者：连茂森（AI）。完整日志流与任务生命周期测试。"""
import json
from types import SimpleNamespace

import pytest

from pucaibot.common.errors import AppError
from pucaibot.services.agent import log_analysis as analysis
from pucaibot.services.agent import log_upload as upload


@pytest.fixture
def staged(tmp_path, monkeypatch):
    monkeypatch.setenv('LOG_ANALYSIS_ROOT', str(tmp_path))
    previous = set(analysis.ACTIVE)
    analysis.ACTIVE.clear()
    submissions = []
    monkeypatch.setattr(analysis, 'POOL', SimpleNamespace(submit=lambda *args: submissions.append(args)))
    yield tmp_path, submissions
    analysis.ACTIVE.clear()
    analysis.ACTIVE.update(previous)


def prepare(names=None):
    return upload.prepare({
        'ip': '10.8.8.8', 'selected_files': names or ['top.log'],
        'time_range': {'start': '2026-11-02 17:34:44', 'end': '2026-11-02 17:44:44'},
        'focus': ['CPU'], 'question': 'test',
    }, 'alice')


def frames(state, name, chunks, *, finish=True, truncated=False):
    yield {'task_id': state['id'], 'name': name}
    count = size = previous = 0
    for lines, numbers in chunks:
        count += len(lines)
        size += sum(len((line + chr(10)).encode('utf-8')) for line in lines)
        previous = numbers[-1]
        yield {'lines': lines, 'line_numbers': numbers}
    if finish:
        yield {'done': {'total': previous, 'lines': count, 'bytes': size,
                        'observed_start': '2026-11-02 17:34:44', 'observed_end': '2026-11-02 17:44:44',
                        'range_start': '2026-11-02 17:34:44', 'range_end': '2026-11-02 17:44:44',
                        'truncated': truncated}}


def test_large_multichunk_upload_preserves_last_record(staged):
    tmp, submissions = staged
    state = prepare()
    # 5 MiB over small frames: exceeds previous snapshot and default gRPC message caps.
    count = 5200
    text = 'x' * 1023
    chunks = [([text] * 40, list(range(i + 100, i + 140))) for i in range(0, count, 40)]
    result = upload.receive(frames(state, 'top.log', chunks), 'alice')
    meta = result['manifest'][0]
    assert meta['bytes'] == count * 1024
    assert meta['lines'] == count
    assert meta['truncated'] is False and meta['complete'] is True
    assert 'line_numbers' not in meta
    assert len(json.dumps(result)) < 4000
    file = analysis.path_for(state['id']) / 'input' / meta['file']
    assert file.stat().st_size == count * 1024
    assert sum(1 for _ in file.open()) == count
    assert upload.original_line(state['id'], meta, count) == count + 99
    launched = upload.launch({'task_id': state['id']}, 'alice')
    assert launched['status'] == 'queued' and launched['collection_complete']
    assert len(submissions) == 1


def test_upload_maps_non_contiguous_source_lines(staged):
    state = prepare()
    result = upload.receive(frames(state, 'top.log', [(['first', 'last'], [100, 250])]), 'alice')
    result['steps'] = [{'action': 'python', 'result': {'exit_code': 0}}]
    evidence = analysis.validate_report('metric log_0.log:2', result)
    assert evidence[0]['source_line'] == 250


def test_wrong_owner_cannot_upload_or_mark_failure(staged):
    state = prepare()
    with pytest.raises(AppError):
        upload.receive(frames(state, 'top.log', [(['line'], [1])]), 'bob')
    assert analysis.read(state['id'], 'alice')['status'] == 'collecting'
    assert state['id'] in analysis.ACTIVE


def test_missing_done_marks_task_failed_and_cannot_launch(staged):
    _, submissions = staged
    state = prepare()
    with pytest.raises(AppError):
        upload.receive(frames(state, 'top.log', [(['line'], [1])], finish=False), 'alice')
    result = analysis.read(state['id'], 'alice')
    assert result['status'] == 'failed'
    assert result['collection_complete'] is False
    assert state['id'] not in analysis.ACTIVE
    with pytest.raises(AppError):
        upload.launch({'task_id': state['id']}, 'alice')
    assert not submissions


def test_truncated_completion_never_starts_analysis(staged):
    state = prepare()
    with pytest.raises(AppError):
        upload.receive(frames(state, 'top.log', [(['line'], [1])], truncated=True), 'alice')
    assert analysis.read(state['id'], 'alice')['status'] == 'failed'


def test_file_limit_fails_instead_of_cutting(staged, monkeypatch):
    monkeypatch.setattr(upload, 'MAX_FILE_BYTES', 5)
    state = prepare()
    with pytest.raises(AppError) as exc:
        upload.receive(frames(state, 'top.log', [(['12345'], [1])]), 'alice')
    assert exc.value.name == 'too_large'
    assert analysis.read(state['id'], 'alice')['manifest'] == []


def test_task_limit_counts_previous_files(staged, monkeypatch):
    monkeypatch.setattr(upload, 'MAX_TASK_BYTES', 10)
    state = prepare(['top.log', 'memory.log'])
    upload.receive(frames(state, 'top.log', [(['12345'], [1])]), 'alice')
    with pytest.raises(AppError) as exc:
        upload.receive(frames(state, 'memory.log', [(['67890'], [1])]), 'alice')
    assert exc.value.name == 'too_large'
    assert analysis.read(state['id'], 'alice')['status'] == 'failed'


def test_no_match_is_processed_without_storing_empty_log(staged):
    state = prepare(['top.log', 'empty.log'])
    upload.receive(frames(state, 'top.log', [(['record'], [10])]), 'alice')
    result = upload.receive(frames(state, 'empty.log', []), 'alice')
    assert len(result['manifest']) == 1
    assert result['collection_notes'][0]['name'] == 'empty.log'
    assert upload.launch({'task_id': state['id']}, 'alice')['status'] == 'queued'


def test_all_no_match_returns_failed_without_model(staged):
    _, submissions = staged
    state = prepare()
    upload.receive(frames(state, 'top.log', []), 'alice')
    result = upload.launch({'task_id': state['id']}, 'alice')
    assert result['status'] == 'failed'
    assert not submissions and state['id'] not in analysis.ACTIVE


def test_launch_rejects_unfinished_selected_files(staged):
    state = prepare(['top.log', 'memory.log'])
    upload.receive(frames(state, 'top.log', [(['record'], [1])]), 'alice')
    with pytest.raises(AppError):
        upload.launch({'task_id': state['id']}, 'alice')
    assert analysis.read(state['id'], 'alice')['status'] == 'collecting'


@pytest.mark.parametrize('chunk', [
    {'lines': ['line'], 'line_numbers': []},
    {'lines': ['line'], 'line_numbers': [0]},
    {'lines': ['line'], 'line_numbers': [True]},
    {'lines': ['line', 'again'], 'line_numbers': [2, 1]},
    {'lines': ['first' + chr(10) + 'second'], 'line_numbers': [1]},
])
def test_invalid_chunks_fail_task(staged, chunk):
    state = prepare()
    with pytest.raises(AppError):
        upload.receive([{'task_id': state['id'], 'name': 'top.log'}, chunk], 'alice')
    assert analysis.read(state['id'], 'alice')['status'] == 'failed'


def test_collection_failure_releases_slot(staged):
    state = prepare()
    result = upload.collection_failed({'task_id': state['id'], 'error': 'SSH interrupted'}, 'alice')
    assert result['status'] == 'failed'
    assert state['id'] not in analysis.ACTIVE


def test_stream_rpc_transfers_more_than_grpc_message_limit(client, staged):
    from pucaibot.common.rpc import channel
    from pucaibot.pb.agent.v1 import agent_pb2, agent_pb2_grpc
    state = prepare()
    count = 5000
    chunks = [(['x' * 1023] * 25, list(range(i + 1, i + 26))) for i in range(0, count, 25)]
    stream = (agent_pb2.Json(payload=json.dumps(item, ensure_ascii=False)) for item in frames(state, 'top.log', chunks))
    response = agent_pb2_grpc.AgentStub(channel('agent-server')).UploadAnalysisLog(stream, metadata=[('x-user-id', 'alice')], timeout=20)
    result = json.loads(response.payload)
    assert result['manifest'][0]['bytes'] == count * 1024
    assert result['manifest'][0]['lines'] == count


def test_stale_collecting_task_is_interrupted_and_releases_slot(staged):
    state = prepare()
    state['updated_at'] = 0
    analysis.save(analysis.path_for(state['id']), state)
    result = analysis.read(state['id'], 'alice')
    assert result['status'] == 'interrupted'
    assert state['id'] not in analysis.ACTIVE
    assert analysis.read(state['id'], 'alice')['status'] == 'interrupted'


def test_auto_matched_files_can_exceed_old_eight_file_limit(staged):
    names=['log_%d.log' % i for i in range(20)]
    state=prepare(names)
    assert state['selected_files']==names
