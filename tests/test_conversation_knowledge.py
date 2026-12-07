import asyncio
import json
import os
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://test:test@localhost/test")

import pytest
from sqlalchemy.dialects import postgresql

from cortexa.agents import knowledge
from cortexa.api.conversations import _retrieve_knowledge
from cortexa.data import doc_storage
from cortexa.rag.evidence import MAX_CANDIDATES, PASSAGE_CHARS, _validate_review
from cortexa.runtime.loop import token_upper_bound


def retrieve(monkeypatch, storage, documents, query, *, bound_ids=(), indexed=(), context_budget=6000):
    agent = SimpleNamespace(id=uuid.uuid4(), workspace_id=uuid.uuid4(), knowledge_base_ids=bound_ids)
    database = SimpleNamespace(execute=AsyncMock(side_effect=[
        Mock(scalars=lambda: Mock(all=lambda: documents)),
        Mock(all=lambda: indexed),
    ]))
    monkeypatch.setattr(doc_storage, "DOC_STORAGE_DIR", storage)
    sources, stats = [], {}
    context = asyncio.run(_retrieve_knowledge(
        agent, query, database, sources=sources, stats=stats, context_budget=context_budget
    ))
    sql = [
        str(call.args[0].compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
        for call in database.execute.await_args_list
    ]
    return SimpleNamespace(context=context, sources=sources, stats=stats, sql=sql, agent=agent)


def document(name, content, **metadata):
    return SimpleNamespace(id=uuid.uuid4(), knowledge_base_id=uuid.uuid4(), name=name,
                           content=content, metadata_json=metadata)


def scripted_judge(monkeypatch, requirements, *, claims=None, grades=None, missing=()):
    claims, grades = claims or {}, grades or {}

    def review(_agent, _query, candidates, *, trace):
        verdicts = []
        for candidate in candidates:
            document_id = uuid.UUID(candidate.document_id)
            supported_claims = [
                {"requirement": index, "quote": quote}
                for index, quote in claims.get(document_id, {}).items()
                if quote in candidate.text
            ]
            verdicts.append({
                "candidate_id": candidate.candidate_id,
                "grade": grades.get(document_id, "DIRECT" if supported_claims else "IRRELEVANT"),
                "supported_claims": supported_claims,
                "reason": "Scripted evidence judgment",
            })
        result = _validate_review(json.dumps({
            "requirements": requirements, "missing": list(missing), "verdicts": verdicts,
        }), candidates)
        trace["judge_status"] = "verified"
        return result

    judge = AsyncMock(side_effect=review)
    monkeypatch.setattr(knowledge, "judge_evidence", judge)
    return judge


def write_document(storage, doc, content):
    path = storage / str(doc.id) / "content.txt"
    path.parent.mkdir()
    path.write_bytes(content)


@pytest.mark.parametrize("bound_public", [False, True])
def test_legacy_text_is_citable_within_agent_knowledge_scope(tmp_path, monkeypatch, bound_public):
    quote = "Permit renewals close on Friday."
    permit = document("Permit handbook.txt", quote, encoding="utf-8")
    requirement = "Permit renewal deadline"
    judge = scripted_judge(monkeypatch, [requirement], claims={permit.id: {1: quote}})
    public_id = uuid.uuid4()
    result = retrieve(monkeypatch, tmp_path, [permit], "permit renewals deadline",
                      bound_ids=[str(public_id), "invalid"] if bound_public else [])

    judge.assert_awaited_once()
    assert result.stats["evidence_status"] == "DIRECT_AVAILABLE"
    source, = result.sources
    assert source["document_id"] == str(permit.id)
    assert source["id"] == str(permit.knowledge_base_id)
    assert source["source_kind"] == "legacy_text"
    assert source["supported_claims"] == [{"requirement": requirement, "quote": quote}]
    assert source["description"] in result.context
    sql, = result.sql
    assert f"t_knowledge_bases.workspace_id = '{result.agent.workspace_id}'" in sql
    assert f"(t_knowledge_bases.agent_id = '{result.agent.id}' OR t_knowledge_bases.agent_id IS NULL AND" in sql
    if bound_public:
        assert f"t_knowledge_bases.id IN ('{public_id}')" in sql
    else:
        assert "t_knowledge_bases.id IN (NULL)" in sql
    assert "t_knowledge_bases.status = 'active'" in sql
    assert "t_documents.status = 'active'" in sql
    assert "t_documents.valid_until IS NULL" in sql
    assert "t_documents.valid_until >=" in sql


@pytest.mark.parametrize("long_file", [False, True])
def test_file_body_without_summary_retains_provenance(tmp_path, monkeypatch, long_file):
    permit = document("Operations handbook.txt", None, extraction_status="ready", has_full_content=True)
    quote = "Permit renewals close on Friday."
    padding = "Archive notes.\n" * (PASSAGE_CHARS // 4) if long_file else ""
    write_document(tmp_path, permit, (padding + quote).encode())
    judge = scripted_judge(monkeypatch, ["Permit renewal deadline"], claims={permit.id: {1: quote}})

    result = retrieve(monkeypatch, tmp_path, [permit], "permit renewals deadline")

    source, = result.sources
    assert quote in result.context
    assert source["source_kind"] == ("excerpt" if long_file else "full_text")
    assert source["supported_claims"][0]["quote"] == quote
    candidates = judge.await_args.args[2]
    assert candidates and all(len(candidate.text) <= PASSAGE_CHARS for candidate in candidates)


def test_pending_or_unreadable_documents_report_only_relevant_names(tmp_path, monkeypatch):
    processing = document("Permit application.pdf", None, extraction_status="processing", index_status="ready")
    binary = document("Permit manual.pdf", "JVBERi0xLjQ=", encoding="base64")
    corrupt = document("Permit record.txt", None, extraction_status="ready", index_status="error")
    unrelated = document("Cafeteria menu.pdf", None, extraction_status="pending")
    write_document(tmp_path, corrupt, b"\xff")
    judge = scripted_judge(monkeypatch, ["Permit rules"], missing=[1])

    result = retrieve(monkeypatch, tmp_path, [processing, binary, corrupt, unrelated], "permit rules")

    assert "正在识别" in result.context and "无需重新上传" in result.context
    assert "没有可读取的正文" in result.context
    assert all(doc.name in result.context for doc in (processing, binary, corrupt))
    assert unrelated.name not in result.context and "JVBER" not in result.context
    assert result.stats["pending_count"] == 1
    assert result.stats["unreadable_count"] == 2
    assert result.sources == []
    judge.assert_not_awaited()


def test_ready_index_supplies_original_excerpt_when_file_is_absent(tmp_path, monkeypatch):
    permit = document("Permit handbook.pdf", "Permit summary", summary_source="manual", has_full_content=True,
                      extraction_status="ready", index_status="ready")
    stale = document("Permit handbook draft.pdf", None, extraction_status="ready", index_status="pending")
    quote = "Permit renewals close on Friday."
    judge = scripted_judge(monkeypatch, ["Permit renewal deadline"], claims={permit.id: {1: quote}})

    result = retrieve(monkeypatch, tmp_path, [permit, stale], "permit renewals deadline", indexed=[
        (permit.id, permit.knowledge_base_id, quote),
        (permit.id, uuid.uuid4(), "Permit renewals close on Monday."),
        (stale.id, stale.knowledge_base_id, "Permit renewals close on Sunday."),
    ])

    source, = result.sources
    assert source["document_id"] == str(permit.id)
    assert source["source_kind"] == "indexed_excerpt"
    assert source["supported_claims"][0]["quote"] == quote
    assert quote in result.context
    assert [candidate.text for candidate in judge.await_args.args[2]] == [quote]
    _, chunk_sql = result.sql
    assert f"t_document_chunks.document_id IN ('{permit.id}')" in chunk_sql


def test_summary_is_reference_even_if_judge_offers_a_quote(tmp_path, monkeypatch):
    quote = "Permit renewals close on Friday."
    permit = document("Permit handbook.pdf", quote, summary_source="manual", index_status="pending")
    requirement = "Permit renewal deadline"
    scripted_judge(monkeypatch, [requirement], claims={permit.id: {1: quote}})

    result = retrieve(monkeypatch, tmp_path, [permit], "permit renewals deadline")

    source, = result.sources
    assert source["evidence_grade"] == "RELATED"
    assert source["summary_only"] is True and source["source_kind"] == "summary"
    assert source["supported_claims"] == []
    assert result.stats["evidence_status"] == "EVIDENCE_INSUFFICIENT"
    assert result.stats["missing_requirements"] == [requirement]


def test_lexical_recall_is_bounded_and_irrelevant_passages_are_omitted(tmp_path, monkeypatch):
    documents = [document(f"Permit note {i}.txt", "Permit office moved to the east entrance.")
                 for i in range(MAX_CANDIDATES + 3)]
    judge = scripted_judge(monkeypatch, ["Permit renewal deadline"], missing=[1])

    result = retrieve(monkeypatch, tmp_path, documents, "permit renewals deadline")

    assert len(judge.await_args.args[2]) == MAX_CANDIDATES
    assert result.stats["candidate_count"] == MAX_CANDIDATES
    assert result.stats["evidence_status"] == "EVIDENCE_INSUFFICIENT"
    assert result.sources == []
    assert "east entrance" not in result.context


def test_context_budget_preserves_whole_passages_and_updates_coverage(tmp_path, monkeypatch):
    map_quote = "The inventory map is on floor 2."
    hotline_quote = "The inventory hotline is 1234."
    map_doc = document("Inventory map.txt", map_quote + " Archive notes." * 45)
    hotline_doc = document("Inventory hotline.txt", hotline_quote)
    requirements = ["Inventory map location", "Inventory hotline number"]
    scripted_judge(monkeypatch, requirements, claims={map_doc.id: {1: map_quote}, hotline_doc.id: {2: hotline_quote}})

    result = retrieve(monkeypatch, tmp_path, [map_doc, hotline_doc], "inventory map and hotline", context_budget=460)

    source, = result.sources
    assert source["supported_claims"] == [{"requirement": requirements[1], "quote": hotline_quote}]
    assert result.stats["evidence_status"] == "EVIDENCE_INSUFFICIENT"
    assert result.stats["missing_requirements"] == requirements[:1]
    assert map_quote not in result.context and hotline_quote in result.context
    assert token_upper_bound(result.context) <= 460


def test_unavailable_judge_leaves_lexical_match_unverified(tmp_path, monkeypatch):
    permit = document("Permit handbook.txt", "Permit renewals close on Friday.")

    async def unavailable(_agent, _query, _candidates, *, trace):
        trace.update(judge_status="unverified", judge_error="model_unavailable")
        return None

    judge = AsyncMock(side_effect=unavailable)
    monkeypatch.setattr(knowledge, "judge_evidence", judge)
    result = retrieve(monkeypatch, tmp_path, [permit], "permit renewals deadline")

    judge.assert_awaited_once()
    source, = result.sources
    assert result.stats["evidence_status"] == "EVIDENCE_UNVERIFIED"
    assert result.stats["direct_count"] == 0
    assert source["evidence_grade"] == "UNVERIFIED"
    assert source["supported_claims"] == []
