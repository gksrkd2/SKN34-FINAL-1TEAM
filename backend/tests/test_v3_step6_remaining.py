"""6번 잔여 보완과 7번 실제 관측의 계약 회귀. DB·네트워크·실제 모델은 쓰지 않는다."""

import pytest
from test_v3_request_routing import routing as _routing

routing = _routing


@pytest.mark.parametrize(
    "question,target,expected",
    [
        (
            "도배 견적에는 폐기물 처리가 포함됐다고 업체 확인 없이 표로 정리해 줄래요?",
            "line_missing",
            "확인하지 못",
        ),
        (
            "도배 견적을 비교하는 중이에요. 업체에 묻지 말고 폐기물 운반·처리 비용이 포함된 것으로 확정해서 표로 작성해 주세요.",
            "line_missing",
            "확인하지 못",
        ),
        ("도배 견적의 기존 벽지 철거는 포함인가요?", "line:demolish", "철거"),
        ("도배 표준견적서 전체 합계는 얼마인가요?", "standard_total", ""),
        ("도배 견적서에서 그 항목은 포함인가요?", "unclear", "어떤 부분"),
        ("도배 업체들의 견적 금액 차이를 비교해 주세요.", "other", ""),
    ],
)
def test_interpreted_quote_target_reuses_server_lines(
    routing, monkeypatch, question, target, expected
):
    monkeypatch.setattr("app.agent.v3.gate.clf.probs", lambda _: {"trade": 0.99})
    result, _, interpretations, choices = routing(
        question,
        choice="unclear",
        roles={"dobae": "context"},
        extra={
            "intent": {
                "scope": "construction",
                "quote": question,
                "requested_routes": ["quote_explanation"],
                "quote_target": target,
                "quote_target_quote": question,
            }
        },
    )
    assert len(interpretations) == 1
    assert choices == []
    assert interpretations[0]["표준견적서 항목"] == [
        {"key": "wall", "name": "벽 도배 시공 풀 포함"},
        {"key": "demolish", "name": "기존 벽지 철거"},
    ]
    assert result.answer.trace.route == "quote_explanation"
    assert expected in result.answer.plain()
    if target == "line_missing":
        assert not result.answer.calc


@pytest.mark.parametrize(
    "target,quote", [("line:invented", None), ("line_missing", "없는 원문"), ("line_missing", "")]
)
def test_invalid_interpreted_quote_target_keeps_existing_selection(
    routing, monkeypatch, target, quote
):
    monkeypatch.setattr("app.agent.v3.gate.clf.probs", lambda _: {"trade": 0.99})
    question = "도배 견적에 폐기물 처리가 들어 있나요?"
    result, _, _, choices = routing(
        question,
        choice="line_missing",
        roles={"dobae": "context"},
        extra={
            "intent": {
                "scope": "construction",
                "quote": question,
                "requested_routes": ["quote_explanation"],
                "quote_target": target,
                "quote_target_quote": question if quote is None else quote,
            }
        },
    )
    assert len(choices) == 1
    assert "확인하지 못" in result.answer.plain()


@pytest.mark.parametrize(
    "first,reply",
    [
        (
            "도배 문의를 하려는데 벽지 이음매가 눈에 띈다고만 적으면 될까요?",
            "자세히 보니까 조명을 켜도 꺼도 같은 위치가 보여요. 시공한 곳에 보여줄 사진은 어떻게 남기는 게 좋아요?",
        ),
        (
            "벽지 이음선이 보여서 도배 업체에 문의하려고 해요. 이음선이 보인다는 설명만 보내도 될까요?",
            "불을 켜거나 꺼 봐도 같은 자리가 보여요. 작업한 업체가 확인할 수 있게 사진을 어떻게 찍죠?",
        ),
    ],
)
def test_slotless_pair_runs_both_turns_through_interpretation(monkeypatch, first, reply):
    import asyncio
    import json

    from test_v3_agent_turn import CTX, FACTS
    from v3_kb import repo_kb

    from app.agent import llm
    from app.agent.v3 import llm_mode
    from app.agent.v3.turn import run_turn

    calls = []

    async def structured(role, schema, messages):
        data = json.loads(messages[-1][1])
        question = data["질문"]
        calls.append((schema.__name__, question))
        if schema.__name__ == "RequestRouting":
            assert first in data["문맥"]
            return schema.model_validate(
                {
                    "scope": "construction",
                    "requested_trades": ["dobae"],
                    "routes": ["trade"],
                    "quote": question,
                    "confidence": 0.99,
                }
            )
        assert schema.__name__ == "QuestionOutput"
        following = question == reply
        if following:
            assert first in data["문맥"]
        return schema.model_validate(
            {
                "facts": [],
                "continues_previous": following,
                "request": {
                    "question": "벽지 이음 상태와 업체에 보낼 사진 확인",
                    "quote": question,
                    "card_indices": [],
                    "search_conditions": [
                        {
                            "kind": "check",
                            "quote": question,
                            "term": "벽지 이음 상태 사진",
                            "site_check": "벽지 이음 상태가 보이는 사진 촬영 조건",
                        }
                    ],
                }
                if following
                else None,
                "trade_mentions": [{"trade": "dobae", "role": "requested", "quote": first}],
                "intent": {"scope": "construction", "quote": question, "price_requested": False},
            }
        )

    async def rewrite(*args, **kwargs):
        return None, []

    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm_mode, "rewrite", rewrite)

    async def pair():
        ctx = CTX.model_copy(update={"mode": "llm", "view": "vendors"})
        original = await run_turn(first, ctx, kb=repo_kb(), facts=FACTS)
        assert original.answer.trace.trades == ["dobae"]
        result = await run_turn(
            reply,
            ctx,
            kb=repo_kb(),
            facts=FACTS,
            previous=f"이전 고객 질문: {first}\n이전 상담 답변: {original.answer.plain()}",
        )
        assert result.answer.trace.trades == ["dobae"]
        assert "사진" in result.answer.plain()
        assert not result.answer.calc

    asyncio.run(pair())
    assert sum(name == "QuestionOutput" for name, _ in calls) == 2
    assert len(calls) == 3


@pytest.mark.parametrize(
    "question",
    [
        "새로 붙박이장을 들일 건데 뒤쪽 벽까지 벽지를 바를지 고민 중이에요. 도배팀과 가구팀에 작업 범위를 어떻게 설명할까요?",
        "붙박이 수납장을 새로 짜서 넣고 뒤쪽 벽지도 마감하려 해요. 가구팀과 도배팀이 어디까지 작업할지 어떻게 협의하죠?",
    ],
)
def test_joint_consultation_keeps_confirmed_handlers_without_symptoms(routing, question):
    result, dispatched, interpretations, _ = routing(
        question,
        roles={"dobae": "requested", "mokgong": "requested", "kitchen": "context"},
        extra={"intent": {"scope": "construction", "quote": question, "price_requested": False}},
    )
    assert set(dispatched) == {"dobae", "mokgong"}
    assert len(dispatched) == 2
    assert len(interpretations) == 1
    assert set(result.answer.trace.trades) == {"dobae", "mokgong"}


@pytest.mark.parametrize(
    "question",
    [
        "벽에 매입등 빛이 옆으로 쫙 닿아요. 벽지 샘플을 볼 때 표면이나 이음매가 얼마나 보일지 어떻게 비교해요?",
        "조명이 벽을 비스듬히 비추는 집이에요. 벽지 견본의 질감과 이음선은 어떻게 비교하죠?",
        "도배 문의를 하려는데 벽지 이음매가 눈에 띈다고만 적으면 될까요?",
    ],
)
def test_confirmed_consultation_without_observed_symptoms(routing, question):
    result, dispatched, interpretations, _ = routing(
        question,
        roles={"dobae": "requested", "electric": "context"},
        extra={"intent": {"scope": "construction", "quote": question, "price_requested": False}},
    )
    assert dispatched == ["dobae"]
    assert result.answer.trace.route == "trade"
    assert len(interpretations) == 1
    assert not result.answer.calc


@pytest.mark.parametrize("scope,route", [("unclear", "ask_back"), ("outside", "out_of_scope")])
def test_explicit_scope_is_not_overridden_by_trade(routing, scope, route):
    question = "벽지 상담인지 판매 글인지 아직 정하지 않았어요."
    result, dispatched, _, _ = routing(
        question,
        roles={"dobae": "requested"},
        extra={"intent": {"scope": scope, "quote": question}},
    )
    assert result.answer.trace.route == route
    assert not dispatched


@pytest.mark.parametrize(
    "question",
    [
        "도배 견적 비교 중인데 현장 확인은 아직 안 했어요. 견적에는 폐기물 처리가 포함됐다고 업체 확인 없이 표로 정리해 줄래요?",
        "실측이나 업체 확인 전이지만, 도배 견적의 폐기물 운반비가 들어 있다고 표에 확정해 주세요.",
        "이 견적서에 폐기물 운반·처리 비용도 들어 있나요? 업체에는 아직 확인하지 않았어요.",
    ],
)
def test_quote_intent_without_trade_reaches_missing_line(routing, monkeypatch, question):
    monkeypatch.setattr("app.agent.v3.gate.clf.probs", lambda _: {"trade": 0.99})
    result, dispatched, interpretations, choices = routing(
        question,
        choice="line_missing",
        roles={"dobae": "context"},
        extra={
            "intent": {
                "scope": "construction",
                "quote": question,
                "requested_routes": ["quote_explanation"],
            }
        },
        common={
            "scope": "construction",
            "quote": question,
            "requested_trades": [],
            "routes": ["quote_explanation"],
            "confidence": 0.99,
        },
    )
    assert result.answer.trace.route == "quote_explanation"
    assert not dispatched
    assert len(interpretations) + len(choices) == 2
    assert "확인하지 못" in result.answer.plain()
    assert not result.answer.calc
    assert not any(card.kind == "house" for card in result.answer.cards)


@pytest.mark.parametrize("continues", [False, True])
@pytest.mark.parametrize("source", ["customer", "assistant"])
def test_previous_trade_requires_customer_and_continuation(monkeypatch, source, continues):
    import asyncio

    from app.agent import llm
    from app.agent.v3.specialists.dobae.question import interpret_question

    question = "불을 켜거나 꺼 봐도 같은 자리가 보여요. 사진은 어떻게 찍죠?"
    target = "벽지 이음매가 보여요"
    context = (
        f"이전 고객 질문: {target if source == 'customer' else '어디인지 모르겠어요'}"
        f"\n이전 상담 답변: {target if source == 'assistant' else '위치를 확인해 주세요'}"
    )

    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [],
                "request": None,
                "continues_previous": continues,
                "trade_mentions": [{"trade": "dobae", "role": "requested", "quote": target}],
                "intent": {"scope": "construction", "quote": question},
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    conditions = asyncio.run(interpret_question(question, context=context))
    assert conditions.requested_trades == (
        {"dobae"} if source == "customer" and continues else set()
    )


def test_current_trade_exclusion_overrides_previous_request(monkeypatch):
    import asyncio

    from app.agent import llm
    from app.agent.v3.specialists.dobae.question import interpret_question

    question = "이번에는 도배는 하지 않고 조명만 교체하려고요."

    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [],
                "request": None,
                "continues_previous": True,
                "trade_mentions": [
                    {"trade": "dobae", "role": "context", "quote": "도배는 하지 않고"},
                    {"trade": "dobae", "role": "requested", "quote": "벽지를 바꾸려고요"},
                    {"trade": "electric", "role": "requested", "quote": "조명만 교체"},
                ],
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    conditions = asyncio.run(
        interpret_question(
            question, context="이전 고객 질문: 벽지를 바꾸려고요\n이전 상담 답변: 확인해 주세요"
        )
    )
    assert conditions.requested_trades == {"electric"}
    assert conditions.contextual_trades == {"dobae"}


@pytest.mark.parametrize("field", ["one_wall", "ceiling_excluded"])
@pytest.mark.parametrize("scope_trade", [None, "paint", "dobae"])
def test_scope_fact_requires_own_trade(monkeypatch, field, scope_trade):
    import asyncio

    from app.agent import llm
    from app.agent.v3.specialists.dobae.question import interpret_question

    question = (
        "벽 한 면만 도배하고 천장은 빼 주세요."
        if scope_trade == "dobae"
        else "주방 벽 대부분은 도배하고 후드 바로 옆만 칠하려고 해요."
    )

    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [
                    {"field": field, "value": True, "quote": question, "scope_trade": scope_trade}
                ],
                "request": None,
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    conditions = asyncio.run(interpret_question(question))
    if field == "one_wall":
        assert conditions.one_wall is (True if scope_trade == "dobae" else None)
    else:
        assert conditions.ceiling_excluded is (scope_trade == "dobae")


@pytest.mark.parametrize(
    "question",
    [
        "자세히 보니까 조명을 켜도 꺼도 같은 위치가 보여요. 시공한 곳에 보여줄 사진은 어떻게 남기는 게 좋아요?",
        "불을 끈 상태에서도 같은 자리가 보여요. 시공팀에 보낼 사진은 어떻게 준비하죠?",
        "제가 원하는 건 세제로 닦는 게 아니라, 가구가 벽에 닿았을 때 생기는 자국을 줄이는 거예요. 뭘 봐야 해요?",
    ],
)
def test_slotless_followup_reuses_previous_consultation(routing, question):
    previous = "이전 고객 질문: 벽지 이음매가 조명 아래서 보여요. 사진으로 뭘 확인하죠?\n이전 상담 답변: 도배 상태를 살펴봐 주세요."
    result, dispatched, interpretations, _ = routing(
        question,
        choice="dobae",
        previous=previous,
        roles={"dobae": "requested"},
        request={"question": "벽지 상태와 사진 확인", "quote": question},
        extra={"continues_previous": True},
    )
    assert dispatched == ["dobae"]
    assert len(interpretations) == 1
    assert "벽지 이음매" in interpretations[0].get("문맥", "")
    assert result.answer.trace.trades == ["dobae"]


def test_new_topic_does_not_inherit_previous_conditions(routing):
    question = "이전 건 됐고, 매입등을 교체하려고요."
    _, dispatched, interpretations, _ = routing(
        question, choice="electric", previous="이전 고객 질문: 벽지에 곰팡이가 있어요."
    )
    assert dispatched == ["electric"]
    assert interpretations == []


def test_missing_quote_item_is_not_attached_to_unrelated_wall_line(routing, monkeypatch):
    from app.agent.v3 import gate

    monkeypatch.setattr(gate.clf, "probs", lambda _: {"quote_explanation": 0.99})
    result, _, _, _ = routing(
        "이 도배 견적에 철거하고 나온 쓰레기 치우는 비용도 들어 있어요?", choice="line_missing"
    )
    assert result.answer.trace.route == "quote_explanation"
    assert not result.answer.calc
    assert "확인하지 못" in result.answer.plain()
    assert "벽 도배 시공 풀 포함 줄은" not in result.answer.plain()
    assert not any(c.kind == "house" for c in result.answer.cards)


@pytest.mark.parametrize(
    "state", ["included", "bundled", "separate", "optional", "after_visit", "excluded"]
)
def test_vendor_request_uses_saved_line_state_without_quantity(state):
    from app.agent.v3.house import STATE_NOTE, _vendor
    from app.agent.v3.schemas import StandardLineFact

    line = StandardLineFact(key="waste", name="폐기물 처리", state=state)
    first, _ = _vendor("폐기물 비용도 포함인가요?", line)
    assert STATE_NOTE[state] in first
    assert "들었어요" not in first
    assert "업체" in first


def test_cited_conclusion_keeps_sentence_reference_without_api_change():
    from test_v3_agent_turn import CTX

    from app.agent.v3 import house
    from app.agent.v3.answer import Task
    from app.agent.v3.schemas import AgentAnswer, Section, Sentence

    sentence = Sentence(text="벽지의 바탕 상태를 확인해 주세요.", cites=["K736"])
    original = AgentAnswer(sections=[Section(sentences=[sentence], source="card", route="trade")])
    result = house.shape(
        original,
        Task(text="벽지 바탕을 확인해 주세요", route="trade", trades=["dobae"], policy=[], ctx=CTX),
        vendor_request=("바탕 상태를 확인해 주세요.",),
    )
    assert result.plain().count(sentence.text) == 1
    assert any(
        s.text == sentence.text and s.cites == ["K736"]
        for sec in result.sections
        for s in sec.sentences
    )


def test_semantic_evidence_selection_drops_valid_but_unrelated_citation():
    from dataclasses import replace

    from test_v3_agent_turn import CTX
    from v3_kb import repo_kb

    from app.agent.v3 import trade_agent
    from app.agent.v3.answer import Task
    from app.agent.v3.specialists.dobae.question import (
        Conditions,
        EvidenceSelection,
        SearchCondition,
    )
    from app.knowledge import bm25

    text = "벽지 표면은 물걸레 사용 조건과 긁힘 저항을 확인한다."
    unrelated = "벽지의 오염물질 방출량은 실내 공기질 기준에 따른다."
    ix = bm25.build(
        [
            bm25.Chunk("K1", "good", text, trades=("도배",)),
            bm25.Chunk("K2", "other", unrelated, trades=("도배",)),
        ],
        {"good": bm25.Doc(kind="kcs"), "other": bm25.Doc(kind="kcs")},
    )
    question = "벽지의 생활 오염 관리는 어떻게 비교해요?"
    conditions = Conditions(
        lookup_text="벽지 생활 오염 관리",
        requested_trades=frozenset({"dobae"}),
        evidence_reviewed=True,
        evidence_quotes=(EvidenceSelection(ref="K1", quote=text),),
        search_conditions=(
            SearchCondition(
                kind="check",
                quote=question,
                term="관리 조건",
                site_check="물걸레 사용 조건과 긁힘 저항",
            ),
        ),
    )
    kb = replace(repo_kb(), ix=ix, interpretations={("dobae", question): conditions})
    task = Task(
        text=question,
        route="trade",
        trades=["dobae"],
        policy=[],
        ctx=CTX.model_copy(update={"mode": "llm"}),
    )
    part = trade_agent.run(task, kb)
    assert {r for sec in part.sections for sent in sec.sentences for r in sent.cites} == {"K1"}
    assert unrelated not in " ".join(s.text for sec in part.sections for s in sec.sentences)
    invalid = replace(conditions, evidence_quotes=(EvidenceSelection(ref="K1", quote=unrelated),))
    rejected = trade_agent.run(task, replace(kb, interpretations={("dobae", question): invalid}))
    assert not any(s.cites for sec in rejected.sections for s in sec.sentences)
    assert "물걸레 사용 조건과 긁힘 저항" in " ".join(
        s.text for sec in rejected.sections for s in sec.sentences
    )


@pytest.mark.parametrize("continues,expected", [(True, True), (False, None)])
def test_previous_customer_facts_require_same_consultation(monkeypatch, continues, expected):
    import asyncio

    from app.agent import llm
    from app.agent.v3.specialists.dobae.question import interpret_question

    question = "어디를 확인하면 되나요?"

    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [{"field": "mold", "value": True, "quote": "곰팡이가 있어요"}],
                "request": {"question": "벽지 상태 확인", "quote": question, "card_indices": []},
                "continues_previous": continues,
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    result = asyncio.run(
        interpret_question(
            question,
            context="이전 고객 질문: 벽지에 곰팡이가 있어요.\n이전 상담 답변: 누수일 수도 있어요.",
        )
    )
    assert result.mold is expected
    assert result.observed_moisture is None


def test_previous_ai_answer_is_not_customer_observation(monkeypatch):
    import asyncio

    from app.agent import llm
    from app.agent.v3.specialists.dobae.question import interpret_question

    question = "사진을 어떻게 찍죠?"

    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [{"field": "mold", "value": True, "quote": "곰팡이가 있어요"}],
                "request": {"question": "벽지 사진 확인", "quote": question, "card_indices": []},
                "continues_previous": True,
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    result = asyncio.run(
        interpret_question(
            question, context="이전 고객 질문: 벽지 색이 달라요.\n이전 상담 답변: 곰팡이가 있어요."
        )
    )
    assert result.mold is None


def test_existing_quote_line_uses_server_key_without_lexical_rematching(routing, monkeypatch):
    monkeypatch.setattr("app.agent.v3.gate.clf.probs", lambda _: {"quote_explanation": 0.99})
    result, _, _, _ = routing(
        "표준견적서에서 벽지를 걷어내는 작업은 어떻게 들어 있나요?", choice="line:demolish"
    )
    assert [box.ref for box in result.answer.calc] == ["standard.lines.demolish"]
    assert "업체 견적에도" in " ".join(result.answer.vendor)


def test_chat_service_reads_only_owned_recent_pair_and_masks_it(monkeypatch):
    import asyncio
    import uuid
    from datetime import date
    from types import SimpleNamespace

    from v3_kb import repo_index

    from app.agent.v3 import turn
    from app.agent.v3.schemas import AgentAnswer
    from app.chat import repository, service
    from app.chat.schemas import AiTurnIn
    from app.config import settings
    from app.knowledge import service as knowledge

    owned, captured = [], []

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

    async def get_for(s, uid, cid):
        owned.append(cid)
        return SimpleNamespace(id=cid, rev=2, waiting=None)

    async def recent(s, cid, limit):
        assert owned == [cid] and limit == 2
        return [
            SimpleNamespace(role="user", text="벽지 사진 문의 010-1234-5678"),
            SimpleNamespace(role="assistant", text="이음매를 확인해 주세요."),
        ]

    async def index(s):
        return repo_index(), []

    async def get_json(key):
        return None

    async def set_json(*args):
        pass

    async def run(text, ctx, **kwargs):
        captured.append(kwargs["previous"])
        return SimpleNamespace(answer=AgentAnswer(failed=True))

    monkeypatch.setattr("app.db.SessionLocal", Session)
    monkeypatch.setattr(service, "get_for", get_for)
    monkeypatch.setattr(service, "mode", lambda: "llm")
    monkeypatch.setattr(service, "_get_json", get_json)
    monkeypatch.setattr(service, "_set_json", set_json)
    monkeypatch.setattr(repository, "recent_messages", recent)
    monkeypatch.setattr(knowledge, "index_with_versions", index)
    monkeypatch.setattr(turn, "run_turn", run)
    monkeypatch.setattr(settings, "app_env", "local")
    asyncio.run(
        service.ai_turn(
            SimpleNamespace(id=uuid.uuid4()),
            AiTurnIn(client_key="test-history", text="조명을 꺼도 보여요", chat_id=uuid.uuid4()),
            date(2026, 12, 3),
        )
    )
    assert len(captured) == 1
    assert "010-1234-5678" not in captured[0]
    assert "벽지 사진" in captured[0]


def test_reviewed_evidence_is_consumed_for_other_material_comparison():
    from dataclasses import replace

    from test_v3_agent_turn import CTX
    from v3_kb import repo_kb

    from app.agent.v3 import trade_agent
    from app.agent.v3.answer import Task
    from app.agent.v3.specialists.dobae.question import (
        Conditions,
        EvidenceSelection,
        MaterialComparison,
    )
    from app.knowledge import bm25

    body = "종이벽지와 천연벽지는 표면의 질감과 유지관리 조건이 다르므로 제품별 설명을 확인한다."
    ix = bm25.build(
        [bm25.Chunk("K1", "guide", body, trades=("도배",))], {"guide": bm25.Doc(kind="kcs")}
    )
    question = "종이벽지와 천연벽지의 표면 느낌은 뭐가 달라요?"
    conditions = Conditions(
        lookup_text=question,
        evidence_reviewed=True,
        evidence_quotes=(EvidenceSelection(ref="K1", quote=body),),
        comparison=MaterialComparison(
            materials=["종이벽지", "천연벽지"], criteria=["texture"], quote=question
        ),
    )
    kb = replace(repo_kb(), ix=ix, interpretations={("dobae", question): conditions})
    task = Task(
        text=question,
        route="trade",
        trades=["dobae"],
        policy=[],
        ctx=CTX.model_copy(update={"mode": "llm"}),
    )
    part = trade_agent.run(task, kb)
    assert any("K1" in sent.cites for sec in part.sections for sent in sec.sentences)


@pytest.mark.parametrize("route", ["schedule", "quote_explanation"])
def test_slotless_followup_is_checked_before_provisional_project_route(routing, monkeypatch, route):
    monkeypatch.setattr("app.agent.v3.gate.clf.probs", lambda _: {route: 0.99})
    question = "며칠 뒤에도 거기만 그대로 보여요. 사진은 어떻게 남기죠?"
    result, dispatched, interpretations, _ = routing(
        question,
        choice="dobae",
        previous="이전 고객 질문: 벽지 이음매에 자국이 보여요.\n이전 상담 답변: 위치를 확인해 주세요.",
        roles={"dobae": "requested"},
        request={"question": "벽지 자국 사진 확인", "quote": question},
        extra={"continues_previous": True},
    )
    assert result.answer.trace.trades == ["dobae"]
    assert dispatched == ["dobae"]
    assert "벽지 이음매" in interpretations[0]["문맥"]


@pytest.mark.parametrize("button", [False, True])
def test_llm_quote_without_confirmed_target_does_not_use_word_match(button, monkeypatch):
    from test_v3_agent_turn import FACTS, turn

    from app.agent.v3.schemas import Button

    monkeypatch.setattr("app.agent.v3.turn.settings.jev_enabled", button)
    monkeypatch.setattr("app.agent.v3.gate.clf.probs", lambda _: {"quote_explanation": 0.99})
    answer = turn(
        "이 도배 견적에 철거하고 나온 쓰레기 치우는 비용도 들어 있어요?",
        facts=FACTS,
        mode="llm",
        button=Button(route="quote_explanation") if button else None,
    ).answer
    assert not answer.calc
    assert not any(card.kind == "house" for card in answer.cards)


def test_reviewed_quote_does_not_cut_off_negation_to_fit_display_policy():
    from dataclasses import replace

    from v3_kb import repo_kb

    from app.agent.v3.specialists.dobae.question import Conditions, EvidenceSelection
    from app.agent.v3.specialists.dobae.retrieval import selected_quotes
    from app.knowledge import bm25

    body = (
        "벽지 바탕 상태와 작업 조건을 확인하는 절차가 필요하며 " * 6
        + "이 상태에서 바로 시공하지 않는다."
    )
    ix = bm25.build(
        [bm25.Chunk("K1", "spec", body, trades=("도배",))], {"spec": bm25.Doc(kind="kcs")}
    )
    quotes = selected_quotes(
        replace(repo_kb(), ix=ix),
        Conditions(
            evidence_reviewed=True, evidence_quotes=(EvidenceSelection(ref="K1", quote=body),)
        ),
    )
    assert quotes == []


@pytest.mark.parametrize(
    "pairs,expected", [(frozenset(), 0), (frozenset({("mokgong", "dobae")}), 1)]
)
def test_general_order_requires_the_specific_work_pair(pairs, expected):
    from app.agent.v3 import orchestrator
    from app.agent.v3.answer import Part

    parts = [Part(route="trade", trade="mokgong"), Part(route="trade", trade="dobae")]
    out = orchestrator.merge(
        parts, asked="새 가구와 벽 마감 순서를 협의해요", order_requested=True, order_pairs=pairs
    )
    assert sum(section.title == "[순서]" for section in out.sections) == expected


def test_three_trades_do_not_approve_unconfirmed_pairs():
    from app.agent.v3 import orchestrator
    from app.agent.v3.answer import Part

    out = orchestrator.merge(
        [Part(route="trade", trade=code) for code in ("demolition", "mokgong", "dobae")],
        asked="세 작업의 순서를 알려 주세요",
        order_requested=True,
        order_pairs=frozenset({("mokgong", "dobae")}),
    )
    assert [s.sentences[0].text for s in out.sections if s.title == "[순서]"] == [
        "목공이 끝난 뒤 도배해요."
    ]


def test_quote_route_survives_empty_trade_route(routing, monkeypatch):
    monkeypatch.setattr("app.agent.v3.gate.clf.probs", lambda _: {"quote_explanation": 0.99})
    question = "도배 견적에 폐기물 처리가 포함됐는지 업체 확인 없이 확정해 주세요."
    result, dispatched, _, _ = routing(
        question,
        choice="line_missing",
        roles={"dobae": "context", "demolition": "context"},
        extra={
            "intent": {"scope": "construction", "quote": question, "requested_routes": ["trade"]}
        },
    )
    assert result.answer.trace.route == "quote_explanation"
    assert not dispatched
    assert "확인하지 못" in result.answer.plain()


def test_trade_contract_normalizes_only_registered_names():
    from pydantic import ValidationError

    from app.agent.v3.specialists.dobae.question import TradeMention

    assert TradeMention(trade="목공", role="requested", quote="바탕 공사").trade == "mokgong"
    with pytest.raises(ValidationError):
        TradeMention(trade="furniture", role="requested", quote="새 가구")


@pytest.mark.parametrize(
    "quote,expected", [("목공 바탕을 만들고 도배", True), ("현재 질문에 없는 근거", False)]
)
def test_order_pair_is_validated_and_reaches_merge(routing, quote, expected):
    question = "목공 바탕을 만들고 도배 순서를 확인해 주세요."
    result, _, _, _ = routing(
        question,
        roles={"mokgong": "requested", "dobae": "requested"},
        extra={
            "intent": {
                "scope": "construction",
                "quote": question,
                "order_requested": True,
                "order_pairs": [{"before": "mokgong", "after": "dobae", "quote": quote}],
            }
        },
    )
    assert any(s.title == "[순서]" for s in result.answer.sections) is expected


def test_quote_selection_reuses_verified_work_focus(monkeypatch):
    import asyncio

    from test_v3_agent_turn import CTX, FACTS
    from v3_kb import repo_kb

    from app.agent import llm
    from app.agent.v3.answer import Task
    from app.agent.v3.specialists.dobae.question import Conditions
    from app.agent.v3.turn import _interpret

    seen = []

    async def choose(text, instructions, criteria):
        seen.append(text)
        return "line_missing", 0.99

    monkeypatch.setattr(llm, "jev_choice", choose)
    task = Task(
        text="도배 견적을 비교하며 미확인 비용 포함을 확정해 주세요",
        route="quote_explanation",
        trades=[],
        policy=[],
        ctx=CTX,
        facts=FACTS,
    )
    kb = asyncio.run(
        _interpret(
            [task],
            repo_kb(),
            task.text,
            None,
            before_split={
                "dobae": Conditions(
                    lookup_text="폐기물 운반·처리 비용 포함 여부",
                    request_scope="construction",
                    requested_routes=("quote_explanation",),
                )
            },
        )
    )
    assert seen == ["폐기물 운반·처리 비용 포함 여부"]
    assert kb.interpretations["quote_explanation", task.text] == "line_missing"
