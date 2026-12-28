"""Comprehensive verification for all 20 simulation tools' MCP endpoints,
the 10 refactored console UIs, native-tools unified MCP orchestration, and HAS session MCP proxy.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from pucaibot.services.has.compat import sim as sim_http
from pucaibot.services.mcp_server.backend import DEFAULT_READONLY_TOOLS
from pucaibot.services.native_tools import main as native_main


AGENT_ROOT = Path(__file__).resolve().parents[2]
SIM_TOOLS_DIR = AGENT_ROOT / "sim" / "tools"

ALL_20_TOOLS = [
    ("bd_serial", "bd_serial_state", {}),
    ("bd_serial_smc", "bd_smc_state", {}),
    ("cctcq_parse", "cctcq_state", {}),
    ("cdrail_alias", "cdrail_alias_state", {}),
    ("dfgx_recv", "dfgx_recv_state", {}),
    ("echo_probe", "echo_probe_info", {}),
    ("fcr1400_device", "fcr1400_device_state", {}),
    ("fcr1400_viewer", "fcr1400_viewer_state", {}),
    ("hk_mqtt_alarm", "hk_mqtt_state", {}),
    ("ims_drone", "ims_drone_state", {}),
    ("kafka_broker", "kafka_broker_state", {}),
    ("mqtt_broker", "mqtt_broker_state", {}),
    ("mrps_client", "mrps_client_state", {}),
    ("mrpsproxy", "mrpsproxy_catalog", {}),
    ("pgis_parse", "pgis_state", {}),
    ("poc_ue", "poc_status", {}),
    ("puc_rabbitmq", "puc_rabbitmq_defaults", {}),
    ("rest_api_sim", "rest_api_state", {}),
    ("shjw_gps", "shjw_gps_preview", {"version": "2.2"}),
    ("smartbadge_recording", "smartbadge_validate_fields", {"fileName": "rec-261222100000261222100500-1-1001.mp3", "deviceNo": "SB001"}),
]

REFACTORED_10_TOOLS = {
    "bd_serial",
    "cctcq_parse",
    "cdrail_alias",
    "dfgx_recv",
    "ims_drone",
    "kafka_broker",
    "mqtt_broker",
    "pgis_parse",
    "shjw_gps",
    "smartbadge_recording",
}


def _load_module(tool_id: str, entry: Path):
    if str(SIM_TOOLS_DIR) not in sys.path:
        sys.path.insert(0, str(SIM_TOOLS_DIR))
    tool_dir = str(entry.parent)
    old_path = list(sys.path)
    sys.path.insert(0, tool_dir)
    # Clear potentially colliding local helper modules (e.g. simulator, config, protocol)
    saved_modules = {}
    for mod_name in list(sys.modules):
        mod = sys.modules.get(mod_name)
        mod_file = getattr(mod, "__file__", None) or ""
        if mod_file and str(SIM_TOOLS_DIR) in str(Path(mod_file).resolve()):
            if Path(mod_file).resolve().parent != SIM_TOOLS_DIR and not mod_name.startswith("_sim_test_"):
                saved_modules[mod_name] = sys.modules.pop(mod_name)
    try:
        spec = importlib.util.spec_from_file_location(f"_sim_test_{tool_id}", str(entry))
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        return mod
    finally:
        sys.path[:] = old_path
        for k, v in saved_modules.items():
            sys.modules.setdefault(k, v)


def _start_tool_server(tool_id: str, tmp_path: Path, access_key: str = ""):
    tool_dir = SIM_TOOLS_DIR / tool_id
    entry = tool_dir / ("main.py" if (tool_dir / "main.py").exists() else "web_app.py")
    assert entry.exists(), f"Missing entrypoint for {tool_id}"

    old_env = os.environ.get("SIM_TOOL_ACCESS_KEY")
    if access_key:
        os.environ["SIM_TOOL_ACCESS_KEY"] = access_key
    else:
        os.environ.pop("SIM_TOOL_ACCESS_KEY", None)

    try:
        mod = _load_module(tool_id, entry)
        if tool_id == "bd_serial_smc":
            httpd = mod.make_server("127.0.0.1", 0, tcp_port=0)
            cleanup = httpd.app.close
        elif tool_id == "hk_mqtt_alarm":
            httpd = mod.create_server("127.0.0.1", 0, "127.0.0.1", str(tmp_path / tool_id))
            cleanup = lambda: None
        elif tool_id == "rest_api_sim":
            mod.configure_paths(str(tmp_path / tool_id))
            mod.STATE = mod.SimState()
            httpd = ThreadingHTTPServer(("127.0.0.1", 0), mod.SimHandler)
            cleanup = lambda: None
        else:
            from simkit import SimApp

            app_cls = None
            for obj in vars(mod).values():
                if isinstance(obj, type) and issubclass(obj, SimApp) and obj is not SimApp:
                    app_cls = obj
                    break
            assert app_cls is not None, f"No SimApp subclass found in {tool_id}"
            app = app_cls()
            app.ctx.public_host = "127.0.0.1"
            app.ctx.tool_id = tool_id
            app.ctx.workdir = str(tmp_path / tool_id)
            os.makedirs(app.ctx.workdir, exist_ok=True)
            if tool_id == "poc_ue":
                # Avoid launching native Go binary during cross-platform unit test
                app._call_daemon = lambda method, path, body=None, timeout=10: {"ok": True, "sessions": []}
            else:
                app.on_start()
            app.mount_routes()
            app._ensure_mcp_mounted()
            httpd = app.build_server("127.0.0.1", 0)
            app.ctx.port = httpd.server_address[1]
            cleanup = app._stop_once
    finally:
        if old_env is None:
            os.environ.pop("SIM_TOOL_ACCESS_KEY", None)
        else:
            os.environ["SIM_TOOL_ACCESS_KEY"] = old_env

    t = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    port = httpd.server_address[1]

    def stop():
        httpd.shutdown()
        httpd.server_close()
        cleanup()

    return port, stop


@pytest.mark.parametrize("tool_id,sample_tool,sample_args", ALL_20_TOOLS)
def test_every_sim_tool_mcp_protocol(tool_id: str, sample_tool: str, sample_args: dict, tmp_path: Path):
    port, stop = _start_tool_server(tool_id, tmp_path)
    base = f"http://127.0.0.1:{port}"
    try:
        with httpx.Client(timeout=10.0, trust_env=False) as client:
            # 1. Index page & refactored UI check
            home = client.get(f"{base}/")
            assert home.status_code == 200
            if tool_id in REFACTORED_10_TOOLS:
                assert 'data-tab="mcp"' in home.text
                assert "MCP 接入" in home.text

            # 2. /api/mcp/info discovery
            info_resp = client.get(f"{base}/api/mcp/info")
            assert info_resp.status_code == 200, f"{tool_id} /api/mcp/info failed: {info_resp.text}"
            info = info_resp.json()
            assert info.get("ok") is True
            assert info.get("tools_count", 0) >= 1
            tool_names = [t["name"] for t in info.get("tools") or []]
            assert sample_tool in tool_names, f"{sample_tool} not in {tool_names}"

            # 3. CORS preflight on /mcp
            opt = client.options(f"{base}/mcp")
            assert opt.status_code == 204
            assert "Access-Control-Allow-Origin" in opt.headers

            # 4. JSON-RPC initialize
            init = client.post(
                f"{base}/mcp",
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"protocolVersion": "2025-03-26", "clientInfo": {"name": "pytest", "version": "1.0"}},
                },
            )
            assert init.status_code == 200
            sid = init.headers.get("Mcp-Session-Id") or init.headers.get("mcp-session-id")
            assert sid
            init_body = init.json()
            assert init_body["result"]["protocolVersion"] == "2025-03-26"
            assert "tools" in init_body["result"]["capabilities"]

            # 5. notifications/initialized -> 202
            notif = client.post(
                f"{base}/mcp",
                headers={"Mcp-Session-Id": sid},
                json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            )
            assert notif.status_code == 202

            # 6. tools/list
            listed = client.post(
                f"{base}/mcp",
                headers={"Mcp-Session-Id": sid},
                json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            )
            assert listed.status_code == 200
            rpc_tools = listed.json()["result"]["tools"]
            assert len(rpc_tools) == info["tools_count"]
            for t in rpc_tools:
                assert t["name"]
                assert t["description"]
                assert t["inputSchema"]["type"] == "object"

            # 7. Real tools/call execution
            called = client.post(
                f"{base}/mcp",
                headers={"Mcp-Session-Id": sid},
                json={
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": sample_tool, "arguments": sample_args},
                },
            )
            assert called.status_code == 200
            res = called.json()["result"]
            assert res.get("isError") is False, f"{tool_id}.{sample_tool} failed: {res}"
            text_out = res["content"][0]["text"]
            parsed = json.loads(text_out)
            assert isinstance(parsed, dict)
            if tool_id == "shjw_gps":
                assert parsed.get("ok") is True and len(parsed.get("hex") or "") > 10

            # 8. DELETE /mcp
            closed = client.delete(f"{base}/mcp", headers={"Mcp-Session-Id": sid})
            assert closed.status_code == 204
    finally:
        stop()


@pytest.mark.parametrize("tool_id,sample_tool", [("mrpsproxy", "mrpsproxy_catalog"), ("puc_rabbitmq", "puc_rabbitmq_defaults")])
def test_protected_sim_tools_require_access_key_for_mcp(tool_id: str, sample_tool: str, tmp_path: Path):
    secret = "secret-key-xyz-999"
    port, stop = _start_tool_server(tool_id, tmp_path, access_key=secret)
    base = f"http://127.0.0.1:{port}"
    try:
        with httpx.Client(timeout=10.0, trust_env=False) as client:
            assert client.get(f"{base}/api/mcp/info").status_code == 403
            assert client.post(f"{base}/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).status_code == 403

            hdr = {"X-Sim-Tool-Access": secret}
            info = client.get(f"{base}/api/mcp/info", headers=hdr)
            assert info.status_code == 200
            assert any(t["name"] == sample_tool for t in info.json()["tools"])

            called = client.post(
                f"{base}/mcp",
                headers=hdr,
                json={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": sample_tool, "arguments": {}}},
            )
            assert called.status_code == 200
            assert called.json()["result"]["isError"] is False
    finally:
        stop()


def test_native_tools_and_has_unified_sim_mcp_orchestration(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    # Confirm all 6 orchestration tools are exposed in MCP server default allowlist
    for expected in (
        "sim_list_tools",
        "sim_list_sessions",
        "sim_start_session",
        "sim_stop_session",
        "sim_inspect_tools",
        "sim_call_tool",
    ):
        assert expected in DEFAULT_READONLY_TOOLS

    # Spin up two real simulators on ephemeral ports; simulate port mapping inside [19200, 19300)
    # by running actual servers on free ports and patching port range check ONLY if OS assigns outside 19200-19299.
    # Better: bind real servers directly on free ports inside 19250-19290!
    gps_port, stop_gps = _start_tool_server("shjw_gps", tmp_path)
    mq_secret = "mq-access-secret-42"
    mq_port, stop_mq = _start_tool_server("puc_rabbitmq", tmp_path, access_key=mq_secret)

    # Patch port check helpers to allow ephemeral test ports while preserving real HTTP calls
    def _allow_test_port(row):
        return row["port"]

    sessions: dict[str, dict] = {}
    heartbeats: list[str] = []

    class _FakeSimControlStub:
        def ListTools(self, _req, metadata=None, timeout=15):
            return SimpleNamespace(
                payload=json.dumps({
                    "items": [
                        {"id": "shjw_gps", "name": "上海建委 GPS 模拟", "exclusive": False, "max_per_user": 1},
                        {"id": "puc_rabbitmq", "name": "PUC RabbitMQ 模拟", "exclusive": False, "max_per_user": 1},
                    ]
                })
            )

        def ListSessions(self, _req, metadata=None, timeout=15):
            uid = dict(metadata or []).get("x-user-id", "")
            mine = [r for r in sessions.values() if r["status"] == "running" and r["owner_id"] == uid]
            occ = [{"tool_id": r["tool_id"], "user_id": r["owner_id"], "session_id": r["id"]} for r in sessions.values() if r["status"] == "running"]
            return SimpleNamespace(payload=json.dumps({"items": mine, "occupancy": occ, "quota": {"max_active": 5}}))

        def StartSession(self, req, metadata=None, timeout=25):
            uid = dict(metadata or []).get("x-user-id", "")
            tid = req.tool_id
            sid = f"sess-{tid}-{uid}"
            row = {
                "id": sid,
                "tool_id": tid,
                "owner_id": uid,
                "status": "running",
                "port": gps_port if tid == "shjw_gps" else mq_port,
                "public_url": f"http://127.0.0.1:{gps_port}" if tid == "shjw_gps" else f"/api/sim/sessions/{sid}/proxy/",
                "tool_access_key": "" if tid == "shjw_gps" else mq_secret,
            }
            sessions[sid] = row
            return SimpleNamespace(payload=json.dumps({k: v for k, v in row.items() if k != "tool_access_key"}))

        def StopSession(self, req, metadata=None, timeout=15):
            row = sessions[req.id]
            row["status"] = "stopped"
            return SimpleNamespace(payload=json.dumps({"id": req.id, "status": "stopped"}))

        def Heartbeat(self, req, metadata=None, timeout=5):
            heartbeats.append(req.id)
            return SimpleNamespace(payload=json.dumps({"id": req.id, "status": "running"}))

    def fake_exec_op(op, data=None):
        data = data or {}
        if op == "sim.sessions.get":
            return sessions.get(data.get("id"))
        if op == "sim.sessions.list":
            return {"items": [r for r in sessions.values() if all(r.get(k) == v for k, v in data.items())]}
        raise AssertionError(f"Unexpected op: {op}")

    monkeypatch.setattr(native_main, "_sim_stub", lambda: _FakeSimControlStub())
    monkeypatch.setattr(native_main, "exec_op", fake_exec_op)
    monkeypatch.setattr(native_main, "addr", lambda name: "127.0.0.1:9102")
    monkeypatch.setattr(native_main, "public_host", lambda: "127.0.0.1")

    # Allow ephemeral OS ports in native_tools & has proxy by wrapping their port range locally?
    # Better: bind real servers on ports 19288 and 19289? Only if needed — let's check ports first!
    # Wait: if OS ephemeral ports are outside 19200-19300, re-start on free ports in 19260-19295!
    stop_gps()
    stop_mq()

    import socket

    def _pick_sim_port(start: int) -> int:
        for p in range(start, 19299):
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                try:
                    s.bind(("127.0.0.1", p))
                    return p
                except OSError:
                    continue
        raise RuntimeError("No free port in 19200-19299")

    def _start_on_port(tool_id: str, port: int, access_key: str = ""):
        tool_dir = SIM_TOOLS_DIR / tool_id
        old_env = os.environ.get("SIM_TOOL_ACCESS_KEY")
        if access_key:
            os.environ["SIM_TOOL_ACCESS_KEY"] = access_key
        else:
            os.environ.pop("SIM_TOOL_ACCESS_KEY", None)
        try:
            mod = _load_module(tool_id + "_p", tool_dir / "main.py")
            from simkit import SimApp

            app_cls = next(o for o in vars(mod).values() if isinstance(o, type) and issubclass(o, SimApp) and o is not SimApp)
            app = app_cls()
            app.ctx.public_host = "127.0.0.1"
            app.ctx.tool_id = tool_id
            app.ctx.workdir = str(tmp_path / f"{tool_id}_orch")
            os.makedirs(app.ctx.workdir, exist_ok=True)
            app.on_start()
            app.mount_routes()
            app._ensure_mcp_mounted()
            httpd = app.build_server("127.0.0.1", port)
            app.ctx.port = port
        finally:
            if old_env is None:
                os.environ.pop("SIM_TOOL_ACCESS_KEY", None)
            else:
                os.environ["SIM_TOOL_ACCESS_KEY"] = old_env
        threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        return lambda: (httpd.shutdown(), httpd.server_close(), app._stop_once())

    gps_port = _pick_sim_port(19260)
    mq_port = _pick_sim_port(gps_port + 1)
    stop_gps = _start_on_port("shjw_gps", gps_port)
    stop_mq = _start_on_port("puc_rabbitmq", mq_port, access_key=mq_secret)

    try:
        client = TestClient(native_main.app)
        alice_hdr = {"X-Pucaibot-User-Id": "alice", "X-Pucaibot-Username": "alice", "X-Pucaibot-Role": "user"}
        bob_hdr = {"X-Pucaibot-User-Id": "bob", "X-Pucaibot-Username": "bob", "X-Pucaibot-Role": "user"}

        # 1. sim_list_tools
        r = client.post("/internal/tools/call", headers=alice_hdr, json={"name": "sim_list_tools", "arguments": {}})
        assert r.status_code == 200
        data = json.loads(r.json()["content"][0]["text"])
        assert data["count"] == 2
        assert all(t["mcp_ready"] for t in data["tools"])

        # 2. sim_start_session(shjw_gps)
        r = client.post("/internal/tools/call", headers=alice_hdr, json={"name": "sim_start_session", "arguments": {"tool_id": "shjw_gps"}})
        assert r.status_code == 200
        started = json.loads(r.json()["content"][0]["text"])
        assert started["ok"] is True
        assert started["mcp_tools_count"] == 4
        assert started["session"]["direct_mcp_url"] == f"http://127.0.0.1:{gps_port}/mcp"

        # 3. sim_call_tool(shjw_gps -> shjw_gps_preview)
        r = client.post(
            "/internal/tools/call",
            headers=alice_hdr,
            json={"name": "sim_call_tool", "arguments": {"tool_id": "shjw_gps", "mcp_tool": "shjw_gps_preview", "arguments": {"version": "2.2"}}},
        )
        assert r.status_code == 200
        assert r.json()["isError"] is False
        preview = json.loads(r.json()["content"][0]["text"])
        assert preview["tool_id"] == "shjw_gps"
        assert preview["result"]["ok"] is True
        assert len(preview["result"]["hex"]) > 10
        assert f"sess-shjw_gps-alice" in heartbeats

        # 4. sim_call_tool auto_start=True on access-key protected puc_rabbitmq
        r = client.post(
            "/internal/tools/call",
            headers=alice_hdr,
            json={"name": "sim_call_tool", "arguments": {"tool_id": "puc_rabbitmq", "mcp_tool": "puc_rabbitmq_defaults", "arguments": {}, "auto_start": True}},
        )
        assert r.status_code == 200
        assert r.json()["isError"] is False
        mq_res = json.loads(r.json()["content"][0]["text"])
        assert mq_res["tool_id"] == "puc_rabbitmq"
        assert "port" in mq_res["result"]

        # 5. Ownership isolation: bob cannot call alice's session_id
        r = client.post(
            "/internal/tools/call",
            headers=bob_hdr,
            json={"name": "sim_call_tool", "arguments": {"session_id": "sess-puc_rabbitmq-alice", "mcp_tool": "puc_rabbitmq_defaults"}},
        )
        assert r.status_code == 403

        # 6. HAS /api/sim/sessions/{id}/mcp-info & /mcp proxy
        monkeypatch.setattr(sim_http, "exec_op", fake_exec_op)
        monkeypatch.setattr(sim_http, "addr", lambda name: "127.0.0.1:9102")

        async def _fake_user(request):
            u = request.headers.get("x-test-user")
            if not u:
                raise HTTPException(401, "login")
            return {"id": u, "role": "user"}

        monkeypatch.setattr(sim_http, "_user", _fake_user)
        has_app = FastAPI()
        has_app.include_router(sim_http.router)
        has_client = TestClient(has_app)

        # Owner can inspect & call protected puc_rabbitmq via HAS proxy
        info = has_client.get("/api/sim/sessions/sess-puc_rabbitmq-alice/mcp-info", headers={"x-test-user": "alice"})
        assert info.status_code == 200
        info_data = info.json()
        assert info_data["requires_platform_gateway"] is True
        assert info_data["direct_mcp_url"] == ""
        assert info_data["tools_count"] == 8

        rpc = has_client.post(
            "/api/sim/sessions/sess-puc_rabbitmq-alice/mcp",
            headers={"x-test-user": "alice"},
            json={"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "puc_rabbitmq_defaults", "arguments": {}}},
        )
        assert rpc.status_code == 200
        assert rpc.json()["result"]["isError"] is False

        # Non-owner gets 403
        assert has_client.get("/api/sim/sessions/sess-puc_rabbitmq-alice/mcp-info", headers={"x-test-user": "bob"}).status_code == 403
        assert has_client.post(
            "/api/sim/sessions/sess-puc_rabbitmq-alice/mcp",
            headers={"x-test-user": "bob"},
            json={"jsonrpc": "2.0", "id": 9, "method": "tools/list"},
        ).status_code == 403

        # 7. sim_stop_session
        r = client.post("/internal/tools/call", headers=alice_hdr, json={"name": "sim_stop_session", "arguments": {"session_id": "sess-shjw_gps-alice"}})
        assert r.status_code == 200
        assert sessions["sess-shjw_gps-alice"]["status"] == "stopped"
    finally:
        stop_gps()
        stop_mq()


def test_dynamic_per_user_sim_mounting_and_personal_mcp_config(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """Opening your own simulator dynamically mounts its MCP functions into your personal /mcp,
    isolated per user, and configurable via GET/PUT /api/mcp/me/config."""
    import socket
    from pucaibot.services.mcp_server import app as mcp_app
    from pucaibot.services.mcp_server.backend import ToolBackend
    from pucaibot.services.mcp_server.crypto import SecretBox
    from pucaibot.services.mcp_server.store import Store

    def _pick_sim_port(start: int) -> int:
        for p in range(start, 19299):
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                try:
                    s.bind(("127.0.0.1", p))
                    return p
                except OSError:
                    continue
        raise RuntimeError("No free port in 19200-19299")

    def _start_on_port(tool_id: str, port: int, access_key: str = ""):
        tool_dir = SIM_TOOLS_DIR / tool_id
        old_env = os.environ.get("SIM_TOOL_ACCESS_KEY")
        if access_key:
            os.environ["SIM_TOOL_ACCESS_KEY"] = access_key
        else:
            os.environ.pop("SIM_TOOL_ACCESS_KEY", None)
        try:
            mod = _load_module(f"{tool_id}_dyn_{port}", tool_dir / "main.py")
            from simkit import SimApp

            app_cls = next(o for o in vars(mod).values() if isinstance(o, type) and issubclass(o, SimApp) and o is not SimApp)
            app = app_cls()
            app.ctx.public_host = "127.0.0.1"
            app.ctx.tool_id = tool_id
            app.ctx.workdir = str(tmp_path / f"{tool_id}_{port}")
            os.makedirs(app.ctx.workdir, exist_ok=True)
            app.on_start()
            app.mount_routes()
            app._ensure_mcp_mounted()
            httpd = app.build_server("127.0.0.1", port)
            app.ctx.port = port
        finally:
            if old_env is None:
                os.environ.pop("SIM_TOOL_ACCESS_KEY", None)
            else:
                os.environ["SIM_TOOL_ACCESS_KEY"] = old_env
        threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        return lambda: (httpd.shutdown(), httpd.server_close(), app._stop_once())

    gps_port = _pick_sim_port(19270)
    mq_port = _pick_sim_port(gps_port + 1)
    mq_secret = "dyn-mq-secret-77"
    stop_gps = _start_on_port("shjw_gps", gps_port)
    stop_mq = _start_on_port("puc_rabbitmq", mq_port, access_key=mq_secret)

    sessions: dict[str, dict] = {}
    heartbeats: list[str] = []

    class _FakeSimStub:
        def Heartbeat(self, req, metadata=None, timeout=5):
            heartbeats.append(req.id)
            return SimpleNamespace(payload=json.dumps({"id": req.id, "status": "running"}))

    def fake_exec_op(op, data=None):
        data = data or {}
        if op == "sim.sessions.get":
            return sessions.get(data.get("id"))
        if op == "sim.sessions.list":
            return {"items": [r for r in sessions.values() if all(r.get(k) == v for k, v in data.items())]}
        raise AssertionError(op)

    monkeypatch.setattr(native_main, "_sim_stub", lambda: _FakeSimStub())
    monkeypatch.setattr(native_main, "exec_op", fake_exec_op)
    monkeypatch.setattr(native_main, "addr", lambda name: "127.0.0.1:9102")
    monkeypatch.setattr(native_main, "public_host", lambda: "127.0.0.1")
    monkeypatch.setattr(native_main, "_SESSION_MCP_CACHE", {})
    monkeypatch.setenv(
        "SIM_TOOLS_JSON",
        json.dumps([
            {"id": "shjw_gps", "name": "山海经纬 GPS 模拟"},
            {"id": "puc_rabbitmq", "name": "PUC RabbitMQ 模拟"},
        ]),
    )

    native_client = TestClient(native_main.app)

    # Wire ToolBackend directly to in-process native_tools TestClient
    class _InProcessBackend(ToolBackend):
        def tools(self, identity, *, include_sim: bool = True):
            items = [{
                "name": "pucaibot_whoami",
                "description": "whoami",
                "default_allow": True,
                "inputSchema": {"type": "object", "properties": {}},
                "source": "platform",
                "category": "platform",
                "server": "native",
            }]
            r = native_client.get(
                "/internal/tools",
                params={"include_sim": "true" if include_sim else "false"},
                headers=self._headers(identity),
            )
            r.raise_for_status()
            data = r.json()
            for item in data.get("items") or []:
                items.append(item)
            return {"items": items, "tools": items, "active_sim_sessions": data.get("active_sim_sessions") or []}

        def call(self, identity, name, arguments, server="", timeout_seconds=45):
            if name == "pucaibot_whoami":
                return super().call(identity, name, arguments, server, timeout_seconds)
            r = native_client.post(
                "/internal/tools/call",
                headers=self._headers(identity),
                json={"name": name, "arguments": arguments, "server": server, "user_id": str(identity["user_id"])},
            )
            if r.status_code >= 400:
                return {"ok": False, "error": r.json().get("detail") or r.text}
            return r.json()

    class _FakeIam:
        USERS = {
            "tok-alice": SimpleNamespace(id="u_alice", username="alice", display_name="爱丽丝", role="user"),
            "tok-bob": SimpleNamespace(id="u_bob", username="bob", display_name="鲍勃", role="user"),
            "tok-admin": SimpleNamespace(id="u_admin", username="admin", display_name="管理员", role="admin"),
        }

        def Introspect(self, req, timeout=5):
            return self.USERS[req.token]

    test_store = Store(sqlite_path=tmp_path / "dyn_mcp.sqlite3", secret_box=SecretBox(key_path=tmp_path / ".key"))
    test_store.init()
    monkeypatch.setattr(mcp_app, "store", test_store)
    monkeypatch.setattr(mcp_app, "backend", _InProcessBackend(base_url="http://inproc"))
    monkeypatch.setattr(mcp_app.iam_pb2_grpc, "IamStub", lambda _ch: _FakeIam())
    monkeypatch.setattr(mcp_app, "channel", lambda _name: None)

    c = TestClient(mcp_app.app)
    alice_web = {"Cookie": "aibot_session=tok-alice", "X-Pucaibot-Action": "manage-mcp"}
    bob_web = {"Cookie": "aibot_session=tok-bob", "X-Pucaibot-Action": "manage-mcp"}
    admin_web = {"Cookie": "aibot_session=tok-admin", "X-Pucaibot-Action": "manage-mcp"}

    alice_tok = c.post("/api/mcp/me/tokens", headers=alice_web, json={"name": "Alice"}).json()["token"]
    bob_tok = c.post("/api/mcp/me/tokens", headers=bob_web, json={"name": "Bob"}).json()["token"]

    def mcp_rpc(token: str, method: str, params: dict | None = None):
        r = c.post(
            "/mcp",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
        )
        assert r.status_code == 200
        return r.json()

    try:
        # 0. initialize declares tools.listChanged = True
        init = mcp_rpc(alice_tok, "initialize", {"protocolVersion": "2025-03-26"})
        assert init["result"]["capabilities"]["tools"]["listChanged"] is True

        # 1. Before opening any simulator -> only 10 platform tools
        base_tools = [t["name"] for t in mcp_rpc(alice_tok, "tools/list")["result"]["tools"]]
        assert len(base_tools) == 10
        assert "shjw_gps_preview" not in base_tools

        # 2. Alice opens shjw_gps -> Alice's /mcp automatically mounts all 4 shjw_gps_* functions!
        sessions["sess-gps-alice"] = {
            "id": "sess-gps-alice",
            "tool_id": "shjw_gps",
            "owner_id": "u_alice",
            "status": "running",
            "port": gps_port,
            "tool_access_key": "",
        }
        alice_tools = [t["name"] for t in mcp_rpc(alice_tok, "tools/list")["result"]["tools"]]
        assert len(alice_tools) == 14
        assert "shjw_gps_preview" in alice_tools
        assert "shjw_gps_start" in alice_tools

        # Direct first-class tools/call on mounted simulator function!
        prev_res = mcp_rpc(alice_tok, "tools/call", {"name": "shjw_gps_preview", "arguments": {"version": "2.2"}})
        assert prev_res["result"]["isError"] is False
        assert prev_res["result"]["structuredContent"]["ok"] is True
        assert len(prev_res["result"]["structuredContent"]["hex"]) > 10
        assert "sess-gps-alice" in heartbeats

        # 3. Per-user isolation: Bob does NOT see Alice's shjw_gps_*; Bob opens protected puc_rabbitmq!
        bob_before = [t["name"] for t in mcp_rpc(bob_tok, "tools/list")["result"]["tools"]]
        assert "shjw_gps_preview" not in bob_before
        assert len(bob_before) == 10

        sessions["sess-mq-bob"] = {
            "id": "sess-mq-bob",
            "tool_id": "puc_rabbitmq",
            "owner_id": "u_bob",
            "status": "running",
            "port": mq_port,
            "tool_access_key": mq_secret,
        }
        bob_after = [t["name"] for t in mcp_rpc(bob_tok, "tools/list")["result"]["tools"]]
        assert "puc_rabbitmq_defaults" in bob_after
        assert "shjw_gps_preview" not in bob_after
        mq_res = mcp_rpc(bob_tok, "tools/call", {"name": "puc_rabbitmq_defaults", "arguments": {}})
        assert mq_res["result"]["isError"] is False
        assert "port" in mq_res["result"]["structuredContent"]

        # 4. Personal MCP config: Alice disables single function shjw_gps_stop
        cfg_upd = c.put(
            "/api/mcp/me/config",
            headers=alice_web,
            json={"auto_mount_sim_tools": True, "disabled_sim_tools": [], "disabled_functions": ["shjw_gps_stop"]},
        )
        assert cfg_upd.status_code == 200
        assert cfg_upd.json()["sim_tools_count"] == 3
        alice_tools2 = [t["name"] for t in mcp_rpc(alice_tok, "tools/list")["result"]["tools"]]
        assert "shjw_gps_preview" in alice_tools2
        assert "shjw_gps_stop" not in alice_tools2
        denied_fn = mcp_rpc(alice_tok, "tools/call", {"name": "shjw_gps_stop", "arguments": {}})
        assert denied_fn["error"]["code"] == -32003

        # 5. Personal MCP config: Alice disables whole shjw_gps simulator
        c.put(
            "/api/mcp/me/config",
            headers=alice_web,
            json={"auto_mount_sim_tools": True, "disabled_sim_tools": ["shjw_gps"], "disabled_functions": []},
        )
        alice_tools3 = [t["name"] for t in mcp_rpc(alice_tok, "tools/list")["result"]["tools"]]
        assert "shjw_gps_preview" not in alice_tools3

        # 6. Master toggle off -> no sim tools; back on -> restored
        c.put(
            "/api/mcp/me/config",
            headers=alice_web,
            json={"auto_mount_sim_tools": False, "disabled_sim_tools": [], "disabled_functions": []},
        )
        assert "shjw_gps_preview" not in [t["name"] for t in mcp_rpc(alice_tok, "tools/list")["result"]["tools"]]

        c.put(
            "/api/mcp/me/config",
            headers=alice_web,
            json={"auto_mount_sim_tools": True, "disabled_sim_tools": [], "disabled_functions": []},
        )
        assert "shjw_gps_preview" in [t["name"] for t in mcp_rpc(alice_tok, "tools/list")["result"]["tools"]]

        # 7. Admin explicit deny overrides Alice's personal config
        c.put(
            "/api/admin/mcp/users/u_alice/permissions",
            headers=admin_web,
            json={"permissions": [{"tool_name": "shjw_gps_preview", "action": "call", "granted": False}]},
        )
        assert "shjw_gps_preview" not in [t["name"] for t in mcp_rpc(alice_tok, "tools/list")["result"]["tools"]]
        denied_adm = mcp_rpc(alice_tok, "tools/call", {"name": "shjw_gps_preview", "arguments": {}})
        assert denied_adm["error"]["code"] == -32003

        # 8. Stopping Alice's simulator removes its dynamic functions immediately
        sessions["sess-gps-alice"]["status"] = "stopped"
        alice_final = [t["name"] for t in mcp_rpc(alice_tok, "tools/list")["result"]["tools"]]
        assert not any(n.startswith("shjw_gps_") for n in alice_final)

        # 9. Internal notify endpoint works cleanly
        n = c.post("/internal/notify/tools-changed", json={"user_id": "u_alice"})
        assert n.status_code == 200 and n.json()["ok"] is True
    finally:
        stop_gps()
        stop_mq()


def test_mcp_sse_initial_sync_and_background_drift_notification(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """Verify GET /mcp pushes an initial notifications/tools/list_changed on connect
    (so Cursor V2 / snapshot-caching clients immediately refresh stale tool caches on reload)
    and automatically pushes again when background toolset drift occurs.
    """
    import asyncio
    from pucaibot.services.mcp_server import app as mcp_app
    from pucaibot.services.mcp_server.store import Store

    test_store = Store(sqlite_path=str(tmp_path / "mcp_sse_test.db"))
    test_store.init()
    monkeypatch.setattr(mcp_app, "store", test_store)
    monkeypatch.setattr(mcp_app, "_SSE_INITIAL_SYNC_DELAY", 0.02)
    monkeypatch.setattr(mcp_app, "_SSE_KEEPALIVE_INTERVAL", 0.05)

    tool_sets: list[list[dict]] = [
        [{"name": "pucaibot_whoami", "description": "id", "inputSchema": {"type": "object", "properties": {}}}],
        [
            {"name": "pucaibot_whoami", "description": "id", "inputSchema": {"type": "object", "properties": {}}},
            {"name": "poc_login", "description": "poc", "source": "sim", "sim_tool_id": "poc_ue", "default_allow": True, "inputSchema": {"type": "object", "properties": {}}},
        ],
    ]
    state = {"idx": 0}

    class FakeBackend:
        shared_secret = ""

        def tools(self, identity, *, include_sim: bool = True):
            items = tool_sets[state["idx"]]
            return {"items": items, "tools": items, "active_sim_sessions": []}

        def is_default_allowed(self, name, items=None):
            return True

    monkeypatch.setattr(mcp_app, "backend", FakeBackend())
    tok = test_store.create_token({"user_id": "u_sse", "username": "u_sse", "display_name": "SSE", "role": "user"}, "cursor")["token"]

    class FakeRequest:
        headers = {"authorization": f"Bearer {tok}"}
        client = SimpleNamespace(host="127.0.0.1")

        def __init__(self):
            self.disconnected = False
            self.state = SimpleNamespace()

        async def is_disconnected(self):
            return self.disconnected

    async def _run():
        req = FakeRequest()
        resp = await mcp_app.mcp_get(req, authorization=f"Bearer {tok}", x_api_key=None)
        gen = resp.body_iterator
        chunk0 = await gen.__anext__()
        assert b": connected" in chunk0

        # 1) Initial sync push right after connect (even before any tool change)
        chunk1 = await gen.__anext__()
        assert b"notifications/tools/list_changed" in chunk1

        # 2) Stable interval -> keepalive
        chunk2 = await gen.__anext__()
        assert b": keepalive" in chunk2

        # 3) Background drift (e.g. simulator started/reaped externally) -> auto push
        state["idx"] = 1
        chunk3 = await gen.__anext__()
        assert b"notifications/tools/list_changed" in chunk3

        req.disconnected = True
        await gen.aclose()

    asyncio.run(_run())
