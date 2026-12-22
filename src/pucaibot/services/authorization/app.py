"""author:AI_orion 独立授权管理 HTTP 服务。"""
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from pucaibot.services.authorization.routes import router

app = FastAPI()


@app.exception_handler(HTTPException)
async def http_error(_request: Request, exc: HTTPException):
    return JSONResponse(status_code=exc.status_code, content={"detail": str(exc.detail)})


@app.get("/health")
def health():
    return {"ok": True, "service": "authorization-server"}


app.include_router(router)
