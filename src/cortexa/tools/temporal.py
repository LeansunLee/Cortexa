"""搜索结果的时效处理（A+B 组合）。

A（召回）：检测时效类提问时，在检索词里追加当前年月，让搜索引擎优先返回
   近期内容。
B（甄别）：对返回的页面抓取发布时间元数据（meta / JSON-LD / <time>），
   按时间排序，并明确标注哪些结果有可核实的发布时间、哪些没有。

为什么要抓取：实测搜索引擎返回的 ``publishedDate`` 几乎总是 None，日期只
存在于目标页面本身，所以只能在结果级做二次甄别。
"""

from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta, timezone

# 时效类提问：这些词说明用户要的是"近期"内容
RECENCY_PATTERNS = (
    r"最近|近期|近况|最新|今日|今天|本日|当天|这周|本周|这月|本月|"
    r"今早|今晚|昨日|昨天|前天|新消息|新闻|动态|时事|快讯|"
    r"\brecent\b|\blatest\b|\btoday\b|\bnews\b|\bbreaking\b|\bcurrent\b"
)
_RECENCY_RE = re.compile(RECENCY_PATTERNS, re.I)

# 明确的历史/存档类提问，不做时间增强
_HISTORICAL_RE = re.compile(
    r"历史|往年|历年|以前|过去|曾经|当年|回顾|档案|起源|成立时|"
    r"\bhistor(y|ical)\b|\barchive\b|\bfounded\b",
    re.I,
)

# 页面元数据里的日期字段（按可靠性排序）
_META_PATTERNS = (
    r'<meta[^>]+property=["\']article:published_time["\'][^>]+content=["\']([^"\']+)',
    r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']article:published_time["\']',
    r'<meta[^>]+name=["\']pubdate["\'][^>]+content=["\']([^"\']+)',
    r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+name=["\']pubdate["\']',
    r'<meta[^>]+itemprop=["\']datePublished["\'][^>]+content=["\']([^"\']+)',
    r'<meta[^>]+property=["\']og:release_date["\'][^>]+content=["\']([^"\']+)',
    r'<meta[^>]+name=["\']publishdate["\'][^>]+content=["\']([^"\']+)',
    r'<meta[^>]+name=["\']date["\'][^>]+content=["\']([^"\']+)',
    r'["\']datePublished["\']\s*:\s*["\']([^"\']+)',
    r'["\']dateCreated["\']\s*:\s*["\']([^"\']+)',
    r'<time[^>]+datetime=["\']([^"\']+)',
)

# 正文里的中文日期（仅在前述元数据都缺失时使用）
_TEXT_DATE_RE = re.compile(
    r"(20[12]\d)\s*[-年/]\s*(\d{1,2})\s*[-月/]\s*(\d{1,2})(?:\s*[日号]|(?:\s+\d{1,2}:\d{2})?)?"
)

_MAX_HTML_BYTES = 400_000
_FETCH_TIMEOUT = 8.0
_MAX_CONCURRENT = 4


def is_recency_query(query: str) -> bool:
    """用户是否在问"近期"的内容。"""
    text = (query or "").strip()
    if not text:
        return False
    if _HISTORICAL_RE.search(text):
        return False
    return bool(_RECENCY_RE.search(text))


def current_period_label(now: datetime | None = None) -> str:
    """当前年月标签，如 "2026年12月"。"""
    now = now or datetime.now(timezone(timedelta(hours=8)))
    return f"{now.year}年{now.month}月"


def enhance_query(query: str, now: datetime | None = None) -> tuple[str, bool]:
    """A：时效类提问时追加当前年月。返回 (检索词, 是否已增强)。"""
    text = (query or "").strip()
    if not is_recency_query(text):
        return text, False
    label = current_period_label(now)
    # 已经包含年份或月份则不重复追加
    if re.search(r"20\d{2}\s*年", text) or re.search(r"\d{1,2}\s*月", text):
        return text, False
    return f"{text} {label}", True


def _parse_date(raw: str) -> datetime | None:
    """把常见日期格式解析成带时区的 datetime（东八区）。"""
    if not raw:
        return None
    value = raw.strip()
    value = re.sub(r"[Z]$", "+00:00", value)
    candidates = (
        value,
        value.replace("/", "-"),
        value.replace("年", "-").replace("月", "-").replace("日", ""),
    )
    for candidate in candidates:
        try:
            parsed = datetime.fromisoformat(candidate)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone(timedelta(hours=8)))
            return parsed
        except ValueError:
            continue
    # 纯日期
    for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d"):
        try:
            return datetime.strptime(value[: len(fmt) + 6].strip(), fmt).replace(
                tzinfo=timezone(timedelta(hours=8))
            )
        except ValueError:
            continue
    return None


def parse_date(raw: str) -> datetime | None:
    """解析搜索服务返回的发布时间字符串（如博查 datePublished）。"""
    return _parse_date(raw or "")


def extract_published_date(html: str) -> datetime | None:
    """从页面 HTML 中提取发布时间。"""
    if not html:
        return None
    head = html[:150_000]
    for pattern in _META_PATTERNS:
        match = re.search(pattern, head, re.I)
        if match:
            parsed = _parse_date(match.group(1))
            if parsed:
                return parsed
    match = _TEXT_DATE_RE.search(html)
    if match:
        try:
            return datetime(
                int(match.group(1)), int(match.group(2)), int(match.group(3)),
                tzinfo=timezone(timedelta(hours=8)),
            )
        except ValueError:
            return None
    return None


async def fetch_published_dates(urls: list[str]) -> dict[str, datetime]:
    """B：并发抓取页面，取回发布时间。失败的 URL 不会出现在结果里。"""
    import httpx

    if not urls:
        return {}
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml",
    }
    semaphore = asyncio.Semaphore(_MAX_CONCURRENT)
    found: dict[str, datetime] = {}

    async with httpx.AsyncClient(
        timeout=_FETCH_TIMEOUT, follow_redirects=True, headers=headers
    ) as client:

        async def one(url: str) -> None:
            async with semaphore:
                try:
                    resp = await client.get(url)
                    if resp.status_code >= 400:
                        return
                    html = resp.text[:_MAX_HTML_BYTES]
                except Exception:
                    return
                published = extract_published_date(html)
                if published:
                    found[url] = published

        await asyncio.gather(*(one(url) for url in urls), return_exceptions=True)
    return found


def sort_by_recency(
    results: list[dict], published: dict[str, datetime]
) -> list[dict]:
    """按发布时间排序：有日期的按新→旧，无日期的排在后面并保留原相对顺序。"""
    def key(item: dict):
        date = published.get(item.get("url", ""))
        return (0, -date.timestamp()) if date else (1, 0.0)

    return sorted(results, key=key)


def age_days(published: datetime, now: datetime | None = None) -> int:
    now = now or datetime.now(timezone(timedelta(hours=8)))
    if published.tzinfo is None:
        published = published.replace(tzinfo=timezone(timedelta(hours=8)))
    return max(0, (now - published).days)
