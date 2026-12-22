"""author:AI_orion 显式列出可授权的动作和只能由管理员执行的动作。"""
from __future__ import annotations

from dataclasses import asdict, dataclass

from pucaibot.common.errors import AppError, forbidden, invalid
from pucaibot.services.authorization import repo

AUTHORIZATION_MANAGE = "authorization.manage"
KNOWLEDGE_TAGS_MANAGE = "knowledge.tags.manage"
KNOWLEDGE_DOCUMENTS_DELETE = "knowledge.documents.delete"
KNOWLEDGE_DOCUMENTS_AUDIT = "knowledge.documents.audit"
KNOWLEDGE_DOCUMENTS_EDIT = "knowledge.documents.edit"
SIM_TAGS_MANAGE = "sim.tags.manage"
SIM_SESSIONS_MANAGE = "sim.sessions.manage"
VERSION_MANAGEMENT_CREATE = "version-management.create"
VERSION_BRANCH_CREATE = "version-management.branches.create"
VERSION_PROJECT_CREATE = "version-management.projects.create"
VERSION_BUILD_GUIDES_MANAGE = "version-management.build-guides.manage"
SUGGESTIONS_MANAGE = "suggestions.manage"
SYSTEM_SETTINGS_MANAGE = "system.settings.manage"
NOTES_MANAGE = "notes.manage"
AGENT_SESSIONS_MANAGE = "agent.sessions.manage"
MCP_CREDENTIALS_MANAGE = "mcp.credentials.manage"
MCP_OPERATIONS_MANAGE = "mcp.operations.manage"


@dataclass(frozen=True)
class Permission:
    key: str
    label: str
    description: str
    group: str
    delegable: bool


_PERMISSIONS = (
    Permission(KNOWLEDGE_TAGS_MANAGE, "管理知识标签", "创建和删除知识库公共标签。", "知识库", True),
    Permission(KNOWLEDGE_DOCUMENTS_AUDIT, "审核知识文档", "对知识文档执行审核操作。", "知识库", True),
    Permission(KNOWLEDGE_DOCUMENTS_EDIT, "编辑知识文档", "更新知识文档的用途和标签。", "知识库", True),
    Permission(KNOWLEDGE_DOCUMENTS_DELETE, "删除知识文档", "删除知识库中的文档。", "知识库", True),
    Permission(SIM_TAGS_MANAGE, "管理模拟工具标签", "维护公共标签和工具标签关联。", "模拟工具", True),
    Permission(SIM_SESSIONS_MANAGE, "管理模拟实例", "查看其他用户的模拟实例，以及关闭实例或延长使用时限。", "模拟工具", True),
    Permission(VERSION_MANAGEMENT_CREATE, "新建版本", "在版本管理中创建发布版本。", "交付运维", True),
    Permission(VERSION_BRANCH_CREATE, "新建主分支", "在版本与项目管理中创建主分支。", "交付运维", True),
    Permission(VERSION_PROJECT_CREATE, "新建项目", "在已有主分支下创建项目。", "交付运维", True),
    Permission(VERSION_BUILD_GUIDES_MANAGE, "维护分支与打包信息", "新增、修改和删除服务端分支和打包记录。", "交付运维", True),
    Permission(SUGGESTIONS_MANAGE, "管理用户建议", "审核和删除其他用户提交的建议。", "建议收集", True),
    Permission(AUTHORIZATION_MANAGE, "管理授权", "向账号授予或撤销业务权限，查看授权记录。", "系统管理", False),
    Permission(SYSTEM_SETTINGS_MANAGE, "管理系统设置", "读取和修改全局运行配置。", "系统管理", False),
    Permission(NOTES_MANAGE, "管理其他用户的笔记", "管理其他账号的笔记和公共笔记标签。", "个人数据", False),
    Permission(AGENT_SESSIONS_MANAGE, "管理其他用户的会话", "查看或管理其他账号的对话与任务上下文。", "个人数据", False),
    Permission(MCP_CREDENTIALS_MANAGE, "管理 MCP 配置和凭据", "配置 MCP 服务并核对已保存的凭据。", "MCP", False),
    Permission(MCP_OPERATIONS_MANAGE, "执行 MCP 管理操作", "连接或重连 MCP 服务并执行运维操作。", "MCP", False),
)
_KNOWN = {permission.key: permission for permission in _PERMISSIONS}
_DELEGABLE = frozenset(permission.key for permission in _PERMISSIONS if permission.delegable)


def definitions() -> list[dict]:
    return [asdict(permission) for permission in _PERMISSIONS]


def effective_permissions(user: dict | None) -> list[str]:
    if not user or not user.get("id"):
        return []
    if user.get("role") == "admin":
        return list(_KNOWN)
    return sorted(repo.get_grants(user["id"]) & _DELEGABLE)


def display_permissions(user: dict | None) -> set[str]:
    # author:AI_orion 权限库故障时保留普通列表，写操作仍执行独立校验。
    try:
        return set(effective_permissions(user))
    except AppError:
        return set()


def has_permission(user: dict | None, key: str) -> bool:
    if not user or not user.get("id") or key not in _KNOWN:
        return False
    if user.get("role") == "admin":
        return True
    return key in _DELEGABLE and key in repo.get_grants(user["id"])


def require_permission(user: dict | None, key: str) -> None:
    if not has_permission(user, key):
        raise forbidden("没有执行此操作的权限")


def accounts_with_permissions(users: list[dict]) -> list[dict]:
    accounts = {user["id"]: user for user in users}
    grants = repo.list_grants()
    for user in repo.previously_granted_accounts():
        if grants.get(user["id"], set()) & _DELEGABLE:
            accounts.setdefault(user["id"], {**user, "revoke_only": True})
    return [
        {**user, "permissions": _effective_account(user, grants.get(user["id"], set()))}
        for user in sorted(accounts.values(), key=lambda user: (user["username"].casefold(), user["id"]))
    ]


def _effective_account(user: dict, grants: set[str]) -> list[str]:
    return list(_KNOWN) if user.get("role") == "admin" else sorted(grants & _DELEGABLE)


def replace_permissions(
    actor: dict, user: dict, keys: list[str], *, revoke_only: bool = False, pregrant: bool = False,
) -> dict:
    require_permission(actor, AUTHORIZATION_MANAGE)
    if user.get("role") == "admin" or actor["id"] == user.get("id"):
        raise forbidden("管理员权限由系统角色决定")
    if not isinstance(keys, list) or len(keys) > len(_KNOWN) or any(not isinstance(key, str) for key in keys):
        raise invalid("权限必须为有效的权限列表")
    selected = frozenset(keys)
    if selected - _KNOWN.keys():
        raise invalid("包含未知权限")
    if selected - _DELEGABLE:
        raise forbidden("包含仅限管理员的权限")
    audit = repo.replace_grants(actor, user, selected, revoke_only=revoke_only, pregrant=pregrant)
    row = {**user, "permissions": sorted(selected)}
    if revoke_only:
        row["revoke_only"] = True
    return {"user": row, "audit": audit}
