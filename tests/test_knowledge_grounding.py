import json
from types import SimpleNamespace

import pytest

from pucaibot.common.errors import AppError
from pucaibot.pb.llm.v1 import llm_pb2
from pucaibot.services.agent import servicer as agent
from pucaibot.services.knowledge import live, milvus_client
from pucaibot.services.rag import orchestrator, servicer
from pucaibot.services.rag.preprocess import split_chunks


def test_search_passes_the_same_original_question_to_both_retrievers(monkeypatch):
    question = "从 10.0.1.12 迁到 10.0.1.13，SIP_REG_FAIL 怎么排查？"
    seen = []

    def sql_query(_sql, params):
        seen.append(("lexical", params[0]))
        return []

    def vector_query(query, _limit):
        seen.append(("vector", query))
        return []

    monkeypatch.setattr(live, "_rows", sql_query)
    monkeypatch.setattr(live, "_search_vector_rows", vector_query)
    assert live.search_chunks(question)["query"] == question
    assert seen == [("lexical", question), ("vector", question)]


def test_long_section_keeps_titles_and_does_not_cut_normal_table_rows():
    rows = [f"参数{i} | V5.3.01.{i:03d} | " + "说明" * 15 for i in range(100)]
    chunks = split_chunks("[[KBH:2|兼容性矩阵]]\n\n" + "\n".join(rows), "", "manual.docx")
    assert len(chunks) > 1
    assert all(chunk["text"].startswith("兼容性矩阵\n\n") for chunk in chunks)
    assert all(len(chunk["text"]) <= 1800 for chunk in chunks)
    assert [line for chunk in chunks for line in chunk["text"].splitlines() if " | " in line] == rows
    with pytest.raises(AppError):
        split_chunks("", "自动生成的用途描述", "empty.docx")


def test_replaced_document_discards_stale_vector_and_old_caption(monkeypatch):
    doc_id = "1234abcd"
    old = {"doc_id": doc_id, "ordinal": 1, "section": "接入", "text": "端口 15001", "rank": 1}
    new = dict(old, text="端口 25001")
    monkeypatch.setattr(live, "_rows", lambda *_: [new])
    assert live._current_vector_rows([old], "") == []
    assert live._current_vector_rows([dict(old, text_digest=live._chunk_digest(old["text"], old["section"]))], "") == []
    current = dict(new, text="", text_digest=live._chunk_digest(new["text"], new["section"]))
    assert live._current_vector_rows([current], "")[0]["text"] == "端口 25001"
    saved = []
    monkeypatch.setattr(live, "replace_chunks", lambda *args, **kwargs: saved.append(kwargs))
    orchestrator._save_chunks(doc_id, [new])
    assert saved == [{"preserve_saved_images": False}]


def test_vector_updates_use_one_owned_collection(monkeypatch):
    calls = []

    class Client:
        def has_collection(self, name, **kwargs):
            return name == "pucaibot_chunks"

        def upsert(self, **kwargs):
            calls.append(kwargs)
            return {"upsert_count": len(kwargs["data"])}

        def delete(self, **kwargs):
            calls.append(kwargs)

        def close(self):
            pass

    settings = {"uri": "https://test.example", "collection": "aibot_chunks", "dim": 2}
    monkeypatch.setattr(milvus_client, "_client_factory", lambda **kwargs: Client())
    monkeypatch.setattr(live, "_vector_settings", lambda _: settings)
    monkeypatch.setattr(live, "list_chunks", lambda _: [
        {"ordinal": 1, "section": "接入", "text": "端口 25001"},
    ])
    monkeypatch.setattr(live, "_embed_texts", lambda _settings, texts: [[1, 0] for _ in texts])
    assert live.index_current_chunks("1234abcd", "配置.docx") == 1
    live.drop_current_vectors("1234abcd")
    assert all(call["collection_name"] == "pucaibot_chunks" for call in calls)
    assert calls[0]["data"][0]["text_digest"] == live._chunk_digest("端口 25001", "接入")
    assert calls[-1]["filter"] == 'doc_id == "1234abcd"'


def test_knowledge_answer_reuses_retrieved_text_and_download(monkeypatch):
    def prompt(_request, **kwargs):
        return SimpleNamespace(payload='{"system":"依据文档回答"}')

    def search(request, **kwargs):
        payload = json.loads(request.payload)
        assert payload["query"] == "改过的接入口是多少"
        assert payload["include_context"] is True
        return SimpleNamespace(payload=json.dumps({
            "items": [{"doc_id": "1234abcd", "filename": "配置.docx", "text": "新接入口为 25001"}],
            "context_items": [
                {"doc_id": "1234abcd", "filename": "配置.docx", "text": "仅适用于生产实例。", "source": "context"},
            ],
        }))

    def complete(request):
        messages = json.loads(request.payload)["messages"]
        data = json.loads(messages[1]["text"])
        assert data["question"] == "改过的接入口是多少"
        assert data["evidence"][0]["text"] == "新接入口为 25001"
        assert data["evidence"][0]["ref"] == 1
        assert data["evidence"][1]["text"] == "仅适用于生产实例。"
        assert data["evidence"][1]["ref"] == 1
        yield llm_pb2.CompleteEvent(kind="delta", text="25001 [1]")

    monkeypatch.setattr(agent, "_prompt", lambda: SimpleNamespace(Render=prompt))
    monkeypatch.setattr(agent, "_rag", lambda: SimpleNamespace(Search=search))
    monkeypatch.setattr(agent, "_llm", lambda: SimpleNamespace(Complete=complete))
    events = list(agent._run({"text": "改过的接入口是多少"}))
    answer = "".join(json.loads(event.json)["text"] for event in events if event.kind == "delta")
    assert "25001 [1]" in answer
    assert "/api/knowledge/docs/1234abcd/download" in answer
    assert [event.kind for event in events] == ["citations", "delta", "delta", "done"]


def test_database_failure_does_not_look_like_empty_results(monkeypatch):
    def failed(*args):
        raise live.LegacyKnowledgeError("数据库不可用")

    monkeypatch.setattr(live, "available", lambda: True)
    monkeypatch.setattr(live, "search_chunks", failed)
    with pytest.raises(AppError, match="正文检索暂时不可用"):
        servicer.search({"collection": "pucaibot_chunks", "query": "接入口"})
