from pucaibot.common.app import serve
from pucaibot.services.puc_version.schedule import start
from pucaibot.services.puc_version.servicer import register
from pucaibot.services.puc_version.sweeper import sweep

def main() -> None:
    # author:AI_orion 先收口重启前没写完的扫描，再启动定时刷新
    sweep()
    start()
    serve(register, 50051)

if __name__ == "__main__":
    main()
