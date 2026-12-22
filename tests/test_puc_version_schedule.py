from datetime import datetime, timedelta, timezone

from pucaibot.common.errors import conflict
from pucaibot.services.database_gateway.store import Store
from pucaibot.services.puc_version.schedule import next_run, run_once
from pucaibot.services.puc_version.sweeper import RESTART_MESSAGE, release_stale, sweep

_CHINA = timezone(timedelta(hours=8))


def test_next_run_uses_shanghai_slots():
    assert next_run(datetime(2026, 10, 22, 7, 30, tzinfo=_CHINA)) == datetime(2026, 10, 22, 8, 0, tzinfo=_CHINA)
    assert next_run(datetime(2026, 10, 22, 8, 0, tzinfo=_CHINA)) == datetime(2026, 10, 22, 12, 0, tzinfo=_CHINA)
    assert next_run(datetime(2026, 10, 22, 16, 0, tzinfo=_CHINA)) == datetime(2026, 10, 23, 8, 0, tzinfo=_CHINA)
    assert next_run(datetime(2026, 10, 21, 23, 30, tzinfo=timezone.utc)) == datetime(2026, 10, 22, 8, 0, tzinfo=_CHINA)


def test_run_once_skips_when_scan_is_busy(monkeypatch):
    def busy(_user_id):
        raise conflict("正在刷新版本，请稍后")

    monkeypatch.setattr("pucaibot.services.puc_version.servicer.begin_full_scan", busy)
    run_once()


def test_restart_sweep_fails_only_running_scans():
    store = Store()
    store.scans["stuck"] = {
        "id": "stuck",
        "status": "running",
        "started_at": "2026-11-07T08:00:03+00:00",
        "finished_at": "",
        "message": "",
    }
    store.scans["done"] = {
        "id": "done",
        "status": "completed",
        "started_at": "2026-11-06T08:00:00+00:00",
        "finished_at": "2026-11-06T08:10:00+00:00",
        "message": "",
    }
    found = store.op_version_scans_fail_running(
        {"message": RESTART_MESSAGE, "finished_at": "2026-11-12T02:00:00+00:00"}
    )
    assert found["count"] == 1
    assert store.scans["stuck"]["status"] == "failed"
    assert "重启" in store.scans["stuck"]["message"]
    assert store.scans["done"]["status"] == "completed"


def test_sweep_uses_restart_message(monkeypatch):
    seen = {}

    def fail_running(message):
        seen["message"] = message
        return 1

    monkeypatch.setattr("pucaibot.services.puc_version.sweeper.repo.fail_running", fail_running)
    assert sweep() == 1
    assert "重启" in seen["message"]


def test_fresh_scan_is_not_closed(monkeypatch):
    def update_scan(*_args, **_kwargs):
        raise AssertionError("fresh scan must stay running")

    monkeypatch.setattr("pucaibot.services.puc_version.sweeper.repo.update_scan", update_scan)
    scan = {
        "id": "live",
        "status": "running",
        "started_at": datetime.now(timezone.utc).isoformat(),
    }
    assert release_stale(scan)["status"] == "running"


def test_stale_running_scan_allows_another_refresh(monkeypatch):
    state = {
        "stuck": {
            "id": "stuck",
            "status": "running",
            "started_at": "2026-11-07T08:00:03+00:00",
            "finished_at": "",
            "message": "",
        }
    }

    def get_scan(scan_id):
        if scan_id in (None, "", "latest"):
            return dict(state["stuck"])
        return dict(state[scan_id]) if scan_id in state else None

    def update_scan(scan_id, fields):
        row = state.setdefault(scan_id, {"id": scan_id})
        row.update(fields)
        return dict(row)

    def insert_scan(row):
        state[row["id"]] = dict(row)
        return row

    class _Now:
        def __init__(self, target, args, name, daemon):
            self._target = target
            self._args = args

        def start(self):
            self._target(*self._args)

    monkeypatch.setattr("pucaibot.services.puc_version.repo.get_scan", get_scan)
    monkeypatch.setattr("pucaibot.services.puc_version.repo.update_scan", update_scan)
    monkeypatch.setattr("pucaibot.services.puc_version.repo.insert_scan", insert_scan)
    monkeypatch.setattr("pucaibot.services.puc_version.repo.upsert_result", lambda row: row)
    monkeypatch.setattr("pucaibot.services.puc_version.servicer._servers", lambda: [{"ip": "10.1.1.1"}])
    monkeypatch.setattr("pucaibot.services.puc_version.servicer._ssh", lambda: {"username": "root"})
    monkeypatch.setattr(
        "pucaibot.services.puc_version.servicer.collect_server",
        lambda ip, _settings: {
            "ip": ip,
            "version": "V1",
            "product_type": "PUC",
            "puc_dir": "",
            "version_file": "",
            "status": "OK",
            "error": "",
        },
    )
    monkeypatch.setattr("pucaibot.services.puc_version.servicer._push", lambda *_args, **_kwargs: None)
    monkeypatch.setattr("pucaibot.services.puc_version.servicer.threading.Thread", _Now)

    from pucaibot.services.puc_version.servicer import begin_full_scan

    started = begin_full_scan("user")
    assert started["status"] == "running"
    assert started["scan_id"] != "stuck"
    assert state["stuck"]["status"] == "failed"
    assert "刷新" in state["stuck"]["message"]


def test_full_scan_queries_hosts_together(monkeypatch):
    import threading

    from pucaibot.services.puc_version import servicer

    gate = threading.Barrier(2)

    def fake(ip, _settings):
        gate.wait(timeout=3)
        return {
            "ip": ip,
            "version": "V1",
            "product_type": "PUC",
            "puc_dir": "",
            "version_file": "",
            "status": "OK",
            "error": "",
        }

    monkeypatch.setattr(servicer, "collect_server", fake)
    monkeypatch.setattr(servicer.repo, "upsert_result", lambda row: row)
    monkeypatch.setattr(servicer.repo, "get_scan", lambda scan_id: {"id": scan_id, "status": "running"})
    monkeypatch.setattr(servicer.repo, "update_scan", lambda scan_id, fields: {"id": scan_id, **fields})
    monkeypatch.setattr(servicer, "_push", lambda *_args, **_kwargs: None)
    servicer._scan_many("sid", ["10.0.0.1", "10.0.0.2"], {}, "user")
