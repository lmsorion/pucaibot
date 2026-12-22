"""author:AI_orion 启动独立授权管理服务。"""
import uvicorn


if __name__ == "__main__":
    uvicorn.run("pucaibot.services.authorization.app:app", host="0.0.0.0", port=8085, log_level="warning")
