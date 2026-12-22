from pucaibot.common.app import serve
from pucaibot.services.note.servicer import ensure_system, register

def main() -> None:
    ensure_system()
    serve(register, 50051)

if __name__ == "__main__":
    main()
