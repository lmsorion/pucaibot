from pucaibot.common.app import serve
from pucaibot.services.rag.orchestrator import start_consumer
from pucaibot.services.rag.servicer import register


def main() -> None:
    # author:AI_orion 切块消费者和预处理 HTTP 跟 gRPC 在同一进程
    start_consumer()
    serve(register, 50051)

if __name__ == "__main__":
    main()
