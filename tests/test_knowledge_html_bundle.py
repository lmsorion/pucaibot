"""author:AI_orion HTML 资源包保持相对目录，缺失资源及危险 ZIP 必须明确拒绝。"""
from __future__ import annotations

import io
import stat
import warnings
import zipfile

import pytest

from pucaibot.common.errors import AppError
from pucaibot.services.knowledge import html_bundle as bundle


def archive(members: list[tuple[str | zipfile.ZipInfo, bytes]]) -> bytes:
    out = io.BytesIO()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zipped:
            for name, blob in members:
                zipped.writestr(name, blob)
    return out.getvalue()


def manual(prefix: str = "") -> tuple[bytes, bytes, dict[str, bytes]]:
    html = '''<!DOCTYPE html><html><head><meta charset="utf-8"></head><body>
      <img src="./images/gateway.png"><img src="./images/debug.png">
      <img src="./images/config.png"><img src="./images/web.jpg">
      <a href="./resource/fcr_sdk_debug_restore.sh" target="_blank">预览</a>
      <a href="./resource/fcr_sdk_debug_restore.sh?download=1" download>下载</a>
      <a href="#section">本页</a><a href="./海康手册.html#section">同页</a>
      <a href="http://10.161.42.169/sim.html">模拟源</a>
    </body></html>'''.encode()
    assets = {"images/" + name: b"picture-" + name.encode()
              for name in ("gateway.png", "debug.png", "config.png", "web.jpg")}
    assets["resource/fcr_sdk_debug_restore.sh"] = b'#!/bin/bash\n# author:AI_orion test script\necho "Pod UID"\n'
    return archive([(prefix + "海康手册.html", html)] +
                   [(prefix + key, value) for key, value in assets.items()]), html, assets


@pytest.mark.parametrize("prefix", ["", "手册目录/", "export/手册目录/"])
def test_manual_keeps_html_images_and_script_with_optional_outer_folders(prefix):
    data, html, assets = manual(prefix)
    loaded = bundle.load_html_bundle_zip(data)
    assert loaded.html_name == "海康手册.html"
    assert loaded.html_bytes == html
    assert loaded.assets == assets
    assert len(loaded.assets) == 5


def test_missing_image_and_download_script_are_reported():
    html = b'<img src="./images/a.png"><a href="./resource/restore.sh?download=1">download</a>'
    with pytest.raises(AppError) as caught:
        bundle.load_html_bundle_zip(archive([("index.html", html)]))
    assert caught.value.name == "invalid_argument"
    assert "images/a.png" in caught.value.message
    assert "resource/restore.sh" in caught.value.message


@pytest.mark.parametrize("name", ["../secret.txt", "/tmp/secret.txt", "C:/secret.txt", "docs/../../secret.txt", "..\\secret.txt"])
def test_traversal_and_absolute_members_are_rejected(name):
    with pytest.raises(AppError, match="不允许"):
        bundle.load_html_bundle_zip(archive([("index.html", b"<html>ok</html>"), (name, b"x")]))


@pytest.mark.parametrize("name", ["images/a.png", "images/./a.png", "IMAGES/a.png"])
def test_duplicate_normalized_paths_are_rejected(name):
    with pytest.raises(AppError, match="重复路径"):
        bundle.load_html_bundle_zip(archive([("index.html", b"<html>ok</html>"),
                                             ("images/a.png", b"first"), (name, b"second")]))


def test_symbolic_links_and_installers_are_rejected():
    link = zipfile.ZipInfo("images/link.png")
    link.create_system = 3
    link.external_attr = (stat.S_IFLNK | 0o777) << 16
    with pytest.raises(AppError, match="符号链接"):
        bundle.load_html_bundle_zip(archive([("index.html", b"ok"), (link, b"/etc/passwd")]))
    with pytest.raises(AppError, match="不支持的资源类型"):
        bundle.load_html_bundle_zip(archive([("index.html", b"ok"), ("resource/setup.exe", b"MZ")]))


@pytest.mark.parametrize("names, expected", [(["readme.txt"], "没有 HTML"), (["a.html", "b.htm"], "多个 HTML")])
def test_bundle_requires_exactly_one_html(names, expected):
    with pytest.raises(AppError, match=expected):
        bundle.load_html_bundle_zip(archive([(name, b"ok") for name in names]))


def test_junk_is_ignored_and_resources_outside_html_directory_are_rejected():
    data = archive([("guide/index.html", b'<img src="./images/a.png">'),
                    ("guide/images/a.png", b"png"), ("__MACOSX/._index.html", b"junk"),
                    (".DS_Store", b"junk"), ("guide/Thumbs.db", b"junk")])
    assert bundle.load_html_bundle_zip(data).assets == {"images/a.png": b"png"}
    with pytest.raises(AppError, match="同一目录"):
        bundle.load_html_bundle_zip(archive([("guide/index.html", b"ok"), ("other/note.txt", b"x")]))


@pytest.mark.parametrize("reference", ["../secret.txt", "%2e%2e/secret.txt", "/tmp/secret.txt", "C:\\secret.txt"])
def test_escaping_html_references_are_rejected(reference):
    html = ('<a href="' + reference + '">link</a>').encode()
    with pytest.raises(AppError, match="路径"):
        bundle.load_html_bundle_zip(archive([("index.html", html)]))


def test_external_and_inline_resources_are_not_fetched_but_css_dependencies_are_checked():
    html = b'''<link href="./style/main.css"><img src="data:image/png;base64,AAAA">
      <img src="https://example.invalid/pic.png"><a href="mailto:user@example.invalid">mail</a>'''
    css = b'@import "theme.css"; body { background:url(../images/a.png); src:url(../fonts/a.woff2) }'
    members = [("index.html", html), ("style/main.css", css), ("style/theme.css", b"body{}"),
               ("images/a.png", b"png"), ("fonts/a.woff2", b"font")]
    assert len(bundle.load_html_bundle_zip(archive(members)).assets) == 4
    with pytest.raises(AppError, match="fonts/a.woff2"):
        bundle.load_html_bundle_zip(archive(members[:-1]))


@pytest.mark.parametrize("limit, value, expected", [("_MAX_FILES", 1, "文件超过"),
                                                    ("_MAX_MEMBER", 3, "单个文件"),
                                                    ("_MAX_UNCOMPRESSED", 6, "解压后")])
def test_archive_limits_are_enforced(monkeypatch, limit, value, expected):
    monkeypatch.setattr(bundle, limit, value)
    with pytest.raises(AppError, match=expected):
        bundle.load_html_bundle_zip(archive([("index.html", b"1234"), ("a.txt", b"5678")]))


def test_invalid_zip_raises_app_error():
    for value in (b"", b"not a zip"):
        with pytest.raises(AppError) as caught:
            bundle.load_html_bundle_zip(value)
        assert caught.value.name == "invalid_argument"
