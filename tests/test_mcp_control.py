"""Comprehensive tests for pucaibot MCP Server tokens, personal MCP Client configs, and admin governance."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from pucaibot.services.mcp_server import app as mcp_app
from pucaibot.services.mcp_server import client_probe
from pucaibot.services.mcp_server.backend import ToolBackend
from pucaibot.services.mcp_server.crypto import SecretBox
from pucaibot.services.mcp_server.store import Store


class _FakeIamStub:
    USERS = {
        "tok-alice": SimpleNamespace(id="u_alice", username="alice", display_name="爱丽丝", role="user"),
        "tok-bob": SimpleNamespace(id="u_bob", username="bob", display_name="鲍勃", role="user"),
        "tok-admin": SimpleNamespace(id="u_admin", username="210744436", display_name="管理员", role="admin"),
    }

    def Introspect(self, req, timeout=5):
        user = self.USERS.get(req.token)
        if not user:
            import grpc

            err = grpc.RpcError()
            err.code = lambda: grpc.StatusCode.UNAUTHENTICATED
            raise err
        return user


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "mcp_test.sqlite3"
    key_file = tmp_path / ".secret-key"
    box = SecretBox(key_path=key_file)
    test_store = Store(sqlite_path=db_file, secret_box=box)
    test_store.init()

    test_backend = ToolBackend(base_url="")
    monkeypatch.setattr(mcp_app, "store", test_store)
    monkeypatch.setattr(mcp_app, "backend", test_backend)
    monkeypatch.setattr(mcp_app.iam_pb2_grpc, "IamStub", lambda _ch: _FakeIamStub())
    monkeypatch.setattr(mcp_app, "channel", lambda _name: None)

    client = TestClient(mcp_app.app)
    return SimpleNamespace(client=client, store=test_store, backend=test_backend)


def _headers(session_token: str, *, write: bool = True) -> dict[str, str]:
    h = {"Cookie": f"aibot_session={session_token}"}
    if write:
        h["X-Pucaibot-Action"] = "manage-mcp"
    return h


def test_personal_token_lifecycle_reveal_mcp_json_and_mcp_protocol(env):
    c = env.client

    # 1. Profile check
    me = c.get("/api/mcp/me", headers=_headers("tok-alice", write=False))
    assert me.status_code == 200
    body = me.json()
    assert body["username"] == "alice"
    assert body["display_name"] == "爱丽丝"
    assert body["role"] == "user"
    assert body["mcp_url"].endswith("/mcp")
    assert any(t["name"] == "pucaibot_whoami" and t["allowed"] for t in body["tools"])

    # 2. Missing CSRF header on write must be rejected
    bad = c.post("/api/mcp/me/tokens", headers=_headers("tok-alice", write=False), json={"name": "NoCSRF"})
    assert bad.status_code == 403

    # 3. Create personal token
    created = c.post("/api/mcp/me/tokens", headers=_headers("tok-alice"), json={"name": "Cursor 笔记本"})
    assert created.status_code == 200
    tok = created.json()
    assert tok["token"].startswith("puc_mcp_")
    assert tok["recoverable"] is True
    assert tok["mcp_json"]["mcpServers"]["pucaibot"]["headers"]["Authorization"] == f"Bearer {tok['token']}"

    # 4. List never leaks plaintext
    listed = c.get("/api/mcp/me/tokens", headers=_headers("tok-alice", write=False))
    assert listed.status_code == 200
    assert tok["token"] not in listed.text
    assert listed.json()["items"][0]["recoverable"] is True

    # 5. Owner can reveal plaintext later ("显示我的 Token")
    revealed = c.post("/api/mcp/me/tokens/reveal", headers=_headers("tok-alice"), json={})
    assert revealed.status_code == 200
    assert revealed.json()["token"] == tok["token"]
    assert revealed.json()["mcp_json"]["mcpServers"]["pucaibot"]["headers"]["Authorization"] == f"Bearer {tok['token']}"

    # 6. Another user CANNOT reveal Alice's token
    stolen = c.post(f"/api/mcp/me/tokens/{tok['id']}/reveal", headers=_headers("tok-bob"), json={})
    assert stolen.status_code == 404

    # 7. Real MCP Streamable HTTP handshake + tools/list + tools/call
    mcp_headers = {
        "Authorization": f"Bearer {tok['token']}",
        "Accept": "application/json, text/event-stream",
    }
    init_res = c.post("/mcp", headers=mcp_headers, json={
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {"protocolVersion": "2025-03-26"},
    })
    assert init_res.status_code == 200
    assert init_res.headers.get("Mcp-Session-Id")
    assert init_res.json()["result"]["serverInfo"]["name"] == "pucaibot"

    notif = c.post("/mcp", headers=mcp_headers, json={"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert notif.status_code == 202

    tools_res = c.post("/mcp", headers=mcp_headers, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert tools_res.status_code == 200
    tool_names = [t["name"] for t in tools_res.json()["result"]["tools"]]
    assert "pucaibot_whoami" in tool_names

    call_res = c.post("/mcp", headers=mcp_headers, json={
        "jsonrpc": "2.0",
        "id": 3,
        "method": "tools/call",
        "params": {"name": "pucaibot_whoami", "arguments": {}},
    })
    assert call_res.status_code == 200
    sc = call_res.json()["result"]["structuredContent"]
    assert sc["user_id"] == "u_alice"
    assert sc["username"] == "alice"

    # 8. Revoking token immediately blocks /mcp and wipes recoverable ciphertext
    rev = c.delete(f"/api/mcp/me/tokens/{tok['id']}", headers=_headers("tok-alice"))
    assert rev.status_code == 200 and rev.json()["ok"] is True

    after_rev = c.post("/mcp", headers=mcp_headers, json={"jsonrpc": "2.0", "id": 4, "method": "ping"})
    assert after_rev.status_code == 401

    rev_reveal = c.post("/api/mcp/me/tokens/reveal", headers=_headers("tok-alice"), json={})
    assert rev_reveal.status_code == 404


def test_admin_manages_other_users_tokens_and_permissions(env):
    c = env.client

    # Alice creates a token
    alice_tok = c.post("/api/mcp/me/tokens", headers=_headers("tok-alice"), json={"name": "Alice Key"}).json()

    # Bob (non-admin) is forbidden from admin endpoints
    assert c.get("/api/admin/mcp/tokens", headers=_headers("tok-bob", write=False)).status_code == 403
    assert c.post(
        f"/api/admin/mcp/users/u_alice/tokens/{alice_tok['id']}/revoke",
        headers=_headers("tok-bob"),
        json={},
    ).status_code == 403

    # Admin lists all users' tokens (no plaintext leaked!)
    adm_list = c.get("/api/admin/mcp/tokens", headers=_headers("tok-admin", write=False))
    assert adm_list.status_code == 200
    assert alice_tok["token"] not in adm_list.text
    assert adm_list.json()["summary"]["active"] == 1
    assert adm_list.json()["items"][0]["username"] == "alice"

    # Admin disables pucaibot_whoami for Alice -> MCP tools/call denied
    perm_res = c.put(
        "/api/admin/mcp/users/u_alice/permissions",
        headers=_headers("tok-admin"),
        json={"permissions": [{"tool_name": "pucaibot_whoami", "action": "call", "granted": False}]},
    )
    assert perm_res.status_code == 200
    denied = c.post(
        "/mcp",
        headers={"Authorization": f"Bearer {alice_tok['token']}"},
        json={"jsonrpc": "2.0", "id": 10, "method": "tools/call", "params": {"name": "pucaibot_whoami", "arguments": {}}},
    )
    assert denied.status_code == 200
    assert denied.json()["error"]["code"] == -32003

    # Admin revokes Alice's token
    adm_rev = c.post(
        f"/api/admin/mcp/users/u_alice/tokens/{alice_tok['id']}/revoke",
        headers=_headers("tok-admin"),
        json={},
    )
    assert adm_rev.status_code == 200 and adm_rev.json()["ok"] is True

    # Alice's token is now rejected with 401
    assert c.post(
        "/mcp",
        headers={"Authorization": f"Bearer {alice_tok['token']}"},
        json={"jsonrpc": "2.0", "id": 11, "method": "ping"},
    ).status_code == 401

    # Admin deletes the revoked record
    adm_del = c.delete(f"/api/admin/mcp/users/u_alice/tokens/{alice_tok['id']}", headers=_headers("tok-admin"))
    assert adm_del.status_code == 200 and adm_del.json()["ok"] is True

    # Admin issues a token for Bob
    issued_bob = c.post(
        "/api/admin/mcp/users/u_bob/tokens",
        headers=_headers("tok-admin"),
        json={"username": "bob", "display_name": "鲍勃", "name": "Ops Token"},
    )
    assert issued_bob.status_code == 200
    bob_tok = issued_bob.json()["token"]
    assert bob_tok.startswith("puc_mcp_")

    # Bob can reveal the token admin issued for him
    bob_rev = c.post("/api/mcp/me/tokens/reveal", headers=_headers("tok-bob"), json={})
    assert bob_rev.status_code == 200
    assert bob_rev.json()["token"] == bob_tok


def test_personal_mcp_client_crud_import_masking_and_isolation(env, monkeypatch: pytest.MonkeyPatch):
    c = env.client

    # Alice adds a personal MCP-Client server with bare pucut_ token -> auto Bearer prefix
    created = c.post(
        "/api/mcp/me/clients",
        headers=_headers("tok-alice"),
        json={
            "name": "puc-deployment",
            "transport": "http",
            "url": "http://192.168.59.163:8791/mcp",
            "headers": {"Authorization": "pucut_secret_token_alice_12345"},
            "enabled": True,
            "description": "个人部署平台",
            "test_after_save": False,
        },
    )
    assert created.status_code == 200
    srv = created.json()["item"]
    assert "pucut_secret_token_alice_12345" not in created.text
    assert srv["headers"] == {"Authorization": "********"}

    # Alice can reveal her own saved header (with Bearer auto-prefixed)
    hdr = c.post(
        f"/api/mcp/me/clients/{srv['id']}/reveal-header",
        headers=_headers("tok-alice"),
        json={"key": "Authorization"},
    )
    assert hdr.status_code == 200
    assert hdr.json()["value"] == "Bearer pucut_secret_token_alice_12345"

    # Bob cannot see or reveal Alice's personal client
    assert c.get("/api/mcp/me/clients", headers=_headers("tok-bob", write=False)).json()["items"] == []
    assert c.post(
        f"/api/mcp/me/clients/{srv['id']}/reveal-header",
        headers=_headers("tok-bob"),
        json={"key": "Authorization"},
    ).status_code == 404

    # Updating with masked header preserves existing secret
    upd = c.put(
        f"/api/mcp/me/clients/{srv['id']}",
        headers=_headers("tok-alice"),
        json={
            "name": "puc-deployment",
            "transport": "http",
            "url": "http://192.168.59.163:8791/mcp",
            "headers": {"Authorization": "********"},
            "enabled": True,
            "description": "修改备注",
            "test_after_save": False,
        },
    )
    assert upd.status_code == 200
    hdr2 = c.post(
        f"/api/mcp/me/clients/{srv['id']}/reveal-header",
        headers=_headers("tok-alice"),
        json={"key": "Authorization"},
    )
    assert hdr2.json()["value"] == "Bearer pucut_secret_token_alice_12345"

    # Mocked live probe stores discovered tools
    def fake_probe(url, transport, headers):
        assert headers["Authorization"] == "Bearer pucut_secret_token_alice_12345"
        return {
            "ok": True,
            "resolved_transport": "http",
            "tools": [{"name": "deploy_service", "description": "部署服务", "inputSchema": {}}],
            "latency_ms": 18,
        }

    monkeypatch.setattr(mcp_app, "probe_mcp_server", fake_probe)
    tested = c.post(f"/api/mcp/me/clients/{srv['id']}/test", headers=_headers("tok-alice"), json={})
    assert tested.status_code == 200
    assert tested.json()["probe"]["ok"] is True
    assert tested.json()["item"]["last_status"] == "connected"
    assert tested.json()["item"]["tools_count"] == 1

    # Cursor mcp.json import works for HTTP/SSE and rejects stdio
    imp = c.post(
        "/api/mcp/me/clients/import",
        headers=_headers("tok-bob"),
        json={
            "raw_json": json.dumps({
                "mcpServers": {
                    "poc-ue": {
                        "url": "http://10.161.42.169:18999/mcp",
                        "headers": {"Authorization": "Bearer bob_token"},
                    }
                }
            })
        },
    )
    assert imp.status_code == 200
    assert imp.json()["count"] == 1
    assert "bob_token" not in imp.text

    stdio_imp = c.post(
        "/api/mcp/me/clients/import",
        headers=_headers("tok-bob"),
        json={"raw_json": {"mcpServers": {"bad": {"command": "npx", "args": ["-y", "foo"]}}}},
    )
    assert stdio_imp.status_code == 400


def test_expired_token_rejected():
    past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    with pytest.raises(ValueError):
        Store(sqlite_path=Path("unused")).create_token(
            {"user_id": "u1", "username": "u1", "role": "user"},
            "Past",
            past,
        )


def test_client_probe_parses_sse_and_json():
    import httpx

    json_resp = httpx.Response(200, headers={"content-type": "application/json"}, json={"jsonrpc": "2.0", "id": 1, "result": {"ok": True}})
    assert client_probe._parse_rpc_response(json_resp)["result"]["ok"] is True

    sse_resp = httpx.Response(
        200,
        headers={"content-type": "text/event-stream"},
        text='event: message\ndata: {"jsonrpc":"2.0","id":2,"result":{"tools":[{"name":"t1"}]}}\n\n',
    )
    assert client_probe._parse_rpc_response(sse_resp)["result"]["tools"][0]["name"] == "t1"


def test_backend_headers_handle_unicode_display_name():
    import httpx
    from pucaibot.services.native_tools.main import _build_identity

    tb = ToolBackend(base_url="http://native-tools:8090")
    headers = tb._headers({
        "user_id": "210744436",
        "username": "210744436",
        "display_name": "Maosen.Lian 连茂森",
        "role": "admin",
    })
    # Must be encodable as ASCII HTTP headers for httpx
    req = httpx.Request("GET", "http://native-tools:8090/internal/tools", headers=headers)
    assert req.headers["X-Pucaibot-Display-Name"].isascii()
    decoded = _build_identity(
        req.headers["X-Pucaibot-User-ID"],
        req.headers["X-Pucaibot-Username"],
        req.headers["X-Pucaibot-Display-Name"],
        req.headers["X-Pucaibot-Role"],
    )
    assert decoded["display_name"] == "Maosen.Lian 连茂森"
