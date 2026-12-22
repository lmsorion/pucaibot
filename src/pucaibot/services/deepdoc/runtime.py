"""author:AI_orion deepdoc 运行时：模型目录、页数上限、行合并用的轻量分词。"""
from __future__ import annotations

import asyncio
import functools
import os

MAXIMUM_PAGE_NUMBER = 100000


class _Settings:
    PARALLEL_DEVICES = int(os.environ.get("PARALLEL_DEVICES", "0") or "0")


settings = _Settings()


def model_dir() -> str:
    # author:AI_orion 与 Deployment 挂载的模型目录一致
    explicit = os.environ.get("DEEPDOC_MODEL_DIR", "").strip()
    if explicit:
        return explicit
    return "/opt/pucaibot/rag/res/deepdoc"


def pip_install_torch(*_args, **_kwargs):
    return None


async def thread_pool_exec(func, *args, **kwargs):
    if kwargs:
        func = functools.partial(func, *args, **kwargs)
        return await asyncio.to_thread(func)
    return await asyncio.to_thread(func, *args)


class Tokenizer:
    def tokenize(self, line):
        return line or ""

    def tag(self, word):
        return ""

    def is_chinese(self, text):
        if not text:
            return False
        chinese = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
        return chinese / len(text) > 0.2


tokenizer = Tokenizer()


def find_codec(blob) -> str:
    raw = blob if isinstance(blob, (bytes, bytearray)) else bytes(blob)
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            raw.decode(encoding)
            return encoding
        except UnicodeDecodeError:
            continue
    try:
        import chardet

        encoding = (chardet.detect(raw[:1024]) or {}).get("encoding")
        if encoding:
            return encoding
    except Exception:
        pass
    return "utf-8"


def decode_text(blob, document_type="text"):
    if isinstance(blob, str):
        return blob, "utf-8"
    raw = blob if isinstance(blob, (bytes, bytearray)) else bytes(blob)
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8"


class LazyImage:
    def __init__(self, blobs=None):
        self.blobs = blobs or []


def ensure_pil_image(img):
    from PIL import Image

    if isinstance(img, Image.Image):
        return img
    return None
