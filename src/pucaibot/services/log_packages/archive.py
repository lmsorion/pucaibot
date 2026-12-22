"""上传监控归档的有界、安全读取。作者：连茂森（AI）。"""
from __future__ import annotations

from contextlib import ExitStack
import gzip
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import struct
import tarfile
import time
import zipfile

from pucaibot.services.puc_version.wire_catalog import scan_log_times
from pucaibot.services.puc_version.wire_range import _parser_namespace

MAX_UPLOAD_BYTES = 512 * 1024 * 1024
MAX_EXPANDED_BYTES = 2 * 1024 * 1024 * 1024
MAX_LOG_BYTES = 512 * 1024 * 1024
MAX_LOG_FILES = 256
MAX_MEMBERS = 4096
MAX_PATH_BYTES = 1024
MAX_METADATA_BYTES = 64 * 1024
MAX_CENTRAL_BYTES = 8 * 1024 * 1024
MAX_SECONDS = 600
CHUNK_BYTES = 64 * 1024
# 作者：连茂森（AI）。zstandard实际解码参数按字节传入，64MiB不是64KiB。
MAX_ZSTD_WINDOW_BYTES = 64 * 1024 * 1024


class _Budget:
    def __init__(self):
        self.used = 0
        self.members = 0
        self.started = time.monotonic()
        self.seen = set()

    def check(self):
        if time.monotonic() - self.started > MAX_SECONDS:
            raise ValueError('日志包处理超过时间限制，请拆分后上传')

    def add(self, size):
        self.check()
        self.used += size
        if self.used > MAX_EXPANDED_BYTES:
            raise ValueError('日志包解压总量超过2GiB限制')

    def member(self, name, directory=False):
        self.check()
        self.members += 1
        if self.members > MAX_MEMBERS:
            raise ValueError('归档成员数量过多')
        safe = _member_name(name, directory)
        if not directory:
            if safe in self.seen:
                raise ValueError('归档包含重复成员路径')
            self.seen.add(safe)
        return safe


class _Counted:
    def __init__(self, source, budget):
        self.source = source
        self.budget = budget

    def read(self, size=-1):
        if size < 0:
            raise ValueError('解压读取必须指定长度')
        self.budget.check()
        blob = self.source.read(size)
        self.budget.add(len(blob))
        return blob


class _Limited:
    def __init__(self, source, remaining):
        self.source = source
        self.remaining = remaining

    def read(self, size=-1):
        if size < 0:
            raise ValueError('归档读取必须指定长度')
        if not self.remaining:
            return b''
        data = self.source.read(min(size, self.remaining))
        if not data:
            raise ValueError('归档内容提前结束')
        self.remaining -= len(data)
        return data

    def readable(self):
        return True


class _Prefixed:
    """解码器需要预读magic时，保留已读前缀并继续有界读取。"""
    def __init__(self, source, prefix):
        self.source = source
        self.prefix = prefix

    def read(self, size=-1):
        if size < 0:
            raise ValueError('解压读取必须指定长度')
        take = self.prefix[:size]
        self.prefix = self.prefix[len(take):]
        if len(take) == size:
            return take
        return take + self.source.read(size - len(take))

    def readable(self):
        return True


class _ZstdFramedReader:
    """检查完整帧边界，避免stream_reader把截断帧静默当作EOF。"""
    def __init__(self, source, budget):
        self.source=source
        self.budget=budget
        self.state='magic'
        self.pending=b''
        self.need=4
        self.remaining=0
        self.frames=0
        self.checksum=False
        self.last=False
        self.single_segment=False
        self.dictionary_size=0
        self.content_size_bytes=0

    def _after_block(self):
        if not self.last:
            self.state='block';self.need=3
        elif self.checksum:
            self.state='checksum';self.need=4
        else:
            self.state='magic';self.need=4

    def _consume(self, data):
        offset=0
        while offset<len(data):
            if self.state in ('data','skip'):
                take=min(self.remaining,len(data)-offset)
                offset+=take;self.remaining-=take
                if self.remaining:
                    continue
                if self.state=='skip':self.state='magic';self.need=4
                else:self._after_block()
                continue
            take=min(self.need-len(self.pending),len(data)-offset)
            self.pending+=data[offset:offset+take];offset+=take
            if len(self.pending)<self.need:
                continue
            value=self.pending;self.pending=b''
            if self.state=='magic':
                magic=int.from_bytes(value,'little')
                if magic==0xFD2FB528:
                    self.frames+=1;self.state='descriptor';self.need=1
                elif 0x184D2A50<=magic<=0x184D2A5F:
                    self.frames+=1;self.state='skip_size';self.need=4
                else:raise ValueError('zstd帧格式损坏')
            elif self.state=='skip_size':
                self.remaining=int.from_bytes(value,'little')
                if self.remaining:self.state='skip'
                else:self.state='magic';self.need=4
            elif self.state=='descriptor':
                flag=value[0]
                if flag&0x18:raise ValueError('zstd帧头保留位无效')
                self.checksum=bool(flag&4)
                self.single_segment=bool(flag&32);fcs=flag>>6
                self.dictionary_size=(0,1,2,4)[flag&3]
                self.content_size_bytes=((1 if self.single_segment else 0),2,4,8)[fcs]
                self.need=(0 if self.single_segment else 1)+self.dictionary_size+self.content_size_bytes
                if self.need:self.state='frame_header'
                else:self.state='block';self.need=3
            elif self.state=='frame_header':
                # 作者：连茂森（AI）。先校验帧声明的窗口，避免分配超过上限才由底层抛英文错误。
                if self.single_segment:
                    header_offset=self.dictionary_size
                    window=int.from_bytes(value[header_offset:header_offset+self.content_size_bytes],'little')
                    if self.content_size_bytes==2:
                        window+=256
                else:
                    descriptor=value[0]
                    base=1 << (10+(descriptor>>3))
                    window=base+(base>>3)*(descriptor&7)
                if window>MAX_ZSTD_WINDOW_BYTES:
                    raise ValueError('zstd解码窗口需要%d字节，超过允许的%d字节（%dMiB）上限，请使用较小窗口重新压缩' %
                                     (window,MAX_ZSTD_WINDOW_BYTES,MAX_ZSTD_WINDOW_BYTES//(1024*1024)))
                self.state='block';self.need=3
            elif self.state=='block':
                header=int.from_bytes(value,'little');kind=(header>>1)&3
                size=header>>3;self.last=bool(header&1)
                if kind==3 or size>128*1024:raise ValueError('zstd数据块头无效')
                self.remaining=1 if kind==1 else size
                if self.remaining:self.state='data'
                else:self._after_block()
            elif self.state=='checksum':
                self.state='magic';self.need=4

    def read(self,size=-1):
        if size<0:raise ValueError('解压读取必须指定长度')
        if not size:return b''
        self.budget.check()
        data=self.source.read(min(size,CHUNK_BYTES))
        if data:self._consume(data)
        elif not self.frames or self.state!='magic' or self.pending:
            raise ValueError('zstd压缩帧被截断，不能发布不完整日志')
        return data

    def readable(self):
        return True


def _member_name(name, directory=False):
    if not isinstance(name, str) or not name or '\x00' in name:
        raise ValueError('归档成员路径无效')
    text = name.replace('\\', '/')
    if text.startswith('/') or re.match(r'^[A-Za-z]:', text):
        raise ValueError('归档包含绝对路径')
    parts = text.split('/')
    if '..' in parts or any(':' in item for item in parts):
        raise ValueError('归档包含越界路径')
    parts = [item for item in parts if item not in ('', '.')]
    if not parts and directory:
        return '.'
    if not parts or len(parts) > 64:
        raise ValueError('归档成员路径无效')
    safe = '/'.join(parts)
    try:
        length = len(safe.encode('utf-8'))
    except UnicodeError as exc:
        raise ValueError('归档文件名编码无效') from exc
    if length > MAX_PATH_BYTES:
        raise ValueError('归档成员路径过长')
    return safe



def _format(filename):
    text = str(filename or '').lower()
    if text.endswith('.tar.zst'):
        return 'tar', 'zst'
    if text.endswith(('.tar.gz', '.tgz')):
        return 'tar', 'gz'
    if text.endswith('.tar'):
        return 'tar', None
    if text.endswith('.zip'):
        return 'zip', None
    if text.endswith('.log.gz'):
        return 'single', 'gz'
    if text.endswith('.zst'):
        return 'single', 'zst'
    raise ValueError('支持.zip、.tar、.tar.gz、.tgz、.tar.zst、.log.gz和.zst日志包')



def _log_kind(name):
    lowered = name.lower()
    if lowered.endswith('.log.zst'):
        return 'zst'
    if lowered.endswith('.log.gz'):
        return 'gz'
    if lowered.endswith('.log'):
        return 'plain'
    return None



def _log_name(member):
    name = PurePosixPath(member).name
    if name.lower().endswith('.zst'):
        name = name[:-4]
    elif name.lower().endswith('.gz'):
        name = name[:-3]
    return name if name.lower().endswith('.log') else name + '.log'



def _decoder(source, compression, budget, stack):
    # Nested compression is independently charged, in addition to its container bytes.
    prefix = _read_exact(source, 4, allow_eof=True)
    wrapped = _Prefixed(source, prefix)
    if compression == 'gz':
        if not prefix.startswith(b'\x1f\x8b'):
            raise ValueError('文件扩展名与gzip压缩格式不符')
        decoder = stack.enter_context(gzip.GzipFile(fileobj=wrapped, mode='rb'))
    else:
        if prefix != b'\x28\xb5\x2f\xfd' and not (len(prefix) == 4 and 0x184D2A50 <= int.from_bytes(prefix, 'little') <= 0x184D2A5F):
            raise ValueError('文件扩展名与zstd压缩格式不符')
        try:
            import zstandard
        except ImportError as exc:
            raise ValueError('服务器缺少zstandard依赖，暂不能处理zst日志包') from exc
        decoder = stack.enter_context(zstandard.ZstdDecompressor(max_window_size=MAX_ZSTD_WINDOW_BYTES).stream_reader(_ZstdFramedReader(wrapped,budget), read_across_frames=True, closefd=False))
    return _Counted(decoder, budget)



def _read_exact(source, size, allow_eof=False):
    chunks = []
    remaining = size
    while remaining:
        data = source.read(remaining)
        if not data:
            if allow_eof:
                break
            raise ValueError('归档数据不完整')
        chunks.append(data)
        remaining -= len(data)
    return b''.join(chunks)



def _drain(source):
    while source.read(CHUNK_BYTES):
        pass



def _save_log(source, member, output_dir, results, budget):
    if len(results) >= MAX_LOG_FILES:
        raise ValueError('日志包中监控文件超过256份')
    target = output_dir / ('%04d.log' % (len(results) + 1))
    digest = hashlib.sha256()
    size = 0
    with target.open('xb') as output:
        while True:
            budget.check()
            blob = source.read(CHUNK_BYTES)
            if not blob:
                break
            size += len(blob)
            if size > MAX_LOG_BYTES:
                raise ValueError('单份解压日志超过512MiB限制')
            digest.update(blob)
            output.write(blob)
    metadata = {'member_name': member, 'name': _log_name(member), 'path': str(target),
                'size': size, 'sha256': digest.hexdigest(), 'start_time': '', 'end_time': '',
                'range_status': 'ready', 'error': ''}
    try:
        # The bounded reader scans physical lines without loading long log rows into memory.
        with target.open('rb') as handle:
            metadata.update(scan_log_times(_parser_namespace['bounded_lines'](handle), scan_seconds=max(1, MAX_SECONDS - (time.monotonic() - budget.started))))
    except (ValueError, TimeoutError) as exc:
        metadata.update(range_status='error', error=str(exc)[:500])
    results.append(metadata)
    budget.check()



def _consume_member(source, name, output_dir, results, budget):
    kind = _log_kind(name)
    if kind is None:
        _drain(source)
        return
    with ExitStack() as stack:
        reader = _decoder(source, kind, budget, stack) if kind in ('gz', 'zst') else source
        _save_log(reader, name, output_dir, results, budget)
    # Ensure the enclosing member reaches EOF so CRC and container bounds are checked.
    _drain(source)



def _zip_limits(path):
    # Refuse huge central directories before ZipFile allocates its complete index.
    with path.open('rb') as stream:
        magic = stream.read(4)
        if magic not in (b'PK\x03\x04', b'PK\x05\x06', b'PK\x07\x08'):
            raise ValueError('文件扩展名与ZIP归档格式不符')
        size = path.stat().st_size
        stream.seek(max(0, size - 65557))
        tail = stream.read(65557)
    marker = tail.rfind(b'PK\x05\x06')
    if marker < 0 or len(tail) - marker < 22:
        raise ValueError('ZIP目录不完整')
    record = struct.unpack('<4s4H2LH', tail[marker:marker + 22])
    if record[1] or record[2] or record[3] != record[4]:
        raise ValueError('不支持分卷ZIP归档')
    if record[4] > MAX_MEMBERS or record[5] > MAX_CENTRAL_BYTES:
        raise ValueError('ZIP成员或目录数量过大')



def _zip(path, output_dir, results, budget):
    _zip_limits(path)
    try:
        with zipfile.ZipFile(path) as archive:
            members = archive.infolist()
            total = 0
            for member in members:
                directory = member.is_dir()
                budget.member(member.filename, directory)
                if member.flag_bits & 1:
                    raise ValueError('不支持加密ZIP日志包')
                mode = member.external_attr >> 16
                if stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR):
                    raise ValueError('归档不允许符号链接或特殊文件')
                if not directory:
                    total += member.file_size
                    if total > MAX_EXPANDED_BYTES:
                        raise ValueError('日志包解压总量超过2GiB限制')
                    if _log_kind(member.filename) == 'plain' and member.file_size > MAX_LOG_BYTES:
                        raise ValueError('单份解压日志超过512MiB限制')
            for member in members:
                budget.check()
                if member.is_dir():
                    continue
                safe = _member_name(member.filename)
                with archive.open(member) as stream:
                    _consume_member(_Counted(stream, budget), safe, output_dir, results, budget)
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError) as exc:
        raise ValueError('ZIP日志包损坏或压缩方式不受支持') from exc



def _pax(blob):
    values = {}
    offset = 0
    while offset < len(blob):
        separator = blob.find(b' ', offset)
        if separator < 0:
            raise ValueError('PAX元数据损坏')
        try:
            length = int(blob[offset:separator])
        except ValueError as exc:
            raise ValueError('PAX元数据长度无效') from exc
        if length <= separator - offset + 2 or offset + length > len(blob):
            raise ValueError('PAX元数据长度无效')
        record = blob[separator + 1:offset + length]
        if not record.endswith(b'\n') or b'=' not in record:
            raise ValueError('PAX元数据格式无效')
        key, value = record[:-1].split(b'=', 1)
        try:
            key, value = key.decode('utf-8'), value.decode('utf-8')
        except UnicodeError as exc:
            raise ValueError('PAX元数据编码无效') from exc
        if key.startswith('GNU.sparse') or key == 'linkpath':
            raise ValueError('归档不允许稀疏文件或链接')
        if key == 'path':
            _member_name(value, directory=True)
        values[key] = value
        offset += length
    return values



def _tar(source, output_dir, results, budget):
    pending = {}
    global_pax = {}
    long_name = None
    while True:
        budget.check()
        header = _read_exact(source, 512, allow_eof=True)
        if len(header) != 512:
            raise ValueError('TAR头不完整')
        if header == b'\0' * 512:
            if pending or long_name is not None:
                raise ValueError('TAR元数据没有对应文件')
            if _read_exact(source, 512) != b'\0' * 512:
                raise ValueError('TAR结束标记无效')
            while True:
                tail = source.read(CHUNK_BYTES)
                if not tail:
                    return
                if tail.strip(b'\0'):
                    raise ValueError('TAR结束标记后存在额外内容')
        try:
            member = tarfile.TarInfo.frombuf(header, encoding='utf-8', errors='strict')
        except (tarfile.HeaderError, ValueError, UnicodeError) as exc:
            raise ValueError('TAR归档头损坏') from exc
        if member.size < 0:
            raise ValueError('TAR成员大小无效')
        if member.type in (tarfile.XHDTYPE, tarfile.XGLTYPE, tarfile.GNUTYPE_LONGNAME):
            if member.size > MAX_METADATA_BYTES:
                raise ValueError('归档长文件名或PAX元数据过大')
            budget.members += 1
            if budget.members > MAX_MEMBERS:
                raise ValueError('归档成员数量过多')
            data = _read_exact(source, member.size)
            _read_exact(source, (-member.size) % 512)
            if member.type == tarfile.GNUTYPE_LONGNAME:
                try:
                    long_name = data.rstrip(b'\0').decode('utf-8')
                    _member_name(long_name, directory=True)
                except UnicodeError as exc:
                    raise ValueError('TAR长文件名编码无效') from exc
            elif member.type == tarfile.XGLTYPE:
                parsed = _pax(data)
                if 'path' in parsed or 'size' in parsed:
                    raise ValueError('不支持修改全局路径或大小的PAX元数据')
                global_pax.update(parsed)
                if sum(len(k.encode('utf-8'))+len(v.encode('utf-8')) for k,v in global_pax.items())>MAX_METADATA_BYTES:
                    raise ValueError('全局PAX元数据累计过大')
            else:
                pending.update(_pax(data))
                if sum(len(k.encode('utf-8'))+len(v.encode('utf-8')) for k,v in pending.items())>MAX_METADATA_BYTES:
                    raise ValueError('PAX元数据累计过大')
            continue
        if member.type == tarfile.GNUTYPE_SPARSE or not (member.isfile() or member.isdir()):
            raise ValueError('TAR归档不允许链接、稀疏文件或特殊文件')
        values = {**global_pax, **pending}
        name = values.get('path') or long_name or member.name
        try:
            size = int(values.get('size', member.size))
        except (TypeError, ValueError) as exc:
            raise ValueError('PAX文件大小无效') from exc
        if size < 0 or size > MAX_EXPANDED_BYTES:
            raise ValueError('TAR成员大小超过限制')
        directory = member.isdir()
        safe = budget.member(name, directory)
        pending = {}; long_name = None
        if directory:
            if size:
                raise ValueError('TAR目录包含异常内容')
            continue
        if _log_kind(safe) == 'plain' and size > MAX_LOG_BYTES:
            raise ValueError('单份解压日志超过512MiB限制')
        _consume_member(_Limited(source, size), safe, output_dir, results, budget)
        _read_exact(source, (-size) % 512)



def inspect_archive(path, original_filename, output_dir):
    """返回归档内监控日志元数据；格式、安全或资源错误使整包失败，不发布半包。"""
    path = Path(path)
    if not path.is_file() or path.stat().st_size <= 0:
        raise ValueError('上传文件为空或不存在')
    if path.stat().st_size > MAX_UPLOAD_BYTES:
        raise ValueError('压缩文件超过512MiB限制')
    kind, compression = _format(original_filename)
    output_dir = Path(output_dir)
    if output_dir.is_symlink():
        raise ValueError('日志输出目录不能为符号链接')
    output_dir.mkdir(parents=True, exist_ok=True)
    output_dir = output_dir.resolve()
    budget = _Budget()
    results = []
    try:
        if kind == 'zip':
            _zip(path, output_dir, results, budget)
        else:
            with ExitStack() as stack:
                raw = stack.enter_context(path.open('rb'))
                source = _decoder(raw, compression, budget, stack) if compression else _Counted(raw, budget)
                if kind == 'tar':
                    _tar(source, output_dir, results, budget)
                else:
                    member = _member_name(PurePosixPath(str(original_filename).replace('\\', '/')).name)
                    _save_log(source, member, output_dir, results, budget)
    except (OSError, EOFError, zipfile.BadZipFile) as exc:
        raise ValueError('压缩文件损坏或解压失败') from exc
    if not results:
        raise ValueError('压缩包内没有.log监控采样文件')
    return results
