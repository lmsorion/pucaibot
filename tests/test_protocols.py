"""协议速览服务单元测试。"""
from __future__ import annotations

from fastapi.testclient import TestClient
import pytest

from pucaibot.services.protocols import app as protocols_app
from pucaibot.services.protocols import repo, routes


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_file = tmp_path / "protocols.sqlite3"
    monkeypatch.setenv("PROTOCOLS_DB", str(db_file))
    monkeypatch.setenv("LEGACY_AIBOT_CONFIG", str(tmp_path / "missing-config.toml"))
    repo._SCHEMA_READY.clear()

    users = {
        "alice": {"id": "u-alice", "username": "alice", "display_name": "Alice", "role": "user"},
        "bob": {"id": "u-bob", "username": "bob", "display_name": "Bob", "role": "user"},
        "admin": {"id": "u-admin", "username": "admin", "display_name": "Admin", "role": "admin"},
    }

    async def fake_user(request):
        who = request.headers.get("x-test-user", "alice")
        return users[who]

    monkeypatch.setattr(routes, "_user", fake_user)
    return TestClient(protocols_app.app)


def test_upload_list_filter_preview_download_update_replace_delete(client: TestClient):
    html_v1 = "<!doctype html><html><head><title>MRPS HTTP 协议 v1</title></head><body><h1>MRPS</h1></body></html>".encode("utf-8")
    res = client.post(
        "/api/protocols",
        data={"service_name": "mrps", "description": "录音与短信接口"},
        files={"file": ("mrps_api.html", html_v1, "text/html")},
    )
    assert res.status_code == 201, res.text
    created = res.json()
    assert created["service_name"] == "mrps"
    assert created["title"] == "MRPS HTTP 协议 v1"
    assert created["description"] == "录音与短信接口"
    assert created["can_manage"] is True
    pid = created["id"]

    # 第二个服务，自定义标题 + GBK 编码 HTML
    gbk_html = "<html><body><h1>定位协议</h1></body></html>".encode("gb18030")
    res2 = client.post(
        "/api/protocols",
        data={"service_name": "3rdgps", "title": "山海经纬协议"},
        files={"file": ("gps.htm", gbk_html, "text/html")},
    )
    assert res2.status_code == 201, res2.text

    # 列表与服务分类统计
    listed = client.get("/api/protocols").json()
    assert len(listed["items"]) == 2
    assert listed["services"] == [{"name": "3rdgps", "count": 1}, {"name": "mrps", "count": 1}]

    # 按服务筛选
    filtered = client.get("/api/protocols", params={"service": "mrps"}).json()
    assert [item["id"] for item in filtered["items"]] == [pid]
    assert len(filtered["services"]) == 2

    # 按关键词搜索
    searched = client.get("/api/protocols", params={"q": "山海经纬"}).json()
    assert len(searched["items"]) == 1
    assert searched["items"][0]["service_name"] == "3rdgps"

    # 预览（含沙箱 CSP 与 UTF-8 解码）
    preview = client.get(f"/api/protocols/{pid}/preview")
    assert preview.status_code == 200
    assert "text/html" in preview.headers["content-type"]
    assert "sandbox" in preview.headers["content-security-policy"]
    assert "allow-same-origin" not in preview.headers["content-security-policy"]
    assert "<h1>MRPS</h1>" in preview.text

    gbk_preview = client.get(f"/api/protocols/{res2.json()['id']}/preview")
    assert gbk_preview.status_code == 200
    assert "定位协议" in gbk_preview.text

    # 下载原文件
    dl = client.get(f"/api/protocols/{pid}/download")
    assert dl.status_code == 200
    assert dl.content == html_v1
    assert "attachment" in dl.headers["content-disposition"]

    # 其他普通用户不可修改/删除
    assert client.patch(
        f"/api/protocols/{pid}",
        headers={"x-test-user": "bob"},
        json={"title": "篡改"},
    ).status_code == 403
    assert client.delete(f"/api/protocols/{pid}", headers={"x-test-user": "bob"}).status_code == 403

    # 本人可修改分类和标题
    patched = client.patch(
        f"/api/protocols/{pid}",
        json={"service_name": "mrps-v2", "title": "MRPS 协议 v2", "description": "已更新"},
    )
    assert patched.status_code == 200
    assert patched.json()["service_name"] == "mrps-v2"
    assert patched.json()["title"] == "MRPS 协议 v2"

    # 重传覆盖
    html_v2 = b"<html><body><h1>MRPS V2</h1></body></html>"
    replaced = client.put(
        f"/api/protocols/{pid}/file",
        files={"file": ("mrps_v2.html", html_v2, "text/html")},
    )
    assert replaced.status_code == 200
    assert replaced.json()["filename"] == "mrps_v2.html"
    assert "MRPS V2" in client.get(f"/api/protocols/{pid}/preview").text

    # 管理员可删除
    assert client.delete(f"/api/protocols/{pid}", headers={"x-test-user": "admin"}).status_code == 204
    assert client.get(f"/api/protocols/{pid}/preview").status_code == 404


def test_reject_invalid_uploads(client: TestClient):
    # 缺少所属服务
    res = client.post(
        "/api/protocols",
        files={"file": ("a.html", b"<h1>a</h1>", "text/html")},
    )
    assert res.status_code == 400

    # 非 HTML 扩展名
    res = client.post(
        "/api/protocols",
        data={"service_name": "mrps"},
        files={"file": ("a.txt", b"hello", "text/plain")},
    )
    assert res.status_code == 400

    # 二进制空字节
    res = client.post(
        "/api/protocols",
        data={"service_name": "mrps"},
        files={"file": ("bad.html", b"\x00\x01\x02", "text/html")},
    )
    assert res.status_code == 400
