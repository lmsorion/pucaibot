from pathlib import Path
from io import BytesIO
import json

import openpyxl
import pytest
from fastapi.testclient import TestClient

from pucaibot.common.errors import unavailable
from pucaibot.services.authorization import catalog as authorization
from pucaibot.services.authorization.app import app as authorization_app
from pucaibot.services.has.app import app as has_app
from pucaibot.services.iam import jenkins
from pucaibot.services.version_management import build_guides, jenkins_catalog, repo, server_branches
from pucaibot.services.version_management.app import app as version_app


def _login(client):
    response = client.post("/api/auth/login", json={"username": "orion", "password": "orion"})
    assert response.status_code == 200


@pytest.fixture
def version_client(client):
    _login(client)
    with TestClient(version_app) as standalone:
        standalone.cookies.set("aibot_session", client.cookies.get("aibot_session"))
        yield standalone


@pytest.fixture
def branch_catalog(monkeypatch):
    calls = []

    def fetch():
        calls.append(None)
        return ("br_demo_R4.3", "br_new_build_R4.3", "br_selected_job_R4.3")

    monkeypatch.setattr(server_branches, "_cache", (0, ()))
    monkeypatch.setattr(server_branches, "_fetch", fetch)
    return calls


def test_version_creation_requires_a_grant_for_ordinary_users(client, version_client, monkeypatch, tmp_path, branch_catalog):
    monkeypatch.setenv("VERSION_MANAGEMENT_DB", str(tmp_path / "versions.sqlite3"))
    monkeypatch.setenv("AUTHORIZATION_DB", str(tmp_path / "authorization.sqlite3"))
    monkeypatch.setenv("LEGACY_AIBOT_CONFIG", str(tmp_path / "absent.toml"))
    monkeypatch.setenv("JENKINS_ENABLED", "true")
    monkeypatch.setenv("JENKINS_URL", "http://jenkins.example")
    monkeypatch.setenv("IAM_JENKINS_ADMINS", "")
    monkeypatch.setattr(jenkins, "verify_jenkins_credentials", lambda *_: True)
    monkeypatch.setattr(jenkins, "fetch_jenkins_profile", lambda _, name, password: jenkins.JenkinsIdentity(
        login=name, full_name="版本发布用户",
    ))
    payload = {"release_date": "2026-12-04", "name": "V-create-permission"}
    endpoint = "/api/version-management"
    with TestClient(has_app) as sign_in, TestClient(version_app) as member, TestClient(authorization_app) as admin:
        login = sign_in.post("/api/auth/login", json={"username": "version-publisher", "password": "fixture"})
        assert login.status_code == 200, login.text
        member.cookies.set("aibot_session", sign_in.cookies.get("aibot_session"))
        admin.cookies.set("aibot_session", client.cookies.get("aibot_session"))
        assert version_client.get(endpoint).json()["can_create"] is True
        definitions = admin.get("/api/authorization").json()["permissions"]
        assert any(p["key"] == authorization.VERSION_MANAGEMENT_CREATE and p["delegable"] for p in definitions)
        assert member.get(endpoint).json()["can_create"] is False
        assert member.post(endpoint, json=payload).status_code == 403
        assert member.get(endpoint).json()["versions"] == []
        path = "/api/authorization/users/version-publisher"
        granted = admin.put(path, json={"permissions": [authorization.VERSION_MANAGEMENT_CREATE]})
        assert granted.status_code == 200, granted.text
        assert member.get(endpoint).json()["can_create"] is True
        created = member.post(endpoint, json=payload)
        assert created.status_code == 201, created.text
        assert created.json()["created_by"] == "version-publisher"
        assert admin.put(path, json={"permissions": []}).status_code == 200
        assert member.get(endpoint).json()["can_create"] is False
        assert member.post(endpoint, json={**payload, "name": "V-revoked"}).status_code == 403
        assert member.get(endpoint + "/options").status_code == 200

        branch_url, project_url = endpoint + "/branches", endpoint + "/projects"
        settings = member.get(branch_url).json()
        assert [b["name"] for b in settings["items"]] == ["V4.1", "V4.2", "V4.3"]
        assert settings["can_create_branch"] is settings["can_create_project"] is False
        branch_id = next(b["id"] for b in settings["items"] if b["name"] == "V4.3")
        branch_42 = next(b["id"] for b in settings["items"] if b["name"] == "V4.2")
        release = repo.create_version({
            "name": "4.3.00.42", "release_date": "2026-12-07", "attributes": {"branch": "V4.2"},
        }, "orion")
        options = endpoint + "/options"
        assert [r["id"] for r in member.get(options, params={"branch_id": branch_id}).json()["versions"]] == [release["id"]]
        assert member.get(options, params={"branch_id": branch_42}).json()["versions"] == []
        first = member.get(project_url, params={"branch_id": branch_id}).json()
        last = member.get(project_url, params={"branch_id": branch_id, "page": 99}).json()
        assert (first["total"], first["pages"], len(first["items"])) == (72, 4, 20)
        assert (last["page"], len(last["items"])) == (4, 12)
        result = member.get(project_url, params={"branch_id": branch_id, "q": "乌鲁"}).json()
        assert [item["name"] for item in result["items"]] == ["乌鲁木齐"]
        draft = {"branch_id": branch_id, "name": "新增项目"}
        assert member.post(project_url, json=draft).status_code == 403
        assert member.post(branch_url, json={"name": "V4.4"}).status_code == 403
        assert admin.put(path, json={"permissions": [authorization.VERSION_PROJECT_CREATE]}).status_code == 200
        assert member.get(branch_url).json()["can_create_project"] is True
        assert member.post(project_url, json=draft).status_code == 201
        assert member.post(project_url, json=draft).status_code == 409
        assert member.post(branch_url, json={"name": "V4.4"}).status_code == 403
        assert admin.put(path, json={"permissions": [authorization.VERSION_BRANCH_CREATE]}).status_code == 200
        assert member.post(branch_url, json={"name": "V4.4"}).status_code == 201
        assert member.post(project_url, json={**draft, "name": "撤权验收"}).status_code == 403

        guides = endpoint + "/build-guides"
        payload = {"major": "V4.3", "name": "br_demo_R4.3"}
        assert member.get(guides).json()["can_manage"] is False
        assert member.get(guides + "/branch-options").status_code == 403
        assert member.post(guides, json=payload).status_code == 403
        permission = authorization.VERSION_BUILD_GUIDES_MANAGE
        assert any(item["key"] == permission and item["delegable"] for item in definitions)
        assert admin.put(path, json={"permissions": [permission]}).status_code == 200
        assert member.get(guides).json()["can_manage"] is True
        assert member.get(guides + "/branch-options").json()["source"] == "live"
        guide = member.post(guides, json=payload)
        assert guide.status_code == 201
        guide_url = guides + "/" + guide.json()["id"]
        assert admin.put(path, json={"permissions": []}).status_code == 200
        assert member.put(guide_url, json=payload).status_code == 403
        assert member.delete(guide_url).status_code == 403


def test_build_guides_seed_search_and_keep_changes_after_reinitialization(version_client, monkeypatch, tmp_path, branch_catalog):
    db_path = tmp_path / "versions.sqlite3"
    monkeypatch.setenv("VERSION_MANAGEMENT_DB", str(db_path))
    monkeypatch.setenv("LEGACY_AIBOT_CONFIG", str(tmp_path / "absent.toml"))
    client = version_client
    endpoint = "/api/version-management/build-guides"
    with TestClient(version_app) as guest:
        assert guest.get(endpoint).status_code == 401

    connection = repo.sqlite3.connect(db_path)
    try:
        connection.execute("CREATE TABLE release_build_guides (id TEXT PRIMARY KEY)")
        connection.execute("INSERT INTO release_build_guides VALUES ('legacy-arm')")
        connection.execute("CREATE TABLE release_build_guide_migrations (id TEXT PRIMARY KEY)")
        connection.commit()
    finally:
        connection.close()

    response = client.get(endpoint)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["can_manage"] is True
    assert len(data["items"]) == 30
    assert data["items"][0]["name"] == "develop"
    assert data["items"][14]["name"] == "" and data["items"][14]["description"] == "MCS OPENSHIFT"
    matched = client.get(endpoint, params={"branch": "  ＰＭＣ０１０＿Ｒ４.３  "}).json()["items"]
    assert [row["name"] for row in matched] == ["br_PUC_PMC010_R4.3"]
    assert not client.get(endpoint, params={"branch": "PMC010%R4.3"}).json()["items"]
    assert not client.get(endpoint, params={"branch": "MCS OPENSHIFT"}).json()["items"]
    assert client.get(endpoint, params={"branch": "pmc010_r4.3", "q": "4.3 010版本维护分支"}).json()["items"] == matched
    assert not client.get(endpoint, params={"branch": "pmc010_r4.3", "q": "MCS OPENSHIFT"}).json()["items"]
    result = client.get(endpoint, params={"q": "PUCfbgateway_Develop"}).json()["items"]
    assert len(result) == 1
    assert result[0]["name"] == "br_PUC_PMC010_R4.3"
    assert result[0]["build_job"].count("http://") == 3
    x86, arm = result[0]["build_targets"]
    assert x86["project"] == "PMC_R4.3_Trunk"
    assert x86["server"].endswith("/job/PUCServer_new/job/build/")
    assert x86["gateway"].endswith("/job/PUCfbgateway_Develop/job/build/")
    assert arm["project"] == "PMC_R4.3_Trunk_arm64"
    assert arm["config"].endswith("/job/AllStart_versionjson-CFG/job/0.0build/")
    assert arm["server"].endswith("/job/PUCServer/job/build/")
    packages = client.get(endpoint, params={"q": "PUC_V4.3.00.019"}).json()["items"]
    assert packages[0]["package_version"] == "PUC_V4.3.00.019"
    for target in packages[0]["build_targets"]:
        assert set(target) == {"project", "server", "gateway", "config"}
    assert len(packages[0]["build_targets"]) == 2
    assert data["items"][0]["build_targets"][0]["server"].endswith("/job/trunk_EN/job/PUCServer/job/build/")

    payload = {
        "major": "V4.3", "name": "br_new_build_R4.3", "build_job": "example-arm\nhttp://jenkins.example/job/example-arm/",
        "package_version": "V4.3.00.000",
    }
    assert client.post(endpoint, json={"major": "V4.3"}).status_code == 400
    assert client.post(endpoint, json={**payload, "name": "not_a_server_branch"}).status_code == 400
    created = client.post(endpoint, json=payload)
    assert created.status_code == 201, created.text
    assert client.post(endpoint, json=payload).status_code == 409
    seed = data["items"][0]
    seed_values = {key: value for key, value in seed.items() if key not in {"id", "updated_at"}}
    seed_url = endpoint + "/" + seed["id"]
    edited = client.put(seed_url, json={**seed_values, "notes": "已核对镜像"})
    assert edited.status_code == 200 and edited.json()["notes"] == "已核对镜像"
    deleted_id = data["items"][1]["id"]
    assert client.delete(endpoint + "/" + deleted_id).status_code == 204

    with repo._database() as db:
        db.ensure_schema()
        assert not db.query("SELECT name FROM sqlite_master WHERE name IN ('release_build_guides', 'release_build_guide_migrations')")
    current = {item["id"]: item for item in build_guides.list_guides()}
    assert current[seed["id"]]["notes"] == "已核对镜像"
    assert deleted_id not in current
    assert current[created.json()["id"]]["build_job"] == payload["build_job"]
    assert current[created.json()["id"]]["package_version"] == payload["package_version"]


def test_build_guides_branch_reload_and_preserve_hidden_fields(version_client, monkeypatch, tmp_path, branch_catalog):
    monkeypatch.setenv("VERSION_MANAGEMENT_DB", str(tmp_path / "versions.sqlite3"))
    monkeypatch.setenv("LEGACY_AIBOT_CONFIG", str(tmp_path / "absent.toml"))
    endpoint = "/api/version-management/build-guides"
    with TestClient(version_app) as guest:
        assert guest.get(endpoint + "/branch-options").status_code == 401
    response = version_client.get(endpoint + "/branch-options")
    assert response.json()["source"] == "live"
    assert "br_new_build_R4.3" in response.json()["items"]
    version_client.get(endpoint + "/branch-options").raise_for_status()
    assert len(branch_catalog) == 1
    version_client.get(endpoint + "/branch-options", params={"refresh": "true"}).raise_for_status()
    assert len(branch_catalog) == 2

    def offline():
        raise unavailable("branch catalog unavailable")

    monkeypatch.setattr(server_branches, "_fetch", offline)
    response = version_client.get(endpoint + "/branch-options", params={"refresh": "true"})
    assert response.json()["source"] == "saved"
    assert "br_PUC_PMC_R4.3" in response.json()["items"]
    result = version_client.get(endpoint, params={"q": "PUC_V4.3.00.019"}).json()["items"][0]
    payload = {key: result[key] for key in ("name", "description", "dp_branch", "db_branch", "build_job", "notes")}
    updated = version_client.put(endpoint + "/" + result["id"], json={**payload, "notes": "保留历史字段"})
    assert updated.status_code == 200, updated.text
    assert updated.json()["major"] == result["major"]
    assert updated.json()["package_version"] == result["package_version"]


def test_build_guides_browse_and_persist_selected_jobs(version_client, monkeypatch, tmp_path, branch_catalog):
    monkeypatch.setenv("VERSION_MANAGEMENT_DB", str(tmp_path / "versions.sqlite3"))
    monkeypatch.setenv("LEGACY_AIBOT_CONFIG", str(tmp_path / "absent.toml"))
    endpoint = "/api/version-management/build-guides"
    base = "http://192.168.59.247:8080/job/PUC_MICRO/job/PMC_R4.3_Trunk/"
    path = "PMC_R4.3_Trunk/PUCServer_new"
    targets = [{"project": "PMC_R4.3_Trunk", "server": base + "job/PUCServer_new/job/build/"}]
    calls = []

    def directory(current=""):
        calls.append(current)
        assert current == path
        return {"path": current, "items": [{"name": "build", "path": path + "/build",
                "folder": False, "url": targets[0]["server"]}]}

    monkeypatch.setattr(jenkins_catalog, "list_jobs", directory)
    with TestClient(version_app) as guest:
        assert guest.get(endpoint + "/jenkins").status_code == 401
    response = version_client.get(endpoint + "/jenkins", params={"path": path})
    assert response.status_code == 200 and response.json()["items"][0]["name"] == "build"
    payload = {"major": "V4.3", "name": "br_selected_job_R4.3", "build_targets": targets}
    rejected = version_client.post(endpoint, json={**payload, "build_targets": [
        {**targets[0], "server": base + "job/PUCServer_new/job/package/"},
    ]})
    assert rejected.status_code == 400
    created = version_client.post(endpoint, json=payload)
    assert created.status_code == 201, created.text
    guide = created.json()
    assert guide["build_job"] == targets[0]["project"] and guide["build_targets"] == targets
    assert calls == [path, path, path]

    def offline(*_):
        raise AssertionError("unchanged build targets should not need Jenkins")

    monkeypatch.setattr(jenkins_catalog, "list_jobs", offline)
    address = endpoint + "/" + guide["id"]
    updated = version_client.put(address, json={**payload, "notes": "保留已有入口"})
    assert updated.status_code == 200 and updated.json()["build_targets"] == targets
    plain = version_client.put(address, json={"major": guide["major"], "name": guide["name"],
                                           "build_job": guide["build_job"], "notes": "仅编辑备注"})
    assert plain.status_code == 200 and plain.json()["build_targets"] == targets
    cleared = version_client.put(address, json={**payload, "build_targets": []})
    assert cleared.status_code == 200
    assert cleared.json()["build_job"] == "" and cleared.json()["build_targets"] == []


def test_build_guide_alias_and_branch_tags_preserve_legacy_data(version_client, monkeypatch, tmp_path):
    monkeypatch.setenv("VERSION_MANAGEMENT_DB", str(tmp_path / "versions.sqlite3"))
    monkeypatch.setenv("LEGACY_AIBOT_CONFIG", str(tmp_path / "absent.toml"))
    endpoint = "/api/version-management/build-guides"
    guide = version_client.get(endpoint, params={"q": "PUC_V4.3.00.019"}).json()["items"][0]
    assert guide["dp_tags"] == [{"key": "历史分支", "value": guide["dp_branch"]}]
    assert guide["db_tags"] == [{"key": "历史分支", "value": guide["db_branch"]}]

    def offline(*_):
        raise AssertionError("unchanged Jenkins paths should not need network validation")

    monkeypatch.setattr(jenkins_catalog, "list_jobs", offline)
    targets = [{**guide["build_targets"][0], "alias": "现场 x86"}, *guide["build_targets"][1:]]
    dp_tags = [{"key": "YSP 3.7", "value": "release/for37"}, {"key": "主线", "value": "release/main"}]
    db_tags = [{"key": "PG", "value": "release/pg"}]
    address = endpoint + "/" + guide["id"]
    updated = version_client.put(address, json={"build_targets": targets, "dp_tags": dp_tags, "db_tags": db_tags})
    assert updated.status_code == 200, updated.text
    assert updated.json()["build_job"] == guide["build_job"]
    assert updated.json()["build_targets"] == targets
    assert updated.json()["dp_tags"] == dp_tags and updated.json()["db_tags"] == db_tags
    for query in ("现场 X86", "YSP 3.7", "release/pg"):
        assert any(item["id"] == guide["id"] for item in version_client.get(endpoint, params={"q": query}).json()["items"])

    duplicate = version_client.put(address, json={"db_tags": [db_tags[0], {"key": "ＰＧ", "value": "duplicate"}]})
    assert duplicate.status_code == 400
    cleared = version_client.put(address, json={"dp_tags": [], "notes": "更新备注"}).json()
    assert cleared["dp_tags"] == [] and cleared["dp_branch"] == ""
    assert cleared["db_tags"] == db_tags and cleared["build_targets"] == targets


def test_version_management_crud_and_dynamic_fields(version_client, monkeypatch, tmp_path):
    client = version_client
    monkeypatch.setenv("VERSION_MANAGEMENT_DB", str(tmp_path / "versions.sqlite3"))

    catalog = client.get("/api/version-management")
    assert catalog.status_code == 200
    fields = catalog.json()["fields"]
    assert {item["key"] for item in fields} >= {"branch", "hbp_version", "remarks"}

    field = client.post(
        "/api/version-management/fields",
        json={"key": "license_version", "label": "License版本"},
    )
    assert field.status_code == 201

    created = client.post(
        "/api/version-management",
        json={
            "release_date": "2026-12-03",
            "name": "V4.1.02.345.x86.pg",
            "attributes": {"branch": "br_PUC_PMC280_R4.1", "license_version": "L1"},
        },
    )
    assert created.status_code == 201
    version = created.json()
    assert version["attributes"]["license_version"] == "L1"

    found = client.get("/api/version-management", params={"version": "02.345"}).json()["versions"]
    assert [item["id"] for item in found] == [version["id"]]

    updated = client.put(
        "/api/version-management/" + version["id"],
        json={
            "release_date": "2026-12-04",
            "name": "V4.1.02.345.P01.x86.pg",
            "attributes": {"remarks": "补丁版本"},
        },
    )
    assert updated.status_code == 200
    assert updated.json()["release_date"] == "2026-12-04"
    assert updated.json()["attributes"] == {"remarks": "补丁版本"}

    assert client.delete("/api/version-management/" + version["id"]).status_code == 204
    assert client.get("/api/version-management").json()["versions"] == []


def test_version_management_paginates_fuzzy_version_search_and_exports(version_client, monkeypatch, tmp_path):
    client = version_client
    monkeypatch.setenv("VERSION_MANAGEMENT_DB", str(tmp_path / "versions.sqlite3"))
    for index in range(25):
        response = client.post(
            "/api/version-management",
            json={
                "release_date": "2026-12-03",
                "name": f"V4.1.02.{index:03d}.x86.pg",
                "attributes": {"branch": "shared-branch", "hbp_version": f"HBP-{index}"},
            },
        )
        assert response.status_code == 201, response.text

    first = client.get("/api/version-management", params={"page": 1, "page_size": 20}).json()
    second = client.get("/api/version-management", params={"page": 2, "page_size": 20}).json()
    assert (first["total"], first["pages"], len(first["versions"])) == (25, 2, 20)
    assert (second["page"], len(second["versions"])) == (2, 5)
    last = client.get("/api/version-management", params={"page": 500}).json()
    assert last == second

    matched = client.get("/api/version-management", params={"version": "02.01", "page_size": 20}).json()
    assert matched["total"] == 10
    assert all("02.01" in item["name"] for item in matched["versions"])
    empty = client.get("/api/version-management", params={"version": "shared-branch", "page": 2}).json()
    assert (empty["total"], empty["page"], empty["pages"], empty["versions"]) == (0, 1, 1, [])
    assert empty["fields"] == first["fields"]

    exported = client.post(
        "/api/version-management/export",
        json={"version": "02.01", "columns": ["branch", "hbp_version"]},
    )
    assert exported.status_code == 200
    assert exported.headers["content-type"].startswith("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    workbook = openpyxl.load_workbook(BytesIO(exported.content), read_only=True)
    sheet = workbook["版本管理"]
    assert list(next(sheet.iter_rows(values_only=True))) == ["序号", "发布时间", "版本名", "分支", "PUC HBP版本"]
    rows = list(sheet.iter_rows(min_row=2, values_only=True))
    assert len(rows) == 10
    assert [row[0] for row in rows] == [str(index) for index in range(1, 11)]
    assert all("02.01" in row[2] for row in rows)


def test_version_management_validates_required_and_extensible_fields(version_client, monkeypatch, tmp_path):
    client = version_client
    monkeypatch.setenv("VERSION_MANAGEMENT_DB", str(tmp_path / "versions.sqlite3"))
    assert client.post("/api/version-management", json={"release_date": "", "name": ""}).status_code == 400
    assert client.post(
        "/api/version-management",
        json={"release_date": "2026-12-03", "name": "V1", "attributes": {"unknown": "x"}},
    ).status_code == 400
    assert client.post(
        "/api/version-management/fields", json={"key": "Bad Key", "label": "无效字段"}
    ).status_code == 400


def test_version_options_are_authenticated_and_include_only_ordered_summary_fields(version_client, monkeypatch, tmp_path):
    monkeypatch.setenv("VERSION_MANAGEMENT_DB", str(tmp_path / "versions.sqlite3"))
    with TestClient(version_app) as anonymous:
        assert anonymous.get("/api/version-management/options").status_code == 401

    rows = [
        repo.create_version({"release_date": day, "name": name, "attributes": {"branch": "internal"}}, "test")
        for day, name in [("2026-12-01", "V3"), ("2026-12-03", "V2"), ("2026-12-03", "V1")]
    ]
    response = version_client.get("/api/version-management/options")
    assert response.status_code == 200
    assert response.json() == {
        "versions": [{key: row[key] for key in ("id", "name", "release_date")} for row in reversed(rows)]
    }


def test_ready_version_database_avoids_schema_work_and_reuses_catalog_connection(monkeypatch, tmp_path):
    monkeypatch.setenv("VERSION_MANAGEMENT_DB", str(tmp_path / "versions.sqlite3"))
    repo.list_fields()
    queries = []
    connections = []
    original_query = repo._Connection.query
    original_connect = repo.sqlite3.connect

    def record_connection(*args, **kwargs):
        connections.append(args[0])
        return original_connect(*args, **kwargs)

    def record_query(self, statement, params=()):
        queries.append(statement.lstrip().split(maxsplit=1)[0])
        return original_query(self, statement, params)

    monkeypatch.setattr(repo.sqlite3, "connect", record_connection)
    monkeypatch.setattr(repo._Connection, "query", record_query)
    assert repo.list_versions_page()["fields"]
    assert queries == ["SELECT", "WITH"]
    assert len(connections) == 1
    queries.clear()
    connections.clear()
    assert repo.list_version_options() == []
    assert queries == ["SELECT"]
    assert len(connections) == 1

    monkeypatch.setenv("VERSION_MANAGEMENT_DB", str(tmp_path / "another.sqlite3"))
    queries.clear()
    assert repo.list_fields()
    assert queries.count("INSERT") == 5


def test_column_conditions_apply_before_pagination_and_to_export(version_client, monkeypatch, tmp_path):
    monkeypatch.setenv("VERSION_MANAGEMENT_DB", str(tmp_path / "versions.sqlite3"))
    client = version_client
    for day, name, branch, box in [
        ("2026-10-13", "V4.3-Z", "release_%", "A"),
        ("2026-10-09", "V4.3-B", "release_%", "B"),
        ("2026-10-08", "V4.3-A", "release_%", "B"),
        ("2026-10-07", "V4.3-Missing", "release_%", ""),
        ("2025-10-13", "V4.3-Old", "release_%", "A"),
        ("2026-09-15", "V4.3-September", "release_%", "C"),
        ("2026-10-10", "V5.0-Z", "release_%", "A"),
        ("2026-10-10", "V4.3-Mismatch", "release_AB", "A"),
    ]:
        repo.create_version(
            {"release_date": day, "name": name, "attributes": {"branch": branch, "box_version": box}}, "fixture",
        )
    filters = {"name": "ｖ４.３", "branch": "_%"}
    sorts = [{"key": "box_version", "direction": "desc"}, {"key": "name", "direction": "asc"}]
    params = {"filters": json.dumps(filters), "sort": json.dumps(sorts), "year": 2026, "month": 10}
    response = client.get("/api/version-management", params=params)
    assert response.status_code == 200, response.text
    expected = ["V4.3-A", "V4.3-B", "V4.3-Z", "V4.3-Missing"]
    assert [row["name"] for row in response.json()["versions"]] == expected
    assert response.json()["total"] == 4
    assert client.get("/api/version-management", params={"month": 10}).json()["total"] == 7
    for invalid in ({"month": 13}, {"filters": '{"invalid_column":"x"}'}, {"sort": '[{"key":"name","direction":"invalid"}]'}):
        assert client.get("/api/version-management", params=invalid).status_code == 400

    exported = client.post(
        "/api/version-management/export",
        json={"filters": filters, "sort": sorts, "year": 2026, "month": 10, "columns": ["box_version"]},
    )
    assert exported.status_code == 200, exported.text
    workbook = openpyxl.load_workbook(BytesIO(exported.content), read_only=True)
    with_rows = list(workbook["版本管理"].iter_rows(min_row=2, values_only=True))
    workbook.close()
    assert [row[2] for row in with_rows] == expected


def test_deleting_custom_field_hides_it_and_keeps_historical_values(version_client, monkeypatch, tmp_path):
    monkeypatch.setenv("VERSION_MANAGEMENT_DB", str(tmp_path / "versions.sqlite3"))
    client = version_client
    created = client.post("/api/version-management/fields", json={"key": "license_b", "label": "LicenseB"})
    assert created.status_code == 201 and created.json()["deletable"] is True
    version = repo.create_version(
        {"release_date": "2026-12-04", "name": "V1", "attributes": {"license_b": "Original", "branch": "Old"}}, "fixture",
    )
    assert client.delete("/api/version-management/fields/branch").status_code == 400
    assert client.delete("/api/version-management/fields/license_b").status_code == 204
    assert client.delete("/api/version-management/fields/license_b").status_code == 404
    assert client.post("/api/version-management/fields", json={"key": "license_b", "label": "LicenseB"}).status_code == 409
    endpoint = "/api/version-management/" + version["id"]
    assert "license_b" not in client.get(endpoint).json()["attributes"]
    listing = client.get("/api/version-management").json()
    assert all(field["key"] != "license_b" for field in listing["fields"])
    response = client.put(endpoint, json={"release_date": "2026-12-04", "name": "V1",
                                         "attributes": {"license_b": "Stale", "branch": "New"}})
    assert response.status_code == 200, response.text
    assert response.json()["attributes"] == {"branch": "New"}
    with repo._database() as db:
        assert repo._decode_attributes(repo._version_row(db, version["id"])["attributes"]) == {
            "branch": "New", "license_b": "Original",
        }


def test_version_management_page_and_navigation_are_wired():
    root = Path(__file__).resolve().parents[1] / "web" / "static"
    page = (root / "version-management.html").read_text(encoding="utf-8")
    script = (root / "version-management.js").read_text(encoding="utf-8")
    shell = (root / "js" / "shell.js").read_text(encoding="utf-8")
    nginx = (root.parent / "nginx.conf").read_text(encoding="utf-8")
    manifest = (root.parent.parent / "deploy" / "k8s" / "apps" / "version-management-server.yaml").read_text(encoding="utf-8")
    assert 'data-nav="version-management"' in page
    assert "发布时间 *" in page and "版本名 *" in page
    assert "columnOptions" in page and "全部列" in page
    assert "versionPager" in page and "导出当前列" in page and "导出全部列" in page
    assert "序号" in script and "version-serial-column" in script
    assert "/api/version-management" in script
    assert 'id: "version-management"' in shell
    assert "version-management-server:8084" in nginx
    assert "name: version-management-server" in manifest


def test_has_no_longer_hosts_version_management(client):
    _login(client)
    assert client.get("/api/version-management").status_code == 404
