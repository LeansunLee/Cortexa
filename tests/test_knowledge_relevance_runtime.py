"""Actual PostgreSQL retrieval boundary; no production schema or model calls."""

import asyncio
import uuid

import pytest
from test_goal_collaboration import URL, setup

from cortexa.db.models import Document, DocumentChunk, KnowledgeBase
from cortexa.rag.bm25_search import bm25_retrieve
from cortexa.rag.retriever import retrieve_relevant_chunks


@pytest.mark.skipif(not URL, reason="Isolated PostgreSQL required")
def test_real_bm25_returns_authorized_raw_recall_without_evidence_grades(tmp_path, monkeypatch):
    async def scenario():
        async with setup(tmp_path, monkeypatch) as ctx:
            kb = KnowledgeBase(
                id=uuid.uuid4(), workspace_id=ctx.source.workspace_id, agent_id=ctx.source.id, name="测试授权资料"
            )
            target = Document(
                id=uuid.uuid4(), knowledge_base_id=kb.id, name="区域执行记录", content="清库案例记录 132"
            )
            variant = Document(
                id=uuid.uuid4(), knowledge_base_id=kb.id, name="同主题复盘", content="清库案例复盘，售出 300 台"
            )
            unrelated = Document(
                id=uuid.uuid4(), knowledge_base_id=kb.id, name="公司介绍", content="公司历史与组织架构"
            )
            stale = Document(
                id=uuid.uuid4(), knowledge_base_id=kb.id, name="待重建索引", content="清库案例旧数据",
                metadata_json={"index_status": "pending"},
            )
            hidden_kb = KnowledgeBase(
                id=uuid.uuid4(), workspace_id=ctx.source.workspace_id,
                agent_id=ctx.targets[1].id, name="未授权的其他Agent资料",
            )
            hidden = Document(
                id=uuid.uuid4(), knowledge_base_id=hidden_kb.id, name="清库案例秘密", content="清库案例记录 900"
            )
            async with ctx.store.sessions() as db:
                db.add_all([kb, hidden_kb])
                await db.flush()
                db.add_all([target, variant, unrelated, stale, hidden])
                await db.flush()
                db.add_all([
                    DocumentChunk(
                        id=uuid.uuid4(), document_id=doc.id, knowledge_base_id=doc.knowledge_base_id,
                        chunk_index=0, content=doc.content,
                    )
                    for doc in (target, variant, unrelated, stale, hidden)
                ])
                await db.commit()

            async with ctx.store.sessions() as db:
                results = await bm25_retrieve(db, [str(kb.id)], "清库案例", top_k=10)
                ids = {result.document_id for result in results}
                assert {target.id, variant.id} <= ids
                assert unrelated.id not in ids and hidden.id not in ids and stale.id not in ids
                assert all("evidence_grade" not in result.metadata for result in results)

                rag = await retrieve_relevant_chunks(db, [str(kb.id)], "清库案例", top_k=10)
                rag_ids = {result.document_id for result in rag}
                assert {target.id, variant.id} <= rag_ids
                assert unrelated.id not in rag_ids and hidden.id not in rag_ids and stale.id not in rag_ids
                assert all("evidence_grade" not in (result.metadata or {}) for result in rag)

    asyncio.run(scenario())