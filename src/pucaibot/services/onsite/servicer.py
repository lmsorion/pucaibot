from __future__ import annotations

import json
import secrets
import uuid
from datetime import datetime, timezone

import grpc

from pucaibot.common.dc import exec_op, ftp_put
from pucaibot.common.errors import AppError, conflict, invalid, missing, too_large
from pucaibot.common.rpc import guard, read_client_stream, user_from_context
from pucaibot.pb.onsite.v1 import onsite_pb2, onsite_pb2_grpc

EXTS = (".tar.gz", ".tgz", ".zip", ".tar", ".iso")
MAX = 8 * 1024 ** 3


def _json(obj):
    return onsite_pb2.Json(payload=json.dumps(obj, ensure_ascii=False, default=str))


def _view(row: dict) -> dict:
    return {**row, "download_url": f"/api/v1/onsite/images/file?name={row['filename']}"}


def _memory_note(row: dict) -> dict:
    # author:AI_orion 上传记录是平铺字段，改说明时先收成和现网一样的说明
    raw = row.get("note")
    if isinstance(raw, dict):
        return raw
    tags = row.get("tags") if isinstance(row.get("tags"), dict) else {}
    note = {
        "项目": row.get("project") or "",
        "现场版本": row.get("site_version") or "",
        "描述": row.get("description") or "",
        "补充": raw if isinstance(raw, str) else "",
        "操作时间": row.get("op_time") or "",
        "guid": row.get("guid") or "",
        "标签": tags,
    }
    if row.get("operator"):
        note["操作人"] = row.get("operator")
    return note


def _memory_update(name: str, incoming: dict) -> dict:
    from pucaibot.services.onsite.live import image_name, merge_image_note, missing_note_parts

    filename = image_name(name)
    old = exec_op("onsite.images.get", {"filename": filename})
    if not old:
        raise missing("镜像不存在")
    note = merge_image_note(_memory_note(old), incoming)
    miss = missing_note_parts(note)
    if miss:
        raise invalid("请选择必填项：" + "、".join(miss))
    row = dict(old)
    row.update(
        {
            "project": note.get("项目") or "",
            "site_version": note.get("现场版本") or "",
            "description": note.get("描述") or "",
            "note": note,
            "op_time": note.get("操作时间") or row.get("op_time") or "",
            "guid": note.get("guid") or row.get("guid") or "",
            "tags": note.get("标签") or {},
            "operator": note.get("操作人") or row.get("operator") or "",
        }
    )
    exec_op("onsite.images.upsert", row)
    return {"ok": True, "image": {"filename": filename, "note": note}}


def _memory_delete(names) -> dict:
    # author:AI_orion 没有现网 FTP 时，删内存目录和本机对象，测试与离线模式走这里
    from pucaibot.services.frs import ftp as frs_ftp
    from pucaibot.services.onsite.files import image_ftp_key
    from pucaibot.services.onsite.live import batch_names

    deleted: list[str] = []
    missing_names: list[str] = []
    for name in batch_names(names):
        row = exec_op("onsite.images.delete", {"filename": name}) or {}
        if not row.get("ok"):
            missing_names.append(name)
            continue
        frs_ftp.remove(image_ftp_key(name))
        frs_ftp.remove(image_ftp_key(name) + ".note.json")
        deleted.append(name)
    return {"ok": True, "deleted": deleted, "missing": missing_names, "count": len(deleted)}


class OnsiteServicer(onsite_pb2_grpc.OnsiteServicer):
    def ListImages(self, request, context):
        body = json.loads(request.payload or "{}")
        def run():
            # author:AI_orion 现网配置在时由本服务读 FTP 说明；否则仍走内存目录
            from pucaibot.services.onsite import live

            if live.available():
                return _json(live.list_page(body))
            found = exec_op("onsite.images.list", body) or {"items": [], "total": 0}
            catalog = exec_op("onsite.catalog.get", {}) or {}
            items = [_view(r) for r in found["items"]]
            return _json({"items": items, "images": items, "total": found["total"], "total_files": found["total"], "page": 1, "page_size": 20, "pages": 1, "options": catalog})
        return guard(context, run)

    def ListFilenames(self, request, context):
        body = json.loads(request.payload or "{}")
        def run():
            from pucaibot.services.onsite import live

            if live.available():
                return _json(live.filenames(body))
            return _json(exec_op("onsite.images.filenames", {}) or {"names": [], "total": 0, "truncated": False})
        return guard(context, run)

    def CreateImage(self, request_iterator, context):
        user = user_from_context(context)
        def run():
            note, blob = read_client_stream(request_iterator)
            meta = json.loads(note.payload or "{}")
            name = (meta.get("filename") or "").replace("\\", "/").split("/")[-1]
            if any(ch in name for ch in '<>:"|?*') or ".." in name or not name:
                raise invalid("文件名不合法")
            if not any(name.lower().endswith(ext) for ext in EXTS):
                raise invalid("后缀不允许")
            if not blob or len(blob) > MAX:
                raise too_large("文件过大") if blob else invalid("文件不能为空")
            missing_fields = [k for k, v in (("项目", meta.get("project")), ("现场版本", meta.get("site_version"))) if not v]
            tags = meta.get("tags") or {}
            for kind in ("服务", "业务"):
                if not tags.get(kind):
                    missing_fields.append(kind)
            if missing_fields:
                raise invalid("请选择必填项：" + "、".join(missing_fields))
            old = exec_op("onsite.images.get", {"filename": name})
            if old and not meta.get("replace"):
                raise conflict("已存在同名文件，请修改文件名后再上传")
            guid = (old or {}).get("guid") or "".join(secrets.choice("0123456789abcdefghijklmnopqrstuvwxyz") for _ in range(20))
            row = {
                "filename": name,
                "guid": guid,
                "bytes": len(blob),
                "project": meta.get("project"),
                "site_version": meta.get("site_version"),
                "description": meta.get("description") or (old or {}).get("description", ""),
                "note": meta.get("note") or "",
                "op_time": meta.get("op_time") or datetime.now(timezone.utc).isoformat(),
                "operator": user.get("display_name") or user.get("username"),
                "tags": {**tags, "操作人": [user.get("display_name") or user.get("username")]},
                "ftp_key": f"onsite-images/{name}",
                "index_status": "indexed",
                "uploaded_by": user.get("id"),
                "uploaded_at": datetime.now(timezone.utc).isoformat(),
            }
            ftp_put(row["ftp_key"], blob)
            exec_op("onsite.images.upsert", row)
            return _json({"image": _view(row)})
        return guard(context, run)

    def UpdateCatalog(self, request, context):
        return guard(context, lambda: _json(exec_op("onsite.catalog.apply", json.loads(request.payload or "{}"))))

    def DeleteImage(self, request, context):
        def run():
            from pucaibot.services.onsite import live

            name = str(request.name or "")
            if live.available():
                if not live.delete_image(name):
                    raise missing("镜像不存在")
                return _json({"ok": True, "filename": name})
            data = _memory_delete([name])
            if not data["deleted"]:
                raise missing("镜像不存在")
            return _json({"ok": True, "filename": data["deleted"][0]})

        return guard(context, run)

    def Search(self, request, context):
        body = json.loads(request.payload or "{}")
        def run():
            rows = (exec_op("onsite.images.list", {}) or {"items": []})["items"]
            q = (body.get("query") or "").lower()
            items = [r for r in rows if q in json.dumps(r, ensure_ascii=False).lower()]
            return _json({"query": body.get("query"), "items": items, "total_matched": len(items)})
        return guard(context, run)

    def GetImages(self, request, context):
        def run():
            names = json.loads(request.payload or "{}").get("names") or []
            items, missing_names = [], []
            for name in names:
                row = exec_op("onsite.images.get", {"filename": name})
                if row:
                    items.append(_view(row))
                else:
                    missing_names.append(name)
            return _json({"items": items, "missing": missing_names})
        return guard(context, run)

    def StartPack(self, request, context):
        user = user_from_context(context)

        def run():
            from pucaibot.services.onsite import pack

            body = json.loads(request.payload or "{}")
            return _json(pack.start(body.get("names") or [], user.get("id") or "", str(body.get("guid") or "")))

        return guard(context, run)

    def PrepareImageDownload(self, request, context):
        user = user_from_context(context)

        def run():
            from pucaibot.services.onsite import files

            return _json(files.prepare_download(user, json.loads(request.payload or "{}")))

        return guard(context, run)

    def PrepareImageUpload(self, request, context):
        user = user_from_context(context)

        def run():
            from pucaibot.services.onsite import files

            return _json(files.prepare_upload(user, json.loads(request.payload or "{}")))

        return guard(context, run)

    def ImageUploadStatus(self, request, context):
        user = user_from_context(context)

        def run():
            from pucaibot.services.onsite import files

            body = json.loads(request.payload or "{}")
            return _json(files.upload_status(user, str(body.get("guid") or "")))

        return guard(context, run)

    def CommitImageUpload(self, request, context):
        def run():
            from pucaibot.services.onsite import files

            body = json.loads(request.payload or "{}")
            return _json(files.commit_upload(str(body.get("guid") or "")))

        return guard(context, run)

    def PrepareExport(self, request, context):
        user = user_from_context(context)

        def run():
            import tempfile
            from pathlib import Path

            from pucaibot.services.onsite import export, files

            body = json.loads(request.payload or "{}")
            guid = str(body.get("guid") or "").strip()
            if not guid:
                raise invalid("缺少消息编号")
            blob, filename = export.xlsx_bytes(body)
            root = Path(tempfile.mkdtemp(prefix="pucaibot-export-"))
            path = root / filename
            path.write_bytes(blob)
            try:
                return _json(files.stage_generated(user, guid, filename, path))
            finally:
                import shutil

                shutil.rmtree(root, ignore_errors=True)

        return guard(context, run)

    def GetPack(self, request, context):
        def run():
            from pucaibot.services.onsite import pack

            return _json(pack.get(request.id))

        return guard(context, run)

    def Export(self, request, context):
        from pucaibot.common.rpc import iter_chunks
        yield from iter_chunks(b"filename\n", content_type="application/vnd.ms-excel", filename="onsite-images.xlsx")

    def GetImageFile(self, request, context):
        from pucaibot.common.rpc import abort
        from pucaibot.pb.common.v1 import common_pb2
        from pucaibot.services.onsite import live

        if live.available():
            try:
                filename, total, chunks = live.iter_image(request.name)
                first = True
                offset = 0
                for piece in chunks:
                    yield common_pb2.ByteChunk(
                        data=piece,
                        offset=offset,
                        content_type="application/octet-stream" if first else "",
                        filename=filename if first else "",
                        total=total if first else 0,
                    )
                    first = False
                    offset += len(piece)
            except AppError as err:
                abort(context, err)
            return
        from pucaibot.common.dc import ftp_get
        from pucaibot.common.rpc import iter_chunks

        blob = ftp_get(f"onsite-images/{request.name}")
        yield from iter_chunks(blob, filename=request.name)

    def GetPackFile(self, request, context):
        from pucaibot.common.errors import AppError
        from pucaibot.common.rpc import abort
        from pucaibot.pb.common.v1 import common_pb2
        from pucaibot.services.onsite import live, pack

        if not live.available():
            return
        try:
            path, filename = pack.file_of(request.id)
        except AppError as err:
            abort(context, err)
            return
        total = path.stat().st_size
        first = True
        offset = 0
        with path.open("rb") as handle:
            while True:
                piece = handle.read(1024 * 1024)
                if not piece and not first:
                    break
                yield common_pb2.ByteChunk(
                    data=piece,
                    offset=offset,
                    content_type="application/zip" if first else "",
                    filename=filename if first else "",
                    total=total if first else 0,
                )
                first = False
                offset += len(piece)
                if not piece:
                    break

    def UpdateImage(self, request, context):
        def run():
            from pucaibot.services.onsite import live

            body = json.loads(request.payload or "{}")
            name = str(body.get("name") or body.get("filename") or "")
            incoming = body.get("note") if isinstance(body.get("note"), dict) else body
            if live.available():
                return _json(live.update_note(name, incoming))
            return _json(_memory_update(name, incoming))

        return guard(context, run)

    def DeleteImages(self, request, context):
        def run():
            from pucaibot.services.onsite import live

            names = json.loads(request.payload or "{}").get("names")
            if live.available():
                return _json(live.delete_images(names))
            return _json(_memory_delete(names))

        return guard(context, run)

    def Reindex(self, request, context):
        return _json({"indexed": 0})


def register(server: grpc.Server) -> None:
    onsite_pb2_grpc.add_OnsiteServicer_to_server(OnsiteServicer(), server)
