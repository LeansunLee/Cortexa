"""Regressions for the 2026-12-21 agent-chat audit fixes."""

import asyncio
import json
import os
import uuid

os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://test:test@localhost/test")

from cortexa.agents.retrieval import bounded_result
from cortexa.memory import service as memory_service
from cortexa.runtime.stream_hub import StreamHub


class _FakeModel:
    def __init__(self):
        self.prompts = []

    async def ainvoke(self, messages):
        self.prompts.append(messages[0]["content"])
        from langchain_core.messages import AIMessage
        return AIMessage(content="合并后的摘要")


def test_summary_does_not_trim_caller_messages_again(monkeypatch):
    # The caller already keeps the recent 4 raw; a second [:-4] inside the
    # service silently dropped 4 messages from the model's context.
    model = _FakeModel()
    monkeypatch.setattr("cortexa.config.llm_providers.create_llm", lambda name: model)
    msgs = [{"role": "user", "content": f"消息{i}"} for i in range(6)]
    summary = asyncio.run(memory_service.summarize_conversation(msgs, "fake"))
    assert summary == "合并后的摘要"
    assert len(model.prompts) == 1
    for i in range(6):
        assert f"消息{i}" in model.prompts[0]


def test_summary_merges_previous_summary_for_small_increment(monkeypatch):
    model = _FakeModel()
    monkeypatch.setattr("cortexa.config.llm_providers.create_llm", lambda name: model)
    msgs = [{"role": "user", "content": "新增内容"}]
    summary = asyncio.run(memory_service.summarize_conversation(msgs, "fake", previous_summary="旧摘要"))
    assert summary == "合并后的摘要"
    assert "旧摘要" in model.prompts[0]
    assert "新增内容" in model.prompts[0]


def test_cached_summary_reuses_covered_prefix(monkeypatch):
    conv_id = uuid.uuid4()

    class FakeConv:
        def __init__(self):
            self.metadata_json = {}

    conv = FakeConv()

    class FakeSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, model, ident):
            return conv

        async def scalar(self, query):
            return conv

        async def commit(self):
            pass

    import importlib
    db_engine = importlib.import_module("cortexa.db.engine")
    monkeypatch.setattr(db_engine, "async_session_factory", lambda: FakeSession())
    calls = []

    async def fake_summarize(messages, model_name, previous_summary=""):
        calls.append((len(messages), previous_summary))
        return "摘要"

    monkeypatch.setattr(memory_service, "summarize_conversation", fake_summarize)
    older = [{"id": "a", "role": "user", "content": "1"}, {"id": "b", "role": "assistant", "content": "2"}]
    first = asyncio.run(memory_service.cached_conversation_summary(conv_id, older, "fake"))
    assert first == "摘要"
    assert conv.metadata_json["context_summary"]["covered_upto"] == "b"
    # Same prefix: no second model call.
    again = asyncio.run(memory_service.cached_conversation_summary(conv_id, older, "fake"))
    assert again == "摘要"
    assert len(calls) == 1
    # Appended messages: only the increment is summarized, merged with the cache.
    grown = [*older, {"id": "c", "role": "user", "content": "3"}]
    third = asyncio.run(memory_service.cached_conversation_summary(conv_id, grown, "fake"))
    assert third == "摘要"
    assert calls[-1] == (1, "摘要")
    assert conv.metadata_json["context_summary"]["covered_upto"] == "c"


def test_bounded_result_matches_reference_packing():
    rows = [{"名称": f"车型{i}", "数量": i, "备注": "长文本" * (i % 7)} for i in range(200)]
    for budget in (300, 2000, 20000):
        result = bounded_result({"data": rows, "row_count": len(rows)}, max_rows=1000, max_chars=budget)
        packed = result["data"]
        assert len(json.dumps(packed, ensure_ascii=False, default=str)) <= budget
        # Reference: the previous O(n²) implementation's exact selection.
        reference = []
        for row in rows:
            if len(json.dumps(reference + [row], ensure_ascii=False, default=str)) > budget:
                break
            reference.append(row)
        assert packed == reference
        assert result["returned_rows"] == len(packed)
        assert result["truncated"] == (len(packed) < len(rows))


def test_stream_hub_reserved_blocks_concurrent_send():
    hub = StreamHub()
    assert not hub.live()
    hub.reserved = True
    assert hub.live()  # a second send must see "already generating" before the task exists
    hub.reserved = False
    assert not hub.live()
