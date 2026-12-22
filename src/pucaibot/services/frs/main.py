from __future__ import annotations

import threading

import uvicorn

from pucaibot.common.app import serve
from pucaibot.services.frs.http import app
from pucaibot.services.frs.servicer import register


def main() -> None:
    threading.Thread(target=lambda: serve(register, 50051), name="frs-grpc", daemon=True).start()
    uvicorn.run(app, host="0.0.0.0", port=8082, log_level="warning")


if __name__ == "__main__":
    main()
