"""Symmetric encryption for recoverable MCP tokens and personal MCP client secrets."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import threading
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

_LOCK = threading.Lock()
_DEFAULT_BOX: SecretBox | None = None


def _default_key_path() -> Path:
    explicit = os.getenv("MCP_SECRET_KEY_PATH", "").strip()
    if explicit:
        return Path(explicit).resolve()
    data_dir = os.getenv("MCP_CONTROL_DATA_DIR", "").strip()
    if data_dir:
        return (Path(data_dir) / ".mcp-secret-key").resolve()
    if Path("/data").is_dir() and os.access("/data", os.W_OK):
        return Path("/data/.mcp-secret-key")
    base = Path(os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
    return (base / "pucaibot" / ".mcp-secret-key").resolve()


def _fernet_key(raw: str) -> bytes:
    digest = hashlib.sha256(raw.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest)


class SecretBox:
    """Encrypt/decrypt sensitive strings using Fernet (AES-128-CBC + HMAC-SHA256)."""

    PREFIX = "enc:v1:"

    def __init__(self, master_key: str | None = None, key_path: str | Path | None = None) -> None:
        configured = (master_key if master_key is not None else os.getenv("MCP_TOKEN_SECRET_KEY", "")).strip()
        if configured:
            raw_key = configured
            self.key_source = "env"
        else:
            path = Path(key_path).resolve() if key_path else _default_key_path()
            raw_key = self._load_or_create_key(path)
            self.key_source = str(path)
        self._fernet = Fernet(_fernet_key(raw_key))

    @staticmethod
    def _load_or_create_key(path: Path) -> str:
        with _LOCK:
            if path.exists():
                value = path.read_text(encoding="utf-8").strip()
                if value:
                    return value
            path.parent.mkdir(parents=True, exist_ok=True)
            value = secrets.token_urlsafe(48)
            tmp = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
            tmp.write_text(value + "\n", encoding="utf-8")
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, path)
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
            return value

    def encrypt(self, plaintext: str) -> str:
        token = self._fernet.encrypt(plaintext.encode("utf-8")).decode("ascii")
        return self.PREFIX + token

    def decrypt(self, ciphertext: str | None) -> str | None:
        if not ciphertext:
            return None
        value = str(ciphertext)
        if not value.startswith(self.PREFIX):
            return None
        raw = value[len(self.PREFIX):].encode("ascii")
        try:
            return self._fernet.decrypt(raw).decode("utf-8")
        except (InvalidToken, ValueError):
            return None

    def encrypt_json(self, obj: Any) -> str:
        return self.encrypt(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))

    def decrypt_json(self, ciphertext: str | None, default: Any = None) -> Any:
        raw = self.decrypt(ciphertext)
        if raw is None:
            return {} if default is None else default
        try:
            return json.loads(raw)
        except ValueError:
            return {} if default is None else default


def get_secret_box() -> SecretBox:
    global _DEFAULT_BOX
    if _DEFAULT_BOX is None:
        _DEFAULT_BOX = SecretBox()
    return _DEFAULT_BOX


def reset_default_box() -> None:
    global _DEFAULT_BOX
    _DEFAULT_BOX = None
