"""作者：连茂森（AI）。指定日志包清理的最小范围与幂等性测试，不访问真实FTP。"""
from __future__ import annotations

from ftplib import error_perm
from pathlib import Path
import posixpath
from types import SimpleNamespace
import pytest

from pucaibot.common.errors import AppError
from pucaibot.services.frs import monitor_cleanup as cleanup
from pucaibot.services.frs import ftp as storage

PACKAGE = 'a' * 32
OTHER = 'b' * 32
BASE = '/pucaibot/monitor-packages/' + PACKAGE


class FakeFtp:
    def __init__(self, entries=None, *, denied=None, unsupported=False):
        self.entries = {'/':'dir','/pucaibot':'dir','/pucaibot/monitor-packages':'dir'}
        self.entries.update(entries or {})
        self.denied = denied or set()
        self.unsupported = unsupported
        self.deleted = []
        self.removed = []
        self.closed = False
        self.listed = []

    def mlsd(self, path):
        self.listed.append(path)
        if self.unsupported:
            raise error_perm('502 MLSD is not supported')
        if path in self.denied:
            raise error_perm('550 Permission denied')
        if self.entries.get(path) != 'dir':
            raise error_perm('550 Directory unavailable')
        return [(posixpath.basename(name),{'type':kind}) for name,kind in self.entries.items()
                if name != path and posixpath.dirname(name)==path]

    def retrlines(self, cmd, callback):
        path=cmd.removeprefix('LIST ')
        self.listed.append(path)
        if path in self.denied:
            raise error_perm('550 Permission denied')
        if self.entries.get(path) != 'dir':
            raise error_perm('550 Directory unavailable')
        callback('total 0')
        for name,kind in list(self.entries.items()):
            if name==path or posixpath.dirname(name)!=path:continue
            char={'dir':'d','file':'-','link':'l'}.get(kind,'?')
            callback(char+'rwxr-xr-x 1 user group 0 Nov 3 10:00 '+posixpath.basename(name))

    def delete(self, path):
        if path in self.denied:raise error_perm('550 Permission denied')
        if path not in self.entries:raise error_perm('550 Not found')
        assert self.entries[path]=='file'
        self.deleted.append(path);self.entries.pop(path)

    def rmd(self,path):
        if path in self.denied:raise error_perm('550 Permission denied')
        if path not in self.entries:raise error_perm('550 Not found')
        if any(p!=path and posixpath.dirname(p)==path for p in self.entries):
            raise error_perm('550 Directory not empty')
        self.removed.append(path);self.entries.pop(path)

    def close(self):self.closed=True


def remote_entries():
    return {BASE:'dir',BASE+'/original.bin':'file',BASE+'/original.bin.uploading':'file',
            BASE+'/files':'dir',BASE+'/files/0001.log':'file',BASE+'/files/0256.log.uploading':'file',
            '/pucaibot/monitor-packages/'+OTHER:'dir','/pucaibot/monitor-packages/'+OTHER+'/original.bin':'file'}


def live(monkeypatch, connection):
    monkeypatch.setattr(storage,'_live',lambda:SimpleNamespace(ftp_passive=True))
    monkeypatch.setattr(storage,'_connect',lambda *args:connection)


@pytest.mark.parametrize('value',['',None,'../'+PACKAGE,'A'*32,'a'*31,'a'*33,'https://evil','a'*31+'\n'])
def test_invalid_id_never_connects(monkeypatch,value):
    monkeypatch.setattr(storage,'_live',lambda:(_ for _ in ()).throw(AssertionError('No storage lookup')))
    with pytest.raises(AppError) as error:cleanup.delete_monitor_package(value)
    assert error.value.name=='invalid_argument'


@pytest.mark.parametrize('unsupported',[False,True])
def test_remote_only_deletes_checked_package_objects_and_upload_residue(monkeypatch,unsupported):
    connection=FakeFtp(remote_entries(),unsupported=unsupported);live(monkeypatch,connection)
    cleanup.delete_monitor_package(PACKAGE)
    assert connection.closed
    assert set(connection.deleted)=={BASE+'/original.bin',BASE+'/original.bin.uploading',BASE+'/files/0001.log',BASE+'/files/0256.log.uploading'}
    assert connection.removed==[BASE+'/files',BASE]
    assert '/pucaibot/monitor-packages/'+OTHER+'/original.bin' in connection.entries
    assert '/pucaibot/monitor-packages' in connection.entries
    cleanup.delete_monitor_package(PACKAGE)  # already deleted is a success


@pytest.mark.parametrize('kind,name',[('file','unexpected.bin'),('dir','unknown'),('link','original.bin'),('link','files')])
def test_unknown_remote_entries_or_links_reject_before_mutation(monkeypatch,kind,name):
    entries=remote_entries();entries[BASE+'/'+name]=kind
    connection=FakeFtp(entries);live(monkeypatch,connection)
    with pytest.raises(AppError):cleanup.delete_monitor_package(PACKAGE)
    assert not connection.deleted and not connection.removed


@pytest.mark.parametrize('level',['/pucaibot','/pucaibot/monitor-packages',BASE])
def test_remote_directory_symlink_is_not_followed(monkeypatch,level):
    entries=remote_entries();entries[level]='link'
    connection=FakeFtp(entries);live(monkeypatch,connection)
    with pytest.raises(AppError):cleanup.delete_monitor_package(PACKAGE)
    assert not connection.deleted
    assert level not in connection.listed


def test_remote_550_permission_error_is_not_missing_success(monkeypatch):
    connection=FakeFtp(remote_entries(),denied={BASE});live(monkeypatch,connection)
    with pytest.raises(AppError) as error:cleanup.delete_monitor_package(PACKAGE)
    assert error.value.name=='unavailable'
    assert not connection.deleted and connection.closed


def test_remote_delete_permission_failure_preserves_remaining_objects(monkeypatch):
    entries=remote_entries();entries.pop(BASE+'/original.bin.uploading')
    connection=FakeFtp(entries,denied={BASE+'/original.bin'});live(monkeypatch,connection)
    with pytest.raises(AppError):cleanup.delete_monitor_package(PACKAGE)
    assert BASE+'/original.bin' in connection.entries and BASE+'/files/0001.log' in connection.entries


def test_remote_missing_package_or_missing_ancestor_is_idempotent(monkeypatch):
    connection=FakeFtp();live(monkeypatch,connection)
    cleanup.delete_monitor_package(PACKAGE)
    assert not connection.deleted
    connection.entries={'/':'dir'}
    cleanup.delete_monitor_package(PACKAGE)
    assert not connection.deleted


def test_remote_file_disappearing_after_listing_is_idempotent(monkeypatch):
    connection=FakeFtp(remote_entries());live(monkeypatch,connection)
    original=connection.delete
    def deleted_elsewhere(path):
        if path.endswith('0001.log'):
            connection.entries.pop(path,None)
            raise error_perm('550 File unavailable')
        original(path)
    connection.delete=deleted_elsewhere
    cleanup.delete_monitor_package(PACKAGE)
    assert BASE not in connection.entries


def local_setup(tmp_path,monkeypatch):
    monkeypatch.setenv('FRS_TEMP_DIR',str(tmp_path/'frs'))
    monkeypatch.setattr(storage,'_live',lambda:None)
    base=tmp_path/'frs'/'objects'/'pucaibot'/'monitor-packages'/PACKAGE
    (base/'files').mkdir(parents=True)
    (base/'original.bin').write_bytes(b'original')
    (base/'files'/'0001.log').write_bytes(b'member')
    (base/'files'/'0256.log.uploading').write_bytes(b'partial')
    other=base.parent/OTHER;other.mkdir();(other/'original.bin').write_bytes(b'other')
    return base,other


def test_local_cleanup_only_named_files_and_package_directory(tmp_path,monkeypatch):
    base,other=local_setup(tmp_path,monkeypatch)
    cleanup.delete_monitor_package(PACKAGE)
    assert not base.exists() and (other/'original.bin').read_bytes()==b'other'
    assert base.parent.exists()
    cleanup.delete_monitor_package(PACKAGE)


def test_local_unknown_member_refuses_before_deletion(tmp_path,monkeypatch):
    base,other=local_setup(tmp_path,monkeypatch)
    (base/'files'/'unknown.data').write_bytes(b'leave me')
    with pytest.raises(AppError):cleanup.delete_monitor_package(PACKAGE)
    assert (base/'original.bin').exists() and (base/'files'/'0001.log').exists()


def test_local_symlink_is_not_followed(tmp_path,monkeypatch):
    base,other=local_setup(tmp_path,monkeypatch)
    target=base/'files'/'0002.log'
    try:target.symlink_to(other/'original.bin')
    except (NotImplementedError,OSError):pytest.skip('Host cannot create a test symlink')
    with pytest.raises(AppError):cleanup.delete_monitor_package(PACKAGE)
    assert (base/'original.bin').exists() and (other/'original.bin').read_bytes()==b'other'


def test_local_parent_symlink_is_not_followed(tmp_path,monkeypatch):
    monkeypatch.setenv('FRS_TEMP_DIR',str(tmp_path/'frs'))
    monkeypatch.setattr(storage,'_live',lambda:None)
    root=tmp_path/'frs';root.mkdir();outside=tmp_path/'outside';outside.mkdir()
    try:(root/'objects').symlink_to(outside,target_is_directory=True)
    except (NotImplementedError,OSError):pytest.skip('Host cannot create a test symlink')
    with pytest.raises(AppError):cleanup.delete_monitor_package(PACKAGE)
    assert outside.exists()


def test_rpc_client_and_service_delete_local_package(client,tmp_path,monkeypatch):
    base,other=local_setup(tmp_path,monkeypatch)
    from pucaibot.services.frs import client as frs_client
    frs_client.delete_monitor_package(PACKAGE)
    assert not base.exists() and (other/'original.bin').exists()
    frs_client.delete_monitor_package(PACKAGE)
