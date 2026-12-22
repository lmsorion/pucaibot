"""独立协议速览服务的 HTTP 入口。"""
from fastapi import FastAPI

from pucaibot.services.protocols.routes import router

app = FastAPI()
app.include_router(router)


@app.get("/health")
def health():
    return {"ok": True, "service": "protocols-server"}
