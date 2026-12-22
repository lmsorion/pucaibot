"""启动独立协议速览服务。"""
import uvicorn

from pucaibot.services.protocols import repo

if __name__ == "__main__":
    repo.initialize()
    uvicorn.run("pucaibot.services.protocols.app:app", host="0.0.0.0", port=8088, log_level="warning")
