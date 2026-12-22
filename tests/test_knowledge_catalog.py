import pytest

from pucaibot.common.live_pg import LiveError
from pucaibot.services.knowledge.live import _as_list, _catalog_view, _group_tags, tag_ids_of, tool_ids_of


def test_catalog_view_keeps_tool_aliases():
    row = _catalog_view(
        {
            "id": "abc12345",
            "filename": "wireshark.zip",
            "kind": "tool_package",
            "format": "zip",
            "status": "ready",
            "purpose_prompt": "抓包",
            "aliases": ["抓包工具", "Wireshark"],
            "ftp_dir": "tools/wireshark__abc12345",
            "uploaded_by_id": "u1",
            "uploaded_by_username": "orion",
            "uploaded_at": "2026-10-22T08:00:00+00:00",
            "audited": "false",
            "chunk_count": 1,
        },
        {"id": "u1", "role": "user"},
    )
    assert row["storage"] == "ftp"
    assert row["aliases"] == ["抓包工具", "Wireshark"]
    assert row["can_download"] is True
    assert row["can_delete"] is True
    assert _as_list('["a"]') == ["a"]
    assert row["uploaded_by"]["username"] == "orion"


def test_group_tags_keeps_doc_order():
    grouped = _group_tags(
        ["a", "b"],
        [{"doc_id": "b", "id": 2, "name": "运维手册"}, {"doc_id": "a", "id": 1, "name": "网关配置"}],
    )
    assert grouped["a"] == [{"id": 1, "name": "网关配置"}]
    assert grouped["b"] == [{"id": 2, "name": "运维手册"}]
    assert _catalog_view({"id": "a", "filename": "a.md"}, {}, grouped["a"])["tags"][0]["name"] == "网关配置"


def test_tag_and_tool_ids_reject_bad_values():
    assert tag_ids_of([1, "2", 1]) == [1, 2]
    assert tool_ids_of(["gps_sim", "gps_sim", "cctcq.v1"]) == ["gps_sim", "cctcq.v1"]
    with pytest.raises(LiveError):
        tag_ids_of("1")
    with pytest.raises(LiveError):
        tool_ids_of(["带空格的 id"])
