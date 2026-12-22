def _login(client):
    response = client.post("/api/auth/login", json={"username": "orion", "password": "orion"})
    assert response.status_code == 200
    return response


def _upload(client, name: str, blob: bytes) -> str:
    guid = "upload-" + name
    prepared = client.post(
        "/api/onsite/images/upload-tickets",
        json={
            "guid": guid,
            "filename": name,
            "project": "甲",
            "site_version": "1.0",
            "description": "说明",
            "tags": {"服务": ["核心"], "业务": ["调度"]},
            "replace": True,
        },
    )
    assert prepared.status_code == 200, prepared.text
    sent = client.put(
        "/frs/uploads",
        content=blob,
        headers={"X-Pucaibot-Guid": guid},
    )
    assert sent.status_code == 200, sent.text
    assert sent.json()["status"] == "done"
    return guid


def test_image_upload_and_download_go_through_frs(client):
    _login(client)
    blob = b"zip-bytes"
    _upload(client, "demo.zip", blob)
    listed = client.get("/api/onsite/images")
    assert listed.status_code == 200
    names = [row.get("filename") for row in listed.json().get("images") or listed.json().get("items") or []]
    assert "demo.zip" in names

    guid = "download-demo"
    ticket = client.post("/api/onsite/images/download-tickets", json={"guid": guid, "name": "demo.zip"})
    assert ticket.status_code == 200, ticket.text
    file_id = ticket.json()["file_id"]
    denied = client.get(f"/frs/files/{file_id}", headers={"X-Pucaibot-Guid": "other-guid"})
    assert denied.status_code == 404
    full = client.get(f"/frs/files/{file_id}", headers={"X-Pucaibot-Guid": guid})
    assert full.status_code == 200
    assert full.content == blob
    assert full.headers["content-length"] == str(len(blob))
    part = client.get(
        f"/frs/files/{file_id}",
        headers={"X-Pucaibot-Guid": guid, "Range": "bytes=0-2"},
    )
    assert part.status_code == 206
    assert part.content == blob[:3]
    assert part.headers["content-range"] == f"bytes 0-2/{len(blob)}"


def test_patch_image_note(client):
    _login(client)
    _upload(client, "edit-me.zip", b"edit")
    saved = client.patch(
        "/api/onsite/images",
        params={"name": "edit-me.zip"},
        json={
            "操作时间": "2026-10-21 21:44:00",
            "项目": "54所",
            "现场版本": "4.1.02.320.P19",
            "描述": "测试333555",
            "标签": {"服务": ["3rddata"], "业务": ["版本升级"], "操作人": ["别人"]},
            "guid": "00wvi5f36p00g000tq2r",
        },
    )
    assert saved.status_code == 200, saved.text
    note = saved.json()["image"]["note"]
    assert note["描述"] == "测试333555"
    assert note["项目"] == "54所"
    assert note["标签"]["操作人"] != ["别人"]
    listed = client.get("/api/onsite/images")
    row = next(item for item in listed.json()["images"] if item["filename"] == "edit-me.zip")
    assert row["note"]["描述"] == "测试333555"
    missing = client.patch("/api/onsite/images", params={"name": "nope.zip"}, json={"描述": "x"})
    assert missing.status_code == 404


def test_replace_keeps_note_and_updates_bytes(client):
    _login(client)
    _upload(client, "swap.zip", b"old-bytes")
    saved = client.patch(
        "/api/onsite/images",
        params={"name": "swap.zip"},
        json={
            "项目": "54所",
            "现场版本": "4.1",
            "描述": "原来的说明",
            "标签": {"服务": ["核心"], "业务": ["调度"]},
            "guid": "00swapguid0000000001",
        },
    )
    assert saved.status_code == 200, saved.text
    _upload(client, "swap.zip", b"new-bytes")
    listed = client.get("/api/onsite/images")
    row = next(item for item in listed.json()["images"] if item["filename"] == "swap.zip")
    assert row["note"]["描述"] == "原来的说明"
    guid = "download-swap"
    ticket = client.post("/api/onsite/images/download-tickets", json={"guid": guid, "name": "swap.zip"})
    assert ticket.status_code == 200, ticket.text
    full = client.get(f"/frs/files/{ticket.json()['file_id']}", headers={"X-Pucaibot-Guid": guid})
    assert full.status_code == 200
    assert full.content == b"new-bytes"


def test_replace_renames_when_filename_differs(client):
    _login(client)
    _upload(client, "old-name.zip", b"old-bytes")
    _upload(client, "taken.zip", b"taken")
    saved = client.patch(
        "/api/onsite/images",
        params={"name": "old-name.zip"},
        json={
            "项目": "54所",
            "现场版本": "4.1",
            "描述": "原来的说明",
            "标签": {"服务": ["核心"], "业务": ["调度"]},
            "guid": "00renameguid00000001",
        },
    )
    assert saved.status_code == 200, saved.text
    clash = client.post(
        "/api/onsite/images/upload-tickets",
        json={
            "guid": "rename-clash",
            "filename": "taken.zip",
            "replace": True,
            "replace_name": "old-name.zip",
        },
    )
    assert clash.status_code == 409, clash.text
    prepared = client.post(
        "/api/onsite/images/upload-tickets",
        json={
            "guid": "rename-ok",
            "filename": "new-name.zip",
            "replace": True,
            "replace_name": "old-name.zip",
            "project": "甲",
            "site_version": "1.0",
            "tags": {"服务": ["核心"], "业务": ["调度"]},
        },
    )
    assert prepared.status_code == 200, prepared.text
    sent = client.put("/frs/uploads", content=b"renamed-bytes", headers={"X-Pucaibot-Guid": "rename-ok"})
    assert sent.status_code == 200, sent.text
    listed = client.get("/api/onsite/images")
    names = [row.get("filename") for row in listed.json().get("images") or []]
    assert "new-name.zip" in names
    assert "old-name.zip" not in names
    assert "taken.zip" in names
    row = next(item for item in listed.json()["images"] if item["filename"] == "new-name.zip")
    assert row["note"]["描述"] == "原来的说明"
    guid = "download-renamed"
    ticket = client.post("/api/onsite/images/download-tickets", json={"guid": guid, "name": "new-name.zip"})
    assert ticket.status_code == 200, ticket.text
    full = client.get(f"/frs/files/{ticket.json()['file_id']}", headers={"X-Pucaibot-Guid": guid})
    assert full.content == b"renamed-bytes"
    gone = client.post("/api/onsite/images/download-tickets", json={"guid": "download-old", "name": "old-name.zip"})
    assert gone.status_code == 404


def test_delete_one_and_batch(client):
    _login(client)
    _upload(client, "keep.zip", b"keep")
    _upload(client, "gone.zip", b"gone")
    _upload(client, "also.zip", b"also")
    one = client.delete("/api/onsite/images", params={"name": "gone.zip"})
    assert one.status_code == 200, one.text
    assert one.json()["ok"] is True
    missing = client.delete("/api/onsite/images", params={"name": "gone.zip"})
    assert missing.status_code == 404
    batch = client.post("/api/onsite/images/delete-batch", json={"names": ["also.zip", "keep.zip", "nope.zip"]})
    assert batch.status_code == 200, batch.text
    body = batch.json()
    assert body["count"] == 2
    assert set(body["deleted"]) == {"also.zip", "keep.zip"}
    assert body["missing"] == ["nope.zip"]
    listed = client.get("/api/onsite/images")
    names = [row.get("filename") for row in listed.json().get("images") or listed.json().get("items") or []]
    assert "gone.zip" not in names
    assert "also.zip" not in names
    assert "keep.zip" not in names


def test_pack_and_export_return_frs_file(client):
    _login(client)
    _upload(client, "pack-me.zip", b"packed-source")
    started = client.post("/api/onsite/images/pack-jobs", json={"guid": "pack-guid", "names": ["pack-me.zip"]})
    assert started.status_code == 200, started.text
    job_id = started.json()["job_id"]
    info = {}
    for _ in range(50):
        info = client.get(f"/api/onsite/images/pack-jobs/{job_id}").json()
        if info.get("status") in {"done", "error"}:
            break
    assert info.get("status") == "done", info
    packed = client.get(
        f"/frs/files/{info['file_id']}",
        headers={"X-Pucaibot-Guid": info["guid"]},
    )
    assert packed.status_code == 200
    assert packed.content[:2] == b"PK"
    by_path = client.get(f"/frs/files/{info['file_id']}/{info['guid']}")
    assert by_path.status_code == 200
    assert by_path.content == packed.content
    assert by_path.headers["content-length"] == str(len(packed.content))
    via_job = client.get(f"/api/onsite/images/pack-jobs/{job_id}/onsite-images.zip")
    assert via_job.status_code == 200
    assert via_job.content[:2] == b"PK"
    assert via_job.headers["content-length"] == str(len(via_job.content))

    exported = client.post("/api/onsite/images/export-tickets", json={"guid": "export-guid"})
    assert exported.status_code == 200, exported.text
    body = exported.json()
    sheet = client.get(
        f"/frs/files/{body['file_id']}",
        headers={"X-Pucaibot-Guid": body["guid"]},
    )
    assert sheet.status_code == 200
    assert sheet.content[:2] == b"PK"
