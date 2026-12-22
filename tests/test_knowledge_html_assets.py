"""author:AI_orion 验证 FTP 目录返回形式与 HTML 资源包完整性。"""
import io
import posixpath
import zipfile
from ftplib import error_perm
from types import SimpleNamespace

import pytest

from pucaibot.services.knowledge import live


class FakeFTP:
    def __init__(self, files, names="absolute", listing_error=False):
        self.files = files
        self.names = names
        self.listing_error = listing_error
        self.current = ""
        self.closed = False
        self.downloaded = []
        self.directories = {""}
        for name in files:
            directory = posixpath.dirname(name)
            while directory:
                self.directories.add(directory)
                directory = posixpath.dirname(directory)

    def connect(self, host, port, timeout):
        assert (host, port, timeout) == ("ftp.local", 21, 30)

    def login(self, user, password):
        assert (user, password) == ("reader", "secret")

    def sendcmd(self, command):
        assert command == "OPTS UTF8 ON"

    def set_pasv(self, passive):
        self.passive = passive

    def pwd(self):
        return "/" + self.current

    def cwd(self, path):
        directory = path.strip("/")
        if directory not in self.directories:
            raise error_perm("550 Not a directory")
        self.current = directory

    def nlst(self, path):
        if self.listing_error:
            raise error_perm("550 Listing unavailable")
        directory = path.strip("/")
        entries = sorted(name for name in self.directories | set(self.files)
                         if name and posixpath.dirname(name) == directory)
        if self.names == "absolute":
            return ["/" + name for name in entries]
        if self.names == "relative":
            return entries
        if self.names == "basename":
            return [posixpath.basename(name) for name in entries]
        raise AssertionError("unsupported NLST shape")

    def retrbinary(self, command, callback):
        assert command.startswith("RETR /")
        name = command.removeprefix("RETR /")
        self.downloaded.append(name)
        callback(self.files[name])

    def close(self):
        self.closed = True


def install_ftp(monkeypatch, files, **options):
    clients = []

    def factory():
        client = FakeFTP(files, **options)
        clients.append(client)
        return client

    monkeypatch.setattr(live, "FTP", factory)
    monkeypatch.setattr(live, "load_settings", lambda: SimpleNamespace(
        ftp_host="ftp.local", ftp_port=21, ftp_user="reader", ftp_password="secret", ftp_passive=True,
    ))
    return clients


@pytest.mark.parametrize("names", ["absolute", "relative", "basename"])
def test_ftp_listing_shapes_preserve_image_relative_path(monkeypatch, names):
    path = "knowledge/manual/assets/images/a.png"
    clients = install_ftp(monkeypatch, {path: b"image-bytes"}, names=names)

    assert live._directory_files("knowledge/manual", "assets") == [("images/a.png", b"image-bytes")]
    assert len(clients) == 1
    assert clients[0].downloaded == [path]
    assert clients[0].closed


def test_ftp_listing_failure_does_not_return_incomplete_package(monkeypatch):
    clients = install_ftp(monkeypatch, {"knowledge/manual/assets/images/a.png": b"image"}, listing_error=True)

    with pytest.raises(live.LegacyKnowledgeError, match="手册附件读取失败") as caught:
        live._directory_files("knowledge/manual", "assets")

    assert isinstance(caught.value.__cause__, live.LegacyKnowledgeError)
    assert "手册资源目录读取失败" in str(caught.value.__cause__)
    assert len(clients) == 2
    assert [client.passive for client in clients] == [True, False]
    assert all(client.closed and not client.downloaded for client in clients)


def test_resource_directories_deeper_than_eight_levels_report_error():
    root = "knowledge/manual/assets"
    path = root + "/" + "/".join("level%d" % index for index in range(9)) + "/image.png"
    ftp = FakeFTP({path: b"image"})
    found = []

    with pytest.raises(live.LegacyKnowledgeError, match="超过 8 层"):
        live._collect_files(ftp, root, root, found, 0)

    assert not found


def test_html_package_includes_referenced_media_and_asset_script(monkeypatch):
    doc_id = "aa2d6f08c4694928a668998e3eb68763"
    html = b"<img src='./media/page.png'><a href='./resource/restore.sh'>download</a>"
    clients = install_ftp(monkeypatch, {
        "knowledge/manual/assets/resource/restore.sh": b"#!/bin/bash\necho restored\n",
        "knowledge/manual/media/page.png": b"media-image",
        "knowledge/manual/downloads/old.zip": b"previous-export-must-not-be-included",
    }, names="relative")
    monkeypatch.setattr(live, "download_bytes", lambda _id: (html, "手册.html"))
    monkeypatch.setattr(live, "_doc", lambda _id: {
        "id": doc_id, "filename": "手册.html", "format": "html", "ftp_dir": "knowledge/manual",
    })

    data, name = live.download_package(doc_id)

    assert name == "手册.zip"
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert set(archive.namelist()) == {"手册.html", "resource/restore.sh", "media/page.png"}
        assert archive.read("手册.html") == html
        assert archive.read("resource/restore.sh") == b"#!/bin/bash\necho restored\n"
        assert archive.read("media/page.png") == b"media-image"
    assert len(clients) == 2
    assert all(client.closed for client in clients)
