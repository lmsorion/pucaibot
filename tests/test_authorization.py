"""author:AI_orion 验证已有会话中的授权、撤回及服务端拒绝越权。"""
from fastapi.testclient import TestClient

from pucaibot.services.authorization import catalog
from pucaibot.services.authorization.app import app as authorization_app
from pucaibot.services.database_gateway.store import STORE
from pucaibot.services.has.app import app
from pucaibot.services.authorization import routes as authorization
from pucaibot.services.iam import jenkins


def test_search_matches_directory_accounts_and_confirms_historical_identity(monkeypatch):
    admin = {"id": "admin", "username": "admin", "display_name": "管理员", "role": "admin"}
    known = {
        "1001": {"id": "1001", "username": "1001", "display_name": "测试用户甲", "role": "user"},
        "1002": {"id": "1002", "username": "1002", "display_name": "测试用户乙", "role": "user"},
    }
    monkeypatch.setattr(authorization, "_list_users", lambda *_: None)
    monkeypatch.setattr(authorization, "_active_usernames", lambda: ["1002"])
    monkeypatch.setattr(authorization, "_lookup_user", known.get)

    def unexpected_grant_query(_user_id):
        raise AssertionError("directory already loaded grants in its snapshot")

    monkeypatch.setattr(authorization.repo, "get_grants", unexpected_grant_query)
    monkeypatch.setattr(authorization.repo, "directory_snapshot", lambda: {
        "remembered": [], "grants": {"1001": {catalog.VERSION_MANAGEMENT_CREATE}}, "previously": [],
        "alternate_ids": {"old-account"}, "audit": [],
        "directory": [
            {"username": username, "display_name": "示例姓名"}
            for username in ("1001", "1002", "old-account")
        ],
    })
    result = authorization._directory(admin, "示例姓名")
    assert result["directory_exact_lookup"]
    assert [row["id"] for row in result["matches"]] == ["1001", "1002", "directory:old-account"]
    assert result["matches"][0]["permissions"] == [catalog.VERSION_MANAGEMENT_CREATE]
    assert all({"id", "username", "display_name", "role", "permissions", "login_status", "user_attribute"} <= set(row) for row in result["matches"][:2])
    unverified = result["matches"][2]
    assert unverified["directory_only"] and not unverified["can_pregrant"] and unverified["permissions"] == []
    page = authorization._directory(admin, "示例姓名", page=2, page_size=2)
    assert page["pagination"] == {"page": 2, "page_size": 2, "total": 3}
    assert page["users"][0]["id"] == unverified["id"]


def test_search_matches_full_directory_by_name_and_partial_account(monkeypatch):
    admin = {"id": "admin", "username": "admin", "display_name": "管理员", "role": "admin"}
    users = [admin, {"id": "1001", "username": "1001", "display_name": "示例姓名", "role": "user"}]
    monkeypatch.setattr(authorization, "_list_users", lambda *_: users)
    for term in ("例姓", "００１"):
        assert [row["id"] for row in authorization._directory(admin, term)["matches"]] == ["1001"]


def test_directory_pagination_deduplicates_accounts_and_clamps_page(monkeypatch, tmp_path):
    monkeypatch.setenv("AUTHORIZATION_DB", str(tmp_path / "grants.sqlite3"))
    monkeypatch.setenv("LEGACY_AIBOT_CONFIG", str(tmp_path / "missing.toml"))
    admin = {"id": "admin", "username": "admin", "display_name": "管理员", "role": "admin"}
    users = [{"id": f"user-{number:02}", "username": f"user-{number:02}", "display_name": "示例用户", "role": "user"}
             for number in range(24)]
    authorization.repo.remember_account({**users[0], "display_name": "旧显示名"})
    authorization.repo.remember_account({"id": "historical", "username": "historical", "display_name": "已登录过"})
    monkeypatch.setattr(authorization, "_list_users", lambda *_: users)
    first = authorization._directory(admin, "")
    last = authorization._directory(admin, "", page=20)
    assert first["pagination"] == {"page": 1, "page_size": 20, "total": 26}
    assert last["pagination"] == {"page": 2, "page_size": 20, "total": 26}
    assert len(first["users"]) == 20 and len(last["users"]) == 6
    assert len({row["id"] for row in [*first["users"], *last["users"]]}) == 26
    found = authorization._directory(admin, "旧显示名")["users"]
    assert len(found) == 1 and found[0]["id"] == users[0]["id"] and found[0]["permissions"] == []


def test_grant_and_revoke_in_existing_sessions(client, monkeypatch, tmp_path):
    monkeypatch.setenv("AUTHORIZATION_DB", str(tmp_path / "grants.sqlite3"))
    monkeypatch.setenv("LEGACY_AIBOT_CONFIG", str(tmp_path / "absent.toml"))
    monkeypatch.setenv("JENKINS_ENABLED", "true")
    monkeypatch.setenv("JENKINS_URL", "http://jenkins.example")
    monkeypatch.setenv("IAM_JENKINS_ADMINS", "")
    monkeypatch.setattr(jenkins, "verify_jenkins_credentials", lambda *_: True)
    monkeypatch.setattr(jenkins, "fetch_jenkins_profile", lambda _, name, password: jenkins.JenkinsIdentity(login=name, full_name="授权验收"))

    directory = "/api/authorization"
    target = directory + "/users/authz-member"
    tag_path = "/api/knowledge/tags"
    with TestClient(app) as admin, TestClient(app) as member, TestClient(authorization_app) as admin_auth, TestClient(authorization_app) as member_auth, TestClient(authorization_app) as guest_auth:
        assert admin.post("/api/auth/login", json={"username": "orion", "password": "orion"}).status_code == 200
        assert member.post("/api/auth/login", json={"username": "authz-member", "password": "fixture"}).status_code == 200
        admin_auth.cookies.set("aibot_session", admin.cookies.get("aibot_session"))
        member_auth.cookies.set("aibot_session", member.cookies.get("aibot_session"))
        assert any(account["id"] == "authz-member" for account in authorization.repo.remembered_accounts())
        assert guest_auth.get(directory).status_code == 401
        assert member_auth.get(directory).status_code == 403
        assert member_auth.put(target, json={"permissions": [catalog.KNOWLEDGE_TAGS_MANAGE]}).status_code == 403
        account = next(account for account in admin_auth.get(directory).json()["users"] if account["id"] == "authz-member")
        assert {"id", "username", "display_name", "role", "permissions", "login_status", "user_attribute"} <= set(account)
        assert account["permissions"] == []

        assert admin_auth.put(target, json={"permissions": [catalog.AUTHORIZATION_MANAGE]}).status_code == 403
        assert admin_auth.put(target, json={"permissions": ["invalid.permission"]}).status_code == 400
        assert member.post(tag_path, json={"name": "授权验收标签"}).status_code == 403

        granted = admin_auth.put(target, json={"permissions": [catalog.KNOWLEDGE_TAGS_MANAGE]})
        assert granted.status_code == 200, granted.text
        assert granted.json()["audit"][0]["added"] == [catalog.KNOWLEDGE_TAGS_MANAGE]
        identity = member.get("/api/auth/me").json()["user"]
        assert identity["permissions"] == [catalog.KNOWLEDGE_TAGS_MANAGE]
        assert identity["role"] == "user"
        created = member.post(tag_path, json={"name": "授权验收标签"})
        assert created.status_code == 200, created.text
        tag = created.json()["tag"]["id"]

        with STORE.lock:
            saved = STORE.users.pop("authz-member")
        try:
            stale = next(account for account in admin_auth.get(directory).json()["users"] if account["id"] == "authz-member")
            assert stale["revoke_only"] is True
            assert admin_auth.put(target, json={"permissions": [catalog.SUGGESTIONS_MANAGE]}).status_code == 403
            revoked = admin_auth.put(target, json={"permissions": []})
            assert revoked.status_code == 200, revoked.text
            assert revoked.json()["audit"][0]["removed"] == [catalog.KNOWLEDGE_TAGS_MANAGE]
            inactive = next(account for account in admin_auth.get(directory).json()["users"] if account["username"] == "authz-member")
            assert inactive["directory_only"] and inactive["permissions"] == []
            assert member.delete(f"{tag_path}/{tag}").status_code == 403
            assert admin.delete(f"{tag_path}/{tag}").status_code == 200
        finally:
            with STORE.lock:
                STORE.users["authz-member"] = saved


def test_recognized_account_can_receive_permissions_before_first_login(client, monkeypatch, tmp_path):
    monkeypatch.setenv("AUTHORIZATION_DB", str(tmp_path / "grants.sqlite3"))
    monkeypatch.setenv("LEGACY_AIBOT_CONFIG", str(tmp_path / "absent.toml"))
    monkeypatch.setenv("JENKINS_ENABLED", "true")
    monkeypatch.setenv("JENKINS_URL", "http://jenkins.example")
    monkeypatch.setenv("IAM_JENKINS_ADMINS", "")
    monkeypatch.setattr(jenkins, "verify_jenkins_credentials", lambda *_: True)
    monkeypatch.setattr(jenkins, "fetch_jenkins_profile", lambda _, name, password: jenkins.JenkinsIdentity(
        login=name, full_name="预授权验收",
    ))
    username = "authz-before-first-login"
    accounts = [{"username": username, "display_name": "预授权验收"}]
    monkeypatch.setattr(
        authorization.repo, "_directory_users",
        lambda _db, name=None: [entry for entry in accounts if name is None or entry["username"] == name],
    )
    directory = "/api/authorization"
    target = directory + "/users/directory:" + username
    permission = catalog.KNOWLEDGE_TAGS_MANAGE
    with TestClient(app) as admin, TestClient(app) as recipient, TestClient(authorization_app) as admin_auth:
        assert admin.post("/api/auth/login", json={"username": "orion", "password": "orion"}).status_code == 200
        admin_auth.cookies.set("aibot_session", admin.cookies.get("aibot_session"))
        assert username not in STORE.users
        visible = admin_auth.get(directory, params={"username": "预授权验收"}).json()["users"]
        assert len(visible) == 1 and visible[0]["can_pregrant"] and visible[0]["directory_only"]
        assert admin_auth.put(directory + "/users/directory:unknown", json={"permissions": [permission]}).status_code == 404
        assert admin_auth.put(target, json={"permissions": [catalog.AUTHORIZATION_MANAGE]}).status_code == 403
        granted = admin_auth.put(target, json={"permissions": [permission]})
        assert granted.status_code == 200, granted.text
        assert granted.json()["user"]["permissions"] == [permission]
        assert granted.json()["audit"][0]["user_id"] == username
        assert username not in STORE.users
        assert admin_auth.get(directory, params={"username": username}).json()["users"][0]["can_pregrant"]
        assert recipient.post("/api/auth/login", json={"username": username, "password": "fixture"}).status_code == 200
        identity = recipient.get("/api/auth/me").json()["user"]
        assert identity["permissions"] == [permission] and identity["role"] == "user"
        with STORE.lock:
            saved = STORE.users.pop(username)
        try:
            accounts.clear()
            stale = admin_auth.get(directory, params={"username": username}).json()["users"][0]
            assert stale["revoke_only"] and not stale.get("can_pregrant")
            assert admin_auth.put(target, json={"permissions": [permission, catalog.SUGGESTIONS_MANAGE]}).status_code == 404
            assert admin_auth.put(directory + "/users/" + username, json={"permissions": []}).status_code == 200
        finally:
            with STORE.lock:
                STORE.users[username] = saved
