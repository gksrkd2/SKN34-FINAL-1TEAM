"""조건부 생성의 호출 경계·현재 사실·실패 처리를 무과금으로 확인한다."""

import asyncio
import json
from dataclasses import replace

import pytest

from app.agent import llm
from app.agent import usage_diagnostics as diag
from app.agent.v3.specialists.dobae import question as q
from app.agent.v3.specialists.dobae.agent import _grounded_part
from app.agent.v3.specialists.dobae.test_followup import knowledge, shown
from app.knowledge import search_diagnostics

QUESTION = "코팅된 벽지는 어떻게 닦나요?"
ITEM = "어떻게 닦나요"
PASSAGE = "코팅된 벽지는 부드러운 천으로 닦는다."
CANDIDATES = [{"ref": "K1", "text": PASSAGE, "max_chars": 200, "source_type": "kcs"}]


def interpretation(**updates):
    data = {
        "facts": [],
        "request": {
            "question": QUESTION,
            "quote": QUESTION,
            "card_indices": [],
            "purpose": "explain",
            "answer_items": [ITEM],
        },
        "trade_mentions": [{"trade": "dobae", "role": "requested", "quote": QUESTION}],
    }
    data.update(updates)
    return data


def generation(ref="K1", quote=PASSAGE):
    return {
        "answer_points": [
            {
                "item": ITEM,
                "explanation": "코팅된 벽지를 닦을 때는 부드러운 천을 쓰는 기준이에요.",
                "evidence": [{"ref": ref, "quote": quote}],
                "support": "conditional",
                "conditions": ["코팅된 벽지"],
                "applicability": "unconfirmed",
            }
        ],
    }


def invoke(monkeypatch, data=None, *, candidates=CANDIDATES, generated=None, previous=""):
    calls = []

    async def structured(role, schema, messages):
        calls.append((role, schema, json.loads(messages[-1][1])))
        if len(calls) == 1:
            return schema.model_validate(data or interpretation())
        if isinstance(generated, Exception):
            raise generated
        return schema.model_validate(generated if generated is not None else generation())

    monkeypatch.setattr(llm, "structured", structured)
    conditions = asyncio.run(
        q.interpret_question(
            QUESTION,
            context=json.dumps({"previous": previous, "evidence_candidates": candidates}),
        )
    )
    return conditions, calls


def test_conditional_b_separates_output_and_generates_once(monkeypatch):
    c, calls = invoke(monkeypatch)
    assert [call[0] for call in calls] == ["trade", "trade"]
    assert "answer_points" not in calls[0][1].model_fields
    assert set(calls[1][1].model_fields) == {"answer_points"}
    part = _grounded_part(knowledge(PASSAGE), c)
    assert c.answer_points[0].explanation in shown(part)
    assert PASSAGE in shown(part) and "현장 미확인" in shown(part)
    assert part.used_chunks == ["K1"]


@pytest.mark.parametrize(
    "case",
    [
        "no_candidates",
        "no_items",
        "outside",
        "other_trade",
        "quote_route",
        "scope",
        "surface",
        "comparison",
        "duration",
        "waiting",
        "source_policy",
        "price",
        "inquiry",
        "inspection",
        "definition",
        "inspection_location",
    ],
)
def test_conditional_b_skips_unneeded_generation(monkeypatch, case):
    data = interpretation()
    candidates = CANDIDATES
    previous = ""
    if case == "no_candidates":
        candidates = []
    elif case == "no_items":
        data["request"]["answer_items"] = []
    elif case == "outside":
        data["intent"] = {"scope": "outside", "price_requested": False, "quote": QUESTION}
    elif case == "other_trade":
        data["trade_mentions"][0]["trade"] = "film"
    elif case == "quote_route":
        data["intent"] = {
            "scope": "construction",
            "price_requested": False,
            "quote": QUESTION,
            "requested_routes": ["quote_explanation"],
        }
    elif case in {"scope", "surface"}:
        data["request"][case + "_needs_confirmation"] = True
    elif case == "comparison":
        data["comparison"] = {
            "materials": ["코팅", "벽"],
            "criteria": [],
            "quote": QUESTION,
            "needs_confirmation": True,
        }
    elif case == "duration":
        data["request"]["duration_only"] = True
    elif case == "price":
        data["intent"] = {
            "scope": "construction",
            "price_requested": True,
            "quote": QUESTION,
        }
    elif case == "inquiry":
        data["request"]["inquiry_draft"] = {"quote": QUESTION}
    elif case == "inspection":
        data["request"]["inspection_draft"] = {"quote": QUESTION, "observation": "코팅된 벽지"}
    elif case in {"definition", "inspection_location"}:
        data["request"]["definition_only" if case == "definition" else case] = True
    elif case == "waiting":
        previous = "확인 중인 질문: 어느 부위인가요?"
    elif case == "source_policy":
        candidates = [dict(CANDIDATES[0], source_type="book")]
    c, calls = invoke(monkeypatch, data, candidates=candidates, previous=previous)
    assert len(calls) == 1 and not c.answer_points


def test_conditional_b_retracted_fact_is_not_forwarded(monkeypatch):
    old = "벽지가 들떠 있어요"
    corrected = "코팅된 벽지"
    data = interpretation(
        continues_previous=True,
        facts=[
            {"field": "lifting", "value": True, "quote": old},
            {"field": "lifting", "value": True, "quote": corrected, "operation": "retract"},
        ],
    )
    c, calls = invoke(monkeypatch, data, previous=f"이전 고객 질문: {old}\n이전 상담 답변: 추정")
    assert c.lifting is None
    payload = json.dumps(calls[1][2], ensure_ascii=False)
    assert old not in payload and "추정" not in payload
    assert old not in shown(_grounded_part(knowledge(), c))


def test_conditional_b_generation_failure_keeps_interpretation(monkeypatch):
    observed = diag.Diagnostics()
    token = diag.active.set(observed)
    try:
        c, calls = invoke(monkeypatch, generated=llm.LLMError("private provider response"))
    finally:
        diag.active.reset(token)
    assert c.answer_items == (ITEM,) and c.generation_failed
    assert len(calls) == 2 and not c.answer_points
    assert "설명을 만들지 못했어요" in shown(_grounded_part(knowledge(), c))
    assert any(s["stage"] == "dobae_generation" and s["status"] == "error" for s in observed.stages)
    assert "private" not in json.dumps(observed.summary())


@pytest.mark.parametrize("bad", ["ref", "quote", "item", "fact"])
def test_conditional_b_invalid_generated_evidence_is_not_displayed(monkeypatch, bad):
    generated = generation()
    point = generated["answer_points"][0]
    if bad == "ref":
        point["evidence"][0]["ref"] = "private-ref"
    elif bad == "quote":
        point["evidence"][0]["quote"] = "없는 근거"
    elif bad == "item":
        point["item"] = "요청하지 않은 설명"
    else:
        point["customer_facts"] = ["철회한 과거 사실"]
    observed = search_diagnostics.Diagnostics()
    token = search_diagnostics.active.set(observed)
    try:
        c, calls = invoke(monkeypatch, generated=generated)
        part = _grounded_part(knowledge(), c)
    finally:
        search_diagnostics.active.reset(token)
    assert len(calls) == 2 and not part.used_chunks
    assert "private-ref" not in json.dumps(observed.decisions)


def test_conditional_b_free_mode_does_not_call_generator(monkeypatch):
    from datetime import date
    from uuid import UUID

    from app.agent.v3 import trade_agent
    from app.agent.v3.answer import Task
    from app.agent.v3.schemas import TurnContext

    async def forbidden(*args, **kwargs):
        pytest.fail("무료 모드에서 모델을 호출함")

    monkeypatch.setattr(llm, "structured", forbidden)
    part = trade_agent.run(
        Task(
            text="벽지 닦기",
            route="trade",
            trades=["dobae"],
            policy=[],
            ctx=TurnContext(user_id=UUID(int=0), today=date(2026, 12, 4), mode="free"),
        ),
        replace(knowledge(), interpretations={}),
    )
    assert part.sections or part.unknown


def test_conditional_b_skipped_comparison_keeps_existing_question(monkeypatch):
    from datetime import date
    from uuid import UUID

    from app.agent.v3 import trade_agent
    from app.agent.v3.answer import Task
    from app.agent.v3.schemas import TurnContext

    question = "합지와 실크 중 뭘 고를까요?"
    from app.agent.v3.specialists.dobae.generation import generate_answer

    async def forbidden(*args, **kwargs):
        pytest.fail("필수 비교 기준을 묻기 전에 생성함")

    monkeypatch.setattr(llm, "structured", forbidden)
    c = q.Conditions(
        answer_items=(question,),
        evidence_reviewed=True,
        comparison=q.MaterialComparison(
            materials=["합지", "실크"],
            criteria=[],
            quote=question,
            needs_confirmation=True,
        ),
    )
    c = asyncio.run(generate_answer(question, c, CANDIDATES))
    assert c.generation_skipped
    part = trade_agent.run(
        Task(
            text=question,
            route="trade",
            trades=["dobae"],
            policy=[],
            ctx=TurnContext(user_id=UUID(int=0), today=date(2026, 12, 4), mode="llm"),
        ),
        replace(knowledge(), interpretations={("dobae", question): c}),
    )
    assert part.ask and part.ask.slot == "dobae.comparison"
