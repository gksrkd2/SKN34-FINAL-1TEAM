"""후속-1~4의 변경 계약만 외부 호출 없이 확인한다."""

import asyncio
import json
import uuid
from dataclasses import replace
from datetime import date

import httpx
import pytest
from v3_kb import repo_kb

from app.agent import llm
from app.agent import usage_diagnostics as diag
from app.agent.v3 import trade_agent
from app.agent.v3.answer import Task
from app.agent.v3.schemas import TurnContext
from app.agent.v3.specialists.dobae import retrieval
from app.agent.v3.specialists.dobae.agent import _grounded_part
from app.agent.v3.specialists.dobae.question import (
    AnswerPoint,
    Conditions,
    Observation,
    SearchCondition,
    interpret_question,
)
from app.knowledge import bm25, search_diagnostics


def knowledge(passage="코팅된 벽지는 부드러운 천으로 닦는다."):
    ix = bm25.build(
        [bm25.Chunk("K1", "spec", passage, trades=("도배",), rid="care")],
        {"spec": bm25.Doc(title="시방서", kind="kcs")},
    )
    return replace(repo_kb(), ix=ix)


def shown(part):
    return "\n".join(s.text for sec in part.sections for s in sec.sentences)


@pytest.mark.parametrize(
    "question,site_check,trades",
    [
        ("못 구멍이 있는 벽만 도배하고 싶어요", "못 구멍의 위치와 바탕 상태", {"dobae"}),
        ("도배 뒤 창문을 열어도 되나요", "벽지 건조 상태와 환기 시점", {"dobae"}),
        (
            "창 교체와 도배의 경계를 확인하고 싶어요",
            "창 주변 복구 담당과 마감 경계",
            {"dobae", "window"},
        ),
        ("가구는 옮기지 않고 도배하고 싶어요", "작업 공간과 가구 보양 범위", {"dobae"}),
    ],
)
def test_followup_missing_evidence_keeps_customer_and_site_checks(question, site_check, trades):
    c = Conditions(
        evidence_reviewed=True,
        answer_items=(question,),
        lookup_text=question,
        requested_work="도배",
        requested_trades=frozenset(trades),
        observations=(
            Observation(field="furniture", value=True, quote=question),
            Observation(field="water_mark", value=True, operation="retract", quote="물자국"),
        ),
        search_conditions=(
            SearchCondition(kind="check", quote=question, term="도배 점검", site_check=site_check),
        ),
    )
    task = Task(
        text=question,
        route="trade",
        trades=["dobae"],
        policy=[],
        ctx=TurnContext(
            user_id=uuid.UUID(int=0),
            today=date(2026, 12, 4),
            mode="llm",
        ),
    )
    part = trade_agent.run(task, replace(knowledge(), interpretations={("dobae", question): c}))
    text = shown(part)
    assert "확인하지 못했어요" in text and site_check in text
    assert question in text and "물자국" not in text
    assert not part.used_chunks
    if len(trades) > 1:
        assert "각 업체" in text


def test_followup_explanation_keeps_quote_and_application(monkeypatch):
    question = "코팅된 벽지는 어떻게 닦나요?"
    passage = "코팅된 벽지는 부드러운 천으로 닦는다."
    summary = "코팅된 벽지의 오염은 부드러운 천으로 닦는 기준이에요."
    calls = []

    async def structured(role, schema, messages):
        calls.append(role)
        response = {
            "facts": [],
            "request": {
                "question": question,
                "quote": question,
                "card_indices": [],
                "answer_items": ["어떻게 닦나요"],
            },
            "answer_points": [
                {
                    "item": "어떻게 닦나요",
                    "explanation": summary,
                    "support": "conditional",
                    "evidence": [{"ref": "K1", "quote": passage}],
                    "conditions": ["코팅된 벽지"],
                    "applicability": "unconfirmed",
                }
            ],
        }
        if "facts" in schema.model_fields:
            response.pop("answer_points")
        else:
            response = {"answer_points": response["answer_points"]}
        return schema.model_validate(response)

    monkeypatch.setattr(llm, "structured", structured)
    kb = knowledge(passage)
    c = asyncio.run(
        interpret_question(question, context=retrieval.question_context(kb, question, ""))
    )
    part = _grounded_part(kb, c)
    text = shown(part)
    assert summary in text and passage in text and "현장 미확인" in text
    assert part.used_chunks == ["K1"] and calls == ["trade", "trade"]
    assert all(
        s.cites == ["K1"] for sec in part.sections for s in sec.sentences if summary in s.text
    )


@pytest.mark.parametrize(
    "bad",
    ["quote_length", "quote_missing", "application_condition", "customer_fact", "output_guard"],
)
def test_followup_rejections_have_distinct_reasons_without_text(bad):
    passage = "코팅된 벽지는 부드러운 천으로 닦는다."
    point = {
        "item": "닦는 방법",
        "support": "direct",
        "evidence": [{"ref": "K1", "quote": passage}],
    }
    if bad == "quote_length":
        passage = "벽지의 상태를 먼저 점검한다. " * 30
        point["evidence"][0]["quote"] = passage
    elif bad == "quote_missing":
        point["evidence"][0]["quote"] = "고압으로 세척한다."
    elif bad == "application_condition":
        point.update(support="conditional", conditions=[])
    elif bad == "customer_fact":
        point.update(customer_facts=["고객이 확인하지 않은 재질"])
    elif bad == "output_guard":
        passage = "마른 바탕은 3일 뒤 시공한다."
        point["evidence"][0]["quote"] = passage
    observed = search_diagnostics.Diagnostics()
    token = search_diagnostics.active.set(observed)
    try:
        part = _grounded_part(
            knowledge(passage),
            Conditions(answer_items=("닦는 방법",), answer_points=(AnswerPoint(**point),)),
        )
    finally:
        search_diagnostics.active.reset(token)
    assert "확인하지 못했어요" in shown(part) and not part.used_chunks
    decisions = observed.decisions["dobae_grounding"]
    assert any(d["reason"] == bad for d in decisions)
    encoded = json.dumps(decisions, ensure_ascii=False)
    assert passage not in encoded and "고객이 확인하지 않은 재질" not in encoded


def test_followup_candidates_keep_rank_and_body_offsets_without_extra_prompt_fields():
    observed = search_diagnostics.Diagnostics()
    token = search_diagnostics.active.set(observed)
    try:
        payload = json.loads(retrieval.question_context(knowledge(), "코팅 벽지 닦기", ""))
    finally:
        search_diagnostics.active.reset(token)
    assert payload["evidence_candidates"][0]["source_type"] == "kcs"
    candidate = observed.decisions["dobae_candidates"][0]["candidates"][0]
    assert candidate["ref"] == "K1" and candidate["rank"] == 1
    assert candidate["body_start"] == 0 and candidate["body_end"] > 0


def test_followup_stage_failure_and_http_success_are_separate():
    async def run():
        observed = diag.Diagnostics()
        token = diag.active.set(observed)
        try:
            with pytest.raises(json.JSONDecodeError), diag.stage("structured_trade"):
                with diag.observe("openai", "gpt-6-luna", "trade") as hooks:
                    async with httpx.AsyncClient(
                        transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})),
                        **hooks,
                    ) as client:
                        await client.post(
                            "https://api.openai.com/v1/responses", json={"model": "gpt-6-luna"}
                        )
                json.loads("private invalid response")
        finally:
            diag.active.reset(token)
        summary = observed.summary()
        assert summary["calls"][0]["status"] == "ok"
        assert summary["calls"][0]["elapsed_ms"] >= 0
        assert summary["stages"][0]["reason"] == "parse_error"
        assert summary["stages"][0]["elapsed_ms"] >= 0
        assert summary["timing_aggregation"] == "nested_intervals_do_not_sum"
        assert "private" not in json.dumps(summary)

    asyncio.run(run())


@pytest.mark.parametrize(
    "error,expected",
    [(TimeoutError("private"), "timeout"), (ValueError("private"), "processing_error")],
)
def test_followup_failure_codes_do_not_save_exception_text(error, expected):
    assert diag.failure_reason(error) == expected


@pytest.mark.parametrize(
    "failure,reason", [("parse", "parse_error"), ("schema", "schema_error"), ("timeout", "timeout")]
)
def test_followup_structured_processing_failure_is_measured_without_network(
    monkeypatch, failure, reason
):
    from contextlib import asynccontextmanager

    import langchain_openai
    from pydantic import BaseModel

    class Result(BaseModel):
        answer: str

    class Model:
        def __init__(self, **kwargs):
            pass

        def with_structured_output(self, *args, **kwargs):
            return self

        async def ainvoke(self, messages):
            if failure == "parse":
                raise json.JSONDecodeError("private", "private", 0)
            if failure == "timeout":
                raise TimeoutError("private")
            return {"wrong": "private"}

    @asynccontextmanager
    async def client(*args):
        yield {}

    monkeypatch.setattr(langchain_openai, "ChatOpenAI", Model)
    monkeypatch.setattr(diag, "openai_client", client)
    monkeypatch.setattr(llm.settings, "llm_live", True)
    observed = diag.Diagnostics()
    token = diag.active.set(observed)
    try:
        with pytest.raises(llm.LLMError):
            asyncio.run(llm.structured("trade", Result, [("user", "private")]))
    finally:
        diag.active.reset(token)
    assert observed.stages[0]["stage"] == "structured_trade"
    assert observed.stages[0]["reason"] == reason
    assert not observed.calls and "private" not in json.dumps(observed.summary())


def test_followup_interpretation_failure_keeps_original_error_kind(monkeypatch):
    from app.agent.v3.turn import _interpret_before_split

    async def failed(*args, **kwargs):
        try:
            json.loads("private")
        except ValueError as error:
            raise llm.LLMError("wrapped") from error

    monkeypatch.setattr(llm, "structured", failed)
    observed = search_diagnostics.Diagnostics()
    token = search_diagnostics.active.set(observed)
    try:
        result = asyncio.run(_interpret_before_split(["dobae"], "벽지 닦기", kb=knowledge()))
    finally:
        search_diagnostics.active.reset(token)
    assert result == {"dobae": None}
    assert observed.decisions["interpretation_failure"] == [
        {"trade": "dobae", "phase": "before_split", "reason": "parse_error"}
    ]


def test_followup_case_cannot_be_used_as_general_rule():
    passage = "이 집은 창문을 열어 말렸어요."
    kb = knowledge(passage)
    kb = replace(
        kb,
        ix=bm25.build(
            [bm25.Chunk("K1", "case", passage, trades=("도배",), rid="case")],
            {"case": bm25.Doc(title="시공 사례", kind="platform")},
        ),
    )
    c = Conditions(
        answer_items=("건조 기준",),
        answer_points=(
            AnswerPoint(
                item="건조 기준",
                support="direct",
                explanation="창문을 열어 말려야 해요.",
                evidence=[{"ref": "K1", "quote": passage}],
            ),
        ),
    )
    part = _grounded_part(kb, c)
    assert "말려야" not in shown(part) and "확인하지 못했어요" in shown(part)
    assert not part.used_chunks


def test_followup_rejected_model_ref_is_not_saved_in_diagnostics(monkeypatch):
    question = "벽지 닦는 방법"

    async def structured(role, schema, messages):
        response = {
            "facts": [],
            "request": {
                "question": question,
                "quote": question,
                "card_indices": [],
                "answer_items": ["닦는 방법"],
            },
            "answer_points": [
                {
                    "item": "닦는 방법",
                    "support": "direct",
                    "evidence": [
                        {"ref": "private-untrusted-ref", "quote": "private-untrusted-quote"}
                    ],
                }
            ],
        }
        if "facts" in schema.model_fields:
            response.pop("answer_points")
        else:
            response = {"answer_points": response["answer_points"]}
        return schema.model_validate(response)

    monkeypatch.setattr(llm, "structured", structured)
    observed = search_diagnostics.Diagnostics()
    token = search_diagnostics.active.set(observed)
    try:
        c = asyncio.run(
            interpret_question(
                question, context=retrieval.question_context(knowledge(), question, "")
            )
        )
    finally:
        search_diagnostics.active.reset(token)
    assert not c.answer_points
    assert "private-untrusted" not in json.dumps(observed.decisions)
