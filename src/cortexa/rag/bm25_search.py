"""Generic lexical ranking and retrieval over indexed knowledge chunks."""

from __future__ import annotations

import math
import re
import unicodedata
import uuid
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

import jieba
from sqlalchemy import Row, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from cortexa.db.models import Document, DocumentChunk, KnowledgeBase


@dataclass
class BM25Result:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_name: str
    content: str
    score: float
    metadata: dict | None = None


class BM25:
    """Okapi BM25 scoring algorithm."""

    def __init__(self, k1: float = 1.5, b: float = 0.75):
        self.k1 = k1
        self.b = b
        self.doc_count = 0
        self.avg_doc_len = 0.0
        self.doc_lens: list[int] = []
        self.tf: list[Counter[str]] = []
        self.df: Counter[str] = Counter()

    def fit(self, documents: Sequence[Sequence[str]]) -> None:
        """Build an index from tokenized documents."""
        self.doc_count = len(documents)
        self.doc_lens = [len(doc) for doc in documents]
        self.avg_doc_len = sum(self.doc_lens) / self.doc_count if self.doc_count else 0.0
        self.tf = [Counter(doc) for doc in documents]
        self.df = Counter(term for frequencies in self.tf for term in frequencies)

    def score(self, query: Sequence[str], doc_idx: int) -> float:
        """Calculate BM25 score for a query against a document."""
        score = 0.0
        doc_len = self.doc_lens[doc_idx]
        for term in query:
            tf = self.tf[doc_idx][term]
            if tf == 0:
                continue
            df = self.df[term]
            idf = math.log(1 + (self.doc_count - df + 0.5) / (df + 0.5))
            length_norm = 1 - self.b + self.b * doc_len / self.avg_doc_len
            score += idf * tf * (self.k1 + 1) / (tf + self.k1 * length_norm)
        return score

    def search(self, query: Sequence[str], top_k: int | None = 10) -> list[tuple[int, float]]:
        """Return positive scores in descending order, with stable ties."""
        scores = []
        for index in range(self.doc_count):
            score = self.score(query, index)
            if score > 0:
                scores.append((index, score))
        scores.sort(key=lambda pair: pair[1], reverse=True)
        return scores[:top_k]


_HAN_RUN = re.compile(r"([\u3400-\u4dbf\u4e00-\u9fff\U00020000-\U000323af]+)")
_WORD = re.compile(r"[^\W_]+")


def tokenize(text: str) -> list[str]:
    """Segment Han text and keep other Unicode alphanumeric words and numbers."""
    normalized = unicodedata.normalize("NFKC", text).casefold()
    tokens = []
    for index, part in enumerate(_HAN_RUN.split(normalized)):
        if index % 2:
            tokens.extend(jieba.cut(part))
        else:
            tokens.extend(_WORD.findall(part))
    return tokens


def _build_bm25(documents: Sequence[str]) -> BM25:
    bm25 = BM25()
    bm25.fit([tokenize(document) for document in documents])
    return bm25


def bm25_rank(query: str, documents: Sequence[str], top_k: int | None = None) -> list[tuple[int, float]]:
    """Rank text by BM25, returning original list indices and positive scores."""
    query_tokens = tokenize(query)
    if not query_tokens or not documents or (top_k is not None and top_k <= 0):
        return []
    return _build_bm25(documents).search(query_tokens, top_k)


def index_is_ready(metadata: object) -> bool:
    """Check document metadata before relying on existing indexed chunks."""
    if metadata is None:
        return True
    if not isinstance(metadata, dict):
        return False
    if metadata.get("encoding") == "base64" or metadata.get("summary_scope") == "file_info":
        return False
    if metadata.get("extraction_status") not in (None, "ready"):
        return False
    index_status = metadata.get("index_status")
    if index_status is None:
        # Older indexes have neither a state nor a content revision.
        return metadata.get("content_revision") is None
    return index_status == "ready"


def chunk_metadata(value: object) -> dict:
    """Read stored chunk attributes for raw search results."""
    if not isinstance(value, dict):
        return {}
    derived_keys = {
        "evidence_grade", "entity_relation", "purpose", "relevance",
        "matched_count", "matched_document_count", "selected_count", "truncated",
    }
    return {key: item for key, item in value.items() if key not in derived_keys}


def valid_knowledge_base_ids(values: Sequence[str | uuid.UUID]) -> list[uuid.UUID]:
    ids = []
    for value in values:
        try:
            ids.append(uuid.UUID(str(value)))
        except ValueError:
            continue
    return list(dict.fromkeys(ids))


async def load_searchable_chunks(
    db: AsyncSession,
    knowledge_base_ids: Sequence[str | uuid.UUID],
    *,
    chunk_ids: Sequence[uuid.UUID] | None = None,
    with_embeddings: bool = False,
) -> list[Row]:
    """Read usable chunks from the supplied knowledge bases under ORM scoping."""
    kb_ids = valid_knowledge_base_ids(knowledge_base_ids)
    if not kb_ids or (chunk_ids is not None and not chunk_ids):
        return []
    today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
    statement = (
        select(
            DocumentChunk.id.label("chunk_id"),
            DocumentChunk.document_id,
            Document.name.label("document_name"),
            DocumentChunk.content,
            DocumentChunk.metadata_json.label("chunk_metadata"),
            Document.metadata_json.label("document_metadata"),
        )
        .join(Document, Document.id == DocumentChunk.document_id)
        .join(KnowledgeBase, KnowledgeBase.id == DocumentChunk.knowledge_base_id)
        .where(
            DocumentChunk.knowledge_base_id.in_(kb_ids),
            Document.knowledge_base_id == KnowledgeBase.id,
            KnowledgeBase.status == "active",
            Document.status == "active",
            or_(Document.valid_until.is_(None), Document.valid_until >= today),
            func.length(DocumentChunk.content) > 0,
        )
        .order_by(DocumentChunk.document_id, DocumentChunk.chunk_index, DocumentChunk.id)
    )
    if chunk_ids is not None:
        statement = statement.where(DocumentChunk.id.in_(chunk_ids))
    if with_embeddings:
        statement = statement.add_columns(DocumentChunk.embedding)
    result = await db.execute(statement)
    return [row for row in result.all() if row.content.strip() and index_is_ready(row.document_metadata)]


async def bm25_retrieve(
    db: AsyncSession,
    knowledge_base_ids: Sequence[str | uuid.UUID],
    query_text: str,
    top_k: int = 5,
    min_score: float = 0.0,
) -> list[BM25Result]:
    """Retrieve lexical matches from indexed chunk text."""
    if top_k <= 0 or not query_text.strip():
        return []

    rows = await load_searchable_chunks(db, knowledge_base_ids)
    rankings = await run_in_threadpool(rank_chunk_queries, rows, [query_text], top_k, min_score)
    return rankings[0]


def rank_chunk_queries(
    rows: Sequence[Row], queries: Sequence[str], top_k: int | None, min_score: float
) -> list[list[BM25Result]]:
    """Rank each query against the same readable chunk corpus."""
    if not rows:
        return [[] for _ in queries]
    bm25 = _build_bm25([row.content for row in rows])
    return [
        _format_ranked_chunks(rows, bm25.search(tokenize(query), top_k=None), top_k, min_score)
        for query in queries
    ]


def _format_ranked_chunks(
    rows: Sequence[Row], ranked: list[tuple[int, float]], top_k: int | None, min_score: float
) -> list[BM25Result]:
    matches = []
    seen = set()
    for index, score in ranked:
        if score < min_score:
            break
        row = rows[index]
        key = (row.document_id, row.content)
        if key not in seen:
            seen.add(key)
            matches.append((row, score))

    selected = matches[:top_k]
    counts = {
        "matched_count": len(matches),
        "matched_document_count": len({row.document_id for row, _score in matches}),
        "selected_count": len(selected),
        "truncated": len(selected) < len(matches),
    }
    return [
        BM25Result(
            chunk_id=row.chunk_id,
            document_id=row.document_id,
            document_name=row.document_name,
            content=row.content[:2000],
            score=score,
            metadata={**chunk_metadata(row.chunk_metadata), **counts},
        )
        for row, score in selected
    ]
