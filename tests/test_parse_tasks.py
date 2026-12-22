"""author:AI_orion 拖入后先解析，失败可以继续或删除。"""
import threading

from pucaibot.services.has import parse_tasks


def _wait(user_id, task_id, status):
    found = None
    for _ in range(50):
        current = parse_tasks.get_task(user_id, task_id)
        if current and current["status"] == status:
            found = current
            break
        threading.Event().wait(0.02)
    return found


def test_drop_returns_before_parse_finishes(monkeypatch):
    started = threading.Event()
    release = threading.Event()

    def slow(session_id, filename, task_id):
        started.set()
        assert release.wait(2)
        return {"sample": "正文", "text": "正文全文", "truncated": False, "source_chars": 4, "used_chars": 2}

    monkeypatch.setattr(parse_tasks, "_parse_remote", slow)
    row = parse_tasks.start_parse({"id": "u1"}, "手册.pdf", b"pdf")
    assert row["filename"] == "手册.pdf"
    assert row["step"] == "parse"
    assert started.wait(2)
    release.set()
    done = _wait("u1", row["id"], "waiting")
    assert done is not None
    assert done["steps"]["parse"] == "done"
    assert done["steps"]["purpose"] == "pending"
    assert parse_tasks.get_task("u2", row["id"]) is None


def test_failed_parse_can_continue_and_delete(monkeypatch):
    def boom(session_id, filename, task_id):
        raise RuntimeError("连接被重置")

    monkeypatch.setattr(parse_tasks, "_parse_remote", boom)
    row = parse_tasks.start_parse({"id": "u2"}, "扫描.pdf", b"pdf")
    failed = _wait("u2", row["id"], "failed")
    assert failed is not None
    assert failed["failed_step"] == "parse"
    assert "连接被重置" in failed["message"]

    def ok(session_id, filename, task_id):
        return {"sample": "网关", "text": "网关", "truncated": False, "source_chars": 2, "used_chars": 2}

    monkeypatch.setattr(parse_tasks, "_parse_remote", ok)
    parse_tasks.continue_task({"id": "u2"}, row["id"], "")
    done = _wait("u2", row["id"], "waiting")
    assert done is not None
    assert done["steps"]["parse"] == "done"
    assert parse_tasks.delete_task("u2", row["id"]) is True
    assert parse_tasks.get_task("u2", row["id"]) is None


def test_tags_wait_until_parse_finishes(monkeypatch):
    monkeypatch.setattr(
        parse_tasks,
        "_parse_remote",
        lambda *args: {"sample": "正文", "text": "正文", "truncated": False, "source_chars": 2, "used_chars": 2},
    )
    row = parse_tasks.start_parse({"id": "u3"}, "a.md", b"md")
    done = _wait("u3", row["id"], "waiting")
    assert done is not None
    saved = parse_tasks.save_tags("u3", row["id"], ["1", "1", "2"])
    assert saved["steps"]["tags"] == "done"
    assert saved["tag_ids"] == ["1", "2"]


def test_oversized_parsed_text_stays_out_of_the_upload_message():
    assert parse_tasks._ingest_text("短正文") == "短正文"
    assert parse_tasks._ingest_text("x" * 400001) == ""


def test_failed_ingest_can_return_to_tags(monkeypatch):
    monkeypatch.setattr(
        parse_tasks,
        "_parse_remote",
        lambda *args: {"sample": "正文", "text": "正文", "truncated": False, "source_chars": 2, "used_chars": 2},
    )
    row = parse_tasks.start_parse({"id": "u4"}, "标准.doc", b"doc")
    done = _wait("u4", row["id"], "waiting")
    assert done is not None
    parse_tasks._fail(row["id"], "ingest", "报文过大")
    saved = parse_tasks.save_tags("u4", row["id"], ["9"])
    assert saved["status"] == "waiting"
    assert saved["steps"]["tags"] == "done"
    assert saved["steps"]["ingest"] == "pending"
    assert saved["failed_step"] == ""


def test_finished_task_drops_parse_cache_once(monkeypatch):
    dropped = []
    monkeypatch.setattr("pucaibot.common.parse_cache.drop_doc", lambda task_id: dropped.append(task_id))
    task_id = "done1234"
    parse_tasks._save({
        "id": task_id,
        "user_id": "u9",
        "filename": "标准.doc",
        "status": "done",
        "created_at": parse_tasks._now(),
        "steps": {"parse": "done", "purpose": "done", "tags": "done", "ingest": "done"},
    })
    parse_tasks._remember("u9", task_id)
    listed = parse_tasks.list_tasks("u9")
    assert dropped == [task_id]
    assert listed[0]["status"] == "done"
    assert parse_tasks._load(task_id)["cache_released"] is True
    parse_tasks.list_tasks("u9")
    assert dropped == [task_id]


def test_restart_continues_a_running_parse(monkeypatch):
    seen = []

    def parse(session_id, filename, task_id):
        seen.append(task_id)
        return {"sample": "正文", "text": "正文", "truncated": False, "source_chars": 2, "used_chars": 2}

    monkeypatch.setattr(parse_tasks, "_parse_remote", parse)
    task_id = "resume1234"
    parse_tasks._save({
        "id": task_id,
        "user_id": "u8",
        "filename": "标准.pdf",
        "status": "running",
        "step": "parse",
        "steps": {"parse": "running", "purpose": "pending", "tags": "pending", "ingest": "pending"},
        "session_id": "sess-resume",
        "created_at": parse_tasks._now(),
    })
    assert parse_tasks.resume_interrupted() == 1
    done = _wait("u8", task_id, "waiting")
    assert done is not None
    assert done["steps"]["parse"] == "done"
    assert seen == [task_id]
    assert parse_tasks.resume_interrupted() == 0


def test_parser_disconnect_continues_saved_pages(monkeypatch):
    monkeypatch.setattr(parse_tasks.time, "sleep", lambda *_args: None)
    calls = {"n": 0}

    def flaky(session_id, filename, task_id):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("Stream removed (Socket closed)")
        return {"sample": "正文", "text": "正文", "truncated": False, "source_chars": 2, "used_chars": 2}

    monkeypatch.setattr(parse_tasks, "_parse_remote", flaky)
    row = parse_tasks.start_parse({"id": "u7"}, "扫描.pdf", b"pdf")
    done = _wait("u7", row["id"], "waiting")
    assert done is not None
    assert calls["n"] == 2
    assert done["steps"]["parse"] == "done"


def test_elapsed_comes_from_server_clock():
    shown = parse_tasks._public({
        "id": "abc12345",
        "created_at": parse_tasks._now() - 125,
        "status": "running",
        "step": "parse",
        "steps": {"parse": "running"},
    })
    assert shown["elapsed_seconds"] >= 125


def test_single_page_parser_does_not_cover_the_document_total():
    from pucaibot.common.parse_progress import bind, notify, read, reset

    token = bind("task-progress-doc")
    try:
        notify("识别文字", 3, 12)
        notify("渲染页面", 1, 1)
        row = read("task-progress-doc")
        assert row["phase"] == "渲染页面"
        assert row["page"] == 3
        assert row["pages"] == 12
        notify("识别文字", 4, 12)
        row = read("task-progress-doc")
        assert row["page"] == 4
        assert row["pages"] == 12
    finally:
        reset(token)
