import io
import zipfile

import pytest
from fastapi import HTTPException

from pucaibot.services.knowledge import live as lk


def test_preview_base_injected_once():
    html = b"<html><head><meta charset=\"utf-8\"></head><body><img src=\"images/a.png\"></body></html>"
    once = lk.with_preview_base(html, "aa2d6f08c4694928a668998e3eb68763")
    twice = lk.with_preview_base(once, "aa2d6f08c4694928a668998e3eb68763")
    href = b'href="/api/knowledge/docs/aa2d6f08c4694928a668998e3eb68763/site/"'
    assert once.count(href) == 1
    assert twice.count(href) == 1


def test_delete_document_removes_live_row(monkeypatch):
    key = "aa2d6f08c4694928a668998e3eb68763"
    monkeypatch.setattr(
        lk,
        "_rows",
        lambda sql, params: [{
            "id": key,
            "ftp_dir": "knowledge/manual__aa2d6f08",
            "file_path": "knowledge/manual__aa2d6f08/manual.docx",
            "audited": "",
            "uploaded_by_id": "u1",
        }],
    )
    seen = {}
    monkeypatch.setattr(lk, "_change", lambda sql, params: seen.update(sql=sql, params=params) or 1)
    monkeypatch.setattr(lk, "_drop_remote", lambda folder, file_path: seen.update(folder=folder, file_path=file_path))
    out = lk.delete_document({"id": "u1", "role": "user"}, key)
    assert out == {"ok": True, "id": key}
    assert "DELETE FROM puc_aibot.docs" in seen["sql"]
    assert seen["params"] == (key,)
    assert seen["folder"] == "knowledge/manual__aa2d6f08"


def test_delete_document_rejects_other_users(monkeypatch):
    key = "aa2d6f08c4694928a668998e3eb68763"
    monkeypatch.setattr(
        lk,
        "_rows",
        lambda sql, params: [{
            "id": key,
            "ftp_dir": "",
            "file_path": "",
            "audited": "true",
            "uploaded_by_id": "owner",
        }],
    )
    with pytest.raises(lk.LegacyKnowledgeError) as exc:
        lk.delete_document({"id": "other", "role": "user"}, key)
    assert exc.value.status == 403


def test_site_path_rejects_parent():
    with pytest.raises(lk.LegacyKnowledgeError) as exc:
        lk.safe_site_rel("../secret")
    assert exc.value.status == 400


def test_settings_require_live_schema(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        """
[storage.postgres]
host = "db.example"
port = 5432
database = "postgres"
user = "reader"
password = "secret"
schema = "pucaibot_knowledge"

[ftp]
enabled = true
host = "ftp.example"
user = "reader"
password = "secret"
""",
        encoding="utf-8",
    )
    with pytest.raises(lk.LegacyKnowledgeError):
        lk.load_settings(str(path))


def test_sim_docs_and_preview(client, monkeypatch):
    doc_id = "aa2d6f08c4694928a668998e3eb68763"

    def fake_list(tool_id):
        assert tool_id == "hk_mqtt_alarm"
        return [{
            "id": doc_id,
            "filename": "手册.html",
            "format": "html",
            "is_html": True,
            "preview_url": f"/api/knowledge/docs/{doc_id}/preview",
            "download_url": f"/api/knowledge/docs/{doc_id}/download",
        }]

    monkeypatch.setattr(lk, "available", lambda: True)
    monkeypatch.setattr(lk, "list_tool_docs", fake_list)
    monkeypatch.setattr(lk, "preview_bytes", lambda _doc: b"<html><head></head><body>manual</body></html>")
    monkeypatch.setattr(lk, "site_bytes", lambda _doc, rel: (b"png", "image/png") if rel == "images/a.png" else (_ for _ in ()).throw(lk.LegacyKnowledgeError("资源路径无效", 400)))

    token = client.post("/api/v1/auth/login", json={"username": "orion", "password": "orion"}).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    denied = client.get("/api/sim/tools/hk_mqtt_alarm/docs")
    assert denied.status_code == 401
    listed = client.get("/api/sim/tools/hk_mqtt_alarm/docs", headers=headers)
    assert listed.status_code == 200
    assert listed.json()["docs"][0]["filename"] == "手册.html"
    preview = client.get(f"/api/knowledge/docs/{doc_id}/preview", headers=headers)
    assert preview.status_code == 200
    assert "manual" in preview.text
    image = client.get(f"/api/knowledge/docs/{doc_id}/site/images/a.png", headers=headers)
    assert image.status_code == 200
    assert image.content == b"png"
    blocked = client.get(f"/api/knowledge/docs/{doc_id}/site/../secret", headers=headers)
    assert blocked.status_code in {400, 404}


def test_docs_by_tool_groups_links(monkeypatch):
    monkeypatch.setattr(lk, "_rows", lambda sql, param: [{
        "id": "aa2d6f08c4694928a668998e3eb68763",
        "filename": "手册.html",
        "format": "html",
        "has_html": "true",
        "ftp_dir": "knowledge/manual",
        "file_path": "knowledge/manual/手册.html",
        "sim_tool_ids": ["hk_mqtt_alarm", "bad id"],
    }])
    grouped = lk.docs_by_tool()
    assert list(grouped) == ["hk_mqtt_alarm"]
    assert grouped["hk_mqtt_alarm"][0]["preview_url"].endswith("/preview")


def test_preview_bytes_reads_ftp_once(monkeypatch):
    calls = {"n": 0}
    monkeypatch.setattr(lk, "_doc", lambda doc_id: {
        "id": doc_id,
        "filename": "手册.html",
        "format": "html",
        "has_html": "true",
        "ftp_dir": "knowledge/manual",
        "file_path": "knowledge/manual/手册.html",
    })

    def fake_first(_keys):
        calls["n"] += 1
        return b"<html><head></head><body>x</body></html>"

    monkeypatch.setattr(lk, "_first_file", fake_first)
    lk._BYTE_CACHE.clear()
    doc_id = "aa2d6f08c4694928a668998e3eb68763"
    assert b"x" in lk.preview_bytes(doc_id)
    assert b"x" in lk.preview_bytes(doc_id)
    assert calls["n"] == 1


def test_link_shape(monkeypatch):
    monkeypatch.setattr(lk, "_rows", lambda sql, param: [{
        "id": "aa2d6f08c4694928a668998e3eb68763",
        "filename": "手册.html",
        "format": "html",
        "status": "ready",
        "ftp_dir": "knowledge/manual",
        "has_html": "true",
        "file_path": "knowledge/manual/手册.html",
    }])
    docs = lk.list_tool_docs("hk_mqtt_alarm")
    assert docs[0]["preview_url"].endswith("/preview")
    assert docs[0]["is_html"] is True
    with pytest.raises(lk.LegacyKnowledgeError) as exc:
        lk.list_tool_docs("bad id")
    assert exc.value.status == 404
    assert not isinstance(exc.value, HTTPException)


def test_pack_html_keeps_images_and_script_beside_the_page():
    blob, name = lk._pack_html(
        "手册.html",
        b"<img src='./images/a.png'><a href='./resource/restore.sh'>download</a>",
        [("images/a.png", b"png"), ("resource/restore.sh", b"#!/bin/sh\n")],
    )
    assert name == "手册.zip"
    packed = zipfile.ZipFile(io.BytesIO(blob))
    assert set(packed.namelist()) == {"手册.html", "images/a.png", "resource/restore.sh"}
    assert packed.read("resource/restore.sh") == b"#!/bin/sh\n"
    assert packed.read("images/a.png") == b"png"


def test_download_package_leaves_plain_files_alone(monkeypatch):
    monkeypatch.setattr(lk, "download_bytes", lambda _doc: (b"hello", "note.txt"))
    monkeypatch.setattr(lk, "_doc", lambda _doc: {"format": "txt", "filename": "note.txt", "ftp_dir": "knowledge/x"})
    data, name = lk.download_package("aa2d6f08c4694928a668998e3eb68763")
    assert (data, name) == (b"hello", "note.txt")


def test_download_package_html_without_assets_stays_html(monkeypatch):
    monkeypatch.setattr(lk, "download_bytes", lambda _doc: (b"<html></html>", "手册.html"))
    monkeypatch.setattr(
        lk,
        "_doc",
        lambda _doc: {"format": "html", "filename": "手册.html", "ftp_dir": "knowledge/x", "file_path": ""},
    )
    monkeypatch.setattr(lk, "_asset_files", lambda _folder: [])
    data, name = lk.download_package("aa2d6f08c4694928a668998e3eb68763")
    assert data == b"<html></html>"
    assert name == "手册.html"


def test_script_preview_is_text():
    assert lk.media_type("fcr_sdk_debug_restore.sh").startswith("text/plain")
