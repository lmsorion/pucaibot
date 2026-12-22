"""author:AI_orion 验证方案原件、关联标签和文档操作权限。"""
from contextlib import closing
from io import BytesIO
import sqlite3
from time import monotonic, sleep
from zipfile import ZipFile

from fastapi.testclient import TestClient

from pucaibot.services.designs.app import app
from pucaibot.services.designs import repo
from pucaibot.services.designs.export_jobs import _entry_name
from pucaibot.services.iam import jenkins
from pucaibot.services.version_management import projects, repo as release_repo


def test_design_package_roundtrip_and_management_permissions(client, monkeypatch, tmp_path):
    monkeypatch.setenv("DESIGNS_DB", str(tmp_path / "designs.sqlite3"))
    monkeypatch.setenv("VERSION_MANAGEMENT_DB", str(tmp_path / "releases.sqlite3"))
    monkeypatch.setenv("LEGACY_AIBOT_CONFIG", str(tmp_path / "no-postgres.toml"))
    monkeypatch.setenv("JENKINS_ENABLED", "true")
    monkeypatch.setenv("JENKINS_URL", "http://jenkins.example")
    monkeypatch.setenv("IAM_JENKINS_ADMINS", "")
    monkeypatch.setattr(jenkins, "verify_jenkins_credentials", lambda *_: True)
    monkeypatch.setattr(jenkins, "fetch_jenkins_profile", lambda _, name, password: jenkins.JenkinsIdentity(
        login=name, full_name="方案作者",
    ))
    markdown = "# 部署架构\n\n![拓扑](../images/拓扑.svg)\n"
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="30" height="20"/></svg>'
    original = BytesIO()
    with ZipFile(original, "w") as archive:
        archive.writestr("方案/docs/架构.md", markdown)
        archive.writestr("方案/images/拓扑.svg", svg)

    def sign_in(name, password, session):
        logged_in = client.post("/api/auth/login", json={"username": name, "password": password})
        assert logged_in.status_code == 200, logged_in.text
        session.cookies.set("aibot_session", client.cookies.get("aibot_session"))

    with TestClient(app) as owner, TestClient(app) as reader, TestClient(app) as admin, TestClient(app) as guest:
        assert guest.get("/api/designs").status_code == 401
        sign_in("design-author", "fixture", owner)
        sign_in("design-reader", "fixture", reader)
        sign_in("orion", "orion", admin)
        branches = {branch["name"]: branch["id"] for branch in projects.list_branches()}
        catalog = [projects.create_project(branches[branch], "客户项目 " + branch, "orion") for branch in ("V4.1", "V4.2")]
        releases = [
            release_repo.create_version({"name": branch + ".0.1", "release_date": "2026-12-07"}, "orion")
            for branch in ("V4.1", "V4.2")
        ]
        labels = {"project_id": catalog[0]["id"], "base_version_id": releases[0]["id"]}
        files = {"file": ("部署方案.zip", original.getvalue())}
        assert owner.post(
            "/api/designs", files=files, data={**labels, "base_version_id": releases[1]["id"]},
        ).status_code == 400
        uploaded = owner.post("/api/designs", files=files, data=labels)
        assert uploaded.status_code == 201, uploaded.text
        item = uploaded.json()
        assert item["title"] == "部署方案" and item["uploader"] == "方案作者" and item["can_manage"]
        assert item["branch_name"] == "V4.1"
        assert item["project_name"] == catalog[0]["name"]
        assert item["base_version_name"] == releases[0]["name"]
        endpoint = f"/api/designs/{item['id']}"
        assert reader.get("/api/designs", params={"q": "架构"}).json()["items"] == [{**item, "can_manage": False}]
        assert reader.get("/api/designs", params={"q": catalog[0]["name"]}).json()["items"]
        view = reader.get(endpoint + "/preview").json()
        assert view["markdown"] == markdown and view["base_path"] == "方案/docs"
        image_url = view["assets"]["方案/images/拓扑.svg"]
        assert guest.get(image_url).status_code == 401
        image = reader.get(image_url)
        assert image.content == svg and image.headers["content-security-policy"].startswith("sandbox;")
        assert reader.get(endpoint + "/download").content == original.getvalue()
        assert reader.post("/api/designs/export-jobs", json={"ids": [item["id"]], "branch_id": item["branch_id"]}).status_code == 400
        names = set()
        for selection, scope in (({"ids": [item["id"]]}, "已选方案"), ({"branch_id": item["branch_id"]}, "V4.1")):
            started = reader.post("/api/designs/export-jobs", json=selection)
            assert started.status_code == 202 and started.json()["state"] == "queued"
            job_url = f"/api/designs/export-jobs/{started.json()['id']}"
            assert owner.get(job_url).status_code == 404
            deadline = monotonic() + 5
            while True:
                state = reader.get(job_url).json()
                if state["state"] not in {"queued", "packing"} or monotonic() >= deadline:
                    break
                sleep(0.03)
            assert (state["state"], state["done"], state["total"]) == ("ready", 1, 1), state
            assert state["filename"].startswith(f"方案设计-{scope}-")
            names.add(state["filename"])
            exported = reader.get(job_url + "/download")
            assert exported.status_code == 200
            with ZipFile(BytesIO(exported.content)) as archive:
                assert archive.namelist() == ["部署方案.zip"]
                assert archive.read("部署方案.zip") == original.getvalue()
        assert len(names) == 2
        assert reader.patch(endpoint, json={"title": "禁止"}).status_code == 403
        assert reader.put(endpoint + "/file", files={"file": ("方案.md", b"# Denied")}).status_code == 403
        assert reader.delete(endpoint).status_code == 403
        assert owner.patch(endpoint, json={"project_id": catalog[1]["id"]}).status_code == 400
        assert owner.patch(endpoint, json={**labels, "base_version_id": releases[1]["id"]}).status_code == 400

        assert owner.patch(endpoint, json={"title": "新版方案"}).json()["title"] == "新版方案"
        changed = owner.patch(endpoint, json={"project_id": catalog[1]["id"], "base_version_id": releases[1]["id"]})
        assert changed.status_code == 200 and changed.json()["branch_name"] == "V4.2"
        replacement = "# 更新后的正文\n".encode()
        result = owner.put(endpoint + "/file", files={"file": ("方案.markdown", replacement)})
        assert result.status_code == 200 and result.json()["title"] == "新版方案"
        assert result.json()["base_version_id"] == releases[1]["id"]
        assert result.json()["project_id"] == catalog[1]["id"]
        release_repo.delete_version(releases[1]["id"])
        assert reader.get("/api/designs").json()["items"][0]["base_version_name"] == releases[1]["name"]
        assert reader.get(image_url).status_code == 404
        assert reader.get(endpoint + "/download").content == replacement
        attachments = {"测试报告.pdf": b"sample report", "参数表.xlsx": b"sample workbook"}
        attached = owner.post("/api/designs", data=labels, files=[
            ("file", ("附录验收.md", replacement)),
            *(("attachments", (name, content)) for name, content in attachments.items()),
        ])
        assert attached.status_code == 201, attached.text
        extra = attached.json()
        assert extra["attachment_count"] == 2
        extra_url = f"/api/designs/{extra['id']}"
        preview = reader.get(extra_url + "/preview").json()
        individual = {file["filename"]: file["download_url"] for file in preview["attachments"]}
        assert individual.keys() == attachments.keys()
        for name, content in attachments.items():
            assert guest.get(individual[name]).status_code == 401
            assert reader.get(individual[name]).content == content
            assert reader.get(individual[name].replace(extra["id"], item["id"])).status_code == 404
        duplicate = owner.put(extra_url + "/file", files=[
            ("file", ("附录验收.md", b"# Must roll back")),
            ("attachments", ("测试报告.pdf", b"duplicate")),
        ])
        assert duplicate.status_code == 409, duplicate.text
        appended = owner.put(extra_url + "/file", files=[
            ("file", ("附录验收.md", replacement)),
            ("attachments", ("新增资料.txt", b"sample resource")),
        ])
        assert appended.status_code == 200 and appended.json()["attachment_count"] == 3
        attachments["新增资料.txt"] = b"sample resource"
        downloaded = reader.get(extra_url + "/download")
        assert downloaded.status_code == 200 and downloaded.headers["content-type"] == "application/zip"
        with ZipFile(BytesIO(downloaded.content)) as archive:
            assert archive.read("附录验收.md") == replacement
            assert {name: archive.read("附录与资源/" + name) for name in attachments} == attachments
        started = reader.post("/api/designs/export-jobs", json={"ids": [item["id"], extra["id"]]}).json()
        job_url = f"/api/designs/export-jobs/{started['id']}"
        deadline = monotonic() + 5
        while True:
            state = reader.get(job_url).json()
            if state["state"] not in {"queued", "packing"} or monotonic() >= deadline:
                break
            sleep(0.03)
        assert state["state"] == "ready", state
        with ZipFile(BytesIO(reader.get(job_url + "/download").content)) as archive:
            assert archive.read("方案.markdown") == replacement
            prefix = "含附录方案/附录验收.md/"
            assert archive.read(prefix + "附录验收.md") == replacement
            assert {name: archive.read(prefix + "附录与资源/" + name) for name in attachments} == attachments
        assert admin.delete(extra_url).status_code == 204
        assert reader.get(individual["测试报告.pdf"]).status_code == 404
        assert admin.delete(endpoint).status_code == 204
        assert reader.get(endpoint + "/preview").status_code == 404
        assert reader.get("/api/designs").json()["items"] == []

        cases = (
            ({}, (None, None, None)),
            ({"branch_id": branches["V4.2"]}, (branches["V4.2"], None, None)),
            ({"project_id": catalog[0]["id"]}, (branches["V4.1"], catalog[0]["id"], None)),
            ({"base_version_id": releases[0]["id"]}, (branches["V4.1"], None, releases[0]["id"])),
        )
        for tags, expected in cases:
            response = owner.post("/api/designs", data=tags, files={"file": ("可选分类.md", replacement)})
            assert response.status_code == 201, response.text
            result = response.json()
            keys = ("branch_id", "project_id", "base_version_id")
            assert tuple(result[key] for key in keys) == expected
            url = f"/api/designs/{result['id']}"
            cleared = owner.patch(url, json=dict.fromkeys(keys, ""))
            assert cleared.status_code == 200, cleared.text
            assert all(cleared.json()[key] is None for key in keys)
            assert owner.delete(url).status_code == 204

    with repo._database() as db:
        assert not db.query("SELECT design_id FROM {prefix}design_document_content")
        assert not db.query("SELECT design_id FROM {prefix}design_document_assets")
        assert not db.query("SELECT design_id FROM {prefix}design_document_attachments")


def test_export_trims_long_filename_suffix_and_preserves_unique_names():
    used = set()
    filename = "附件." + "资" * 120
    first = _entry_name(filename, used)
    second = _entry_name(filename, used)
    assert first != second
    assert all(len(entry.encode("utf-8")) <= 255 for entry in (first, second))
    assert _entry_name("参数表.xlsx", used) == "参数表.xlsx"


def test_design_rejects_invalid_packs(client, monkeypatch, tmp_path):
    monkeypatch.setenv("DESIGNS_DB", str(tmp_path / "designs.sqlite3"))
    monkeypatch.setenv("LEGACY_AIBOT_CONFIG", str(tmp_path / "no-postgres.toml"))
    assert client.post("/api/auth/login", json={"username": "orion", "password": "orion"}).status_code == 200
    with TestClient(app) as session:
        session.cookies.set("aibot_session", client.cookies.get("aibot_session"))
        for files in (
            {"main.md": "# Title", "../escape.png": b"image"},
            {"image.png": b"image"},
            {"one.md": "# One", "two.md": "# Two"},
            {"main.md": "# Title", "script.js": b"code"},
        ):
            body = BytesIO()
            with ZipFile(body, "w") as zip_file:
                for path, content in files.items():
                    zip_file.writestr(path, content)
            response = session.post(
                "/api/designs", files={"file": ("bad.zip", body.getvalue())},
                data={"project_id": "placeholder", "base_version_id": "placeholder"},
            )
            assert response.status_code == 400, response.text
        assert session.get("/api/designs").json()["items"] == []


def test_legacy_designs_keep_null_labels(monkeypatch, tmp_path):
    path = tmp_path / "legacy.sqlite3"
    monkeypatch.setenv("DESIGNS_DB", str(path))
    monkeypatch.setenv("LEGACY_AIBOT_CONFIG", str(tmp_path / "no-postgres.toml"))
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("""
            CREATE TABLE design_documents (
                id TEXT PRIMARY KEY, title TEXT NOT NULL, filename TEXT NOT NULL, uploader TEXT NOT NULL,
                updated_at TEXT NOT NULL, size BIGINT NOT NULL, created_by TEXT NOT NULL, search_key TEXT NOT NULL
            )
        """)
        connection.execute(
            "INSERT INTO design_documents VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ("old", "old", "old.md", "user", "2026-12-07", 3, "user", "old"),
        )
        connection.commit()

    row = repo.list_designs()[0]
    assert row["project_id"] is None and row["base_version_id"] is None and row["branch_id"] is None
    assert repo.update_design("old", {"id": "user"}, title="Updated")["title"] == "Updated"
