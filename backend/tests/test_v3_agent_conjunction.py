"""공종 사이의 와/과 연결이 관문과 무료 턴까지 이어지는지 확인한다."""

import asyncio
import uuid
from datetime import date
from types import SimpleNamespace

import pytest

from app.agent.v3 import gate as gate_mod
from app.agent.v3 import orchestrator
from app.agent.v3.answer import Part
from app.agent.v3.schemas import Section, Sentence, TurnContext
from app.agent.v3.turn import run_turn


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("목공과 도배는 어떤 순서로 진행해요?", ["mokgong", "dobae"]),
        ("도배와 목공은 어떤 순서로 진행해요?", ["dobae", "mokgong"]),
        ("목공하고 도배는 어떤 순서로 진행해요?", ["mokgong", "dobae"]),
    ],
)
def test_trade_conjunction_routes_both_trades_to_multi(monkeypatch, question, expected):
    monkeypatch.setattr(gate_mod.clf, "probs", lambda _text: {"trade": 0.99})

    result = gate_mod.gate(question)

    assert result.route == "multi"
    assert result.trades == expected


@pytest.mark.parametrize("word", ["과정", "와인"])
def test_join_does_not_match_wa_gwa_inside_words(word):
    assert gate_mod.JOIN.search(word) is None


@pytest.mark.parametrize(
    "question",
    [
        "목공과 도배는 어떤 순서로 진행해요?",
        "도배와 목공은 어떤 순서로 진행해요?",
    ],
)
def test_free_turn_keeps_both_trade_parts_and_adds_order(monkeypatch, question):
    monkeypatch.setattr(gate_mod.clf, "probs", lambda _text: {"trade": 0.99})
    called = []

    def answer_trade(task, _kb):
        trade = task.trades[0]
        called.append((trade, task.text))
        part = Part(route="trade", trade=trade)
        part.sections.append(
            Section(
                title=f"[{trade}]",
                sentences=[Sentence(text=f"{trade} 상담 내용을 확인했어요.")],
                source="template",
                route="trade",
                trade=trade,
            )
        )
        return part

    monkeypatch.setitem(orchestrator.AGENTS, "trade", answer_trade)
    kb = SimpleNamespace(
        cards=SimpleNamespace(version="test"),
        ix=SimpleNamespace(by_ref={}),
        interpretations={},
    )
    ctx = TurnContext(user_id=uuid.uuid4(), today=date(2026, 12, 2), mode="free")

    result = asyncio.run(run_turn(question, ctx, kb=kb))

    assert result.answer.trace.route == "multi"
    assert set(result.answer.trace.parts) == {"trade:mokgong", "trade:dobae"}
    assert {trade for trade, _ in called} == {"mokgong", "dobae"}
    assigned = dict(called)
    assert "목공" in assigned["mokgong"] and "도배" not in assigned["mokgong"]
    assert "도배" in assigned["dobae"] and "목공" not in assigned["dobae"]
    order = next(section for section in result.answer.sections if section.title == "[순서]")
    assert order.sentences[0].text == "목공이 끝난 뒤 도배해요."
    assert "rule:plan-order" in order.sentences[0].cites
