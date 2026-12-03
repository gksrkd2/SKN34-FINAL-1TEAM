"""공종 담당 도구(agent_desk)와 바닥 범위 검사(specialists/floor/tools.py): 칸 검사 · 결과 모양 · 가림. DB · LLM 호출 없이 검증한다."""

import json
import uuid
from datetime import date

from v3_kb import repo_kb

from app.agent.v3 import agent_desk
from app.agent.v3.answer import Task
from app.agent.v3.schemas import (
    PlanBlockFact,
    PlanFacts,
    ProjectFacts,
    StandardFacts,
    StandardLineFact,
    TurnContext,
)
from app.agent.v3.specialists.floor import desk, retrieval, tools

TODAY = date(2026, 11, 26)


def _task(text="강마루랑 강화마루 차이가 뭐예요?", facts=None, **kw) -> Task:
    ctx = TurnContext(user_id=uuid.uuid4(), project_id=uuid.uuid4(), today=TODAY)
    return Task(text=text, route="trade", trades=["floor"], policy=[], ctx=ctx, facts=facts, **kw)


def _state(which=desk.FLOOR):
    return agent_desk.State(which)


def _call(name, args, task=None, st=None):
    st = st or _state()
    out = agent_desk.call(name, args, task or _task(), repo_kb(), st)
    return out, json.loads(out.content), st


def test_defs_match_runners_and_close_extra_fields():
    names = [d["name"] for d in agent_desk.defs(desk.FLOOR)]
    assert names == list(agent_desk.RUN)
    for d in agent_desk.defs(desk.FLOOR):
        assert d["parameters"]["additionalProperties"] is False
        assert "project_id" not in json.dumps(d) and "user_id" not in json.dumps(d)
    ask = next(d for d in agent_desk.defs(desk.FLOOR) if d["name"] == "ask_customer")
    assert ask["parameters"]["properties"]["slot"]["enum"][0] == "floor.kind"
    hand = next(d for d in agent_desk.defs(desk.FLOOR) if d["name"] == "handoff")
    assert "floor" not in hand["parameters"]["properties"]["trade"]["enum"]
    assert "tile" in hand["parameters"]["properties"]["trade"]["enum"]


def test_unknown_tool_and_extra_fields_are_refused():
    out, body, _ = _call("save_quote", {})
    assert not out.ok and body["error"]
    # 공사 번호 · 사용자를 칸으로 넣어 남의 공사를 읽으려 해도 실행하지 않는다
    out, body, _ = _call("project_facts", {"project_id": str(uuid.uuid4())})
    assert not out.ok and body["error"] == "정해 둔 칸만 넣어요"
    out, _, _ = _call("search_knowledge", "강마루")
    assert not out.ok


def test_search_knowledge_returns_data_with_refs_and_masks():
    out, body, st = _call("search_knowledge", {"query": "강마루 강화마루 차이 010-1234-5678"})
    assert out.ok and body["note"] == agent_desk.DATA_NOTE
    assert 0 < len(body["data"]) <= 8 + 2  # 조각 8 + 답 카드 2
    assert set(st.hits) | set(st.cards) == {d["ref"] for d in body["data"]}
    assert all(len(d["text"]) <= agent_desk.HIT_TEXT for d in body["data"])
    assert "010-1234-5678" not in out.content
    out, body, _ = _call("search_knowledge", {"query": "  "})
    assert not out.ok


def test_project_facts_without_and_with_project():
    _, body, _ = _call("project_facts", {})
    assert body["project"] is None
    facts = ProjectFacts(area_m2=84.9, area_basis="exclusive", living="living", trades=["dobae", "floor"],
                         brief={"floor.kind": "마루", "dobae.grade": "실크"})  # fmt: skip
    _, body, _ = _call(
        "project_facts", {}, _task(facts=facts, slot="floor.remove", value="걷어내요")
    )
    p = body["project"]
    assert p["area_m2"] == 84.9 and p["area_basis"] == "전용" and p["living"] == "살면서 공사"
    assert p["trades"] == ["도배", "바닥"]
    assert p["floor"] == {"floor.kind": "마루", "floor.remove": "걷어내요"}  # 바닥 칸만


def test_floor_estimate_without_area_has_no_numbers():
    _, body, st = _call("floor_estimate", {})
    assert body["quotes"] == agent_desk.NO_CALC and body["plan"] == agent_desk.NO_CALC
    assert "order" not in body  # 도배 · 바닥 순서는 계산 엔진에 종류별 순서가 생기면 붙여요
    assert st.calc_refs == []


def test_floor_estimate_copies_engine_lines_and_blocks_only():
    facts = ProjectFacts(
        standard=StandardFacts(
            total=1_000_000, supply=909_091, vat=90_909,
            lines=[
                StandardLineFact(key="dobae_silk", name="실크벽지", state="included", trade="dobae"),
                StandardLineFact(key="floor_kang", name="강마루", state="included", qty=25.0,
                                 unit="평", unit_price=120_000, amount=3_000_000, trade="floor"),
            ],
        ),
        plan=PlanFacts(start=TODAY, end=TODAY, work_days=1, blocks=[
            PlanBlockFact(trade="floor", ko="바닥", start=TODAY, end=TODAY),
            PlanBlockFact(trade="dobae", ko="도배", start=TODAY, end=TODAY),
        ]),
    )  # fmt: skip
    _, body, st = _call("floor_estimate", {}, _task(facts=facts))
    assert [ln["ref"] for ln in body["lines"]] == ["standard.lines.floor_kang"]
    assert body["lines"][0]["amount"] == 3_000_000
    assert body["plan"] == [{"start": "2026-11-26", "end": "2026-11-26"}]
    assert st.calc_refs == ["standard.lines.floor_kang"]


def test_ask_customer_only_known_empty_slot_once():
    out, _, _ = _call("ask_customer", {"slot": "dobae.grade"})
    assert not out.ok
    out, body, st = _call("ask_customer", {"slot": "floor.kind"})
    assert out.ok and out.end_turn and body == {"asked": "floor.kind"}
    assert st.ask.slot == "floor.kind" and st.ask.options[-1] == "아직 몰라요"
    out, _, _ = _call("ask_customer", {"slot": "floor.remove"}, st=st)
    assert not out.ok  # 한 턴에 한 칸
    out, _, _ = _call(
        "ask_customer", {"slot": "floor.kind"}, _task(slot="floor.kind", value="마루")
    )
    assert not out.ok  # 방금 답한 칸
    task = _task(facts=ProjectFacts(brief={"floor.kind": "장판"}))
    out, _, _ = _call("ask_customer", {"slot": "floor.kind"}, task)
    assert not out.ok  # 모은 조건에 있는 칸


def test_ask_customer_not_again_on_slot_answer_turn():
    # 칸 답을 받은 턴에 다른 칸을 또 물으면 원래 질문을 잃고 칸을 번갈아 물을 수 있어요
    out, body, _ = _call(
        "ask_customer", {"slot": "floor.maru_type"}, _task(slot="floor.kind", value="마루")
    )
    assert not out.ok and "error" in body


def test_wrong_type_args_are_refused_not_raised():
    for name, args in (("ask_customer", {"slot": ["floor.kind"]}),
                       ("ask_customer", {"slot": {"k": 1}}),
                       ("handoff", {"trade": ["dobae"]})):  # fmt: skip
        out, body, _ = _call(name, args)
        assert not out.ok and "error" in body


def test_floor_estimate_twice_keeps_one_calc_ref():
    facts = ProjectFacts(
        standard=StandardFacts(total=1, supply=1, vat=0, lines=[
            StandardLineFact(key="floor_kang", name="강마루", state="included", qty=1.0,
                             unit="평", unit_price=1, amount=1, trade="floor"),
        ]),
    )  # fmt: skip
    task, st = _task(facts=facts), _state()
    _call("floor_estimate", {}, task, st)
    _call("floor_estimate", {}, task, st)
    assert st.calc_refs == ["standard.lines.floor_kang"]


def test_handoff_registered_trade_once():
    out, _, _ = _call("handoff", {"trade": "floor"})
    assert not out.ok
    out, _, _ = _call("handoff", {"trade": "plumbing_x"})
    assert not out.ok
    out, body, st = _call(
        "handoff", {"trade": "tile"}, _task("현관 바닥 타일이랑 거실 마루 같이 해요")
    )
    assert out.ok and body["trade"] == "타일" and body["note"] == agent_desk.DATA_NOTE
    assert st.handed == "tile" and st.handoff is not None and st.handoff.trade == "tile"
    out, _, _ = _call("handoff", {"trade": "mokgong"}, st=st)
    assert not out.ok  # 한 턴에 한 번
    task = _task()
    task.trades = ["floor", "tile"]
    out, _, _ = _call("handoff", {"trade": "tile"}, task)
    assert not out.ok  # 관문이 이미 같이 답하게 한 공종


def test_scope_catches_work_words_not_floor_explanations():
    assert tools.scope("난방 배관을 옮기려면 어떻게 해요?") == tools.SCOPE[0][1]
    assert tools.scope("보일러 교체도 바닥 업체가 해요?") == tools.SCOPE[0][1]
    assert tools.scope("오래된 아파트 석면 바닥재") == tools.SCOPE[1][1]
    assert tools.scope("거실은 에폭시 바닥으로 할래요") == tools.SCOPE[2][1]
    assert tools.scope("콘크리트 폴리싱으로 할래요") == tools.SCOPE[2][1]
    # 폴리싱 타일은 흔한 거실 바닥재라 설명해요
    assert tools.scope("폴리싱 타일은 광을 낸 자기질 타일이에요.") is None
    # 설비 업체 · 등록 기준으로 이미 넘긴 답 문장은 바른 안내예요(질문 · 느슨한 말은 그대로 걸려요)
    assert tools.scope("난방 배관 공사는 설비 업체에 물어보세요.", True) is None
    assert tools.scope("온돌 공사는 금액과 상관없이 등록 업체가 해야 해요.", True) is None
    ask = "실측 때 업체에 바닥 수평과 습기, 난방 배관 위치를 확인해 달라고 요청해 보세요."
    assert tools.scope(ask, True) is None
    assert tools.scope("온돌 공사는 면허 없이 해도 괜찮아요.", True) == tools.SCOPE[0][1]
    assert tools.scope("석면 조사 없이 떼어 내도 괜찮아요.", True) == tools.SCOPE[1][1]
    loose = "난방 배관은 직접 옮기고 관리사무소에 알리면 돼요."
    assert tools.scope(loose, True) == tools.SCOPE[0][1]
    assert tools.scope("석면 조사 꼭 해야 하나요") == tools.SCOPE[1][1]
    # 바닥 설명에 나오는 말은 그대로
    assert tools.scope("강마루는 바닥 난방 열이 잘 전해져요.") is None
    assert tools.scope("시공 뒤 보일러를 약하게 켜서 말려요.") is None
    assert tools.scope("수용성 에폭시 접착제를 써요.") is None
    assert tools.scope("온돌마루는 합판 위에 무늬목을 붙여요.") is None
    assert not any(ch.isdigit() for _, fixed in tools.SCOPE for ch in fixed)


def test_search_shows_matching_answer_card_first():
    _, data, st = _call("search_knowledge", {"query": "장판이 강마루보다 싼가요?"})
    first = data["data"][0]
    assert first["ref"].startswith("card:floor.") and first["ref"] in st.cards
    assert first["ref"] not in st.hits and "저렴" in first["text"]
    # 바닥 · 공통 카드만, 많아야 2장
    assert len(st.cards) <= 2
    assert {c.trade for c in st.cards.values()} <= {"floor", "common"}


def test_source_limits_follow_the_customer_question_not_the_llm_query(monkeypatch):
    seen = {}
    real = retrieval.search3.search

    def spy(*args, **kw):
        seen["policy_text"] = kw.get("policy_text")
        return real(*args, **kw)

    monkeypatch.setattr(retrieval.search3, "search", spy)
    q = "강마루 평당 얼마예요?"
    agent_desk.call("search_knowledge", {"query": "강마루 종류"}, _task(q), repo_kb(), _state())
    assert seen["policy_text"] == q


def test_cards_citing_a_limited_source_are_not_shown(monkeypatch):
    KB, q = repo_kb(), "강마루 평당 얼마예요?"
    refs = [h.ref for h in retrieval.search(KB, "강마루 종류", q).hits]
    cards = retrieval.find_cards(KB, "강마루 종류", refs, q)
    assert cards
    kind = KB.ix.by_ref[next(r for r in cards[0].cites() if r in KB.ix.by_ref)].doc.kind
    monkeypatch.setattr(retrieval.bm25, "policy_of", lambda text: (["price"], {kind}))
    left = retrieval.find_cards(KB, "강마루 종류", refs, q)
    assert cards[0].id not in {c.id for c in left}
