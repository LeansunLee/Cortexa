"""Regressions for mixed native + text-format tool-call responses.

Source incident (DMS goal 8d9598dd, 2026-12-03): Mimo emitted one native
collaborator call (产品专家) and two text-format collaborator calls (品牌部,
数据分析部门) in the same response. The text half was dropped silently, so the
agent narrated "并行找三个协作者" but only one was ever dispatched. The text
markup was also malformed: `<function=name<parameter=...>` without a closing
">" after the name.
"""

from langchain_core.messages import AIMessage
from types import SimpleNamespace

from cortexa.tools.runtime import (
    parse_text_tool_calls,
    promote_text_tool_calls,
    strip_text_tool_markup,
)

# Verbatim text-format half of the incident response (missing ">" after each
# function name; two collaborator calls with real task payloads).
TEXT_HALF = (
    "<tool_call><function=agent_21e63282861740209bb2d25255bafed2</parameter>"
    "<parameter=task>为奔达金吉拉355的卖点草案补充品牌侧信息：官方广告语、目标人群画像、产品矩阵定位。</parameter>"
    '<parameter=inputs>{"车型": "金吉拉355", "用途": "产品卖点草案"}</parameter></function></tool_call>'
    "<tool_call><function=agent_65f0b45478c7400b8ace45d89d7086a5</parameter>"
    "<parameter=task>查询金吉拉355及金吉拉系列的历史销量数据，用于销量背书。</parameter>"
    '<parameter=inputs>{"车型": "金吉拉355", "指标": "累计销量"}</parameter></function></tool_call>'
)
BRAND = "agent_21e63282861740209bb2d25255bafed2"
DATA = "agent_65f0b45478c7400b8ace45d89d7086a5"
EXPERT = "agent_25eca1e07d22475d9739a8110d82ba9a"
NATIVE_EXPERT = {
    "name": EXPERT,
    "args": {"task": "查询奔达金吉拉355的完整产品数据，用于产品卖点草案。", "inputs": {}},
    "id": "call_ab550596e7744fb98ba95808",
}


def tool(name):
    return SimpleNamespace(name=name, description="协作 Agent。")


def test_parse_tolerates_missing_gt_after_function_name():
    calls = parse_text_tool_calls(TEXT_HALF)
    assert [c["name"] for c in calls] == [BRAND, DATA]
    assert calls[0]["args"]["task"].startswith("为奔达金吉拉355的卖点草案补充品牌侧信息")
    assert calls[1]["args"]["inputs"] == '{"车型": "金吉拉355", "指标": "累计销量"}'


def test_parse_still_matches_wellformed_markup():
    wellformed = (
        "<tool_call><function=query_x><parameter=a>1</parameter></function></tool_call>"
    )
    assert parse_text_tool_calls(wellformed) == [{"name": "query_x", "args": {"a": "1"}, "id": "text_call_0"}]


def test_promote_merges_text_calls_with_native_call():
    response = AIMessage(
        content="我并行找三个协作者。" + TEXT_HALF,
        tool_calls=[dict(NATIVE_EXPERT)],
    )
    tools = [tool(EXPERT), tool(BRAND), tool(DATA)]
    out = promote_text_tool_calls(response, tools)
    names = [c["name"] for c in out.tool_calls]
    assert names == [EXPERT, BRAND, DATA]
    ids = [c["id"] for c in out.tool_calls]
    assert len(ids) == len(set(ids))
    # The provider message keeps its usage/response metadata: same object mutated.
    assert out is response
    assert out.content == ""
    assert "tool_call" not in (out.content or "")


def test_promote_without_native_builds_structured_calls():
    response = AIMessage(content="找两个协作者。" + TEXT_HALF)
    out = promote_text_tool_calls(response, [tool(BRAND), tool(DATA)])
    assert [c["name"] for c in out.tool_calls] == [BRAND, DATA]
    assert out.content == ""


def test_promote_dedupes_text_call_duplicate_of_native():
    # Exact-duplicate semantics: same name and identical args JSON. The goal
    # loop additionally caches identical agent invocations by fingerprint.
    task = NATIVE_EXPERT["args"]["task"]
    duplicate_text = (
        f"<tool_call><function={EXPERT}<parameter=task>{task}</parameter></function></tool_call>"
    )
    native = {"name": EXPERT, "args": {"task": task}, "id": "call_x1"}
    response = AIMessage(content=TEXT_HALF + duplicate_text, tool_calls=[native])
    out = promote_text_tool_calls(response, [tool(EXPERT), tool(BRAND), tool(DATA)])
    assert [c["name"] for c in out.tool_calls] == [EXPERT, BRAND, DATA]


def test_promote_drops_unknown_names_but_keeps_native():
    response = AIMessage(
        content="引荐不存在的智能体。<tool_call><function=agent_ghost<parameter=task>x</parameter></function></tool_call>",
        tool_calls=[dict(NATIVE_EXPERT)],
    )
    out = promote_text_tool_calls(response, [tool(EXPERT)])
    assert [c["name"] for c in out.tool_calls] == [EXPERT]
    assert "tool_call" not in out.content


def test_promote_strips_markup_when_nothing_promotes_and_no_native():
    response = AIMessage(content="草案说明。<tool_call><function=agent_ghost<parameter=task>x</parameter></function></tool_call>")
    out = promote_text_tool_calls(response, [tool(EXPERT)])
    assert not getattr(out, "tool_calls", None)
    assert "tool_call" not in out.content
    assert out.content == "草案说明。"


def test_clean_response_without_markup_is_untouched():
    response = AIMessage(content="普通回答", tool_calls=[dict(NATIVE_EXPERT)])
    assert promote_text_tool_calls(response, [tool(EXPERT)]) is response
    plain = AIMessage(content="普通回答")
    assert promote_text_tool_calls(plain, [tool(EXPERT)]) is plain


def test_strip_markup_handles_malformed_function_tags():
    cleaned = strip_text_tool_markup("前言" + TEXT_HALF + "后记")
    assert cleaned == "前言后记"
