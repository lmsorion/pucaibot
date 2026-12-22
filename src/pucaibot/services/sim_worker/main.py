from pucaibot.common.app import serve
from pucaibot.services.sim_worker.servicer import register

def main() -> None:
    serve(register, 18091)

if __name__ == "__main__":
    main()
