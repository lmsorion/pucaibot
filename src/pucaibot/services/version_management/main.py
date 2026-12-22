"""author:AI_orion 启动独立版本管理 HTTP 服务。"""
import uvicorn


def main() -> None:
    uvicorn.run("pucaibot.services.version_management.app:app", host="0.0.0.0", port=8084, log_level="warning")


if __name__ == "__main__":
    main()
