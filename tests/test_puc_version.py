import time


def _login(client):
    response = client.post("/api/auth/login", json={"username": "orion", "password": "orion"})
    assert response.status_code == 200
    return response


def test_add_server_and_refresh_show_version(client, monkeypatch):
    calls = []

    def fake(ip, settings):
        calls.append(ip)
        return {
            "ip": ip,
            "version": "V9.9",
            "product_type": "PUC",
            "puc_dir": "/home/dp/packages/PUC-1",
            "version_file": "/home/dp/packages/PUC-1/Version.json",
            "status": "OK",
            "error": "",
        }

    monkeypatch.setattr("pucaibot.services.puc_version.servicer.collect_server", fake)
    monkeypatch.setattr("pucaibot.services.puc_version.servicer._push", lambda *_args, **_kwargs: None)
    _login(client)
    empty = client.post("/api/puc-version/scan")
    assert empty.status_code == 400
    bad = client.post("/api/puc-version/servers", json={"ip": "not-an-ip"})
    assert bad.status_code == 400
    added = client.post(
        "/api/puc-version/servers",
        json={"ip": "10.8.8.8", "description": "实验室", "owner": "甲"},
    )
    assert added.status_code == 200, added.text
    assert added.json()["created"] is True
    assert added.json()["scanning"] is True
    state_body = {}
    row = None
    for _ in range(40):
        state = client.get("/api/puc-version/scan")
        assert state.status_code == 200
        state_body = state.json()
        row = next((item for item in state_body.get("results") or [] if item["ip"] == "10.8.8.8"), None)
        if row and row.get("version") == "V9.9":
            break
        time.sleep(0.05)
    assert row is not None, state_body
    assert row["version"] == "V9.9"
    assert row["description"] == "实验室"
    assert row["status"] == "OK"
    again = client.post("/api/puc-version/servers", json={"ip": "10.8.8.8", "description": "改说明"})
    assert again.status_code == 200
    assert again.json()["created"] is False
    assert calls == ["10.8.8.8"]
    started = client.post("/api/puc-version/scan")
    assert started.status_code == 200, started.text
    body = {}
    for _ in range(40):
        body = client.get("/api/puc-version/scan").json()
        if not body.get("running"):
            break
        time.sleep(0.05)
    assert body.get("running") is False
    refreshed = next(item for item in body["results"] if item["ip"] == "10.8.8.8")
    assert refreshed["version"] == "V9.9"
    assert refreshed["description"] == "改说明"
    assert calls == ["10.8.8.8", "10.8.8.8"]


def test_wire_series_reads_top_and_iostat_samples():
    from pucaibot.services.puc_version.ssh_scan import _SERIES_LIB

    ns = {}
    exec(_SERIES_LIB, ns)
    top = ns["TopReader"]()
    sample = "\n".join(
        [
            "2026-10-30 00:26:16",
            "top - 00:26:16 up 21 days,  15:16,  0 users,  load average: 2.73, 3.64, 4.37",
            "Tasks: 1080 total,   2 running, 1078 sleeping,   0 stopped,   0 zombie",
            "%Cpu(s): 13.8 us, 10.7 sy,  0.0 ni, 72.3 id,  0.0 wa,  2.6 hi,  0.5 si,  0.0 st",
            "MiB Mem :  31804.8 total,   1436.6 free,  16673.5 used,  19031.1 buff/cache",
            "MiB Swap:      0.0 total,      0.0 free,      0.0 used.  15131.2 avail Mem",
            "    PID USER      PR  NI    VIRT    RES    SHR S  %CPU  %MEM     TIME+ COMMAND",
            "2607243 root      20   0   21940  19740   6224 R  85.7   0.1   0:00.51 /usr/bin/python3 -s /usr/sbin/iotop",
        ]
    )
    for index, line in enumerate(sample.splitlines(), 1):
        top.feed(index, line)
    top.finish()
    assert top.points[0]["us"] == 13.8
    assert top.points[0]["wa"] == 0.0
    assert top.points[0]["load"] == 2.73
    assert top.points[0]["used"] == 16673.5
    assert top.points[0]["avail"] == 15131.2
    assert top.points[0]["hot"] == "python3"
    assert top.points[0]["hotcpu"] == 85.7
    assert top.points[0]["line"] == 1

    disk = ns["DiskReader"]()
    iostat = "\n".join(
        [
            "2026-10-29 17:33:21",
            "avg-cpu:  %user   %nice %system %iowait  %steal   %idle",
            "          12.19    0.00   12.82    0.03    0.00   74.97",
            "",
            "Device            r/s     rkB/s   rrqm/s  %rrqm r_await rareq-sz     w/s     wkB/s   wrqm/s  %wrqm w_await wareq-sz     d/s     dkB/s   drqm/s  %drqm d_await dareq-sz     f/s f_await  aqu-sz  %util",
            "dm-0             1.81    240.19     0.00   0.00   27.95   132.62   82.31   1048.31     0.00   0.00    0.37    12.74    0.00      0.00     0.00   0.00    0.00     0.00    0.00    0.00    0.08   1.90",
            "sda              1.74    240.23     0.25  12.61   25.17   137.85   38.60   1048.31    44.19  53.37    1.07    27.15    0.00      0.00     0.00   0.00    0.00     0.00    0.00    0.00    0.09   0.60",
            "",
            "avg-cpu:  %user   %nice %system %iowait  %steal   %idle",
            "           7.84    0.00    8.73    0.00    0.00   83.43",
            "",
            "Device            r/s     rkB/s   rrqm/s  %rrqm r_await rareq-sz     w/s     wkB/s   wrqm/s  %wrqm w_await wareq-sz     d/s     dkB/s   drqm/s  %drqm d_await dareq-sz     f/s f_await  aqu-sz  %util",
            "dm-0             0.00      0.00     0.00   0.00    0.00     0.00   20.00    220.00     0.00   0.00    0.05    11.00    0.00      0.00     0.00   0.00    0.00     0.00    0.00    0.00    0.00   0.10",
            "sda              0.00      0.00     0.00   0.00    0.00     0.00   18.00    220.00     2.00  10.00    0.17    12.22    0.00      0.00     0.00   0.00    0.00     0.00    0.00    0.00    0.00   0.10",
            "",
        ]
    )
    for index, line in enumerate(iostat.splitlines(), 1):
        disk.feed(index, line)
    disk.finish()
    assert len(disk.points) == 1
    assert disk.points[0]["util"] == 0.1
    assert disk.points[0]["dev"] == "sda"
    assert disk.points[0]["await"] == 0.17
    assert disk.points[0]["t"] == "2026-10-29 17:33:22"
