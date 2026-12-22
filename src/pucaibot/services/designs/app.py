"""author:AI_orion 独立方案设计服务的 HTTP 入口。"""
from fastapi import FastAPI

from pucaibot.services.designs.routes import router

app = FastAPI()
app.include_router(router)


@app.get("/health")
def health():
    return {"ok": True, "service": "designs-server"}
