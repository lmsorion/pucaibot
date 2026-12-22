from pucaibot.services.onsite.files import _operator_label
from pucaibot.services.onsite.live import _pick_note, merge_image_note, missing_note_parts


def test_pick_note_uses_database_then_sidecar():
    ftp = {"a.zip": {"项目": "旁路"}}
    pg = {"b.zip": {"项目": "库"}}
    assert _pick_note("b.zip", ftp, pg)["项目"] == "库"
    assert _pick_note("a.zip", ftp, pg)["项目"] == "旁路"
    assert _pick_note("c.zip", ftp, pg) == {}
    assert _pick_note("a.zip", ftp, None)["项目"] == "旁路"


def test_merge_image_note_keeps_operator_and_applies_form():
    existing = {
        "项目": "54所",
        "现场版本": "4.1.02.320.P04",
        "描述": "测试222",
        "补充": "保留",
        "guid": "00wvi5f36p00g000tq2r",
        "操作人": "210744436 连茂森",
        "标签": {"服务": ["3rddata"], "业务": ["版本升级"], "操作人": ["210744436 连茂森"]},
    }
    incoming = {
        "操作时间": "2026-10-21 21:44:00",
        "项目": "54所、宝鸡",
        "现场版本": "4.1.02.320.P19",
        "描述": "测试333555",
        "标签": {"服务": ["3rddata"], "业务": ["版本升级"], "问题": ["版本安装"], "需求": ["需求"]},
        "guid": "00wvi5f36p00g000tq2r",
    }
    note = merge_image_note(existing, incoming)
    assert note["描述"] == "测试333555"
    assert note["项目"] == "54所、宝鸡"
    assert note["补充"] == "保留"
    assert note["标签"]["操作人"] == ["210744436 连茂森"]
    assert note["操作人"] == "210744436 连茂森"
    assert missing_note_parts(note) == []
    assert missing_note_parts({"项目": "甲"}) == ["现场版本", "服务", "业务"]


def test_operator_label_keeps_staff_id_and_chinese_name():
    assert _operator_label({"username": "210744436", "display_name": "连茂森"}) == "210744436 连茂森"
    assert _operator_label({"username": "orion", "display_name": "连茂森"}) == "连茂森"
