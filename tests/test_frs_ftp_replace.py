import io
from ftplib import error_perm

from pucaibot.services.frs.ftp import _place


class _Ftp:
    def __init__(self, files):
        self.files = dict(files)

    def storbinary(self, cmd, handle, blocksize=0):
        del blocksize
        self.files[cmd.split(" ", 1)[1]] = handle.read()

    def delete(self, name):
        if name not in self.files:
            raise error_perm("550")
        del self.files[name]

    def rename(self, src, dst):
        self.files[dst] = self.files.pop(src)


def test_place_replaces_existing_file():
    ftp = _Ftp({"/pkg.zip": b"old"})

    def write(tmp):
        ftp.storbinary("STOR " + tmp, io.BytesIO(b"new"))

    _place(ftp, "/pkg.zip", write)
    assert ftp.files == {"/pkg.zip": b"new"}


def test_place_writes_a_new_file():
    ftp = _Ftp({})

    def write(tmp):
        ftp.storbinary("STOR " + tmp, io.BytesIO(b"new"))

    _place(ftp, "/pkg.zip", write)
    assert ftp.files == {"/pkg.zip": b"new"}
