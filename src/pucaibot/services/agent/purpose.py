"""author:AI_orion 用途预览状态机。先采样再渲染，因为模板里的摘录变量此时才有值。"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

import grpc

from pucaibot.common.config import addr, env
from pucaibot.common.errors import AppError, bad_gateway, invalid, missing, unavailable
from pucaibot.common.rpc import channel, dumps, loads, split_status
from pucaibot.common.tickets import delete, put
from pucaibot.pb.agent.v1 import agent_pb2
from pucaibot.pb.llm.v1 import llm_pb2, llm_pb2_grpc
from pucaibot.pb.prompt.v1 import prompt_pb2, prompt_pb2_grpc
from pucaibot.services.knowledge.purpose import clean_purpose

_TTL = 600


def events(body: dict):
    # author:AI_orion 类型 knowledge.purpose：预处理、提示词、模型，不检索也不调工具
    session_id = str(body.get("session_id") or "")
    state = {
        "state": "CALL_PREPROCESS",
        "messages": [],
        "pending_tool_call": None,
        "mcp_session_id": "",
        "agent_type": "knowledge.purpose",
    }
    _save(session_id, state)
    ready = str(body.get("sample") or "").strip()
    if ready:
        # author:AI_orion 文档已经解析过，这里只生成用途
        sample = {
            "sample": ready,
            "truncated": bool(body.get("truncated")),
            "filename": body.get("filename") or "",
            "source_chars": body.get("source_chars") or 0,
            "used_chars": body.get("used_chars") or 0,
        }
    else:
        yield agent_pb2.AgentEvent(kind="stage", json=json.dumps({"stage": "解析文档"}, ensure_ascii=False))
        sample = _fetch_sample(body)
    yield agent_pb2.AgentEvent(kind="stage", json=json.dumps({"stage": "AI解析用途"}, ensure_ascii=False))
    state["state"] = "RENDER_PROMPT"
    _save(session_id, state)
    messages = _render(str(sample.get("filename") or body.get("filename") or ""), str(sample.get("sample") or ""))
    state["state"] = "CALL_LLM"
    state["messages"] = messages
    _save(session_id, state)
    text = _complete(messages)
    state["state"] = "FINISH"
    _save(session_id, state)
    if session_id and not str(body.get("doc_id") or "").strip():
        delete("agent:file:" + session_id)
    yield agent_pb2.AgentEvent(kind="delta", json=json.dumps({"text": text}, ensure_ascii=False))
    done = {
        "purpose_prompt": text,
        "truncated": bool(sample.get("truncated")),
        "source_chars": sample.get("source_chars") or 0,
        "used_chars": sample.get("used_chars") or 0,
        "filename": sample.get("filename") or "",
        "doc_id": str(body.get("doc_id") or ""),
    }
    yield agent_pb2.AgentEvent(kind="done", json=json.dumps(done, ensure_ascii=False))


def _save(session_id: str, state: dict) -> None:
    if not session_id:
        return
    put("agent:session:" + session_id, state, _TTL)


def _sample_url() -> str:
    raw = addr("rag-server")
    host = raw.rsplit(":", 1)[0] if ":" in raw else raw
    port = env("RAG_HTTP_PORT", "8083") or "8083"
    return f"http://{host}:{port}/preprocess/sample"


def _fetch_sample(body: dict) -> dict:
    data = json.dumps({
        "session_id": body.get("session_id") or "",
        "filename": body.get("filename") or "",
        "doc_id": body.get("doc_id") or "",
        "task_id": body.get("task_id") or "",
    }, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(_sample_url(), data=data, headers={"Content-Type": "application/json"})
    try:
        # author:AI_orion 扫描件要做 OCR，和 deepdoc 的解析时限一致
        with urllib.request.urlopen(request, timeout=900) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        message = raw
        try:
            parsed = json.loads(raw)
            message = str(parsed.get("message") or raw)
            code = str(parsed.get("code") or "")
        except json.JSONDecodeError:
            code = ""
        if exc.code == 400 or code == "invalid_argument":
            raise invalid(message) from exc
        if exc.code == 404 or code == "not_found":
            raise missing(message) from exc
        raise bad_gateway(message or "预处理失败") from exc
    except AppError:
        raise
    except Exception as exc:
        raise bad_gateway(f"预处理失败: {exc.__class__.__name__}") from exc
    if not isinstance(payload, dict) or not str(payload.get("sample") or "").strip():
        raise invalid("未能从文档中提取到可用文本")
    return payload


def _render(filename: str, sample: str) -> list[dict]:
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
        _raise_rpc(exc)
    text = clean_purpose("".join(parts))
    if not text:
        raise bad_gateway("大模型未返回用途提示词")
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
