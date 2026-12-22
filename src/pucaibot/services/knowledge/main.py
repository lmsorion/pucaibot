from pucaibot.common.app import serve
from pucaibot.services.knowledge.ingest_result import start
from pucaibot.services.knowledge.servicer import register


def main() -> None:
    # author:AI_orion 切块结果从队列回来，再改列表状态
    start()
    serve(register, 50051)

if __name__ == "__main__":
    main()
