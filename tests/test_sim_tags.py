import pytest

from pucaibot.services.sim_control.tags import LegacyKnowledgeError, assemble, normalize_name


def test_tag_catalog_keeps_library_order():
    found = assemble(
        [{"id": 2, "name": "GPS"}, {"id": 1, "name": "定位"}],
        [{"tool_id": "shjw_gps", "tag_id": 1}, {"tool_id": "shjw_gps", "tag_id": 2}],
    )
    assert [item["name"] for item in found["tags"]] == ["GPS", "定位"]
    assert found["by_tool"]["shjw_gps"] == ["GPS", "定位"]
    assert found["tags"][1]["tool_ids"] == ["shjw_gps"]


def test_tag_name():
    assert normalize_name("  定位  ") == "定位"
    with pytest.raises(LegacyKnowledgeError):
        normalize_name("")


def test_catalog_only_reads_tags_and_never_auto_populates(monkeypatch):
    from pucaibot.services.sim_control import tags
    statements = []
    class Cursor:
        def __enter__(self): return self
        def __exit__(self, *_args): pass
        def execute(self, sql): statements.append(sql)
        def fetchall(self): return []
    class Connection:
        def __enter__(self): return self
        def __exit__(self, *_args): pass
        def cursor(self): return Cursor()
        def commit(self): pass
    monkeypatch.setattr(tags, '_connect', Connection)
    assert tags.catalog() == {'tags': [], 'by_tool': {}}
    assert len([sql for sql in statements if sql.lstrip().startswith('SELECT')]) == 2
    assert all('INSERT' not in sql and 'UPDATE' not in sql and 'sim_tag_state' not in sql for sql in statements)
