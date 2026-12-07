import asyncio
import json
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from langchain_core.messages import AIMessage

from cortexa.agents.knowledge import retrieve_knowledge
from cortexa.config.llm_providers import ProviderConfig
from cortexa.data import doc_storage
from cortexa.rag import evidence
from cortexa.rag.evidence import EvidenceCandidate
from cortexa.runtime.adapters import retrieval_adapter
from cortexa.runtime.capabilities import CapabilityType
from cortexa.runtime.loop import token_upper_bound


def document(name, text, **metadata):
    return SimpleNamespace(
        id=uuid.uuid4(), knowledge_base_id=uuid.uuid4(), name=name, content=text, metadata_json=metadata
    )


def agent():
    return SimpleNamespace(id=uuid.uuid4(), workspace_id=uuid.uuid4(), knowledge_base_ids=[], status="active")


@pytest.fixture
def judge(monkeypatch):
    from collections import OrderedDict

    monkeypatch.setattr(evidence, "_reviews", OrderedDict())
    monkeypatch.setattr(evidence, "resolve_model_name", Mock(return_value="evaluator"))
    monkeypatch.setattr(
        evidence, "get_provider_config", Mock(return_value=ProviderConfig("openai", "test-evaluator", api_key="test"))
    )
    model = SimpleNamespace(ainvoke=AsyncMock())
    monkeypatch.setattr(evidence, "create_llm", Mock(return_value=model))
    return model.ainvoke


def retrieve(monkeypatch, documents, query, *, budget=6000, indexed=()):
    monkeypatch.setattr(doc_storage, "load_document_content", lambda _: None)
    source_agent = agent()
    db = SimpleNamespace(execute=AsyncMock(side_effect=[
        Mock(scalars=lambda: Mock(all=lambda: documents)), Mock(all=lambda: indexed),
    ]))
    sources, stats = [], {}
    context = asyncio.run(retrieve_knowledge(source_agent, query, db, sources, stats, context_budget=budget))
    return context, sources, stats


def verdict(candidate, grade, claims=(), *, conflict=False):
    return {
        "candidate_id": candidate["candidate_id"], "grade": grade, "conflict": conflict,
        "supported_claims": [{"requirement": number, "quote": quote} for number, quote in claims],
        "reason": "判定覆盖范围",
    }


def reply(requirements, make_verdict, *, missing=()):
    async def respond(messages):
        request = json.loads(messages[1].content)
        values = {
            "requirements": requirements, "missing": list(missing),
            "verdicts": [make_verdict(c) for c in request["candidates"]],
        }
        return AIMessage(content=[{"type": "text", "text": json.dumps(values, ensure_ascii=False)}])

    return respond


@pytest.mark.parametrize("query, name, primary, reference, background, irrelevant", [
    ("鹭影 7 CVT 的变速方式是什么", "鹭影 7 CVT 手册", "鹭影 7 CVT 使用无级变速。",
     "鹭影 7 手动版使用齿轮变速。", "鹭影 7 CVT 的变速发展历程。", "鹭影 7 CVT 的上市日期。"),
    ("青禾保障的等待期几天", "青禾保障条款", "青禾保障的等待期为 30 天。",
     "青禾保障的旧版等待期不同。", "青禾保障为何设置等待期。", "青禾保障的电子版封面。"),
    ("远程办公的审批人是谁", "远程办公规定", "远程办公须由直属主管审批。",
     "远程办公审批流程正在拟定。", "远程办公审批流程的演进。", "远程办公设备摆放建议。"),
])
def test_same_judge_handles_multiple_domains(monkeypatch, judge, query, name, primary, reference, background, irrelevant):
    names = [name, name + "对照", name + "背景", name + "其他"]
    grades = dict(zip(names, ("DIRECT", "RELATED", "BACKGROUND", "IRRELEVANT")))
    judge.side_effect = reply([query], lambda c: verdict(
        c, grades[c["name"]], [(1, primary)] if c["name"] == name else [],
    ))
    context, sources, stats = retrieve(
        monkeypatch, [document(n, t) for n, t in zip(names, (primary, reference, background, irrelevant))], query,
    )
    assert judge.await_count == 1
    assert [source["evidence_grade"] for source in sources] == ["DIRECT", "RELATED", "BACKGROUND"]
    assert sources[0]["supported_claims"] == [{"requirement": query, "quote": primary}]
    assert stats["evidence_status"] == "DIRECT_AVAILABLE"
    assert irrelevant not in context and primary in context


@pytest.mark.parametrize("bad_response", ["wrong_id", "duplicate_id", "unquoted", "wrong_requirement", "missing_quote", "malformed"])
def test_invalid_judgment_leaves_only_unverified_sources(monkeypatch, judge, bad_response):
    text = "实验室开放时间为周五 14:00。"

    async def respond(messages):
        candidates = json.loads(messages[1].content)["candidates"]
        passed = verdict(candidates[0], "DIRECT", [(1, text)])
        other = verdict(candidates[1], "IRRELEVANT")
        if bad_response == "wrong_id":
            passed["candidate_id"] = "unauthorized"
        elif bad_response == "duplicate_id":
            other["candidate_id"] = passed["candidate_id"]
        elif bad_response == "unquoted":
            passed["supported_claims"][0]["quote"] = "周六 14:00"
        elif bad_response == "wrong_requirement":
            passed["supported_claims"][0]["requirement"] = 2
        elif bad_response == "missing_quote":
            passed["supported_claims"].clear()
        elif bad_response == "malformed":
            return AIMessage(content="无法解析的回复")
        return AIMessage(content=json.dumps({"requirements": ["开放时间"], "missing": [], "verdicts": [passed, other]}))

    judge.side_effect = respond
    # Both snippets are real candidates. Keep ordering stable for this test.
    docs = [document("开放时间.txt", text), document("实验室开放规定.txt", text + " 请提前登记。")]
    context, sources, stats = retrieve(monkeypatch, docs, "实验室开放时间")
    assert {source["evidence_grade"] for source in sources} == {"UNVERIFIED"}
    assert stats["evidence_status"] == "EVIDENCE_UNVERIFIED"
    assert stats["retrieval_trace"]["judge"]["judge_error"] == "invalid_response"
    assert "证据等级未判定" in context
    adapter = retrieval_adapter(agent(), CapabilityType.KNOWLEDGE)
    assert adapter.observe(context, "action", evidence=sources, metadata=stats).status == "PARTIAL"


def test_timeout_and_missing_provider_are_visible_and_uncached(monkeypatch, judge):
    docs = [document("展馆公告.txt", "展馆每天 10:00 开放。")]
    judge.side_effect = TimeoutError
    for _ in range(2):
        _, sources, stats = retrieve(monkeypatch, docs, "展馆开放时间")
        assert sources[0]["evidence_grade"] == "UNVERIFIED"
        assert stats["retrieval_trace"]["judge"]["judge_error"] == "timeout"
    assert judge.await_count == 2 and not evidence._reviews
    evidence.get_provider_config.side_effect = ValueError("model unavailable")
    _, _, stats = retrieve(monkeypatch, docs, "展馆开放时间")
    assert stats["retrieval_trace"]["judge"]["judge_error"] == "model_unavailable"
    assert judge.await_count == 2


def test_timeout_keeps_unverified_candidates_instead_of_claiming_absence(monkeypatch, judge):
    docs = [
        document("产品手册", "甲车型的卖点是低座高。"),
        document("在产车型", "甲车型在产。"),
        document("其他资料", "甲车型售后政策说明。"),
        document("补充说明", "甲车型交付周期说明。"),
    ]
    judge.side_effect = TimeoutError
    context, sources, stats = retrieve(monkeypatch, docs, "甲车型卖点")
    assert {source["document_id"] for source in sources} == {str(doc.id) for doc in docs}
    assert {source["evidence_grade"] for source in sources} == {"UNVERIFIED"}
    assert stats["evidence_status"] == "EVIDENCE_UNVERIFIED"
    assert "不能据此断言知识库没有该资料" in context


def test_large_candidate_set_is_judged_in_parallel_batches(monkeypatch, judge):
    candidates = [
        EvidenceCandidate(f"p{index}", f"d{index}", f"文档{index}", "full_text", f"卖点是第 {index} 项配置。")
        for index in range(1, 9)
    ]

    async def respond(messages):
        request = json.loads(messages[1].content)
        verdicts = [verdict(candidate, "DIRECT", [(1, candidate["text"])]) for candidate in request["candidates"]]
        return AIMessage(content=json.dumps({
            "requirements": ["卖点"], "missing": [], "verdicts": verdicts,
        }, ensure_ascii=False))

    judge.side_effect = respond
    trace = {}
    review = asyncio.run(evidence.judge_evidence(agent(), "卖点", candidates, trace=trace))
    assert review is not None and len(review.verdicts) == 8
    assert review.requirements == ["卖点"]
    assert len(trace["batches"]) == 2 and trace["judge_status"] == "verified"
    assert judge.await_count == 2


def test_success_cache_depends_on_authorized_content_scope_and_model(monkeypatch, judge):
    one_agent = agent()
    candidates = [evidence.EvidenceCandidate("p1", "doc-id", "规定", "full_text", "审批人是直属主管。")]
    judge.side_effect = reply(["审批人"], lambda c: verdict(c, "DIRECT", [(1, c["text"])]))

    async def check():
        first = await evidence.judge_evidence(one_agent, "审批人是谁", candidates, trace={})
        first.verdicts.clear()
        trace = {}
        second = await evidence.judge_evidence(one_agent, "审批人是谁", candidates, trace=trace)
        assert second.verdicts and trace["cached"] is True
        assert judge.await_count == 1
        await evidence.judge_evidence(agent(), "审批人是谁", candidates, trace={})
        changed = [evidence.EvidenceCandidate("p1", "doc-id", "规定", "full_text", "审批人是部门负责人。")]
        await evidence.judge_evidence(one_agent, "审批人是谁", changed, trace={})
        evidence.get_provider_config.return_value = ProviderConfig("openai", "evaluator-v2", api_key="test")
        await evidence.judge_evidence(one_agent, "审批人是谁", candidates, trace={})

    asyncio.run(check())
    assert judge.await_count == 4
    assert evidence.resolve_model_name.call_args.args == (one_agent, "rag_evidence")
    assert evidence.create_llm.call_args.kwargs == {"max_retries": 0}


@pytest.mark.parametrize("explicit_missing", [[], [2]])
def test_uncovered_requirement_stays_missing_even_with_direct_evidence(monkeypatch, judge, explicit_missing):
    quote = "新员工培训由导师负责。"
    judge.side_effect = reply(["负责人", "周期"], lambda c: verdict(c, "DIRECT", [(1, quote)]), missing=explicit_missing)
    context, sources, stats = retrieve(monkeypatch, [document("培训制度", quote)], "新员工培训负责人和周期")
    assert sources[0]["evidence_grade"] == "DIRECT"
    assert stats["evidence_status"] == "EVIDENCE_INSUFFICIENT"
    assert stats["missing_requirements"] == ["周期"] and "未覆盖事项：周期" in context


def test_conflicted_requirement_cannot_be_completed_from_either_source(monkeypatch, judge):
    judge.side_effect = reply(["期限"], lambda c: verdict(c, "DIRECT", [(1, c["text"])], conflict="旧" in c["name"]))
    _, sources, stats = retrieve(monkeypatch, [document("新通知", "领取期限为 5 天。"),
                                             document("旧通知", "领取期限为 10 天。")], "领取期限")
    assert {source["evidence_grade"] for source in sources} == {"RELATED"}
    assert any(source["conflict"] for source in sources)
    assert stats["missing_requirements"] == ["期限"]


def test_summary_only_and_duplicate_index_cannot_become_original_evidence(monkeypatch, judge):
    summary = document("青禾保障", "青禾保障的等待期为 30 天。", summary_source="llm", index_status="ready")
    judge.side_effect = reply(["等待期"], lambda c: verdict(c, "DIRECT", [(1, c["text"])]))
    context, sources, stats = retrieve(monkeypatch, [summary], "青禾保障等待期", indexed=[
        (summary.id, summary.knowledge_base_id, summary.content),
    ])
    assert sources[0]["evidence_grade"] == "RELATED" and sources[0]["summary_only"]
    assert "[仅摘要]" in context and stats["summary_only_count"] == 1
    assert stats["evidence_status"] == "EVIDENCE_INSUFFICIENT"


def test_context_budget_checks_actual_injected_passages(monkeypatch, judge):
    short = document("简短规定", "寿命要求为三年。")
    long = document("环境规定", "温度要求为 42 度。" + "环境条件。" * 100)
    judge.side_effect = reply(["寿命", "温度"], lambda c: verdict(c, "DIRECT", [
        (1, "寿命要求为三年。") if c["name"] == short.name else (2, "温度要求为 42 度。"),
    ]))
    context, sources, stats = retrieve(monkeypatch, [short, long], "寿命要求和温度要求", budget=540)
    assert len(sources) == 1 and sources[0]["document_id"] == str(short.id)
    assert stats["evidence_status"] == "EVIDENCE_INSUFFICIENT" and stats["missing_requirements"] == ["温度"]
    assert stats["truncated"] and token_upper_bound(context) <= 540


def test_empty_candidates_do_not_call_model(monkeypatch, judge):
    _, sources, stats = retrieve(monkeypatch, [], "开放时间")
    assert not sources and stats["evidence_status"] == "EVIDENCE_INSUFFICIENT"
    judge.assert_not_awaited()
