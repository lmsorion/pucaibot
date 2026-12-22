"""author:AI_orion 配置手册的版本关联、入库和 HTML 资源预览回归。"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from threading import Event
from time import monotonic, sleep
from urllib.parse import unquote
from zipfile import ZipFile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from pucaibot.common.errors import AppError
from pucaibot.services.has.app import app
from pucaibot.services.iam import jenkins
from pucaibot.services.manuals import repo
from pucaibot.services.manuals.export_jobs import _unique_document_path
from pucaibot.services.manuals import routes


def test_preview_ticket_signature_can_contain_delimiter(monkeypatch):
    class Signature:
        def digest(self):
            return b"." + b"x" * 31

    monkeypatch.setattr(routes.hmac, "new", lambda *args: Signature())
    assert routes._preview_grant_get(routes._preview_grant_put("manual-id")) == "manual-id"
from pucaibot.services.manuals.app import app as manuals_app


@pytest.fixture
def manuals_client(client, monkeypatch, tmp_path):
    monkeypatch.setenv("LEGACY_AIBOT_CONFIG", str(tmp_path / "no-postgres.toml"))
    monkeypatch.setenv("MANUALS_DB", str(tmp_path / "manuals.sqlite3"))
    monkeypatch.setenv("FRS_TEMP_DIR", str(tmp_path / "frs"))
    with TestClient(app) as login_client, TestClient(manuals_app) as authenticated:
        login = login_client.post("/api/auth/login", json={"username": "orion", "password": "orion"})
        assert login.status_code == 200, login.text
        authenticated.cookies.set("aibot_session", login_client.cookies.get("aibot_session"))
        yield authenticated


def _version(client, name):
    result = client.post("/api/manuals/versions", json={"name": name})
    assert result.status_code == 201, result.text
    return result.json()["id"]


def _zip(entries):
    file = BytesIO()
    with ZipFile(file, "w") as archive:
        for name, body in entries.items():
            archive.writestr(name, body)
    return file.getvalue()


def _upload(client, filename, content, *versions, title=None):
    fields = {"version_ids": list(versions)}
    if title is not None:
        fields["title"] = title
    return client.post("/api/manuals/upload", data=fields, files={"file": (filename, content)})


def test_catalog_groups_and_searches_saved_manuals(manuals_client):
    client = manuals_client
    current = _version(client, "PUC 4.5")
    older = _version(client, "PUC 4.2")
    empty = _version(client, "PUC 4.6")
    assert client.post("/api/manuals/versions", json={"name": "puc ４.５"}).status_code == 409

    html = "<html><body><p>网关配置参数</p><section hidden>不应索引</section></body></html>".encode()
    result = _upload(client, "网关.htm", html, current, older, current, title="操作指南")
    assert result.status_code == 201, result.text
    manual = result.json()
    assert manual["title"] == manual["filename"] == "网关.htm"
    assert manual["preview_has_text"] is True
    assert set(manual["version_ids"]) == {current, older}
    assert len(manual["version_ids"]) == 2
    assert repo.get_original(manual["id"])[2] == html

    result = client.get("/api/manuals/catalog")
    assert result.status_code == 200, result.text
    assert {version["id"] for version in result.json()["versions"]} == {current, older}
    assert empty not in {version["id"] for version in result.json()["versions"]}
    fresh = client.get(manual["preview_refresh_url"])
    assert fresh.status_code == 200
    assert client.get(fresh.json()["url"]).status_code == 200
    assert [item["id"] for item in result.json()["manuals"]] == [manual["id"]]
    for term in ("配置参数", "网关.htm", "puc 4.2"):
        assert [item["id"] for item in client.get("/api/manuals/catalog", params={"q": term}).json()["manuals"]] == [manual["id"]]
    for term in ("不应索引", "操作指南", "%", "_"):
        assert client.get("/api/manuals/catalog", params={"q": term}).json()["manuals"] == []


def test_zip_preview_assets_are_scoped_and_download_preserves_bytes(manuals_client):
    client = manuals_client
    version = _version(client, "4.0")
    css = b"body { color: navy; }"
    package = _zip({
        "版本/手册.html": '<!doctype html><link rel="stylesheet" href="assets/main.css"><p>操作步骤</p>',
        "版本/assets/main.css": css,
    })
    assert _upload(client, "配置手册.zip", package, version).status_code == 400
    row = routes._prepare_upload("配置手册.zip", package, [version], "legacy", "legacy")
    manual = client.get("/api/manuals/catalog").json()["manuals"][0]
    assert manual["id"] == row["id"]

    original = client.get(manual["download_url"])
    assert original.content == package
    assert original.headers["content-disposition"].startswith("attachment;")
    offline = client.post("/api/manuals/export", json={"version": version})
    assert offline.status_code == 200, offline.text
    with ZipFile(BytesIO(offline.content)) as archive:
        entry = next(name for name in archive.namelist() if name.endswith("/版本/手册.html"))
        assert "操作步骤".encode() in archive.read(entry)
        assert archive.read(entry.rsplit("/", 1)[0] + "/assets/main.css") == css
    preview = client.get(manual["preview_url"], follow_redirects=False)
    assert preview.status_code == 200
    link = manual["preview_url"]
    assert link.startswith("/api/manuals/preview-assets/")
    with TestClient(manuals_app) as unauthenticated:
        assert unauthenticated.get(manual["download_url"]).status_code == 401
        assert unauthenticated.get("/api/manuals/catalog").status_code == 401
        page = unauthenticated.get(link)
        assert "操作步骤" in page.text
        assert page.headers["content-security-policy"].startswith("sandbox; default-src 'none';")
        assert page.headers["referrer-policy"] == "no-referrer"
        assert "max-age=1800" in page.headers["cache-control"]
        asset = unauthenticated.get(link.rsplit("/", 1)[0] + "/assets/main.css")
        assert asset.content == css
        assert asset.headers["content-type"].startswith("text/css")
        assert unauthenticated.get("/api/manuals/preview-assets/" + "x" * 43 + "/file.svg").status_code == 404


def test_manual_upload_rejects_invalid_files_and_rolls_back(manuals_client):
    client = manuals_client
    version = _version(client, "4.3")
    html = b"<p>Configuration</p>"
    invalid_uploads = (
        ("no-version.html", html, ()),
        ("stale-version.html", html, (version, "unknown")),
        ("unsupported.pdf", html, (version,)),
        ("renamed.html", b"Plain text", (version,)),
        ("bad.zip", b"Not a zip", (version,)),
        ("no-html.zip", _zip({"readme.txt": "Text"}), (version,)),
        ("missing-css.zip", _zip({"guide.html": '<link href="missing.css"><p>Manual</p>'}), (version,)),
        ("multi-html.zip", _zip({"one.html": html, "two.html": html}), (version,)),
    )
    for filename, content, versions in invalid_uploads:
        rejected = _upload(client, filename, content, *versions)
        assert rejected.status_code == 400, (filename, rejected.text)
    assert client.get("/api/manuals/catalog").json()["manuals"] == []


def test_duplicate_manual_filename_is_rejected_across_versions(manuals_client):
    client = manuals_client
    current = _version(client, "4.5")
    older = _version(client, "4.2")
    original = b"<p>Original</p>"
    uploaded = _upload(client, "Guide.HTML", original, current)
    assert uploaded.status_code == 201, uploaded.text
    manual = uploaded.json()

    for filename in ("Guide.HTML", "guide.html", "Ｇｕｉｄｅ.html"):
        duplicate = _upload(client, filename, b"<p>New file</p>", older)
        assert duplicate.status_code == 409, duplicate.text
        assert "改名后重新上传" in duplicate.json()["detail"]
    assert client.get(manual["download_url"]).content == original
    assert [item["id"] for item in client.get("/api/manuals/catalog").json()["manuals"]] == [manual["id"]]
    assert _upload(client, "Guide.htm", original, older).status_code == 201


def test_manual_owner_and_admin_can_manage_original_file(manuals_client, monkeypatch):
    admin = manuals_client
    monkeypatch.setenv("JENKINS_ENABLED", "true")
    monkeypatch.setenv("JENKINS_URL", "http://jenkins.example")
    monkeypatch.setenv("IAM_JENKINS_ADMINS", "")
    monkeypatch.setattr(jenkins, "verify_jenkins_credentials", lambda *_: True)
    monkeypatch.setattr(jenkins, "fetch_jenkins_profile", lambda _, name, password: jenkins.JenkinsIdentity(
        login=name, full_name="手册维护员",
    ))
    current = _version(admin, "4.5")
    older = _version(admin, "4.2")
    original = _zip({"guide.html": '<link href="main.css"><p>原始正文</p>', "main.css": "body{}"})
    routes._prepare_upload("Reserved.zip", original, [older], "legacy", "legacy")

    with TestClient(app) as owner_login, TestClient(app) as reader_login, TestClient(manuals_app) as owner, TestClient(manuals_app) as reader:
        assert owner_login.post("/api/auth/login", json={"username": "manual-owner", "password": "fixture"}).status_code == 200
        assert reader_login.post("/api/auth/login", json={"username": "manual-reader", "password": "fixture"}).status_code == 200
        owner.cookies.set("aibot_session", owner_login.cookies.get("aibot_session"))
        reader.cookies.set("aibot_session", reader_login.cookies.get("aibot_session"))
        routes._prepare_upload("First.zip", original, [current, older], "manual-owner", "手册维护员")
        manual = owner.get("/api/manuals/catalog", params={"q": "First.zip"}).json()["manuals"][0]
        assert manual["uploaded_by"] == {"id": "manual-owner", "display_name": "手册维护员"}
        assert manual["can_manage"] is True
        with repo._database() as db:
            db.query("UPDATE {prefix}configuration_manuals SET created_by_name = '' WHERE id = %s", (manual["id"],))
        repo.backfill_uploader_names()
        reader_manual = reader.get("/api/manuals/catalog", params={"q": "First.zip"}).json()["manuals"][0]
        assert reader_manual["uploaded_by"] == manual["uploaded_by"]
        assert reader_manual["can_manage"] is False
        endpoint = f"/api/manuals/{manual['id']}"
        assert reader.patch(endpoint, json={"filename": "Renamed.zip"}).status_code == 403
        assert reader.delete(endpoint).status_code == 403
        assert owner.patch(endpoint, json={"filename": "Renamed.html"}).status_code == 400
        assert owner.patch(endpoint, json={"filename": "ｒｅｓｅｒｖｅｄ.ZIP"}).status_code == 409
        renamed = owner.patch(endpoint, json={"filename": "Renamed.zip"})
        assert renamed.status_code == 200, renamed.text
        assert renamed.json()["title"] == renamed.json()["filename"] == "Renamed.zip"
        assert set(renamed.json()["version_ids"]) == {current, older}
        download = reader.get(manual["download_url"])
        assert download.content == original
        assert download.headers["content-disposition"].endswith("Renamed.zip")
        assert "原始正文" in reader.get(manual["preview_url"]).text
        assert reader.get("/api/manuals/catalog", params={"q": "First.zip"}).json()["manuals"] == []
        assert admin.get("/api/manuals/catalog", params={"q": "Renamed.zip"}).json()["manuals"][0]["can_manage"] is True

        original_key = repo._ftp_key(manual["id"], "")
        preview_key = repo._ftp_key(manual["id"], "guide.html")
        css_key = repo._ftp_key(manual["id"], "main.css")
        assert repo._pull_blob(original_key) == original
        result = admin.delete(endpoint)
        assert result.status_code == 204, result.text
        assert reader.get(manual["download_url"]).status_code == 404
        assert reader.get(manual["preview_url"]).status_code == 404
        assert admin.get("/api/manuals/catalog", params={"q": "Renamed.zip"}).json()["manuals"] == []
        for key in (original_key, preview_key, css_key):
            with pytest.raises(AppError) as missing:
                repo._pull_blob(key)
            assert missing.value.name == "not_found"


def test_replace_and_export_manual(manuals_client):
    client = manuals_client
    version = _version(client, "4.8")
    uploaded = _upload(client, "Guide.html", b"<p>Old body</p>", version)
    assert uploaded.status_code == 201
    manual = uploaded.json()
    replacement = b'<p id="body">New body</p><a href="#body">Go</a><img src="data:image/png;base64,AA=="><script>window.guide = true</script>'
    response = client.post(f"/api/manuals/{manual['id']}/replace", files={"file": ("New.htm", replacement)})
    assert response.status_code == 200, response.text
    assert response.json()["version_ids"] == [version]
    assert client.get(manual["download_url"]).content == replacement
    filenames = set()
    for selection, scope in (({"ids": [manual["id"]]}, "已选手册"), ({"version": version}, "4.8"), ({"version": version}, "4.8")):
        exported = client.post("/api/manuals/export", json=selection)
        assert exported.status_code == 200
        filename = unquote(exported.headers["content-disposition"]).split("''", 1)[1]
        assert filename.startswith(f"配置手册-{scope}-") and filename.endswith(".zip")
        assert filename not in filenames
        filenames.add(filename)
        with ZipFile(BytesIO(exported.content)) as archive:
            index = archive.read("index.html")
            assert b"Guide.html" in index and b"<iframe" not in index
            assert archive.namelist() == ["手册/Guide.html", "index.html"]
            assert archive.read("手册/Guide.html") == replacement


def test_export_paths_remain_unique_when_suffix_is_already_used():
    used = {"guide.html", "guide-manualid.html", "guide-manualid-2.html"}
    assert _unique_document_path("Guide.HTML", "manualid", used) == "手册/Guide-manualid-3.HTML"


def test_export_job_reports_progress_and_serves_owner_download(manuals_client, monkeypatch):
    client = manuals_client
    version = _version(client, "4.9")
    original = b"<p>Offline guide</p>"
    uploaded = _upload(client, "Guide.html", original, version)
    assert uploaded.status_code == 201, uploaded.text
    manual = uploaded.json()
    entered, release = Event(), Event()
    get_original = repo.get_original

    def slowed(manual_id, *, timeout):
        entered.set()
        assert release.wait(5)
        return get_original(manual_id, timeout=timeout)

    monkeypatch.setattr(repo, "get_original", slowed)
    result = client.post("/api/manuals/export-jobs", json={"version": version})
    assert result.status_code == 202, result.text
    assert result.json()["state"] == "queued"
    endpoint = "/api/manuals/export-jobs/" + result.json()["id"]
    try:
        assert entered.wait(3)
        active = client.get(endpoint).json()
        assert (active["state"], active["done"], active["total"]) == ("packing", 0, 1)
        assert client.get(endpoint + "/download").status_code == 409
        with TestClient(manuals_app) as guest:
            assert guest.get(endpoint).status_code == 401
    finally:
        release.set()
    deadline = monotonic() + 5
    state = client.get(endpoint).json()
    while state["state"] in {"queued", "packing"} and monotonic() < deadline:
        sleep(0.02)
        state = client.get(endpoint).json()
    assert (state["state"], state["done"], state["total"]) == ("ready", 1, 1), state
    download = client.get(endpoint + "/download")
    assert download.status_code == 200
    assert download.headers["x-accel-buffering"] == "no"
    assert unquote(download.headers["content-disposition"]).endswith(state["filename"])
    with ZipFile(BytesIO(download.content)) as archive:
        assert b"Guide.html" in archive.read("index.html")
        assert archive.read("手册/Guide.html") == original


def test_manual_delete_retries_failed_file_cleanup(manuals_client, monkeypatch):
    client = manuals_client
    version = _version(client, "4.4")
    html = b"<p>Configuration</p>"
    uploaded = _upload(client, "Cleanup.html", html, version)
    assert uploaded.status_code == 201, uploaded.text
    manual = uploaded.json()
    key = repo._ftp_key(manual["id"], "")

    def unavailable_storage(_manual_id, _keys):
        raise RuntimeError("temporary FTP error")

    with monkeypatch.context() as patch:
        patch.setattr(repo.frs, "delete_manual_files", unavailable_storage)
        deleted = client.delete(f"/api/manuals/{manual['id']}")
        assert deleted.status_code == 204, deleted.text
        assert repo.drain_manual_cleanup() == 0
        assert client.get(manual["preview_url"]).status_code == 404
        assert repo._pull_blob(key) == html

    assert repo.drain_manual_cleanup() == 1
    assert repo.drain_manual_cleanup() == 0
    with pytest.raises(AppError) as missing:
        repo._pull_blob(key)
    assert missing.value.name == "not_found"


def test_concurrent_manual_uploads_can_only_claim_a_filename_once(manuals_client):
    version = _version(manuals_client, "4.5")
    original = b"<p>Concurrent upload</p>"

    def attempt(filename):
        try:
            repo.create_manual(
                title=filename, filename=filename, content_type="text/html",
                original=original, preview_entry=filename, version_ids=[version],
                assets={filename: ("text/html", original)},
            )
        except AppError as exc:
            return exc.name
        return "created"

    with ThreadPoolExecutor(max_workers=4) as workers:
        outcomes = list(workers.map(attempt, ("Guide.html", "GUIDE.HTML", "Ｇｕｉｄｅ.html", "guide.html")))
    assert outcomes.count("created") == 1
    assert outcomes.count("conflict") == 3
    assert len(repo.list_manuals()) == 1


def test_preview_reports_empty_text_and_page_has_loading_feedback(manuals_client):
    version = _version(manuals_client, "4.6")
    uploaded = _upload(manuals_client, "图片手册.html", b'<html><body><img src="data:image/png;base64,AA=="></body></html>', version)
    assert uploaded.status_code == 201, uploaded.text
    assert uploaded.json()["preview_has_text"] is False

    root = Path(__file__).resolve().parents[1] / "web" / "static"
    page = (root / "manuals.html").read_text(encoding="utf-8")
    script = (root / "manuals.js").read_text(encoding="utf-8")
    assert "manualPreviewState" in page and "正在加载预览" in page
    assert "预览加载时间较长" in script and "预览加载失败" in script
    assert "未检测到可见文字" in script and "manualPreviewRetry" in script


def test_manual_upload_page_uses_version_management_search():
    root = Path(__file__).resolve().parents[1] / "web" / "static"
    page = (root / "manuals.html").read_text(encoding="utf-8")
    script = (root / "manuals.js").read_text(encoding="utf-8")
    assert "manualVersionQuery" in page and "按版本号查询" in page
    assert "manualVersionChips" in page and "manualVersionOptions" in page
    assert "manualVersionForm" not in page and "manualVersionCreate" not in page
    assert "/api/version-management/options" in script
    assert "selectedVersions" in script


def test_large_html_preview_is_stored_in_frs_and_cached(manuals_client, monkeypatch):
    version = _version(manuals_client, "4.7")
    html = ("<html><body><p>" + "重复内容" * 5000 + "</p></body></html>").encode()
    uploaded = _upload(manuals_client, "大手册.html", html, version)
    assert uploaded.status_code == 201, uploaded.text
    manual = uploaded.json()

    with repo._database() as db:
        stored = db.query(
            "SELECT ftp_key, size, content FROM {prefix}configuration_manual_files WHERE manual_id = %s AND path = %s",
            (manual["id"], "大手册.html"), binary=True,
        )[0]
    assert stored["ftp_key"].startswith("configuration-manuals/")
    assert stored["size"] == len(html)
    assert bytes(stored["content"]) == b""
    with repo._database() as db:
        original_key = db.query(
            "SELECT ftp_key FROM {prefix}configuration_manual_files WHERE manual_id = %s AND path = ''",
            (manual["id"],),
        )[0]["ftp_key"]
    assert stored["ftp_key"] == original_key
    assert repo.get_preview_asset(manual["id"], "大手册.html")[1] == html

    def unavailable_ftp(_key):
        raise AssertionError("cached preview must not download the bytes again")

    monkeypatch.setattr(repo, "_pull_blob", unavailable_ftp)
    assert repo.get_preview_asset(manual["id"], "大手册.html")[1] == html


def test_html_upload_keeps_embedded_images_in_the_original_ftp_file(manuals_client):
    import base64

    version = _version(manuals_client, "4.8")
    image = b"\x89PNG\r\n" + b"image-bytes" * 1000
    source = '<html><body><h1>先显示正文</h1><img src="data:image/png;base64,'.encode() + base64.b64encode(image) + b'"></body></html>'
    uploaded = _upload(manuals_client, "内嵌图片.html", source, version)
    assert uploaded.status_code == 201, uploaded.text
    manual = uploaded.json()

    preview = repo.get_preview_asset(manual["id"], "内嵌图片.html")[1]
    assert preview == source
    assert repo.get_original(manual["id"])[2] == source
    with repo._database() as db:
        rows = db.query(
            "SELECT path, ftp_key FROM {prefix}configuration_manual_files WHERE manual_id = %s ORDER BY path",
            (manual["id"],),
        )
    assert [row["path"] for row in rows] == ["", "内嵌图片.html"]
    assert rows[0]["ftp_key"] == rows[1]["ftp_key"]


def test_legacy_database_blobs_migrate_to_frs(manuals_client):
    version = _version(manuals_client, "4.9")
    source = b"<html><body><p>legacy manual</p></body></html>"
    uploaded = _upload(manuals_client, "历史手册.html", source, version)
    assert uploaded.status_code == 201, uploaded.text
    manual = uploaded.json()
    with repo._database() as db:
        db.query(
            "UPDATE {prefix}configuration_manual_files SET ftp_key = '', size = 0, content = %s WHERE manual_id = %s",
            (source, manual["id"]),
        )
    with repo._PREVIEW_CACHE_LOCK:
        repo._PREVIEW_CACHE.clear()
        repo._PREVIEW_CACHE_BYTES = 0

    result = repo.migrate_legacy_files()
    assert result["failed"] == 0
    assert result["moved"] == 2
    with repo._database() as db:
        rows = db.query(
            "SELECT ftp_key, size, content FROM {prefix}configuration_manual_files WHERE manual_id = %s",
            (manual["id"],),
        )
    assert all(row["ftp_key"].startswith("configuration-manuals/") for row in rows)
    assert all(row["size"] == len(source) and bytes(row["content"]) == b"" for row in rows)
