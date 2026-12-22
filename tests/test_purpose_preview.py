import json

from pucaibot.services.knowledge.purpose import clean_purpose, sample_text
from pucaibot.services.knowledge import live as lk
from pucaibot.services.llm_gateway.settings import LlmSettings


def _purpose_body(response):
    assert response.status_code == 200, response.text
    purpose = ""
    extra = {}
    for block in response.text.split("\n\n"):
        event = "message"
        data = ""
        for line in block.splitlines():
            if line.startswith("event:"):
                event = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data += line.split(":", 1)[1].strip()
        if not data:
            continue
        payload = json.loads(data)
        assert event != "error", payload
        if event == "done":
            extra = payload
            purpose = payload.get("purpose_prompt") or purpose
        elif event == "delta" and payload.get("text"):
            purpose = payload["text"]
    extra["purpose_prompt"] = purpose
    return extra


def test_post_chat_reserves_room_after_thinking(monkeypatch):
    from pucaibot.services.llm_gateway.chat import post_chat

    captured = {}

    class _Resp:
        def read(self):
            return b'{"choices":[{"message":{"content":"ok"}}]}'

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(request, timeout=0):
        captured["body"] = json.loads(request.data.decode("utf-8"))
        return _Resp()

    monkeypatch.setattr("pucaibot.services.llm_gateway.chat.urllib.request.urlopen", fake_urlopen)
    text = post_chat(LlmSettings("http://llm.example/v1", "k", "m", "", 5, None), "m", [{"role": "user", "text": "hi"}])
    assert text == "ok"
    assert captured["body"]["max_tokens"] >= 4096


def test_sample_keeps_short_text():
    text, truncated, source_chars, used_chars = sample_text("短文")
    assert text == "短文"
    assert truncated is False
    assert source_chars == used_chars == 2


def test_sample_keeps_head_and_tail():
    source = "头" + ("中" * 13000) + "尾"
    text, truncated, source_chars, used_chars = sample_text(source)
    assert truncated is True
    assert source_chars == len(source)
    assert text.startswith("头")
    assert text.endswith("尾")
    assert "…（中间已省略）…" in text
    assert used_chars < source_chars
    assert text.count("中") < 13000


def test_clean_purpose_strips_prefix_and_caps():
    raw = "用途提示词：" + ("甲" * 400)
    text = clean_purpose(raw)
    assert not text.startswith("用途")
    assert len(text) == 300


def _login(client):
    token = client.post("/api/v1/auth/login", json={"username": "orion", "password": "orion"}).json()["token"]
    return {"Authorization": f"Bearer {token}"}


def test_purpose_preview_uses_prompt_and_model(client, monkeypatch):
    settings = LlmSettings("http://llm.example/v1", "test-key", "chat-model", "purpose-model", 5, None)
    seen = {}

    def fake(_settings, model, messages):
        seen["model"] = model
        seen["messages"] = messages
        return "用途提示词：网关部署手册，也称网关手册，用于现场安装。"

    monkeypatch.setattr("pucaibot.services.llm_gateway.servicer.load_llm", lambda: settings)
    monkeypatch.setattr("pucaibot.services.llm_gateway.servicer.post_chat", fake)
    headers = _login(client)
    response = client.post(
        "/api/knowledge/purpose-preview",
        headers=headers,
        files={"file": ("manual.md", "# 标题\n\n这是网关安装步骤".encode(), "text/markdown")},
    )
    body = _purpose_body(response)
    assert body["purpose_prompt"] == "网关部署手册，也称网关手册，用于现场安装。"
    assert body["truncated"] is False
    assert seen["model"] == "purpose-model"
    assert "用途标注助手" in seen["messages"][0]["text"]
    assert "manual.md" in seen["messages"][1]["text"]
    assert "网关安装步骤" in seen["messages"][1]["text"]


def test_purpose_preview_requires_model(client, monkeypatch):
    monkeypatch.setattr("pucaibot.services.llm_gateway.servicer.load_llm", lambda: None)
    headers = _login(client)
    response = client.post(
        "/api/knowledge/purpose-preview",
        headers=headers,
        files={"file": ("manual.md", b"hello", "text/markdown")},
    )
    assert response.status_code == 503, response.text
    assert "未配置大模型" in response.json()["detail"]


def test_regenerate_rejects_tool_package(client, monkeypatch):
    monkeypatch.setattr(lk, "available", lambda: True)
    monkeypatch.setattr(lk, "source_file", lambda _doc: (b"bin", "tool.exe", "tool_package"))
    headers = _login(client)
    response = client.post("/api/knowledge/docs/doc1/purpose-preview", headers=headers)
    assert response.status_code == 400
    assert "工具包" in response.json()["detail"]


def test_regenerate_reads_stored_file(client, monkeypatch):
    settings = LlmSettings("http://llm.example/v1", "test-key", "chat-model", "", 5, None)
    monkeypatch.setattr("pucaibot.services.llm_gateway.servicer.load_llm", lambda: settings)
    monkeypatch.setattr(
        "pucaibot.services.llm_gateway.servicer.post_chat",
        lambda _settings, model, _messages: "现场排障说明",
    )
    monkeypatch.setattr(lk, "available", lambda: True)
    monkeypatch.setattr(lk, "source_file", lambda doc_id: ("正文".encode("utf-8"), "note.md", "document"))
    headers = _login(client)
    response = client.post("/api/knowledge/docs/doc1/purpose-preview", headers=headers)
    body = _purpose_body(response)
    assert body["purpose_prompt"] == "现场排障说明"
    assert body["doc_id"] == "doc1"


def test_empty_file_rejected(client, monkeypatch):
    headers = _login(client)
    response = client.post(
        "/api/knowledge/purpose-preview",
        headers=headers,
        files={"file": ("empty.md", b"", "text/markdown")},
    )
    assert response.status_code == 400
    assert "空" in response.json()["detail"]
