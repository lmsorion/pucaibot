"""author:AI_orion 大模型地址和密钥只在本服务读取。"""
from __future__ import annotations

import os
from dataclasses import dataclass

from pucaibot.common.config import env


@dataclass(frozen=True)
class LlmSettings:
    base_url: str
    api_key: str
    chat_model: str
    purpose_model: str
    timeout: float
    temperature: float | None
    vision_model: str = ""

    def model_for(self, task: str) -> str:
        # author:AI_orion 用途预览可单独指定模型，否则用对话模型
        if task == "knowledge.purpose" and self.purpose_model:
            return self.purpose_model
        if task == "knowledge.vision" and self.vision_model:
            return self.vision_model
        return self.chat_model


def _normalize(endpoint: str) -> str:
    base = (endpoint or "").strip().rstrip("/")
    if "compatible-mode" in base.lower() and not base.lower().endswith("/v1"):
        return base + "/v1"
    return base


def _from_file() -> dict:
    path = os.environ.get("LEGACY_AIBOT_CONFIG") or "/etc/legacy-aibot/config.toml"
    if not path or not os.path.isfile(path):
        return {}
    import tomllib

    with open(path, "rb") as handle:
        data = tomllib.load(handle)
    llm = data.get("llm") or {}
    return llm if isinstance(llm, dict) else {}


def load_llm() -> LlmSettings | None:
    # author:AI_orion 环境变量优先，否则用现网 config.toml 的 [llm]
    file_llm = _from_file()
    base = _normalize(env("LLM_BASE_URL") or str(file_llm.get("endpoint") or ""))
    key = env("LLM_API_KEY") or str(file_llm.get("api_key") or "")
    chat = env("LLM_CHAT_MODEL") or str(file_llm.get("model") or "")
    purpose = env("LLM_PURPOSE_MODEL") or str(file_llm.get("purpose_model") or "")
    vision = env("LLM_VISION_MODEL") or str(file_llm.get("vision_model") or "")
    if not base or not key.strip() or not chat:
        return None
    raw_timeout = env("LLM_TIMEOUT_SECONDS") or str(file_llm.get("timeout_seconds") or "120")
    try:
        timeout = float(raw_timeout)
    except ValueError:
        timeout = 120.0
    temperature = None
    raw_temp = env("LLM_TEMPERATURE")
    if not raw_temp and file_llm.get("temperature") is not None:
        raw_temp = str(file_llm.get("temperature"))
    if raw_temp:
        try:
            temperature = float(raw_temp)
        except ValueError:
            temperature = None
    return LlmSettings(
        base_url=base,
        api_key=key.strip(),
        chat_model=chat.strip(),
        purpose_model=purpose.strip(),
        vision_model=vision.strip(),
        timeout=timeout,
        temperature=temperature,
    )
