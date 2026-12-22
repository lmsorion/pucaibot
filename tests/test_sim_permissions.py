import json

import grpc
import pytest

from pucaibot.common.errors import unavailable
from pucaibot.common.rpc import metadata_of
from pucaibot.pb.common.v1 import common_pb2
from pucaibot.pb.sim_control.v1 import sim_control_pb2
from pucaibot.services.authorization import catalog
from pucaibot.services.sim_control import servicer as control
from pucaibot.services.sim_control import tags


class RpcDenied(Exception):
    def __init__(self, code, details):
        super().__init__(details)
        self.code = code


class Context:
    def __init__(self, user_id, role="user"):
        self.user = {"id": user_id, "role": role}

    def invocation_metadata(self):
        return metadata_of(self.user)

    def abort(self, code, details):
        raise RpcDenied(code, details)


@pytest.fixture
def grants(monkeypatch, tmp_path):
    monkeypatch.setenv("AUTHORIZATION_DB", str(tmp_path / "grants.sqlite3"))
    monkeypatch.setenv("LEGACY_AIBOT_CONFIG", str(tmp_path / "absent.toml"))

    def set_permissions(user_id, *permissions):
        catalog.replace_permissions(
            {"id": "root", "username": "root", "role": "admin"},
            {"id": user_id, "username": user_id, "role": "user"},
            list(permissions),
        )

    return set_permissions


@pytest.fixture
def sessions(monkeypatch):
    rows = {
        user_id: {
            "id": user_id,
            "owner_id": user_id,
            "tool_id": "example",
            "status": "running",
            "public_url": "/fake-private-url/" + user_id,
            "port": 19200 + index,
            "tool_access_key": "test-access-key",
        }
        for index, user_id in enumerate(("alice", "bob"))
    }

    def execute(operation, payload):
        if operation == "sim.sessions.list":
            return {"items": [row for row in rows.values() if all(row.get(key) == value for key, value in payload.items())]}
        row = rows[payload["id"]]
        if operation == "sim.sessions.get":
            return row
        assert operation == "sim.sessions.update"
        row.update(payload["fields"])
        return row

    def stop(session_id):
        return execute("sim.sessions.update", {"id": session_id, "fields": {"status": "stopped"}})

    monkeypatch.setattr(control, "exec_op", execute)
    monkeypatch.setattr(control, "stop_session", stop)
    return rows


def test_granted_session_management_preserves_owner_privacy_and_respects_revocation(grants, sessions):
    sim = control.SimControlServicer()
    actor = Context("alice")
    other = common_pb2.IdRequest(id="bob")
    own = common_pb2.IdRequest(id="alice")

    with pytest.raises(RpcDenied) as denied:
        sim.StopSession(other, actor)
    assert denied.value.code is grpc.StatusCode.PERMISSION_DENIED
    assert json.loads(sim.Heartbeat(own, actor).payload)["heartbeat_at"] > 0

    grants("alice", catalog.SIM_SESSIONS_MANAGE)
    response = json.loads(sim.ListSessions(common_pb2.Empty(), actor).payload)
    assert response["can_manage_sessions"] is True
    assert response["can_manage_tags"] is False
    assert {entry["session_id"] for entry in response["occupancy"]} == {"alice", "bob"}
    entries = {item["id"]: item for item in response["items"]}
    assert "public_url" in entries["alice"]
    assert {"port", "public_url", "tool_access_key"}.isdisjoint(entries["bob"])
    assert "tool_access_key" not in entries["alice"]
    heartbeat = json.loads(sim.Heartbeat(other, actor).payload)
    assert heartbeat["id"] == "bob"
    assert {"port", "public_url", "tool_access_key"}.isdisjoint(heartbeat)
    assert json.loads(sim.StopSession(other, actor).payload)["status"] == "stopped"

    grants("alice")
    with pytest.raises(RpcDenied) as denied:
        sim.StopSession(other, actor)
    assert denied.value.code is grpc.StatusCode.PERMISSION_DENIED


def test_grant_store_unavailability_keeps_owner_sessions_available(monkeypatch, sessions):
    def offline(_user_id):
        raise unavailable("授权存储暂不可用")

    monkeypatch.setattr(catalog.repo, "get_grants", offline)
    sim = control.SimControlServicer()
    actor = Context("alice")
    response = json.loads(sim.ListSessions(common_pb2.Empty(), actor).payload)
    assert response["can_manage_sessions"] is False
    assert response["can_manage_tags"] is False
    assert {item["id"] for item in response["items"]} == {"alice"}
    assert next(row for row in response["occupancy"] if row["user_id"] == "bob")["session_id"] == ""
    with pytest.raises(RpcDenied) as denied:
        sim.StopSession(common_pb2.IdRequest(id="bob"), actor)
    assert denied.value.code is grpc.StatusCode.UNAVAILABLE
    assert sessions["bob"]["status"] == "running"
    own = common_pb2.IdRequest(id="alice")
    assert json.loads(sim.Heartbeat(own, actor).payload)["heartbeat_at"] > 0
    assert json.loads(sim.StopSession(own, actor).payload)["status"] == "stopped"


def test_granted_tag_management_covers_all_writes_without_session_management(grants, monkeypatch, sessions):
    calls = []
    monkeypatch.setattr(tags, "create_tag", lambda name: calls.append(("create", name)))
    monkeypatch.setattr(tags, "rename_tag", lambda tag_id, name: calls.append(("rename", tag_id, name)))
    monkeypatch.setattr(tags, "delete_tag", lambda tag_id: calls.append(("delete", tag_id)))
    monkeypatch.setattr(tags, "set_tool_tags", lambda tool_id, tag_ids: calls.append(("assign", tool_id, tag_ids)))
    monkeypatch.setattr(control, "_tools", lambda: [{"id": "example"}])
    sim = control.SimControlServicer()
    actor = Context("alice")
    operations = [
        (sim.CreateTag, sim_control_pb2.Json(payload='{"name":"新标签"}')),
        (sim.RenameTag, sim_control_pb2.Json(payload='{"id":"1","name":"改名"}')),
        (sim.DeleteTag, common_pb2.IdRequest(id="1")),
        (sim.SetToolTags, sim_control_pb2.Json(payload='{"tool_id":"example","tag_ids":[1]}')),
    ]

    grants("alice", catalog.SIM_SESSIONS_MANAGE)
    for operation, request in operations:
        with pytest.raises(RpcDenied) as denied:
            operation(request, actor)
        assert denied.value.code is grpc.StatusCode.PERMISSION_DENIED
    assert calls == []

    grants("alice", catalog.SIM_TAGS_MANAGE)
    for operation, request in operations:
        assert json.loads(operation(request, actor).payload)["ok"] is True
    assert calls == [("create", "新标签"), ("rename", "1", "改名"), ("delete", "1"), ("assign", "example", [1])]
    with pytest.raises(RpcDenied) as denied:
        sim.StopSession(common_pb2.IdRequest(id="bob"), actor)
    assert denied.value.code is grpc.StatusCode.PERMISSION_DENIED
    response = json.loads(sim.ListSessions(common_pb2.Empty(), actor).payload)
    assert response["can_manage_tags"] is True
    assert response["can_manage_sessions"] is False
