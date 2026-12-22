from pucaibot.common.parse_cache import DOC_LIMIT, admit, drop_doc, get_page, put_page
from ftplib import error_perm

from pucaibot.common.parse_hold import _ftp_list_kind, get_source, local_root, put_source
from pucaibot.services.deepdoc.pdf_pages import assemble


def test_saved_page_is_reused_and_image_is_not_kept_in_the_result():
    drop_doc("task-a")
    seen = []

    def load_page(index, total):
        return get_page("task-a", index)

    def save_page(index, text, image):
        put_page("task-a", index, text, image)
        seen.append(image)

    def parse_one(blob, number, total):
        return "第%d页" % number, b"jpeg-bytes"

    put_page("task-a", 0, "已经有了", b"old")
    text = assemble([b"a", b"b"], load_page, save_page, parse_one)
    assert text == "已经有了\n\n第2页"
    assert get_page("task-a", 1)["text"] == "第2页"
    assert (local_root() / "pucaibot" / "parse-cache" / "task-a" / "page-0001.jpg").read_bytes() == b"jpeg-bytes"
    assert seen == [b"jpeg-bytes"]


def test_each_user_keeps_ten_document_caches():
    def idle(_task_id):
        return False

    for number in range(DOC_LIMIT + 1):
        admit("user-a", "doc-%02d" % number, idle)
        put_page("doc-%02d" % number, 0, "正文", b"img")
    assert get_page("doc-00", 0) is None
    assert get_page("doc-01", 0)["text"] == "正文"
    drop_doc("doc-01")
    assert get_page("doc-01", 0) is None


def test_running_cache_is_kept_ahead_of_idle_ones():
    def running(task_id):
        return task_id == "busy"

    admit("user-b", "busy", running)
    put_page("busy", 0, "进行中", b"img")
    for number in range(DOC_LIMIT):
        admit("user-b", "idle-%02d" % number, running)
        put_page("idle-%02d" % number, 0, "闲", b"img")
    assert get_page("busy", 0)["text"] == "进行中"


def test_ftp_without_mlsd_is_not_a_delete_failure():
    assert _ftp_list_kind(error_perm("550 No such file")) == "missing"
    assert _ftp_list_kind(error_perm("500 Unknown command.")) == "unsupported"


def test_source_and_pages_delete_together(monkeypatch):
    put_source("task-del", "user-c", "a.pdf", b"%PDF")
    put_page("task-del", 0, "正文", b"img")
    assert get_source("task-del") == ("a.pdf", b"%PDF")
    drop_doc("task-del")
    assert get_source("task-del") is None
    assert get_page("task-del", 0) is None
    assert not (local_root() / "pucaibot" / "parse-cache" / "task-del").exists()

    put_source("task-keep", "user-c", "b.pdf", b"%PDF")

    def fail(_key: str) -> None:
        raise RuntimeError("ftp delete failed")

    monkeypatch.setattr("pucaibot.common.parse_hold._remove_file", fail)
    try:
        drop_doc("task-keep")
        raised = False
    except RuntimeError:
        raised = True
    assert raised
    assert get_source("task-keep") == ("b.pdf", b"%PDF")
