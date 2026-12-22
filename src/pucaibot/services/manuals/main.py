"""author:AI_orion 启动独立配置手册服务。"""
import logging
import threading
import time

import uvicorn

from pucaibot.services.manuals import export_jobs, repo


def maintain_files() -> None:
    logger = logging.getLogger(__name__)
    for operation in (repo.migrate_legacy_files, repo.backfill_uploader_names):
        try:
            operation()
        except Exception:
            logger.exception("manual maintenance failed: %s", operation.__name__)
    while True:
        try:
            repo.drain_manual_cleanup()
        except Exception:
            logger.exception("manual file cleanup failed")
        export_jobs.prune()
        time.sleep(60)


if __name__ == "__main__":
    threading.Thread(target=maintain_files, name="manual-maintenance", daemon=True).start()
    uvicorn.run("pucaibot.services.manuals.app:app", host="0.0.0.0", port=8086, log_level="warning")
