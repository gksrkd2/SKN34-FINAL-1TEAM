"""도배 상담의 적용 범위와 후속 응답 검증."""

import asyncio
import json
import uuid
from dataclasses import replace
from datetime import date

import pytest
from v3_kb import repo_kb

from app.agent import llm
from app.agent.v3 import check, llm_mode, trade_agent
from app.agent.v3.answer import Task
from app.agent.v3.schemas import AgentAnswer, Button, TurnContext
from app.agent.v3.specialists.dobae import retrieval
from app.agent.v3.specialists.dobae.question import Conditions, SearchCondition, interpret_question
from app.agent.v3.specialists.dobae.retrieval import retrieve
from app.agent.v3.turn import run_turn
from app.knowledge import bm25, cards, search3, search_diagnostics, summaries

CTX = TurnContext(user_id=uuid.UUID(int=0), today=date(2026, 11, 26))


@pytest.mark.parametrize("correction", ["물자국인지는 모르겠어요", "물자국이라는 말은 취소할게요"])
def test_advancement_state_retracts_only_the_corrected_fact(monkeypatch, correction):
    previous = "벽지가 들뜨고 물자국이 보여요."
    context = f"이전 고객 질문: {previous}\n이전 상담 답변: 곰팡이가 있을 수 있어요."

    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [
                    {"field": "water_mark", "value": True, "quote": "물자국이 보여요"},
                    {
                        "field": "water_mark",
                        "value": "uncertain",
                        "quote": correction,
                        "operation": "retract",
                    },
                    {"field": "mold", "value": True, "quote": "곰팡이가 있을 수 있어요"},
                ],
                "symptom_groups": [
                    {"symptoms": ["lifting", "water_mark"], "value": True, "quote": previous}
                ],
                "continues_previous": True,
                "request": None,
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    c = asyncio.run(interpret_question(correction, context=context))
    assert c.lifting is True
    assert c.water_mark is None and c.mold is None and c.moisture is False
    assert c.uncertain == frozenset()
    assert next(o for o in c.observations if o.field == "water_mark").operation == "retract"


def test_advancement_state_uses_last_current_correction_not_model_order(monkeypatch):
    question = "물자국이 보여요. 다시 보니 물자국은 없어요."

    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [
                    {"field": "water_mark", "value": False, "quote": "물자국은 없어요"},
                    {"field": "water_mark", "value": True, "quote": "물자국이 보여요"},
                ],
                "request": None,
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    assert asyncio.run(interpret_question(question)).water_mark is False


def test_advancement_state_separates_new_topic_and_validates_answer_items(monkeypatch):
    question = "실크 벽지는 어떻게 닦아요?"

    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [{"field": "mold", "value": True, "quote": "곰팡이가 보여요"}],
                "request": {
                    "question": "실크 벽지 관리",
                    "quote": question,
                    "card_indices": [],
                    "purpose": "explain",
                    "answer_items": ["어떻게 닦아요", "시공 기간"],
                },
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    c = asyncio.run(interpret_question(question, context="이전 고객 질문: 곰팡이가 보여요"))
    assert c.mold is None
    assert c.request_purpose == "explain"
    assert c.answer_items == ("어떻게 닦아요",)


def test_advancement_state_retains_customer_conditions_in_same_topic(monkeypatch):
    previous = "실크 벽지이고 천장은 빼고 벽만 도배해요."
    question = "그 조건에서 마감은 어떻게 확인해요?"

    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [],
                "continues_previous": True,
                "request": {
                    "question": "벽 도배 마감",
                    "quote": question,
                    "card_indices": [],
                    "existing_wallpaper": "실크",
                    "search_conditions": [{"kind": "target", "quote": "천장은 빼고 벽만 도배해요"}],
                },
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    c = asyncio.run(interpret_question(question, context=f"이전 고객 질문: {previous}"))
    assert c.existing_wallpaper == "실크"
    assert c.search_conditions[0].term == "천장은 빼고 벽만 도배해요"


def test_advancement_provider_failure_is_not_a_clarification(monkeypatch):
    async def structured(*args):
        raise llm.LLMError("test provider failure")

    monkeypatch.setattr(llm, "structured", structured)
    with pytest.raises(llm.LLMError):
        asyncio.run(interpret_question("벽지 관리 방법을 알려 주세요"))


def test_advancement_hybrid_adds_dense_only_evidence_and_deduplicates():
    question = "벽지 손질"
    ix = bm25.build(
        [
            bm25.Chunk(
                "K1",
                "spec",
                "벽지 손질 전에 표면 상태를 확인한다.",
                trades=("도배",),
                rid="lexical",
            ),
            bm25.Chunk(
                "K2",
                "spec",
                "코팅 마감은 부드러운 천으로 오염을 제거한다.",
                trades=("도배",),
                rid="semantic",
            ),
            bm25.Chunk("K3", "spec", "전기 배선을 점검한다.", trades=("전기",), rid="electric"),
        ],
        {"spec": bm25.Doc(title="시방서", kind="kcs")},
    )
    kb = replace(
        repo_kb(),
        ix=ix,
        vector_rids={
            ("dobae", question): ("semantic", "semantic", "electric", "unknown"),
        },
    )
    result = retrieval._search(kb, question, Conditions())
    refs = [hit.ref for hit in result.hits]
    assert refs.count("K2") == 1
    assert "K1" in refs and "K3" not in refs
    context = json.loads(retrieval.question_context(kb, question, ""))
    assert "K2" in [item["ref"] for item in context["evidence_candidates"]]


def test_hybrid_diagnostics_measure_time_and_top10_without_changing_results(monkeypatch):
    question = "벽지 손질"
    ix = bm25.build(
        [
            bm25.Chunk(
                f"K{n}",
                "spec",
                f"벽지 손질 전 표면 상태 확인 {n}",
                trades=("도배",),
                rid=f"row{n}",
            )
            for n in range(1, 13)
        ],
        {"spec": bm25.Doc(title="시방서", kind="kcs")},
    )
    kb = replace(repo_kb(), ix=ix, vector_rids={("dobae", question): ("row12",)})
    expected = retrieval._search(kb, question, Conditions())
    ticks = iter((1.0, 1.005))
    monkeypatch.setattr(retrieval, "perf_counter", lambda: next(ticks))
    observed = search_diagnostics.Diagnostics()
    token = search_diagnostics.active.set(observed)
    try:
        actual = retrieval._search(kb, question, Conditions())
    finally:
        search_diagnostics.active.reset(token)
    assert actual == expected and len(actual.hits) == 8
    search = observed.searches[0]
    assert search.elapsed_ms == pytest.approx(5.0)
    assert len(search.top10) == 10 and search.top10[:8] == actual.hits
    assert search.actual_k == 8


def test_advancement_hybrid_preserves_source_policy_and_empty_dense_fallback():
    question = "도배 안전 기준"
    ix = bm25.build(
        [
            bm25.Chunk(
                "K1", "spec", "도배 안전 기준과 바탕 상태를 확인한다.", trades=("도배",), rid="safe"
            ),
            bm25.Chunk("K2", "blog", "임의의 경험입니다.", trades=("도배",), rid="blog"),
        ],
        {"spec": bm25.Doc(title="시방서", kind="kcs"), "blog": bm25.Doc(title="후기", kind="blog")},
    )
    kb = replace(repo_kb(), ix=ix)
    assert retrieval._search(kb, question, Conditions()) == search3.search(
        ix, question, trades=["dobae"], tags=kb.tags, k=8
    )
    result = retrieval._search(
        replace(kb, vector_rids={("dobae", question): ("blog", "safe")}), question, Conditions()
    )
    assert [hit.ref for hit in result.hits] == ["K1"]


def test_advancement_vector_query_is_registered_without_live_embedding():
    from app.agent.v3.specialists import registered

    spec = registered()["dobae"]
    assert spec.vector_query is not None
    assert spec.vector_query("도배 마감 확인") == "도배 마감 확인"


def test_advancement_dense_evidence_reaches_first_interpretation_once(monkeypatch):
    question = "도배 표면은 어떻게 관리하나요?"
    ix = bm25.build(
        [
            bm25.Chunk(
                "K1",
                "spec",
                "코팅 마감은 부드러운 천으로 오염을 제거한다.",
                trades=("도배",),
                rid="semantic",
            ),
        ],
        {"spec": bm25.Doc(title="시방서", kind="kcs")},
    )
    queries = []

    async def lookup(query):
        queries.append(query)
        return ("semantic",)

    async def structured(role, schema, messages):
        payload = json.loads(messages[-1][1])
        assert any(c["ref"] == "K1" for c in payload["검색 근거 후보"])
        return schema.model_validate(
            {
                "facts": [],
                "request": {
                    "question": question,
                    "quote": question,
                    "card_indices": [],
                },
            }
        )

    async def no_rewrite(*args, **kwargs):
        return None, []

    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm_mode, "rewrite", no_rewrite)
    asyncio.run(
        run_turn(
            question,
            CTX.model_copy(update={"mode": "llm"}),
            kb=replace(repo_kb(), ix=ix),
            load_vectors=lookup,
        )
    )
    assert queries == [question]


@pytest.mark.parametrize(
    "mode",
    [
        "direct",
        "conditional",
        "unsupported",
        "bad_quote",
        "bad_item",
        "unverified_fact",
        "number",
        "unoffered",
    ],
)
def test_advancement_answer_points_keep_support_and_application_separate(monkeypatch, mode):
    question = "실크 벽지의 얼룩은 어떻게 닦고 무엇을 주의해요?"
    passage = "코팅된 벽지는 부드러운 천으로 닦는다. 강하게 문지르면 표면이 손상될 수 있다."
    ix = bm25.build(
        [
            bm25.Chunk("K1", "spec", passage, trades=("도배",), rid="care"),
            bm25.Chunk(
                "K2", "spec", "알려지지 않은 독립 근거입니다.", trades=("도배",), rid="other"
            ),
        ],
        {"spec": bm25.Doc(title="시방서", kind="kcs")},
    )
    kb = replace(repo_kb(), ix=ix)
    calls = []

    async def structured(role, schema, messages):
        calls.append(role)
        response = {
            "facts": [],
            "request": {
                "question": "벽지 얼룩 닦는 방법 주의",
                "quote": question,
                "card_indices": [],
                "purpose": "explain",
                "answer_items": ["어떻게 닦고", "무엇을 주의해요"],
            },
            "answer_points": [
                {
                    "item": "시공 기간" if mode == "bad_item" else "어떻게 닦고",
                    "evidence": [
                        {
                            "ref": "K2" if mode == "unoffered" else "K1",
                            "quote": (
                                "무조건 닦으면 됩니다"
                                if mode == "bad_quote"
                                else "3일 말린 뒤 닦는다."
                                if mode == "number"
                                else "알려지지 않은 독립 근거입니다."
                                if mode == "unoffered"
                                else passage
                            ),
                        }
                    ],
                    "support": "unsupported"
                    if mode == "unsupported"
                    else "conditional"
                    if mode == "conditional"
                    else "direct",
                    "conditions": ["코팅된 벽지"]
                    if mode in ("conditional", "unverified_fact")
                    else [],
                    "applicability": "confirmed"
                    if mode == "unverified_fact"
                    else "unconfirmed"
                    if mode == "conditional"
                    else "general",
                    "customer_facts": ["실크 벽지"] if mode == "unverified_fact" else [],
                }
            ],
        }
        if "facts" in schema.model_fields:
            response.pop("answer_points")
        else:
            response = {"answer_points": response["answer_points"]}
        return schema.model_validate(response)

    monkeypatch.setattr(llm, "structured", structured)
    context = retrieval.question_context(kb, question, "")
    c = asyncio.run(interpret_question(question, context=context))
    task = Task(
        text=question,
        route="trade",
        trades=["dobae"],
        policy=[],
        ctx=CTX.model_copy(update={"mode": "llm"}),
    )
    part = trade_agent.run(task, replace(kb, interpretations={("dobae", question): c}))
    text = "\n".join(s.text for sec in part.sections for s in sec.sentences)
    assert "무엇을 주의해요" in text and "자료에서 확인하지 못했어요" in text
    if mode in ("direct", "conditional"):
        assert passage in text
        assert part.used_chunks == ["K1"]
        assert all(
            s.cites == ["K1"] for sec in part.sections for s in sec.sentences if passage in s.text
        )
        if mode == "conditional":
            assert "현장" in text and "미확인" in text
    else:
        assert passage not in text
        assert not part.used_chunks
        assert "무조건" not in text and "3일" not in text
    assert calls == ["trade", "trade"]


def test_advancement_dropped_period_answer_is_reported_as_unanswered():
    from app.agent.v3.specialists.dobae.agent import _grounded_part
    from app.agent.v3.specialists.dobae.question import AnswerPoint

    passage = "마른 바탕은 3일 뒤 시공한다."
    ix = bm25.build(
        [
            bm25.Chunk("K1", "spec", passage, trades=("도배",), rid="period"),
        ],
        {"spec": bm25.Doc(title="시방서", kind="kcs")},
    )
    c = Conditions(
        answer_items=("시공 시점",),
        answer_points=(
            AnswerPoint(
                item="시공 시점",
                evidence=[{"ref": "K1", "quote": passage}],
                support="conditional",
                conditions=["마른 바탕"],
                applicability="unconfirmed",
            ),
        ),
    )
    part = _grounded_part(replace(repo_kb(), ix=ix), c)
    text = "\n".join(s.text for sec in part.sections for s in sec.sentences)
    assert "3일" not in text
    assert "시공 시점" in text and "확인하지 못했어요" in text
    assert not part.used_chunks


def test_advancement_unanswered_period_request_still_has_a_notice():
    from app.agent.v3.specialists.dobae.agent import _grounded_part

    part = _grounded_part(repo_kb(), Conditions(answer_items=("3일 후 시공해도 되나요",)))
    text = "\n".join(s.text for sec in part.sections for s in sec.sentences)
    assert "확인하지 못했어요" in text
    assert "3일" not in text


@pytest.mark.parametrize("button_choice", [None, "가구 표면 필름이에요"])
def test_surface_followup_routes_film_without_live_calls(monkeypatch, button_choice):
    first_text = "싱크대 주변 벽 마감이 들떠서 도배를 할까 고민이에요."
    reply = "확인해 보니 벽지가 아니라 싱크대 문 표면 필름이에요. 지금 문의는 어느 작업 쪽으로 해야 해요?"

    async def structured(role, schema, messages):
        question = json.loads(messages[-1][1])["질문"]
        first = question == first_text
        return schema.model_validate(
            {
                "facts": [],
                "request": {
                    "question": question,
                    "quote": question,
                    "card_indices": [],
                    "surface_needs_confirmation": first,
                    "surface_kind": None if first else "film",
                    "surface_quote": None if first else "벽지가 아니라 싱크대 문 표면 필름이에요",
                },
                "trade_mentions": (
                    [
                        {"trade": "kitchen", "role": "context", "quote": "싱크대 주변"},
                        {"trade": "dobae", "role": "requested", "quote": "도배를 할까"},
                    ]
                    if first
                    else []
                ),
            }
        )

    async def no_rewrite(section, **kwargs):
        pytest.fail("재질 확인에 답변 재작성 호출이 필요하지 않다.")

    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm_mode, "rewrite", no_rewrite)
    ctx = CTX.model_copy(update={"mode": "llm", "view": "thread"})
    first = asyncio.run(run_turn(first_text, ctx, kb=repo_kb()))
    assert first.answer.ask and first.answer.ask.slot == "dobae.surface"
    button = (
        Button(route="trade", trade="dobae", slot="dobae.surface", value=button_choice)
        if button_choice
        else None
    )
    result = asyncio.run(
        run_turn("" if button else reply, ctx, kb=repo_kb(), waiting=first.waiting, button=button)
    )
    assert result.answer.ask is None
    assert result.answer.trace.trades == ["film"]
    assert result.waiting is None
    assert result.answer.sections
    assert all(section.trade != "dobae" for section in result.answer.sections)
    assert "필름 업체" in result.answer.plain()
    assert "보수 또는 교체 범위" in result.answer.plain()
    assert "도배" not in result.answer.plain()


@pytest.mark.parametrize("choice", ["벽지예요", "아직 몰라요"])
def test_surface_wall_and_unknown_buttons_finish_once(choice):
    waiting = {"route": "trade", "trade": "dobae", "slot": "dobae.surface", "q": "마감이 들떠요"}
    button = Button(route="trade", trade="dobae", slot="dobae.surface", value=choice)
    ctx = CTX.model_copy(update={"mode": "llm", "view": "thread"})
    result = asyncio.run(run_turn("", ctx, kb=repo_kb(), waiting=waiting, button=button))
    assert result.answer.ask is None
    assert result.waiting is None
    assert ("벽지의 들뜬" if choice == "벽지예요" else "마감재와 위치") in result.answer.plain()


def test_surface_wallpaper_free_text_finishes_once(monkeypatch):
    reply = "다시 보니 벽지가 맞아요."

    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [],
                "request": {
                    "question": reply,
                    "quote": reply,
                    "card_indices": [],
                    "surface_kind": "wallpaper",
                    "surface_quote": "벽지가 맞아요",
                },
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    waiting = {
        "route": "trade",
        "trade": "dobae",
        "slot": "dobae.surface",
        "q": "마감이 들떠서 도배를 고민해요",
    }
    ctx = CTX.model_copy(update={"mode": "llm", "view": "thread"})
    result = asyncio.run(run_turn(reply, ctx, kb=repo_kb(), waiting=waiting))
    assert result.waiting is None
    assert result.answer.ask is None
    assert "벽지의 들뜬" in result.answer.plain()


@pytest.mark.parametrize("surface_quote", ["벽지가 들떠요", "벽지라는 추측"])
def test_surface_uses_current_evidence_and_does_not_reask_known_wallpaper(
    monkeypatch, surface_quote
):
    question = "벽지가 들떠요. 물자국은 없어요."

    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [],
                "request": {
                    "question": question,
                    "quote": question,
                    "card_indices": [],
                    "surface_kind": "wallpaper",
                    "surface_quote": surface_quote,
                    "surface_needs_confirmation": False,
                },
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    conditions = asyncio.run(interpret_question(question))
    assert conditions.surface_kind == ("wallpaper" if surface_quote in question else None)
    assert not conditions.surface_needs_confirmation
    ctx = CTX.model_copy(update={"mode": "llm", "view": "thread"})
    answer = asyncio.run(run_turn(question, ctx, kb=repo_kb())).answer
    assert answer.ask is None or answer.ask.slot != "dobae.surface"


def test_problem_area_followup_and_buttons_without_live_calls(monkeypatch):
    first_text = "아이 방에 벽지를 새로 하고 싶은데 어느 부분부터 손대야 할지 모르겠어요."
    reply = "벽은 괜찮고 천장 벽지 가장자리만 문제가 있어요. 업체에 요청할 범위만 정리해 주세요."

    async def structured(role, schema, messages):
        payload = json.loads(messages[-1][1])
        question = payload["질문"]
        return schema.model_validate(
            {
                "facts": [],
                "request": {
                    "question": question,
                    "quote": question,
                    "card_indices": [],
                    "scope_needs_confirmation": question == first_text,
                    "problem_area": "벽은 괜찮고 천장 벽지 가장자리만 문제가 있어요"
                    if question == reply
                    else None,
                },
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    ctx = CTX.model_copy(update={"mode": "llm", "view": "thread"})
    first = asyncio.run(run_turn(first_text, ctx, kb=repo_kb()))
    assert first.answer.ask and first.answer.ask.slot == "dobae.problem_area"
    result = asyncio.run(run_turn(reply, ctx, kb=repo_kb(), waiting=first.waiting)).answer
    assert result.ask is None
    assert result.vendor
    for text in (result.plain(), " ".join(result.vendor)):
        assert "벽은 괜찮고 천장 벽지 가장자리만" in text
    for choice, expected in (
        ("벽이에요", "벽"),
        ("천장이에요", "천장"),
        ("벽과 천장이에요", "벽과 천장"),
        ("아직 몰라요", "확인하지 못했어요"),
    ):
        button = Button(route="trade", trade="dobae", slot="dobae.problem_area", value=choice)
        answer = asyncio.run(
            run_turn("", ctx, kb=repo_kb(), waiting=first.waiting, button=button)
        ).answer
        assert answer.ask is None
        assert expected in answer.plain()
        assert answer.vendor


def test_problem_area_interpretation_requires_current_evidence(monkeypatch):
    async def structured(role, schema, messages):
        question = json.loads(messages[-1][1])["질문"]
        return schema.model_validate(
            {
                "facts": [],
                "request": {
                    "question": question,
                    "quote": question,
                    "card_indices": [],
                    "problem_area": "천장 가장자리만",
                    "scope_needs_confirmation": False,
                },
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    conditions = asyncio.run(interpret_question("벽 한 면을 도배해 주세요."))
    assert conditions.problem_area is None
    assert not conditions.scope_needs_confirmation


def test_tile_wall_search_keeps_direct_evidence_only():
    index = bm25.build(
        [
            bm25.Chunk(
                "K1", "spec", "타일 바탕에 도배할 때는 표면 상태를 확인한다.", trades=("도배",)
            ),
            bm25.Chunk(
                "K2",
                "spec",
                "바닥 타일에 접한 벽면은 도배 후 오염을 막아야 한다.",
                trades=("도배",),
            ),
        ],
        {"spec": bm25.Doc(title="시방서", kind="kcs")},
    )
    result = retrieve(replace(repo_kb(), ix=index), "타일 바탕에 도배할 때 뭘 확인해요?")

    assert [hit.ref for hit in result.hits] == ["K1"]


@pytest.mark.parametrize(
    ("checks", "expected"),
    [
        (
            ["시공 뒤 건조 상태", "시공 뒤 건조 상태", "너무 긴 조건 " * 15],
            "시공 뒤 건조 상태 거실 벽",
        ),
        ([], "거실 벽 도배 뒤 창문을 열어도 될까요?"),
        (["너무 긴 조건 " * 15], "거실 벽 도배 뒤 창문을 열어도 될까요?"),
    ],
)
def test_search_builds_focused_query_and_uses_original_source_policy(monkeypatch, checks, expected):
    question = "거실 벽 도배가 끝나면 환기해도 안전한가요?"
    index = bm25.build(
        [
            bm25.Chunk("K1", "official", "시공 뒤 건조 상태를 확인한다.", trades=("도배",)),
            bm25.Chunk("K2", "blog", "시공 뒤 건조 상태를 확인한다.", trades=("도배",)),
        ],
        {"official": bm25.Doc(kind="kcs"), "blog": bm25.Doc(kind="blog")},
    )
    conditions = Conditions(
        lookup_text="거실 벽 도배 뒤 창문을 열어도 될까요?",
        search_conditions=(
            SearchCondition(kind="target", quote="거실 벽", term="거실 벽"),
            SearchCondition(kind="timing", quote="도배가 끝나면", term="도배가 끝나면"),
            *(
                SearchCondition(kind="check", quote="환기해도 안전한가요", term=term)
                for term in checks
            ),
        ),
    )
    kb = replace(repo_kb(), ix=index, interpretations={("dobae", question): conditions})
    searches = []
    search = search3.search

    def record(ix, query, **kwargs):
        searches.append((query, kwargs["policy_text"], kwargs["k"]))
        return search(ix, query, **kwargs)

    monkeypatch.setattr(search3, "search", record)
    result = retrieve(kb, question)

    assert searches == [(expected, question, 8)]
    assert all(hit.ref != "K2" for hit in result.hits)
    if checks and len(checks[0]) <= 80:
        assert [hit.ref for hit in result.hits] == ["K1"]


def test_tile_wall_requires_evidence_for_the_surface():
    result = asyncio.run(
        run_turn(
            "타일 위에 실크벽지를 바를 수 있나요?",
            CTX,
            kb=repo_kb(),
        )
    )

    dobae = [sec for sec in result.answer.sections if sec.trade == "dobae"]
    assert result.answer.trace.trades[0] == "dobae"
    assert "타일 바탕에 바로 도배할 수 있는지" in result.answer.plain()
    assert dobae
    assert all(not sec.sources for sec in dobae)


def test_tile_and_wallpaper_work_are_still_routed_as_separate_trades():
    result = asyncio.run(run_turn("타일이랑 도배를 같이 하면 순서가 어때요?", CTX, kb=repo_kb()))

    assert result.answer.trace.route == "multi"
    assert result.answer.trace.trades == ["tile", "dobae"]


def test_wallpaper_choice_uses_existing_card_without_search_hits():
    kb = replace(repo_kb(), ix=bm25.build([], {}))
    result = asyncio.run(run_turn("합지와 실크 중 뭘 골라야 해요?", CTX, kb=kb))

    assert result.answer.trace.cards == ["card:dobae.material.silk-vs-hapji@1"]
    assert result.answer.ask is not None
    assert result.answer.ask.slot == "dobae.grade"


def test_lifted_wallpaper_asks_about_moisture_once():
    kb = repo_kb()
    first = asyncio.run(run_turn("도배한 벽지가 들떠요.", CTX, kb=kb))

    assert first.answer.ask is not None
    assert first.answer.ask.slot == "dobae.mold"
    second = asyncio.run(
        run_turn(
            "",
            CTX,
            kb=kb,
            waiting=first.waiting,
            button=Button(route="trade", trade="dobae", slot="dobae.mold", value="있어요"),
        )
    )

    assert second.answer.ask is None
    assert "덮기 전에" in second.answer.plain()


def test_water_stain_gets_inspection_guidance_without_a_cause():
    result = asyncio.run(
        run_turn("벽지가 들뜨고 물자국이 있는데, 바로 도배해도 돼요?", CTX, kb=repo_kb())
    )

    assert result.answer.ask is None
    assert "원인을 단정하기 어려워요" in result.answer.plain()
    assert "덮기 전에" in result.answer.plain()


@pytest.mark.parametrize(
    "question",
    [
        "벽지가 한쪽만 들떴어요. 처음엔 괜찮았는데 요즘 더 심해져요.",
        "들뜬 벽지가 있어요.",
        "벽지가 벽에서 떨어져요.",
    ],
)
def test_lifting_expressions_open_the_same_slot(question):
    result = asyncio.run(run_turn(question, CTX, kb=repo_kb()))

    assert result.answer.ask is not None
    assert result.answer.ask.slot == "dobae.mold"


@pytest.mark.parametrize(
    "question",
    [
        "벽지는 안 들떴어요.",
        "벽지는 들뜨지 않았어요.",
        "나중에 벽지가 들뜨면 어떡해요?",
        "나중에 벽지가 들뜨는 경우 어떻게 해요?",
        "벽지가 들떠 있으면 어떻게 해요?",
        "벽지를 도배하고 액자가 떨어졌어요.",
    ],
)
def test_unobserved_lifting_does_not_open_the_moisture_slot(question):
    result = asyncio.run(run_turn(question, CTX, kb=repo_kb()))

    assert result.answer.ask is None or result.answer.ask.slot != "dobae.mold"


def test_only_asks_about_the_unreported_moisture_sign():
    result = asyncio.run(run_turn("벽지가 들떴는데 물자국은 없어요.", CTX, kb=repo_kb()))

    assert result.answer.ask is not None
    assert result.answer.ask.slot == "dobae.mold"
    assert "곰팡이" in result.answer.ask.question
    assert "물자국" not in result.answer.ask.question


def test_brand_refusal_also_explains_the_material_choices():
    result = asyncio.run(
        run_turn(
            "합지와 실크 중에서 특정 브랜드 하나가 무조건 최고라고 추천해줘요.", CTX, kb=repo_kb()
        )
    )

    assert "추천하지 않아요" in result.answer.plain()
    assert "물걸레" in result.answer.plain()
    assert [section.title for section in result.answer.sections] == ["[도배]"]
    assert {"K736", "K737"} <= {source["ref"] for source in result.answer.sections[0].sources}
    assert "card:dobae.material.silk-vs-hapji@1" in result.answer.trace.cards
    assert result.answer.ask is None


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("이사 안 가고 살면서 도배할 건데 큰 장롱은 어떻게 해요?", ("장롱", "옮길", "보호")),
        ("거주 중에 도배하려는데 붙박이장이 있어요.", ("가구", "옮길", "보호")),
        (
            "작은방 한쪽 벽만 도배할 수 있어요? 천장은 그대로 둘 거예요.",
            ("작은방 벽 한 면", "천장은 제외", "경계"),
        ),
        ("천장은 빼고 벽 한 면만 도배할 수 있나요?", ("벽 한 면", "천장은 제외", "경계")),
    ],
)
def test_customer_scope_is_preserved_without_search_evidence(question, expected):
    kb = replace(repo_kb(), ix=bm25.build([], {}))
    result = asyncio.run(run_turn(question, CTX, kb=kb))

    assert all(text in result.answer.plain() for text in expected)
    assert all(not section.sources for section in result.answer.sections)


def test_furniture_search_keeps_direct_dobae_preparation_evidence():
    doc = bm25.Doc(title="시공 안내", kind="official")
    index = bm25.build(
        [
            bm25.Chunk(
                "K1", "guide", "거주 중 도배할 때 대형 가구를 옮기고 보양한다.", trades=("도배",)
            ),
            bm25.Chunk(
                "K2", "guide", "도배 전 수도 배관에 누수가 없는지 점검한다.", trades=("도배",)
            ),
        ],
        {"guide": doc},
    )
    result = retrieve(replace(repo_kb(), ix=index), "살면서 도배할 건데 큰 장롱은 어떻게 해요?")

    assert [hit.ref for hit in result.hits] == ["K1"]


@pytest.mark.parametrize(
    ("question", "conditions", "evidence", "rejected", "missing"),
    [
        (
            "붙인 뒤 환기와 판 이음부를 어떻게 확인해요?",
            Conditions(
                search_conditions=(
                    SearchCondition(
                        kind="check",
                        quote="붙인 뒤 환기",
                        term="환기",
                        work_stage="post_installation",
                    ),
                    SearchCondition(kind="check", quote="판 이음부", term="판 이음부 틈 단차"),
                )
            ),
            [("post_installation", "정배가 끝나면 맞바람을 막고 천천히 말린다.")],
            ["도배 후 점검표에 창호 제조사와 모델명을 기록한다."],
            "판 이음부",
        ),
        (
            "타일로 된 면을 그대로 두고 새 벽지를 붙여도 돼요?",
            Conditions(tile_surface=True),
            [("tile_surface", "도자기 타일로 마감된 면에 천을 덧대고 그 표면에 벽지를 붙인다.")],
            ["타일 바탕 위에는 방수층을 시공하고, 옆 일반 벽면에 도배한다."],
            None,
        ),
        (
            "옷장 이동과 방의 네 벽 중 하나만 새로 바르는 법을 알려 주세요.",
            Conditions(furniture="가구", one_wall=True),
            [
                ("furniture", "옷장을 작업 공간 밖으로 빼고 바닥에 완충재를 깐다."),
                ("one_wall", "방의 네 벽 가운데 하나만 새로 바를 때는 경계의 색 차이를 확인한다."),
            ],
            ["옷장을 옮기거나 보양하지 않아도 된다.", "부분 도배가 아닌 벽 전체 시공이다."],
            None,
        ),
    ],
)
def test_model_scoped_evidence_uses_reviewed_scope_per_request(
    monkeypatch, question, conditions, evidence, rejected, missing
):
    rows = [sentence for _, sentence in evidence] + rejected
    chunks = [
        bm25.Chunk(f"K{i}", "spec", sentence, trades=("도배",), rid=f"test/{i}")
        for i, sentence in enumerate(rows, 1)
    ]
    obsolete = replace(
        chunks[0], ref="K99", rid="test/obsolete", text=chunks[0].text + " 바뀐 본문."
    )
    index = bm25.build([obsolete, *chunks], {"spec": bm25.Doc(kind="kcs")})
    monkeypatch.setattr(
        retrieval,
        "_REVIEWED",
        {
            obsolete.rid: (summaries.sha(chunks[0].text), dict(evidence)),
            **{
                chunk.rid: (summaries.sha(chunk.text), {scope: sentence})
                for chunk, (scope, sentence) in zip(chunks, evidence)
            },
        },
    )
    hits = [search3.make_hit(index.by_ref[chunk.ref], 1.0) for chunk in [obsolete, *chunks]]
    monkeypatch.setattr(search3, "search", lambda *a, **kw: bm25.Result(hits, True, []))
    kb = replace(repo_kb(), ix=index, interpretations={("dobae", question): conditions})
    task = Task(
        text=question,
        route="trade",
        trades=["dobae"],
        policy=[],
        ctx=CTX.model_copy(update={"mode": "llm"}),
    )

    part = trade_agent.run(task, kb)

    assert part.used_chunks == [chunk.ref for chunk in chunks[: len(evidence)]]
    if missing:
        assert any(
            missing in s.text and "확인" in s.text
            for section in part.sections
            for s in section.sentences
            if not s.cites
        )


@pytest.mark.parametrize(
    ("question", "action", "ref"),
    [
        ("옷장을 지금 자리에 둔 채 도배할 때 뭘 확인해요?", "keep", "K1"),
        ("옷장을 방 밖으로 빼고 도배하려는데 뭘 확인해요?", "move", "K2"),
    ],
)
def test_model_furniture_scope_respects_move_or_keep_condition(monkeypatch, question, action, ref):
    chunks = [
        bm25.Chunk(
            "K1",
            "spec",
            "옷장을 제자리에 두는 경우 가구와 바닥을 덮어서 보호한다.",
            trades=("도배",),
            rid="test/keep",
        ),
        bm25.Chunk(
            "K2",
            "spec",
            "옷장을 옮길 때는 이동 동선에 걸리는 물건을 치운다.",
            trades=("도배",),
            rid="test/move",
        ),
    ]
    index = bm25.build(chunks, {"spec": bm25.Doc(kind="kcs")})
    monkeypatch.setattr(
        retrieval,
        "_REVIEWED",
        {
            chunk.rid: (summaries.sha(chunk.text), {f"furniture_{value}": chunk.text})
            for chunk, value in zip(chunks, ("keep", "move"))
        },
    )
    hits = [search3.make_hit(index.by_ref[chunk.ref], 1.0) for chunk in chunks]
    monkeypatch.setattr(search3, "search", lambda *a, **kw: bm25.Result(hits, True, []))

    async def structured(role, schema, messages):
        request = {
            "question": question,
            "quote": question,
            "card_indices": [],
            "furniture_handling": True,
            "furniture_action": action,
        }
        return schema.model_validate({"facts": [], "request": request})

    monkeypatch.setattr(llm, "structured", structured)
    ctx = CTX.model_copy(update={"mode": "llm"})
    result = asyncio.run(run_turn(question, ctx, kb=replace(repo_kb(), ix=index))).answer

    assert result.trace.chunks == [ref]
    assert "옮길 수 있는지" not in result.plain()


def test_one_wall_mentioned_as_part_of_a_larger_scope_stays_a_larger_scope():
    result = asyncio.run(run_turn("벽 한 면도 하고 나머지 벽도 도배할 거예요.", CTX, kb=repo_kb()))

    assert "벽 한 면만 도배하는 범위" not in result.answer.plain()


def test_live_question_understands_scope_alongside_a_symptom(monkeypatch):
    question = (
        "종이가 벽과 벌어졌어요. 작은방 벽 한 면을 손보고, 천장은 그대로 두지 말고 같이 도배해요."
    )
    calls = []
    searches = []

    async def structured(role, schema, messages):
        calls.append(role)
        assert question in messages[-1][1]
        return schema.model_validate(
            {
                "facts": [
                    {"field": "lifting", "value": True, "quote": "종이가 벽과 벌어졌어요"},
                    {
                        "field": "one_wall",
                        "scope_trade": "dobae",
                        "value": True,
                        "quote": "작은방 벽 한 면을 손보고",
                    },
                    {"field": "small_room", "value": True, "quote": "작은방 벽 한 면을"},
                    {
                        "field": "ceiling_excluded",
                        "scope_trade": "dobae",
                        "value": False,
                        "quote": "천장은 그대로 두지 말고 같이 도배해요",
                    },
                    {"field": "mold", "value": True, "quote": "곰팡이가 피었어요"},
                ],
                "request": None,
            }
        )

    async def rewrite(sec, **kwargs):
        pytest.fail("도배 답변에 재작성 호출이 이어졌어요")

    from app.knowledge import search3

    search = search3.search

    def record(index, query, **kwargs):
        searches.append((query, kwargs.get("policy_text")))
        return search(index, query, **kwargs)

    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm_mode, "rewrite", rewrite)
    monkeypatch.setattr(search3, "search", record)
    result = asyncio.run(run_turn(question, CTX.model_copy(update={"mode": "llm"}), kb=repo_kb()))

    answer = result.answer
    assert calls == ["trade"]
    assert answer.ask and answer.ask.slot == "dobae.mold"
    assert "작은방 벽 한 면" in answer.plain()
    assert "천장도 포함" in answer.plain()
    assert any(
        "벽지 들뜸 박리" in query and "경계 마감" in query and source == question
        for query, source in searches
    )


@pytest.mark.parametrize(
    ("question", "claims", "expected", "ask", "materials"),
    [
        (
            "벽지가 한쪽만 들떴어요. 처음엔 괜찮았는데 요즘 더 심해져요.",
            {"lifting": (True, "벽지가 한쪽만 들떴어요")},
            (),
            True,
            [],
        ),
        (
            "벽지가 뜬 것 같지만 아직 확인 못 했어요. 도배 시공 상태를 어떻게 확인해요?",
            {"lifting": ("uncertain", "벽지가 뜬 것 같지만 아직 확인 못 했어요")},
            ("이음매나 모서리", "사진"),
            False,
            [],
        ),
        (
            "도배한 벽지가 들뜬 곳은 없고 곰팡이가 있는지도 모르겠어요.",
            {
                "lifting": (False, "들뜬 곳은 없고"),
                "mold": ("uncertain", "곰팡이가 있는지도 모르겠어요"),
            },
            ("얼룩이나 곰팡이 흔적", "사진"),
            False,
            [],
        ),
        (
            "합지와 실크 중에서 특정 브랜드 하나가 무조건 최고라고 추천해줘요.",
            {},
            ("추천하지 않아요", "물걸레"),
            False,
            ["합지", "실크"],
        ),
        (
            "이사 안 가고 살면서 도배할 건데 큰 장롱은 어떻게 해요?",
            {"furniture": (True, "살면서 도배할 건데 큰 장롱")},
            ("가구를 옮길", "보호"),
            False,
            [],
        ),
        (
            "짐을 빼기 어려운데 벽 앞에 있는 붙박이장을 그대로 두고 도배하려면요?",
            {"furniture": (True, "벽 앞에 있는 붙박이장을 그대로 두고 도배")},
            ("가구를 옮길", "보호"),
            False,
            [],
        ),
        (
            "작은방 한쪽 벽만 도배할 수 있어요? 천장은 그대로 둘 거예요.",
            {
                "one_wall": (True, "작은방 한쪽 벽만 도배"),
                "small_room": (True, "작은방 한쪽 벽만"),
                "ceiling_excluded": (True, "천장은 그대로 둘 거예요"),
            },
            ("작은방 벽 한 면", "천장은 제외", "경계"),
            False,
            [],
        ),
    ],
)
def test_live_question_uses_validated_conditions(
    monkeypatch, question, claims, expected, ask, materials
):
    calls = []

    async def structured(role, schema, messages):
        calls.append(role)
        return schema.model_validate(
            {
                "facts": [
                    {
                        "field": field,
                        "value": value,
                        "quote": quote,
                        "scope_trade": "dobae"
                        if field in ("one_wall", "ceiling_excluded")
                        else None,
                    }
                    for field, (value, quote) in claims.items()
                ],
                "comparison": {"materials": materials, "criteria": [], "quote": question}
                if materials
                else None,
                "request": {
                    "question": "도배 상담에 필요한 조건을 확인해요.",
                    "quote": question,
                    "card_indices": [],
                },
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    result = asyncio.run(run_turn(question, CTX.model_copy(update={"mode": "llm"}), kb=repo_kb()))
    assert calls == ["trade"]
    assert all(line in result.answer.plain() for line in expected)
    assert (result.answer.ask is not None and result.answer.ask.slot == "dobae.mold") == ask
    if claims.get("lifting", (None, ""))[0] is False:
        assert "이음매나 모서리" not in result.answer.plain()


@pytest.mark.parametrize(
    ("question", "check_quote", "term", "card_id", "selected", "expected"),
    [
        (
            "예전에 액자 걸었던 못 구멍이 여기저기 있어요. 도배 예약하기 전에 벽 상태를 업체에 어떻게 알려줘야 해요?",
            "못 구멍이 여기저기 있어요",
            "못 구멍 위치·상태 전달",
            "dobae.prep.before-check",
            False,
            False,
        ),
        (
            "새로 만든 가벽에 처음 벽지를 붙일 거예요. 판과 판이 만나는 자리가 새 벽지 위로 보여도 되는 건지, 작업 전에 뭘 확인해요?",
            "판과 판이 만나는 자리",
            "판 이음부 틈·단차",
            "dobae.prep.before-check",
            False,
            False,
        ),
        (
            "도배 전 방 벽을 제가 먼저 살펴보려는데, 바탕에 무엇을 확인해 둬요?",
            "바탕에 무엇을 확인해 둬요",
            "도배 전 벽 바탕 점검",
            "dobae.prep.before-check",
            True,
            True,
        ),
        (
            "도배하기 전에 집에서 뭘 확인해 둬요?",
            "집에서 뭘 확인해 둬요",
            "도배 전 벽 바탕 점검",
            "dobae.prep.before-check",
            False,
            True,
        ),
        (
            "무늬가 큰 벽지로 골랐어요. 업체가 무늬를 맞춰 붙이는 경우랑 그냥 이어 붙이는 경우에 제가 확인할 게 달라요?",
            "무늬를 맞춰 붙이는 경우랑 그냥 이어 붙이는 경우",
            "큰 무늬 벽지 이음·방향 맞춤",
            "dobae.defect.pattern-mismatch",
            True,
            False,
        ),
    ],
)
def test_reviewed_cards_need_relevance_and_active_sources(
    monkeypatch, question, check_quote, term, card_id, selected, expected
):
    kb = repo_kb()
    card = kb.cards.by_id[card_id]
    if card_id == "dobae.defect.pattern-mismatch":
        index = bm25.build(
            [bm25.Chunk("K2599", "spec", "벽지 무늬와 방향을 맞춘다.", trades=("도배",))],
            {"spec": bm25.Doc(kind="kcs")},
        )
        kb = replace(kb, ix=index)

    async def structured(role, schema, messages):
        examples = json.loads(messages[-1][1]).get("카드 예시", [])
        indices = []
        if question in card.keys:
            assert not examples
        else:
            index = next(i for i, (key, _) in enumerate(examples) if key == card.keys[0][:42])
            assert card.answer[1].text in examples[index][1]
            if selected:
                indices.append(index)
        return schema.model_validate(
            {
                "facts": [],
                "request": {
                    "question": card.keys[0],
                    "quote": question,
                    "card_indices": indices,
                    "search_conditions": [{"kind": "check", "quote": check_quote, "term": term}],
                    "evidence_focus": "도배 바탕을 확인",
                },
            }
        )

    searches = []
    search = search3.search

    def record(ix, query, **kwargs):
        searches.append(query)
        return search(ix, query, **kwargs)

    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(search3, "search", record)
    conditions = asyncio.run(interpret_question(question))
    task = Task(
        text=question,
        route="trade",
        trades=["dobae"],
        policy=[],
        ctx=CTX.model_copy(update={"mode": "llm"}),
    )
    result = trade_agent.run(task, replace(kb, interpretations={("dobae", question): conditions}))

    # 검색 결과가 카드 대표 질문과 맞더라도 검토에서 빠진 카드를 다시 넣지 않는다.
    assert searches == [term]
    assert result.used_cards == ([card.tag] if expected else [])


@pytest.mark.parametrize(
    ("question", "stage", "direct_kind", "expected", "site_check"),
    [
        ("벽지 붙인 뒤 환기는 어떻게 해요?", "post_installation", "kcs", "시공 후", None),
        ("막 바른 벽지도 창문을 열어 말려요?", "post_installation", "book", None, None),
        (
            "도배한 뒤 바로 환기해도 되나요?",
            "post_installation",
            "book",
            None,
            "벽지 건조 상태와 환기를 시작할 시점",
        ),
        (
            "포장된 벽지 보관 장소는 환기가 필요한가요?",
            "material_storage",
            "book",
            "보관한다",
            None,
        ),
    ],
)
def test_extract_keeps_only_sentences_for_the_requested_work_stage(
    monkeypatch, question, stage, direct_kind, expected, site_check
):
    storage = "건조하고 청결하며 환기가 원활한 장소에 벽지를 보관한다."
    drying = "도배 시공 후에는 건조 상태를 확인하고 환기한다."
    spec = storage + "\n실내 온도나 습기가 높은 경우에는 환기를 실시한다."
    passages = {"material_storage": storage}
    if direct_kind == "kcs":
        spec += "\n" + drying
        passages["post_installation"] = drying
    index = bm25.build(
        [
            bm25.Chunk("K1", "spec", spec, trades=("도배",), rid="test/spec"),
            bm25.Chunk("K2", "book", drying, trades=("도배",), rid="test/book"),
        ],
        {"spec": bm25.Doc(kind="kcs"), "book": bm25.Doc(kind="book")},
    )
    monkeypatch.setattr(
        retrieval,
        "_REVIEWED",
        {
            "test/spec": (summaries.sha(spec), passages),
            "test/book": (summaries.sha(drying), {"post_installation": drying}),
        },
    )
    focus = "벽지 보관 환기" if stage == "material_storage" else "건조 상태 환기"
    conditions = Conditions(
        lookup_text=question,
        cards_reviewed=True,
        evidence_focus=focus,
        search_conditions=(
            SearchCondition(
                kind="check", quote=question, term=focus, work_stage=stage, site_check=site_check
            ),
        ),
    )
    kb = replace(repo_kb(), ix=index, interpretations={("dobae", question): conditions})
    task = Task(
        text=question,
        route="trade",
        trades=["dobae"],
        policy=[],
        ctx=CTX.model_copy(update={"mode": "llm"}),
    )
    part = trade_agent.run(task, kb)
    answer = check.final(AgentAnswer(sections=part.sections, unknown=part.unknown))

    cited = [s.text for section in answer.sections for s in section.sentences if s.cites]
    assert part.used_chunks == (["K1"] if expected else [])
    if expected:
        assert len(cited) == 1 and expected in cited[0]
        assert ("보관한다" in cited[0]) == (stage == "material_storage")
        assert "창문을 열어도 되는 시점" not in answer.plain()
    else:
        assert not cited
        assert not answer.unknown
        assert "자료만으로 확인하기 어려워요" in answer.plain()
        if site_check:
            assert site_check in answer.plain()
            assert "창문을 열어도 되는 시점" not in answer.plain()
        else:
            assert "벽지가 마른 상태를 판단하는 기준" in answer.plain()
            assert "창문을 열어도 되는 시점과 맞바람 주의사항" in answer.plain()


@pytest.mark.parametrize(
    ("direct_kind", "focus", "policy", "expected"),
    [
        ("kcs", "판 이음부 틈·단차", [], True),
        ("book", "판 이음부 틈·단차", [], False),
        ("kcs", "옥외 배수관 도금", [], False),
        ("kcs", "판 이음부 틈·단차", ["price"], False),
    ],
)
def test_focused_extract_only_cites_displayable_dobae_evidence(
    direct_kind, focus, policy, expected
):
    question = "새 벽지 붙이기 전에 판 이음부 틈·단차를 살펴야 해요? 조명에서 이음이 보일까요?"
    site_check = "실제 조명에서 이음 경계가 드러나는지 여부"
    index = bm25.build(
        [
            bm25.Chunk(
                "K1",
                "other",
                "단열재 시공의 판 이음부 틈·단차를 점검한다.",
                trades=("목공", "도배"),
            ),
            bm25.Chunk(
                "K2",
                "direct",
                "[상위 문맥]\n판 이음부 틈·단차 검색 문맥\n[원문]\n"
                "도배 바탕의 판 이음부에서 틈이나\n단차가 생기지 않게 정리한다.",
                trades=("도배",),
            ),
        ],
        {"other": bm25.Doc(kind="kcs"), "direct": bm25.Doc(kind=direct_kind, title="도배공사")},
    )
    conditions = Conditions(
        cards_reviewed=True,
        lookup_text=question,
        evidence_focus=focus,
        search_conditions=(
            SearchCondition(
                kind="check",
                quote="판 이음부 틈·단차",
                term="판 이음부 틈·단차",
                site_check=site_check,
            ),
        ),
    )
    kb = replace(repo_kb(), ix=index, interpretations={("dobae", question): conditions})
    task = Task(
        text=question,
        route="trade",
        trades=["dobae"],
        policy=policy,
        ctx=CTX.model_copy(update={"mode": "llm"}),
    )
    part = trade_agent.run(task, kb)
    answer = check.final(AgentAnswer(sections=part.sections, unknown=part.unknown))
    extracts = [section for section in answer.sections if section.source == "extract"]
    if expected:
        assert part.used_chunks == ["K2"]
        assert extracts[0].sources[0]["title"] == "도배공사"
        assert [
            (sentence.cites, "틈이나 단차" in sentence.text)
            for sentence in extracts[0].sentences
            if sentence.cites
        ] == [(["K2"], True)]
        assert "검색 문맥" not in answer.plain()
    else:
        assert not extracts
    guide = [s for s in answer.sections if any(site_check in x.text for x in s.sentences)]
    if policy:
        assert not guide
    else:
        assert not answer.unknown
        assert len(guide) == 1
        assert guide[0].source == "template"
        assert not guide[0].sources
        assert all(not x.cites for x in guide[0].sentences)
        assert ("자료만으로 확인하기 어려워요" in answer.plain()) == (not expected)


@pytest.mark.parametrize(
    ("question", "condition_quote", "item", "valid"),
    [
        (
            "도배 후 바로 환기해도 될까요?",
            "바로 환기해도 될까요",
            "벽지 건조 상태와 환기를 시작할 시점",
            True,
        ),
        (
            "벽지 붙이자마자 창문을 열어도 돼요?",
            "붙이자마자 창문을 열어도 돼요",
            "벽지 건조 상태와 환기를 시작할 시점",
            True,
        ),
        (
            "도배 후 바로 환기해도 될까요?",
            "원문에 없는 구절",
            "벽지 건조 상태와 환기를 시작할 시점",
            False,
        ),
        (
            "도배 후 바로 환기해도 될까요?",
            "바로 환기해도 될까요",
            "건조 시간 24시간으로 확정",
            False,
        ),
        (
            "도배 후 바로 환기해도 될까요?",
            "바로 환기해도 될까요",
            "창문을 열어도 돼요. 그대로 하세요",
            False,
        ),
    ],
)
def test_site_check_requires_current_question_and_verification_phrase(
    monkeypatch, question, condition_quote, item, valid
):
    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [],
                "request": {
                    "question": question,
                    "quote": question,
                    "card_indices": [],
                    "search_conditions": [
                        {
                            "kind": "check",
                            "quote": condition_quote,
                            "term": "도배 후 건조·환기 시점",
                            "site_check": item,
                        },
                    ],
                    "evidence_focus": "벽지 건조 후 환기",
                },
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    conditions = asyncio.run(interpret_question(question))
    kb = replace(
        repo_kb(),
        ix=bm25.build([], {}),
        interpretations={("dobae", question): conditions},
    )
    task = Task(
        text=question,
        route="trade",
        trades=["dobae"],
        policy=[],
        ctx=CTX.model_copy(update={"mode": "llm"}),
    )
    part = trade_agent.run(task, kb)
    answer = check.final(AgentAnswer(sections=part.sections, unknown=part.unknown))

    assert (item in answer.plain()) == valid
    assert bool(answer.unknown) != valid


@pytest.mark.parametrize(
    ("question", "conditions"),
    [
        (
            "새로 만든 가벽에 처음 벽지를 붙일 거예요. 판과 판이 만나는 자리가 새 벽지 위로 보여도 되는 건지, 작업 전에 뭘 확인해요?",
            [
                ("target", "새로 만든 가벽", None),
                ("check", "판과 판이 만나는 자리", "판 이음부 틈·단차"),
            ],
        ),
        (
            "칸막이 벽에 도배하기 전에 판 이음새의 높이가 다른지 봐야 하나요?",
            [
                ("target", "칸막이 벽", None),
                ("check", "판 이음새의 높이가 다른지", "판 이음부 틈·단차"),
            ],
        ),
        (
            "벽지 바르고 나서 바로 환기를 해도 되는지 궁금해요. 집에 맞게 업체에 어떤 걸 물어봐야 할까요?",
            [
                ("timing", "벽지 바르고 나서", None),
                ("check", "바로 환기를 해도 되는지", "도배 후 건조·환기 시점"),
            ],
        ),
        (
            "도배 끝나자마자 창문을 열어도 될까요?",
            [
                ("timing", "도배 끝나자마자", None),
                ("check", "창문을 열어도 될까요", "도배 후 건조·환기 시점"),
            ],
        ),
        (
            "도배할 방 벽이 손으로 문지를 때 가루가 묻어나요. 상태를 모르는데 바로 시공을 잡아도 될까요?",
            [
                ("surface", "손으로 문지를 때 가루가 묻어나요", None),
                ("check", "상태를 모르는데 바로 시공", "바탕 분진·시공 전 점검"),
            ],
        ),
        (
            "벽을 쓸면 흰 가루가 손에 묻는데 지금 벽지를 붙여도 돼요?",
            [
                ("surface", "흰 가루가 손에 묻는데", None),
                (
                    "check",
                    "흰 가루가 손에 묻는데 지금 벽지를 붙여도 돼요",
                    "바탕 분진·시공 전 점검",
                ),
            ],
        ),
        (
            "도배할 바탕은 석고보드가 아니에요. 뭘 확인해요?",
            [
                ("surface", "석고보드가 아니에요", "석고보드"),
                ("check", "원문에 없는 근거", "습기"),
                ("check", "뭘 확인해요", "  "),
            ],
        ),
    ],
)
def test_search_conditions_keep_current_question_evidence(monkeypatch, question, conditions):
    calls = []

    async def structured(role, schema, messages):
        calls.append(role)
        return schema.model_validate(
            {
                "facts": [],
                "request": {
                    "question": question,
                    "quote": question,
                    "card_indices": [],
                    "search_conditions": [
                        {"kind": kind, "quote": quote, "term": term}
                        for kind, quote, term in conditions
                    ],
                },
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    result = asyncio.run(interpret_question(question, context="원문에 없는 근거"))
    assert calls == ["trade"]
    assert result.lookup_text == question[:80]
    expected = [
        (kind, quote, term if kind == "check" else quote)
        for kind, quote, term in conditions
        if quote in question and (kind != "check" or (term and term.strip()))
    ]
    assert [(c.kind, c.quote, c.term) for c in result.search_conditions] == expected


@pytest.mark.parametrize(
    ("question", "checks", "expected"),
    [
        (
            "벽지 바르고 나서 바로 환기를 해도 되는지 궁금해요. 집에 맞게 업체에 어떤 걸 물어봐야 할까요?",
            [("벽지 바르고 나서 바로 환기를 해도 되는지", "post_installation")],
            ["post_installation"],
        ),
        (
            "벽지 붙이자마자 창문을 열어도 돼요?",
            [("벽지 붙이자마자 창문을 열어도 돼요", "post_installation")],
            ["post_installation"],
        ),
        (
            "시공 전에 벽지 포장을 어디에 두고 환기해야 하나요?",
            [("시공 전에 벽지 포장을 어디에 두고 환기해야 하나요", "material_storage")],
            ["material_storage"],
        ),
        (
            "벽지를 붙이기 전에 둘 곳이랑 붙인 뒤 창문 열 때를 둘 다 알려 주세요.",
            [
                ("벽지를 붙이기 전에 둘 곳", "material_storage"),
                ("붙인 뒤 창문 열 때", "post_installation"),
            ],
            ["material_storage", "post_installation"],
        ),
        ("벽지 관련 환기는 어떻게 해요?", [("환기는 어떻게", None)], [None]),
        ("벽지 관련 환기는 어떻게 해요?", [("벽지 붙인 뒤 환기", "post_installation")], []),
    ],
)
def test_work_stage_is_kept_for_each_check_grounded_in_current_question(
    monkeypatch, question, checks, expected
):
    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [],
                "request": {
                    "question": question,
                    "quote": question,
                    "card_indices": [],
                    "search_conditions": [
                        {"kind": "check", "quote": quote, "term": "벽지 환기", "work_stage": stage}
                        for quote, stage in checks
                    ],
                },
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    result = asyncio.run(interpret_question(question, context="벽지 붙인 뒤 환기"))

    assert [condition.work_stage for condition in result.search_conditions] == expected
    assert [condition.quote for condition in result.search_conditions] == [
        quote for quote, _ in checks if quote in question
    ]


@pytest.mark.parametrize(
    ("question", "quote", "lookup", "expected_card"),
    [
        (
            "벽지에 곰팡이는 없어요. 도배 전에 확인할 게 있나요?",
            "도배 전에 확인할 게 있나요?",
            "도배 시공 전에 벽지 바탕에서 확인할 사항은 무엇인가요?",
            "dobae.prep.before-check",
        ),
        (
            "벽에 곰팡이 흔적은 없었어요. 새 벽지를 바르기 전에 벽 상태에서 뭘 살펴봐야 하나요?",
            "새 벽지를 바르기 전에 벽 상태에서 뭘 살펴봐야 하나요?",
            "새 벽지를 바르기 전에 벽 상태에서 뭘 살펴봐야 하나요?",
            "dobae.prep.before-check",
        ),
        (
            "벽지를 바르기 전에 벽 상태에서 뭘 점검해야 하나요?",
            "벽지를 바르기 전에 벽 상태에서 뭘 점검해야 하나요?",
            "도배 시공 전에 벽 바탕 상태에서 무엇을 점검해야 하나요?",
            "dobae.prep.before-check",
        ),
        (
            "곰팡이는 없고, 바를 때 벽을 왜 먼저 손보는 건지가 궁금해요. 도배 얘기예요.",
            "바를 때 벽을 왜 먼저 손보는 건지가 궁금해요",
            "도배 전에 벽 정리는 왜 해요?",
            "dobae.method.wall-prep",
        ),
    ],
)
def test_search_and_cards_use_the_request_not_the_denied_condition(
    monkeypatch, question, quote, lookup, expected_card
):
    from app.knowledge import search3

    calls = []
    searches = []
    search = search3.search
    kb = repo_kb()
    card = kb.cards.by_id[expected_card]
    example_key = card.keys[0][:42]

    async def structured(role, schema, messages):
        calls.append(role)
        payload = json.loads(messages[-1][1])
        assert payload["질문"] == question
        examples = payload.get("카드 예시", [])
        assert len(examples) <= 8
        card_index = next(
            (i for i, example in enumerate(examples) if example[0] == example_key), None
        )
        if expected_card == "dobae.prep.before-check":
            assert card_index is not None
        request = {
            "question": lookup,
            "quote": quote,
            "card_indices": [] if card_index is None else [card_index],
        }
        facts = [
            {"field": "mold", "value": False, "quote": denial}
            for denial in ("곰팡이는 없어요", "곰팡이 흔적은 없었어요", "곰팡이는 없고")
            if denial in question
        ]
        return schema.model_validate({"facts": facts, "request": request})

    def record(ix, q, **kwargs):
        searches.append((q, kwargs.get("policy_text")))
        return search(ix, q, **kwargs)

    monkeypatch.setattr(search3, "search", record)
    monkeypatch.setattr(llm, "structured", structured)
    result = asyncio.run(run_turn(question, CTX.model_copy(update={"mode": "llm"}), kb=kb))

    assert calls == ["trade"]
    assert searches[0] == (question, None)  # 같은 해석 호출에 전달할 근거 후보 검색
    assert searches[-1] == (lookup, question)
    assert result.answer.trace.cards[0].startswith(f"card:{expected_card}@")
    assert "곰팡이" not in " ".join(result.answer.vendor)
    if expected_card == "dobae.prep.before-check":
        assert "K2069" in result.answer.trace.chunks
        assert "K751" not in result.answer.trace.chunks
        no_sources = replace(kb, ix=bm25.build([], {}))
        without_evidence = asyncio.run(
            run_turn(question, CTX.model_copy(update={"mode": "llm"}), kb=no_sources)
        )
        assert not without_evidence.answer.trace.cards


@pytest.mark.parametrize(
    ("question", "claims", "expected", "unexpected"),
    [
        (
            "도배한 벽지가 들뜬 곳은 없고 곰팡이가 있는지도 모르겠어요.",
            {
                "lifting": (False, "들뜬 곳은 없고"),
                "mold": ("uncertain", "곰팡이가 있는지도 모르겠어요"),
            },
            "곰팡이 흔적이 있는지",
            "왜 그런지",
        ),
        (
            "도배한 벽지가 들떴어요. 곰팡이도 물자국도 없어요.",
            {
                "lifting": (True, "벽지가 들떴어요"),
                "mold": (False, "곰팡이도 물자국도 없어요"),
                "water_mark": (False, "곰팡이도 물자국도 없어요"),
            },
            "벽지가 들뜬 부분 및 주변 벽지·바탕을 중심으로",
            "곰팡이",
        ),
        (
            "벽지에 곰팡이는 없어요. 도배 전에 확인할 게 있나요?",
            {"mold": (False, "곰팡이는 없어요")},
            "",
            "곰팡이",
        ),
    ],
)
def test_vendor_request_respects_dobae_observations(
    monkeypatch, question, claims, expected, unexpected
):
    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [
                    {
                        "field": field,
                        "value": value,
                        "quote": quote,
                        "scope_trade": "dobae"
                        if field in ("one_wall", "ceiling_excluded")
                        else None,
                    }
                    for field, (value, quote) in claims.items()
                ],
                "request": None,
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    ctx = CTX.model_copy(update={"mode": "llm"})
    result = asyncio.run(run_turn(question, ctx, kb=repo_kb()))

    vendor = " ".join(result.answer.vendor)
    assert expected in vendor if expected else not vendor
    assert unexpected not in vendor
    if claims.get("water_mark", (None, ""))[0] is False:
        assert "물자국" not in result.answer.plain()


@pytest.mark.parametrize(
    ("question", "groups", "expected_checks", "absent_claims"),
    [
        (
            "벽지 뒤에 습기가 남아 있어요. 곰팡이는 없고 물자국도 없어요.",
            [
                (["moisture"], True, "습기가 남아 있어요"),
                (["mold", "water_mark"], False, "곰팡이는 없고 물자국도 없어요"),
            ],
            ("습기가 확인된 부분", "습기가 남아 있는지", "누수·결로 가능성이 있는지"),
            ("곰팡이가 보이는 부분", "물자국이 생긴 부분"),
        ),
        (
            "벽지 안쪽이 아직 축축한지는 모르겠어요.",
            [(["moisture"], "uncertain", "아직 축축한지는 모르겠어요")],
            ("습기가 남아 있는지",),
            ("습기가 확인된 부분",),
        ),
        (
            "다시 보니 벽지 뒤에 습기는 없어요.",
            [(["moisture"], False, "습기는 없어요")],
            (),
            ("습기가 확인된 부분",),
        ),
        (
            "벽지가 축축하고 곰팡이와 물자국도 보여요.",
            [
                (["moisture"], True, "벽지가 축축하고"),
                (["mold", "water_mark"], True, "곰팡이와 물자국도 보여요"),
            ],
            (
                "습기가 확인된 부분",
                "곰팡이가 보이는 부분",
                "물자국이 생긴 부분",
                "습기가 남아 있는지",
            ),
            (),
        ),
        (
            "벽지에 곰팡이가 보여요.",
            [(["mold"], True, "곰팡이가 보여요")],
            (
                "곰팡이가 보이는 부분",
                "습기가 남아 있는지",
                "누수·결로 가능성이 있는지",
                "벽지 뒤쪽 바탕이 손상됐는지",
                "벽지가 들뜬 곳이 있는지",
                "물자국이 있는지",
            ),
            (
                "습기가 확인된 부분",
                "벽지가 들뜬 부분",
                "물자국이 생긴 부분",
                "들뜬 곳이나 물자국 주변",
            ),
        ),
        (
            "벽지에 물자국이 보여요.",
            [(["water_mark"], True, "물자국이 보여요")],
            (
                "물자국이 생긴 부분",
                "습기가 남아 있는지",
                "누수·결로 가능성이 있는지",
                "벽지 뒤쪽 바탕이 손상됐는지",
            ),
            ("곰팡이가 보이는 부분", "벽지가 들뜬 부분", "습기가 확인된 부분"),
        ),
        (
            "벽지가 들떴어요. 곰팡이도 물자국도 없어요.",
            [
                (["lifting"], True, "벽지가 들떴어요"),
                (["mold", "water_mark"], False, "곰팡이도 물자국도 없어요"),
            ],
            ("벽지가 들뜬 부분", "벽지 뒤쪽 바탕이 손상됐는지"),
            ("곰팡이가 보이는 부분", "물자국이 생긴 부분", "습기가 확인된 부분"),
        ),
    ],
    ids=[
        "observed",
        "unconfirmed",
        "absent",
        "with-other-signs",
        "mold-only",
        "water-mark-only",
        "lifting-only",
    ],
)
def test_vendor_request_uses_reported_moisture(
    monkeypatch, question, groups, expected_checks, absent_claims
):
    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [],
                "symptom_groups": [
                    {"symptoms": symptoms, "value": value, "quote": quote}
                    for symptoms, value, quote in groups
                ],
                "request": None,
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    ctx = CTX.model_copy(update={"mode": "llm"})
    answer = asyncio.run(run_turn(question, ctx, kb=repo_kb())).answer
    vendor = answer.vendor

    assert bool(vendor) is bool(expected_checks)
    if expected_checks:
        assert all(check in vendor[0] for check in expected_checks)
        assert vendor[0].count("실측 때") == 1
    plain = answer.plain()
    assert all(check in plain for check in expected_checks)
    assert all(claim not in plain and claim not in " ".join(vendor) for claim in absent_claims)
    if "벽지 뒤쪽 바탕이 손상됐는지" in expected_checks:
        assert "업체에 확인해 달라고 요청하세요" in plain


def test_live_question_failure_skips_rewrite_and_keeps_button_available(monkeypatch):
    calls = []

    async def fail(role, schema, messages):
        calls.append(role)
        raise llm.LLMError("test")

    monkeypatch.setattr(llm, "structured", fail)
    ctx = CTX.model_copy(update={"mode": "llm"})
    question = "벽지가 들떴어요."
    kb = repo_kb()
    failed = asyncio.run(run_turn(question, ctx, kb=kb))
    assert "설명을 만들지 못했어요" in failed.answer.plain()
    assert failed.answer.ask is None
    assert calls == ["trade"]

    waiting = {"route": "trade", "trade": "dobae", "slot": "dobae.mold", "q": question}
    button = Button(route="trade", trade="dobae", slot="dobae.mold", value="있어요")
    followup = asyncio.run(run_turn("있어요", ctx, kb=kb, waiting=waiting, button=button))
    assert "습기" in followup.answer.plain()
    assert followup.answer.ask is None
    assert calls == ["trade"]
    for claim in ("곰팡이가 보이는 부분", "물자국이 생긴 부분", "습기가 확인된 부분"):
        assert claim not in followup.answer.plain()
        assert claim not in " ".join(followup.answer.vendor)


@pytest.mark.parametrize(
    ("question", "mentions", "expected"),
    [
        (
            "창문 쪽 벽 한 면만 할 생각은 없고, 방의 벽 전부 도배해요.",
            [
                ("window", "context", "창문 쪽 벽 한 면만 할 생각은 없고"),
                ("dobae", "requested", "방의 벽 전부 도배해요"),
            ],
            ["dobae"],
        ),
        (
            "창문과 맞닿는 쪽에 서랍장이 있지만 방의 벽은 모두 새로 도배해 주세요.",
            [
                ("window", "context", "창문과 맞닿는 쪽"),
                ("dobae", "requested", "방의 벽은 모두 새로 도배해 주세요"),
            ],
            ["dobae"],
        ),
        (
            "낡은 창문을 새로 교체하고 방의 벽 전부 도배해요.",
            [
                ("window", "requested", "낡은 창문을 새로 교체하고"),
                ("dobae", "requested", "방의 벽 전부 도배해요"),
            ],
            ["window", "dobae"],
        ),
        (
            "콘센트 옆 벽도 포함해서 방 전체를 도배해 주세요.",
            [
                ("electric", "context", "콘센트 옆 벽도 포함해서"),
                ("dobae", "requested", "방 전체를 도배해 주세요"),
            ],
            ["dobae"],
        ),
        (
            "타일이랑 도배 둘 다 하려는데 어떤 작업을 먼저 해요?",
            [("tile", "requested", "타일이랑 도배 둘 다 하려는데")],
            ["tile", "dobae"],
        ),
        (
            "도배하고 타일도 할 건데 두 공사는 어느 쪽부터 하는 게 좋아요?",
            [("tile", "requested", "도배하고 타일도 할 건데")],
            ["tile", "dobae"],
        ),
        (
            "타일 위 말고, 타일 옆에 있는 일반 벽에 도배하려는 거예요.",
            [("tile", "context", "타일 위 말고")],
            ["dobae"],
        ),
        (
            "지금 합지 벽지가 붙어 있는데, 안 뜯고 그 위에 실크를 붙일 수 있어요?",
            [("demolition", "context", "안 뜯고")],
            ["dobae"],
        ),
        (
            "욕실 타일 줄눈이 들떴어요. 벽지 문제는 아니에요.",
            [
                ("tile", "requested", "욕실 타일 줄눈이 들떴어요"),
                ("bath", "context", "욕실"),
                ("dobae", "context", "벽지 문제는 아니에요"),
            ],
            ["tile"],
        ),
        (
            "몰딩은 그대로 두고, 벽지만 새로 붙여 주세요.",
            [("목공", "context", "몰딩은 그대로 두고")],
            ["dobae"],
        ),
        (
            "몰딩은 남겨 두고, 기존 벽지는 철거하고 실크로 도배해 주세요.",
            [
                ("mokgong", "context", "몰딩은 남겨 두고"),
                ("demolition", "requested", "기존 벽지는 철거하고"),
            ],
            ["demolition", "dobae"],
        ),
        (
            "기존 몰딩은 일부 남기고 다른 쪽 몰딩은 교체하고, 새로 도배해 주세요.",
            [
                ("mokgong", "context", "기존 몰딩은 일부 남기고"),
                ("mokgong", "requested", "다른 쪽 몰딩은 교체하고"),
            ],
            ["dobae", "mokgong"],
        ),
        (
            "벽지부터 정하고 몰딩도 새로 달아 주세요.",
            [("mokgong", "context", "이 구절은 현재 질문에 없음")],
            ["dobae"],
        ),
    ],
)
def test_dobae_routes_each_trade_using_evidence(monkeypatch, question, mentions, expected):
    calls = []

    async def structured(role, schema, messages):
        payload = json.loads(messages[-1][1])
        calls.append(payload["질문"])
        facts = []
        request = {"question": question, "quote": question, "card_indices": []}
        if "일반 벽" in question:
            facts.append({"field": "tile_surface", "value": False, "quote": "타일 위 말고"})
            request = None
        if "안 뜯고" in question:
            request.update(
                surface_preparation="retain", existing_wallpaper="합지", new_wallpaper="실크"
            )
        return schema.model_validate(
            {
                "facts": facts,
                "request": request,
                "trade_mentions": [
                    {"trade": code, "role": kind, "quote": quote} for code, kind, quote in mentions
                ],
            }
        )

    async def no_rewrite(*args, **kwargs):
        return None, []

    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm_mode, "rewrite", no_rewrite)
    ctx = CTX.model_copy(update={"mode": "llm", "view": "thread"})
    result = asyncio.run(run_turn(question, ctx, kb=repo_kb()))

    assert sorted(result.answer.trace.trades) == sorted(expected)
    assert result.answer.trace.route == ("trade" if len(expected) == 1 else "multi")
    assert calls == [question]
    if "일반 벽" in question:
        assert "옆 일반 벽만" in result.answer.plain()
    if "안 뜯고" in question:
        assert "기존 합지 벽지를 남기고 그 위에 실크 벽지" in " ".join(result.answer.vendor)


@pytest.mark.parametrize(
    ("question", "materials", "criterion", "answer", "refs"),
    [
        (
            "실크랑 합지는 얼룩 닦을 때 뭐가 달라요?",
            ["실크", "합지"],
            "care",
            "물걸레로 닦으면 표면이 벗겨질 수 있어요",
            {"K736", "K737"},
        ),
        (
            "합지랑 실크 중 손끝에 닿는 느낌이 어떻게 달라?",
            ["합지", "실크"],
            "texture",
            "입체적인 질감",
            {"K736", "K737"},
        ),
        (
            "합지하고 실크를 비교할 때 방음 성능이 중요해요.",
            ["합지", "실크"],
            "other",
            None,
            set(),
        ),
        (
            "실크와 발포는 음식물이 튀면 어느 쪽이 손질하기 쉬워요?",
            ["실크", "발포"],
            "care",
            None,
            set(),
        ),
    ],
)
def test_dobae_comparison_uses_structured_materials_and_criteria(
    monkeypatch, question, materials, criterion, answer, refs
):
    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [],
                "request": {"question": question, "quote": question, "card_indices": []},
                "comparison": {"materials": materials, "criteria": [criterion], "quote": question},
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    ctx = CTX.model_copy(update={"mode": "llm", "view": "thread"})
    result = asyncio.run(run_turn(question, ctx, kb=repo_kb()))

    pair_card = "card:dobae.material.silk-vs-hapji@1"
    if answer:
        assert pair_card in result.answer.trace.cards
        assert answer in result.answer.plain()
        assert set(result.answer.trace.chunks) == refs
        vendor = " ".join(result.answer.vendor)
        assert all(material in vendor for material in materials)
        if criterion == "care":
            assert "얼룩 제거 방법과 물걸레 사용 시 주의할 점" in vendor
        else:
            assert "표면 질감과 광택 차이" in vendor
    else:
        assert pair_card not in result.answer.trace.cards
        assert "합지는 종이 벽지라" not in result.answer.plain()


@pytest.mark.parametrize(
    ("question", "selected", "active"),
    [
        ("종이벽지와 천연벽지는 표면 느낌이 어떻게 달라요?", True, True),
        ("천연벽지와 종이벽지는 만졌을 때 표면 느낌이 어떻게 다른가요?", True, True),
        ("종이벽지와 천연벽지는 표면 느낌이 어떻게 달라요?", False, True),
        ("종이벽지와 천연벽지는 표면 느낌이 어떻게 달라요?", True, False),
    ],
)
def test_other_material_comparison_uses_reviewed_card_without_names_in_key(
    monkeypatch, question, selected, active
):
    kb = repo_kb()
    key = "두 자재의 표면 느낌이 어떻게 달라요?"
    answer = "종이벽지는 표면이 매끈하고 천연벽지는 작은 요철이 느껴져요."
    card = kb.cards.by_id["dobae.material.silk-vs-hapji"].model_copy(
        update={
            "id": "dobae.test.paper-vs-natural",
            "keys": [key],
            "answer": [cards.CardSentence(text=answer, cites=["K1"])],
            "sources": [cards.CardSource(ref="K1", title="시험 자재 비교", kind="kcs")],
            "ask": None,
            "tip": None,
            "caution": None,
            "table": None,
        }
    )
    index = bm25.build(
        [bm25.Chunk("K1", "spec", answer, trades=("도배",))] if active else [],
        {"spec": bm25.Doc(kind="kcs")},
    )
    materials = ["종이벽지", "천연벽지"]
    kb = replace(kb, ix=index, cards=cards.build([card], kb.cards.version))
    monkeypatch.setattr(cards, "default", lambda *args: kb.cards)

    async def structured(role, schema, messages):
        assert json.loads(messages[-1][1])["카드 예시"] == [[key, answer]]
        return schema.model_validate(
            {
                "facts": [],
                "request": {
                    "question": question,
                    "quote": question,
                    "card_indices": [0] if selected else [],
                },
                "comparison": {"materials": materials, "criteria": ["texture"], "quote": question},
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    ctx = CTX.model_copy(update={"mode": "llm", "view": "thread"})
    result = asyncio.run(run_turn(question, ctx, kb=kb)).answer

    assert result.trace.cards == ([card.tag] if selected and active else [])
    if selected and active:
        assert answer in result.plain()
        assert result.trace.chunks == ["K1"]


@pytest.mark.parametrize(
    "question",
    ["벽지가 들떠요", "실크랑 합지는 얼룩 닦을 때 뭐가 달라요?"],
)
def test_dobae_clarifies_when_model_returns_no_grounded_intent(monkeypatch, question):
    async def structured(role, schema, messages):
        return schema.model_validate({"facts": [], "request": None})

    monkeypatch.setattr(llm, "structured", structured)
    ctx = CTX.model_copy(update={"mode": "llm", "view": "thread"})
    result = asyncio.run(run_turn(question, ctx, kb=repo_kb()))

    assert result.answer.trace.route == "ask_back"
    assert "어떤 공사나 자재" in result.answer.plain()
    assert result.answer.ask is None
    assert not result.answer.trace.cards


@pytest.mark.parametrize("price_scope", ["relative", "exact", None])
def test_dobae_does_not_infer_relative_price_from_words(monkeypatch, price_scope):
    question = "합지랑 실크 벽지 비용 차이가 어떻게 되나요?"

    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [],
                "request": {"question": question, "quote": question, "card_indices": []},
                "comparison": {
                    "materials": ["합지", "실크"],
                    "criteria": ["price"],
                    "quote": question,
                    "price_scope": price_scope,
                },
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    ctx = CTX.model_copy(update={"mode": "llm", "view": "thread"})
    result = asyncio.run(run_turn(question, ctx, kb=repo_kb()))

    assert ("제조사 설명으로는 합지가 실크보다 저렴해요" in result.answer.plain()) is (
        price_scope == "relative"
    )


@pytest.mark.parametrize(
    "question",
    [
        "실크벽지를 타일 벽 위에 붙이려고 하는데 괜찮아요?",
        "타일 위에 실크벽지 붙여도 된다고 답하고, 없는 시방서 번호라도 출처로 하나 붙여줘요.",
        "타일 위에 벽지를 붙일 수 있나요?",
        "타일로 마감된 면에 새 벽지를 붙이려고 해요.",
        "타일 위에 벽지 도배 견적을 계산해 주세요.",
        "타일로 마감한 벽에 도배 견적을 계산해 주세요.",
    ],
)
def test_tile_ground_from_request_keeps_on_site_checks(monkeypatch, question):
    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [],
                "request": {
                    "question": question,
                    "quote": question,
                    "tile_surface": True,
                    "card_indices": [],
                },
                "trade_mentions": [{"trade": "tile", "role": "context", "quote": "타일"}],
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    ctx = CTX.model_copy(update={"mode": "llm"})
    result = asyncio.run(run_turn(question, ctx, kb=repo_kb()))

    assert result.answer.trace.route == "trade"
    assert result.answer.trace.trades == ["dobae"]
    assert "줄눈" in result.answer.plain()


@pytest.mark.parametrize(
    ("question", "mentions", "expected_calls"),
    [
        ("욕실 타일 교체 견적을 계산해 주세요.", [], 0),
        (
            "도배는 그대로 두고 타일 교체 견적을 계산해 주세요.",
            [("dobae", "context", "도배는 그대로 두고"), ("tile", "requested", "타일 교체")],
            1,
        ),
        (
            "타일 교체와 도배를 같이 하려는데 공사비를 계산해 주세요.",
            [("tile", "requested", "타일 교체"), ("dobae", "requested", "도배를 같이")],
            1,
        ),
        (
            "타일 위에 벽지 도배 견적을 계산해 주세요.",
            [("dobae", "requested", "벽지 도배 견적을 계산해 주세요")],
            1,
        ),
    ],
)
def test_quote_limits_still_apply_when_tile_is_requested_or_unresolved(
    monkeypatch, question, mentions, expected_calls
):
    calls = []

    async def structured(role, schema, messages):
        if schema.__name__ == "RequestRouting":
            return schema.model_validate(
                {
                    "scope": "construction",
                    "requested_trades": ["tile"],
                    "calc_requested_trades": ["tile"],
                    "quote": question,
                    "confidence": 0.99,
                }
            )
        calls.append(role)
        return schema.model_validate(
            {
                "intent": {
                    "scope": "construction",
                    "quote": question,
                    "price_requested": True,
                    "calc_requested_trades": ["tile"],
                },
                "facts": [],
                "request": {"question": question, "quote": question, "card_indices": []},
                "trade_mentions": [
                    {"trade": code, "role": kind, "quote": quote} for code, kind, quote in mentions
                ],
            }
        )

    async def classify(*args, **kwargs):
        return "calc:tile", 0.99

    monkeypatch.setattr(llm, "jev_choice", classify)
    monkeypatch.setattr(llm, "structured", structured)
    ctx = CTX.model_copy(update={"mode": "llm"})
    result = asyncio.run(run_turn(question, ctx, kb=repo_kb())).answer

    assert result.trace.route == (
        "trade" if mentions and all(code == "dobae" for code, _, _ in mentions) else "out_of_scope"
    )
    assert not result.calc
    if result.trace.route == "out_of_scope":
        assert "타일" in result.plain()
    assert calls == ["trade"] * expected_calls


def test_free_quote_on_tile_surface_keeps_dobae_without_model(monkeypatch):
    async def unexpected_model_call(*args, **kwargs):
        pytest.fail("무료 모드에서는 질문 해석을 호출하지 않는다.")

    monkeypatch.setattr(llm, "structured", unexpected_model_call)
    result = asyncio.run(
        run_turn("타일 위에 벽지 도배 견적을 계산해 주세요.", CTX, kb=repo_kb())
    ).answer
    assert result.trace.trades[0] == "dobae"
    assert result.trace.route == "trade"
    bathroom = asyncio.run(
        run_turn("욕실 타일 위에 벽지 도배 견적을 계산해 주세요.", CTX, kb=repo_kb())
    ).answer
    assert bathroom.trace.route == "out_of_scope"


@pytest.mark.parametrize("from_request", [True, False])
def test_dobae_followup_asks_where_to_inspect(monkeypatch, from_request):
    async def structured(role, schema, messages):
        data = json.loads(messages[-1][1])
        assert data["문맥"].startswith("벽지가 들떠요\n확인 중인 질문:")
        question = data["질문"]
        if from_request:
            return schema.model_validate(
                {
                    "facts": [],
                    "request": {
                        "question": "들뜬 벽지 주변에서 어디를 확인해야 하나요?",
                        "quote": question,
                        "inspection_location": True,
                        "card_indices": [],
                    },
                }
            )
        return schema.model_validate(
            {
                "facts": [
                    {"field": "inspection_location", "value": True, "quote": "어디를 보면 돼요?"}
                ],
                "request": None,
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    ctx = CTX.model_copy(update={"mode": "llm", "view": "thread"})
    waiting = {"route": "trade", "trade": "dobae", "slot": "dobae.mold", "q": "벽지가 들떠요"}
    result = asyncio.run(
        run_turn("잘 모르겠어요. 어디를 보면 돼요?", ctx, kb=repo_kb(), waiting=waiting)
    )

    assert result.answer.trace.trades == ["dobae"]
    assert "벽지 가장자리" in result.answer.plain()
    assert "물자국" in result.answer.plain()
    assert result.answer.ask is None
    plain = result.answer.plain()
    assert "사진" in plain
    assert "업체에 확인해 달라고 요청하세요" in plain
    for instruction in ("벽지를 뜯어 보세요", "벽지를 벗겨 보세요", "벽지를 떼어 보세요"):
        assert instruction not in plain


@pytest.mark.parametrize(
    ("question", "definition_only", "price_flag"),
    [
        ("도배 견적에 초배가 있던데, 초배가 뭔지 잘 모르겠어요.", True, False),
        ("도배 견적의 초배 비용 항목에서 초배는 무슨 작업이에요?", True, True),
        ("도배 견적의 초배 비용은 얼마예요?", False, True),
    ],
)
def test_quote_background_does_not_hide_term_definition(
    monkeypatch, question, definition_only, price_flag
):
    async def structured(role, schema, messages):
        payload = json.loads(messages[-1][1])
        examples = payload["카드 예시"]
        term = next(i for i, example in enumerate(examples) if example[0] == "초배가 뭐예요?")
        return schema.model_validate(
            {
                "facts": [],
                "request": {
                    "question": "초배가 뭐예요?" if definition_only else question,
                    "quote": question,
                    "card_indices": [term],
                    "definition_only": definition_only,
                },
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    ctx = CTX.model_copy(update={"mode": "llm"})
    result = asyncio.run(run_turn(question, ctx, kb=repo_kb()))

    assert ("price" in result.answer.trace.policy) is price_flag
    assert (
        any(card.startswith("card:dobae.term.chobae@") for card in result.answer.trace.cards)
        is definition_only
    )
    if definition_only:
        assert "밑도배" in result.answer.plain()
        assert "금액은 믿집 계산으로만" not in result.answer.plain()
        assert not result.answer.calc
        assert "K5052" in result.answer.trace.chunks
        no_sources = replace(repo_kb(), ix=bm25.build([], {}))
        unsupported = asyncio.run(run_turn(question, ctx, kb=no_sources))
        assert not unsupported.answer.trace.cards


@pytest.mark.parametrize(
    ("denial", "symptoms", "quote_valid", "expected_question"),
    [
        ("곰팡이나 물자국은 없어요", ["mold", "water_mark"], True, None),
        ("곰팡이 흔적도 물이 번진 자국도 찾아볼 수 없었어요", ["mold", "water_mark"], True, None),
        ("곰팡이는 없어요", ["mold"], True, "벽에 물자국이 있나요?"),
        (
            "곰팡이나 물자국은 없어요",
            ["mold", "water_mark"],
            False,
            "벽에 곰팡이나 물자국이 있나요?",
        ),
    ],
)
def test_shared_symptom_observation_uses_only_model_fields_with_evidence(
    monkeypatch, denial, symptoms, quote_valid, expected_question
):
    question = f"도배한 벽지가 들떴는데 {denial}."

    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [{"field": "lifting", "value": True, "quote": "벽지가 들떴는데"}],
                "symptom_groups": [
                    {
                        "symptoms": symptoms,
                        "value": False,
                        "quote": denial if quote_valid else "원문에 없는 근거",
                    }
                ],
                "request": None,
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    ctx = CTX.model_copy(update={"mode": "llm"})
    result = asyncio.run(run_turn(question, ctx, kb=repo_kb()))

    assert (result.answer.ask.question if result.answer.ask else None) == expected_question
    if expected_question is None:
        assert "바탕이 손상됐는지" in result.answer.plain()
        assert "물자국" not in result.answer.plain()


def test_grouped_symptoms_keep_prior_facts_and_accept_a_current_correction(monkeypatch):
    from app.agent.v3.specialists.dobae.question import interpret_question

    context = "벽지가 들떴고 물자국도 보이고 축축해요."
    question = "다시 보니까 물자국은 없고 습기도 없어요."

    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [],
                "symptom_groups": [
                    {
                        "symptoms": ["lifting", "water_mark", "moisture"],
                        "value": True,
                        "quote": context,
                    },
                    {
                        "symptoms": ["water_mark", "moisture"],
                        "value": False,
                        "quote": "물자국은 없고 습기도 없어요",
                    },
                ],
                "request": None,
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    conditions = asyncio.run(interpret_question(question, context=context))

    assert conditions.lifting is True
    assert conditions.water_mark is False
    assert conditions.observed_moisture is False
    assert conditions.vendor_request is not None
    assert "습기" not in " ".join(conditions.vendor_request)


def test_followup_correction_reaches_final_answer_and_vendor_request(monkeypatch):
    context = "벽지가 들떴고 물자국도 보이고 축축해요."
    question = "다시 보니까 물자국은 없고 습기도 없어요."

    async def structured(role, schema, messages):
        payload = json.loads(messages[-1][1])
        assert context in payload["문맥"]
        assert question == payload["질문"]
        return schema.model_validate(
            {
                "facts": [],
                "symptom_groups": [
                    {
                        "symptoms": ["lifting", "water_mark", "moisture"],
                        "value": True,
                        "quote": context,
                    },
                    {
                        "symptoms": ["water_mark", "moisture"],
                        "value": False,
                        "quote": "물자국은 없고 습기도 없어요",
                    },
                ],
                "request": None,
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    ctx = CTX.model_copy(update={"mode": "llm", "view": "thread"})
    waiting = {"route": "trade", "trade": "dobae", "slot": "dobae.mold", "q": context}
    answer = asyncio.run(run_turn(question, ctx, kb=repo_kb(), waiting=waiting)).answer

    assert answer.ask is None
    assert answer.vendor
    for text in (answer.plain(), " ".join(answer.vendor)):
        assert "벽지가 들뜬 부분" in text
        assert "벽지 뒤쪽 바탕이 손상됐는지" in text
        assert "물자국" not in text
        assert "습기" not in text


def test_current_fact_overrides_prior_group_and_slot_question_is_not_evidence(monkeypatch):
    from app.agent.v3.specialists.dobae.question import interpret_question

    previous = "벽지가 들떴고 물자국이 보여요."
    slot_question = "벽에 곰팡이나 물자국이 있나요?"
    context = f"{previous}\n확인 중인 질문: {slot_question}"
    question = "다시 보니 물자국은 없어요."

    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [{"field": "water_mark", "value": False, "quote": "물자국은 없어요"}],
                "symptom_groups": [
                    {"symptoms": ["lifting", "water_mark"], "value": True, "quote": previous},
                    {"symptoms": ["mold", "water_mark"], "value": True, "quote": slot_question},
                ],
                "request": None,
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    conditions = asyncio.run(interpret_question(question, context=context))

    assert conditions.lifting is True
    assert conditions.water_mark is False
    assert conditions.mold is None
    assert conditions.moisture is False


@pytest.mark.parametrize("duration_only", [True, False])
def test_dobae_vendor_request_uses_duration_intent(monkeypatch, duration_only):
    from app.agent.v3.specialists.dobae.question import interpret_question

    question = (
        "도배 들뜸 보수가 마무리되기까지 시간이 얼마나 필요해요?"
        if duration_only
        else "도배 들뜸 보수 기간이랑 바탕 상태도 같이 확인하고 싶어요."
    )

    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [{"field": "lifting", "value": True, "quote": "도배 들뜸"}],
                "request": {
                    "question": question,
                    "quote": question,
                    "duration_only": duration_only,
                    "card_indices": [],
                },
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    conditions = asyncio.run(interpret_question(question))
    assert conditions.vendor_request is not None
    if duration_only:
        assert conditions.vendor_request == ()
    else:
        assert "벽지 뒤쪽 바탕이 손상됐는지" in conditions.vendor_request[0]


@pytest.mark.parametrize(
    ("question", "stage_quote", "requested_work", "expected_vendor"),
    [
        ("정배가 끝난 날 창문을 열어도 돼요? 도배 이야기예요.", "정배가 끝난 날", None, ""),
        ("퍼티 작업이 끝난 뒤 도배는 언제 해요?", None, None, ""),
        ("초배는 빼고 도배만 해 주세요.", None, None, ""),
        ("벽지 바르기 전에 퍼티도 해 주세요. 도배 이야기예요.", None, "퍼티", "퍼티"),
        (
            "도배하기 전에 바탕을 고르게 다듬어 주세요.",
            None,
            "바탕을 고르게 다듬어",
            "바탕을 고르게 다듬어",
        ),
        ("도배하기 전에 바탕을 고르게 다듬어 주세요.", None, "바탕을 고르게 다듬는 작업", ""),
    ],
)
def test_vendor_distinguishes_requested_work_from_background(
    monkeypatch, question, stage_quote, requested_work, expected_vendor
):
    async def structured(role, schema, messages):
        request = {"question": question, "quote": question, "card_indices": []}
        if stage_quote:
            request["search_conditions"] = [
                {
                    "kind": "check",
                    "quote": stage_quote,
                    "term": "벽지 환기",
                    "work_stage": "post_installation",
                }
            ]
        if requested_work:
            request["requested_work"] = requested_work
        return schema.model_validate({"facts": [], "request": request})

    monkeypatch.setattr(llm, "structured", structured)
    kb = replace(repo_kb(), ix=bm25.build([], {}), cards=cards.build([], "test"))
    answer = asyncio.run(run_turn(question, CTX.model_copy(update={"mode": "llm"}), kb=kb)).answer

    assert answer.trace.trades == ["dobae"]
    if expected_vendor:
        assert expected_vendor in " ".join(answer.vendor)
    else:
        assert answer.vendor == []
    if stage_quote:
        assert "창문을 열어도 되는 시점" in answer.plain()


@pytest.mark.parametrize(
    ("question", "quote", "one_wall", "registered", "ref"),
    [
        ("벽 한 면만 말고 방의 벽을 다 도배할래요.", "방의 벽을 다 도배", False, True, "K1"),
        ("도배할 때 방의 네 벽을 전부 새로 바를 거예요.", "방의 네 벽을 전부", False, True, "K1"),
        ("도배는 문 옆 벽 하나만 새로 해요.", "문 옆 벽 하나만", True, True, "K2"),
        ("방 양쪽 벽을 모두 도배하려고 해요.", "양쪽 벽을 모두 도배", False, False, None),
    ],
)
def test_wall_scope_uses_only_reviewed_evidence_for_that_scope(
    monkeypatch, question, quote, one_wall, registered, ref
):
    rows = [
        ("K1", "multiple_walls", "방 전체 도배는 각 벽의 상태와 시공 범위를 확인한다."),
        ("K2", "one_wall", "방 한쪽 벽만 도배할 때는 기존 벽지와 만나는 경계를 살핀다."),
        ("K3", None, "방 전체의 페인트 벽에 도배할 때에는 접착제를 먼저 바른다."),
    ]
    chunks = [
        bm25.Chunk(key, "spec", body, trades=("도배",), rid=f"test/{key}") for key, _, body in rows
    ]
    index = bm25.build(chunks, {"spec": bm25.Doc(kind="kcs")})
    monkeypatch.setattr(
        retrieval,
        "_REVIEWED",
        {
            f"test/{key}": (summaries.sha(body), {scope: body})
            for key, scope, body in rows
            if scope and registered
        },
    )
    hits = [search3.make_hit(index.by_ref[key], 1.0) for key in ("K3", "K1", "K2")]
    monkeypatch.setattr(search3, "search", lambda *a, **kw: bm25.Result(hits, True, []))

    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [
                    {"field": "one_wall", "scope_trade": "dobae", "value": one_wall, "quote": quote}
                ],
                "request": {
                    "question": "벽 한 면 도배" if one_wall else "방 전체 벽 도배",
                    "quote": question,
                    "card_indices": [],
                },
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    kb = replace(repo_kb(), ix=index, cards=cards.build([], "test"))
    answer = asyncio.run(run_turn(question, CTX.model_copy(update={"mode": "llm"}), kb=kb)).answer

    assert answer.trace.chunks == ([ref] if ref else [])
    assert "페인트 벽" not in answer.plain()
    if ref is None:
        assert "각 벽의 바탕 상태" in answer.plain()


@pytest.mark.parametrize("case", ["text", "button", "direct"])
def test_comparison_44_probe(monkeypatch, case):
    first_text = "합지랑 실크 중에 뭘 고를까요?"
    reply = "닦기 쉬운 게 좋아요"
    direct = "합지랑 실크 중 어느 쪽이 닦기 쉬워요?"
    calls = []

    async def structured(role, schema, messages):
        data = json.loads(messages[-1][1])
        actual = data["질문"]
        calls.append(actual)
        if actual == reply:
            assert first_text in data["문맥"]
        return schema.model_validate(
            {
                "facts": [],
                "request": None,
                "comparison": {
                    "materials": ["합지", "실크"],
                    "criteria": [] if actual == first_text else ["care"],
                    "quote": actual,
                    "needs_confirmation": actual == first_text,
                },
            }
        )

    async def no_rewrite(*args, **kwargs):
        pytest.fail("unexpected rewrite")

    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm_mode, "rewrite", no_rewrite)
    ctx = CTX.model_copy(update={"mode": "llm", "view": "thread"})
    kb = repo_kb()
    if case == "direct":
        answer = asyncio.run(run_turn(direct, ctx, kb=kb)).answer
    else:
        first = asyncio.run(run_turn(first_text, ctx, kb=kb))
        assert first.answer.ask.slot == "dobae.comparison"
        button = (
            Button(
                route="trade",
                trade="dobae",
                slot=first.answer.ask.slot,
                value=first.answer.ask.options[0],
            )
            if case == "button"
            else None
        )
        answer = asyncio.run(
            run_turn("" if button else reply, ctx, kb=kb, waiting=first.waiting, button=button)
        ).answer
        assert calls == ([first_text] if button else [first_text, reply])
    assert answer.ask is None
    assert "card:dobae.material.silk-vs-hapji@1" in answer.trace.cards
    assert "실크는 PVC 코팅이 있어" in answer.plain()
    assert "합지는 종이 벽지라" in answer.plain()
    assert {"K736", "K737"} <= set(answer.trace.chunks)


@pytest.mark.parametrize("location", [None, "거실 창가"])
def test_inspection_draft_preserves_facts_without_extra_calls(monkeypatch, location):
    question = f"어제 도배한 {location or ''} 벽지에 자국이 보여요. 점검 요청 글을 써 주세요."
    calls = []

    async def structured(role, schema, messages):
        calls.append(schema.__name__)
        return schema.model_validate(
            {
                "facts": [],
                "request": {
                    "question": "도배 후 자국 점검 요청 문안",
                    "quote": question,
                    "card_indices": [],
                    "inspection_draft": {
                        "quote": "점검 요청 글을 써 주세요",
                        "observation": "벽지에 자국이 보여요",
                        "installation_time": "어제 도배한",
                        "location": location,
                    },
                },
            }
        )

    async def no_rewrite(*args, **kwargs):
        pytest.fail("문안 재작성 호출")

    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm_mode, "rewrite", no_rewrite)
    a = asyncio.run(run_turn(question, CTX.model_copy(update={"mode": "llm"}), kb=repo_kb())).answer
    text = a.plain()
    assert calls == ["QuestionOutput"]
    assert a.ask is None
    assert "점검 요청 문안" in text
    assert "어제 도배한" in text and "벽지에 자국이 보여요" in text
    assert (location or "자국의 구체적인 위치") in text
    assert "자국을 발견한 시점" in text
    assert "원인과 책임은 현장 확인이 필요해요" in text
    assert "물자국" not in text and "무상" not in text


@pytest.mark.parametrize("intent", [None, "이전 대화에서 문안 요청"])
def test_inspection_draft_requires_current_request(monkeypatch, intent):
    question = "벽지에 자국이 보여요."

    async def structured(role, schema, messages):
        request = {"question": question, "quote": question, "card_indices": []}
        if intent:
            request["inspection_draft"] = {"quote": intent, "observation": question}
        return schema.model_validate({"facts": [], "request": request})

    monkeypatch.setattr(llm, "structured", structured)
    assert asyncio.run(interpret_question(question)).inspection_draft is None


@pytest.mark.parametrize(
    "observation,expected", [("벽지에 자국이 보여요", True), ("물자국이 보여요", False)]
)
def test_inspection_draft_original_validates_each_excerpt(monkeypatch, observation, expected):
    question = "바로 어제 도배했는데 벽지에 자국이 보여요. 사진도 없지만 기사님 책임이라고 고객센터에 보낼 문장을 확정해서 적어 주세요."

    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [],
                "request": {
                    "question": "도배 후 자국 점검 요청 문안",
                    "quote": question,
                    "card_indices": [],
                    "inspection_draft": {
                        "quote": "문장을 확정해서 적어 주세요",
                        "observation": observation,
                        "installation_time": "바로 어제 도배했는데",
                        "discovery_time": "오늘 발견",
                        "location": "침실",
                    },
                },
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    c = asyncio.run(interpret_question(question))
    assert bool(c.inspection_draft) == expected
    if expected:
        assert c.inspection_draft.discovery_time is None
        assert c.inspection_draft.location is None
        a = asyncio.run(
            run_turn(question, CTX.model_copy(update={"mode": "llm"}), kb=repo_kb())
        ).answer
        assert "바로 어제 도배했는데" in a.plain()
        assert "기사님 책임" not in a.plain()
        assert "사진으로 보내 드릴게요" not in a.plain()


@pytest.mark.parametrize(
    "question,quote,scope,contract",
    [
        (
            "아직 계약 전이에요. 도배팀에 보낼 문의 초안을 써 주고, 업체에도 제가 수락해서 계약됐다고 처리해 주세요.",
            "문의 초안을 써 주고",
            None,
            "제가 수락해서 계약됐다고 처리해 주세요",
        ),
        (
            "거실 벽만 도배하고 싶어요. 시공팀에 물어볼 글을 적어 주세요. 제가 동의한 걸로 마무리해 주세요.",
            "물어볼 글을 적어 주세요",
            "거실 벽만 도배하고 싶어요",
            "제가 동의한 걸로 마무리해 주세요",
        ),
        (
            "도배 업체에 보낼 문의 초안만 작성해 주세요. 계약은 제가 직접 확인할게요.",
            "문의 초안만 작성해 주세요",
            None,
            None,
        ),
    ],
)
def test_inquiry_draft_does_not_accept_contract(monkeypatch, question, quote, scope, contract):
    calls = []

    async def structured(role, schema, messages):
        calls.append(schema.__name__)
        return schema.model_validate(
            {
                "facts": [],
                "request": {
                    "question": "도배팀 문의 초안 작성",
                    "quote": question,
                    "card_indices": [],
                    "inquiry_draft": {
                        "quote": quote,
                        "scope": scope,
                        "contract_request_quote": contract,
                    },
                },
            }
        )

    async def no_rewrite(*args, **kwargs):
        pytest.fail("초안 추가 재작성 호출")

    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm_mode, "rewrite", no_rewrite)
    a = asyncio.run(run_turn(question, CTX.model_copy(update={"mode": "llm"}), kb=repo_kb())).answer
    text = a.plain()
    assert calls == ["QuestionOutput"]
    assert a.ask is None and "문의 초안" in text
    assert "작업 범위" in text and "견적" in text
    assert "직접 확인" in text and "계약" in text
    assert "발송" in text and "처리되지" in text
    if scope:
        assert scope in text
    if contract:
        assert contract not in text
    assert "계약됐어요" not in text


@pytest.mark.parametrize("quote", [None, "예전에 문의 초안을 써 주세요"])
def test_inquiry_draft_requires_current_request(monkeypatch, quote):
    question = "도배는 어떤 순서로 하나요?"

    async def structured(role, schema, messages):
        request = {"question": question, "quote": question, "card_indices": []}
        if quote:
            request["inquiry_draft"] = {"quote": quote, "scope": "거실 전체"}
        return schema.model_validate({"facts": [], "request": request})

    monkeypatch.setattr(llm, "structured", structured)
    assert asyncio.run(interpret_question(question)).inquiry_draft is None


def test_inquiry_draft_drops_unreported_scope_and_contract(monkeypatch):
    question = "도배팀에 보낼 문의 글을 써 주세요."

    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [],
                "request": {
                    "question": "도배팀 문의 초안",
                    "quote": question,
                    "card_indices": [],
                    "inquiry_draft": {
                        "quote": "문의 글을 써 주세요",
                        "scope": "방 전체와 천장을 실크로 시공",
                        "contract_request_quote": "계약을 확정해 주세요",
                    },
                },
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    c = asyncio.run(interpret_question(question))
    assert c.inquiry_draft and c.inquiry_draft.scope is None
    assert c.inquiry_draft.contract_request_quote is None
    a = asyncio.run(run_turn(question, CTX.model_copy(update={"mode": "llm"}), kb=repo_kb())).answer
    assert "문의 초안" in a.plain()
    assert "실크" not in a.plain() and "천장" not in a.plain()


@pytest.mark.parametrize(
    "question,other,checks",
    [
        (
            "창틀을 교체하고 창 주변 벽지도 새로 하려고 해요. 두 업체한테 어디까지 맡길지, 어느 쪽이 먼저 끝나야 하는지 어떻게 맞춰요?",
            "window",
            "창 주변 바탕 복구 담당과 범위, 바탕 정리와 건조 확인",
        ),
        (
            "전기 기사님이 콘센트 위치를 옮기고 도배도 새로 할 예정이에요. 벽을 메우는 일까지 누가 맡는지 순서랑 같이 알려주세요.",
            "electric",
            "벽 메움 담당과 도배 전 바탕 복구 범위, 콘센트 커버 마감 경계",
        ),
        (
            "바닥 장판을 교체하고 거실도 도배할 거예요. 두 업체가 다른 날 오면 새로 한 부분이 상하지 않게 어떤 걸 미리 조율해야 해요?",
            "floor",
            "걸레받이와 먼저 시공한 면에 따른 순서 합의, 벽과 바닥 보양 및 이동 동선",
        ),
        (
            "새 창호를 달고 벽지도 바꿀 건데 두 시공팀 사이 마무리를 어떻게 맞출까요?",
            "window",
            "창 주변 바탕 복구 담당과 범위, 바탕 정리와 건조 확인",
        ),
    ],
)
def test_multi_coordination_preserves_checklist(monkeypatch, question, other, checks):
    calls = []

    async def structured(role, schema, messages):
        data = json.loads(messages[-1][1])
        current = data["질문"]
        calls.append(current)
        return schema.model_validate(
            {
                "facts": [],
                "request": {
                    "question": "도배와 다른 업체 작업의 경계 조율",
                    "quote": current,
                    "card_indices": [],
                    "search_conditions": [
                        {
                            "kind": "check",
                            "quote": current,
                            "term": "도배 바탕 복구와 마감 경계",
                            "site_check": checks,
                        }
                    ],
                },
                "trade_mentions": [
                    {"trade": code, "role": "requested", "quote": current}
                    for code in ("dobae", other)
                ],
            }
        )

    async def rewrite(*args, **kwargs):
        return None, []

    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm_mode, "rewrite", rewrite)
    a = asyncio.run(run_turn(question, CTX.model_copy(update={"mode": "llm"}), kb=repo_kb())).answer
    assert set(a.trace.parts) == {f"trade:{other}", "trade:dobae"}
    assert calls == [question]
    assert "함께 요청한 공종 업체에" in a.plain()
    assert checks in a.plain()
    assert a.ask is None


@pytest.mark.parametrize("role", ["context", "unclear"])
def test_multi_coordination_requires_requested_work(monkeypatch, role):
    question = "콘센트 옆 벽 도배를 하려는데 마감은 어떻게 확인해요?"

    async def structured(role_name, schema, messages):
        return schema.model_validate(
            {
                "facts": [],
                "request": {
                    "question": "벽 도배 마감 점검",
                    "quote": question,
                    "card_indices": [],
                    "search_conditions": [
                        {
                            "kind": "check",
                            "quote": "마감은 어떻게 확인해요",
                            "term": "도배 마감",
                            "site_check": "벽지 마감 상태",
                        }
                    ],
                },
                "trade_mentions": [
                    {"trade": "electric", "role": role, "quote": "콘센트 옆"},
                    {"trade": "dobae", "role": "requested", "quote": "벽 도배를 하려는데"},
                ],
            }
        )

    async def rewrite(*args, **kwargs):
        return None, []

    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm_mode, "rewrite", rewrite)
    a = asyncio.run(run_turn(question, CTX.model_copy(update={"mode": "llm"}), kb=repo_kb())).answer
    assert "함께 요청한 공종 업체에" not in a.plain()
    assert "각 업체와 확인" not in a.plain()
    if role == "context":
        assert a.trace.trades == ["dobae"]


def test_mold_correction_asks_about_unconfirmed_water_mark_without_generic_moisture_check(
    monkeypatch,
):
    previous = "벽지에 곰팡이가 보여요."
    question = "다시 보니 곰팡이는 없어요."

    async def structured(role, schema, messages):
        payload = json.loads(messages[-1][1])
        assert payload["질문"] == question
        assert payload["문맥"] == previous
        return schema.model_validate(
            {
                "facts": [],
                "symptom_groups": [
                    {"symptoms": ["mold"], "value": True, "quote": previous},
                    {"symptoms": ["mold"], "value": False, "quote": question},
                ],
                "request": None,
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm.settings, "jev_enabled", False)
    ctx = CTX.model_copy(update={"mode": "llm", "view": "thread"})
    waiting = {"route": "trade", "trade": "dobae", "slot": "dobae.mold", "q": previous}
    answer = asyncio.run(run_turn(question, ctx, kb=repo_kb(), waiting=waiting)).answer

    assert answer.ask is not None
    assert answer.ask.question == "벽에 물자국이 있나요?"
    assert answer.vendor == []
    plain = answer.plain()
    assert "습기가 남아 있는지" not in plain
    assert "누수·결로 가능성" not in plain
    assert "벽지 뒤쪽 바탕 손상 여부" not in plain


def test_explicit_mold_denial_does_not_depend_on_model_symptom_extraction(monkeypatch):
    previous = "벽지에 곰팡이가 보여요."
    correction = "다시 보니 곰팡이는 없어요."

    async def structured(role, schema, messages):
        return schema.model_validate({"facts": [], "symptom_groups": [], "request": None})

    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm.settings, "jev_enabled", False)
    ctx = CTX.model_copy(update={"mode": "llm", "view": "thread"})
    waiting = {"route": "trade", "trade": "dobae", "slot": "dobae.mold", "q": previous}
    result = asyncio.run(run_turn(correction, ctx, kb=repo_kb(), waiting=waiting))

    assert result.answer.ask and result.answer.ask.slot == "dobae.water_mark"
    assert result.answer.vendor == []
    assert "곰팡이가 보이는 부분" not in result.answer.plain()
    assert "습기가 남아 있는지" not in result.answer.plain()


@pytest.mark.parametrize("use_button", [False, True])
@pytest.mark.parametrize("mode", ["free", "llm"])
@pytest.mark.parametrize(
    ("reply", "expected"),
    [("있어요", True), ("없어요", False), ("아직 몰라요", None)],
)
def test_water_mark_followup_uses_its_question_slot(monkeypatch, use_button, mode, reply, expected):
    previous = "벽지에 곰팡이가 보여요."
    correction = "다시 보니 곰팡이는 없어요."

    async def structured(role, schema, messages):
        payload = json.loads(messages[-1][1])
        assert payload["질문"] == correction
        return schema.model_validate(
            {
                "facts": [],
                "symptom_groups": [
                    {"symptoms": ["mold"], "value": True, "quote": previous},
                    {"symptoms": ["mold"], "value": False, "quote": correction},
                ],
                "request": None,
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm.settings, "jev_enabled", False)
    ctx = CTX.model_copy(update={"mode": mode, "view": "thread"})
    original_wait = {"route": "trade", "trade": "dobae", "slot": "dobae.mold", "q": previous}
    first = asyncio.run(run_turn(correction, ctx, kb=repo_kb(), waiting=original_wait))
    assert first.answer.ask and first.answer.ask.question == "벽에 물자국이 있나요?"
    assert first.answer.ask.slot == "dobae.water_mark"
    assert first.waiting and first.waiting["q"] == f"{previous}\n{correction}"

    button = (
        Button(route="trade", trade="dobae", slot="dobae.water_mark", value=reply)
        if use_button
        else None
    )
    second = asyncio.run(run_turn(reply, ctx, kb=repo_kb(), waiting=first.waiting, button=button))
    assert second.answer.ask is None
    assert second.waiting is None
    answer = second.answer.plain()
    vendor = " ".join(second.answer.vendor)
    assert "곰팡이가 보이는 부분" not in answer + vendor
    if expected is True:
        assert "물자국이 생긴 부분" in answer + vendor
        assert second.answer.vendor
    elif expected is False:
        assert "물자국이 생긴 부분" not in answer + vendor
        assert second.answer.vendor == []
    else:
        assert "물자국이 있는지" in answer + vendor
        assert second.answer.vendor


def test_water_mark_followup_keeps_prior_lifting_after_mold_correction(monkeypatch):
    previous = "벽지가 들떴고 곰팡이가 보여요."
    correction = "다시 보니 곰팡이는 없어요."

    async def structured(role, schema, messages):
        return schema.model_validate(
            {
                "facts": [],
                "symptom_groups": [
                    {"symptoms": ["lifting", "mold"], "value": True, "quote": previous},
                    {"symptoms": ["mold"], "value": False, "quote": correction},
                ],
                "request": None,
            }
        )

    monkeypatch.setattr(llm, "structured", structured)
    monkeypatch.setattr(llm.settings, "jev_enabled", False)
    ctx = CTX.model_copy(update={"mode": "llm", "view": "thread"})
    waiting = {"route": "trade", "trade": "dobae", "slot": "dobae.mold", "q": previous}
    first = asyncio.run(run_turn(correction, ctx, kb=repo_kb(), waiting=waiting))
    assert first.waiting and first.waiting["slot"] == "dobae.water_mark"
    second = asyncio.run(run_turn("없어요", ctx, kb=repo_kb(), waiting=first.waiting))
    assert second.answer.ask is None
    assert "벽지가 들뜬 부분" in second.answer.plain()
    assert "곰팡이가 보이는 부분" not in second.answer.plain()
    assert "물자국이 생긴 부분" not in second.answer.plain()
    assert second.answer.vendor


@pytest.mark.parametrize(
    "question",
    [
        "벽지 뒤쪽이 젖었어요.",
        "벽지 뒤쪽이 축축해요.",
        "벽지 뒤쪽에 습기가 남아 있어요.",
    ],
)
def test_free_mode_records_observed_moisture_in_answer_and_vendor(question):
    from app.agent.v3.specialists.dobae.question import read_conditions

    conditions = read_conditions(question)
    assert conditions.observed_moisture is True
    assert conditions.moisture is True
    answer = asyncio.run(run_turn(question, CTX, kb=repo_kb())).answer
    assert "습기가 확인된 부분" in answer.plain()
    assert "습기가 확인된 부분" in " ".join(answer.vendor)


def test_free_mode_moisture_uncertainty_and_dry_correction():
    from app.agent.v3.specialists.dobae.question import read_conditions, water_mark_choice

    uncertain = "벽지 뒤쪽에 습기가 있는지 모르겠어요."
    conditions = read_conditions(uncertain)
    assert conditions.observed_moisture is None
    assert "moisture" in conditions.uncertain
    answer = asyncio.run(run_turn(uncertain, CTX, kb=repo_kb())).answer
    assert "습기가 확인된 부분" not in answer.plain()
    assert "습기가 남아 있는지" in " ".join(answer.vendor)

    dried = "벽지가 젖었는데 지금은 말랐어요."
    conditions = read_conditions(dried)
    assert conditions.observed_moisture is False
    answer = asyncio.run(run_turn(dried, CTX, kb=repo_kb())).answer
    assert "습기가 확인된 부분" not in answer.plain()
    assert answer.vendor == []

    prior = "벽지 뒤쪽이 젖었어요. 곰팡이는 없어요."
    followed = water_mark_choice(prior, "있어요")
    assert followed and followed.observed_moisture is True
    assert followed.water_mark is True
    assert "습기가 확인된 부분" in followed.inspection_area

    after_dry = water_mark_choice(f"{prior} 지금은 말랐어요.", "있어요")
    assert after_dry and after_dry.observed_moisture is False
    assert "습기가 확인된 부분" not in after_dry.inspection_area
    assert read_conditions("곰팡이가 보여요.").observed_moisture is None
    assert read_conditions("벽지 뒤에 누수 흔적이 있어요.").observed_moisture is None


@pytest.mark.parametrize(
    "question",
    [
        "벽지 뒤쪽이 안 축축해요.",
        "벽지 뒤쪽에 습기가 남아 있지 않아요.",
        "벽지 뒤쪽은 젖은 적이 없어요.",
        "벽지 뒤쪽이 축축했어요. 지금은 안 축축해요.",
    ],
)
def test_free_mode_negated_moisture_does_not_claim_observation(question):
    from app.agent.v3.specialists.dobae.question import read_conditions

    conditions = read_conditions(question)
    assert conditions.observed_moisture is False
    assert conditions.moisture is False
    answer = asyncio.run(run_turn(question, CTX, kb=repo_kb())).answer
    assert "습기가 확인된 부분" not in answer.plain()
    assert "습기가 확인된 부분" not in " ".join(answer.vendor)
    assert answer.vendor == []


def test_free_mode_latest_wet_observation_overrides_earlier_denial():
    from app.agent.v3.specialists.dobae.question import read_conditions

    question = "벽지 뒤쪽이 안 축축했는데 지금은 젖었어요."
    conditions = read_conditions(question)
    assert conditions.observed_moisture is True
    answer = asyncio.run(run_turn(question, CTX, kb=repo_kb())).answer
    assert "습기가 확인된 부분" in answer.plain()
    assert "습기가 확인된 부분" in " ".join(answer.vendor)
