import asyncio
import json
import uuid
from datetime import date
from weakref import ref

import pytest

from app.knowledge import bm25, search3, search_diagnostics


def test_scopes_rebuilds_when_cached_index_is_different(monkeypatch):
    tags = {"도배": "dobae", "목공": "mokgong"}
    docs = {"doc": bm25.Doc(kind="kcs")}
    old = bm25.build([bm25.Chunk("K1", "doc", "바탕", trades=("도배",))], docs)
    current = bm25.build([bm25.Chunk("K1", "doc", "바탕", trades=("도배", "목공"))], docs)
    old_scopes = search3.scopes(old, tags)
    monkeypatch.setitem(search3._scope_cache, id(current), (ref(old), tags, old_scopes))

    assert search3.scopes(current, tags)["K1"] == frozenset({"dobae", "mokgong"})


def _index():
    docs = {
        "official": bm25.Doc(title="도배 안내", kind="official"),
        "blog": bm25.Doc(title="도배 후기", kind="blog"),
    }
    chunks = [
        bm25.Chunk(
            ref=f"K{i}",
            doc="blog" if i < 3 else "official",
            text="도배 벽지 준비 방법",
            trades=("도배",),
        )
        for i in range(1, 15)
    ]
    return bm25.build(chunks, docs)


@pytest.mark.parametrize("k", [0, 3, 8, 12])
def test_diagnostics_top10_preserves_actual_search_and_policy(k):
    ix = _index()
    kwargs = {
        "trades": ["dobae"],
        "tags": {"도배": "dobae"},
        "policy_text": "도배 안전",
    }
    expected = search3.search(ix, "도배 벽지", k=k, **kwargs)
    extended = search3.search(ix, "도배 벽지", k=10, **kwargs)
    assert len(extended.hits) == 10
    assert all(h.ref not in {"K1", "K2"} for h in extended.hits)

    observed = search_diagnostics.Diagnostics()
    token = search_diagnostics.active.set(observed)
    try:
        result = search3.search(ix, "도배 벽지", k=k, **kwargs)
    finally:
        search_diagnostics.active.reset(token)

    assert result == expected
    (search,) = observed.searches
    assert search.query == "도배 벽지"
    assert search.hits == result.hits[:3]
    assert search.top10 == extended.hits
    assert search.retained == {h.ref for h in result.hits}
    assert search.enough == result.enough
    assert search.trades == ("dobae",)
    assert search.actual_k == k
    assert search.elapsed_ms is not None and search.elapsed_ms >= 0

    # 담당의 후처리 정보만 바뀌고 원본 순위는 남는다.
    search.retained.clear()
    search.enough = False
    assert search.top10 == extended.hits
    assert result == expected


def test_empty_index_and_legacy_record_are_compatible():
    observed = search_diagnostics.Diagnostics()
    token = search_diagnostics.active.set(observed)
    try:
        empty = search3.search(bm25.build([], {}), "도배", tags={}, trades=["dobae"], k=8)
        assert search_diagnostics.record("기존 검색", empty) is empty
    finally:
        search_diagnostics.active.reset(token)

    search, legacy = observed.searches
    assert search.top10 == search.hits == []
    assert search.retained == set()
    assert search.enough is False
    assert search.actual_k == 8
    assert search.trades == ("dobae",)
    assert search.elapsed_ms is not None and search.elapsed_ms >= 0
    assert legacy.actual_k is None and legacy.elapsed_ms is None
    assert legacy.top10 == legacy.hits == []


def test_unobserved_search_skips_extra_hit_creation(monkeypatch):
    original = search3.make_hit
    made = []

    def make_hit(item, score):
        made.append(item.chunk.ref)
        return original(item, score)

    monkeypatch.setattr(search3, "make_hit", make_hit)
    result = search3.search(_index(), "도배 벽지", tags={}, k=3)
    assert made == [h.ref for h in result.hits]
    assert len(made) == 3


def test_decision_contexts_are_isolated_and_inactive_calls_are_ignored():
    search_diagnostics.record_decision("gate", {"route": "ask_back"})
    outer = search_diagnostics.Diagnostics()
    inner = search_diagnostics.Diagnostics()
    token = search_diagnostics.active.set(outer)
    try:
        search_diagnostics.record_decision("gate", {"route": "trade"})
        nested = search_diagnostics.active.set(inner)
        try:
            search_diagnostics.record_decision("gate", {"route": "guide"})
        finally:
            search_diagnostics.active.reset(nested)
        search_diagnostics.record_decision("gate", {"route": "multi"})
    finally:
        search_diagnostics.active.reset(token)
    assert outer.decisions == {"gate": [{"route": "trade"}, {"route": "multi"}]}
    assert inner.decisions == {"gate": [{"route": "guide"}]}


def test_ask_back_diagnostics_with_choices_are_json_serializable(monkeypatch):
    from app.agent.v3 import gate
    from app.agent.v3.answer import KB
    from app.agent.v3.schemas import Choice, GateResult, TurnContext
    from app.agent.v3.turn import run_turn
    from app.knowledge import cards

    choices = [Choice(text="공사 방법이 궁금해요", route="trade", trade="dobae")]
    monkeypatch.setattr(
        gate, "gate", lambda *args, **kwargs: GateResult(route="ask_back", candidates=choices)
    )
    observed = search_diagnostics.Diagnostics()
    token = search_diagnostics.active.set(observed)
    try:
        result = asyncio.run(
            run_turn(
                "무엇부터 확인하나요?",
                TurnContext(user_id=uuid.uuid4(), today=date(2026, 12, 3)),
                kb=KB(ix=bm25.build([], {}), cards=cards.default()),
            )
        )
    finally:
        search_diagnostics.active.reset(token)

    analysis = json.loads(json.dumps(observed.analysis, ensure_ascii=False))
    assert analysis["decisions"]["gate"][0]["candidate_codes"] == [
        choice.model_dump(mode="json") for choice in choices
    ]
    assert result.answer.cards[0].choices == choices
