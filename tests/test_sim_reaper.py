from pucaibot.services.sim_control.reaper import classify


def test_idle_session_is_stopped_and_fresh_one_stays():
    rows = [
        {"id": "old", "status": "running", "heartbeat_at": 1000},
        {"id": "live", "status": "running", "heartbeat_at": 1500},
        {"id": "blank", "status": "running"},
        {"id": "done", "status": "stopped", "heartbeat_at": 1},
    ]
    stop, stamp = classify(rows, now=1600, idle_seconds=600)
    assert stop == ["old"]
    assert stamp == ["blank"]
