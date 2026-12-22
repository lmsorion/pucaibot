from pucaibot.services.onsite import live
from pucaibot.services.onsite.live import page_items


def test_page_groups_same_guid_and_counts_files():
    items = [
        {"filename": "a.pg", "note": {"guid": "same", "描述": "一条", "操作时间": "2026-10-16 17:05:00", "项目": "XW"}},
        {"filename": "b.pg", "note": {"guid": "same", "描述": "一条", "操作时间": "2026-10-16 17:05:00", "项目": "XW"}},
        {"filename": "c.zip", "note": {"guid": "other", "描述": "另一条", "操作时间": "2026-10-15 09:00:00"}},
    ]
    data = page_items(items, {"page": "1", "page_size": "10"})
    assert data["total"] == 2
    assert data["total_files"] == 3
    assert [row["filename"] for row in data["images"]][:2] == ["a.pg", "b.pg"]
    assert data["images"][0]["list_group"] == data["images"][1]["list_group"]
    assert data["options"]["项目"] == ["XW"]


def test_same_description_stays_split_when_project_differs():
    items = [
        {"filename": "a.zip", "note": {"描述": "同一句", "项目": "甲", "操作时间": "2026-10-01"}},
        {"filename": "b.zip", "note": {"描述": "同一句", "项目": "乙", "操作时间": "2026-10-01"}},
    ]
    data = page_items(items, {"page": "1", "page_size": "10"})
    assert data["total"] == 2


def test_version_chips_match_either_value():
    items = [
        {"filename": "xw.pg", "note": {"现场版本": "4.2.90.022.arm64.pg、4.2.90.023.arm.pg", "操作时间": "2026-10-16 17:05:00", "描述": "XW"}},
        {"filename": "other.zip", "note": {"现场版本": "1.0", "操作时间": "2026-10-16 17:05:00"}},
    ]
    query = {
        "site_version": '["4.2.90.023.arm.pg", "4.2.90.022.arm64.pg"]',
        "date_from": "2026/10/01",
        "date_to": "2026/10/21",
        "page": "1",
        "page_size": "10",
    }
    data = page_items(items, query)
    assert [row["filename"] for row in data["images"]] == ["xw.pg"]


def test_joined_version_is_one_value():
    items = [
        {"filename": "both.zip", "note": {"现场版本": "4.3.00.010、4.3.00.010.arm"}},
        {"filename": "arm.zip", "note": {"现场版本": "4.3.00.010.arm"}},
        {"filename": "plain.zip", "note": {"现场版本": "4.3.00.010"}},
    ]
    exact = page_items(items, {"site_version": '["4.3.00.010、4.3.00.010.arm"]', "page": "1", "page_size": "10"})
    assert [row["filename"] for row in exact["images"]] == ["both.zip"]
    arm = page_items(items, {"site_version": '["4.3.00.010.arm"]', "page": "1", "page_size": "10"})
    assert {row["filename"] for row in arm["images"]} == {"both.zip", "arm.zip"}
    assert "4.3.00.010、4.3.00.010.arm" not in exact["options"]["现场版本"]
    assert "4.3.00.010.arm" in exact["options"]["现场版本"]


def test_delete_images_removes_file_and_note(monkeypatch):
    removed = []
    dropped = []
    monkeypatch.setattr(live, "load_items", lambda: [{"filename": "人脸比对.zip", "note": {}}])
    monkeypatch.setattr(live, "_ftp_dir", lambda: "base/onsite-images")
    monkeypatch.setattr(live, "invalidate", lambda: None)
    monkeypatch.setattr(live, "drop_note", lambda name: dropped.append(name))

    def remember(key):
        removed.append(key)

    monkeypatch.setattr("pucaibot.services.frs.ftp.remove", remember)
    data = live.delete_images(["人脸比对.zip", "missing.zip", "人脸比对.zip"])
    assert data["deleted"] == ["人脸比对.zip"]
    assert data["missing"] == ["missing.zip"]
    assert data["count"] == 1
    assert removed == [
        "base/onsite-images/人脸比对.zip",
        "base/onsite-images/人脸比对.zip.note.json",
    ]
    assert dropped == ["人脸比对.zip"]


def test_page_filters_by_description():
    items = [
        {"filename": "a.pg", "note": {"描述": "海康手册", "操作时间": "2026-01-01"}},
        {"filename": "b.pg", "note": {"描述": "其他", "操作时间": "2026-01-02"}},
    ]
    data = page_items(items, {"q": "海康", "page": "1", "page_size": "10"})
    assert [row["filename"] for row in data["images"]] == ["a.pg"]
    assert data["total"] == 1
