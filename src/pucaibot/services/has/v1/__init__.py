"""author:AI_orion /api/v1 路由，按业务拆文件后在这里挂到应用上。"""
from __future__ import annotations

from fastapi import FastAPI


def install(app: FastAPI) -> None:
    from pucaibot.services.has.v1.auth import router as auth_router
    from pucaibot.services.has.v1.knowledge import router as knowledge_router
    from pucaibot.services.has.v1.notes import router as notes_router
    from pucaibot.services.has.v1.onsite import router as onsite_router
    from pucaibot.services.has.v1.session import router as session_router
    from pucaibot.services.has.v1.sim import router as sim_router
    from pucaibot.services.has.v1.suggestions import router as suggestions_router
    from pucaibot.services.has.v1.versions import router as versions_router

    app.include_router(auth_router)
    app.include_router(knowledge_router)
    app.include_router(suggestions_router)
    app.include_router(session_router)
    app.include_router(onsite_router)
    app.include_router(notes_router)
    app.include_router(versions_router)
    app.include_router(sim_router)
