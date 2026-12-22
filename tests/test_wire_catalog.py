"""日志内容时间范围与写入状态测试。作者：连茂森（AI）。"""
from __future__ import annotations

import io
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from pucaibot.services.puc_version.wire_catalog import (
    _CATALOG_SOURCE, _PARSER_SOURCE, _TARGET_SOURCE, _RELAY_SOURCE,
    _catalog_namespace, catalog_directory, inspect_file, scan_log_times, writable_log_files,
)


def fake_proc(tmp_path, filename, flags='0102001'):
    proc = tmp_path / 'proc'
    (proc / '123' / 'fd').mkdir(parents=True, exist_ok=True)
    (proc / '123' / 'fdinfo').mkdir(parents=True, exist_ok=True)
    (proc / '123' / 'fd' / '4').hardlink_to(filename)
    (proc / '123' / 'fdinfo' / '4').write_text('pos:\t0\nflags:\t' + flags + '\n', encoding='ascii')
    return proc


def test_log_time_range_uses_content_not_filename_or_modification_time(tmp_path):
    log = tmp_path / 'top_20200101_000000.log'
    log.write_text('2026-11-02 17:34:44\nheader\n2026-11-02 17:44:44\nend\n', encoding='utf-8')
    os.utime(log, (1000000000, 1000000000))
    result = inspect_file(log.name, tmp_path, tmp_path / 'missing-proc')
    assert result['range_status'] == 'ready'
    assert result['start_time'] == '2026-11-02 17:34:44'
    assert result['end_time'] == '2026-11-02 17:44:44'
    assert not result['sampling']
    assert result['mtime'] == 1000000000


def test_quick_catalog_does_not_parse_content_and_identifies_writable_handles(tmp_path):
    directory = tmp_path / 'logs'; directory.mkdir()
    active = directory / 'active.log'; active.write_text('no timestamp needed for quick list')
    archived = directory / 'archived.log.zst'; archived.write_bytes(b'not a valid zstd file')
    closed = directory / 'closed.log'; closed.write_text('not a timestamp')
    (directory / 'secret.txt').write_text('excluded')
    proc = fake_proc(tmp_path, active)
    result = catalog_directory(directory, proc)
    assert result['present'] and result['running']
    indexed = {r['name']: r for r in result['files']}
    assert set(indexed) == {'active.log', 'closed.log', 'archived.log.zst'}
    assert indexed['active.log']['sampling']
    assert all(x['range_status'] == 'pending' and not x['start_time'] for x in indexed.values())
    assert not indexed['closed.log']['sampling'] and not indexed['archived.log.zst']['sampling']
    assert indexed['active.log']['fingerprint'] and indexed['active.log']['identity']


def test_read_only_descriptor_is_not_sampling(tmp_path):
    log = tmp_path / 'read.log'; log.write_text('2026-11-02 17:34:44\n')
    proc = fake_proc(tmp_path, log, flags='0100000')
    assert writable_log_files([log], proc) == set()
    assert not inspect_file(log.name, tmp_path, proc)['sampling']


def test_sampling_file_has_start_but_no_end(tmp_path):
    log = tmp_path / 'active.log'; log.write_text('2026-11-02 17:34:44\n2026-11-02 17:44:44\n')
    proc = fake_proc(tmp_path, log)
    result = inspect_file(log.name, tmp_path, proc)
    assert result['sampling'] and result['range_status'] == 'ready'
    assert result['start_time'] == '2026-11-02 17:34:44' and result['end_time'] == ''


def test_zstd_is_parsed_from_decompressed_log_and_never_sampling(tmp_path,monkeypatch):
    log = tmp_path / 'archive.log.zst'; log.write_bytes(b'compressed bytes')
    proc = fake_proc(tmp_path, log)
    data = b'2026-10-28 23:59:50\nLinux host\n23:59:59 0 1584 etcd\n00:00:05 0 1584 etcd\n'
    calls = []
    class Process:
        def __init__(self,args,**kwargs):self.stdout=io.BytesIO(data);calls.append(args)
        def wait(self,**kwargs):return 0
        def poll(self):return 0
    monkeypatch.setattr(_catalog_namespace['shutil'], 'which', lambda name: '/usr/bin/zstd')
    monkeypatch.setattr(_catalog_namespace['subprocess'], 'Popen', Process)
    result = inspect_file(log.name,tmp_path,proc)
    assert result['range_status'] == 'ready' and not result['sampling']
    assert result['start_time'] == '2026-10-28 23:59:50'
    assert result['end_time'] == '2026-10-29 00:00:05'
    assert calls == [['/usr/bin/zstd','-dc','--',str(log)]]


def test_missing_zstd_reports_error_without_fabricated_times(tmp_path,monkeypatch):
    log = tmp_path / 'archive.log.zst'; log.write_bytes(b'compressed')
    monkeypatch.setattr(_catalog_namespace['shutil'],'which',lambda name:None)
    result = inspect_file(log.name,tmp_path,tmp_path/'no-proc')
    assert result['range_status']=='error' and 'zstd' in result['error']
    assert not result['start_time'] and not result['end_time']


def test_failed_decompression_does_not_publish_range(tmp_path,monkeypatch):
    log = tmp_path/'archive.log.zst';log.write_bytes(b'compressed')
    class Process:
        stdout=io.BytesIO(b'2026-11-02 17:34:44\n')
        def __init__(self,*a,**k):pass
        def wait(self,**kwargs):return 1
        def poll(self):return 1
    monkeypatch.setattr(_catalog_namespace['shutil'],'which',lambda _: '/usr/bin/zstd')
    monkeypatch.setattr(_catalog_namespace['subprocess'],'Popen',Process)
    result=inspect_file(log.name,tmp_path,tmp_path/'proc')
    assert result['range_status']=='error' and not result['end_time']


def test_vmstat_tail_time_and_embedded_payload_are_distinguished():
    source = [
        '0 0 0 1024 0 0 0 0 0 2026-11-02 17:34:44',
        'payload {"time":"2027-12-31 23:59:59"}',
        '0 0 0 1024 0 0 0 0 0 2026-11-02 17:44:44',
    ]
    result = scan_log_times(source)
    assert result['start_time']=='2026-11-02 17:34:44'
    assert result['end_time']=='2026-11-02 17:44:44'


def test_active_growth_during_scan_has_no_end(tmp_path,monkeypatch):
    log=tmp_path/'growing.log';log.write_text('2026-11-02 17:34:44\n')
    original=_catalog_namespace['scan_log_times']
    def scan(source,seconds,**kwargs):
        result=original(source,seconds,**kwargs)
        with log.open('a') as output:output.write('2026-11-02 17:44:44\n')
        return result
    monkeypatch.setitem(_catalog_namespace,'scan_log_times',scan)
    result=inspect_file(log.name,tmp_path,tmp_path/'proc')
    assert result['sampling'] and result['end_time']==''


def test_symlink_outside_directory_excluded_and_rejected(tmp_path,monkeypatch):
    directory=tmp_path/'logs';directory.mkdir()
    outside=tmp_path/'outside.log';outside.write_text('2026-11-02 17:34:44\n')
    link=directory/'link.log';link.write_text('2026-11-02 17:34:44\n')
    original=Path.is_symlink
    monkeypatch.setattr(Path,'is_symlink',lambda path: path == link or original(path))
    assert catalog_directory(directory,tmp_path/'proc')['files']==[]
    with pytest.raises(FileNotFoundError):inspect_file('link.log',directory,tmp_path/'proc')


@pytest.mark.parametrize('name',['../secret.log','log.txt','a/b.log','bad.log;id','-x.log','a..log'])
def test_filename_validation(name,tmp_path):
    with pytest.raises(ValueError):inspect_file(name,tmp_path,tmp_path/'proc')


def test_unknown_timestamp_is_explicit(tmp_path):
    log=tmp_path/'unknown.log';log.write_text('no sampling time\n')
    result=inspect_file(log.name,tmp_path,tmp_path/'proc')
    assert result['range_status']=='error' and not result['start_time']


def test_embedded_programs_compile_without_project_dependencies():
    compile('REQUEST={}\n'+_PARSER_SOURCE+_CATALOG_SOURCE+_TARGET_SOURCE,'target','exec')
    compile('REQUEST={}\n'+_RELAY_SOURCE,'relay','exec')

def test_active_start_scan_does_not_consume_entire_file():
    def source():
        yield 'preamble without timestamp'
        yield '2026-11-02 17:34:44'
        raise AssertionError('active file needs only first timestamp')
    result=scan_log_times(source(),start_only=True)
    assert result['start_time']=='2026-11-02 17:34:44'
    assert result['sampled_lines']==2


def test_scan_timeout_reports_error_not_guessed_time(monkeypatch):
    ticks=iter([0,200])
    monkeypatch.setattr(_catalog_namespace['time'],'monotonic',lambda:next(ticks))
    with pytest.raises(TimeoutError):
        scan_log_times(['2026-11-02 17:34:44'],scan_seconds=120)


def test_quick_catalog_sorts_sampling_suffix_across_types_and_compression(tmp_path):
    names=['ztype_20261101_230000.log','atype_20261102_090000.log.zst','btype_20261102_080000.log','unknown.log']
    for i,name in enumerate(names):
        path=tmp_path/name;path.write_text('metadata only',encoding='utf-8')
        os.utime(path,(100000+i,100000+i))
    result=catalog_directory(tmp_path,tmp_path/'missing-proc')
    assert [x['name'] for x in result['files']]==[names[1],names[2],names[0],names[3]]
