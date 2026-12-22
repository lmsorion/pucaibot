"""完整窗口传输必须保留尾部记录且不得悄悄截断。作者：连茂森（AI）。"""
import io
import json

import pytest

from pucaibot.services.puc_version.wire_range import _PARSER_SOURCE
from pucaibot.services.puc_version.wire_stream import (
    MAX_EVENT_BYTES, MAX_FILE_BYTES, _STREAM_SOURCE, _TARGET_SOURCE, _RELAY_SOURCE,
    bounded_stream_lines, iter_wire_range, stream_time_range,
)

START = '2026-11-02 17:34:44'
END = '2026-11-02 17:44:44'


def stream(lines, **kwargs):
    return list(stream_time_range(lines, START, END, **kwargs))


def test_full_window_exceeds_old_byte_and_line_caps_and_keeps_end():
    rows = [START] + ['process %06d %s' % (i, 'x' * 80) for i in range(6000)] + [END, 'last sample']
    events = stream(rows)
    chunks = [e for e in events if e['kind'] == 'chunk']
    done = events[-1]
    assert len(chunks) > 1
    assert sum(len(c['lines']) for c in chunks) == len(rows)
    assert chunks[-1]['lines'][-2:] == [END, 'last sample']
    assert chunks[-1]['line_numbers'][-1] == len(rows)
    assert done['bytes'] > 180000 and done['lines'] > 4000
    assert done['observed_start'] == START and done['observed_end'] == END
    assert done['truncated'] is False and done['total'] == len(rows)


def test_json_escaping_and_many_small_lines_obey_event_bound():
    rows = [START] + ['\x00\t"\\中文' * 80] * 2000
    events = stream(rows, chunk_bytes=MAX_EVENT_BYTES)
    chunks = [e for e in events if e['kind'] == 'chunk']
    assert all(len(json.dumps(e, ensure_ascii=False).encode('utf-8')) <= MAX_EVENT_BYTES for e in chunks)
    assert sum(len(e['lines']) for e in chunks) == len(rows)
    tiny = stream([START] + [''] * 50000, chunk_bytes=MAX_EVENT_BYTES)
    assert all(len(json.dumps(e, ensure_ascii=False).encode('utf-8')) <= MAX_EVENT_BYTES for e in tiny)


def test_multiline_vmstat_and_out_of_order_records_keep_source_mapping():
    rows = ['2026-11-02 17:34:40', 'outside', START, 'CPU 10',
            '1 0 0 100 200 300 0 0 0 2026-11-02 17:44:44',
            '1 0 0 100 200 300 0 0 0 2026-11-02 17:45:00', 'outside',
            '2026-11-02 17:40:00', 'inside late block']
    events = stream(rows)
    chunks = [e for e in events if e['kind'] == 'chunk']
    assert chunks[0]['line_numbers'] == [3, 4, 5, 8, 9]
    assert events[-1]['lines'] == 5 and events[-1]['total'] == 9
    assert events[-1]['observed_end'] == END


def test_pidstat_date_inheritance_and_midnight():
    events = list(stream_time_range(['2026-11-02 23:59:50', '23:59:59 0 etcd', '00:00:01 0 etcd', '00:00:05 0 etcd'],
                                   '2026-11-02 23:59:59', '2026-11-03 00:00:01'))
    assert events[0]['line_numbers'] == [2, 3]
    assert events[-1]['observed_end'] == '2026-11-03 00:00:01'


def test_no_match_is_complete_empty_window_but_no_timestamp_is_error():
    events = stream(['2026-11-02 17:00:00', 'outside'])
    assert len(events) == 1 and events[0]['kind'] == 'done'
    assert events[0]['lines'] == 0 and events[0]['bytes'] == 0
    assert events[0]['truncated'] is False and events[0]['note']
    with pytest.raises(ValueError, match='timestamp'):
        stream(['CPU 10', 'no date'])


def test_over_limit_raises_without_done_after_already_emitted_chunks():
    generator = stream_time_range([START] + ['x' * 300] * 100, START, END, chunk_bytes=500, max_bytes=2000)
    events = []
    with pytest.raises(ValueError, match='No truncated file accepted'):
        for event in generator: events.append(event)
    assert events and all(e['kind'] != 'done' for e in events)


def test_oversized_line_rejected_instead_of_shortened():
    rows = bounded_stream_lines(io.BytesIO((START + '\n').encode() + b'x' * 70000 + b'\n'))
    with pytest.raises(ValueError, match='64KiB'):
        stream(rows)
    with pytest.raises(ValueError, match='64KiB'):
        stream([START, 'x' * 70000])


def test_encoded_control_line_rejected_if_it_cannot_fit_one_event():
    with pytest.raises(ValueError, match='128KiB'):
        stream([START, '\x00' * 30000])


def test_embedded_programs_compile_and_parser_is_identical():
    namespace = {}
    exec(_PARSER_SOURCE + _STREAM_SOURCE, namespace)
    assert list(namespace['stream_time_range']([START, 'CPU 10'], START, END)) == stream([START, 'CPU 10'])
    compile('REQUEST={}\n' + _PARSER_SOURCE + _STREAM_SOURCE + _TARGET_SOURCE, 'target', 'exec')
    compile('REQUEST={}\n' + _RELAY_SOURCE, 'relay', 'exec')


@pytest.mark.parametrize('ip,name,start,end', [
    ('not-ip', 'top.log', START, END), ('10.0.0.1', '../secret.log', START, END),
    ('10.0.0.1', 'top.log', '', END), ('10.0.0.1', 'top.log', END, START),
])
def test_invalid_request_emits_error_before_connect(ip,name,start,end):
    events = list(iter_wire_range(ip,{},name,start,end))
    assert len(events) == 1 and events[0]['kind'] == 'error'

class _Out:
    def __init__(self, events):
        self.events = iter(events)
    def readline(self, limit):
        assert limit == MAX_EVENT_BYTES + 1
        try:return (json.dumps(next(self.events),ensure_ascii=False)+'\n').encode('utf-8')
        except StopIteration:return b''


class _In:
    def __init__(self):self.channel=self
    def write(self, program):self.program=program
    def shutdown_write(self):pass


class _SSH:
    def __init__(self, events):self.events=events;self.closed=False;self.stdin=_In()
    def set_missing_host_key_policy(self, policy):pass
    def connect(self, **kwargs):self.connection=kwargs
    def exec_command(self, command, timeout):
        self.command=command
        return self.stdin,_Out(self.events),None
    def close(self):self.closed=True


def test_remote_iterator_consumes_chunks_without_whole_file_read(monkeypatch):
    import paramiko
    source=stream([START,'value',END,'last'])
    ssh=_SSH(source)
    monkeypatch.setattr(paramiko,'SSHClient',lambda:ssh)
    found=list(iter_wire_range('10.0.0.1',{'username':'sample'},'top.log',START,END))
    assert found==source
    assert ssh.closed
    assert 'python3 -u -' in ssh.command
    assert "stream_time_range" in ssh.stdin.program
    assert "cfg.get('password')" in ssh.stdin.program


def test_remote_incomplete_stream_is_not_accepted(monkeypatch):
    import paramiko
    ssh=_SSH([{'kind':'chunk','lines':[START],'line_numbers':[1]}])
    monkeypatch.setattr(paramiko,'SSHClient',lambda:ssh)
    found=list(iter_wire_range('10.0.0.1',{},'top.log',START,END))
    assert [x['kind'] for x in found]==['chunk','error']
    assert 'without complete' in found[-1]['error']
    assert ssh.closed


def test_remote_mismatched_metadata_is_rejected(monkeypatch):
    import paramiko
    events=stream([START,'value'])
    events[-1]['bytes']+=1
    ssh=_SSH(events)
    monkeypatch.setattr(paramiko,'SSHClient',lambda:ssh)
    found=list(iter_wire_range('10.0.0.1',{},'top.log',START,END))
    assert found[-1]['kind']=='error'
    assert not any(x['kind']=='done' for x in found)


def test_remote_original_line_order_is_checked(monkeypatch):
    import paramiko
    events=[{'kind':'chunk','lines':[START,'value'],'line_numbers':[2,1]}]
    ssh=_SSH(events)
    monkeypatch.setattr(paramiko,'SSHClient',lambda:ssh)
    found=list(iter_wire_range('10.0.0.1',{},'top.log',START,END))
    assert len(found)==1 and found[0]['kind']=='error'
    assert 'out-of-order' in found[0]['error']
