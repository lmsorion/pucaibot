from pucaibot.common.app import serve
from pucaibot.services.database_gateway.servicer import register


def main() -> None:
    serve(register, 50051)

if __name__ == "__main__":
    main()
