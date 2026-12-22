"""Lightweight Streamable HTTP & SSE MCP client probe for personal MCP-Client configs."""
from __future__ import annotations

import json
import re
import time
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

_PROTOCOL_VERSION = "2025-03-26"
_HEADER_KEY_RE = re.compile(r"^[A-Za-z0-9_!#$%&'*+.^`|~-]{1,128}$")
_TOKEN_AUTO_BEARER_RE = re.compile(r"^(?:pucut_|puc_mcp_)[A-Za-z0-9_-]+$")
MASK = "********"


def is_masked(value: Any) -> bool:
    return isinstance(value, str) and bool(value) and set(value) <= {"*", "●", "•"}


def normalize_transport(value: Any, url: str = "") -> str:
    raw = str(value or ("http" if url else "http")).strip().lower().replace("-", "_")
    if raw in {"http", "streamable_http", "streamablehttp", ""}:
        if url and urlsplit(url).path.rstrip("/").endswith("/sse"):
            return "sse"
        return "http"
    if raw == "sse":
        if url and urlsplit(url).path.rstrip("/").endswith("/mcp"):
            return "http"
        return "sse"
    raise ValueError("个人 MCP Client 仅支持 HTTP（Streamable HTTP）或 SSE 远程地址；容器内 stdio 命令请由管理员在系统设置中配置")


def validate_url(url: Any) -> str:
    if not isinstance(url, str):
        raise ValueError("MCP URL 必须是字符串")
    cleaned = url.strip()
    if not cleaned or len(cleaned) > 2048 or any(c in cleaned for c in "\r\n\x00"):
        raise ValueError("MCP URL 格式无效或过长")
    parsed = urlsplit(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("MCP URL 必须为有效的 http:// 或 https:// 地址")
    return cleaned


def validate_name(name: Any) -> str:
    if not isinstance(name, str):
        raise ValueError("MCP Server 名称必须是文本")
    cleaned = name.strip()
    if not cleaned or len(cleaned) > 128 or any(ord(c) < 32 or ord(c) == 127 for c in cleaned):
        raise ValueError("MCP Server 名称为空或包含非法字符（最长 128 字符）")
    return cleaned


def normalize_headers(
    incoming: Any,
    previous: dict[str, str] | None = None,
    remove_keys: list[str] | None = None,
) -> dict[str, str]:
    prior = dict(previous or {})
    if incoming is None:
        result = dict(prior)
    else:
        if not isinstance(incoming, dict) or len(incoming) > 64:
            raise ValueError("HTTP Headers 必须是 JSON 对象，最多 64 项")
        result = dict(prior)
        seen: set[str] = set()
        for key, val in incoming.items():
            if not isinstance(key, str) or not _HEADER_KEY_RE.fullmatch(key):
                raise ValueError(f"HTTP Header 名称无效：{key!r}")
            lower = key.lower()
            if lower in seen:
                raise ValueError(f"HTTP Header 名称重复（不区分大小写）：{key}")
            seen.add(lower)
            if not isinstance(val, str) or len(val) > 8192 or any(c in val for c in "\r\n\x00"):
                raise ValueError(f"HTTP Header 值无效或过长：{key}")
            prior_key = next((old for old in prior if old.lower() == lower), None)
            if not val or is_masked(val):
                if prior_key is None and is_masked(val):
                    raise ValueError(f"新增 Header「{key}」不能使用掩码，请填写真实值")
                continue
            cleaned_val = val.strip() if lower == "authorization" else val
            if lower == "authorization" and _TOKEN_AUTO_BEARER_RE.fullmatch(cleaned_val):
                cleaned_val = "Bearer " + cleaned_val
            for old in list(result):
                if old.lower() == lower and old != key:
                    result.pop(old, None)
            result[key] = cleaned_val

    if remove_keys is not None:
        if not isinstance(remove_keys, list) or not all(isinstance(k, str) for k in remove_keys):
            raise ValueError("删除 Header 键列表无效")
        remove_lower = {k.lower() for k in remove_keys}
        for existing in list(result):
            if existing.lower() in remove_lower:
                result.pop(existing, None)
    return result


def parse_mcp_json_import(payload: Any) -> list[dict[str, Any]]:
    """Parse Cursor/Antigravity/Claude mcp.json formats into normalized personal server entries."""
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except ValueError as exc:
            raise ValueError("JSON 格式无效，请检查语法") from exc
    items: list[dict[str, Any]] = []
    if isinstance(payload, list):
        items = [item for item in payload if isinstance(item, dict)]
    elif isinstance(payload, dict):
        if isinstance(payload.get("mcpServers"), dict):
            for name, cfg in payload["mcpServers"].items():
                if isinstance(cfg, dict):
                    items.append({**cfg, "name": name})
        elif isinstance(payload.get("servers"), list):
            items = [item for item in payload["servers"] if isinstance(item, dict)]
        elif payload.get("url") or payload.get("command") or payload.get("name"):
            items = [payload]
        else:
            entries = list(payload.items())
            if entries and all(isinstance(v, dict) and (v.get("url") or v.get("command")) for _, v in entries):
                for name, cfg in entries:
                    items.append({**cfg, "name": name})
    if not items:
        raise ValueError("未识别到 MCP Server 配置；支持粘贴 Cursor mcpServers JSON、servers 数组或单个 Server 对象")
    if len(items) > 32:
        raise ValueError("单次最多导入 32 个 MCP Server")

    normalized: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for raw in items:
        if raw.get("command") and not raw.get("url"):
            raise ValueError(f"Server「{raw.get('name') or '未命名'}」为 stdio 本地命令，个人 MCP 配置仅支持 HTTP / SSE 远程服务")
        name = validate_name(raw.get("name"))
        if name in seen_names:
            raise ValueError(f"导入列表包含重复名称：{name}")
        seen_names.add(name)
        url = validate_url(raw.get("url"))
        transport = normalize_transport(raw.get("transport") or raw.get("type"), url)
        headers = raw.get("headers") if "headers" in raw else raw.get("header")
        normalized.append({
            "name": name,
            "transport": transport,
            "url": url,
            "headers": headers if isinstance(headers, dict) else {},
            "enabled": raw.get("enabled", True) is not False,
            "description": str(raw.get("description") or "").strip()[:300],
        })
    return normalized


def _parse_rpc_response(response: httpx.Response) -> dict[str, Any]:
    content_type = (response.headers.get("content-type") or "").lower()
    text = response.text or ""
    if "text/event-stream" in content_type:
        data_lines: list[str] = []
        last_obj: dict[str, Any] | None = None
        for line in text.splitlines():
            if line.startswith("data:"):
                data_lines.append(line[5:].lstrip())
            elif not line.strip() and data_lines:
                blob = "\n".join(data_lines).strip()
                data_lines = []
                if blob and blob != "[DONE]":
                    try:
                        parsed = json.loads(blob)
                        if isinstance(parsed, dict):
                            last_obj = parsed
                    except ValueError:
                        continue
        if data_lines:
            blob = "\n".join(data_lines).strip()
            if blob and blob != "[DONE]":
                try:
                    parsed = json.loads(blob)
                    if isinstance(parsed, dict):
                        last_obj = parsed
                except ValueError:
                    pass
        if last_obj is not None:
            return last_obj
        raise ValueError("MCP SSE 响应中未找到有效 JSON-RPC 消息")
    try:
        parsed = response.json()
    except ValueError as exc:
        raise ValueError("MCP 服务返回了非 JSON 响应") from exc
    if isinstance(parsed, list):
        for item in parsed:
            if isinstance(item, dict):
                return item
        return {}
    if not isinstance(parsed, dict):
        raise ValueError("MCP JSON-RPC 响应格式无效")
    return parsed


def _friendly_http_error(status: int, body: str = "") -> str:
    lower = body.lower()
    if status in (401, 403):
        return f"HTTP {status}：鉴权失败，请检查 HTTP Headers 中的 Authorization Token 是否有效"
    if status == 404:
        return "HTTP 404：MCP 端点不存在，请检查 URL 路径与传输类型"
    if status == 405:
        return "HTTP 405：方法不被允许，请检查 HTTP / SSE 传输类型"
    if "unauthorized" in lower or "invalid" in lower and "token" in lower:
        return f"HTTP {status}：Token 校验失败"
    return f"HTTP {status}：远端 MCP 服务拒绝请求"


def _normalize_tools(raw_tools: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not isinstance(raw_tools, list):
        return out
    for tool in raw_tools[:200]:
        if not isinstance(tool, dict):
            continue
        name = str(tool.get("name") or "").strip()
        if not name:
            continue
        schema = tool.get("inputSchema") or tool.get("input_schema") or tool.get("parameters") or {}
        out.append({
            "name": name,
            "description": str(tool.get("description") or "").strip()[:500],
            "inputSchema": schema if isinstance(schema, dict) else {},
        })
    return out


def _probe_streamable_http(url: str, headers: dict[str, str], timeout: float) -> dict[str, Any]:
    req_headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        **headers,
    }
    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        init_body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": _PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "pucaibot-web-client", "version": "1.0.0"},
            },
        }
        init_resp = client.post(url, headers=req_headers, json=init_body)
        if init_resp.status_code >= 400:
            raise httpx.HTTPStatusError(
                _friendly_http_error(init_resp.status_code, init_resp.text[:300]),
                request=init_resp.request,
                response=init_resp,
            )
        init_data = _parse_rpc_response(init_resp)
        if "error" in init_data:
            err = init_data["error"]
            msg = err.get("message") if isinstance(err, dict) else str(err)
            raise RuntimeError(f"MCP initialize 失败：{msg}")

        session_id = init_resp.headers.get("Mcp-Session-Id") or init_resp.headers.get("mcp-session-id") or ""
        proto = (
            init_resp.headers.get("MCP-Protocol-Version")
            or ((init_data.get("result") or {}).get("protocolVersion") if isinstance(init_data.get("result"), dict) else "")
            or _PROTOCOL_VERSION
        )
        session_headers = dict(req_headers)
        if session_id:
            session_headers["Mcp-Session-Id"] = session_id
        if proto:
            session_headers["MCP-Protocol-Version"] = str(proto)

        try:
            client.post(
                url,
                headers=session_headers,
                json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            )
        except Exception:
            pass

        list_resp = client.post(
            url,
            headers=session_headers,
            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        )
        if list_resp.status_code >= 400:
            raise httpx.HTTPStatusError(
                _friendly_http_error(list_resp.status_code, list_resp.text[:300]),
                request=list_resp.request,
                response=list_resp,
            )
        list_data = _parse_rpc_response(list_resp)
        if "error" in list_data:
            err = list_data["error"]
            msg = err.get("message") if isinstance(err, dict) else str(err)
            raise RuntimeError(f"MCP tools/list 失败：{msg}")

        result = list_data.get("result") or {}
        tools = _normalize_tools(result.get("tools") if isinstance(result, dict) else [])
        server_info = (init_data.get("result") or {}).get("serverInfo") if isinstance(init_data.get("result"), dict) else {}
        return {
            "ok": True,
            "resolved_transport": "http",
            "protocol_version": str(proto),
            "server_info": server_info if isinstance(server_info, dict) else {},
            "tools": tools,
        }


def _probe_sse(url: str, headers: dict[str, str], timeout: float) -> dict[str, Any]:
    sse_headers = {"Accept": "text/event-stream", **headers}
    post_headers = {"Content-Type": "application/json", **headers}
    endpoint_url: str | None = None
    init_result: dict[str, Any] | None = None
    tools_result: dict[str, Any] | None = None

    with httpx.Client(timeout=timeout, follow_redirects=True) as stream_client, httpx.Client(
        timeout=timeout, follow_redirects=True
    ) as post_client:
        with stream_client.stream("GET", url, headers=sse_headers) as stream:
            if stream.status_code >= 400:
                body = stream.read().decode("utf-8", errors="replace")[:300]
                raise httpx.HTTPStatusError(
                    _friendly_http_error(stream.status_code, body),
                    request=stream.request,
                    response=stream,
                )
            event_name = ""
            data_lines: list[str] = []
            deadline = time.monotonic() + timeout
            for raw_line in stream.iter_lines():
                if time.monotonic() > deadline:
                    raise TimeoutError("SSE 握手超时")
                line = raw_line if isinstance(raw_line, str) else raw_line.decode("utf-8", errors="replace")
                if line.startswith("event:"):
                    event_name = line[6:].strip()
                    continue
                if line.startswith("data:"):
                    data_lines.append(line[5:].lstrip())
                    continue
                if line.strip():
                    continue
                if not data_lines:
                    event_name = ""
                    continue
                data_str = "\n".join(data_lines).strip()
                data_lines = []
                if event_name == "endpoint" and not endpoint_url:
                    endpoint_url = urljoin(url, data_str)
                    resp = post_client.post(
                        endpoint_url,
                        headers=post_headers,
                        json={
                            "jsonrpc": "2.0",
                            "id": 1,
                            "method": "initialize",
                            "params": {
                                "protocolVersion": _PROTOCOL_VERSION,
                                "capabilities": {},
                                "clientInfo": {"name": "pucaibot-web-client", "version": "1.0.0"},
                            },
                        },
                    )
                    if resp.status_code >= 400:
                        raise RuntimeError(_friendly_http_error(resp.status_code, resp.text[:300]))
                else:
                    try:
                        msg = json.loads(data_str)
                    except ValueError:
                        event_name = ""
                        continue
                    if isinstance(msg, dict) and msg.get("id") == 1 and init_result is None:
                        init_result = msg
                        if "error" in msg:
                            raise RuntimeError(f"MCP initialize 失败：{msg['error']}")
                        assert endpoint_url is not None
                        post_client.post(
                            endpoint_url,
                            headers=post_headers,
                            json={"jsonrpc": "2.0", "method": "notifications/initialized"},
                        )
                        resp2 = post_client.post(
                            endpoint_url,
                            headers=post_headers,
                            json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                        )
                        if resp2.status_code >= 400:
                            raise RuntimeError(_friendly_http_error(resp2.status_code, resp2.text[:300]))
                    elif isinstance(msg, dict) and msg.get("id") == 2:
                        tools_result = msg
                        break
                event_name = ""

    if not endpoint_url:
        raise RuntimeError("SSE 连接未收到 endpoint 事件，请确认目标服务支持 MCP SSE 协议")
    if not tools_result:
        raise RuntimeError("SSE 连接未返回 tools/list 响应")
    if "error" in tools_result:
        raise RuntimeError(f"MCP tools/list 失败：{tools_result['error']}")
    result = tools_result.get("result") or {}
    tools = _normalize_tools(result.get("tools") if isinstance(result, dict) else [])
    server_info = ((init_result or {}).get("result") or {}).get("serverInfo") if isinstance((init_result or {}).get("result"), dict) else {}
    return {
        "ok": True,
        "resolved_transport": "sse",
        "protocol_version": _PROTOCOL_VERSION,
        "server_info": server_info if isinstance(server_info, dict) else {},
        "tools": tools,
    }


def probe_mcp_server(url: str, transport: str = "http", headers: dict[str, str] | None = None, timeout: float = 12.0) -> dict[str, Any]:
    """Perform a live initialize + tools/list check against an external HTTP or SSE MCP server."""
    started = time.monotonic()
    clean_url = validate_url(url)
    clean_transport = normalize_transport(transport, clean_url)
    clean_headers = dict(headers or {})
    try:
        if clean_transport == "sse":
            outcome = _probe_sse(clean_url, clean_headers, timeout)
        else:
            try:
                outcome = _probe_streamable_http(clean_url, clean_headers, timeout)
            except httpx.HTTPStatusError as exc:
                if exc.response is not None and exc.response.status_code in (404, 405):
                    outcome = _probe_sse(clean_url, clean_headers, timeout)
                else:
                    raise
        outcome["latency_ms"] = int((time.monotonic() - started) * 1000)
        return outcome
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code if exc.response is not None else 0
        body = exc.response.text[:300] if exc.response is not None else ""
        return {
            "ok": False,
            "error": _friendly_http_error(status, body),
            "tools": [],
            "latency_ms": int((time.monotonic() - started) * 1000),
        }
    except (httpx.TimeoutException, TimeoutError):
        return {
            "ok": False,
            "error": "连接超时，请检查目标地址、端口及网络连通性",
            "tools": [],
            "latency_ms": int((time.monotonic() - started) * 1000),
        }
    except httpx.ConnectError:
        return {
            "ok": False,
            "error": "无法建立网络连接，请检查目标服务是否已启动以及容器网络是否可达",
            "tools": [],
            "latency_ms": int((time.monotonic() - started) * 1000),
        }
    except Exception as exc:
        return {
            "ok": False,
            "error": str(exc) or f"{type(exc).__name__}：连接测试失败",
            "tools": [],
            "latency_ms": int((time.monotonic() - started) * 1000),
        }
