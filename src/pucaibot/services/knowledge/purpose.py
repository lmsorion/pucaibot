"""author:AI_orion 上传前和已入库文档的用途预览：采样、拼提示词、调模型，不落库。"""
from __future__ import annotations

import grpc

from pucaibot.common.errors import bad_gateway, invalid, missing, unavailable
from pucaibot.common.rpc import channel, dumps, loads, split_status
from pucaibot.pb.llm.v1 import llm_pb2, llm_pb2_grpc
from pucaibot.pb.prompt.v1 import prompt_pb2, prompt_pb2_grpc

MAX_PURPOSE_CHARS = 300
_MAX_SAMPLE = 12000
_HEAD = 9000
_TAIL = 3000
_OMIT = "\n\n…（中间已省略）…\n\n"
_PREFIXES = ("用途提示词：", "用途提示词:", "用途：", "用途:")


def sample_text(source: str) -> tuple[str, bool, int, int]:
    # author:AI_orion 超长文档只取首尾，不把全文交给模型
    text = source or ""
    source_chars = len(text)
    if source_chars <= _MAX_SAMPLE:
        return text, False, source_chars, source_chars
    used = f"{text[:_HEAD]}{_OMIT}{text[-_TAIL:]}"
    return used, True, source_chars, len(used)


def clean_purpose(raw: str) -> str:
    text = (raw or "").strip().strip("\"'“”")
    for prefix in _PREFIXES:
        if text.startswith(prefix):
            text = text[len(prefix):].strip()
            break
    if len(text) > MAX_PURPOSE_CHARS:
        text = text[:MAX_PURPOSE_CHARS].rstrip()
    return text


def _plain(filename: str, blob: bytes) -> str:
    text = parse_bytes(filename, blob)
    ext = ext_of(filename)
    if ext in {".html", ".htm", ".zip"} or text.lstrip().startswith("<"):
        from pucaibot.services.knowledge.ingest.parse import _Text

        parser = _Text()
        parser.feed(text)
        text = "\n".join(parser.parts)
    text = text.strip()
    if not text or "PDF 未抽出文字" in text:
        raise invalid("未能从文档中提取到可用文本")
    return text


def _raise_rpc(exc: grpc.RpcError) -> None:
    name, message = split_status(exc.details() or "")
    makers = {
        "invalid_argument": invalid,
        "not_found": missing,
        "unavailable": unavailable,
        "bad_gateway": bad_gateway,
    }
    raise makers.get(name, bad_gateway)(message or "下游错误")


def _messages(filename: str, sample: str) -> list[dict]:
    stub = prompt_pb2_grpc.PromptStub(channel("prompt-server"))
    try:
        raw = stub.Render(prompt_pb2.Json(payload=dumps({
            "function": "knowledge.purpose",
            "filename": filename,
            "sample": sample,
        })))
    except grpc.RpcError as exc:
        _raise_rpc(exc)
    body = loads(raw.payload or "")
    system = str(body.get("system") or "").strip()
    user = str(body.get("user") or "").strip()
    if not system or not user:
        raise bad_gateway("提示词模板不完整")
    return [{"role": "system", "text": system}, {"role": "user", "text": user}]


def _complete(messages: list[dict]) -> str:
    stub = llm_pb2_grpc.LlmStub(channel("llm-gateway"))
    parts: list[str] = []
    try:
        for event in stub.Complete(llm_pb2.Json(payload=dumps({
            "task": "knowledge.purpose",
            "stream": False,
            "messages": messages,
        }))):
            if event.kind == "delta" and event.text:
                parts.append(event.text)
    except grpc.RpcError as exc:
        _name, message = split_status(exc.details() or "")
        raise bad_gateway(message or "大模型不可用") from exc
    text = clean_purpose("".join(parts))
    if not text:
        raise bad_gateway("大模型未返回用途提示词")
    return text


def generate(filename: str, blob: bytes) -> dict:
    # author:AI_orion 解析和采样在本服务，提示词交给 prompt，模型交给 llm-gateway
    name = (filename or "").strip()
    if not name:
        raise invalid("缺少文件名")
    if not blob:
        raise invalid("文件为空")
    source = _plain(name, blob)
    sample, truncated, source_chars, used_chars = sample_text(source)
    purpose = _complete(_messages(name, sample))
    return {
        "ok": True,
        "purpose_prompt": purpose,
        "truncated": truncated,
        "source_chars": source_chars,
        "used_chars": used_chars,
        "filename": name,
        "chunk_count": 1,
    }
