from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

import grpc

from pucaibot.common.dc import exec_op
from pucaibot.common.errors import forbidden, invalid, missing, unauthorized
from pucaibot.common.rpc import guard, user_from_context
from pucaibot.pb.note.v1 import note_pb2, note_pb2_grpc
from pucaibot.services.authorization import catalog


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json(obj):
    return note_pb2.Json(payload=json.dumps(obj, ensure_ascii=False, default=str))


def _chapters(md: str) -> list[str]:
    return [line[line.find(" ") + 1 :].strip() for line in md.splitlines() if line.startswith("# ") or line.startswith("## ")]


class NoteServicer(note_pb2_grpc.NoteServicer):
    def ListPersonal(self, request, context):
        user = user_from_context(context)
        def run():
            body = json.loads(request.payload or "{}")
            if not user["id"]:
                raise unauthorized()
            owner = (body.get("owner") or "") if catalog.has_permission(user, catalog.NOTES_MANAGE) else user["id"]
            return _json(exec_op("note.personal.list", {"owner_id": owner, "q": body.get("q", ""), "merge_status": body.get("merge_status", "")}) or {"items": [], "total": 0})
        return guard(context, run)

    def CreatePersonal(self, request, context):
        user = user_from_context(context)
        def run():
            body = json.loads(request.payload or "{}")
            if not str(body.get("content") or "").strip():
                raise invalid("正文不能为空")
            row = {
                "id": uuid.uuid4().hex, "owner_id": user["id"], "title": body.get("title") or "未命名",
                "content": body["content"].strip(), "merge_status": "open", "merged_bot_note_id": "",
                "created_at": _now(), "updated_at": _now(),
            }
            return _json({"item": exec_op("note.personal.insert", row)})
        return guard(context, run)

    def UpdatePersonal(self, request, context):
        user = user_from_context(context)
        def run():
            body = json.loads(request.payload or "{}")
            row = exec_op("note.personal.get", {"id": body["id"]})
            if not row:
                raise missing("笔记不存在")
            if row["owner_id"] != user["id"] and not catalog.has_permission(user, catalog.NOTES_MANAGE):
                raise forbidden("不能修改")
            row = exec_op("note.personal.update", {"id": body["id"], "fields": {"title": body.get("title", row["title"]), "content": body.get("content", row["content"]), "updated_at": _now()}})
            return _json({"item": row, "sync": row.get("merge_status") == "merged", "kb_reuploads": []})
        return guard(context, run)

    def DeletePersonal(self, request, context):
        user = user_from_context(context)
        def run():
            row = exec_op("note.personal.get", {"id": request.id})
            if not row:
                raise missing("笔记不存在")
            if row["owner_id"] != user["id"] and not catalog.has_permission(user, catalog.NOTES_MANAGE):
                raise forbidden("不能删除")
            exec_op("note.personal.delete", {"id": request.id})
            return _json({"ok": True, "id": request.id})
        return guard(context, run)

    def ListBot(self, request, context):
        return guard(context, lambda: _json(exec_op("note.bot.list", {}) or {"items": [], "total": 0}))

    def GetBot(self, request, context):
        def run():
            row = exec_op("note.bot.get", {"id": request.id})
            if not row:
                raise missing("笔记不存在")
            row = dict(row)
            row["chapters"] = _chapters(row.get("content_md") or "")
            row["locked"] = bool(row.get("system_key"))
            return _json({"item": row})
        return guard(context, run)

    def CreateBot(self, request, context):
        user = user_from_context(context)
        def run():
            body = json.loads(request.payload or "{}")
            if not str(body.get("title") or "").strip():
                raise invalid("标题不能为空")
            row = {"id": uuid.uuid4().hex, "title": body["title"].strip(), "content_md": body.get("content_md") or "", "system_key": "", "kb_doc_id": "", "created_by": user["id"], "updated_by": user["id"], "updated_at": _now()}
            return _json({"item": exec_op("note.bot.insert", row)})
        return guard(context, run)

    def UpdateBot(self, request, context):
        def run():
            body = json.loads(request.payload or "{}")
            row = exec_op("note.bot.update", {"id": body["id"], "fields": {"title": body.get("title"), "content_md": body.get("content_md"), "updated_at": _now()}})
            return _json({"item": row})
        return guard(context, run)

    def DeleteBot(self, request, context):
        user = user_from_context(context)
        def run():
            row = exec_op("note.bot.get", {"id": request.id})
            if not row:
                raise missing("笔记不存在")
            if row.get("system_key"):
                raise forbidden("系统笔记不能删除")
            if row.get("created_by") != user["id"] and not catalog.has_permission(user, catalog.NOTES_MANAGE):
                raise forbidden("不能删除")
            exec_op("note.bot.delete", {"id": request.id})
            return _json({"ok": True, "id": request.id})
        return guard(context, run)

    def MergeBot(self, request, context):
        user = user_from_context(context)
        def run():
            body = json.loads(request.payload or "{}")
            chapter = (body.get("chapter") or "").strip()
            ids = body.get("personal_note_ids") or []
            if not ids or not chapter:
                raise invalid("请指定笔记和目标章节")
            bot = exec_op("note.bot.get", {"id": body["bot_note_id"]})
            if not bot or chapter not in _chapters(bot.get("content_md") or ""):
                raise invalid("章节不存在") if bot else missing("笔记不存在")
            can_manage = catalog.has_permission(user, catalog.NOTES_MANAGE)
            personal_notes = []
            for note_id in ids:
                personal = exec_op("note.personal.get", {"id": note_id})
                if not personal:
                    raise missing("个人笔记不存在")
                if not user["id"] or (personal["owner_id"] != user["id"] and not can_manage):
                    raise forbidden("不能合并他人笔记")
                personal_notes.append(personal)
            md = bot.get("content_md") or ""
            for personal in personal_notes:
                note_id = personal["id"]
                block = f"\n<!-- personal-note:{note_id} -->\n{personal['title']}\n\n{personal['content']}\n"
                marker = f"<!-- personal-note:{note_id} -->"
                if marker in md:
                    start = md.find(marker)
                    end = md.find("<!-- personal-note:", start + len(marker))
                    md = md[:start] + block + (md[end:] if end > 0 else "")
                else:
                    md += f"\n## {chapter}\n" if f"## {chapter}" not in md and f"# {chapter}" not in md else ""
                    md += block
                exec_op("note.personal.update", {"id": note_id, "fields": {"merge_status": "merged", "merged_bot_note_id": bot["id"]}})
                exec_op("note.merges.upsert", {"bot_note_id": bot["id"], "personal_note_id": note_id, "chapter": chapter, "merged_by": user["id"]})
            bot = exec_op("note.bot.update", {"id": bot["id"], "fields": {"content_md": md}})
            return _json({"bot_note": bot, "merged_count": len(ids), "chapter": chapter})
        return guard(context, run)

    def PublishToKnowledge(self, request, context):
        return guard(context, lambda: _json({"note_id": json.loads(request.payload or "{}").get("bot_note_id"), "document_id": ""}))


def register(server: grpc.Server) -> None:
    note_pb2_grpc.add_NoteServicer_to_server(NoteServicer(), server)


def ensure_system() -> None:
    exec_op("note.bot.ensure_system", {
        "id": "code-background",
        "title": "代码背景",
        "content_md": "# 代码背景\n\n## 说明\n",
        "system_key": "code_background",
        "kb_doc_id": "",
        "created_by": "system",
        "updated_by": "system",
    })
