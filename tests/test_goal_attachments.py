"""Attachments in the Goal Runtime: routing gate, extraction and reference injection."""

import asyncio
import uuid
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from cortexa.api import goals
from cortexa.conversation import attachments as att


def _ref(path: Path, **extra) -> dict:
    return {"url": f"/uploads/chat/{path.name}", "filename": path.name, **extra}


def test_usable_classification_decides_the_gate():
    assert att.attachments_usable([{"filename": "a.txt"}]) is True
    assert att.attachments_usable([{"filename": "a.pdf"}]) is True
    assert att.attachments_usable([{"filename": "a.docx"}]) is True
    assert att.attachments_usable([{"filename": "a.pptx"}]) is True
    assert att.attachments_usable([{"filename": "a.xlsx"}]) is True
    assert att.attachments_usable([{"filename": "a.bin", "mime": "text/plain"}]) is True
    assert att.attachments_usable([{"filename": "a.png"}]) is False
    assert att.attachments_usable([{"filename": "a.zip"}]) is False
    assert att.attachments_usable([{"filename": "a.doc"}]) is False
    assert att.attachments_usable([{"filename": "a.png"}, {"filename": "b.txt"}]) is True
    assert att.attachments_usable([]) is False


def test_resolve_path_rejects_traversal_nesting_and_missing_files(tmp_path, monkeypatch):
    monkeypatch.setattr(att, "UPLOADS_DIR", tmp_path)
    (tmp_path / "ok.txt").write_text("hi", encoding="utf-8")

    assert att.resolve_path({"url": "/uploads/chat/ok.txt"}) == (tmp_path / "ok.txt").resolve()
    assert att.resolve_path({"url": "/uploads/chat/../../secret.txt"}) is None
    assert att.resolve_path({"url": "/uploads/chat/nested/ok.txt"}) is None
    assert att.resolve_path({"url": "/etc/passwd"}) is None
    assert att.resolve_path({"url": "/uploads/chat/missing.txt"}) is None


def test_text_attachments_share_the_character_budget(tmp_path, monkeypatch):
    monkeypatch.setattr(att, "UPLOADS_DIR", tmp_path)
    first = tmp_path / "a.txt"
    first.write_text("A" * 3000, encoding="utf-8")
    second = tmp_path / "b.md"
    second.write_text("B" * 3000, encoding="utf-8")

    parts = asyncio.run(att.extract_attachments([_ref(first), _ref(second)], budget=1000))

    assert [part["status"] for part in parts] == ["ready", "ready"]
    assert all(part["usable"] for part in parts)
    assert all("已截断" in part["text"] for part in parts)
    assert all(len(part["text"]) < 1200 for part in parts)


def test_office_attachments_extract_without_optional_dependencies(tmp_path, monkeypatch):
    monkeypatch.setattr(att, "UPLOADS_DIR", tmp_path)
    document = tmp_path / "report.docx"
    with zipfile.ZipFile(document, "w") as archive:
        archive.writestr(
            "word/document.xml",
            "<w:document><w:body>"
            "<w:p><w:r><w:t>季度目标</w:t></w:r></w:p>"
            "<w:p><w:r><w:t>增长 20%</w:t></w:r></w:p>"
            "</w:body></w:document>",
        )
    deck = tmp_path / "deck.pptx"
    with zipfile.ZipFile(deck, "w") as archive:
        archive.writestr("ppt/slides/slide1.xml", "<p:sld><a:t>第一页</a:t></p:sld>")
        archive.writestr("ppt/slides/slide2.xml", "<p:sld><a:t>第二页</a:t></p:sld>")

    parts = asyncio.run(att.extract_attachments([_ref(document), _ref(deck)]))

    assert parts[0]["status"] == "ready"
    assert "季度目标" in parts[0]["text"] and "增长 20%" in parts[0]["text"]
    assert parts[1]["status"] == "ready"
    assert "[幻灯片 1]" in parts[1]["text"] and "第二页" in parts[1]["text"]


def test_unreadable_attachments_report_honestly_instead_of_failing(tmp_path, monkeypatch):
    monkeypatch.setattr(att, "UPLOADS_DIR", tmp_path)
    image = tmp_path / "shot.png"
    image.write_bytes(b"\x89PNG\r\n")
    bundle = tmp_path / "bundle.zip"
    bundle.write_bytes(b"PK\x03\x04")

    parts = asyncio.run(
        att.extract_attachments([_ref(image), _ref(bundle), _ref(tmp_path / "gone.txt")])
    )

    assert [part["status"] for part in parts] == ["unsupported", "unsupported", "error"]
    assert "OCR" in parts[0]["text"]
    assert "暂不支持" in parts[1]["text"]
    assert "重新上传" in parts[2]["text"]
    assert not any(part["usable"] for part in parts)


def test_attachment_context_returns_reference_text_and_status(tmp_path, monkeypatch):
    monkeypatch.setattr(att, "UPLOADS_DIR", tmp_path)
    plan = tmp_path / "plan.txt"
    plan.write_text("第一版方案", encoding="utf-8")

    text, status = asyncio.run(att.attachment_context([_ref(plan)]))

    assert "[附件: plan.txt]" in text and "第一版方案" in text
    assert status == [{"filename": "plan.txt", "status": "ready", "usable": True}]


def test_goal_and_resume_requests_accept_bounded_attachments():
    ref = {"url": "/uploads/chat/a.txt", "filename": "a.txt"}

    assert goals.GoalRequest(content="x", idempotency_key="k", attachments=[ref]).attachments[0].filename == "a.txt"
    assert goals.ResumeRequest(content="x", revision=1, attachments=[ref]).attachments[0].url == "/uploads/chat/a.txt"
    assert goals.RouteRequest(content="x", attachments=[ref]).attachments[0].filename == "a.txt"

    with pytest.raises(ValidationError):
        goals.GoalRequest(content="x", idempotency_key="k", attachments=[ref] * 6)
    with pytest.raises(ValidationError):
        goals.ResumeRequest(content="x", revision=1, attachments=[ref] * 6)
    with pytest.raises(ValidationError):
        goals.GoalRequest(content="x", idempotency_key="k", unexpected=1)


def _route_environment(tmp_path, monkeypatch, agent_type="llm"):
    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def scalar(self, *args):
            return {"collaboration": {"max_autonomy": "AUTONOMOUS"}}

    agent = SimpleNamespace(agent_type=agent_type)
    monkeypatch.setattr(goals.store, "sessions", lambda: Session())
    conversation = SimpleNamespace(agent_id=uuid.uuid4(), workspace_id=uuid.uuid4(), metadata_json={})
    monkeypatch.setattr(goals, "own_conversation", AsyncMock(return_value=conversation))
    monkeypatch.setattr(goals, "require_agent_use", AsyncMock(return_value=agent))
    config = tmp_path / "config.yaml"
    config.write_text("features: {goal_execution_enabled: true, goal_collaboration_enabled: true}")
    monkeypatch.setattr(goals, "CONFIG_PATH", config)
    return uuid.uuid4()


def test_route_lets_readable_attachments_into_goal_mode(tmp_path, monkeypatch):
    conv = _route_environment(tmp_path, monkeypatch)

    async def route(content, **kwargs):
        return await goals.message_route(conv, goals.RouteRequest(content=content, **kwargs))

    readable = [{"url": "/uploads/chat/a.txt", "filename": "a.txt"}]
    assert asyncio.run(route("请分析附件", attachments=readable))["use_goal"] is True
    assert asyncio.run(route("请分析附件", has_attachments=True, attachments=readable))["use_goal"] is True
    # Mixed uploads still enter goal mode as long as one file yields text.
    assert asyncio.run(
        route("请分析附件", attachments=[{"url": "/uploads/chat/a.png", "filename": "a.png"}, *readable])
    )["use_goal"] is True


def test_route_keeps_unreadable_attachments_ordinary(tmp_path, monkeypatch):
    conv = _route_environment(tmp_path, monkeypatch)

    async def route(content, **kwargs):
        return await goals.message_route(conv, goals.RouteRequest(content=content, **kwargs))

    assert asyncio.run(
        route("请分析附件", attachments=[{"url": "/uploads/chat/a.png", "filename": "a.png"}])
    )["use_goal"] is False
    # Legacy clients that only send the flag stay ordinary: nothing to classify.
    assert asyncio.run(route("请分析附件", has_attachments=True))["use_goal"] is False
