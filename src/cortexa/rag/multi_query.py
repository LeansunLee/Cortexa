"""Multi-Query retrieval with Reciprocal Rank Fusion (RRF).

Generates multiple query variants using LLM, retrieves results for each,
and merges them using RRF to improve recall.
"""

from __future__ import annotations

import json
import logging
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from cortexa.usage.context import usage_action

logger = logging.getLogger(__name__)


@dataclass
class MultiQueryConfig:
    """Configuration for multi-query retrieval."""
    num_variants: int = 3
    top_k_per_variant: int = 5
    rrf_k: int = 60  # RRF constant (higher = less weight to top ranks)
    prompt_template: str = (
        "为文档检索改写下方原始查询，最多生成 {num_variants} 个不同措辞的同义查询。\n"
        "保留原始问题中的主题、限制条件和不确定性。不要解答问题或引入新的事实。\n"
        "只返回由字符串组成的 JSON 数组。\n\n"
        "原始查询：{query}"
    )


def _query_key(query: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", query).casefold().split())


@usage_action("retrieval_rewrite", source="knowledge")
def generate_query_variants(
    query: str,
    llm=None,
    config: MultiQueryConfig | None = None,
) -> list[str]:
    """Return the original query and distinct paraphrases from a supplied model."""
    variants = [query]
    config = config or MultiQueryConfig()
    if llm is None or config.num_variants <= 0 or not query.strip():
        return variants

    try:
        prompt = config.prompt_template.format(query=query, num_variants=config.num_variants)
        response = llm.invoke(prompt)
        content = getattr(response, "text", None) or getattr(response, "content", response)
        if not isinstance(content, str):
            return variants
        candidates = json.loads(content)
    except Exception:
        logger.debug("Could not generate query variants", exc_info=True)
        return variants

    if not isinstance(candidates, list) or any(
        not isinstance(candidate, str) or not candidate.strip() or len(candidate) > 4000
        for candidate in candidates
    ):
        return variants

    seen = {_query_key(query)}
    for candidate in candidates:
        key = _query_key(candidate)
        if key in seen:
            continue
        variants.append(candidate.strip())
        seen.add(key)
        if len(variants) > config.num_variants:
            break
    return variants


def reciprocal_rank_fusion(
    result_lists: Sequence[Sequence[dict[str, Any]]],
    k: int = 60,
    *,
    weights: Sequence[float] | None = None,
) -> list[dict[str, Any]]:
    """Fuse ranked results by ID, with at most one contribution per list."""
    weights = [1.0] * len(result_lists) if weights is None else weights
    scores: dict[str, float] = {}
    entries: dict[str, dict[str, Any]] = {}

    for results, weight in zip(result_lists, weights, strict=True):
        if weight <= 0:
            continue
        seen = set()
        for result in results:
            result_id = result.get("id") or result.get("chunk_id")
            if result_id is None or str(result_id) in seen:
                continue
            key = str(result_id)
            seen.add(key)
            scores[key] = scores.get(key, 0.0) + weight / (k + len(seen))
            entries.setdefault(key, result)

    return [
        {**entries[key], "rrf_score": scores[key]}
        for key in sorted(scores, key=scores.__getitem__, reverse=True)
    ]


def multi_query_retrieve(
    query: str,
    search_fn: Callable[[str, int], list[dict[str, Any]]],
    llm=None,
    config: MultiQueryConfig | None = None,
    top_k: int = 5,
) -> list[dict[str, Any]]:
    """Perform multi-query retrieval with RRF fusion.

    Args:
        query: The original user query.
        search_fn: A callable that takes (query_text, top_k) and returns
                   a list of dicts with 'id'/'chunk_id' and 'score' keys.
        llm: LLM instance for generating query variants.
        config: MultiQuery configuration.
        top_k: Final number of results to return.

    Returns:
        Merged and ranked results.
    """
    if not query.strip() or top_k <= 0:
        return []
    config = config or MultiQueryConfig()
    variants = generate_query_variants(query, llm, config)

    result_lists = []
    for variant in variants:
        try:
            result_lists.append(search_fn(variant, config.top_k_per_variant))
        except Exception:
            logger.debug("Search failed for a query variant", exc_info=True)

    if len(variants) == 1:
        return result_lists[0][:top_k] if result_lists else []
    return reciprocal_rank_fusion(result_lists, k=config.rrf_k)[:top_k]
