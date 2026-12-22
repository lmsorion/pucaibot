"""日志包元数据持久化、搜索和所有者隔离。作者：连茂森（AI）。"""
from __future__ import annotations

import importlib
import json
import sqlite3

import pytest

from pucaibot.common.errors import AppError
from pucaibot.services.log_packages import repo


@pytest.fixture
def database(tmp_path, monkeypatch):
    path = tmp_path / 'nested' / 'packages.sqlite3'
    monkeypatch.setenv('LOG_PACKAGE_DB', str(path))
    monkeypatch.setenv('LEGACY_AIBOT_CONFIG', str(tmp_path / 'not-configured.toml'))
    return path


def package(package_id='first', owner='alice', **changes):
    return {'id': package_id, 'owner_id': owner, 'filename': '现场监控.zip',
            'description': '客户现场性能排查', 'source_host': 'outside-host',
            'ftp_key': 'monitor-logs/' + package_id + '/original.zip', 'size': 125,
            **changes}


def test_create_roundtrips_archive_and_member_metadata(database):
    files = [{'member_id': 'member-1', 'name': 'top.log', 'member_name': 'folder/top.log.zst',
              'ftp_key': 'monitor-logs/first/files/member-1.log', 'size': 25,
              'start_time': '2026-11-02 10:00:00', 'end_time': '2026-11-02 10:10:00',
              'range_status': 'ready'}]
    created = repo.create(package(files=files, status='ready', sha256='abc123'))
    assert created['id'] == 'first'
    assert created['owner_id'] == 'alice'
    assert created['files'] == files
    assert created['size'] == 125
    assert created['created_at'] and created['updated_at']
    assert repo.get('first', 'alice') == created
    # Neither storing nor reading metadata mutates the caller's objects.
    files[0]['size'] = 999
    assert repo.get('first', 'alice')['files'][0]['size'] == 25


def test_create_generates_id_when_missing(database):
    row = package(); row.pop('id')
    created = repo.create(row)
    assert len(created['id']) == 32
    assert created['status'] == 'uploading'


def test_sqlite_metadata_survives_module_reload_and_new_connection(database):
    repo.create(package())
    with sqlite3.connect(database) as conn:
        assert conn.execute('SELECT filename FROM monitor_log_packages').fetchone()[0] == '现场监控.zip'
    reloaded = importlib.reload(repo)
    assert reloaded.get('first', 'alice')['source_host'] == 'outside-host'
    assert reloaded.list_packages('alice')['total'] == 1


def test_update_uses_whitelisted_fields_and_preserves_identity(database):
    original = repo.create(package())
    updated = repo.update('first', 'alice', {'status': 'ready', 'description': '已解压', 'files': [{'name': 'vmstat.log'}]})
    assert updated['status'] == 'ready'
    assert updated['description'] == '已解压'
    assert updated['files'] == [{'name': 'vmstat.log'}]
    assert updated['created_at'] == original['created_at']
    assert updated['updated_at'] >= original['updated_at']
    assert repo.update('first', 'alice', {}) == updated
    for forbidden in ({'owner_id': 'bob'}, {'id': 'other'}, {'created_at': 'old'}, {'unknown': 'x'}):
        with pytest.raises(AppError) as exc:
            repo.update('first', 'alice', forbidden)
        assert exc.value.name == 'invalid_argument'


def test_every_read_and_update_is_scoped_to_owner(database):
    repo.create(package())
    repo.create(package('second', 'bob', filename='other.zip'))
    assert repo.list_packages('alice')['total'] == 1
    assert repo.list_packages('bob')['items'][0]['id'] == 'second'
    for call in (lambda: repo.get('first', 'bob'), lambda: repo.update('first', 'bob', {'status': 'ready'})):
        with pytest.raises(AppError) as exc:
            call()
        assert exc.value.name == 'not_found'
    assert repo.get('first', 'alice')['status'] == 'uploading'
    with pytest.raises(AppError):
        repo.list_packages('')


def test_search_matches_filename_description_host_and_member_name(database):
    repo.create(package('one', filename='north.zip', description='北区客户', source_host='node-alpha', files=[{'member_name': 'nested/top-special.log'}]))
    repo.create(package('two', filename='south.zip', description='南区客户', source_host='node-beta'))
    for query in ('north.zip', '北区', 'node-alpha', 'top-special.log'):
        found = repo.list_packages('alice', query)
        assert found['total'] == 1
        assert found['items'][0]['id'] == 'one'
    assert repo.list_packages('alice', 'NODE-ALPHA')['total'] == 1
    assert repo.list_packages('alice', "' OR 1=1 --")['total'] == 0


def test_search_treats_wildcard_characters_literally(database):
    repo.create(package('wild', filename='monitor_%!_2026.zip'))
    repo.create(package('plain', filename='plain.zip'))
    assert repo.list_packages('alice', '%')['total'] == 1
    assert repo.list_packages('alice', '_%')['items'][0]['id'] == 'wild'
    assert repo.list_packages('alice', '!')['total'] == 1


def test_pagination_is_deterministic_and_clamps_out_of_range_page(database):
    for index in range(45):
        repo.create(package('id-%02d' % index, filename='batch-%02d.zip' % index))
    first = repo.list_packages('alice')
    second = repo.list_packages('alice', page=2)
    third = repo.list_packages('alice', page=3)
    assert first['total'] == 45 and first['total_pages'] == 3
    assert len(first['items']) == len(second['items']) == 20
    assert len(third['items']) == 5
    assert not {x['id'] for x in first['items']} & {x['id'] for x in second['items']}
    assert first['items'][0]['id'] == 'id-44'
    assert repo.list_packages('alice', page=100)['page'] == 3
    assert repo.list_packages('nobody')['total_pages'] == 1
    for kwargs in ({'page': 0}, {'page': True}, {'page_size': 0}, {'page_size': 101}):
        with pytest.raises(AppError):
            repo.list_packages('alice', **kwargs)


@pytest.mark.parametrize('key', ['https://example.com/file.zip', 'ftp://remote/file.zip', '/etc/file.zip', '../file.zip', 'a/../file.zip', 'a\\file.zip', 'a//file.zip', 'a/./file.zip'])
def test_ftp_object_key_cannot_be_url_or_escape_path(database, key):
    with pytest.raises(AppError):
        repo.create(package(ftp_key=key))
    assert repo.list_packages('alice')['total'] == 0


@pytest.mark.parametrize('changes', [
    {'size': -1}, {'size': True}, {'size': 1.2}, {'files': None},
    {'files': [{'ftp_key': 'https://remote/member.log'}]},
    {'files': [{'size': -1}]}, {'files': [{'value': float('nan')}]},
    {'filename': ''}, {'status': ''},
])
def test_invalid_metadata_is_rejected_before_storage(database, changes):
    with pytest.raises(AppError):
        repo.create(package(**changes))
    assert repo.list_packages('alice')['total'] == 0


def test_duplicate_package_id_does_not_overwrite_existing_owner(database):
    repo.create(package())
    with pytest.raises(AppError) as exc:
        repo.create(package(owner='bob'))
    assert exc.value.name == 'conflict'
    assert repo.get('first', 'alice')['owner_id'] == 'alice'
    assert repo.list_packages('bob')['total'] == 0


def test_production_connection_failure_never_falls_back_to_sqlite(database, tmp_path, monkeypatch):
    config = tmp_path / 'production.toml'; config.write_text('[storage.postgres]\nschema="puc_aibot"\n')
    monkeypatch.setenv('LEGACY_AIBOT_CONFIG', str(config))
    def fail():
        raise OSError('postgres offline')
    monkeypatch.setattr(repo, '_pg', fail)
    with pytest.raises(AppError) as exc:
        repo.create(package())
    assert exc.value.name == 'unavailable'
    assert not database.exists()


def test_pg_ddl_is_only_new_idempotent_table_and_index():
    ddl = '\n'.join(repo._DDL)
    assert 'CREATE TABLE IF NOT EXISTS puc_aibot.monitor_log_packages' in ddl
    assert 'CREATE INDEX IF NOT EXISTS' in ddl
    assert 'JSONB' in ddl and 'owner_id' in ddl
    assert 'DROP ' not in ddl
    assert "ALTER TABLE puc_aibot.monitor_log_packages" in ddl
    assert "ADD COLUMN IF NOT EXISTS last_analysis_id TEXT NOT NULL DEFAULT ''" in ddl


def test_last_analysis_id_persists_and_is_owner_scoped(database):
    created = repo.create(package())
    assert created['last_analysis_id'] == ''
    first_task = 'a' * 32
    updated = repo.update('first', 'alice', {'last_analysis_id': first_task})
    assert updated['last_analysis_id'] == first_task
    reloaded = importlib.reload(repo)
    assert reloaded.get('first', 'alice')['last_analysis_id'] == first_task
    assert reloaded.list_packages('alice', '现场')['items'][0]['last_analysis_id'] == first_task
    with pytest.raises(AppError):
        reloaded.update('first', 'bob', {'last_analysis_id': 'b' * 32})
    assert reloaded.get('first', 'alice')['last_analysis_id'] == first_task
    assert reloaded.update('first', 'alice', {'last_analysis_id': ''})['last_analysis_id'] == ''


def test_create_can_register_existing_last_analysis_id(database):
    task = 'c' * 32
    created = repo.create(package(last_analysis_id=task))
    assert created['last_analysis_id'] == task
    assert repo.get('first', 'alice')['last_analysis_id'] == task


def test_sqlite_migrates_existing_table_without_last_analysis_id(database):
    database.parent.mkdir(parents=True, exist_ok=True)
    old_ddl = repo._SQLITE_DDL[0].replace("        last_analysis_id TEXT NOT NULL DEFAULT '',\n", '')
    assert 'last_analysis_id' not in old_ddl
    with sqlite3.connect(database) as conn:
        conn.execute(old_ddl)
        conn.execute('INSERT INTO monitor_log_packages (id,owner_id,filename,created_at,updated_at) VALUES (?,?,?,?,?)',
                     ('legacy', 'alice', 'old.zip', '2026-11-02T00:00:00+00:00', '2026-11-02T00:00:00+00:00'))
    loaded = repo.get('legacy', 'alice')
    assert loaded['filename'] == 'old.zip' and loaded['last_analysis_id'] == ''
    repo.update('legacy', 'alice', {'last_analysis_id': 'd' * 32})
    assert repo.get('legacy', 'alice')['last_analysis_id'] == 'd' * 32
    assert repo.list_packages('alice')['total'] == 1
