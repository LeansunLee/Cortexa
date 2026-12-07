"""Recall authorized knowledge passages and present their validated evidence."""

import os
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import and_, or_, select
from starlette.concurrency import run_in_threadpool

from cortexa.data import doc_storage
from cortexa.db.models import Document, DocumentChunk, KnowledgeBase
from cortexa.rag import bm25_search
from cortexa.rag.chunker import chunk_text
from cortexa.rag.evidence import MAX_CANDIDATES, PASSAGE_CHARS, EvidenceCandidate, SourceKind, judge_evidence

MAX_DOCS = max(1, min(int(os.getenv("KNOWLEDGE_MAX_DOCS", "10")), 50))

_SOURCE_LABELS = {
    "full_text": "完整正文",
    "excerpt": "正文节选",
    "indexed_excerpt": "索引节选",
    "legacy_text": "历史正文",
    "summary": "仅摘要",
}
_PURPOSE = {
    "DIRECT": "支持片段明确覆盖的事项",
    "RELATED": "相关参考",
    "BACKGROUND": "背景资料",
    "UNVERIFIED": "证据等级未判定",
}
_NOTICE = {
    "DIRECT_AVAILABLE": "[DIRECT_AVAILABLE] 仅 DIRECT 片段支持其明确覆盖的事项。",
    "EVIDENCE_INSUFFICIENT": (
        "Evidence Insufficient：当前资料缺少部分或全部所需的直接证据；"
        "这只表示未确认，不代表知识库没有相关资料。"
    ),
    "EVIDENCE_UNVERIFIED": (
        "[EVIDENCE_UNVERIFIED] 证据等级未判定；以下候选资料存在，仅作检索线索，"
        "不能据此断言知识库没有该资料。"
    ),
}


@dataclass
class KnowledgeMatches:
    candidates: list[EvidenceCandidate]
    scores: list[float]
    knowledge_base_ids: dict[str, str]
    pending: list[str]
    unreadable: list[str]
    truncated: bool = False


def _readable(text):
    return bool(text and text.strip() and not text.lstrip().startswith(("JVBER", "%PDF-")))


def _load_document(doc) -> tuple[SourceKind | None, str]:
    metadata = doc.metadata_json or {}
    extraction = metadata.get("extraction_status")
    if metadata.get("encoding") == "base64" or metadata.get("summary_scope") == "file_info":
        return None, ""
    if extraction in (None, "ready"):
        try:
            text = doc_storage.load_document_content(str(doc.id))
        except (OSError, UnicodeError):
            text = None
        if _readable(text):
            # Earlier copies may have written their summary to the text path.
            if not (metadata.get("pushed_from_document_id") and text == doc.content):
                return "full_text", text
    if not _readable(doc.content):
        return None, ""
    if extraction in (None, "ready") and metadata.get("summary_source") == "full":
        return "full_text", doc.content
    if (
        not metadata.get("summary_source")
        and not metadata.get("has_full_content")
        and not metadata.get("has_original")
        and extraction is None
        and "[全文已存储到文件系统]" not in doc.content
    ):
        return "legacy_text", doc.content
    return "summary", doc.content


def _rank_passages(query, documents, documents_text, indexed) -> KnowledgeMatches:
    rows, titles = [], []
    pending, unreadable = [], []
    for doc, (kind, text) in zip(documents, documents_text, strict=True):
        excerpts = indexed.get(doc.id, ())
        if kind == "summary" and excerpts and all(excerpt.strip() in text for excerpt in excerpts):
            # Legacy indexes sometimes contain only the same stored summary.
            excerpts = ()
        if excerpts:
            input_text = [("indexed_excerpt", excerpt) for excerpt in dict.fromkeys(excerpts)]
        elif kind:
            input_text = [(kind, text)]
        else:
            input_text = []
        for source_kind, content in input_text:
            parts = chunk_text(content, chunk_size=PASSAGE_CHARS, chunk_overlap=160, separators=[])
            if source_kind == "full_text" and len(parts) > 1:
                source_kind = "excerpt"
            rows.extend((doc, source_kind, part.content) for part in parts)
        if kind in (None, "summary") and not excerpts:
            titles.append((doc, kind))

    for index, _ in bm25_search.bm25_rank(query, [doc.name for doc, _ in titles]):
        doc, kind = titles[index]
        if (doc.metadata_json or {}).get("extraction_status") in {"pending", "processing"}:
            pending.append(doc.name)
        elif kind is None:
            unreadable.append(doc.name)

    candidates, scores, kb_ids = [], [], {}
    ranked = bm25_search.bm25_rank(query, [text for _, _, text in rows], MAX_CANDIDATES + 1)
    truncated = len(ranked) > MAX_CANDIDATES
    ranked = ranked[:MAX_CANDIDATES]
    if len(ranked) < MAX_CANDIDATES:
        found = {index for index, _ in ranked}
        represented = {rows[index][0].id for index in found}
        fallback = []
        for index, score in bm25_search.bm25_rank(query, [doc.name for doc, _, _ in rows]):
            doc_id = rows[index][0].id
            if doc_id in represented:
                continue
            fallback.append((index, score))
            represented.add(doc_id)
        ranked.extend(fallback[:MAX_CANDIDATES - len(ranked)])
    for index, score in ranked:
        doc, kind, text = rows[index]
        document_id = str(doc.id)
        candidates.append(EvidenceCandidate(f"p{len(candidates) + 1}", document_id, doc.name, kind, text))
        scores.append(score)
        kb_ids[document_id] = str(doc.knowledge_base_id)
    return KnowledgeMatches(candidates, scores, kb_ids, pending, unreadable, truncated)


async def collect_knowledge(agent, query, db) -> KnowledgeMatches:
    """Load candidate text within the caller's authorized knowledge scope."""
    bound_ids = []
    for kb_id in agent.knowledge_base_ids or []:
        try:
            bound_ids.append(uuid.UUID(str(kb_id)))
        except (ValueError, TypeError):
            continue
    result = await db.execute(
        select(Document).join(KnowledgeBase, Document.knowledge_base_id == KnowledgeBase.id)
        .where(
            KnowledgeBase.workspace_id == agent.workspace_id,
            KnowledgeBase.status == "active",
            or_(
                KnowledgeBase.agent_id == agent.id,
                and_(KnowledgeBase.agent_id.is_(None), KnowledgeBase.id.in_(bound_ids)),
            ),
            Document.status == "active",
            or_(
                Document.valid_until.is_(None),
                Document.valid_until >= datetime.now(ZoneInfo("Asia/Shanghai")).date(),
            ),
        )
        .order_by(Document.id)
    )
    documents = list(result.scalars().all())
    documents_text = await run_in_threadpool(lambda: [_load_document(doc) for doc in documents])
    chunkable = {
        doc.id: doc.knowledge_base_id
        for doc, (kind, _) in zip(documents, documents_text, strict=True)
        if kind in (None, "summary") and bm25_search.index_is_ready(doc.metadata_json)
    }
    indexed = defaultdict(list)
    if chunkable:
        result = await db.execute(
            select(DocumentChunk.document_id, DocumentChunk.knowledge_base_id, DocumentChunk.content)
            .where(DocumentChunk.document_id.in_(chunkable))
            .order_by(DocumentChunk.document_id, DocumentChunk.chunk_index, DocumentChunk.id)
        )
        for document_id, kb_id, text in result.all():
            if chunkable.get(document_id) == kb_id and _readable(text):
                indexed[document_id].append(text)
    return await run_in_threadpool(_rank_passages, query, documents, documents_text, indexed)


async def format_knowledge(agent, query, matches, sources, stats, *, context_budget) -> str:
    """Judge once and fit complete, quoted passages into the context budget."""
    from cortexa.runtime.loop import token_upper_bound

    judge_trace = {"judge_status": "no_candidates"}
    candidates = matches.candidates
    review = await judge_evidence(agent, query, candidates, trace=judge_trace) if candidates else None
    verdicts = {verdict.candidate_id: verdict for verdict in review.verdicts} if review else {}
    grades = {key: verdict.grade for key, verdict in verdicts.items()}
    ranking, groups, covered = [], {}, set()
    grade_counts = defaultdict(int)
    omitted_direct = False
    status_reserve = max(token_upper_bound(notice) - token_upper_bound("") for notice in _NOTICE.values())
    grade_order = {grade: index for index, grade in enumerate(_PURPOSE)}
    ordered = sorted(zip(candidates, matches.scores, strict=True), key=lambda item: grade_order.get(
        grades.get(item[0].candidate_id, "UNVERIFIED"), len(grade_order)
    ))
    for candidate, score in ordered:
        verdict = verdicts.get(candidate.candidate_id)
        grade = grades.get(candidate.candidate_id, "UNVERIFIED")
        decision = {
            "candidate_id": candidate.candidate_id,
            "document_id": candidate.document_id,
            "name": candidate.name,
            "score": score,
            "source_kind": candidate.source_kind,
            "evidence_grade": grade,
            "reason": verdict.reason if verdict else judge_trace.get("judge_error"),
        }
        ranking.append(decision)
        if grade == "IRRELEVANT":
            decision["omitted"] = "irrelevant"
            continue
        group = groups.get(candidate.document_id)
        if group and group["grade"] != grade:
            decision["omitted"] = "higher_grade_selected"
            continue
        if not group and (
            len(groups) >= MAX_DOCS
            or (grade in {"RELATED", "BACKGROUND"} and grade_counts[grade] >= 2)
        ):
            decision["omitted"] = "source_limit"
            omitted_direct |= grade == "DIRECT"
            continue
        claims = verdict.supported_claims if verdict else []
        span = f"[{grade}] [{_SOURCE_LABELS[candidate.source_kind]}]"
        if claims:
            labels = dict.fromkeys(review.requirements[claim.requirement - 1] for claim in claims)
            span += " 覆盖：" + "、".join(labels)[:160]
        span += "\n" + candidate.text
        heading = f"### {candidate.name}\n" if not group else ""
        trial = "\n\n".join([*(part["block"] for part in groups.values()), heading + span])
        if token_upper_bound(trial) + status_reserve + 4 > context_budget:
            decision["omitted"] = "context_budget"
            omitted_direct |= grade == "DIRECT"
            continue
        if group is None:
            group = groups[candidate.document_id] = {"candidate": candidate, "grade": grade,
                                                     "block": heading + span, "claims": []}
            grade_counts[grade] += 1
        else:
            group["block"] += "\n\n" + span
        group["claims"].extend(claims)
        covered.update(claim.requirement for claim in claims)
        decision["injected"] = True

    missing = []
    if review:
        missing = [text for index, text in enumerate(review.requirements, 1)
                   if index not in covered or index in review.missing]
    if candidates and review is None:
        evidence_status = "EVIDENCE_UNVERIFIED"
    elif grade_counts["DIRECT"] and not missing:
        evidence_status = "DIRECT_AVAILABLE"
    else:
        evidence_status = "EVIDENCE_INSUFFICIENT"
    notice = _NOTICE[evidence_status]
    context = "\n\n".join([notice, *(group["block"] for group in groups.values())])
    if missing:
        detail = "未覆盖事项：" + "；".join(missing)
        context_with_detail = context.replace(notice, notice + "\n" + detail, 1)
        if token_upper_bound(context_with_detail) <= context_budget:
            context = context_with_detail
    for names, message in (
        (matches.pending, "文档正在识别，稍后可重试，无需重新上传"),
        (matches.unreadable, "没有可读取的正文"),
    ):
        if names:
            addition = f"\n\n{message}：" + "、".join(names[:MAX_CANDIDATES])
            if token_upper_bound(context + addition) <= context_budget:
                context += addition
    if token_upper_bound(context) > context_budget:
        context = ""

    summary_count = sum(g["candidate"].source_kind == "summary" for g in groups.values())
    retrieval_stats = {
        "matched_count": len({item["document_id"] for item in ranking if item["evidence_grade"] != "IRRELEVANT"}),
        "selected_count": len(groups),
        "candidate_count": len(candidates),
        "direct_count": grade_counts["DIRECT"],
        "summary_only_count": summary_count,
        "evidence_status": evidence_status,
        "missing_requirements": missing,
        "truncated": omitted_direct or matches.truncated,
    }
    if stats is not None:
        stats.update(retrieval_stats, pending_count=len(matches.pending), unreadable_count=len(matches.unreadable),
                     retrieval_trace={**retrieval_stats, "query": query, "ranking": ranking, "judge": judge_trace,
                                      "injected_ids": list(groups), "context_budget": context_budget,
                                      "injected_context": context})
    if sources is not None:
        conflict_documents = {c.document_id for c in candidates
                              if c.candidate_id in verdicts and verdicts[c.candidate_id].conflict}
        for group in groups.values():
            candidate, grade = group["candidate"], group["grade"]
            claims = [{"requirement": review.requirements[c.requirement - 1], "quote": c.quote}
                      for c in group["claims"]]
            sources.append({
                "type": "knowledge_base",
                "name": candidate.name,
                "id": matches.knowledge_base_ids[candidate.document_id],
                "document_id": candidate.document_id,
                "description": group["block"].partition("\n")[2],
                "doc_count": 1,
                "evidence_grade": grade,
                "purpose": _PURPOSE[grade],
                "source_kind": candidate.source_kind,
                "summary_only": candidate.source_kind == "summary",
                "supported_claims": claims,
                "conflict": candidate.document_id in conflict_documents,
                "judge_status": judge_trace["judge_status"],
                **retrieval_stats,
            })
    return context


async def retrieve_knowledge(
    agent, query_text: str, db, sources=None, stats=None, *, context_budget: int = 6000
) -> str:
    if not query_text or not query_text.strip():
        return ""
    matches = await collect_knowledge(agent, query_text, db)
    return await format_knowledge(agent, query_text, matches, sources, stats, context_budget=context_budget)
