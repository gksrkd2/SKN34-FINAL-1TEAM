"""바닥 금액: 강마루 · 장판만 계산 값을 보이고 나머지는 업체 견적으로 안내. DB · LLM 호출 없음."""

import asyncio
import json
import uuid
from datetime import date
from decimal import Decimal

import pytest
from v3_kb import repo_kb

from app.agent import llm
from app.agent.v3 import agent_desk, agent_loop, templates, trade_agent
from app.agent.v3.agent_loop import Result
from app.agent.v3.answer import Part, Task, calc_box
from app.agent.v3.policy import policy_of
from app.agent.v3.schemas import (
    Button,
    PlanBlockFact,
    PlanFacts,
    ProjectFacts,
    Sentence,
    StandardFacts,
    StandardLineFact,
    TurnContext,
)
from app.agent.v3.specialists.floor import agent as floor_agent
from app.agent.v3.specialists.floor import desk, price
from app.agent.v3.trades import BY_CODE
from app.agent.v3.turn import run_turn
from app.chat.tools import floor_facts
from app.quote import service as quote_service

ALL = ("kang", "sheet22", "sheet32", "sheet50")
FLOOR = floor_facts(Decimal("84.9"), "exclusive")
FACTS = ProjectFacts(area_m2=84.9, area_basis="exclusive", trades=["dobae"], floor=FLOOR)
WON = "460만 9,000원"  # 강마루(전용 84.9㎡) 합계를 문장에 쓰는 꼴


def _ctx(mode="free"):
    return TurnContext(
        user_id=uuid.uuid4(), project_id=uuid.uuid4(), today=date(2026, 11, 30), mode=mode
    )


def _ask(q, facts=FACTS, mode="free"):
    return asyncio.run(run_turn(q, _ctx(mode), kb=repo_kb(), facts=facts)).answer


def _words(a):
    return " ".join(x.text for s in a.sections for x in s.sentences)


def _task(text, **kw):
    kw.setdefault("facts", FACTS)
    return Task(
        text=text, route="trade", trades=["floor"], policy=policy_of(text), ctx=_ctx("llm"), **kw
    )


@pytest.mark.parametrize(
    ("text", "brief", "keys", "others", "ask"),
    [
        ("강마루 얼마예요?", {}, ("kang",), (), False),
        ("마루 깔면 얼마예요?", {}, ("kang",), (), False),
        ("강 마루 얼마예요?", {}, ("kang",), (), False),
        ("장판 얼마예요?", {}, ALL[1:], (), False),
        ("장판 2.2T 얼마예요?", {}, ("sheet22",), (), False),
        ("장판 2.7mm 얼마예요?", {}, ("sheet32",), (), False),
        ("장판 3T랑 5T 가격 차이", {}, ("sheet32", "sheet50"), (), False),
        ("장판 4.5T 평당 얼마예요?", {}, ("sheet50",), (), False),
        ("장판 1.8T 얼마예요?", {}, (), ("말씀하신 두께의 장판",), False),
        ("장판 6T 얼마예요?", {}, (), ("말씀하신 두께의 장판",), False),
        ("장판 얼마예요?", {"floor.sheet_thick": "얇은 편(2.2T)"}, ("sheet22",), (), False),
        ("장판 얼마예요?", {"floor.sheet_thick": "보통(3T 안팎)"}, ("sheet32",), (), False),
        ("장판 얼마예요?", {"floor.sheet_thick": "아직 몰라요"}, ALL[1:], (), False),
        ("강마루랑 장판 가격 차이", {}, ALL, (), False),
        ("강화마루 비용", {}, (), ("강화마루",), False),
        ("원목마루랑 강마루 가격", {}, ("kang",), ("원목마루",), False),
        ("데코타일이랑 장판 중에 뭐가 싸요?", {}, ALL[1:], ("데코타일",), False),
        ("PVC 타일 얼마예요?", {}, (), ("데코타일",), False),
        ("바닥 비용 얼마나 들어요?", {}, (), (), True),
        ("바닥 얼마예요?", {"floor.kind": "마루"}, ("kang",), (), False),
        (
            "바닥 얼마예요?",
            {"floor.kind": "마루", "floor.maru_type": "원목마루"},
            (),
            ("원목마루",),
            False,
        ),
        ("바닥 얼마예요?", {"floor.kind": "장판"}, ALL[1:], (), False),
        (
            "바닥 얼마예요?",
            {"floor.kind": "장판", "floor.sheet_thick": "두꺼운 쿠션(4.5~5T)"},
            ("sheet50",),
            (),
            False,
        ),
        ("바닥 얼마예요?", {"floor.kind": "데코타일"}, (), ("데코타일",), False),
        ("바닥 얼마예요?", {"floor.kind": "아직 몰라요"}, ALL, (), False),
        ("마루 얼마예요?", {"floor.maru_type": "원목마루"}, (), ("원목마루",), False),
        ("강마루 얼마예요?", {"floor.maru_type": "원목마루"}, ("kang",), (), False),
        ("바닥재 타일로 할 때 평당 얼마예요?", {}, (), ("타일",), False),
        ("타일 위에 강마루 깔면 얼마예요?", {}, ("kang",), (), False),
        ("바닥 철거하고 강마루 깔면 얼마예요?", {}, ("kang",), (), False),
        # 이번 말에 종류가 있으면 앞서 고른 칸보다 먼저
        ("장판 2.2T 얼마예요?", {"floor.kind": "마루"}, ("sheet22",), (), False),
    ],
)
def test_pick(text, brief, keys, others, ask):
    got = price.pick(text, brief)
    assert (got.keys, got.others, got.ask, got.work) == (keys, others, ask, "")


@pytest.mark.parametrize(
    ("text", "work"),
    [
        ("장판 철거 비용 얼마예요?", "기존 바닥 걷어내기"),
        ("장판 걷어내는 비용", "기존 바닥 걷어내기"),
        ("강마루 뜯는 비용", "기존 바닥 걷어내기"),
        ("장판 제거 비용", "기존 바닥 걷어내기"),
        ("마루 한 장만 부분 교체하면 얼마예요?", "부분 보수"),
        ("마루 한 장만 뜯어서 고치면 얼마예요?", "부분 보수"),
        ("찍힌 마루 보수 비용", "부분 보수"),
        ("장판 일부만 때우면 얼마예요?", "부분 보수"),
        ("층간소음 매트 깔면 얼마예요?", "매트"),
        ("보일러 수리 비용 얼마예요?", "난방 배관 공사"),
        ("바닥 배관 공사 비용", "난방 배관 공사"),
        ("바닥 난방 공사 비용", "난방 배관 공사"),
        ("바닥 난방 비용", "난방 공사"),
        ("걸레받이 고치는 비용", "걸레받이"),
        ("굽도리 비용 얼마예요?", "걸레받이"),
        ("문턱 고치는 비용", "문턱"),
        ("문턱 제거 비용", "문턱 · 기존 바닥 걷어내기"),
        ("바닥 폐기물 비용", "폐기물 처리"),
        ("바닥 왁스 비용", "청소 · 코팅"),
        ("마루 광택 비용", "청소 · 코팅"),
        ("바닥 레벨링 비용", "바닥 수평 맞추기"),
        ("바닥 수평 작업 비용", "바닥 수평 맞추기"),
        ("바닥 방음 비용", "방음 공사"),
        ("바닥 난방 배관 철거 비용", "난방 배관 공사 · 기존 바닥 걷어내기"),
    ],
)
def test_work_that_is_not_new_flooring_is_named(text, work):
    assert price.pick(text, {"floor.kind": "장판"}) == price.Pick(work=work)
    got = price.answer(_task(text), {})
    assert got == price.Answer(
        lines=[f"{work} 금액은 업체 견적서에서 확인해요. 믿집은 바닥을 새로 까는 금액만 계산해요."]
    )


@pytest.mark.parametrize(
    ("text", "brief", "maru"),
    [
        ("마루 얼마예요?", {}, True),
        ("마루랑 장판 가격 차이", {}, True),
        ("강마루 얼마예요?", {}, False),
        ("강 마루 얼마예요?", {}, False),
        ("마루 얼마예요?", {"floor.maru_type": "강마루"}, False),
        ("바닥 얼마예요?", {"floor.kind": "마루"}, True),
        ("바닥 얼마예요?", {"floor.kind": "마루", "floor.maru_type": "강마루"}, False),
        ("바닥 얼마예요?", {"floor.kind": "마루", "floor.maru_type": "아직 몰라요"}, True),
        ("바닥 얼마예요?", {"floor.kind": "아직 몰라요"}, False),
        ("장판 얼마예요?", {}, False),
    ],
)
def test_plain_maru_is_told_to_be_kang(text, brief, maru):
    assert price.pick(text, brief).maru is maru
    got = price.answer(_task(text), brief)
    assert (price.MARU_KANG in got.lines) is maru
    if maru:
        assert got.lines[0] == price.MARU_KANG  # 금액 바로 뒤


def test_thickness_buttons_are_the_keys_the_price_reads():
    slot = next(s for s in BY_CODE["floor"].slots if s.key == "floor.sheet_thick")
    assert [*price.THICK, "아직 몰라요"] == list(slot.options)


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("강마루 얼마예요?", True),
        ("장판 비용 얼마나 들어요?", True),
        ("마루 얼마나 하나요?", True),
        ("원목마루는 강마루보다 관리가 얼마나 까다로워요?", False),
        ("강마루는 얼마나 튼튼해요?", False),
        ("장판 두께가 얼마예요?", False),
        ("장판 두께는 얼마나 되나요?", False),
        ("바닥재 폼알데하이드는 얼마까지 나와도 돼요?", False),
        ("바닥재도 유해물질을 얼마나 내보내는지 기준이 있어요?", False),
        ("장판 두께별 가격이 얼마예요?", True),
        ("장판이 강마루보다 저렴한가요?", True),
        ("강마루 시공비 알려 줘요", True),
        ("장판 공사비는요?", True),
        ("강마루 시공비가 얼마예요?", True),
        ("바닥 공사비는 어떻게 정해지는 거예요?", False),
        ("강마루 시공비가 더 나오는 이유가 있어요?", False),
        ("강마루는 왜 이렇게 비싸요?", False),
        ("장판 가격은 뭐에 따라 달라요?", False),
        ("값비싼 층간소음 매트가 소리를 더 잘 잡아요?", False),
        ("장판 이음매가 왜 벌어져요?", False),
        ("바닥 공사 AS 기간은 보통 얼마예요?", False),
        ("마루 수명은 대략 얼마나 돼요?", False),
        ("바닥 공사 비용은 보통 얼마예요?", True),
        ("장판 보통 얼마예요?", True),
        ("바닥 상태가 나쁘다고 추가 비용을 달라는데 줘야 해요?", False),
        ("마루 업체가 비용을 더 요구하는데 어떻게 해요?", False),
        ("바닥 공사 중에 추가 비용 내야 하나요?", False),
        ("강마루 추가 비용이 얼마나 들어요?", True),
        ("비싼 마루를 고르면 시공비도 더 비싸져요?", False),
        ("강마루가 장판보다 비싸요?", True),
        ("강마루 깔면 비용이 비싸지나요?", False),
        ("강마루가 장판보다 비싸지 않아요?", True),
    ],
)
def test_only_price_questions_get_prices(text, want):
    assert price.asked_price(_task(text)) is want


def test_facts_copy_the_calculation_engine():
    assert [q.key for q in FLOOR] == list(ALL)
    for (key, name, q, note), f in zip(
        quote_service.floor_quotes(Decimal("84.9"), "exclusive"), FLOOR, strict=True
    ):
        assert (f.key, f.name, f.total) == (key, name, q.total) and note in f.note
        assert [ln.amount for ln in f.lines] == [ln.amount for ln in q.trades[0].lines]
        assert "부가세 포함" in f.note and "집 전체" in f.note
    assert floor_facts(None, None) == [] and floor_facts(Decimal(0), "supply") == []


def test_one_kind_shows_lines_and_total_outside_the_standard_total():
    a = _ask("강마루 얼마예요?")
    kang = FLOOR[0]
    first = a.sections[0].sentences[0].text
    assert first == "우리 집(전용 84.9㎡) 기준 강마루는 460만 9,000원이에요(부가세 포함)."
    assert kang.total == 4_609_000
    assert a.unknown == []  # 확인할 곳은 금액 글에 있어요
    assert [c.ref for c in a.calc] == [
        *(f"floor.kang.{ln.key}" for ln in kang.lines),
        "floor.kang.total",
    ]
    assert a.calc[-1].amount == kang.total
    assert a.calc[-1].label == "강마루 참고 금액(부가세 포함)" and a.calc[-1].note == ""
    # 줄은 이 바닥재 합계에 들어가고(화면에 '합계 밖'이 되풀이되지 않게), 합계만 표준견적서 밖이에요
    assert [c.in_total for c in a.calc] == [True] * len(kang.lines) + [False]
    words = _words(a)
    assert words.count("표준견적서 합계에는 안 들어가요") == 1 and words.count("부가세") == 1
    assert "1.2" not in words and "평형" not in words
    assert price.INTRO in _words(a) and price.LEFT_OUT in _words(a)
    assert "도배 · 목공" not in _words(a)


def test_several_kinds_show_totals_only():
    a = _ask("강마루랑 장판 가격 차이 알려 주세요")
    assert [c.ref for c in a.calc] == [f"floor.{k}.total" for k in ALL]
    first = a.sections[0].sentences[0].text
    assert first == (
        "우리 집(전용 84.9㎡) 기준 강마루는 460만 9,000원, "
        "장판은 268만 4,000원~462만 원이에요(부가세 포함)."
    )
    assert a.unknown == [] and not any(c.note for c in a.calc)


@pytest.mark.parametrize("q", ["데코타일 얼마예요?", "강화마루 비용은요?", "장판 6T 얼마예요?"])
def test_materials_without_quotes_have_no_price(q):
    a = _ask(q)
    assert not a.calc and "금액은 업체 견적서에서 확인해요. " in _words(a)
    assert price.CHECK not in _words(a)  # 같은 말을 두 번 하지 않아요
    assert not any("물어보시면" in u for u in a.unknown)


def test_material_without_price_is_still_explained():
    words = _words(_ask("데코타일 얼마예요?"))
    assert "한 장씩 붙이는 PVC 타일형 바닥재" in words


def test_unknown_kind_asks_before_any_price():
    a = _ask("바닥 비용 얼마나 들어요?")
    assert not a.calc and a.ask.slot == "floor.kind" and price.ASK_FIRST in _words(a)
    assert price.CHECK not in _words(a)  # 아직 금액을 말하지 않았어요


def test_slot_answer_shows_the_price_and_does_not_ask_again():
    t = _task("장판", slot="floor.kind", value="장판", asked="바닥 비용 얼마나 들어요?")
    got = price.answer(t, agent_desk.picked(t, "floor"))
    assert got.refs == [f"floor.{k}.total" for k in ALL[1:]] and not got.ask
    assert price.asked_price(t)
    t = _task("아직 몰라요", slot="floor.kind", value="아직 몰라요", asked="바닥 얼마예요?")
    got = price.answer(t, agent_desk.picked(t, "floor"))
    assert got.refs == [f"floor.{k}.total" for k in ALL]


def test_price_and_no_price_materials_are_both_told():
    a = _ask("원목마루랑 강마루 가격 차이가 얼마예요?")
    assert a.calc[-1].ref == "floor.kang.total"
    words = _words(a)
    assert "원목마루 금액은 믿집이 계산하지 않아요." in words
    assert words.count("업체 견적서에서 확인해요") == 1  # 확인할 곳은 CHECK 한 번


def test_other_size_in_the_question_is_told():
    assert price.OWN_AREA in _words(_ask("25평 강마루 얼마예요?"))
    assert price.OWN_AREA not in _words(_ask("강마루 얼마예요?"))


def test_slot_answer_keeps_the_material_of_the_first_question():
    # '지금 깔린 바닥' 칸에 장판이라고 답해도 새로 깔 바닥재는 앞에서 물은 강마루예요
    t = _task("장판", slot="floor.existing", value="장판", asked="강마루 얼마예요?")
    got = price.answer(t, agent_desk.picked(t, "floor"))
    assert got.refs[-1] == "floor.kang.total"


def test_asking_back_then_button_gives_the_price():
    kb, q = repo_kb(), "바닥 비용 얼마나 들어요?"
    first = asyncio.run(run_turn(q, _ctx(), kb=kb, facts=FACTS))
    b = Button(route="trade", trade="floor", slot="floor.kind", value="장판")
    a = asyncio.run(
        run_turn("장판", _ctx(), kb=kb, facts=FACTS, waiting=first.waiting, button=b)
    ).answer
    assert [c.ref for c in a.calc] == [f"floor.{k}.total" for k in ALL[1:]]
    assert price.INTRO in _words(a) and a.ask is None
    b = Button(route="trade", trade="floor", slot="floor.kind", value="데코타일")
    a = asyncio.run(
        run_turn("데코타일", _ctx(), kb=kb, facts=FACTS, waiting=first.waiting, button=b)
    ).answer
    assert not a.calc and "데코타일 금액은 업체 견적서에서 확인해요" in _words(a)


@pytest.mark.parametrize("facts", [None, ProjectFacts(trades=["dobae"])])
def test_without_area_no_price(facts):
    a = _ask("강마루 얼마예요?", facts)
    assert not a.calc and price.NO_AREA in _words(a) and price.CHECK not in _words(a)
    both = price.answer(_task("원목마루랑 강마루 가격 차이", facts=facts), {})
    assert both.lines == [price.NO_AREA, price.NO_PRICE.format(names="원목마루")]


def test_non_price_question_is_untouched():
    a = _ask("마루 들뜸은 왜 생겨요?")
    assert not a.calc and price.INTRO not in _words(a)


def test_other_trades_still_have_no_price():
    words = _words(_ask("욕실 타일 얼마예요?"))
    assert templates.PRICE_KNOWLEDGE.format(ko="타일") in words
    assert "강마루 · 장판" in words  # 계산하는 공종을 사실대로 말해요


def test_boxes_come_only_from_facts():
    assert calc_box("floor.kang.total", FACTS).amount == FLOOR[0].total
    for ref in ("floor.decotile.total", "floor.kang.9999"):
        assert calc_box(ref, FACTS) is None
    assert calc_box("floor.kang.total", None) is None


def _tool(text, **kw):
    st = agent_desk.State(desk.FLOOR)
    out = agent_desk.call("floor_estimate", {}, _task(text, **kw), repo_kb(), st)
    return json.loads(out.content), st


def test_tool_returns_engine_values_and_registers_boxes():
    body, st = _tool("장판 5T 얼마예요?")
    assert [q["name"] for q in body["quotes"]] == [FLOOR[3].name]
    assert body["quotes"][0]["total"] == FLOOR[3].total and "refs" not in body
    # 내부 산식(× 1.2 · 30.8평형)은 글감으로 넘기지 않아요
    assert body["quotes"][0]["note"] == (
        "전용 84.9㎡ 집 전체(욕실 · 현관 · 발코니 빼고), 부가세 포함"
    )
    assert st.calc_refs[-1] == "floor.sheet50.total" and body["ask_first"] is None
    body, st = _tool("바닥 얼마예요?")
    assert body["ask_first"] == "floor.kind" and body["quotes"] == agent_desk.NO_CALC
    assert st.calc_refs == []
    body, st = _tool("데코타일 얼마예요?")
    assert body["quotes"] == agent_desk.NO_CALC and st.calc_refs == []


def test_tool_prefers_floor_lines_of_the_standard_quote():
    ln = StandardLineFact(key="floor_kang", name="강마루", state="included", trade="floor")
    facts = FACTS.model_copy(
        update={"standard": StandardFacts(total=1, supply=1, vat=0, lines=[ln])}
    )
    body, st = _tool("강마루 얼마예요?", facts=facts)
    assert st.calc_refs == ["standard.lines.floor_kang"] and "quotes" not in body


class Script:
    def __init__(self, *steps):
        self.steps = list(steps)

    async def __call__(self, system, messages, tools):
        return self.steps.pop(0) if self.steps else {"text": "", "tool_calls": []}


def _say(text):
    body = json.dumps({"sentences": [{"text": text, "cites": []}]}, ensure_ascii=False)
    return {"text": body, "tool_calls": []}


async def _down(*a, **k):
    raise llm.LLMError("끔")


def test_llm_answer_without_the_tool_still_carries_the_price_boxes(monkeypatch):
    monkeypatch.setattr(llm, "structured", _down)
    monkeypatch.setattr(llm, "chat_tools", Script(_say("금액은 실측 뒤 견적서에서 확인해 보세요.")))
    a = _ask("강마루 얼마예요?", mode="llm")
    assert any(s.source == "llm" for s in a.sections)
    assert a.calc[-1].ref == "floor.kang.total"


def test_llm_answer_still_asks_the_kind_first(monkeypatch):
    monkeypatch.setattr(llm, "structured", _down)
    monkeypatch.setattr(llm, "chat_tools", Script(_say("금액은 실측 뒤 견적서에서 확인해 보세요.")))
    a = _ask("바닥 비용 얼마나 들어요?", mode="llm")
    assert not a.calc and a.ask is not None and a.ask.slot == "floor.kind"


def test_llm_cannot_write_a_price_of_its_own(monkeypatch):
    monkeypatch.setattr(llm, "structured", _down)
    monkeypatch.setattr(
        llm,
        "chat_tools",
        Script(_say("강마루는 모두 3,333,000원이에요. 금액은 실측 뒤 견적서에서 확인해 보세요.")),
    )
    a = _ask("강마루 얼마예요?", mode="llm")
    assert "3,333,000" not in _words(a) and a.calc[-1].amount == FLOOR[0].total


def test_notices_already_said_by_the_llm_are_not_repeated():
    notes = [price.INTRO, price.MARU_KANG, price.OWN_AREA, price.LEFT_OUT, price.CHECK]
    said = [
        "참고 금액이고 표준견적서 합계에는 포함되지 않아요.",
        "강마루 기준이에요.",
        "말씀하신 25평이 아니라 이 공사에 넣은 면적 기준이에요.",
        "걷어내기·걸레받이·현관과 발코니 타일은 이 금액에 포함되지 않아요.",
        "실측 뒤 업체 견적서에서 확인해 보세요.",
    ]
    assert agent_loop.missing(notes, [Sentence(text=x) for x in said]) == []
    assert agent_loop.missing(notes, []) == notes
    for n in notes:  # 고지 글을 그대로 옮겨 말해도 되풀이하지 않아요
        assert agent_loop.missing([n], [Sentence(text=n)]) == []
    for i, n in enumerate(notes):  # 하나만 빠지면 그 고지만
        rest = [Sentence(text=x) for k, x in enumerate(said) if k != i]
        assert agent_loop.missing(notes, rest) == [n]


def test_notices_the_llm_left_out_are_added(monkeypatch):
    monkeypatch.setattr(llm, "structured", _down)
    script = Script(_say("금액은 실측 뒤 업체 견적서에서 확인해 보세요."))
    monkeypatch.setattr(llm, "chat_tools", script)
    words = _words(_ask("25평 강마루 얼마예요?", mode="llm"))
    assert all(x in words for x in (price.INTRO, price.LEFT_OUT, price.OWN_AREA))
    monkeypatch.setattr(
        llm, "chat_tools", Script(_say("업체에 폐기물 처리비가 견적에 들었는지 확인해 보세요."))
    )
    words = _words(_ask("장판 철거 비용 얼마예요?", mode="llm"))
    assert "기존 바닥 걷어내기 금액은 업체 견적서에서 확인해요" in words


PLAN = PlanFacts(
    start=date(2026, 12, 1),
    end=date(2026, 12, 9),
    work_days=7,
    blocks=[
        PlanBlockFact(trade="dobae", ko="도배", start=date(2026, 12, 1), end=date(2026, 12, 4)),
        PlanBlockFact(trade="floor", ko="바닥", start=date(2026, 12, 7), end=date(2026, 12, 9)),
    ],
)


@pytest.mark.parametrize("q", ["강마루 얼마예요?", "바닥 공사는 며칠 걸려요?"])
def test_tool_passes_the_floor_block_of_the_plan(q):
    body, _ = _tool(q, facts=FACTS.model_copy(update={"plan": PLAN}))
    assert body["plan"] == [{"start": "2026-12-07", "end": "2026-12-09"}]
    body, _ = _tool(q)
    assert body["plan"] == agent_desk.NO_CALC


def test_tool_gives_no_price_for_a_period_question():
    body, st = _tool("강마루 깔면 며칠 걸려요?")
    assert body["quotes"] == agent_desk.NO_CALC and body["ask_first"] is None
    assert body["say"] == [] and st.calc_refs == []


def _llm(q, *texts, monkeypatch, facts=FACTS):
    monkeypatch.setattr(llm, "structured", _down)
    body = json.dumps({"sentences": [{"text": x, "cites": []} for x in texts]}, ensure_ascii=False)
    monkeypatch.setattr(llm, "chat_tools", Script({"text": body, "tool_calls": []}))
    return _ask(q, facts, mode="llm")


def test_llm_answer_starts_with_the_amount(monkeypatch):
    a = _llm(
        "강마루 얼마예요?", "금액은 실측 뒤 견적서에서 확인해 보세요.", monkeypatch=monkeypatch
    )
    assert WON in (a.lead or a.sections[0].sentences[0].text)
    assert _words(a).count(WON) + (a.lead or "").count(WON) == 1


def test_first_line_is_not_added_when_the_llm_already_said_the_amount():
    t = _task("강마루 얼마예요?")
    got = price.answer(t, {})
    total = f"{FLOOR[0].total:,}원"
    assert price.said(t, got, [f"강마루는 {total}이에요.", "부가세 포함이에요."])
    assert price.said(t, got, ["강마루가 더 저렴해요.", f"강마루는 {total}이에요."])
    assert not price.said(t, got, ["가.", "나.", f"강마루는 {total}이에요."])
    two = price.answer(_task("강마루랑 장판 5T 가격 차이"), {})
    assert not price.said(t, two, [f"강마루는 {total}이에요."])
    assert price.said(t, got, ["강마루는 460만 9,000원이에요."])
    assert not price.said(t, got, ["강마루는 460만 원이에요."])
    # 장판 두께 셋은 첫 줄처럼 가장 싼 값과 비싼 값만 말해도 돼요
    every = price.answer(_task("장판 얼마예요?"), {})
    assert price.said(t, every, ["장판은 2,684,000원에서 4,620,000원이에요."])
    assert price.said(t, every, ["장판은 268만 4,000원에서 462만원이에요."])
    assert not price.said(t, every, ["장판은 2,684,000원부터예요."])
    assert not price.said(t, every, ["장판은 4,620,000원까지예요."])


def test_llm_failure_keeps_the_rule_answer_with_the_amount_first(monkeypatch):
    monkeypatch.setattr(llm, "structured", _down)
    monkeypatch.setattr(llm, "chat_tools", _down)
    a = _ask("강마루 얼마예요?", mode="llm")
    assert WON in a.sections[0].sentences[0].text
    assert price.INTRO in _words(a)


@pytest.mark.parametrize(
    ("said", "count"),
    [
        ("강마루는 모두 {t}원이에요.", 1),
        ("강마루는 460만 9,000원이에요.", 1),
        ("금액은 실측 뒤 견적서에서 확인해요.", 2),
    ],
)
def test_amount_line_is_added_only_when_the_llm_did_not_say_it(said, count, monkeypatch):
    total = f"{FLOOR[0].total:,}"

    async def loop(task, kb, free):
        head = price.head_of(FLOOR[:1], FACTS)
        assert all(x.text != head for s in free.sections for x in s.sentences)
        sec = templates.section([said.format(t=total)], trade="floor", source="llm")
        return Result(Part(sections=[sec], route="trade", trade="floor"), "ok")

    monkeypatch.setattr(floor_agent, "loop", loop)
    t = _task("강마루 얼마예요?")
    free = trade_agent.run(t, repo_kb())
    before = [x.text for s in free.sections for x in s.sentences]
    part = asyncio.run(floor_agent.run_llm(t, repo_kb(), free))
    assert len(part.sections[0].sentences) == count
    first = part.sections[0].sentences[0].text
    assert total in first or WON in first
    # 루프에 넘긴 것은 사본이라, 실패하면 쓰는 규칙 답은 그대로예요
    assert [x.text for s in free.sections for x in s.sentences] == before


@pytest.mark.parametrize(
    ("n", "text"),
    [
        (4_609_000, "460만 9,000원"),
        (4_620_000, "462만 원"),
        (2_684_005, "268만 4,005원"),
        (10_000, "1만 원"),
        (9_999, "9,999원"),
        (123_450_000, "12,345만 원"),
    ],
)
def test_won_only_changes_the_shape(n, text):
    assert price.won(n) == text


@pytest.mark.parametrize(
    ("facts", "head"),
    [
        (FACTS, "우리 집(전용 84.9㎡) 기준 강마루는"),
        (FACTS.model_copy(update={"area_basis": "supply"}), "우리 집(공급 84.9㎡) 기준 강마루는"),
        (FACTS.model_copy(update={"area_basis": None}), "우리 집(84.9㎡) 기준 강마루는"),
        (FACTS.model_copy(update={"area_m2": 112.0}), "우리 집(전용 112㎡) 기준 강마루는"),
        (FACTS.model_copy(update={"area_m2": None}), "강마루는"),
        (None, "강마루는"),
    ],
)
def test_head_tells_the_area_it_used(facts, head):
    assert price.head_of(FLOOR[:1], facts) == f"{head} {WON}이에요(부가세 포함)."


def test_head_groups_only_all_three_thicknesses():
    assert price.head_of(FLOOR[2:], None) == (
        "2.7~3.2T 장판은 365만 2,000원, 4.5~5T 장판은 462만 원이에요(부가세 포함)."
    )
    assert price.head_of(FLOOR[1:2], None) == "2.2T 장판은 268만 4,000원이에요(부가세 포함)."
    assert price.head_of(FLOOR[1:], None) == ("장판은 268만 4,000원~462만 원이에요(부가세 포함).")


@pytest.mark.parametrize(
    ("q", "lines"),
    [
        (
            "장판 6T 얼마예요?",
            [
                "말씀하신 두께의 장판 금액은 업체 견적서에서 확인해요. 장판은 2.2T · 2.7~3.2T · 4.5~5T만 계산해요."
            ],
        ),
        (
            "데코타일이랑 장판 6T 중에 뭐가 싸요?",
            [
                "데코타일 금액은 업체 견적서에서 확인해요. 바닥재는 강마루 · 장판만 계산해요.",
                "말씀하신 두께의 장판 금액은 업체 견적서에서 확인해요. 장판은 2.2T · 2.7~3.2T · 4.5~5T만 계산해요.",
            ],
        ),
        (
            "원목마루랑 합판마루 얼마예요?",
            [
                "원목마루 · 합판마루 금액은 업체 견적서에서 확인해요. 바닥재는 강마루 · 장판만 계산해요."
            ],
        ),
    ],
)
def test_no_price_text_says_what_is_calculated(q, lines):
    assert price.answer(_task(q), {}).lines == lines


def test_no_price_notice_already_said_by_the_llm_is_not_repeated():
    long = price.NO_PRICE.format(names="데코타일")
    short = price.NO_PRICE_TOO.format(names="데코타일")
    work = price.NO_WORK.format(names="걸레받이")
    said = [Sentence(text="데코타일 금액은 믿집이 계산하지 않아요.")]
    assert agent_loop.missing([long, short, work], said) == []
    check = [Sentence(text="금액은 실측 뒤 업체 견적서에서 확인해 보세요.")]
    assert agent_loop.missing([long, short, work], check) == [long, short, work]
