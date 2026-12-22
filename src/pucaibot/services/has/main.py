import logging

import uvicorn

from pucaibot.common.rpc import setup_logging


def main() -> None:
    import threading

    from pucaibot.common.healthd import start

    # author:AI_orion 探活不走这条 HTTP 事件循环，慢的 gRPC 不会挡住 /health
    start()
    # author:AI_orion 重启前没做完的解析从已保存的页接着做
    from pucaibot.services.has.parse_tasks import resume_interrupted

    threading.Thread(target=resume_interrupted, name="kb-parse-resume", daemon=True).start()
    # author:AI_orion HTTP 访问日志仍由 uvicorn 打到 stderr，业务失败走 pucaibot 这个 logger
    setup_logging()
    logging.getLogger("pucaibot.http").info("http listening port=8080")
    uvicorn.run("pucaibot.services.has.app:app", host="0.0.0.0", port=8080, log_level="warning")

if __name__ == "__main__":
    main()
