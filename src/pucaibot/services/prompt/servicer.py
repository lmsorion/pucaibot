"""author:AI_orion 按功能或对话代理加载模板。"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from string import Template

import grpc

from pucaibot.common.errors import invalid, missing
from pucaibot.common.rpc import guard
from pucaibot.pb.prompt.v1 import prompt_pb2, prompt_pb2_grpc

_DIR = Path(__file__).resolve().parent / "templates"
_NAME = re.compile(r"[a-z][a-z0-9._-]{0,80}")


def _path(name: str) -> Path:
    if not _NAME.fullmatch(name or ""):
        raise missing("模板不存在")
    path = (_DIR / f"{name}.md").resolve()
    if path.parent != _DIR.resolve() or not path.is_file():
        raise missing("模板不存在")
    return path


def _version(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


def _purpose(body: dict) -> dict:
    # author:AI_orion 用途预览模板分成系统提示和带摘录的用户消息
    path = _path(str(body.get("function") or ""))
    system_lines: list[str] = []
    user_lines: list[str] = []
    section = ""
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip() in {"@@system", "@@user"}:
            section = line.strip()
            continue
        if section == "@@system":
            system_lines.append(line)
        elif section == "@@user":
            user_lines.append(line)
    values = {"filename": str(body.get("filename") or ""), "sample": str(body.get("sample") or "")}
    system = Template("\n".join(system_lines)).safe_substitute(values).strip()
    user = Template("\n".join(user_lines)).safe_substitute(values).strip()
    if not system or not user:
        raise invalid("空模板")
    return {"system": system, "user": user, "template_version": _version(path)}


class PromptServicer(prompt_pb2_grpc.PromptServicer):
    def Render(self, request, context):
        def run():
            body = json.loads(request.payload or "{}")
            if body.get("function"):
                return prompt_pb2.Json(payload=json.dumps(_purpose(body), ensure_ascii=False))
            agent = str(body.get("agent") or "")
            if agent not in {"knowledge", "onsite"}:
                raise missing("模板不存在")
            path = _path(agent)
            system = path.read_text(encoding="utf-8")
            system = system.replace("$now", str(body.get("now_iso") or ""))
            system = system.replace("$memory", str(body.get("memory") or ""))
            system = system.replace("$tools", str(body.get("tools") or ""))
            system = system.replace("$filter", str(body.get("filter_text") or ""))
            if not system.strip():
                raise invalid("空模板")
            payload = {"system": system, "template_version": _version(path)}
            return prompt_pb2.Json(payload=json.dumps(payload, ensure_ascii=False))

        return guard(context, run)


def register(server: grpc.Server) -> None:
    prompt_pb2_grpc.add_PromptServicer_to_server(PromptServicer(), server)
