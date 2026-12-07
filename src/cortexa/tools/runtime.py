"""Shared tool-calling safeguards for grounded business-data answers."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from typing import Any


DATA_QUERY_GROUNDING_FAILURE = (
    "本轮已匹配到可用的数据查询能力，但模型没有成功发起查询，因此无法提供可靠的业务数据。"
    "请重试；系统不会使用历史回答或模型推测补写结果。"
)

# 当本轮同时可用联网搜索时，追加一句说明，避免用户以为是系统故障。
DATA_QUERY_GROUNDING_FAILURE_WITH_WEB = (
    "本轮已匹配到可用的数据查询能力，但模型没有成功发起查询，因此无法提供可靠的业务数据。"
    "请重试；系统不会使用历史回答或模型推测补写结果。"
    "若你问的是公开信息而非业务数据，请明确说明，以便改用联网搜索。"
)


_TEXT_TOOL_CALL_BLOCK_RE = re.compile(
    # The closing ">" after the function name is optional: Mimo has been
    # observed emitting "<function=name<parameter=...>" under prompt drift.
    r"<tool_call>\s*<function\s*=\s*([A-Za-z0-9_\-\.]+)\s*>?(.*?)</function>\s*</tool_call>",
    re.S,
)
_TEXT_TOOL_CALL_PARAM_RE = re.compile(
    r"<parameter\s*=\s*([A-Za-z0-9_\-]+)\s*>(.*?)</parameter>",
    re.S,
)
_TOOL_CALL_SENTINEL = "<tool_call"


def parse_text_tool_calls(content: str) -> list[dict]:
    """Parse tool calls the model emitted as plain-text markup instead of the
    provider's structured tool_calls (some models do this under prompt drift).

    Recognizes the observed ``<tool_call><function=name><parameter=k>v</parameter>``
    format. Returns langchain-style ``{"name", "args", "id"}`` dicts.
    """
    calls = []
    for index, match in enumerate(_TEXT_TOOL_CALL_BLOCK_RE.finditer(content or "")):
        name = match.group(1).strip()
        args = {}
        for param in _TEXT_TOOL_CALL_PARAM_RE.finditer(match.group(2)):
            args[param.group(1).strip()] = param.group(2)
        calls.append({"name": name, "args": args, "id": f"text_call_{index}"})
    return calls


def strip_text_tool_markup(content: str) -> str:
    """Remove tool-call markup blocks from text, returning the remaining prose."""
    cleaned = _TEXT_TOOL_CALL_BLOCK_RE.sub("", content or "")
    # An unterminated block would still leak; cut from the sentinel onward.
    start = cleaned.find(_TOOL_CALL_SENTINEL)
    if start != -1:
        cleaned = cleaned[:start]
    return cleaned.strip()


def grounding_failure_message(tools: Sequence[Any] | None = None) -> str:
    """按本轮可用工具选择提示文案：可用联网搜索时说明如何改用。"""
    names = {str(getattr(t, "name", "") or "") for t in (tools or [])}
    if "web_search" in names:
        return DATA_QUERY_GROUNDING_FAILURE_WITH_WEB
    return DATA_QUERY_GROUNDING_FAILURE


def promote_text_tool_calls(response: Any, tools: Sequence[Any]):
    """Upgrade plain-text tool-call markup into structured tool_calls.

    The provider may emit a native call and text-format calls in the same
    response (observed with Mimo); text calls are merged alongside the native
    ones instead of being dropped, with exact duplicates of a native call
    ignored. Unknown tool names stay unpromoted and the markup is stripped so
    raw protocol text never reaches the user.
    """
    content = getattr(response, "content", None)
    native = list(getattr(response, "tool_calls", None) or [])
    if isinstance(content, list):
        content = "".join(block if isinstance(block, str) else block.get("text", "") for block in content)
    if not content or _TOOL_CALL_SENTINEL not in content:
        return response
    known = {str(tool.name) for tool in tools or []}
    calls = [call for call in parse_text_tool_calls(content) if call["name"] in known]
    cleaned = strip_text_tool_markup(content)
    if calls:
        merged = [dict(call) for call in native]
        seen = {
            (c["name"], json.dumps(c.get("args") or {}, sort_keys=True, ensure_ascii=False, default=str))
            for c in merged
        }
        taken = {c.get("id") for c in merged}
        for call in calls:
            key = (call["name"], json.dumps(call["args"], sort_keys=True, ensure_ascii=False, default=str))
            if key in seen:
                continue
            seen.add(key)
            call_id = call["id"]
            while not call_id or call_id in taken:
                call_id = f"{call['id']}_{len(merged)}"
            taken.add(call_id)
            merged.append({"name": call["name"], "args": call["args"], "id": call_id})
        if native:
            # Mutate in place so usage_metadata and response_metadata the caller
            # already accounted for survive the promotion.
            try:
                response.tool_calls = merged
                response.content = ""
                return response
            except Exception:
                pass
        try:
            from langchain_core.messages import AIMessage

            return AIMessage(content="", tool_calls=merged)
        except Exception:
            pass
    if native:
        # Keep the native calls; just stop protocol markup from leaking onward.
        try:
            response.content = cleaned
            return response
        except Exception:
            pass
    try:
        response.content = cleaned
    except Exception:
        from langchain_core.messages import AIMessage

        response = AIMessage(content=cleaned)
    return response


class MarkupGuard:
    """Hold back streamed tokens that may be the start of tool-call markup so
    protocol text never reaches the user before we know how to route it."""

    def __init__(self, sentinel: str = _TOOL_CALL_SENTINEL):
        self.sentinel = sentinel
        self.suppressed = False
        self.buffered = ""
        self._pending = ""

    def feed(self, token: str) -> str:
        """Return the text that is safe to emit now."""
        if self.suppressed:
            self.buffered += token
            return ""
        pending = self._pending + token
        if self.sentinel in pending:
            index = pending.index(self.sentinel)
            self.suppressed = True
            self.buffered = pending[index:]
            self._pending = ""
            return pending[:index]
        keep = 0
        for k in range(min(len(pending), len(self.sentinel) - 1), 0, -1):
            if self.sentinel.startswith(pending[-k:]):
                keep = k
                break
        emitted = pending[: len(pending) - keep] if keep else pending
        self._pending = pending[len(pending) - keep:] if keep else ""
        return emitted

    def flush(self) -> str:
        """Return any held-back text once the response is known markup-free."""
        pending, self._pending = self._pending, ""
        return pending


def bind_tools_for_first_response(model: Any, tools: Sequence[Any], required_tools: Sequence[Any]):
    """Bind every authorized tool for the first model turn.

    Retrieval tools are model-selectable, so the first turn must not be narrowed
    to business tools: doing so would hide knowledge and memory until the model
    has already answered. Required business grounding is verified before the
    final answer instead (see ``grounding_nudge_message``).
    """
    return model.bind_tools(list(tools))


def grounding_nudge_message(required_tools: Sequence[Any]) -> str:
    """Prompt asking the model to ground a business-data question before answering."""
    names = [str(getattr(tool, "name", "") or "") for tool in required_tools if getattr(tool, "name", None)]
    return (
        "本轮问题需要可核实的业务数据。请先调用已授权的业务查询工具取得真实结果，"
        "不要用知识库、记忆、网页或推测代替业务数据；工具返回空结果或报错时如实说明。"
        "可用查询工具：" + json.dumps(names, ensure_ascii=False)
    )


def called_required_tool(response: Any, required_tools: Sequence[Any]) -> bool:
    """Return whether the response called one of the required business tools."""
    if not required_tools:
        return True
    required_names = {str(tool.name) for tool in required_tools}
    return any(
        call.get("name") in required_names or call.get("name") == "ask_user"
        for call in (getattr(response, "tool_calls", None) or [])
    )



def should_require_business_tool(query: str | None, business_tools: Sequence[Any]) -> bool:
    """Return whether this turn should be grounded by a configured business-data tool.

    The check is intentionally broad and tool-agnostic: if the user appears to
    ask for records, facts, counts, lists, statuses, metrics, or verification
    and the agent has business data tools, the first model turn must call one
    of those tools. Routine chat and text-only rewriting should remain direct.
    """
    if not business_tools:
        return False
    import re

    text = re.sub(r"@[^\s@]+", "", query or "").strip()
    if not text:
        return False
    if re.search(
        r"^(?:谢谢|多谢|好的|好|明白|收到|了解|你好|您好|早上好|晚上好|继续[。！!]?\s*$|"
        r"(?:请)?(?:把|将)?(?:上面|上述|刚才|这段|已有|以上).*(?:总结|改写|翻译|整理|缩短|润色)|"
        r"(?:请)?(?:改写|翻译|润色|总结一下))",
        text,
        re.I,
    ):
        return False
    if re.search(r"不要查询|不用查询|无需查询|不要查库|不用查库|不要调用工具|不用工具", text):
        return False
    # Meta questions about the data itself (provenance, freshness, trust) ask for
    # an explanation, not a new query; forcing a tool call only gets the model
    # replaced by the grounding-failure notice. Real queries that also mention
    # provenance still fall through to the action verbs below.
    if re.search(
        r"来源|出处|哪(里|儿)?来的?|可信|靠谱|准不准|准确(吗|性)|时效|滞后|更新时间|更新频率|多久更新|爬虫|爬取|最新",
        text,
    ) and not re.search(
        r"查询|查一下|查下|查找|检索|列出|列表|统计|汇总|筛选|有哪些|多少|几(个|家|条)?|对比",
        text,
    ):
        return False
    # 通用动词（查/看/搜索/给…）本身不代表要查业务库：它们同样用于公开信息
    # 类提问（"查下最近的新闻"）。这些动词只有在同时出现业务主题词时才强制
    # 走数据查询；强业务动词（列出/统计/明细/筛选…）仍直接触发。
    # 强业务动词：只在业务语境里出现，命中即要求数据查询。
    strong_pattern = (
        r"列出|列表|明细|统计|汇总|筛选|多少|几(个|家|条)|有多少|对比|排名|占比|"
        r"哪些|哪个|多少家"
    )
    if re.search(strong_pattern, text, re.I):
        # A record/count/list verb alone is not enough: the question must also
        # touch a topic the data tools actually cover. Meta questions about the
        # agent itself ("你记住了哪些事情") otherwise hijack the turn into the
        # data-grounding guard, which replaces a correctly grounded retrieval
        # answer with a "no query issued" notice.
        return _mentions_business_topic(text, business_tools)
    # 通用动词：公开信息类问题也会用（"查下最近的新闻"），必须同时命中业务主题
    # 才强制走数据查询，否则不强制。
    weak_pattern = r"查询|查一下|查下|查找|检索|搜索|看一下|看下|看看|给我|帮我看|核实|确认"
    if re.search(weak_pattern, text, re.I):
        return _mentions_business_topic(text, business_tools)
    # 没有动词：只有当用户提到某个业务能力的名词时才要求数据查询。
    return _mentions_business_topic(text, business_tools)


def _mentions_business_topic(text: str, business_tools: Sequence[Any]) -> bool:
    """用户是否提到了某个数据能力覆盖的业务主题。

    工具名形如 query_<uuid>，描述形如"查询数据能力：门店…"。只从描述里的业务
    名词取词，避免用工具名或通用词做匹配。
    """
    vocab_parts: list[str] = []
    for tool in business_tools:
        description = str(getattr(tool, "description", "") or "")
        match = re.search(r"查询数据能力：([^。；;\n]+)", description)
        source = match.group(1) if match else description
        vocab_parts.extend(re.findall(r"[一-鿿A-Za-z0-9_]{2,}", source))
    # 丢弃通用词与单字词（省/市/区等），避免"查下城市的新闻"这类误命中。
    vocab = {
        part
        for part in vocab_parts
        if len(part) >= 2
        and part
        not in {"查询", "数据能力", "工具", "状态", "数量", "总数", "结果", "数据", "查询数据能力", "补充提示词"}
    }
    if not vocab:
        return False
    if any(part in text for part in vocab):
        return True
    # 口语化说法（"单店"对应"门店"）按公共前缀判定：用户词与业务名词共享足够长的
    # 连续前缀才算同一主题。不能用字符重叠——"摩托车"与"车型"只共享"车"字，
    # 字符重叠会把不相关的提问误判成业务查询。
    for part in vocab:
        for token in re.findall(r"[一-鿿A-Za-z0-9_]{2,}", text):
            shared = _shared_prefix_len(part, token)
            # 至少 2 个连续汉字，或整个较短的词被覆盖
            if shared >= 2 or (shared >= 1 and len(part) <= 2 and shared == len(part)):
                return True
        # 口语形式："单店"对应"门店"、"单店统计"对应"门店"。业务名词去掉首字后
        # 的后缀若出现在用户输入里即命中；单字后缀只在用户输入也以它收尾时命中，
        # 避免"车店"这类无关组合误判。
        if len(part) >= 2:
            suffix = part[1:]
            if suffix in text and (len(suffix) >= 2 or text.endswith(suffix)):
                if suffix not in vocab:
                    return True
    return False


def _shared_prefix_len(a: str, b: str) -> int:
    """两个字符串的最长公共前缀长度（按字符计）。"""
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return n

