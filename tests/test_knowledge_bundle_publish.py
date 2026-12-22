"""author:AI_orion ZIP 预览必须发布全部资源，且在切块前完成。"""
import io
import zipfile

import pytest

from pucaibot.common.errors import invalid
from pucaibot.services.frs import client as frs
from pucaibot.services.knowledge import live, uploads


def test_publish_bundle_preserves_zip_and_publishes_preview_last(monkeypatch):
    key = "fd7587c10203402a9c1a0378a5a91207"
    folder = "knowledge/manual"
    raw = io.BytesIO()
    html = b'<html><head></head><img src="images/a.png"><a href="resource/restore.sh?download=1">script</a></html>'
    with zipfile.ZipFile(raw, "w") as z:
        z.writestr("manual/index.html", html)
        z.writestr("manual/images/a.png", b"png")
        z.writestr("manual/resource/restore.sh", b"#!/bin/bash\n")
    row = {"id": key, "format": "zip", "filename": "manual.zip", "ftp_dir": folder}
    monkeypatch.setattr(live, "_doc", lambda _key: row)
    monkeypatch.setattr(live, "download_bytes", lambda _key: (raw.getvalue(), "manual.zip"))
    writes = []
    monkeypatch.setattr(frs, "put_object", lambda path, blob: writes.append((path, blob)))
    changed = []
    monkeypatch.setattr(live, "_change", lambda sql, params: changed.append((len(writes), sql, params)) or 1)
    monkeypatch.setattr(live, "_BYTE_CACHE", {"preview:" + key: (0, b"old"),
                                              "site:" + key + ":images/a.png": (0, b"old"),
                                              "preview:other": (0, b"keep")})
    out = live.publish_html_bundle(key)
    assert out["asset_count"] == 2
    assert dict(writes)[folder + "/assets/images/a.png"] == b"png"
    assert dict(writes)[folder + "/assets/resource/restore.sh"] == b"#!/bin/bash\n"
    assert writes[-1][0] == folder + "/preview.html"
    assert b"/api/knowledge/docs/" + key.encode() + b"/site/" in writes[-1][1]
    assert changed[0][0] == 3
    assert changed[0][2] == ("index.html", key)
    assert "has_html_preview" in changed[0][1]
    assert list(live._BYTE_CACHE) == ["preview:other"]
    assert all(not path.endswith("manual.zip") for path, _ in writes)


@pytest.mark.parametrize("filename,kind,publish", [("manual.zip", "document", True),
                                                   ("manual.html", "document", False),
                                                   ("tools.zip", "tool_package", False)])
def test_upload_publishes_only_document_zip_after_saving_row(monkeypatch, filename, kind, publish):
    events = []
    monkeypatch.setattr(live, "available", lambda: True)
    monkeypatch.setattr(uploads, "_write_live", lambda *args: events.append("row"))
    monkeypatch.setattr(live, "publish_html_bundle", lambda key: events.append("bundle"))
    uploads._save({"filename": filename, "ftp_key": "knowledge/manual/" + filename,
                   "payload": {"doc_id": "abcd1234", "filename": filename, "kind": kind}})
    assert events == (["row", "bundle"] if publish else ["row"])


def test_invalid_bundle_cannot_finish_upload_as_ready(monkeypatch):
    monkeypatch.setattr(live, "available", lambda: True)
    monkeypatch.setattr(uploads, "_write_live", lambda *args: None)
    def reject(key):
        raise invalid("HTML 引用的相对资源不在 zip 中")
    monkeypatch.setattr(live, "publish_html_bundle", reject)
    with pytest.raises(Exception, match="HTML"):
        uploads._save({"filename": "manual.zip", "payload": {"doc_id": "abcd1234", "kind": "document"}})


def test_bundle_media_uses_the_same_path_as_site_route(monkeypatch):
    key = "fd7587c10203402a9c1a0378a5a91207"
    folder = "knowledge/manual"
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as z:
        z.writestr("index.html", '<html><head></head><img src="media/a.png"></html>')
        z.writestr("media/a.png", b"media-image")
    monkeypatch.setattr(live, "_doc", lambda _key: {"id": key, "ftp_dir": folder, "format": "zip"})
    monkeypatch.setattr(live, "download_bytes", lambda _key: (raw.getvalue(), "manual.zip"))
    storage = {}
    monkeypatch.setattr(frs, "put_object", lambda path, blob: storage.update({path: blob}))
    monkeypatch.setattr(live, "_change", lambda *args: 1)
    monkeypatch.setattr(live, "_retr", lambda path: storage[path])
    monkeypatch.setattr(live, "_BYTE_CACHE", {})
    live.publish_html_bundle(key)
    assert live.site_bytes(key, "media/a.png") == (b"media-image", "image/png")


def test_large_asset_streams_and_removes_local_temporary_file(monkeypatch):
    blob = b"x" * (5 * 1024 * 1024)
    sent = []
    def stage(user_id, guid, filename, ftp_key, path):
        assert user_id and guid
        assert filename == "large.png"
        assert ftp_key == "knowledge/manual/assets/images/large.png"
        assert path.read_bytes() == blob
        sent.append(path)
        return {"file_id": "asset"}
    monkeypatch.setattr(frs, "stage_file", stage)
    monkeypatch.setattr(frs, "put_object", lambda *args: pytest.fail("large asset must use streaming"))
    live._store_bundle_object("knowledge/manual/assets/images/large.png", blob)
    assert len(sent) == 1
    assert not sent[0].exists()
