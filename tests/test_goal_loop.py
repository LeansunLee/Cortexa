import asyncio
import copy
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessageChunk, messages_from_dict
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from cortexa.runtime.adapters import CapabilityAdapter
from cortexa.runtime.artifacts import ArtifactStore
from cortexa.runtime.capabilities import CapabilityDescriptor, CapabilityType
from cortexa.runtime.loop import Binding, GoalLoop, InvocationResult, repair_tool_args, serialize_messages
from cortexa.runtime.projection import model_result_text
from cortexa.runtime.state import BUDGET_BOUNDED_MAX, BudgetPhase, GoalState, GoalStatus, RuntimeBudget, RuntimeHalt, effective_limits


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid")
    city: str


class SearchArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    city: str
    max_results: int = Field(default=5, ge=1, le=5)


class FakeModel:
    def __init__(self, rounds):
        self.rounds = iter(rounds)
        self.calls = []
        self.bound = []

    def bind_tools(self, tools):
        return self

    def bind(self, **kwargs):
        self.bound.append(kwargs)
        return self

    async def astream(self, messages):
        self.calls.append(copy.deepcopy(messages))
        for chunk in next(self.rounds):
            if isinstance(chunk, BaseException):
                raise chunk
            yield chunk


def tool_call(ident="tc", name="query", args=None):
    return AIMessageChunk(
        content="", tool_calls=[{"id": ident, "name": name, "args": args if args is not None else {"city": "杭州"}}]
    )


def make_loop(limits=None, state=None, payload=None):
    state = state or GoalState(limits=effective_limits(limits))
    payload = payload or {"goal_id": "test", "messages": serialize_messages([{"role": "user", "content": "test"}])}
    saves = []

    async def save(state, payload):
        saves.append((state.model_copy(deep=True), copy.deepcopy(payload)))

    authorized = AsyncMock()
    loop = GoalLoop(state, payload, save, authorized)
    return loop, saves, authorized


def binding(raw=None, invoke=None, kind=CapabilityType.DATA, schema=None):
    adapter = CapabilityAdapter(
        CapabilityDescriptor(
            id="cap",
            workspace_id="ws",
            type=kind,
            name="query",
            availability="available",
            risk_level="low",
            requires_confirmation=False,
        )
    )
    raw = raw if raw is not None else {"data": [{"sales": 2}], "row_count": 1}

    async def call(args, action_id):
        if invoke:
            return await invoke(args, action_id)
        return InvocationResult(adapter.observe(raw, action_id), str(raw), raw)

    fn = AsyncMock(side_effect=call)
    return Binding(SimpleNamespace(name="query", description="查询", args_schema=schema or Args), adapter, fn)


def run(loop, model, bindings=(), required_names=()):
    async def collect():
        return [event async for event in loop.run(model, bindings, required_names=required_names)]

    return asyncio.run(collect())


def test_simple_goal_one_model_call_no_planner():
    loop, saves, auth = make_loop()
    model = FakeModel([[AIMessageChunk(content="你好")]])
    events = run(loop, model)
    assert loop.state.status == GoalStatus.COMPLETE
    assert len(model.calls) == 1 and auth.await_count >= 1
    assert loop.state.consumed["llm_calls"] == 1
    assert saves[0][0].current_action.phase == "started"
    assert events[-1]["status"] == "COMPLETE"


def test_tool_call_preamble_is_not_shown_as_a_completed_reply():
    loop, _, _ = make_loop()
    model = FakeModel([[AIMessageChunk(content="现在就发起。"), tool_call()], [AIMessageChunk(content="已取得结果。")]])
    events = run(loop, model, [binding()])
    assert loop.state.status == GoalStatus.COMPLETE
    assert [event["content"] for event in events if event["type"] == "token"] == ["已取得结果。"]
    assert loop.reply == "已取得结果。"


def test_empty_provider_call_does_not_block_complete_call():
    loop, _, _ = make_loop()
    tool = binding()
    complete = AIMessageChunk(content="", tool_call_chunks=[
        {"id": "valid", "name": "query", "args": '{"city":"杭州"}', "index": 0},
    ])
    placeholder = AIMessageChunk(content="", tool_call_chunks=[
        {"id": None, "name": "", "args": "", "index": 1},
    ])
    model = FakeModel([[complete, placeholder], [AIMessageChunk(content="已完成")]])
    run(loop, model, [tool])
    assert loop.state.status == GoalStatus.COMPLETE
    assert loop.state.consumed.get("max_replans", 0) == 0
    assert tool.invoke.await_count == 1
    assert len(loop.payload["observations"]) == 1
    assert len(model.calls) == 2
    assert len(messages_from_dict(loop.payload["messages"])[1].tool_calls) == 1


def test_repeated_partial_actions_wait_without_running_tools():
    loop, _, _ = make_loop({"max_replans": 1})
    tool = binding()
    malformed = AIMessageChunk(content="", tool_calls=[
        {"id": "valid", "name": "query", "args": {"city": "杭州"}},
        {"id": None, "name": "other_action", "args": {}},
    ])
    model = FakeModel([[malformed], [malformed], [malformed], [malformed]])
    run(loop, model, [tool])
    assert loop.state.status == GoalStatus.WAITING
    assert loop.state.reason == "invalid_reasoning_action"
    assert loop.state.consumed["max_replans"] == 1
    assert tool.invoke.await_count == 0


def test_only_empty_provider_calls_are_retried_without_executing():
    loop, _, _ = make_loop({"max_replans": 1})
    tool = binding()
    ghost = AIMessageChunk(content="", tool_calls=[{"id": None, "name": "", "args": {}}])
    model = FakeModel([[ghost], [ghost], [ghost], [ghost]])
    run(loop, model, [tool])
    assert loop.state.status == GoalStatus.WAITING
    assert loop.state.reason == "invalid_reasoning_action"
    assert loop.state.consumed["max_replans"] == 1
    assert tool.invoke.await_count == 0


def test_two_call_child_executes_required_tool_before_synthesis():
    state = GoalState(
        limits=effective_limits({"llm_calls": 2, "duration": 70}),
        runtime_role="CHILD",
        elapsed_seconds=61,
    )
    loop, _, _ = make_loop(state=state)
    tool = binding()
    model = FakeModel([[tool_call()], [AIMessageChunk(content="已查询并完成分析。")]])
    run(loop, model, [tool], ["query"])
    assert state.finalization_reserve["llm_calls"] == 0
    assert state.finalization_reserve["duration"] == 0
    assert tool.invoke.await_count == 1
    assert state.status == GoalStatus.COMPLETE
    assert model.bound[-1]["max_tokens"] > 4096  # The final answer can use its actual remaining output budget.


def test_child_tool_batch_over_budget_keeps_successful_result_and_synthesizes():
    state = GoalState(limits=effective_limits({"llm_calls": 2, "tool_calls": 1}), runtime_role="CHILD")
    loop, _, _ = make_loop(state=state)
    tool = binding()
    model = FakeModel([[tool_call("first"), tool_call("second", args={"city": "北京"})], [AIMessageChunk(content="根据已取得数据给出结论，第二项未查询。")]])
    run(loop, model, [tool], ["query"])
    assert tool.invoke.await_count == 1
    assert state.status == GoalStatus.COMPLETE
    assert state.partial
    assert state.consumed["tool_calls"] == 1
    assert state.consumed["llm_calls"] == 2
    assert "第二项未查询" in loop.reply


def test_unknown_tool_name_is_rejected_then_corrected_within_budget():
    state = GoalState(limits=effective_limits({"llm_calls": 3}), runtime_role="CHILD")
    loop, _, _ = make_loop(state=state)
    tool = binding()
    model = FakeModel([[tool_call("wrong", name="query_misspelled")], [tool_call("correct")], [AIMessageChunk(content="已取得数据并完成分析。")]])
    run(loop, model, [tool], ["query"])
    assert state.status == GoalStatus.COMPLETE
    assert tool.invoke.await_count == 1
    assert state.consumed["max_replans"] == 1
    assert state.consumed["tool_calls"] == 1
    assert "该工具名称不可用，本次未执行" in str(model.calls[1])


def test_missing_business_query_is_requested_before_final_answer():
    state = GoalState(limits=effective_limits({"llm_calls": 3}), runtime_role="CHILD")
    loop, _, _ = make_loop(state=state)
    tool = binding()
    model = FakeModel([[AIMessageChunk(content="未经查询的计划")], [tool_call()], [AIMessageChunk(content="已根据真实数据完成计划")]])
    events = run(loop, model, [tool], ["query"])
    assert state.status == GoalStatus.COMPLETE
    assert tool.invoke.await_count == 1
    assert not any(e.get("content") == "未经查询的计划" for e in events)


def test_complete_agent_report_reaches_parent_when_context_can_fit_it():
    loop, _, _ = make_loop({"context_tokens": 32000})
    answer = "完整销售计划" + "x" * 7500
    archived = {"status": "success", "summary": "计划摘要", "result": answer, "sources": []}
    async def invoke(args, action_id):
        raw = SimpleNamespace(**archived, confidence=None, usage={}, input_snapshot={})
        return InvocationResult(tool.adapter.observe(raw, action_id), json.dumps(archived, ensure_ascii=False), archived)
    tool = binding(invoke=invoke, kind=CapabilityType.AGENT)
    model = FakeModel([[tool_call()], [AIMessageChunk(content="已经汇总完整报告")]])
    run(loop, model, [tool])
    assert loop.state.status == GoalStatus.COMPLETE
    assert answer in str(model.calls[-1])


def test_live_child_events_stream_public_answer_without_private_reasoning():
    state = GoalState(limits=effective_limits({"llm_calls": 1}), runtime_role="CHILD", runtime_agent_id="child")
    loop, _, _ = make_loop(state=state)
    events = []
    loop.event_sink = events.append
    loop.agent_name = "协作角色"
    model = FakeModel([[AIMessageChunk(content="公开", additional_kwargs={"reasoning_content": "PRIVATE_REASONING"}), AIMessageChunk(content="回复")]])
    run(loop, model)
    drafts = [e for e in events if e["type"] == "runtime_draft"]
    assert [e["content"] for e in drafts] == ["公开", "回复"]
    assert all(e["agent_name"] == "协作角色" and e["runtime_role"] == "CHILD" for e in drafts)
    assert "PRIVATE_REASONING" not in str(events)


def test_failed_tool_call_preamble_is_not_saved_as_reply():
    loop, _, _ = make_loop()
    model = FakeModel([[AIMessageChunk(content="现在就发起。"), tool_call()], [tool_call("retry")]])
    events = run(loop, model, [binding({"error": "failed"})])
    assert loop.state.reason == "failure_limit"
    assert loop.reply == ""
    assert not any(event["type"] == "token" for event in events)


def test_observation_returns_to_reasoner_and_exact_result_cached():
    loop, saves, auth = make_loop()
    b = binding()
    model = FakeModel([[tool_call()], [tool_call("second")], [AIMessageChunk(content="销量为 2")]])
    run(loop, model, [b], ["query"])
    assert loop.state.status == GoalStatus.COMPLETE
    assert b.invoke.await_count == 1
    assert len(model.calls) == 3
    assert loop.state.consumed["tool_calls"] == 1
    assert loop.payload["observations"][0]["facts"] == [{"sales": 2}]
    assert model.calls[1][-1].content == str({"data": [{"sales": 2}], "row_count": 1})
    assert any(x[0].current_action.kind == "CAPABILITY" and x[0].current_action.phase == "started" for x in saves)


def test_large_data_results_keep_full_archive_and_fit_followup_context():
    rows = [{"门店": f"门店{i}", "地址": "完整地址" * 50, "区域": "华东"} for i in range(507)]
    raw = {
        "data": rows, "row_count": 507, "returned_rows": 507,
        "facets": {"区域": {"华东": 507}}, "truncated": False,
    }
    b = binding(raw)
    calls = [
        {"id": str(i), "name": "query", "args": {"city": str(i)}}
        for i in range(3)
    ]
    loop, _, _ = make_loop({"context_tokens": 32000})
    loop.payload["collaboration_runtime"] = True
    model = FakeModel([[AIMessageChunk(content="", tool_calls=calls)], [AIMessageChunk(content="已汇总。")]])
    run(loop, model, [b], ["query"])
    assert loop.state.status == GoalStatus.COMPLETE
    assert b.invoke.await_count == 3
    assert loop.payload["observations"][0]["raw_result"] == raw
    tool_messages = [m for m in messages_from_dict(loop.payload["messages"]) if m.type == "tool"]
    assert len(tool_messages) == 3
    projected = json.loads(json.loads(tool_messages[0].content)["result"])
    assert projected["row_count"] == 507
    assert projected["facets"] == raw["facets"]
    assert projected["sample_rows"][0] == rows[0]
    assert projected["omitted_rows"] > 0


def test_large_knowledge_view_selects_complete_sources():
    adapter = CapabilityAdapter(
        CapabilityDescriptor(id="kb", workspace_id="ws", type=CapabilityType.KNOWLEDGE, name="kb")
    )
    evidence = [{"document_id": str(i), "description": "完整片段" * 300} for i in range(10)]
    result = InvocationResult(
        adapter.observe("全文" * 10000, "action", evidence=evidence),
        "全文" * 10000,
        "全文" * 10000,
    )
    view = json.loads(model_result_text(result, max_bytes=6000))
    assert view["source_count"] == 10
    assert view["selected_sources"][0] == evidence[0]
    assert view["omitted_sources"] > 0
    assert len(json.dumps(view, ensure_ascii=False).encode()) <= 6000


def test_knowledge_projection_keeps_covered_requirements_and_flags_omissions():
    adapter = CapabilityAdapter(
        CapabilityDescriptor(id="kb", workspace_id="ws", type=CapabilityType.KNOWLEDGE, name="kb")
    )
    evidence = [
        {
            "document_id": "a", "name": "A", "description": "短片段", "evidence_grade": "DIRECT",
            "supported_claims": [{"requirement": "期限", "quote": "五天"}],
        },
        {
            "document_id": "b", "name": "B", "description": "长片段" * 600, "evidence_grade": "DIRECT",
            "supported_claims": [{"requirement": "审批人", "quote": "主管"}],
        },
    ]
    observation = adapter.observe(
        "检索结果", "action", evidence=evidence,
        metadata={"evidence_status": "DIRECT_AVAILABLE", "missing_requirements": []},
    )
    result = InvocationResult(observation, "检索结果" * 1000, "检索结果")
    view = json.loads(model_result_text(result, max_bytes=900))
    assert view["evidence_status"] == "EVIDENCE_INSUFFICIENT"
    assert view["missing_requirements"] == ["审批人"]
    assert view["selected_sources"][0]["document_id"] == "a"


def test_knowledge_projection_preserves_unverified_status():
    adapter = CapabilityAdapter(
        CapabilityDescriptor(id="kb", workspace_id="ws", type=CapabilityType.KNOWLEDGE, name="kb")
    )
    observation = adapter.observe(
        "检索结果", "action", evidence=[{"document_id": "a", "description": "片段"}],
        metadata={"evidence_status": "EVIDENCE_UNVERIFIED"},
    )
    result = InvocationResult(observation, "检索结果" * 1000, "检索结果")
    view = json.loads(model_result_text(result, max_bytes=120))
    assert view["evidence_status"] == "EVIDENCE_UNVERIFIED"


def test_agent_view_keeps_child_answer_when_sources_are_large():
    adapter = CapabilityAdapter(
        CapabilityDescriptor(id="agent", workspace_id="ws", type=CapabilityType.AGENT, name="agent")
    )
    observation = adapter.observe(
        SimpleNamespace(status="success", summary="结论", result="10月方案：关注区域覆盖。", sources=[],
                        confidence=None, usage={}, input_snapshot={}),
        "action",
    )
    archived = {
        "result": "10月方案：关注区域覆盖。",
        "sources": [{"id": str(i), "name": f"来源{i}", "description": "全文" * 1000} for i in range(14)],
    }
    result = InvocationResult(observation, json.dumps(archived, ensure_ascii=False), archived)
    view = json.loads(model_result_text(result, max_bytes=6000))
    assert view["agent_result"] == archived["result"]
    assert view["source_count"] == 14


@pytest.mark.parametrize(
    "budget,reason",
    [({"llm_calls": 0}, "llm_calls"), ({"output_tokens": 0}, "output_tokens"), ({"context_tokens": 256}, "context")],
)
def test_exhaustion_before_model(budget, reason):
    loop, _, _ = make_loop(budget)
    if reason == "context":
        loop.payload["messages"] = serialize_messages([{"role": "user", "content": "长" * 200}])
    model = FakeModel([])
    run(loop, model)
    assert loop.state.status == GoalStatus.BLOCKED and reason in loop.state.reason
    assert not model.calls


def test_budget_hierarchy_and_atomic_reservation():
    limits = effective_limits({"tool_calls": 4}, {"tool_calls": 3}, {"tool_calls": 10}, {"tool_calls": 20})
    assert limits.tool_calls == 3
    state = GoalState(limits=limits)
    budget = RuntimeBudget(state)
    with pytest.raises(RuntimeHalt):
        budget.reserve(llm_calls=1, tool_calls=4)
    assert state.consumed == {}
    with pytest.raises(ValidationError):
        effective_limits({"llm_calls": -1})
    with pytest.raises(ValidationError):
        effective_limits({"llm_calls": True})
    with pytest.raises(ValueError):
        effective_limits({"agent_calls": BUDGET_BOUNDED_MAX["agent_calls"] + 1})


def test_not_ready_waits_without_invocation_and_batch_protocol_is_complete():
    loop, _, _ = make_loop()
    b = binding()
    response = AIMessageChunk(
        content="",
        tool_calls=[{"name": "query", "args": {}, "id": "a"}, {"name": "query", "args": {"city": "杭州"}, "id": "b"}],
    )
    run(loop, FakeModel([[response]]), [b])
    assert loop.state.status == GoalStatus.WAITING
    assert loop.state.next_action == "ASK_USER"
    assert b.invoke.await_count == 0
    messages = messages_from_dict(loop.payload["messages"])
    assert [m.tool_call_id for m in messages if m.type == "tool"] == ["a", "b"]


def test_failure_replans_once_then_blocks_and_does_not_retry_same_tool():
    loop, _, _ = make_loop()
    b = binding({"error": "failed"})
    model = FakeModel([[tool_call()], [tool_call("retry")]])
    run(loop, model, [b])
    assert loop.state.status == GoalStatus.BLOCKED
    assert loop.state.reason == "failure_limit"
    assert b.invoke.await_count == 1
    assert loop.state.consumed["max_replans"] == 1


def test_external_timeout_is_unknown_and_waiting_not_auto_retry():
    async def timeout(*args):
        raise TimeoutError()

    b = binding(invoke=timeout)
    loop, _, _ = make_loop()
    run(loop, FakeModel([[tool_call()]]), [b])
    assert loop.state.status == GoalStatus.WAITING
    assert loop.state.reason == "action_result_unknown"
    assert loop.state.current_action.phase == "unknown"
    assert b.invoke.await_count == 1


def test_model_timeout_records_child_duration_failure():
    state = GoalState(limits=effective_limits({"duration": 42}), runtime_role="CHILD")
    loop, _, _ = make_loop(state=state)
    run(loop, FakeModel([[TimeoutError()]]))
    assert state.status == GoalStatus.BLOCKED
    assert state.reason == "budget_exhausted:duration"
    assert state.budget_failure["resource"] == "duration"
    assert state.budget_failure["limit"] == 42
    assert state.budget_failure["runtime"] == "CHILD"


def test_checkpoint_failure_prevents_external_action():
    loop, _, _ = make_loop()
    loop.checkpoint = AsyncMock(side_effect=RuntimeError("disk failure"))
    model = FakeModel([[tool_call()]])
    b = binding()
    with pytest.raises(RuntimeError):
        run(loop, model, [b])
    assert not model.calls and b.invoke.await_count == 0


def test_unauthorized_model_capability_and_no_grounding_are_blocked():
    loop, _, _ = make_loop({"max_replans": 1})
    run(loop, FakeModel([[tool_call(name="invented")], [tool_call(name="invented_again")]]), [binding()])
    assert loop.state.reason == "capability_not_authorized"
    loop, _, _ = make_loop({"max_replans": 1})
    events = run(loop, FakeModel([[AIMessageChunk(content="编造数据")], [AIMessageChunk(content="仍未查询")]]), [binding()], ["query"])
    assert loop.state.reason == "required_capability_not_used"
    assert not any(e["type"] == "token" for e in events)


def test_duration_uses_cumulative_work_time_and_does_not_reset_on_resume():
    now = [10]
    state = GoalState(limits=effective_limits({"duration": 5}), elapsed_seconds=3)
    budget = RuntimeBudget(state, clock=lambda: now[0])
    now[0] = 12
    with pytest.raises(RuntimeHalt, match="duration"):
        budget.reserve(llm_calls=1)


def test_cancel_propagates_with_partial_reply_and_no_more_actions():
    loop, _, _ = make_loop()
    model = FakeModel([[AIMessageChunk(content="部分"), asyncio.CancelledError()]])
    with pytest.raises(asyncio.CancelledError):
        run(loop, model)
    assert loop.reply == "部分"
    assert loop.state.current_action.phase == "started"


def test_output_limit_stops_stream_and_no_false_complete():
    loop, _, _ = make_loop({"output_tokens": 4})
    events = run(loop, FakeModel([[AIMessageChunk(content="abcdef")]]))
    assert loop.state.reason == "budget_exhausted:output_tokens"
    assert not any(e["type"] == "token" for e in events)


def test_artifacts_private_and_integrity_checked(tmp_path):
    files = ArtifactStore(tmp_path)
    import uuid

    goal_id = uuid.uuid4()
    ref = files.write(goal_id, {"evidence": "完整资料"})
    assert files.read(goal_id, ref)["evidence"] == "完整资料"
    path = tmp_path / str(goal_id) / (ref["key"] + ".json")
    assert path.stat().st_mode & 0o777 == 0o600
    path.write_text("{}")
    with pytest.raises(ValueError):
        files.read(goal_id, ref)
    with pytest.raises(ValueError):
        files.read(goal_id, {**ref, "key": "../../.env"})


def test_revoked_capability_is_checked_even_for_cached_results():
    loop, _, _ = make_loop()
    b = binding()
    b.authorize = AsyncMock(side_effect=[None, PermissionError("revoked")])
    model = FakeModel([[tool_call()], [tool_call("cached")]])
    with pytest.raises(PermissionError):
        run(loop, model, [b])
    assert b.invoke.await_count == 1 and b.authorize.await_count == 2


def test_completed_or_waiting_state_does_not_execute_again():
    for status in (GoalStatus.COMPLETE, GoalStatus.WAITING, GoalStatus.BLOCKED):
        loop, _, _ = make_loop(state=GoalState(status=status))
        model = FakeModel([])
        run(loop, model, [binding()])
        assert not model.calls


def test_usage_correlates_goal_and_action_without_prompt(monkeypatch, tmp_path):
    from test_model_usage import mock_model

    from cortexa.usage.collector import UsageCallback, pending_batch

    monkeypatch.setenv("USAGE_SPOOL_PATH", str(tmp_path / "usage.sqlite"))
    callback = UsageCallback("test", "openai", "model")
    model = mock_model(callback)
    loop, _, _ = make_loop()
    run(loop, model)
    entries = [json.loads(row[3])["call"] for row in pending_batch()]
    assert len(entries) == 1
    runtime = entries[0]["usage_detail"]["runtime"]
    assert runtime["goal_id"] == "test" and runtime["action_id"] == loop.state.current_action.id
    assert runtime["purpose"] == "RUNTIME_REASONING"
    assert "secret-prompt" not in json.dumps(entries)


def test_high_risk_capability_waits_for_approval_without_execution():
    b = binding()
    b.adapter.descriptor.requires_confirmation = True
    loop, _, _ = make_loop()
    run(loop, FakeModel([[tool_call()]]), [b])
    assert loop.state.status == GoalStatus.WAITING
    assert loop.state.next_action == "REQUEST_APPROVAL"
    assert b.invoke.await_count == 0


def test_artifact_keeps_decimal_and_date_type_information(tmp_path):
    import uuid
    from datetime import date
    from decimal import Decimal

    files = ArtifactStore(tmp_path)
    goal_id = uuid.uuid4()
    ref = files.write(goal_id, {"price": Decimal("123.000000000000000001"), "date": date(2026, 9, 23)})
    result = files.read(goal_id, ref)
    assert result["price"] == {"$runtime_type": "Decimal", "value": "123.000000000000000001"}
    assert result["date"] == {"$runtime_type": "date", "value": "2026-09-23"}


def test_live_document_sources_only_include_public_reference_metadata():
    loop, _, _ = make_loop()
    events = []
    loop.event_sink = events.append
    source = {"name": "销售计划", "document_id": "doc-1", "url": "https://example.com/doc", "content": "PRIVATE_DOCUMENT_CONTENT"}
    adapter = binding(kind=CapabilityType.KNOWLEDGE).adapter
    async def invoke(args, action_id):
        observation = adapter.observe("已检索", action_id, evidence=[source])
        return InvocationResult(observation, "参考资料", {"sources": [source]})
    tool = binding(invoke=invoke, kind=CapabilityType.KNOWLEDGE)
    run(loop, FakeModel([[tool_call()], [AIMessageChunk(content="完成")]]), [tool])
    completed = next(e for e in events if e.get("sources"))
    assert completed["sources"] == [{"name": "销售计划", "document_id": "doc-1", "url": "https://example.com/doc"}]
    assert "PRIVATE_DOCUMENT_CONTENT" not in str(events)



def test_invalid_proxy_arguments_replan_without_silent_task_loss():
    from cortexa.runtime.proxy import ProxyInvocation
    loop, _, _ = make_loop({"max_replans": 1})
    proxy = binding(raw={"success": True, "result": "数据已取得"}, kind=CapabilityType.AGENT)
    proxy.tool.args_schema = ProxyInvocation
    task = "查询2026年4至9月销量、销售额、目标达成、车型结构、区域排名及库存"
    model = FakeModel([
        [tool_call(args={"input": task, "priority": "high", "target_users": '["国内销售负责人"]'})],
        [tool_call(ident="fixed", args={"task": task})],
        [AIMessageChunk(content="已取得数据")],
    ])
    run(loop, model, [proxy])
    assert loop.state.status == GoalStatus.COMPLETE
    assert loop.state.consumed["max_replans"] == 1
    assert proxy.invoke.await_count == 1
    assert proxy.invoke.await_args.args[0] == {"task": task}
    feedback = [m.content for m in model.calls[1] if getattr(m, "tool_call_id", None) == "tc"]
    assert len(feedback) == 1 and "本次未派发" in feedback[0] and "task" in feedback[0]
    assert not any(item.get("title") == "Invalid tool arguments fell back to schema defaults" for item in loop.trace)


def test_invalid_collaboration_arguments_block_after_replan_budget():
    from cortexa.runtime.proxy import ProxyInvocation
    loop, _, _ = make_loop({"max_replans": 0})
    proxy = binding(raw={"success": True, "result": "数据已取得"}, kind=CapabilityType.AGENT)
    proxy.tool.args_schema = ProxyInvocation
    run(loop, FakeModel([[tool_call(args={"input": "不应丢失的子任务"})]]), [proxy])
    assert loop.state.status == GoalStatus.BLOCKED
    assert loop.state.reason == "invalid_collaboration_arguments"
    proxy.invoke.assert_not_awaited()


def test_web_budget_depletion_forces_wrapup_instead_of_halt():
    state = GoalState(limits=effective_limits({"web_calls": 2}))
    budget = RuntimeBudget(state)
    budget.reserve(web_calls=1)
    assert budget.phase() == BudgetPhase.NORMAL
    budget.reserve(web_calls=1)
    assert budget.phase() == BudgetPhase.FINALIZING
    assert state.budget_phase == BudgetPhase.FINALIZING


def test_web_budget_exhausted_goal_synthesizes_from_existing_observations():
    loop, _, _ = make_loop({"web_calls": 1})
    web = binding({"results": ["金吉拉500 来源", "CU525 来源"]}, kind=CapabilityType.WEB)
    model = FakeModel([[tool_call()], [AIMessageChunk(content="基于已获取来源给出对比。")]])
    events = run(loop, model, [web])
    assert loop.state.status == GoalStatus.COMPLETE
    assert loop.state.reason is None and loop.state.budget_failure is None
    assert web.invoke.await_count == 1 and loop.state.consumed["web_calls"] == 1
    finalize_note = model.calls[-1][-1]
    assert finalize_note.type == "system" and finalize_note.content.startswith("预算进入收尾阶段")
    assert [e["content"] for e in events if e["type"] == "token"] == ["基于已获取来源给出对比。"]


def test_web_budget_overflow_call_in_batch_is_skipped_not_fatal():
    loop, _, _ = make_loop({"web_calls": 1})
    web = binding({"results": ["来源A"]}, kind=CapabilityType.WEB)
    calls = [
        AIMessageChunk(content="", tool_calls=[
            {"id": "a", "name": "query", "args": {"city": "A"}},
            {"id": "b", "name": "query", "args": {"city": "B"}},
        ])
    ]
    model = FakeModel([calls, [AIMessageChunk(content="基于现有来源总结。")]])
    run(loop, model, [web])
    assert loop.state.status == GoalStatus.COMPLETE
    assert web.invoke.await_count == 1
    assert loop.state.partial is True
    assert loop.state.consumed["web_calls"] == 1
    tool_messages = [m for m in messages_from_dict(loop.payload["messages"]) if m.type == "tool"]
    assert "预算已进入收尾阶段" in tool_messages[-1].content


def test_repair_tool_args_falls_back_to_defaults_and_drops_extras():
    with pytest.raises(ValidationError) as error:
        SearchArgs.model_validate({"city": "杭州", "max_results": None})
    assert repair_tool_args(SearchArgs, {"city": "杭州", "max_results": None}, error.value) == (
        {"city": "杭州"},
        ["max_results"],
    )
    with pytest.raises(ValidationError) as error:
        SearchArgs.model_validate({"city": "杭州", "max_results": 50})
    assert repair_tool_args(SearchArgs, {"city": "杭州", "max_results": 50}, error.value) == (
        {"city": "杭州"},
        ["max_results"],
    )
    with pytest.raises(ValidationError) as error:
        SearchArgs.model_validate({"city": "杭州", "bogus": 1})
    assert repair_tool_args(SearchArgs, {"city": "杭州", "bogus": 1}, error.value) == (
        {"city": "杭州"},
        ["bogus"],
    )
    with pytest.raises(ValidationError) as error:
        SearchArgs.model_validate({"max_results": 2})
    assert repair_tool_args(SearchArgs, {"max_results": 2}, error.value) is None
    with pytest.raises(ValidationError) as error:
        Args.model_validate({"city": None})
    assert repair_tool_args(Args, {"city": None}, error.value) is None


def test_invalid_optional_tool_args_fall_back_to_defaults_and_execute():
    loop, _, _ = make_loop()
    web = binding({"results": ["来源1"]}, kind=CapabilityType.WEB, schema=SearchArgs)
    calls = AIMessageChunk(content="", tool_calls=[
        {"id": "a", "name": "query", "args": {"city": "杭州", "max_results": None}},
    ])
    model = FakeModel([[calls], [AIMessageChunk(content="搜索完成。")]])
    run(loop, model, [web])
    assert loop.state.status == GoalStatus.COMPLETE
    assert loop.state.reason is None
    assert web.invoke.await_count == 1
    assert web.invoke.await_args.args[0] == {"city": "杭州"}


def test_child_invalid_tool_args_wrap_up_with_body_instead_of_waiting():
    state = GoalState(limits=effective_limits({"max_replans": 0}), runtime_role="CHILD")
    loop, _, _ = make_loop(state=state)
    web = binding(kind=CapabilityType.WEB)
    malformed = AIMessageChunk(content="", tool_calls=[{"id": "a", "name": "query", "args": {}}])
    model = FakeModel([[malformed], [AIMessageChunk(content="完整方案正文")]])
    events = run(loop, model, [web])
    assert loop.state.status == GoalStatus.COMPLETE
    assert loop.state.partial is True
    assert web.invoke.await_count == 0
    assert [e["content"] for e in events if e["type"] == "token"] == ["完整方案正文"]
    feedback = [m.content for m in messages_from_dict(loop.payload["messages"]) if getattr(m, "tool_call_id", None) == "a"]
    assert len(feedback) == 1 and "放弃" in feedback[0] and "正文" in feedback[0]


def test_child_invalid_tool_args_replan_once_then_wrap_up():
    state = GoalState(limits=effective_limits({"max_replans": 1}), runtime_role="CHILD")
    loop, _, _ = make_loop(state=state)
    web = binding(kind=CapabilityType.WEB)
    malformed = AIMessageChunk(content="", tool_calls=[{"id": "a", "name": "query", "args": {}}])
    model = FakeModel([[malformed], [malformed], [AIMessageChunk(content="正文交付")]])
    events = run(loop, model, [web])
    assert loop.state.status == GoalStatus.COMPLETE
    assert loop.state.consumed["max_replans"] == 1
    assert web.invoke.await_count == 0
    assert [e["content"] for e in events if e["type"] == "token"] == ["正文交付"]
    feedback = [m.content for m in messages_from_dict(loop.payload["messages"]) if getattr(m, "tool_call_id", None) == "a"]
    assert len(feedback) == 2 and "重试" in feedback[0] and "放弃" in feedback[1]


def test_capability_failure_with_usable_results_wraps_up_instead_of_discarding():
    loop, _, _ = make_loop()
    adapter = CapabilityAdapter(
        CapabilityDescriptor(
            id="cap", workspace_id="ws", type=CapabilityType.WEB, name="query",
            availability="available", risk_level="low", requires_confirmation=False,
        )
    )
    seen = {"n": 0}

    async def flaky(args, action_id):
        seen["n"] += 1
        raw = {"results": ["来源1", "来源2"]} if seen["n"] == 1 else {"error": "failed"}
        return InvocationResult(adapter.observe(raw, action_id), str(raw), raw)

    web = Binding(
        SimpleNamespace(name="query", description="搜索", args_schema=Args), adapter, AsyncMock(side_effect=flaky)
    )
    batch = AIMessageChunk(content="", tool_calls=[
        {"id": "a", "name": "query", "args": {"city": "A"}},
        {"id": "b", "name": "query", "args": {"city": "B"}},
    ])
    model = FakeModel([[batch], [AIMessageChunk(content="先总结")], [AIMessageChunk(content="部分结论：来源1、来源2；第二次搜索失败。")]])
    events = run(loop, model, [web])
    assert loop.state.status == GoalStatus.COMPLETE
    assert loop.state.partial is True
    assert web.invoke.await_count == 2
    assert [e["content"] for e in events if e["type"] == "token"] == ["部分结论：来源1、来源2；第二次搜索失败。"]
    finalize_note = model.calls[-1][-1]
    assert finalize_note.type == "system" and "明确说明缺失或未完成的部分" in finalize_note.content


def test_capability_failure_without_usable_results_still_blocks():
    loop, _, _ = make_loop()
    model = FakeModel([[tool_call()], [AIMessageChunk(content="我总结一下")]])
    run(loop, model, [binding({"error": "failed"})])
    assert loop.state.status == GoalStatus.BLOCKED
    assert loop.state.reason == "unresolved_capability_failure"


def test_invalid_batches_after_retry_budget_finalize_from_collected_results():
    loop, _, _ = make_loop()
    loop.payload["observations"] = [
        {"status": "SUCCESS", "summary": "已收集 14 条来源", "facts": [], "evidence": [], "metadata": {}}
    ]
    web = binding(kind=CapabilityType.WEB)
    malformed = AIMessageChunk(content="", tool_calls=[{"id": None, "name": "query", "args": {}}])
    model = FakeModel(
        [[malformed], [malformed], [malformed], [malformed], [AIMessageChunk(content="基于已收集来源收尾。")]]
    )
    events = run(loop, model, [web])
    assert loop.state.status == GoalStatus.COMPLETE
    assert loop.state.partial is True
    assert loop.state.consumed["max_replans"] == 3
    assert web.invoke.await_count == 0
    assert [e["content"] for e in events if e["type"] == "token"] == ["基于已收集来源收尾。"]
    finalize_note = model.calls[-1][-1]
    assert finalize_note.type == "system" and finalize_note.content.startswith("预算进入收尾阶段")
