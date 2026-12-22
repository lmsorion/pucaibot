from pucaibot.common.app import serve
from pucaibot.services.iam.service import ensure_orion, sweep_loop
from pucaibot.services.iam.servicer import register


def main() -> None:
    ensure_orion()
    sweep_loop()
    serve(register, 50051)

if __name__ == "__main__":
    main()
