"""Parent-Child Document Retriever.

Ranks child chunks and optionally returns their parent text as context.
Parent links are read from chunk metadata.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import List

from starlette.concurrency import run_in_threadpool

from cortexa.rag.bm25_search import chunk_metadata, load_searchable_chunks, rank_chunk_queries
from cortexa.rag.chunker import Chunk


@dataclass
class ParentChildConfig:
    """Configuration for parent-child chunking."""
    parent_chunk_size: int = 2000
    parent_chunk_overlap: int = 200
    child_chunk_size: int = 500
    child_chunk_overlap: int = 50
    separators: List[str] | None = None


def split_parent_child(
    text: str,
    config: ParentChildConfig | None = None,
) -> tuple[List[Chunk], dict[str, List[Chunk]]]:
    """Split document into parent chunks and their child chunks.

    Args:
        text: The full document text.
        config: Parent-child configuration.

    Returns:
        Tuple of (parent_chunks, mapping of parent_uuid_str -> child_chunks).
    """
    if config is None:
        config = ParentChildConfig()

    separators = config.separators or ["\n\n", "\n", "。", ".", " "]

    # Step 1: Split into parent chunks
    parent_chunks = _split_chunks(
        text,
        chunk_size=config.parent_chunk_size,
        chunk_overlap=config.parent_chunk_overlap,
        separators=separators,
    )

    # Assign UUIDs to parents
    for parent in parent_chunks:
        if parent.metadata is None:
            parent.metadata = {}
        parent.metadata["id"] = str(uuid.uuid4())

    # Step 2: For each parent chunk, split into child chunks
    parent_child_map: dict[str, List[Chunk]] = {}

    for parent in parent_chunks:
        parent_id = parent.metadata["id"]
        child_chunks = _split_chunks(
            parent.content,
            chunk_size=config.child_chunk_size,
            chunk_overlap=config.child_chunk_overlap,
            separators=separators,
        )

        # Tag children with parent reference
        for child in child_chunks:
            if child.metadata is None:
                child.metadata = {}
            child.metadata["parent_id"] = parent_id

        parent_child_map[parent_id] = child_chunks

    return parent_chunks, parent_child_map


def _split_chunks(
    text: str,
    chunk_size: int = 512,
    chunk_overlap: int = 128,
    separators: List[str] | None = None,
) -> List[Chunk]:
    """Split text into chunks using recursive character splitting."""
    from cortexa.rag.chunker import chunk_text
    return chunk_text(text, chunk_size=chunk_size, chunk_overlap=chunk_overlap, separators=separators)


async def index_parent_child(
    db_session,
    document_id: uuid.UUID,
    knowledge_base_id: uuid.UUID,
    text: str,
    config: ParentChildConfig | None = None,
) -> int:
    """Index a document using parent-child chunking.

    Creates parent chunks and child chunks in the DB, with child chunks
    referencing their parent for retrieval.

    Args:
        db_session: Async DB session.
        document_id: The document UUID.
        knowledge_base_id: The knowledge base UUID.
        text: The full document text.
        config: Parent-child chunking configuration.

    Returns:
        Number of child chunks created.
    """
    from cortexa.db.models import DocumentChunk

    if config is None:
        config = ParentChildConfig()

    # Split into parents and children
    parent_chunks, parent_child_map = split_parent_child(text, config)

    # Delete existing chunks for this document
    from sqlalchemy import delete
    await db_session.execute(
        delete(DocumentChunk).where(DocumentChunk.document_id == document_id)
    )

    child_count = 0

    # Store parent chunks and map temp IDs to DB UUIDs
    parent_id_map: dict[str, uuid.UUID] = {}  # temp_id -> db_uuid
    for parent in parent_chunks:
        db_parent_id = uuid.uuid4()
        parent_id_map[parent.metadata["id"]] = db_parent_id

        parent_record = DocumentChunk(
            id=db_parent_id,
            document_id=document_id,
            knowledge_base_id=knowledge_base_id,
            chunk_index=parent.index,
            content=parent.content,
            token_count=parent.token_count,
            metadata_json={"is_parent": True, "parent_chunk_size": config.parent_chunk_size},
        )
        db_session.add(parent_record)

    # Store child chunks with parent reference
    for parent_id_str, children in parent_child_map.items():
        parent_db_id = parent_id_map.get(parent_id_str)
        if not parent_db_id:
            continue

        for child in children:
            child_record = DocumentChunk(
                document_id=document_id,
                knowledge_base_id=knowledge_base_id,
                chunk_index=child.index,
                content=child.content,
                token_count=child.token_count,
                metadata_json={
                    "is_parent": False,
                    "parent_chunk_id": str(parent_db_id),
                    "parent_chunk_size": config.parent_chunk_size,
                },
            )
            db_session.add(child_record)
            child_count += 1

    await db_session.flush()
    return child_count


def _is_parent(metadata: object) -> bool:
    if not isinstance(metadata, dict):
        return False
    return str(metadata.get("is_parent", "")).casefold() in {"true", "1"}


def _parent_id(metadata: dict) -> uuid.UUID | None:
    value = metadata.get("parent_chunk_id") or metadata.get("parent_id")
    if value is None:
        return None
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


async def parent_child_retrieve(
    db_session,
    knowledge_base_ids: List[str],
    query_text: str,
    top_k: int = 5,
    search_fn=None,
    *,
    min_score: float = 0.0,
    use_parent_context: bool = True,
) -> List[dict]:
    """Rank child chunks and expand readable parent text within the same document."""
    if not knowledge_base_ids or not query_text.strip() or top_k <= 0:
        return []

    rows = await load_searchable_chunks(db_session, knowledge_base_ids)
    if not rows:
        return []
    children = [row for row in rows if not _is_parent(row.chunk_metadata)]
    if search_fn is None:
        child_results, = await run_in_threadpool(rank_chunk_queries, children, [query_text], None, min_score)
    else:
        readable = {row.chunk_id for row in children}
        hits = await search_fn(db_session, knowledge_base_ids, query_text, top_k * 2)
        child_results = [hit for hit in hits if hit.chunk_id in readable and hit.score >= min_score]

    by_id = {row.chunk_id: row for row in rows}
    matches = []
    seen = set()
    for child in child_results:
        row = by_id[child.chunk_id]
        metadata = chunk_metadata(row.chunk_metadata)
        parent = by_id.get(_parent_id(metadata)) if use_parent_context else None
        if parent is not None and (parent.document_id != row.document_id or parent.chunk_id == row.chunk_id):
            parent = None
        key = parent.chunk_id if parent is not None else row.chunk_id
        if key in seen:
            continue
        seen.add(key)
        matches.append({
            "chunk_id": row.chunk_id,
            "document_id": row.document_id,
            "document_name": row.document_name,
            "child_content": row.content[:2000],
            "parent_content": parent.content if parent is not None else row.content[:2000],
            "score": child.score,
            "is_parent_context": parent is not None,
            "metadata": metadata,
        })

    selected = matches[:top_k]
    counts = {
        "matched_count": len(matches),
        "selected_count": len(selected),
        "truncated": len(selected) < len(matches),
    }
    for match in selected:
        match["metadata"].update(counts)
    return selected
