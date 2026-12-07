"""RAG retrieval service - unified retrieval with multiple strategies.

Supports BM25, HyDE, Multi-Query, Ensemble, and Parent-Child retrieval.
"""

from __future__ import annotations

import logging
import math
import os
import struct
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import List, Literal

from sqlalchemy import Row, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from cortexa.db.models import Document, DocumentChunk, KnowledgeBase
from cortexa.rag.bm25_search import BM25Result, chunk_metadata, load_searchable_chunks, valid_knowledge_base_ids

logger = logging.getLogger(__name__)


@dataclass
class RetrievalResult:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_name: str
    content: str
    score: float
    metadata: dict | None = None


@dataclass
class RetrievalConfig:
    """Unified configuration for all retrieval strategies."""
    strategy: Literal["bm25", "hyde", "multi_query", "ensemble", "parent_child"] = "bm25"
    top_k: int = 5
    min_score: float = 0.0
    # HyDE specific
    hyde_prompt_template: str | None = None
    # Multi-Query specific
    num_query_variants: int = 3
    rrf_k: int = 60
    # Ensemble specific
    bm25_weight: float = 0.5
    vector_weight: float = 0.5
    # Parent-Child specific
    use_parent_context: bool = True


async def retrieve_relevant_chunks(
    db: AsyncSession,
    knowledge_base_ids: List[str],
    query_text: str,
    top_k: int = 5,
    min_score: float = 0.0,
    strategy: str = "bm25",
    config: RetrievalConfig | None = None,
) -> List[RetrievalResult]:
    """Return raw chunk matches from the selected retrieval strategy."""
    if not knowledge_base_ids or not query_text.strip():
        return []

    kb_ids = [str(kb_id) for kb_id in valid_knowledge_base_ids(knowledge_base_ids)]
    if not kb_ids:
        return []

    max_top_k = int(os.getenv("KNOWLEDGE_SEARCH_MAX_TOP_K", "50"))
    top_k = max(1, min(int(top_k), max_top_k, 50))
    config = replace(config or RetrievalConfig(), strategy=strategy, top_k=top_k, min_score=min_score)
    retrieve = {
        "hyde": _retrieve_hyde,
        "multi_query": _retrieve_multi_query,
        "ensemble": _retrieve_ensemble,
        "parent_child": _retrieve_parent_child,
    }.get(strategy, _retrieve_bm25)
    try:
        return await retrieve(db, kb_ids, query_text, config)
    except Exception:
        logger.exception("Knowledge retrieval failed (strategy=%s)", strategy)
        return []


async def _retrieve_bm25(
    db: AsyncSession,
    knowledge_base_ids: List[str],
    query_text: str,
    config: RetrievalConfig,
) -> List[RetrievalResult]:
    """BM25-only retrieval."""
    from cortexa.rag.bm25_search import bm25_retrieve
    results = await bm25_retrieve(db, knowledge_base_ids, query_text, config.top_k, config.min_score)
    return _from_bm25(results)


def _from_bm25(results: List[BM25Result]) -> List[RetrievalResult]:
    return [
        RetrievalResult(r.chunk_id, r.document_id, r.document_name, r.content, r.score, r.metadata)
        for r in results
    ]


def _create_retrieval_model():
    from cortexa.config.llm_providers import create_llm, get_provider_config, resolve_model_name

    try:
        name = resolve_model_name(scenario="rag_retrieval")
        provider = get_provider_config(name)
        if provider.kind in {"openai", "anthropic"} and not provider.api_key.strip():
            return None
        return create_llm(name)
    except Exception:
        logger.debug("Retrieval model is unavailable", exc_info=True)
        return None


def _hyde_embedding(query: str, prompt_template: str | None) -> list[float]:
    from cortexa.rag.embedder import embed_query
    from cortexa.rag.hyde import generate_hypothetical_answer

    model = _create_retrieval_model()
    if model is None:
        return []
    hypothetical = generate_hypothetical_answer(query, llm=model, prompt_template=prompt_template)
    if not hypothetical.hypothetical_answer:
        return []
    return embed_query(hypothetical.hypothetical_answer)


async def _retrieve_hyde(
    db: AsyncSession,
    knowledge_base_ids: List[str],
    query_text: str,
    config: RetrievalConfig,
) -> List[RetrievalResult]:
    """Search with the embedding of a hypothetical document passage."""
    from cortexa.rag.bm25_search import rank_chunk_queries

    rows = await load_searchable_chunks(db, knowledge_base_ids, with_embeddings=True)
    if not rows:
        return []
    if any(row.embedding for row in rows):
        try:
            embedding = await run_in_threadpool(_hyde_embedding, query_text, config.hyde_prompt_template)
            results = await run_in_threadpool(_rank_vector_chunks, rows, embedding, config)
        except Exception:
            logger.debug("HyDE search is unavailable", exc_info=True)
        else:
            if results:
                return results
    rankings = await run_in_threadpool(rank_chunk_queries, rows, [query_text], config.top_k, config.min_score)
    return _from_bm25(rankings[0])


async def _retrieve_multi_query(
    db: AsyncSession,
    knowledge_base_ids: List[str],
    query_text: str,
    config: RetrievalConfig,
) -> List[RetrievalResult]:
    """Fuse lexical rankings for the original query and model paraphrases."""
    from cortexa.rag.bm25_search import rank_chunk_queries
    from cortexa.rag.multi_query import MultiQueryConfig, generate_query_variants

    rows = await load_searchable_chunks(db, knowledge_base_ids)
    if not rows:
        return []
    mq_config = MultiQueryConfig(num_variants=config.num_query_variants, rrf_k=config.rrf_k)
    model = _create_retrieval_model() if mq_config.num_variants > 0 else None
    variants = await run_in_threadpool(generate_query_variants, query_text, model, mq_config)
    metadata = {"variants_used": variants}
    candidate_limit = config.top_k if len(variants) == 1 else config.top_k * 2
    rankings = await run_in_threadpool(rank_chunk_queries, rows, variants, candidate_limit, config.min_score)
    result_lists = [_from_bm25(results) for results in rankings]
    if len(variants) == 1:
        return [
            replace(result, metadata={**(result.metadata or {}), **metadata})
            for result in result_lists[0]
        ]
    return _fuse_results(result_lists, config, metadata)


async def _retrieve_ensemble(
    db: AsyncSession,
    knowledge_base_ids: List[str],
    query_text: str,
    config: RetrievalConfig,
) -> List[RetrievalResult]:
    """Fuse lexical and vector rankings with their configured weights."""
    from cortexa.rag.bm25_search import rank_chunk_queries
    from cortexa.rag.embedder import embed_query

    rows = await load_searchable_chunks(db, knowledge_base_ids, with_embeddings=True)
    if not rows:
        return []
    candidate_config = replace(config, top_k=config.top_k * 2)
    bm25_results = []
    if config.bm25_weight > 0:
        rankings = await run_in_threadpool(rank_chunk_queries, rows, [query_text],
                                           candidate_config.top_k, candidate_config.min_score)
        bm25_results = _from_bm25(rankings[0])

    vector_results = []
    if config.vector_weight > 0 and any(row.embedding for row in rows):
        try:
            embedding = await run_in_threadpool(embed_query, query_text)
            vector_results = await run_in_threadpool(_rank_vector_chunks, rows, embedding, candidate_config)
        except Exception:
            logger.debug("Ensemble vector search is unavailable", exc_info=True)

    return _fuse_results(
        [bm25_results, vector_results], config, {"strategy": "ensemble"},
        weights=[config.bm25_weight, config.vector_weight],
    )


def _fuse_results(
    rankings: List[List[RetrievalResult]],
    config: RetrievalConfig,
    metadata: dict,
    *,
    weights: List[float] | None = None,
) -> List[RetrievalResult]:
    from cortexa.rag.multi_query import reciprocal_rank_fusion

    entries = [[{"chunk_id": result.chunk_id, "result": result} for result in group] for group in rankings]
    merged = reciprocal_rank_fusion(entries, k=config.rrf_k, weights=weights)
    # A source with capped candidates cannot tell us the total number of fused matches.
    limited_source = any(
        group and (weights is None or weights[index] > 0) and (group[0].metadata or {}).get("truncated")
        for index, group in enumerate(rankings)
    )
    counts = (
        {"truncated": True} if limited_source else
        {"matched_count": len(merged), "truncated": len(merged) > config.top_k}
    )
    counts["selected_count"] = min(len(merged), config.top_k)
    return [
        replace(
            entry["result"],
            score=entry["rrf_score"],
            metadata={**chunk_metadata(entry["result"].metadata), **metadata, **counts},
        )
        for entry in merged[:config.top_k]
    ]


async def _retrieve_parent_child(
    db: AsyncSession,
    knowledge_base_ids: List[str],
    query_text: str,
    config: RetrievalConfig,
) -> List[RetrievalResult]:
    """Parent-Child retrieval: search children, return parents."""
    from cortexa.rag.parent_child import parent_child_retrieve

    results = await parent_child_retrieve(
        db, knowledge_base_ids, query_text, config.top_k,
        min_score=config.min_score, use_parent_context=config.use_parent_context,
    )

    return [
        RetrievalResult(
            chunk_id=r["chunk_id"],
            document_id=r["document_id"],
            document_name=r["document_name"],
            content=r["parent_content"] if config.use_parent_context else r["child_content"],
            score=r["score"],
            metadata={
                **r["metadata"],
                "child_content": r["child_content"],
                "is_parent_context": r["is_parent_context"],
            },
        )
        for r in results
    ]


def _rank_vector_chunks(rows: Sequence[Row], embedding: List[float], config: RetrievalConfig) -> List[RetrievalResult]:
    """Rank using cosine similarity over the stored float32 byte arrays."""
    query_norm = math.hypot(*embedding)
    if query_norm == 0 or not math.isfinite(query_norm):
        return []
    decoder = struct.Struct(f"{len(embedding)}f")
    ranked = []
    for row in rows:
        if not row.embedding or len(row.embedding) != decoder.size:
            continue
        vector = decoder.unpack(row.embedding)
        norm = math.hypot(*vector)
        if norm == 0 or not math.isfinite(norm):
            continue
        score = sum(a * b for a, b in zip(embedding, vector, strict=True)) / (query_norm * norm)
        if math.isfinite(score) and score >= config.min_score:
            ranked.append((row, min(score, 1.0)))
    ranked.sort(key=lambda match: match[1], reverse=True)
    matches = ranked[:config.top_k]
    counts = {
        "matched_count": len(ranked),
        "selected_count": len(matches),
        "truncated": len(matches) < len(ranked),
    }
    return [
        RetrievalResult(row.chunk_id, row.document_id, row.document_name, row.content[:2000], score,
                        {**chunk_metadata(row.chunk_metadata), **counts})
        for row, score in matches
    ]


async def index_document(
    db: AsyncSession,
    document_id: uuid.UUID,
    knowledge_base_id: uuid.UUID,
) -> int:
    """Index a document: chunk it, embed it, and store in DB.

    Returns the number of chunks created.
    """
    from cortexa.rag.chunker import chunk_text

    # Load document
    doc = await db.get(Document, document_id)
    if not doc:
        return 0
    from cortexa.data.doc_storage import load_document_content
    content = await run_in_threadpool(load_document_content, str(doc.id))
    content = content if content is not None else doc.content or ''
    if not content.strip() or (doc.metadata_json or {}).get('encoding') == 'base64' or content.startswith('JVBER'):
        return 0

    # Index the full document, not only the database summary.
    chunks = chunk_text(content)
    if not chunks:
        return 0

    # Delete existing chunks for this document
    from sqlalchemy import delete
    await db.execute(
        delete(DocumentChunk).where(DocumentChunk.document_id == document_id)
    )

    # Generate embeddings
    chunk_texts = [c.content for c in chunks]
    embeddings = []
    try:
        from cortexa.rag.embedder import embed_texts
        embeddings = await run_in_threadpool(embed_texts, chunk_texts)
    except Exception as e:
        print(f"[RAG] Embedding generation failed: {e}")

    # Store chunks with embeddings
    for i, chunk in enumerate(chunks):
        embedding_bytes = None
        if i < len(embeddings) and embeddings[i]:
            try:
                from cortexa.rag.embedder import embedding_to_bytes
                embedding_bytes = embedding_to_bytes(embeddings[i])
            except Exception as e:
                print(f"[RAG] Embedding serialization failed for chunk {i}: {e}")

        chunk_record = DocumentChunk(
            document_id=document_id,
            knowledge_base_id=knowledge_base_id,
            chunk_index=chunk.index,
            content=chunk.content,
            token_count=chunk.token_count,
            embedding=embedding_bytes,
            metadata_json=chunk.metadata,
        )
        db.add(chunk_record)

    await db.flush()
    return len(chunks)


# --- Public KB Priority Rules ---


async def classify_knowledge_bases(
    db: AsyncSession,
    kb_ids: List[str],
) -> tuple[List[str], List[str]]:
    """Classify knowledge base IDs into public (workspace-level) and agent-specific.

    Public KBs have agent_id = NULL in the knowledge_bases table.
    Agent-specific KBs have agent_id != NULL.

    Args:
        db: Async database session.
        kb_ids: List of knowledge base ID strings.

    Returns:
        Tuple of (public_kb_ids, agent_specific_kb_ids).
    """
    valid_ids = valid_knowledge_base_ids(kb_ids)
    if not valid_ids:
        return [], []

    rows = (await db.execute(select(KnowledgeBase.id, KnowledgeBase.agent_id).where(
        KnowledgeBase.id.in_(valid_ids), KnowledgeBase.status == "active"
    ))).all()
    public_ids = [str(kb_id) for kb_id, agent_id in rows if agent_id is None]
    agent_ids = [str(kb_id) for kb_id, agent_id in rows if agent_id is not None]
    return public_ids, agent_ids


async def retrieve_with_priority(
    db: AsyncSession,
    knowledge_base_ids: List[str],
    query_text: str,
    top_k: int = 5,
    min_score: float = 0.0,
    strategy: str = "bm25",
    config: RetrievalConfig | None = None,
    public_boost: float = 0.15,
) -> List[RetrievalResult]:
    """Retrieve with public KB priority rule.

    Rule: When a workspace public KB and agent-specific KB have conflicting
    content, the public KB results take priority.

    Implementation:
    1. Classify KBs into public and agent-specific groups
    2. Retrieve from both groups
    3. Boost public KB scores by public_boost
    4. Merge and re-rank by score

    Args:
        db: Async database session.
        knowledge_base_ids: List of knowledge base IDs.
        query_text: The search query.
        top_k: Number of results to return.
        min_score: Minimum score threshold.
        strategy: Retrieval strategy.
        config: Retrieval configuration.
        public_boost: Score boost for public KB results (default 0.15).

    Returns:
        Merged and ranked results with public KB priority.
    """
    if not knowledge_base_ids or not query_text.strip():
        return []

    # Classify KBs
    public_ids, agent_ids = await classify_knowledge_bases(db, knowledge_base_ids)

    if not public_ids and not agent_ids:
        return []

    # If only one type, just retrieve normally
    if not agent_ids:
        return await retrieve_relevant_chunks(
            db, public_ids, query_text, top_k, min_score, strategy, config
        )
    if not public_ids:
        return await retrieve_relevant_chunks(
            db, agent_ids, query_text, top_k, min_score, strategy, config
        )

    # Retrieve from both groups
    all_results: List[RetrievalResult] = []

    # Public KB results (with boost)
    if public_ids:
        public_results = await retrieve_relevant_chunks(
            db, public_ids, query_text, top_k * 2, min_score, strategy, config
        )
        for r in public_results:
            r.score = r.score + public_boost
            if r.metadata is None:
                r.metadata = {}
            r.metadata["kb_type"] = "public"
            r.metadata["original_score"] = r.score - public_boost
        all_results.extend(public_results)

    # Agent-specific KB results (no boost)
    if agent_ids:
        agent_results = await retrieve_relevant_chunks(
            db, agent_ids, query_text, top_k * 2, min_score, strategy, config
        )
        for r in agent_results:
            if r.metadata is None:
                r.metadata = {}
            r.metadata["kb_type"] = "agent"
            r.metadata["original_score"] = r.score
        all_results.extend(agent_results)

    seen_contents: dict[str, RetrievalResult] = {}
    for result in sorted(all_results, key=lambda item: item.score, reverse=True):
        seen_contents.setdefault(result.content, result)
    return list(seen_contents.values())[:top_k]
