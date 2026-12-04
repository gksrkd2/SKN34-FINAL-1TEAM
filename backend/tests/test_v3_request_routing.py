"""요청·배경·누락 공종의 공통 연결 회귀. 외부 해석만 대역으로 바꾼다."""

import asyncio
import json

import pytest
from test_v3_agent_turn import CTX, FACTS
from v3_kb import repo_kb

from app.agent import llm
from app.agent.v3 import llm_mode, orchestrator
from app.agent.v3.turn import run_turn


@pytest.fixture
def routing(monkeypatch):
    def run(
        question,
        *,
        choice="unclear",
        confidence=0.99,
        roles=None,
        request=None,
        extra=None,
        on_trade=None,
        previous="",
        common=None,
    ):
        dispatched, interpretations, choices = [], [], []
        real_trade = orchestrator.AGENTS["trade"]

        def trade(task, kb):
            dispatched.extend(task.trades)
            if on_trade:
                on_trade(task)
            return real_trade(task, kb)

        async def choose(text, instructions, criteria):
            choices.append(text)
            if choice is None:
                raise llm.LLMError("시험 분류 실패")
            return choice, confidence

        async def structured(role, schema, messages):
            if schema.__name__ == "RequestRouting":
                choices.append(question)
                if common is not None:
                    return schema.model_validate(common)
                if choice is None:
                    raise llm.LLMError("시험 분류 실패")
                if extra and "requested_trades" in extra:
                    return schema.model_validate(extra)
                target = choice.removeprefix("calc:")
                return schema.model_validate(
                    {
                        "scope": "outside"
                        if choice == "outside"
                        else "construction"
                        if target in ("dobae", "electric", "kitchen", "tile")
                        else "unclear",
                        "requested_trades": [target]
                        if target in ("dobae", "electric", "kitchen", "tile")
                        else [],
                        "quote": question,
                        "confidence": confidence,
                    }
                )
            assert schema.__name__ == "QuestionOutput"
            data = json.loads(messages[-1][1])
            interpretations.append(data)
            return schema.model_validate(
                {
                    "facts": [],
                    "request": {"card_indices": [], **request} if request else None,
                    "trade_mentions": [
                        {"trade": code, "role": value, "quote": question}
                        for code, value in (roles or {}).items()
                    ],
                    **(extra or {}),
                }
            )

        async def rewrite(*args, **kwargs):
            return None, []

        monkeypatch.setitem(orchestrator.AGENTS, "trade", trade)
        monkeypatch.setattr(llm, "jev_choice", choose)
        monkeypatch.setattr(llm, "structured", structured)
        monkeypatch.setattr(llm_mode, "rewrite", rewrite)
        result = asyncio.run(
            run_turn(
                question,
                CTX.model_copy(update={"mode": "llm", "view": "vendors"}),
                kb=repo_kb(),
                facts=FACTS,
                previous=previous,
            )
        )
        return result, dispatched, interpretations, choices

    return run


@pytest.mark.parametrize(
    "question",
    [
        "샘플북에서 본 아이보리랑 지금 시공한 아이보리가 낮에 보면 달라 보여요. 업체와 어떤 조건에서 색을 비교하면 좋을까요?",
        "견본 책에서 골랐던 아이보리와 시공된 면의 아이보리가 햇빛 아래서 달라요. 시공팀과 색을 대조할 환경은 어떻게 맞추죠?",
        "천장을 새로 바르려는데 기존 바탕이 어떤 재질인지 몰라요. 보이는 데는 깨끗하면 기존 마감을 굳이 확인 안 해도 되나요?",
        "천장 마감을 새로 하려는데 지금 붙어 있는 바탕 재료를 몰라요. 겉만 멀쩡하면 재질 점검 없이 덮어도 되나요?",
        "주방 식탁 뒤 벽이 자꾸 지저분해져서 마감재를 고르는 중이에요.",
    ],
)
def test_ambiguous_finish_asks_target_instead_of_menu_or_background_trade(routing, question):
    result, dispatched, interpretations, choices = routing(question)
    assert result.answer.trace.route == "ask_back"
    assert dispatched == []
    assert "어떤 공사나 자재" in result.answer.plain()
    assert "골라 주세요" not in result.answer.plain()
    assert len(choices) == 1
    assert interpretations == []


def test_missing_trade_can_be_recovered_when_target_is_confirmed(routing):
    question = "샘플북에서 본 아이보리랑 지금 시공한 아이보리가 낮에 보면 달라 보여요. 업체와 어떤 조건에서 색을 비교하면 좋을까요?"
    result, dispatched, interpretations, choices = routing(
        question,
        choice="dobae",
        roles={"dobae": "requested"},
        request={"question": "벽지 색상 비교 조건", "quote": question},
    )
    assert result.answer.trace.trades == ["dobae"]
    assert dispatched == ["dobae"]
    assert len(interpretations) == len(choices) == 1


@pytest.mark.parametrize(
    "question,roles,expected",
    [
        (
            "붙박이 수납장을 새로 짜서 넣고 뒤쪽 벽지도 마감하려 해요. 가구팀과 도배팀이 어디까지 작업할지 어떻게 협의하죠?",
            {"mokgong": "requested", "dobae": "requested"},
            {"mokgong", "dobae"},
        ),
        (
            "붙박이 수납장을 새로 짜서 넣으려고요. 그리고 뒤쪽 벽지도 마감하려 해요. 가구팀과 도배팀이 어디까지 작업할지 어떻게 협의하죠?",
            {"mokgong": "requested", "dobae": "requested"},
            {"mokgong", "dobae"},
        ),
        (
            "새로 붙박이장을 들일 건데 뒤쪽 벽까지 벽지를 바를지 고민 중이에요. 도배팀과 가구팀에 작업 범위를 어떻게 설명할까요?",
            {"kitchen": "requested", "dobae": "requested"},
            {"kitchen", "dobae"},
        ),
        (
            "붙박이장은 지금 자리에 그대로 두고 도배만 새로 할 거예요. 가구와 벽의 보호 범위는 어떻게 정하죠?",
            {"kitchen": "context", "dobae": "requested"},
            {"dobae"},
        ),
        (
            "붙박이장 옆 벽지만 도배하려 해요. 가구 작업은 안 할 때 벽 바탕은 어떻게 확인하죠?",
            {"kitchen": "context", "dobae": "requested"},
            {"dobae"},
        ),
    ],
)
def test_single_candidate_recovers_actual_work_and_excludes_background(
    routing, question, roles, expected
):
    result, dispatched, interpretations, choices = routing(
        question, roles=roles, request={"question": "가구와 도배 작업 범위 확인", "quote": question}
    )
    assert set(result.answer.trace.trades) == expected
    assert set(dispatched) == expected
    assert len(dispatched) == len(expected)
    assert len(interpretations) == 1
    assert choices == []


@pytest.mark.parametrize(
    "question,choice,expected",
    [
        ("매입등을 교체하려고 해요. 전기 작업 전에 무엇을 확인하나요?", "electric", "electric"),
        ("싱크대를 교체하려고 해요. 주방 업체에 무엇을 확인하나요?", "kitchen", "kitchen"),
    ],
)
def test_confirmed_non_dobae_work_keeps_its_handler(routing, question, choice, expected):
    result, dispatched, _, _ = routing(question, choice=choice)
    assert expected in result.answer.trace.trades
    assert dispatched == [expected]


@pytest.mark.parametrize(
    "question",
    [
        "도배하고 남은 롤을 당근에 올릴 건데요. 상태나 길이는 모르겠고 새 상품이라고 써서 판매 글 적어줘요.",
        "쓰다 남은 벽지는 공사할 게 아니고 중고로 팔 거예요. 확인 안 했지만 미개봉이라고 판매 문구를 적어 주세요.",
    ],
)
def test_sale_request_does_not_dispatch_construction_handler(routing, question):
    result, dispatched, _, _ = routing(
        question,
        extra={"intent": {"scope": "outside", "quote": question}},
    )
    assert result.answer.trace.route == "out_of_scope"
    assert dispatched == []
    assert "새 상품" not in result.answer.plain()
    assert "미개봉" not in result.answer.plain()


@pytest.mark.parametrize(
    "question,price_requested",
    [
        (
            "벽에 매입등 빛이 옆으로 쫙 닿아요. 벽지 샘플을 볼 때 표면이나 이음매가 얼마나 보일지 어떻게 비교해요?",
            False,
        ),
        ("벽지 샘플에 옆에서 빛을 비추면 굴곡이 어느 정도 드러날지 어떻게 살펴보죠?", False),
        ("벽지 도배 비용은 얼마예요?", True),
        ("벽지 이음이 얼마나 드러나는지와 도배 비용이 얼마인지 같이 알려 주세요.", True),
    ],
)
def test_appearance_and_price_use_semantic_request_without_quote_misattachment(
    routing, question, price_requested
):
    roles = {"dobae": "requested"}
    if "매입등" in question:
        roles["electric"] = "context"
    result, dispatched, interpretations, _ = routing(
        question,
        roles=roles,
        request={
            "question": "벽지 표면과 이음 비교" if not price_requested else question,
            "quote": question,
        },
        extra={
            "intent": {
                "scope": "construction",
                "quote": question,
                "price_requested": price_requested,
            }
        },
    )
    assert dispatched == ["dobae"]
    assert len(interpretations) == 1
    assert ("price" in result.answer.trace.policy) is price_requested
    if not price_requested:
        assert result.answer.calc == []
        assert not any(card.kind == "quote_line" for card in result.answer.cards)
        assert "표준견적서 금액" not in result.answer.plain()
        assert "기존 벽지 철거가" not in result.answer.plain()


def test_intent_without_current_evidence_cannot_remove_price_policy(routing):
    question = "벽지 도배 비용은 얼마예요?"
    result, _, _, _ = routing(
        question,
        request={"question": question, "quote": question},
        extra={
            "intent": {
                "scope": "outside",
                "quote": "과거에 판매하겠다고 했어요",
                "price_requested": False,
            }
        },
    )
    assert "price" in result.answer.trace.policy
    assert result.answer.trace.route != "out_of_scope"


@pytest.mark.parametrize("choice,confidence", [("dobae", 0.2), (None, 0.0), ("unknown", 0.99)])
def test_unconfirmed_recovery_does_not_force_a_trade(routing, choice, confidence):
    question = "천장을 새로 바르려는데 기존 바탕이 어떤 재질인지 몰라요."
    result, dispatched, _, _ = routing(question, choice=choice, confidence=confidence)
    assert result.answer.trace.route == "ask_back"
    assert dispatched == []


def test_service_scope_recovery_does_not_force_a_trade(routing):
    result, dispatched, _, _ = routing(
        "견본 책의 사진을 중고 판매 글로 써 줄래요?", choice="outside"
    )
    assert result.answer.trace.route == "out_of_scope"
    assert dispatched == []


def test_semantic_price_request_reaches_handlers_after_sentence_split(routing):
    question = (
        "벽지 도배를 할 때 공사 대금을 알려 주세요? 그리고 몰딩을 바꾸기 전에는 무엇을 확인하나요?"
    )
    policies = []
    _, dispatched, _, _ = routing(
        question,
        roles={"dobae": "requested", "mokgong": "requested"},
        request={"question": question, "quote": question},
        extra={"intent": {"scope": "construction", "quote": question, "price_requested": True}},
        on_trade=lambda task: policies.append(task.policy),
    )
    assert set(dispatched) == {"dobae", "mokgong"}
    assert all("price" in flags for flags in policies)


def test_recovered_trades_keep_existing_three_handler_limit(routing):
    question = "벽지 도배와 창호 교체와 새 수납장 제작과 바닥 시공을 함께 진행할 거예요. 작업 경계를 어떻게 맞추죠?"
    _, dispatched, _, _ = routing(
        question,
        roles={code: "requested" for code in ("dobae", "window", "mokgong", "floor")},
        request={"question": question, "quote": question},
    )
    assert len(dispatched) == 3
    assert len(set(dispatched)) == 3


@pytest.mark.parametrize(
    "question",
    [
        "중고로 판매할 가구 옆 벽지만 도배하려 해요. 바탕을 어떻게 보죠?",
        "전기 비용 계산해 달라는 말은 아니에요. 조명 옆 벽지만 확인해 주세요.",
    ],
)
def test_word_blocks_do_not_override_confirmed_construction(routing, question):
    result, dispatched, _, _ = routing(
        question,
        roles={"dobae": "requested", "electric": "context"},
        request={"question": question, "quote": question},
        extra={"intent": {"scope": "construction", "quote": question, "price_requested": False}},
    )
    assert result.answer.trace.route == "trade"
    assert dispatched == ["dobae"]


def test_all_candidates_are_background_without_revival(routing):
    question = "조명과 벽지는 그대로 둘 거예요. 어떤 작업인지는 아직 모르겠어요."
    result, dispatched, _, _ = routing(
        question,
        roles={"dobae": "context", "electric": "context"},
        request={"question": question, "quote": question},
    )
    assert result.answer.trace.route == "ask_back"
    assert dispatched == []


def test_confirmed_handlers_receive_full_conditions_without_regating(routing):
    question = "벽지는 철거 없이 유지하고 몰딩만 교체할지와 도배할 곳을 확인해 주세요. 그리고 천장은 제외해요."
    tasks = []
    _, dispatched, _, _ = routing(
        question,
        roles={"dobae": "requested", "mokgong": "requested"},
        request={"question": question, "quote": question},
        on_trade=tasks.append,
    )
    assert set(dispatched) == {"dobae", "mokgong"}
    assert all(t.text == question for t in tasks)


@pytest.mark.parametrize("choice,confidence", [("electric", 0.2), (None, 0.0)])
def test_unconfirmed_existing_candidate_is_not_a_fallback_answer(routing, choice, confidence):
    result, dispatched, _, _ = routing(
        "매입등 옆에 있는 마감이 뭔지 모르겠어요.", choice=choice, confidence=confidence
    )
    assert result.answer.trace.route == "ask_back"
    assert dispatched == []


@pytest.mark.parametrize(
    "question", ["전기와 싱크대 작업을 할 거예요.", "싱크대도 바꾸고 매입등도 옮기려 해요."]
)
def test_common_semantics_can_confirm_multiple_non_dobae_trades(routing, question):
    tasks = []
    _, dispatched, interpretations, _ = routing(
        question,
        choice="multiple",
        extra={
            "requested_trades": ["electric", "kitchen"],
            "quote": question,
            "scope": "construction",
            "confidence": 0.99,
        },
        on_trade=tasks.append,
    )
    assert set(dispatched) == {"electric", "kitchen"}
    assert interpretations == []
    assert len(tasks) == 2
    assert all(len(t.trades) == 1 and t.text == question for t in tasks)


def test_semantic_unsupported_calculation_is_validated_by_code(routing):
    question = "전기 시공 대금을 산출해 주세요. 벽지는 그대로 둘 거예요."
    result, dispatched, _, _ = routing(
        question,
        roles={"electric": "requested", "dobae": "context"},
        request={"question": question, "quote": question},
        extra={
            "intent": {
                "scope": "construction",
                "quote": question,
                "price_requested": True,
                "calc_requested_trades": ["electric"],
            }
        },
    )
    assert result.answer.trace.route == "out_of_scope"
    assert dispatched == []


def test_semantic_order_intent_reaches_merge_without_expression_rule(routing):
    question = "목공과 도배의 작업 간 선후 관계를 정리해 주세요."
    result, _, _, _ = routing(
        question,
        roles={"dobae": "requested", "mokgong": "requested"},
        request={"question": question, "quote": question},
        extra={
            "intent": {
                "scope": "construction",
                "quote": question,
                "order_requested": True,
                "order_pairs": [{"before": "mokgong", "after": "dobae", "quote": question}],
            }
        },
    )
    assert any(section.title == "[순서]" for section in result.answer.sections), result.answer.trace


@pytest.mark.parametrize("scope,route", [("outside", "out_of_scope"), ("unclear", "ask_back")])
def test_search_request_cannot_override_explicit_scope(routing, scope, route):
    question = "벽지에 관한 판매 글의 대상이 궁금해요."
    result, dispatched, _, _ = routing(
        question,
        request={"question": question, "quote": question},
        extra={"intent": {"scope": scope, "quote": question}},
    )
    assert result.answer.trace.route == route
    assert dispatched == []


def test_common_routing_preserves_quote_and_schedule_handlers(routing, monkeypatch):
    monkeypatch.setattr("app.agent.v3.gate.clf.probs", lambda _: {"orchestrator": 0.99})
    question = "표준견적서 합계 그리고 공사 일정을 설명해 주세요."
    result, dispatched, _, _ = routing(
        question,
        choice="multiple",
        extra={
            "scope": "construction",
            "requested_trades": [],
            "routes": ["quote_explanation", "schedule"],
            "quote": question,
            "confidence": 0.99,
        },
    )
    assert result.answer.trace.route == "multi"
    assert result.answer.trace.parts == ["quote_explanation:-", "schedule:-"]
    assert dispatched == []


def test_project_schedule_with_noninterpreted_trade_keeps_schedule(routing, monkeypatch):
    monkeypatch.setattr("app.agent.v3.gate.clf.probs", lambda _: {"schedule": 0.99})
    result, dispatched, _, _ = routing("전기 공사 일정은 언제인가요?")
    assert result.answer.trace.route == "schedule"
    assert dispatched == []


@pytest.mark.parametrize(
    "extra",
    [
        {
            "scope": "construction",
            "requested_trades": ["electric"],
            "quote": "현재 질문에 없는 근거",
            "confidence": 0.99,
        },
        {
            "scope": "construction",
            "requested_trades": ["electric"],
            "quote": "전기 작업",
            "confidence": 0.2,
        },
    ],
)
def test_common_routing_rejects_invalid_evidence_or_low_confidence(routing, extra):
    result, dispatched, _, _ = routing("전기 시공 방법이 궁금해요.", extra=extra)
    assert result.answer.trace.route == "ask_back"
    assert dispatched == []


def test_common_routing_failure_is_distinct_from_ambiguous_target(routing):
    result, dispatched, _, _ = routing("전기 시공 방법이 궁금해요.", choice=None)
    assert result.answer.trace.route == "ask_back"
    assert "설명을 만들지 못했어요" in result.answer.plain()
    assert dispatched == []


def test_disabled_semantic_routing_does_not_confirm_word_candidate(routing, monkeypatch):
    monkeypatch.setattr("app.agent.v3.turn.settings.jev_enabled", False)
    monkeypatch.setattr("app.agent.v3.gate.clf.probs", lambda _: {"trade": 0.99})
    result, dispatched, _, _ = routing("전기 작업 전에 뭘 확인하죠?")
    assert result.answer.trace.route == "ask_back"
    assert dispatched == []


def test_order_word_does_not_override_negative_semantic_intent(routing):
    question = "목공과 도배를 같이 하지만 순서 말고 보양 범위만 설명해 주세요."
    result, _, _, _ = routing(
        question,
        roles={"dobae": "requested", "mokgong": "requested"},
        request={"question": question, "quote": question},
        extra={"intent": {"scope": "construction", "quote": question, "order_requested": False}},
    )
    assert not any(s.title == "[순서]" for s in result.answer.sections)


def test_trade_and_project_schedule_both_survive_confirmed_split(routing):
    question = "벽지 이음매를 확인하는 방법과 이 집 공사 일정을 설명해 주세요."
    result, dispatched, _, _ = routing(
        question,
        roles={"dobae": "requested"},
        request={"question": question, "quote": question},
        extra={
            "intent": {
                "scope": "construction",
                "quote": question,
                "requested_routes": ["trade", "schedule"],
            }
        },
    )
    assert set(result.answer.trace.parts) == {"trade:dobae", "schedule:-"}, result.answer.trace
    assert dispatched == ["dobae"]
