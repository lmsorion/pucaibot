"""作者：连茂森（AI）。自主日志包安全边界与格式回归。"""
import gzip
import io
from pathlib import Path
import stat
import tarfile
import zipfile
import pytest
from pucaibot.services.log_packages import archive

DATA=b'2026-11-02 10:00:00\nMemAvailable: 1000 kB\n2026-11-02 10:10:00\nMemAvailable: 900 kB\n'

def zip_file(path,entries):
    with zipfile.ZipFile(path,'w',compression=zipfile.ZIP_DEFLATED) as output:
        for name,data in entries:output.writestr(name,data)
    return path

def tar_file(path,entries,mode='w',format=tarfile.PAX_FORMAT):
    with tarfile.open(path,mode,format=format) as output:
        for name,data in entries:
            info=tarfile.TarInfo(name);info.size=len(data);output.addfile(info,io.BytesIO(data))
    return path

def inspect(tmp,path,name=None):
    return archive.inspect_archive(path,name or path.name,tmp/'output')

def test_zip_contents_use_generated_paths_and_real_timestamps(tmp_path):
    path=zip_file(tmp_path/'logs.zip',[('folder/sample.log',DATA),('other/sample.log',DATA),('readme.txt',b'ignored')])
    rows=inspect(tmp_path,path)
    assert len(rows)==2 and [Path(x['path']).name for x in rows]==['0001.log','0002.log']
    assert rows[0]['member_name']=='folder/sample.log' and rows[0]['name']=='sample.log'
    assert rows[0]['size']==len(DATA) and len(rows[0]['sha256'])==64
    assert rows[0]['start_time']=='2026-11-02 10:00:00' and rows[0]['end_time']=='2026-11-02 10:10:00'
    assert Path(rows[0]['path']).read_bytes()==DATA

@pytest.mark.parametrize('suffix,mode',[('.tar','w'),('.tar.gz','w:gz'),('.tgz','w:gz')])
def test_tar_variants(tmp_path,suffix,mode):
    rows=inspect(tmp_path,tar_file(tmp_path/('logs'+suffix),[('nested/sample.log',DATA)],mode))
    assert len(rows)==1 and Path(rows[0]['path']).read_bytes()==DATA

@pytest.mark.parametrize('format',[tarfile.PAX_FORMAT,tarfile.GNU_FORMAT])
def test_tar_unicode_and_long_names(tmp_path,format):
    name='目录/'+'长文件名'*50+'.log'
    row=inspect(tmp_path,tar_file(tmp_path/'logs.tar',[(name,DATA)],format=format))[0]
    assert row['member_name']==name and Path(row['path']).name=='0001.log'

def test_direct_gzip(tmp_path):
    path=tmp_path/'sample.log.gz';path.write_bytes(gzip.compress(DATA))
    row=inspect(tmp_path,path)[0]
    assert row['name']=='sample.log' and Path(row['path']).read_bytes()==DATA

@pytest.mark.parametrize('filename',['sample.log.zst','sample.zst'])
def test_direct_zstd(tmp_path,filename):
    zstd=pytest.importorskip('zstandard');path=tmp_path/filename;path.write_bytes(zstd.ZstdCompressor().compress(DATA))
    row=inspect(tmp_path,path)[0]
    assert row['name']=='sample.log' and Path(row['path']).read_bytes()==DATA

def test_tar_zstd_and_nested_compressed_logs(tmp_path):
    zstd=pytest.importorskip('zstandard');tar=tmp_path/'source.tar'
    tar_file(tar,[('one.log.gz',gzip.compress(DATA)),('nested/two.log.zst',zstd.ZstdCompressor().compress(DATA))])
    path=tmp_path/'logs.tar.zst';path.write_bytes(zstd.ZstdCompressor().compress(tar.read_bytes()))
    rows=inspect(tmp_path,path)
    assert [r['name'] for r in rows]==['one.log','two.log'] and all(Path(r['path']).read_bytes()==DATA for r in rows)

def test_zip_nested_gzip_and_zstd(tmp_path):
    zstd=pytest.importorskip('zstandard')
    rows=inspect(tmp_path,zip_file(tmp_path/'logs.zip',[('one.log.gz',gzip.compress(DATA)),('two.log.zst',zstd.ZstdCompressor().compress(DATA))]))
    assert len(rows)==2 and all(r['size']==len(DATA) for r in rows)

@pytest.mark.parametrize('name',['../escape.log','/etc/escape.log','C:\\temp\\escape.log','folder/../../escape.log','folder\\..\\escape.log'])
def test_zip_paths_rejected_before_any_output(tmp_path,name):
    path=zip_file(tmp_path/'logs.zip',[('good.log',DATA),(name,DATA)])
    with pytest.raises(ValueError):inspect(tmp_path,path)
    assert list((tmp_path/'output').glob('*'))==[]

def test_zip_symlink_rejected(tmp_path):
    path=tmp_path/'logs.zip';info=zipfile.ZipInfo('link.log');info.create_system=3;info.external_attr=(stat.S_IFLNK|0o777)<<16
    with zipfile.ZipFile(path,'w') as output:output.writestr(info,'/etc/passwd')
    with pytest.raises(ValueError):inspect(tmp_path,path)

@pytest.mark.parametrize('type',[tarfile.SYMTYPE,tarfile.LNKTYPE,tarfile.CHRTYPE,tarfile.FIFOTYPE,tarfile.GNUTYPE_SPARSE])
def test_tar_links_devices_and_sparse_rejected(tmp_path,type):
    path=tmp_path/'logs.tar'
    with tarfile.open(path,'w') as output:
        info=tarfile.TarInfo('unsafe.log');info.type=type;info.linkname='/etc/passwd';output.addfile(info)
    with pytest.raises(ValueError):inspect(tmp_path,path)

def test_tar_traversal_rejected(tmp_path):
    path=tar_file(tmp_path/'logs.tar',[('../escape.log',DATA)])
    with pytest.raises(ValueError):inspect(tmp_path,path)
    assert not (tmp_path/'escape.log').exists()

def test_encrypted_zip_rejected(tmp_path):
    path=zip_file(tmp_path/'logs.zip',[('sample.log',DATA)]);blob=bytearray(path.read_bytes());i=blob.index(b'PK\x01\x02');blob[i+8]|=1;path.write_bytes(blob)
    with pytest.raises(ValueError,match='加密'):inspect(tmp_path,path)

@pytest.mark.parametrize('name,blob',[('bad.zip',gzip.compress(DATA)),('bad.tar.gz',b'not gzip'),('bad.zst',DATA),('bad.7z',DATA)])
def test_format_mismatch_rejected(tmp_path,name,blob):
    path=tmp_path/name;path.write_bytes(blob)
    with pytest.raises(ValueError):inspect(tmp_path,path)

def test_missing_timestamp_is_saved_with_error(tmp_path):
    row=inspect(tmp_path,zip_file(tmp_path/'logs.zip',[('custom.log',b'not a timestamp\n')]))[0]
    assert row['range_status']=='error' and row['error'] and row['start_time']==row['end_time']==''
    assert Path(row['path']).read_bytes()==b'not a timestamp\n'

def test_vmstat_tail_and_pidstat_cross_midnight(tmp_path):
    data=b'12 0 0 100 2 3 0 0 0 10 200 300 20 10 70 0 0 2026-11-02 23:59:58\n23:59:59 0 1584 0.00\n00:00:05 0 1584 0.00\n'
    row=inspect(tmp_path,zip_file(tmp_path/'logs.zip',[('pidstat.log',data)]))[0]
    assert row['start_time']=='2026-11-02 23:59:58' and row['end_time']=='2026-11-03 00:00:05'

def test_plain_log_size_limit(tmp_path,monkeypatch):
    monkeypatch.setattr(archive,'MAX_LOG_BYTES',32)
    with pytest.raises(ValueError,match='单份'):inspect(tmp_path,zip_file(tmp_path/'logs.zip',[('sample.log',DATA)]))

def test_ignored_member_expansion_is_counted(tmp_path,monkeypatch):
    monkeypatch.setattr(archive,'MAX_EXPANDED_BYTES',128)
    with pytest.raises(ValueError,match='解压总量'):inspect(tmp_path,zip_file(tmp_path/'logs.zip',[('ignored.txt',b'x'*256),('sample.log',DATA)]))

def test_nested_gzip_expansion_is_counted(tmp_path,monkeypatch):
    monkeypatch.setattr(archive,'MAX_EXPANDED_BYTES',1024)
    with pytest.raises(ValueError,match='解压总量'):inspect(tmp_path,zip_file(tmp_path/'logs.zip',[('bomb.log.gz',gzip.compress(b'x'*4096))]))

def test_member_and_log_count_limits(tmp_path,monkeypatch):
    path=zip_file(tmp_path/'logs.zip',[('one.log',DATA),('two.log',DATA)])
    monkeypatch.setattr(archive,'MAX_MEMBERS',1)
    with pytest.raises(ValueError):inspect(tmp_path,path)
    monkeypatch.setattr(archive,'MAX_MEMBERS',4096);monkeypatch.setattr(archive,'MAX_LOG_FILES',1)
    with pytest.raises(ValueError,match='监控文件'):inspect(tmp_path,path)

def test_duplicate_paths_rejected(tmp_path):
    with pytest.raises(ValueError,match='重复'):inspect(tmp_path,zip_file(tmp_path/'logs.zip',[('a/./one.log',DATA),('a/one.log',DATA)]))

def test_empty_of_logs_rejected(tmp_path):
    with pytest.raises(ValueError,match='没有.log'):inspect(tmp_path,zip_file(tmp_path/'logs.zip',[('readme.txt',b'only docs')]))

def test_corrupt_zstd_not_published_as_partial(tmp_path):
    zstd=pytest.importorskip('zstandard');path=tmp_path/'sample.zst';path.write_bytes(zstd.ZstdCompressor().compress(DATA)[:-2])
    with pytest.raises(ValueError,match='截断'):inspect(tmp_path,path)

def test_zstd_multiple_frames_and_skippable_frame(tmp_path):
    zstd=pytest.importorskip('zstandard');half=len(DATA)//2
    skip=(0x184D2A50).to_bytes(4,'little')+(4).to_bytes(4,'little')+b'meta'
    blob=skip+zstd.ZstdCompressor(write_checksum=True).compress(DATA[:half])+zstd.ZstdCompressor(write_checksum=True).compress(DATA[half:])
    path=tmp_path/'sample.zst';path.write_bytes(blob)
    assert Path(inspect(tmp_path,path)[0]['path']).read_bytes()==DATA

def test_copy_uses_bounded_reads(tmp_path):
    class Source:
        def __init__(self):self.offset=0
        def read(self,size=-1):
            assert 0<size<=archive.CHUNK_BYTES
            blob=DATA[self.offset:self.offset+min(size,7)];self.offset+=len(blob);return blob
    rows=[];archive._save_log(Source(),'sample.log',tmp_path,rows,archive._Budget())
    assert rows[0]['size']==len(DATA)

def test_deadline(tmp_path,monkeypatch):
    path=zip_file(tmp_path/'logs.zip',[('sample.log',DATA)]);monkeypatch.setattr(archive,'MAX_SECONDS',-1)
    with pytest.raises(ValueError,match='时间'):inspect(tmp_path,path)

def test_tar_pax_metadata_rejected_before_allocation(tmp_path):
    info=tarfile.TarInfo('pax');info.type=tarfile.XHDTYPE;info.size=archive.MAX_METADATA_BYTES+1
    path=tmp_path/'logs.tar';path.write_bytes(info.tobuf()+b'\0'*1024)
    with pytest.raises(ValueError,match='元数据'):inspect(tmp_path,path)



def _streaming_zstd(data, window_log=20):
    zstd=pytest.importorskip('zstandard')
    params=zstd.ZstdCompressionParameters.from_level(1,window_log=window_log,write_content_size=False)
    return zstd.ZstdCompressor(compression_params=params).compress(data)


def test_zstd_window_parameter_is_bytes_and_accepts_normal_streaming_log(tmp_path):
    zstd=pytest.importorskip('zstandard')
    data=(b'2026-11-02 10:00:00 cpu=10\n'+b'x'*100+b'\n')*5000
    blob=_streaming_zstd(data)
    assert len(data)>500000
    assert zstd.get_frame_parameters(blob).window_size>64*1024
    # The old value 64*1024 acted as 64KiB, reproducing the production failure.
    with pytest.raises(zstd.ZstdError,match='too much memory'):
        with zstd.ZstdDecompressor(max_window_size=64*1024).stream_reader(io.BytesIO(blob)) as reader:
            while reader.read(65536):pass
    path=tmp_path/'normal.log.zst';path.write_bytes(blob)
    row=inspect(tmp_path,path)[0]
    assert Path(row['path']).read_bytes()==data
    assert row['range_status']=='ready'
    assert archive.MAX_ZSTD_WINDOW_BYTES==64*1024*1024


def test_zip_nested_streaming_zstd_window_larger_than_64kib(tmp_path):
    data=DATA*8000
    blob=_streaming_zstd(data)
    path=zip_file(tmp_path/'monitor.zip',[('node/normal.log.zst',blob)])
    row=inspect(tmp_path,path)[0]
    assert row['name']=='normal.log' and row['member_name']=='node/normal.log.zst'
    assert Path(row['path']).read_bytes()==data
    assert row['start_time']=='2026-11-02 10:00:00'
    assert row['end_time']=='2026-11-02 10:10:00'


@pytest.mark.parametrize('single,dictionary',[(False,False),(True,False),(True,True)])
def test_zstd_declared_window_larger_than_64mib_rejected_before_allocation(tmp_path,single,dictionary):
    if single:
        required=archive.MAX_ZSTD_WINDOW_BYTES+1
        # Single segment window equals Frame_Content_Size; dictionary ID precedes it.
        header=b'\x28\xb5\x2f\xfd'+(b'\xa1\x01' if dictionary else b'\xa0')+required.to_bytes(4,'little')
    else:
        required=128*1024*1024
        # Non-single segment window descriptor: exponent=17, mantissa=0 -> 128MiB.
        header=b'\x28\xb5\x2f\xfd\x00\x88'
    path=tmp_path/'too-large.log.zst';path.write_bytes(header)
    with pytest.raises(ValueError,match=str(required)) as caught:
        inspect(tmp_path,path)
    assert str(archive.MAX_ZSTD_WINDOW_BYTES) in str(caught.value)
    assert '64MiB' in str(caught.value)
    assert '解码窗口' in str(caught.value)


@pytest.mark.parametrize('header',[
    b'\x28\xb5\x2f\xfd\x00\x80',
    b'\x28\xb5\x2f\xfd\xa0'+(64*1024*1024).to_bytes(4,'little'),
])
def test_zstd_window_exactly_64mib_passes_header_validation_without_allocating(header):
    reader=archive._ZstdFramedReader(io.BytesIO(header),archive._Budget())
    assert reader.read(65536)==header
    # It still refuses the incomplete frame when the next read reaches EOF.
    with pytest.raises(ValueError,match='截断'):reader.read(65536)


def test_zstd_later_frame_window_is_checked(tmp_path):
    zstd=pytest.importorskip('zstandard')
    first=zstd.ZstdCompressor().compress(DATA)
    oversized=b'\x28\xb5\x2f\xfd\x00\x88'
    path=tmp_path/'multiple.log.zst';path.write_bytes(first+oversized)
    with pytest.raises(ValueError,match='解码窗口'):inspect(tmp_path,path)


def test_zstd_single_segment_two_byte_content_size_decodes_window_offset(monkeypatch):
    # A two-byte content size stores the actual size minus 256.
    monkeypatch.setattr(archive,'MAX_ZSTD_WINDOW_BYTES',1024)
    header=b'\x28\xb5\x2f\xfd\x60'+(800).to_bytes(2,'little')
    reader=archive._ZstdFramedReader(io.BytesIO(header),archive._Budget())
    with pytest.raises(ValueError,match='1056'):reader.read(65536)
