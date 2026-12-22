"""author:AI_orion 镜像文件的申请、打包结果和上传入库。文件字节不经过 has。"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from pucaibot.common.dc import exec_op, publish
from pucaibot.common.errors import conflict, invalid, missing
from pucaibot.common.tickets import get, put
from pucaibot.services.frs import client as frs
from pucaibot.services.onsite import live

EXTS = (".tar.gz", ".tgz", ".zip", ".tar", ".iso")
_TTL = 1800


def ftp_root() -> str:
    if live.available():
        return live.ftp_dir().strip("/")
    return "onsite-images"


def image_ftp_key(name: str) -> str:
    return ftp_root() + "/" + name


def _safe_name(name: str) -> str:
    filename = str(name or "").replace("\\", "/").split("/")[-1].strip()
    if not filename or filename in {".", ".."} or ".." in filename or any(ch in filename for ch in '<>:"|?*'):
        raise invalid("文件名不合法")
    if not any(filename.lower().endswith(ext) for ext in EXTS):
        raise invalid("后缀不允许")
    return filename


def _exists(name: str) -> bool:
    if live.available():
        return any(str(item.get("filename") or "").lower() == name.lower() for item in live.load_items())
    return bool(exec_op("onsite.images.get", {"filename": name}))


def _guid(body: dict) -> str:
    guid = str(body.get("guid") or "").strip()
    if not guid:
        raise invalid("缺少消息编号")
    return guid


def prepare_download(user: dict, body: dict) -> dict:
    guid = _guid(body)
    name = _safe_name(body.get("name") or body.get("filename"))
    if not _exists(name):
        raise missing("镜像文件不存在")
    return frs.prepare_download(user.get("id") or "", guid, image_ftp_key(name), name)


def _operator_label(user: dict) -> str:
    # author:AI_orion 与旧站一样写成工号加中文名，检索按这个标签匹配
    uid = str(user.get("username") or "").strip()
    zh = str(user.get("display_name") or "").strip()
    if uid.isdigit() and zh and not zh.startswith(uid):
        return uid + " " + zh
    return zh or uid


def _replace_name(body: dict) -> str:
    raw = str(body.get("replace_name") or "").strip()
    if not raw:
        return ""
    return _safe_name(raw)


def prepare_upload(user: dict, body: dict) -> dict:
    guid = _guid(body)
    name = _safe_name(body.get("filename"))
    project = str(body.get("project") or "").strip()
    site_version = str(body.get("site_version") or "").strip()
    tags = body.get("tags") if isinstance(body.get("tags"), dict) else {}
    replace = bool(body.get("replace"))
    # author:AI_orion 更换时新文件名不同就改名入库；同名才覆盖原来的文件
    previous = _replace_name(body) if replace else ""
    same = bool(previous) and previous.lower() == name.lower()
    if same:
        name = previous
        previous = ""
    exists = _exists(name)
    renaming = bool(previous)
    if renaming:
        if not _exists(previous):
            raise missing("要更换的镜像不存在")
        if exists:
            raise conflict("已存在同名文件，请修改文件名后再上传")
    elif exists and not replace:
        raise conflict("已存在同名文件，请修改文件名后再上传")
    if not ((replace and exists) or renaming):
        missing_fields = []
        if not project:
            missing_fields.append("项目")
        if not site_version:
            missing_fields.append("现场版本")
        for kind in ("服务", "业务"):
            if not tags.get(kind):
                missing_fields.append(kind)
        if missing_fields:
            raise invalid("请选择必填项：" + "、".join(missing_fields))
    payload = {
        "filename": name,
        "entry_guid": str(body.get("entry_guid") or "").strip(),
        "project": project,
        "site_version": site_version,
        "description": str(body.get("description") or ""),
        "note": str(body.get("note") or ""),
        "op_time": str(body.get("date") or body.get("op_time") or ""),
        "tags": tags,
        "replace": replace,
        "replace_name": previous,
        "operator": _operator_label(user),
        "uploaded_by": user.get("id") or "",
    }
    put(
        "frs:up:" + guid,
        {
            "user_id": user.get("id") or "",
            "service": "onsite-server",
            "filename": name,
            "ftp_key": image_ftp_key(name),
            "payload": payload,
            "status": "pending",
        },
        _TTL,
    )
    frs.allow_upload(guid)
    return {"ok": True, "guid": guid, "filename": name}


def upload_status(user: dict, guid: str) -> dict:
    row = get("frs:up:" + guid)
    if not row or row.get("user_id") != (user.get("id") or ""):
        raise missing("上传申请不存在或已过期")
    return {"ok": True, "guid": guid, "status": row.get("status") or "", "filename": row.get("filename") or "", "message": row.get("message") or ""}


def _existing_note(name: str) -> dict:
    # author:AI_orion 更换文件时按已入库的说明重新提交，不改描述和操作人
    key = str(name or "").lower()
    for item in live.load_items():
        if str(item.get("filename") or "").lower() != key:
            continue
        note = item.get("note")
        return dict(note) if isinstance(note, dict) else {}
    return {}


def _drop_replaced(previous: str) -> None:
    # author:AI_orion 换了文件名后丢掉旧包和旧说明，避免列表里留下同内容的两个名字
    exec_op("onsite.images.delete", {"filename": previous})
    from pucaibot.services.frs import ftp as frs_ftp

    frs_ftp.remove(image_ftp_key(previous))
    frs_ftp.remove(image_ftp_key(previous) + ".note.json")


def commit_upload(guid: str) -> dict:
    row = get("frs:up:" + guid)
    if not row:
        raise missing("上传申请不存在或已过期")
    if row.get("status") == "done":
        return {"ok": True, "guid": guid, "filename": row.get("filename") or ""}
    if row.get("status") != "stored":
        raise invalid("文件还没有写到 FTP")
    payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
    name = str(row.get("filename") or payload.get("filename") or "")
    tags = dict(payload.get("tags") or {})
    operator = str(payload.get("operator") or "").strip()
    if operator:
        tags["操作人"] = [operator]
    note = {
        "guid": payload.get("entry_guid") or "",
        "项目": payload.get("project") or "",
        "现场版本": payload.get("site_version") or "",
        "描述": payload.get("description") or "",
        "补充": payload.get("note") or "",
        "操作时间": payload.get("op_time") or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        "操作人": operator,
        "标签": tags,
    }
    previous = str(payload.get("replace_name") or "").strip()
    if previous.lower() == name.lower():
        previous = ""
    if live.available():
        if payload.get("replace"):
            note = _existing_note(previous or name) or note
        frs.put_object(image_ftp_key(name) + ".note.json", json.dumps(note, ensure_ascii=False).encode("utf-8"))
        live.save_note(name, note)
        if previous:
            live.delete_image(previous)
        else:
            live.invalidate()
    elif payload.get("replace") and exec_op("onsite.images.get", {"filename": previous or name}):
        old = exec_op("onsite.images.get", {"filename": previous or name}) or {}
        saved = dict(old)
        saved["filename"] = name
        saved["bytes"] = int(row.get("size") or old.get("bytes") or 0)
        saved["uploaded_at"] = datetime.now(timezone.utc).isoformat()
        saved["ftp_key"] = row.get("ftp_key") or image_ftp_key(name)
        exec_op("onsite.images.upsert", saved)
        if previous:
            _drop_replaced(previous)
    else:
        old = exec_op("onsite.images.get", {"filename": name}) or {}
        exec_op(
            "onsite.images.upsert",
            {
                "filename": name,
                "guid": payload.get("entry_guid") or old.get("guid") or guid,
                "bytes": int(row.get("size") or 0),
                "project": payload.get("project"),
                "site_version": payload.get("site_version"),
                "description": payload.get("description") or "",
                "note": payload.get("note") or "",
                "op_time": note["操作时间"],
                "operator": payload.get("operator") or "",
                "tags": {**(payload.get("tags") or {}), "操作人": [payload.get("operator") or ""]},
                "ftp_key": row.get("ftp_key"),
                "index_status": "indexed",
                "uploaded_by": payload.get("uploaded_by") or row.get("user_id") or "",
                "uploaded_at": datetime.now(timezone.utc).isoformat(),
            },
        )
    row["status"] = "done"
    put("frs:up:" + guid, row, _TTL)
    publish(str(row.get("user_id") or ""), "onsite.upload.done", {"guid": guid, "filename": name})
    return {"ok": True, "guid": guid, "filename": name}


def stage_generated(user: dict, guid: str, filename: str, path) -> dict:
    key = ftp_root() + "/_frs/" + guid + "/" + filename
    return frs.stage_file(user.get("id") or "", guid, filename, key, path)
