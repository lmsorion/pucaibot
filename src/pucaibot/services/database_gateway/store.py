"""author:AI_orion database-gateway 的进程内存储。只这一处碰数据。"""
from __future__ import annotations

import json
import threading
import time
import uuid
from typing import Any

from pucaibot.common.errors import conflict, forbidden, invalid, missing, unimplemented

FORBIDDEN_COLLECTIONS = {"aibot_chunks", "aibot_onsite", "onsite_images"}
ALLOWED_COLLECTIONS = {"pucaibot_chunks", "pucaibot_onsite_images"}
FORBIDDEN_SCHEMA = ("puc_aibot", "puc_aibot_onsite")


class Store:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.users: dict[str, dict] = {}
        self.hashes: dict[str, dict] = {}
        self.lists: dict[str, list] = {}
        self.documents: dict[str, dict] = {}
        self.chunks: dict[tuple, dict] = {}
        self.tags: dict[int, dict] = {}
        self.doc_tags: dict[str, set] = {}
        self.tag_seq = 1
        self.images: dict[str, dict] = {}
        self.catalog_options: list[dict] = []
        self.catalog_tags: list[dict] = [{"tag_type": "服务", "value": ""}, {"tag_type": "业务", "value": ""}]
        self.pack_jobs: dict[str, dict] = {}
        self.cleanup: list[dict] = []
        self.servers: dict[str, dict] = {}
        self.ssh = {
            "username": "",
            "password": "",
            "port": 22,
            "timeout_seconds": 15,
            "remote_package_root": "/home/dp/packages",
            "puc_dir_regex": "^PUC-[0-9]+$",
        }
        self.scans: dict[str, dict] = {}
        self.scan_results: list[dict] = []
        self.sim_sessions: dict[str, dict] = {}
        self.personal: dict[str, dict] = {}
        self.bots: dict[str, dict] = {}
        self.merges: list[dict] = []
        self.suggestions: dict[int, dict] = {}
        self.suggestion_seq = 1
        self.mcp_servers: dict[str, dict] = {}
        self.mcp_enabled = True
        self.memories: dict[tuple, dict] = {}
        self.sessions: dict[str, dict] = {}
        self.turns: dict[str, dict] = {}
        self.confirms: dict[str, dict] = {}
        self.attachments: dict[str, dict] = {}
        self.ftp: dict[str, bytes] = {}
        self.vectors: dict[str, dict[str, dict]] = {name: {} for name in ALLOWED_COLLECTIONS}

    def exec(self, op: str, payload: dict, txn: bool = False) -> Any:
        self._reject_names(op, payload)
        name = "op_" + op.replace(".", "_")
        fn = getattr(self, name, None)
        if fn is None:
            raise unimplemented(op)
        with self.lock:
            return fn(payload or {})

    def _reject_names(self, op: str, payload: dict) -> None:
        blob = op + json.dumps(payload or {})
        for item in FORBIDDEN_SCHEMA:
            if item in blob:
                raise forbidden(f"拒绝现网 schema {item}")
        collection = (payload or {}).get("collection", "")
        if collection in FORBIDDEN_COLLECTIONS:
            raise forbidden(f"拒绝现网集合 {collection}")

    def check_all(self) -> list[dict]:
        return [
            {"name": name, "status": "up", "message": "memory"}
            for name in ("postgres", "redis", "milvus", "qdrant", "ftp")
        ]

    # --- iam ---
    def op_iam_users_get_by_username(self, p):
        for row in self.users.values():
            if row["username"] == p.get("username"):
                return row
        return None

    def op_iam_users_list(self, p):
        rows = self.users.values()
        if "id" in p:
            rows = [row for row in rows if row["id"] == p["id"]]
        return [
            {"id": row["id"], "username": row["username"],
             "display_name": row.get("display_name") or row["username"], "role": row["role"]}
            for row in sorted(rows, key=lambda row: (row["username"].casefold(), row["id"]))
        ]

    def op_iam_users_insert(self, p):
        if any(row["username"] == p["username"] for row in self.users.values()):
            raise conflict("用户已存在")
        row = dict(p)
        row.setdefault("id", uuid.uuid4().hex)
        self.users[row["id"]] = row
        return row

    def op_iam_users_update_password(self, p):
        row = self.users.get(p["id"])
        if not row:
            raise missing("用户不存在")
        row["password_hash"] = p["password_hash"]
        return {"ok": True}

    def op_iam_users_update_display(self, p):
        # author:AI_orion Jenkins 再次登录时回写显示名，不改角色
        row = self.users.get(p["id"])
        if not row:
            raise missing("用户不存在")
        row["display_name"] = p["display_name"]
        return row

    def op_redis_hgetall(self, p):
        item = self._live_hash(p["key"])
        return None if item is None else item["fields"]

    def op_redis_hset(self, p):
        item = self.hashes.setdefault(p["key"], {"fields": {}, "expire_at": 0})
        item["fields"].update({k: str(v) for k, v in p.get("fields", {}).items()})
        if p.get("ttl"):
            item["expire_at"] = time.time() + int(p["ttl"])
        return {"ok": True}

    def op_redis_del(self, p):
        self.hashes.pop(p["key"], None)
        self.lists.pop(p["key"], None)
        return {"ok": True}

    def op_redis_expire(self, p):
        item = self.hashes.get(p["key"])
        if item:
            item["expire_at"] = time.time() + int(p["ttl"])
        return {"ok": True}

    def op_redis_scan(self, p):
        prefix = p.get("prefix", "")
        now = time.time()
        keys = []
        for key, item in list(self.hashes.items()):
            if item["expire_at"] and item["expire_at"] < now:
                self.hashes.pop(key, None)
                continue
            if key.startswith(prefix):
                keys.append(key)
        return {"keys": keys}

    def op_redis_setnx(self, p):
        key = p["key"]
        item = self._live_hash(key)
        if item is not None:
            return {"ok": False}
        self.hashes[key] = {"fields": {"lock": "1"}, "expire_at": time.time() + int(p.get("ttl", 50))}
        return {"ok": True}

    def op_redis_list_append(self, p):
        self.lists.setdefault(p["key"], []).append(p["value"])
        return {"ok": True}

    def op_redis_list_get(self, p):
        return {"items": list(self.lists.get(p["key"], []))}

    def op_redis_list_set(self, p):
        self.lists[p["key"]] = list(p.get("items", []))
        return {"ok": True}

    def _live_hash(self, key: str):
        item = self.hashes.get(key)
        if not item:
            return None
        if item["expire_at"] and item["expire_at"] < time.time():
            self.hashes.pop(key, None)
            return None
        return item

    # --- knowledge ---
    def op_knowledge_documents_list(self, p):
        rows = list(self.documents.values())
        if p.get("kind"):
            rows = [r for r in rows if r["kind"] == p["kind"]]
        if p.get("filename"):
            rows = [r for r in rows if p["filename"] in r["filename"]]
        if p.get("sim_tool_id"):
            rows = [r for r in rows if p["sim_tool_id"] in r.get("sim_tool_ids", [])]
        rows.sort(key=lambda r: r.get("uploaded_at", ""), reverse=True)
        return {"items": rows, "total": len(rows)}

    def op_knowledge_documents_get(self, p):
        return self.documents.get(p["id"])

    def op_knowledge_documents_find_by_filename(self, p):
        return [r for r in self.documents.values() if r["filename"] == p["filename"]]

    def op_knowledge_documents_upsert(self, p):
        self.documents[p["id"]] = p
        self.doc_tags.setdefault(p["id"], set())
        return p

    def op_knowledge_documents_update(self, p):
        row = self.documents.get(p["id"])
        if not row:
            raise missing("文档不存在")
        row.update(p["fields"])
        return row

    def op_knowledge_documents_delete(self, p):
        self.documents.pop(p["id"], None)
        self.doc_tags.pop(p["id"], None)
        self.chunks = {k: v for k, v in self.chunks.items() if k[0] != p["id"]}
        return {"ok": True}

    def op_knowledge_chunks_replace(self, p):
        doc_id = p["document_id"]
        self.chunks = {k: v for k, v in self.chunks.items() if k[0] != doc_id}
        for chunk in p.get("chunks", []):
            self.chunks[(doc_id, chunk["ordinal"])] = chunk
        return {"count": len(p.get("chunks", []))}

    def op_knowledge_chunks_list(self, p):
        rows = [v for k, v in self.chunks.items() if k[0] == p["document_id"]]
        rows.sort(key=lambda r: r["ordinal"])
        return {"items": rows}

    def op_knowledge_tags_list(self, p):
        items = []
        for tag in self.tags.values():
            count = sum(1 for ids in self.doc_tags.values() if tag["id"] in ids)
            items.append({**tag, "doc_count": count})
        return {"items": items}

    def op_knowledge_tags_create(self, p):
        if any(t["name"] == p["name"] for t in self.tags.values()):
            raise conflict("标签已存在")
        row = {"id": self.tag_seq, "name": p["name"], "created_by": p.get("created_by", "")}
        self.tag_seq += 1
        self.tags[row["id"]] = row
        return row

    def op_knowledge_tags_delete(self, p):
        tag_id = int(p["id"])
        if tag_id not in self.tags:
            raise missing("标签不存在")
        cleared = 0
        for ids in self.doc_tags.values():
            if tag_id in ids:
                ids.remove(tag_id)
                cleared += 1
        self.tags.pop(tag_id)
        return {"ok": True, "id": tag_id, "cleared_doc_count": cleared}

    def op_knowledge_document_tags_replace(self, p):
        ids = {int(i) for i in p.get("tag_ids", [])}
        for tag_id in ids:
            if tag_id not in self.tags:
                raise invalid("标签不存在")
        self.doc_tags[p["document_id"]] = ids
        return {"ok": True}

    def op_knowledge_document_tags_list(self, p):
        ids = self.doc_tags.get(p["document_id"], set())
        return {"items": [self.tags[i] for i in ids if i in self.tags]}

    def op_knowledge_chunks_search(self, p):
        return {"items": self.search_chunks(p.get("query", ""), int(p.get("top_k") or 4), p.get("kind", ""))}

    def search_chunks(self, query: str, top_k: int, kind: str = "") -> list[dict]:
        phrase = query.strip().casefold()
        if not phrase:
            return []
        scored = []
        for chunk in self.chunks.values():
            if kind and chunk.get("kind") != kind:
                continue
            text = (chunk.get("text") or "").casefold()
            score = text.count(phrase)
            if score:
                scored.append((score, chunk))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [dict(chunk, score=score) for score, chunk in scored[:top_k]]

    # --- onsite ---
    def op_onsite_images_list(self, p):
        rows = list(self.images.values())
        for key in ("project", "site_version"):
            if p.get(key):
                rows = [r for r in rows if r.get(key) == p[key]]
        return {"items": rows, "total": len(rows)}

    def op_onsite_images_get(self, p):
        return self.images.get(p["filename"])

    def op_onsite_images_upsert(self, p):
        self.images[p["filename"]] = p
        return p

    def op_onsite_images_delete(self, p):
        row = self.images.pop(p["filename"], None)
        return {"ok": row is not None}

    def op_onsite_images_filenames(self, p):
        return {"names": list(self.images)}

    def op_onsite_catalog_get(self, p):
        return {"options": self.catalog_options, "tags": self.catalog_tags}

    def op_onsite_catalog_apply(self, p):
        kind = p["kind"]
        field, value = p.get("field", ""), p.get("value", "")
        if kind == "option":
            self.catalog_options.append({"field": field, "value": value})
        elif kind == "option_delete":
            self.catalog_options = [r for r in self.catalog_options if not (r["field"] == field and r["value"] == value)]
        elif kind == "tag_type":
            if not any(r["tag_type"] == value and r["value"] == "" for r in self.catalog_tags):
                self.catalog_tags.append({"tag_type": value, "value": ""})
        elif kind == "tag_type_delete":
            self.catalog_tags = [r for r in self.catalog_tags if r["tag_type"] != value]
        elif kind == "tag_value":
            self.catalog_tags.append({"tag_type": field, "value": value})
        elif kind == "tag_value_delete":
            self.catalog_tags = [r for r in self.catalog_tags if not (r["tag_type"] == field and r["value"] == value)]
        else:
            raise invalid("未知目录操作")
        return self.op_onsite_catalog_get({})

    def op_onsite_packs_insert(self, p):
        self.pack_jobs[p["id"]] = p
        return p

    def op_onsite_packs_update(self, p):
        row = self.pack_jobs.get(p["id"])
        if not row:
            raise missing("任务不存在")
        row.update(p["fields"])
        return row

    def op_onsite_packs_get(self, p):
        return self.pack_jobs.get(p["id"])

    def op_onsite_cleanup_insert(self, p):
        self.cleanup.append(p)
        return {"ok": True}

    # --- version ---
    def op_version_servers_list(self, p):
        return {"items": list(self.servers.values())}

    def op_version_servers_upsert(self, p):
        self.servers[p["ip"]] = p
        return p

    def op_version_servers_delete(self, p):
        self.servers.pop(p["ip"], None)
        return {"ok": True}

    def op_version_ssh_get(self, p):
        return dict(self.ssh)

    def op_version_ssh_put(self, p):
        self.ssh.update(p)
        return dict(self.ssh)

    def op_version_scans_insert(self, p):
        self.scans[p["id"]] = p
        return p

    def op_version_scans_update(self, p):
        row = self.scans[p["id"]]
        row.update(p["fields"])
        return row

    def op_version_scans_fail_running(self, p):
        count = 0
        message = str(p.get("message") or "")
        finished = str(p.get("finished_at") or "")
        for row in self.scans.values():
            if row.get("status") != "running":
                continue
            row["status"] = "failed"
            row["message"] = message
            row["finished_at"] = finished
            count += 1
        return {"count": count}

    def op_version_scans_get(self, p):
        if p.get("id") in (None, "", "latest"):
            if not self.scans:
                return None
            return max(self.scans.values(), key=lambda r: r.get("started_at", ""))
        return self.scans.get(p["id"])

    def op_version_results_upsert(self, p):
        self.scan_results = [r for r in self.scan_results if not (r["scan_id"] == p["scan_id"] and r["ip"] == p["ip"])]
        self.scan_results.append(p)
        return p

    def op_version_results_list(self, p):
        return {"items": [r for r in self.scan_results if r["scan_id"] == p["scan_id"]]}

    # --- sim ---
    def op_sim_sessions_list(self, p):
        rows = list(self.sim_sessions.values())
        if p.get("owner_id"):
            rows = [r for r in rows if r["owner_id"] == p["owner_id"]]
        if p.get("status"):
            rows = [r for r in rows if r["status"] == p["status"]]
        return {"items": rows}

    def op_sim_sessions_get(self, p):
        return self.sim_sessions.get(p["id"])

    def op_sim_sessions_allocate(self, p):
        used = {r["port"] for r in self.sim_sessions.values() if r["status"] in ("starting", "running")}
        if p["port"] in used:
            raise conflict("端口已被占用")
        self.sim_sessions[p["id"]] = p
        return p

    def op_sim_sessions_update(self, p):
        row = self.sim_sessions[p["id"]]
        row.update(p["fields"])
        return row

    # --- notes ---
    def op_note_personal_list(self, p):
        rows = list(self.personal.values())
        if p.get("owner_id"):
            rows = [r for r in rows if r["owner_id"] == p["owner_id"]]
        if p.get("merge_status"):
            rows = [r for r in rows if r["merge_status"] == p["merge_status"]]
        if p.get("q"):
            rows = [r for r in rows if p["q"] in r["title"] or p["q"] in r["content"]]
        return {"items": rows, "total": len(rows)}

    def op_note_personal_get(self, p):
        return self.personal.get(p["id"])

    def op_note_personal_insert(self, p):
        self.personal[p["id"]] = p
        return p

    def op_note_personal_update(self, p):
        row = self.personal.get(p["id"])
        if not row:
            raise missing("笔记不存在")
        row.update(p["fields"])
        return row

    def op_note_personal_delete(self, p):
        if p["id"] not in self.personal:
            raise missing("笔记不存在")
        self.personal.pop(p["id"])
        return {"ok": True}

    def op_note_bot_list(self, p):
        return {"items": list(self.bots.values()), "total": len(self.bots)}

    def op_note_bot_get(self, p):
        return self.bots.get(p["id"])

    def op_note_bot_insert(self, p):
        self.bots[p["id"]] = p
        return p

    def op_note_bot_update(self, p):
        row = self.bots[p["id"]]
        row.update(p["fields"])
        return row

    def op_note_bot_delete(self, p):
        self.bots.pop(p["id"], None)
        return {"ok": True}

    def op_note_bot_ensure_system(self, p):
        for row in self.bots.values():
            if row.get("system_key") == "code_background":
                return row
        row = dict(p)
        self.bots[row["id"]] = row
        return row

    def op_note_merges_upsert(self, p):
        self.merges = [r for r in self.merges if not (r["bot_note_id"] == p["bot_note_id"] and r["personal_note_id"] == p["personal_note_id"])]
        self.merges.append(p)
        return p

    # --- suggestion ---
    def op_suggestion_list(self, p):
        rows = list(self.suggestions.values())
        rows.sort(key=lambda r: (r["status"] != "pending", r["updated_at"]), reverse=False)
        rows.sort(key=lambda r: r["updated_at"], reverse=True)
        rows.sort(key=lambda r: r["status"] != "pending")
        return {"items": rows, "total": len(rows)}

    def op_suggestion_insert(self, p):
        row = dict(p)
        row["id"] = self.suggestion_seq
        self.suggestion_seq += 1
        self.suggestions[row["id"]] = row
        return row

    def op_suggestion_get(self, p):
        return self.suggestions.get(int(p["id"]))

    def op_suggestion_update(self, p):
        row = self.suggestions.get(int(p["id"]))
        if not row:
            raise missing("建议不存在")
        row.update(p["fields"])
        return row

    def op_suggestion_delete(self, p):
        if int(p["id"]) not in self.suggestions:
            raise missing("建议不存在")
        self.suggestions.pop(int(p["id"]))
        return {"ok": True}

    # --- mcp / memory / agent ---
    def op_mcp_servers_replace_all(self, p):
        self.mcp_servers = {row["name"]: row for row in p.get("servers", [])}
        self.mcp_enabled = bool(p.get("enabled", True))
        return {"ok": True}

    def op_mcp_servers_list(self, p):
        return {"enabled": self.mcp_enabled, "items": list(self.mcp_servers.values())}

    def op_memory_user_get(self, p):
        return self.memories.get((p["user_id"], p["agent"]))

    def op_memory_user_upsert(self, p):
        self.memories[(p["user_id"], p["agent"])] = p
        return p

    def op_agent_sessions_insert(self, p):
        self.sessions[p["id"]] = p
        return p

    def op_agent_sessions_list(self, p):
        rows = [r for r in self.sessions.values() if r["owner_id"] == p["owner_id"] and r["agent"] == p["agent"]]
        rows.sort(key=lambda r: r.get("updated_at", ""), reverse=True)
        return {"items": rows, "total": len(rows)}

    def op_agent_sessions_get(self, p):
        return self.sessions.get(p["id"])

    def op_agent_sessions_delete(self, p):
        self.sessions.pop(p["id"], None)
        self.turns = {k: v for k, v in self.turns.items() if v["session_id"] != p["id"]}
        return {"ok": True}

    def op_agent_sessions_update(self, p):
        self.sessions[p["id"]].update(p["fields"])
        return self.sessions[p["id"]]

    def op_agent_turns_insert(self, p):
        self.turns[p["id"]] = p
        return p

    def op_agent_turns_update(self, p):
        self.turns[p["id"]].update(p["fields"])
        return self.turns[p["id"]]

    def op_agent_turns_list(self, p):
        rows = [r for r in self.turns.values() if r["session_id"] == p["session_id"]]
        rows.sort(key=lambda r: r.get("created_at", ""))
        return {"items": rows}

    def op_agent_turns_fail_running(self, p):
        count = 0
        for row in self.turns.values():
            if row["status"] == "running" and row["role"] == "assistant":
                row["status"] = "failed"
                row["text"] = (row.get("text") or "") + "\n服务重启，本轮中断"
                count += 1
        return {"count": count}

    def op_agent_confirms_insert(self, p):
        self.confirms[p["id"]] = p
        return p

    def op_agent_confirms_get(self, p):
        return self.confirms.get(p["id"])

    def op_agent_confirms_update(self, p):
        self.confirms[p["id"]].update(p["fields"])
        return self.confirms[p["id"]]

    def op_agent_attachments_insert(self, p):
        self.attachments[p["id"]] = p
        return p

    def op_agent_attachments_get(self, p):
        return self.attachments.get(p["id"])

    def ftp_put(self, key: str, blob: bytes) -> None:
        if any(name in key for name in FORBIDDEN_SCHEMA):
            raise forbidden("拒绝现网路径")
        with self.lock:
            self.ftp[key] = blob

    def ftp_get(self, key: str) -> bytes:
        with self.lock:
            if key not in self.ftp:
                raise missing("文件不存在")
            return self.ftp[key]

    def ftp_delete(self, key: str) -> None:
        with self.lock:
            self.ftp.pop(key, None)

    def replace_vectors(self, collection: str, doc_id: str, filename: str, items: list[dict]) -> int:
        self._check_collection(collection)
        with self.lock:
            bucket = self.vectors[collection]
            if doc_id:
                for pk in [k for k, v in bucket.items() if v.get("doc_id") == doc_id]:
                    bucket.pop(pk, None)
            if filename:
                bucket.pop(filename, None)
            for item in items:
                bucket[item["pk"]] = item
            return len(items)

    def search_vectors(self, collection: str, query_text: str, top_k: int, kind: str = "") -> list[dict]:
        self._check_collection(collection)
        with self.lock:
            scored = []
            for item in self.vectors[collection].values():
                if kind and item.get("kind") not in ("", kind):
                    continue
                text = (item.get("text") or "") + (item.get("filename") or "")
                score = 1.0 if query_text and query_text.lower() in text.lower() else 0.0
                if score:
                    scored.append(dict(item, score=score))
            return scored[:top_k]

    def delete_vectors(self, collection: str, doc_id: str, filename: str) -> None:
        self._check_collection(collection)
        with self.lock:
            bucket = self.vectors[collection]
            if doc_id:
                for pk in [k for k, v in bucket.items() if v.get("doc_id") == doc_id]:
                    bucket.pop(pk, None)
            if filename:
                bucket.pop(filename, None)

    def _check_collection(self, collection: str) -> None:
        if collection in FORBIDDEN_COLLECTIONS:
            raise forbidden(f"拒绝现网集合 {collection}")
        if collection not in ALLOWED_COLLECTIONS:
            raise invalid(f"未知集合 {collection}")


STORE = Store()
