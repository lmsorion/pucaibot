from pucaibot.common.app import serve
from pucaibot.services.memory.servicer import register_memory

def main() -> None:
    serve(register_memory, 50051)

if __name__ == "__main__":
    main()
