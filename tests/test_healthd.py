import os

from pucaibot.common import healthd


def test_probe_ok_while_business_process_lives(monkeypatch):
    monkeypatch.setenv("HEALTH_PARENT", str(os.getpid()))
    assert healthd.probe_status() == 200


def test_probe_fails_after_business_process_exits(monkeypatch):
    monkeypatch.setenv("HEALTH_PARENT", "99999999")
    assert healthd.probe_status() == 503
