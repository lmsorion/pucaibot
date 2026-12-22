import threading

import uvicorn

from pucaibot.common.app import serve
from pucaibot.services.wsas.http import app
from pucaibot.services.wsas.servicer import register


def main() -> None:
    threading.Thread(target=lambda: uvicorn.run(app, host="0.0.0.0", port=8081, log_level="warning"), daemon=True).start()
    serve(register, 50051)

if __name__ == "__main__":
    main()
