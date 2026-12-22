"""author:AI_orion 工具包和文档上传先写票据，文件落盘后才入库。"""
import hashlib
import io
import zipfile
from pathlib import Path

import pytest

from pucaibot.common.errors import AppError
from pucaibot.services.knowledge import uploads


def test_prepare_tool_ticket_names_ftp_path(monkeypatch):
    saved = {}
    monkeypatch.setattr(uploads.live, "available", lambda: False)
    monkeypatch.setattr(uploads, "put", lambda key, payload, ttl: saved.update(key=key, payload=payload))
    monkeypatch.setattr(uploads.frs, "allow_upload", lambda guid: None)
    out = uploads.prepare_upload(
        {"id": "u1", "username": "orion", "display_name": "连茂森"},
        {
            "guid": "abc123",
            "filename": "log-fetcher.exe",
            "purpose_prompt": "抓日志",
            "aliases": "抓包，协议分析",
        },
        owner="toolpackage-server",
    )
    assert out["replaced"] is False
    assert saved["key"] == "frs:up:abc123"
    ticket = saved["payload"]
    assert ticket["service"] == "toolpackage-server"
    assert ticket["status"] == "pending"
    assert ticket["ftp_key"].startswith("tools/log-fetcher__")
    assert ticket["ftp_key"].endswith("/log-fetcher.exe")
    assert ticket["payload"]["aliases"] == ["抓包", "协议分析"]


def test_prepare_rejects_duplicate_name(monkeypatch):
    monkeypatch.setattr(
        uploads,
        "_find",
        lambda filename, kind: {"id": "old", "ftp_dir": "tools/old__aaaaaaaa", "sim_tool_ids": []},
    )
    with pytest.raises(AppError) as caught:
        uploads.prepare_upload(
            {"id": "u1"},
            {
                "guid": "abc123",
                "filename": "log-fetcher.exe",
                "purpose_prompt": "抓日志",
                "aliases": ["抓包"],
                "on_duplicate": "reject",
            },
            owner="toolpackage-server",
        )
    assert caught.value.name == "conflict"


def test_commit_writes_after_file_is_stored(monkeypatch):
    published = []
    saved = {}
    row = {
        "user_id": "u1",
        "service": "knowledge-server",
        "filename": "log-fetcher.exe",
        "ftp_key": "tools/log-fetcher__abcd1234/log-fetcher.exe",
        "status": "stored",
        "payload": {
            "doc_id": "abcd1234abcd1234abcd1234abcd1234",
            "filename": "log-fetcher.exe",
            "kind": "tool_package",
            "format": "exe",
            "purpose_prompt": "抓日志",
            "aliases": ["抓包"],
            "replaced": False,
            "ftp_dir": "tools/log-fetcher__abcd1234",
            "sim_tool_ids": [],
            "tag_ids": [],
            "uploaded_by_id": "u1",
            "uploaded_by_username": "orion",
            "uploaded_by_display_name": "连茂森",
        },
    }
    monkeypatch.setattr(uploads, "get", lambda key: row)
    monkeypatch.setattr(uploads, "put", lambda key, payload, ttl: saved.update(payload=payload))
    monkeypatch.setattr(uploads, "publish", lambda user_id, event_type, payload: published.append(event_type))
    monkeypatch.setattr(uploads.live, "available", lambda: False)
    monkeypatch.setattr("pucaibot.common.dc.exec_op", lambda op, body: saved.update(op=op, body=body))
    uploads.commit_upload("abc123")
    assert saved["op"] == "knowledge.documents.upsert"
    assert saved["body"]["filename"] == "log-fetcher.exe"
    assert saved["body"]["ftp_dir"] == "tools/log-fetcher__abcd1234"
    assert saved["payload"]["status"] == "done"
    assert published == ["knowledge.upload.done"]


def test_commit_writes_selected_tags(monkeypatch):
    saved = {}
    row = {
        "user_id": "u1",
        "service": "knowledge-server",
        "filename": "manual.docx",
        "ftp_key": "knowledge/manual__abcd1234/manual.docx",
        "status": "stored",
        "payload": {
            "doc_id": "abcd1234abcd1234abcd1234abcd1234",
            "filename": "manual.docx",
            "kind": "document",
            "format": "docx",
            "purpose_prompt": "接口说明",
            "aliases": [],
            "replaced": False,
            "ftp_dir": "knowledge/manual__abcd1234",
            "sim_tool_ids": [],
            "tag_ids": [8],
            "uploaded_by_id": "u1",
            "uploaded_by_username": "orion",
            "uploaded_by_display_name": "连茂森",
        },
    }
    monkeypatch.setattr(uploads, "get", lambda key: row)
    monkeypatch.setattr(uploads, "put", lambda key, payload, ttl: saved.update(status=payload.get("status")))
    monkeypatch.setattr(uploads, "publish", lambda user_id, event_type, payload: None)
    monkeypatch.setattr(uploads, "_dispatch", lambda guid, current: saved.update(started=guid))
    monkeypatch.setattr(uploads.live, "available", lambda: True)
    monkeypatch.setattr(uploads.live, "execute", lambda sql, params: saved.update(inserted=True, params=params))
    monkeypatch.setattr(uploads.live, "set_doc_tags", lambda doc_id, ids: saved.update(doc_id=doc_id, ids=ids))
    uploads.commit_upload("abc123")
    assert saved["inserted"] is True
    assert saved["doc_id"] == "abcd1234abcd1234abcd1234abcd1234"
    assert saved["ids"] == [8]
    assert "processing" in saved["params"]
    assert saved["status"] == "processing"
    assert saved["started"] == "abc123"


def test_prepare_document_writes_processing_and_opens_index(monkeypatch):
    saved = {}
    monkeypatch.setattr(uploads.live, "available", lambda: True)
    monkeypatch.setattr(uploads, "_find", lambda filename, kind: None)
    monkeypatch.setattr(uploads.live, "execute", lambda sql, params: saved.update(params=params))
    monkeypatch.setattr(uploads.live, "set_doc_tags", lambda doc_id, ids: saved.update(tags=list(ids)))
    monkeypatch.setattr(uploads, "_rag", lambda body: saved.update(rag=body))
    monkeypatch.setattr(uploads, "put", lambda key, payload, ttl: saved.update(ticket=payload))
    monkeypatch.setattr(uploads.frs, "allow_upload", lambda guid: None)
    out = uploads.prepare_upload(
        {"id": "u1", "username": "orion", "display_name": "连茂森"},
        {"guid": "abc123", "filename": "manual.md", "purpose_prompt": "接口说明", "tag_ids": []},
    )
    assert out["ok"] is True
    assert "processing" in saved["params"]
    assert saved["tags"] == []
    assert saved["rag"]["action"] == "open"
    assert saved["rag"]["filename"] == "manual.md"
    assert saved["ticket"]["status"] == "pending"


def test_prepare_document_rejects_unknown_tag_before_insert(monkeypatch):
    saved = {}
    monkeypatch.setattr(uploads.live, "available", lambda: True)
    monkeypatch.setattr(uploads, "_find", lambda filename, kind: None)
    monkeypatch.setattr(uploads.live, "_rows", lambda sql, params: [])
    monkeypatch.setattr(uploads.live, "execute", lambda sql, params: saved.update(inserted=True))
    with pytest.raises(AppError) as caught:
        uploads.prepare_upload(
            {"id": "u1"},
            {"guid": "abc123", "filename": "manual.md", "purpose_prompt": "接口说明", "tag_ids": [8]},
        )
    assert "标签" in caught.value.message
    assert "inserted" not in saved


def test_purpose_values_split_aliases():
    from pucaibot.services.knowledge import live

    text, names = live.purpose_values("  抓日志  ", "抓包，协议分析")
    assert text == "抓日志"
    assert names == ["抓包", "协议分析"]


def test_purpose_values_reject_blank():
    from pucaibot.services.knowledge import live

    with pytest.raises(AppError):
        live.purpose_values(" ", ["抓包"])


def test_knowledge_refuses_tool_package():
    with pytest.raises(AppError) as caught:
        uploads.prepare_upload(
            {"id": "u1"},
            {"guid": "abc123", "filename": "a.exe", "kind": "tool_package", "purpose_prompt": "用途", "aliases": ["称呼"]},
        )
    assert "工具包" in caught.value.message


def test_prepare_download_hands_ftp_path_to_frs(monkeypatch):
    seen = {}

    def fake_prepare(user_id, guid, ftp_key, filename):
        seen.update(user_id=user_id, guid=guid, ftp_key=ftp_key, filename=filename)
        return {"file_id": "tmp1", "filename": filename, "guid": guid}

    monkeypatch.setattr(
        uploads,
        "_doc_row",
        lambda doc_id: {
            "id": doc_id,
            "filename": "log-fetcher.exe",
            "file_path": "tools/log-fetcher__08c6b7f1/log-fetcher.exe",
            "ftp_dir": "tools/log-fetcher__08c6b7f1",
        },
    )
    monkeypatch.setattr(uploads.frs, "prepare_download", fake_prepare)
    out = uploads.prepare_download({"id": "u1"}, {"guid": "abc123", "doc_id": "08c6b7f1"})
    assert out["file_id"] == "tmp1"
    assert out["guid"] == "abc123"
    assert seen["ftp_key"] == "tools/log-fetcher__08c6b7f1/log-fetcher.exe"
    assert seen["user_id"] == "u1"


def test_prepare_download_rejects_missing_file(monkeypatch):
    monkeypatch.setattr(uploads, "_doc_row", lambda doc_id: {"id": doc_id, "filename": "a.exe", "file_path": "", "ftp_dir": ""})
    with pytest.raises(AppError):
        uploads.prepare_download({"id": "u1"}, {"guid": "abc123", "doc_id": "08c6b7f1"})


def test_html_download_ticket_packages_images_and_current_script(monkeypatch):
    doc_id = "aa2d6f08c4694928a668998e3eb68763"
    row = {"id": doc_id, "kind": "document", "format": "html", "filename": "手册.html",
           "file_path": "knowledge/manual__aa2d6f08/手册.html", "ftp_dir": "knowledge/manual__aa2d6f08"}
    html = b"<img src='./images/a.png'><a href='./resource/fcr_sdk_debug_restore.sh'>download</a>"
    script = (Path(__file__).resolve().parents[2] / "sim/tools/hk_mqtt_alarm/fcr_sdk_debug_restore.sh").read_bytes()
    staged = []

    def stage(user_id, guid, filename, ftp_key, path):
        staged.append({"user_id": user_id, "guid": guid, "filename": filename,
                       "ftp_key": ftp_key, "path": path, "blob": path.read_bytes()})
        return {"file_id": "package1", "filename": filename, "guid": guid}

    monkeypatch.setattr(uploads, "_doc_row", lambda _id: row)
    monkeypatch.setattr(uploads.live, "available", lambda: True)
    monkeypatch.setattr(uploads.live, "_doc", lambda _id: row)
    monkeypatch.setattr(uploads.live, "download_bytes", lambda _id: (html, row["filename"]))
    monkeypatch.setattr(uploads.live, "_asset_files", lambda _folder: [
        ("images/a.png", b"png"), ("resource/fcr_sdk_debug_restore.sh", script),
    ])
    monkeypatch.setattr(uploads.frs, "stage_file", stage)
    monkeypatch.setattr(uploads.frs, "prepare_download", lambda *args: pytest.fail("resource HTML must use a ZIP ticket"))

    first = uploads.prepare_download({"id": "u1"}, {"guid": "request-original", "doc_id": doc_id})
    second = uploads.prepare_download({"id": "u1"}, {"guid": "request-again", "doc_id": doc_id})

    assert first == {"ok": True, "file_id": "package1", "filename": "手册.zip", "guid": "request-original"}
    assert second["guid"] == "request-again"
    assert staged[0]["user_id"] == "u1"
    assert staged[0]["guid"] == "request-original"
    assert staged[0]["ftp_key"] == staged[1]["ftp_key"]
    digest = hashlib.sha256(staged[0]["blob"]).hexdigest()
    assert staged[0]["ftp_key"] == f"knowledge/manual__aa2d6f08/downloads/{digest}/手册.zip"
    assert not any(item["path"].exists() for item in staged)
    with zipfile.ZipFile(io.BytesIO(staged[0]["blob"])) as archive:
        assert set(archive.namelist()) == {"手册.html", "images/a.png", "resource/fcr_sdk_debug_restore.sh"}
        assert archive.read("手册.html") == html
        assert archive.read("images/a.png") == b"png"
        assert archive.read("resource/fcr_sdk_debug_restore.sh") == script
        assert b'fcr-hk-fake-' in archive.read("resource/fcr_sdk_debug_restore.sh")


def test_html_download_without_assets_uses_original_file_ticket(monkeypatch):
    row = {"id": "08c6b7f1", "kind": "document", "format": "html", "filename": "plain.html",
           "file_path": "knowledge/plain/plain.html", "ftp_dir": "knowledge/plain"}
    seen = {}

    def prepare(user_id, guid, ftp_key, filename):
        seen.update(user_id=user_id, guid=guid, ftp_key=ftp_key, filename=filename)
        return {"file_id": "original1", "filename": filename}

    monkeypatch.setattr(uploads, "_doc_row", lambda _id: row)
    monkeypatch.setattr(uploads.live, "available", lambda: True)
    monkeypatch.setattr(uploads.live, "_doc", lambda _id: row)
    monkeypatch.setattr(uploads.live, "download_bytes", lambda _id: (b"<html>plain</html>", "plain.html"))
    monkeypatch.setattr(uploads.live, "_asset_files", lambda _folder: [])
    monkeypatch.setattr(uploads.frs, "prepare_download", prepare)
    monkeypatch.setattr(uploads.frs, "stage_file", lambda *args: pytest.fail("plain HTML must not be staged"))

    out = uploads.prepare_download({"id": "u1"}, {"guid": "plain-request", "doc_id": row["id"]})
    assert out["filename"] == "plain.html"
    assert seen == {"user_id": "u1", "guid": "plain-request", "ftp_key": row["file_path"], "filename": "plain.html"}


@pytest.mark.parametrize("filename, kind, owner, available", [
    ("note.txt", "document", "knowledge-server", True),
    ("manual.docx", "document", "knowledge-server", True),
    ("tool.html", "tool_package", "toolpackage-server", True),
    ("local.html", "document", "knowledge-server", False),
])
def test_other_downloads_keep_original_frs_path(monkeypatch, filename, kind, owner, available):
    row = {"id": "08c6b7f1", "kind": kind, "filename": filename,
           "file_path": "knowledge/original/" + filename, "ftp_dir": "knowledge/original"}
    calls = []

    def prepare(*args):
        calls.append(args)
        return {"file_id": "original1", "filename": filename}

    monkeypatch.setattr(uploads, "_doc_row", lambda _id: row)
    monkeypatch.setattr(uploads.live, "available", lambda: available)
    monkeypatch.setattr(uploads.live, "download_package", lambda _id: pytest.fail("original file must not be packaged"))
    monkeypatch.setattr(uploads.frs, "prepare_download", prepare)

    out = uploads.prepare_download({"id": "u1"}, {"guid": "request1", "doc_id": row["id"]}, owner=owner)
    assert out["filename"] == filename
    assert calls == [("u1", "request1", row["file_path"], filename)]


def test_package_download_failure_does_not_fall_back_to_incomplete_html(monkeypatch):
    row = {"id": "08c6b7f1", "kind": "document", "filename": "manual.html",
           "file_path": "knowledge/manual/manual.html", "ftp_dir": "knowledge/manual"}

    def package(_id):
        raise uploads.live.LegacyKnowledgeError("手册附件读取失败")

    monkeypatch.setattr(uploads, "_doc_row", lambda _id: row)
    monkeypatch.setattr(uploads.live, "available", lambda: True)
    monkeypatch.setattr(uploads.live, "download_package", package)
    monkeypatch.setattr(uploads.frs, "prepare_download", lambda *args: pytest.fail("must not download incomplete HTML"))

    with pytest.raises(AppError, match="手册附件读取失败"):
        uploads.prepare_download({"id": "u1"}, {"guid": "request1", "doc_id": row["id"]})


def test_package_staging_failure_cleans_temporary_file_and_keeps_error(monkeypatch):
    row = {"id": "08c6b7f1", "kind": "document", "filename": "manual.html",
           "file_path": "knowledge/manual/manual.html", "ftp_dir": "knowledge/manual"}
    paths = []

    def stage(user_id, guid, filename, ftp_key, path):
        paths.append(path)
        assert path.read_bytes() == b"package"
        raise OSError("FRS unavailable")

    monkeypatch.setattr(uploads, "_doc_row", lambda _id: row)
    monkeypatch.setattr(uploads.live, "available", lambda: True)
    monkeypatch.setattr(uploads.live, "download_package", lambda _id: (b"package", "manual.zip"))
    monkeypatch.setattr(uploads.frs, "stage_file", stage)
    monkeypatch.setattr(uploads.frs, "prepare_download", lambda *args: pytest.fail("must not downgrade on staging failure"))

    with pytest.raises(OSError, match="FRS unavailable"):
        uploads.prepare_download({"id": "u1"}, {"guid": "request1", "doc_id": row["id"]})
    assert paths and not paths[0].exists()


def test_commit_refuses_before_file_is_stored(monkeypatch):
    monkeypatch.setattr(
        uploads,
        "get",
        lambda key: {"user_id": "u1", "service": "knowledge-server", "filename": "a.exe", "status": "pending", "payload": {}},
    )
    with pytest.raises(AppError):
        uploads.commit_upload("abc123")
