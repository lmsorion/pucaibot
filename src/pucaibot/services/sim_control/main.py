import threading

from pucaibot.common.app import serve
from pucaibot.services.sim_control.reaper import loop
from pucaibot.services.sim_control.servicer import register


def main() -> None:
    # author:AI_orion 页面心跳停了之后，由这里回收模拟进程
    threading.Thread(target=loop, name="sim-reaper", daemon=True).start()
    serve(register, 50051)


if __name__ == "__main__":
    main()
