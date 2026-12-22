from pucaibot.common.app import serve
from pucaibot.services.deepdoc.limits import MAX_MESSAGE
from pucaibot.services.deepdoc.servicer import register


def main() -> None:
    # author:AI_orion 模型在第一次解析时加载。探活只表示进程已起来
    serve(register, 50051, max_message=MAX_MESSAGE)


if __name__ == "__main__":
    main()
