import time
from pathlib import Path


def _login(client, username="orion", password="orion"):
    response = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return response.json()["token"]


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_login_and_reject_query_token(client):
    token = _login(client)
    me = client.get("/api/v1/auth/me", headers=_auth(token))
    assert me.status_code == 200
    assert me.json()["user"]["role"] == "admin"
    denied = client.get("/api/v1/knowledge/documents")
    assert denied.status_code == 401
    query = client.get("/api/v1/knowledge/documents?token=" + token, headers=_auth(token))
    assert query.status_code == 401


def test_status_ftp_follows_config(client, monkeypatch, tmp_path: Path):
    path = tmp_path / "config.toml"
    path.write_text(
        '[ftp]\nenabled = true\nhost = "10.0.0.8"\nuser = "bot"\nbase_path = "/puc-aibot"\n\n[onsite]\nimages_ftp_prefix = "onsite-images"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("LEGACY_AIBOT_CONFIG", str(path))
    body = client.get("/api/status").json()
    assert body["ftp"]["ok"] is True
    assert body["ftp"]["host"] == "10.0.0.8"
    assert body["onsite"]["images_ftp_prefix"] == "onsite-images"
    missing = tmp_path / "missing.toml"
    monkeypatch.setenv("LEGACY_AIBOT_CONFIG", str(missing))
    again = client.get("/api/status").json()
    assert again["ftp"]["ok"] is False


def test_workbench(client):
    token = _login(client)
    response = client.get("/api/v1/workbench/status", headers=_auth(token))
    assert response.status_code == 200
    names = {item["name"] for item in response.json()["stores"]}
    assert names == {"postgres", "redis", "milvus", "qdrant", "ftp"}


def test_knowledge_upload_and_duplicate(client):
    token = _login(client)
    headers = _auth(token)
    files = {"file": ("manual.md", "# title\n\nbody".encode(), "text/markdown")}
    data = {"purpose_prompt": "gateway manual", "on_duplicate": "reject"}
    created = client.post("/api/v1/knowledge/documents", headers=headers, files=files, data=data)
    assert created.status_code == 200, created.text
    doc_id = created.json()["item"]["id"]
    for _ in range(20):
        row = client.get(f"/api/v1/knowledge/documents/{doc_id}", headers=headers)
        if row.json().get("status") != "processing":
            break
        time.sleep(0.1)
    assert row.json()["status"] == "ready"
    assert row.json()["chunk_count"] >= 1
    again = client.post("/api/v1/knowledge/documents", headers=headers, files=files, data=data)
    assert again.status_code == 409


def test_suggestion_permission(client):
    token = _login(client)
    headers = _auth(token)
    created = client.post("/api/v1/suggestions", headers=headers, json={"content": "希望看到进度"})
    assert created.status_code == 200, created.text
    listed = client.get("/api/v1/suggestions", headers=headers)
    assert any(item["content"] == "希望看到进度" for item in listed.json()["items"])


def test_sim_tools(client):
    token = _login(client)
    response = client.get("/api/v1/sim/tools", headers=_auth(token))
    assert response.status_code == 200
    assert response.json()["items"][0]["id"] == "echo"


def test_jenkins_employee_login(client, monkeypatch):
    from pucaibot.services.iam import jenkins

    monkeypatch.setenv("JENKINS_ENABLED", "true")
    monkeypatch.setenv("JENKINS_URL", "http://jenkins.example")
    monkeypatch.setenv("IAM_JENKINS_ADMINS", "210744436")

    def verify(_cfg, username, password):
        return username == "210744436" and password == "secret"

    def profile(_cfg, username, password):
        return jenkins.JenkinsIdentity(login=username, full_name="Maosen.Lian 连茂森")

    monkeypatch.setattr(jenkins, "verify_jenkins_credentials", verify)
    monkeypatch.setattr(jenkins, "fetch_jenkins_profile", profile)
    denied = client.post("/api/auth/login", json={"username": "210744436", "password": "wrong"})
    assert denied.status_code == 401
    assert "Jenkins" in denied.text
    ok = client.post("/api/auth/login", json={"username": "210744436", "password": "secret"})
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["auth_source"] == "jenkins"
    assert body["user"]["role"] == "admin"
    assert body["user"]["display_name"] == "Maosen.Lian 连茂森"
    me = client.get("/api/auth/me")
    assert me.json()["jenkins_login"] is True


def test_metadata_chinese_display_name():
    from pucaibot.common.rpc import metadata_of, user_from_context

    user = {
        "id": "210744436",
        "role": "admin",
        "username": "210744436",
        "display_name": "Maosen.Lian 连茂森",
    }
    md = metadata_of(user)
    for _, value in md:
        value.encode("ascii")

    class Ctx:
        def invocation_metadata(self):
            return md

    assert user_from_context(Ctx())["display_name"] == "Maosen.Lian 连茂森"


def test_reject_live_collection():
    from pucaibot.common.errors import AppError
    from pucaibot.services.database_gateway.store import STORE

    try:
        STORE.replace_vectors("aibot_chunks", "x", "", [])
    except AppError as err:
        assert err.name == "permission_denied"
    else:
        raise AssertionError("应当拒绝现网集合")
