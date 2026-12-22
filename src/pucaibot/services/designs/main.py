"""author:AI_orion 启动独立方案设计服务。"""
from threading import Thread
from time import sleep

import uvicorn

from pucaibot.services.designs import export_jobs, repo


def prune_exports() -> None:
    while True:
        sleep(60)
        export_jobs.jobs.prune()


if __name__ == "__main__":
    repo.initialize()
    Thread(target=prune_exports, name="design-export-prune", daemon=True).start()
    uvicorn.run("pucaibot.services.designs.app:app", host="0.0.0.0", port=8087, log_level="warning")
