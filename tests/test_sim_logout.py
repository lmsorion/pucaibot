import json

from pucaibot.services.has import clients
from pucaibot.services.has.sim_release import release_user_sessions


def test_release_stops_only_own_running_sessions(monkeypatch):
    stopped = []

    class _Message:
        def __init__(self, payload):
            self.payload = payload

    class _Stub:
        def ListSessions(self, request, metadata=None):
            return _Message(json.dumps({
                "items": [
                    {"id": "mine", "owner_id": "u1", "status": "running"},
                    {"id": "starting", "owner_id": "u1", "status": "starting"},
                    {"id": "done", "owner_id": "u1", "status": "stopped"},
                    {"id": "other", "owner_id": "u2", "status": "running"},
                ]
            }))

        def StopSession(self, request, metadata=None):
            stopped.append(request.id)
            return _Message("{}")

    monkeypatch.setattr(clients, "sims", lambda: _Stub())
    release_user_sessions({"id": "u1", "username": "u1", "role": "admin"})
    assert stopped == ["mine", "starting"]


def test_page_logout_releases_then_clears_cookie(client, monkeypatch):
    released = []
    monkeypatch.setattr(
        "pucaibot.services.has.sim_release.release_user_sessions",
        lambda user: released.append(user["id"]),
    )
    login = client.post("/api/auth/login", json={"username": "orion", "password": "orion"})
    assert login.status_code == 200, login.text
    out = client.post("/api/auth/logout")
    assert out.status_code == 200
    assert released == ["orion"]
    assert "aibot_session" not in out.cookies or out.cookies.get("aibot_session") in ("", None)
