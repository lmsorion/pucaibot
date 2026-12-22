"""author:AI_orion 从 src/pucaibot/api 的 proto 生成 src/pucaibot/pb 下的 Python 桩。"""
from __future__ import annotations

import re
import shutil
import sys
import tempfile
from pathlib import Path

from grpc_tools import protoc

ROOT = Path(__file__).resolve().parents[1]
PROTO = ROOT / "src" / "pucaibot" / "api"
OUT = ROOT / "src"


def _stage(dest: Path) -> list[Path]:
    files: list[Path] = []
    for path in sorted(PROTO.rglob("*.proto")):
        rel = path.relative_to(PROTO)
        text = path.read_text(encoding="utf-8")
        text = text.replace('import "', 'import "pucaibot/pb/')
        target = dest / "pucaibot" / "pb" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        files.append(target)
    return files


def _shorten_aliases(text: str) -> str:
    # author:AI_orion protoc 用路径拼别名，改成模块名本身
    found = re.findall(r"^from [\w.]+ import (\w+) as (\w+)\s*$", text, flags=re.M)
    for name, alias in sorted(found, key=lambda item: len(item[1]), reverse=True):
        if alias == name:
            continue
        text = re.sub(rf"\b{re.escape(alias)}\b", name, text)
        text = text.replace(f"import {name} as {name}", f"import {name}")
    return text


def main() -> None:
    stage = Path(tempfile.mkdtemp(prefix="pucaibot-proto-"))
    try:
        files = _stage(stage)
        args = [
            "protoc",
            f"-I{stage}",
            f"--python_out={OUT}",
            f"--pyi_out={OUT}",
            f"--grpc_python_out={OUT}",
            *[str(p) for p in files],
        ]
        if protoc.main(args) != 0:
            raise SystemExit("protoc failed")
    finally:
        shutil.rmtree(stage)
    generated = list(OUT.glob("pucaibot/pb/**/*_pb2*.py")) + list(OUT.glob("pucaibot/pb/**/*_pb2.pyi"))
    for path in generated:
        text = path.read_text(encoding="utf-8")
        text = re.sub(
            r"^import (\w+_pb2) as (\w+)",
            r"from pucaibot.pb.common.v1 import \1 as \2",
            text,
            flags=re.M,
        )
        text = re.sub(
            r"^from pucaibot\.pb\.common\.v1 import (data_center_pb2) as (\w+)",
            r"from pucaibot.pb.data_center.v1 import \1 as \2",
            text,
            flags=re.M,
        )
        # author:AI_orion grpc._utilities 是私有模块，类型检查解析不到，生成结果里标成忽略
        text = text.replace(
            "from grpc._utilities import first_version_is_lower\n",
            "from grpc._utilities import first_version_is_lower  # pyright: ignore[reportMissingImports]\n",
        )
        text = _shorten_aliases(text)
        path.write_text(text, encoding="utf-8")
        folder = path.parent
        while folder != OUT / "pucaibot":
            init = folder / "__init__.py"
            if not init.exists():
                init.write_text("", encoding="utf-8")
            folder = folder.parent
    print(f"generated {len(files)} protos -> src/pucaibot/pb")


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "src"))
    main()
