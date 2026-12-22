"""原文件下载必须流式、有界且校验路径。作者：连茂森（AI）。"""
import io
import json
import stat
from types import SimpleNamespace

import pytest

from pucaibot.services.puc_version import wire_download as download


class Channel:
    def __init__(self, status=0):self.status=status;self.closed=False;self.shutdown=False
    def recv_exit_status(self):return self.status
    def close(self):self.closed=True
    def shutdown_write(self):self.shutdown=True


class BoundedReader:
    def __init__(self,data,channel,short=False):self.data=io.BytesIO(data);self.channel=channel;self.read_sizes=[];self.closed=False;self.short=short
    def readline(self,size):
        assert size>0
        return self.data.readline(size)
    def read(self,size=-1):
        assert 0<size<=download.CHUNK_BYTES,'whole-file or oversized read forbidden'
        self.read_sizes.append(size)
        return self.data.read(min(size,500) if self.short else size)
    def close(self):self.closed=True


class Input:
    def __init__(self,channel):self.channel=channel;self.text='';self.closed=False
    def write(self,text):self.text+=text
    def close(self):self.closed=True


def client_factory(monkeypatch,payload,*,name='sample.log',size=None,header=None,status=0,short=False):
    import paramiko
    channel=Channel(status)
    encoded=(json.dumps({'ok':True,'name':name,'size':len(payload) if size is None else size}).encode()+b'\n') if header is None else header
    stdout=BoundedReader(encoded+payload,channel,short)
    stdin=Input(channel);stderr=BoundedReader(b'',channel)
    class Client:
        closed=False
        def set_missing_host_key_policy(self,policy):pass
        def connect(self,**kwargs):self.connection=kwargs
        def exec_command(self,command,**kwargs):self.command=command;return stdin,stdout,stderr
        def close(self):self.closed=True
    client=Client()
    monkeypatch.setattr(paramiko,'SSHClient',lambda:client)
    return client,stdin,stdout,stderr,channel


@pytest.mark.parametrize('name,payload',[
    ('sample.log',('first\n中文\nlast\n'*5000).encode()),
    ('sample.log.zst',b'\x28\xb5\x2f\xfd\x00\xff\x80\n\r\x00'*20000),
],ids=lambda value:type(value).__name__)
def test_log_and_zst_stream_original_bytes_without_unbounded_reads(monkeypatch,name,payload):
    client,stdin,stdout,stderr,channel=client_factory(monkeypatch,payload,name=name)
    stream=download.open_wire_download('10.8.8.8',{'username':'root','password':'not-printed'},name)
    assert stream.filename==name and stream.size==len(payload)
    parts=list(stream.iter_bytes())
    assert b''.join(parts)==payload and all(len(x)<=download.CHUNK_BYTES for x in parts)
    assert max(stdout.read_sizes)<=download.CHUNK_BYTES
    assert client.closed and stdin.closed and stdout.closed and stderr.closed and channel.closed
    assert stdin.channel.shutdown
    assert '_send_snapshot' in stdin.text


def test_short_reads_are_accumulated_until_declared_size(monkeypatch):
    payload=b'x'*20000
    client_factory(monkeypatch,payload,short=True)
    stream=download.open_wire_download('10.8.8.8',{},'sample.log')
    assert b''.join(stream.iter_bytes())==payload


def test_early_eof_is_failure_and_releases_connection(monkeypatch):
    client,stdin,stdout,stderr,channel=client_factory(monkeypatch,b'partial',size=100000)
    stream=download.open_wire_download('10.8.8.8',{},'sample.log')
    with pytest.raises(RuntimeError,match='短于'):
        list(stream.iter_bytes())
    assert client.closed and channel.closed


def test_nonzero_remote_status_withholds_final_chunk(monkeypatch):
    client,stdin,stdout,stderr,channel=client_factory(monkeypatch,b'payload',status=1)
    stream=download.open_wire_download('10.8.8.8',{},'sample.log')
    with pytest.raises(RuntimeError,match='未正常完成'):
        next(stream.iter_bytes())
    assert client.closed


def test_extra_remote_bytes_reject_complete_file(monkeypatch):
    client_factory(monkeypatch,b'bodyEXTRA',size=4)
    stream=download.open_wire_download('10.8.8.8',{},'sample.log')
    with pytest.raises(RuntimeError,match='超过'):
        list(stream.iter_bytes())


def test_empty_file_and_idempotent_explicit_cancel(monkeypatch):
    client,stdin,stdout,stderr,channel=client_factory(monkeypatch,b'')
    stream=download.open_wire_download('10.8.8.8',{},'sample.log')
    assert list(stream.iter_bytes())==[]
    stream.close();stream.close()
    assert client.closed and channel.closed
    client,stdin,stdout,stderr,channel=client_factory(monkeypatch,b'x'*200000)
    stream=download.open_wire_download('10.8.8.8',{},'sample.log')
    generator=stream.iter_bytes();assert len(next(generator))==download.CHUNK_BYTES
    stream.close();generator.close()
    assert client.closed and stdout.closed


@pytest.mark.parametrize('header,error',[
    (b'{"ok":false,"kind":"not_found","error":"missing"}\n',FileNotFoundError),
    (b'{"ok":false,"kind":"invalid","error":"bad"}\n',ValueError),
    (b'{"ok":false,"kind":"unavailable"}\n',RuntimeError),
    (b'not json\n',RuntimeError),
    (b'x'*4097+b'\n',RuntimeError),
    (b'{"ok":true,"name":"other.log","size":0}\n',RuntimeError),
    (b'{"ok":true,"name":"sample.log","size":-1}\n',RuntimeError),
    (b'{"ok":true,"name":"sample.log","size":true}\n',RuntimeError),
],ids=lambda value:type(value).__name__)
def test_invalid_or_failed_handshake_closes_resources(monkeypatch,header,error):
    client,stdin,stdout,stderr,channel=client_factory(monkeypatch,b'',header=header)
    with pytest.raises(error):download.open_wire_download('10.8.8.8',{},'sample.log')
    assert client.closed and stdin.closed and stdout.closed and stderr.closed and channel.closed


@pytest.mark.parametrize('ip,name',[('invalid','sample.log'),('10.8.8.8','../secret.log'),('10.8.8.8','file.log\r\nX:evil'),('10.8.8.8','file.txt'),('10.8.8.8','/etc/passwd.log')],ids=lambda value:type(value).__name__)
def test_invalid_input_is_rejected_before_ssh(monkeypatch,ip,name):
    import paramiko
    monkeypatch.setattr(paramiko,'SSHClient',lambda:pytest.fail('SSH must not start'))
    with pytest.raises(ValueError):download.open_wire_download(ip,{},name)


class RemoteFile:
    def __init__(self,data,size=None):self.source=io.BytesIO(data);self.size=len(data) if size is None else size;self.closed=False;self.requests=[]
    def stat(self):return SimpleNamespace(st_mode=stat.S_IFREG|0o644,st_size=self.size)
    def read(self,size):
        assert 0<size<=download.CHUNK_BYTES
        self.requests.append(size);return self.source.read(size)
    def close(self):self.closed=True


class Sftp:
    def __init__(self,data,name='sample.log',size=None,mode=None):self.name=name;self.handle=RemoteFile(data,size);self.mode=stat.S_IFREG|0o644 if mode is None else mode;self.normalized=None;self.opens=[]
    def lstat(self,path):
        if path=='/home/wire/topDir':return SimpleNamespace(st_mode=stat.S_IFDIR|0o755)
        if path!='/home/wire/topDir/'+self.name:raise FileNotFoundError(path)
        return SimpleNamespace(st_mode=self.mode,st_size=self.handle.size)
    def normalize(self,path):return self.normalized if self.normalized and path!='/home/wire/topDir' else path
    def open(self,path,mode):self.opens.append((path,mode));return self.handle


@pytest.fixture
def relay():
    ns={};exec(download._RELAY_CORE,ns);return ns


def test_remote_active_file_is_limited_to_open_snapshot_size(relay):
    sftp=Sftp(b'original-appended-later',size=8)
    output=io.BytesIO();transfer={'started':False}
    relay['_send_snapshot'](sftp,'sample.log',output,transfer)
    header,body=output.getvalue().split(b'\n',1)
    assert json.loads(header)['size']==8 and body==b'original'
    assert transfer['started'] and sftp.handle.closed
    assert sftp.opens==[('/home/wire/topDir/sample.log','rb')]


@pytest.mark.parametrize('mode',[stat.S_IFLNK|0o777,stat.S_IFDIR|0o755,stat.S_IFIFO|0o600],ids=lambda value:type(value).__name__)
def test_remote_rejects_symlink_and_nonregular_files(relay,mode):
    sftp=Sftp(b'bad',mode=mode)
    with pytest.raises(ValueError):relay['_open_snapshot'](sftp,'sample.log')
    assert not sftp.opens


def test_remote_rejects_directory_escape_after_normalization(relay):
    sftp=Sftp(b'bad');sftp.normalized='/etc/secret.log'
    with pytest.raises(ValueError):relay['_open_snapshot'](sftp,'sample.log')
    assert not sftp.opens


def test_remote_detects_shrink_after_snapshot_and_does_not_append_error_data(relay):
    sftp=Sftp(b'part',size=100)
    output=io.BytesIO();transfer={'started':False}
    with pytest.raises(RuntimeError):relay['_send_snapshot'](sftp,'sample.log',output,transfer)
    header,body=output.getvalue().split(b'\n',1)
    assert json.loads(header)['size']==100 and body==b'part'
    assert sftp.handle.closed


def test_relay_script_is_valid_python_and_releases_target_resources():
    compile(download._RELAY_SOURCE,'<relay>','exec')
    assert 'for resource in (sftp, ssh)' in download._RELAY_SOURCE and 'resource.close()' in download._RELAY_SOURCE
    assert 'sys.stdout.buffer' in download._RELAY_SOURCE
    assert 'base64' not in download._RELAY_SOURCE


def test_remote_rejects_symlink_swap_after_open_and_closes_handle(relay):
    sftp=Sftp(b'content')
    calls=[]
    original=sftp.lstat
    def changed(path):
        calls.append(path)
        if path!='/home/wire/topDir' and calls.count(path)>1:
            return SimpleNamespace(st_mode=stat.S_IFLNK|0o777,st_size=7)
        return original(path)
    sftp.lstat=changed
    with pytest.raises(ValueError):relay['_open_snapshot'](sftp,'sample.log')
    assert sftp.handle.closed


def test_remote_rejects_symlink_monitoring_directory(relay):
    sftp=Sftp(b'content')
    original=sftp.lstat
    sftp.lstat=lambda path:SimpleNamespace(st_mode=stat.S_IFLNK|0o777) if path=='/home/wire/topDir' else original(path)
    with pytest.raises(ValueError):relay['_open_snapshot'](sftp,'sample.log')
    assert not sftp.opens
