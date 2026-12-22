"""author:AI_orion 将已登录账号的公开身份同步到授权目录。"""
from __future__ import annotations

from starlette.concurrency import run_in_threadpool

from pucaibot.common.errors import AppError
from pucaibot.services.authorization import repo


async def remember_account(user: dict) -> None:
    try:
        await run_in_threadpool(repo.remember_account, user)
    except AppError:
        # author:AI_orion 目录异常时保持原有登录和会话验证可用。
        pass
