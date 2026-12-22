import sqlite3
from contextlib import closing

from pucaibot.services.manuals import repo


def test_catalog_queries_warm_schema_once_and_keeps_search_shape(monkeypatch, tmp_path):
    monkeypatch.setenv("LEGACY_AIBOT_CONFIG", str(tmp_path / "absent.toml"))
    monkeypatch.setenv("MANUALS_DB", str(tmp_path / "manuals.sqlite3"))
    monkeypatch.setattr(repo, "_store_files", lambda manual_id, files, _user_id: {
        path: (media, len(data), repo._ftp_key(manual_id, path)) for path, (media, data) in files.items()
    })
    version = repo.create_version("Release")
    unused = repo.create_version("Unused")
    content = b"<p>Search term</p>"
    manual = repo.create_manual(
        title="install.html", filename="install.html", content_type="text/html",
        original=content, preview_entry="install.html",
        assets={"install.html": ("text/html", content)}, version_ids=[version["id"]],
        search_text="Search term",
    )
    expected = {
        "manuals": repo.list_manuals(q="SEARCH TERM"),
        "versions": [row for row in repo.list_versions() if row["id"] != unused["id"]],
        "pagination": {"page": 1, "pages": 1, "total": 1},
    }
    statements = []
    connections = []
    original_connect = repo.sqlite3.connect

    def connect(*args, **kwargs):
        connection = original_connect(*args, **kwargs)
        connection.set_trace_callback(statements.append)
        connections.append(args[0])
        return connection

    monkeypatch.setattr(repo.sqlite3, "connect", connect)
    result = repo.list_catalog(q="SEARCH TERM")
    assert result == expected
    assert result["manuals"] == [manual]
    assert result["manuals"][0]["preview_has_text"] is True
    assert [(row["name"], row["manual_count"]) for row in result["versions"]] == [("Release", 1)]
    assert len(connections) == 1
    assert [statement.split(maxsplit=1)[0] for statement in statements] == [
        "PRAGMA", "BEGIN", "SELECT", "SELECT", "COMMIT",
    ]


def test_catalog_first_use_migrates_legacy_preview_columns(monkeypatch, tmp_path):
    monkeypatch.setenv("LEGACY_AIBOT_CONFIG", str(tmp_path / "absent.toml"))
    path = tmp_path / "legacy.sqlite3"
    monkeypatch.setenv("MANUALS_DB", str(path))
    with closing(sqlite3.connect(path)) as connection:
        connection.execute(
            """CREATE TABLE configuration_manual_files (
                manual_id TEXT NOT NULL, path TEXT NOT NULL, content_type TEXT NOT NULL,
                content BLOB NOT NULL, PRIMARY KEY (manual_id, path)
            )"""
        )
        connection.execute(
            "INSERT INTO configuration_manual_files VALUES (?, ?, ?, ?)",
            ("legacy", "index.html", "text/html", b"<p>Hello</p>"),
        )
        connection.commit()

    assert repo.list_catalog() == {"manuals": [], "versions": [], "pagination": {"page": 1, "pages": 1, "total": 0}}
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute("SELECT ftp_key, size, content FROM configuration_manual_files").fetchone() == (
            "", 0, b"<p>Hello</p>",
        )
