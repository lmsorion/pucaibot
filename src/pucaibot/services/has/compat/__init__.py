"""author:AI_orion 现网页面仍在用的 /api 路径，按业务拆文件后在这里挂到应用上。"""
from __future__ import annotations

from fastapi import FastAPI


def install(app: FastAPI) -> None:
    from pucaibot.services.has.compat.auth import router as auth_router
    from pucaibot.services.has.compat.knowledge import router as knowledge_router
    from pucaibot.services.has.compat.notes import router as notes_router
    from pucaibot.services.has.compat.onsite import router as onsite_router
    from pucaibot.services.has.compat.shell import router as shell_router
    from pucaibot.services.has.compat.sim import router as sim_router
    from pucaibot.services.has.compat.suggestions import router as suggestions_router
    from pucaibot.services.has.compat.toolpackage import router as toolpackage_router
    from pucaibot.services.has.compat.versions import router as versions_router

    app.include_router(auth_router)
    from pucaibot.services.has.compat.configuration import router as configuration_router
    from pucaibot.services.has.compat.mcp import router as mcp_router
    app.include_router(mcp_router)
    app.include_router(configuration_router)
    app.include_router(shell_router)
    app.include_router(knowledge_router)
    app.include_router(suggestions_router)
    app.include_router(notes_router)
    app.include_router(onsite_router)
    app.include_router(versions_router)
    from pucaibot.services.has.compat.monitor_packages import router as packages_router
    app.include_router(packages_router)
    app.include_router(sim_router)
    app.include_router(toolpackage_router)
