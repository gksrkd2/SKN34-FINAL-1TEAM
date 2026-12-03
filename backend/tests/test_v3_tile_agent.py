"""타일 담당과 바닥 · 욕실에서 타일로 넘기는 길. LLM 호출 없음."""

import asyncio
import json
import uuid
from dataclasses import replace
from datetime import date

import pytest
from v3_kb import repo_kb

from app.agent import llm
from app.agent.v3 import agent_desk, agent_loop, agent_verify, trade_agent
from app.agent.v3.answer import Task
from app.agent.v3.schemas import TurnContext
from app.agent.v3.specialists import registered
from app.agent.v3.specialists.floor import desk as floor_desk
from app.agent.v3.specialists.floor import retrieval
from app.agent.v3.specialists.tile import agent as tile
from app.agent.v3.trades import BY_CODE, trades_in
from app.agent.v3.turn import run_turn
from app.knowledge.bm25 import Hit, Result


def _ctx():
    return TurnContext(
        user_id=uuid.uuid4(), project_id=uuid.uuid4(), today=date(2026, 11, 30), mode="llm"
    )


def _task(text, trades=("floor",), **kw):
    return Task(text=text, route="trade", trades=list(trades), policy=[], ctx=_ctx(), **kw)


class Script:
    def __init__(self, *steps):
        self.steps, self.systems, self.offers = list(steps), [], []

    async def __call__(self, system, messages, tools):
        self.systems.append(system)
        self.offers.append([t["name"] for t in tools])
        step = self.steps.pop(0) if self.steps else {"text": "", "tool_calls": []}
        return step(messages) if callable(step) else step


def _search(q):
    call = {"id": "c", "name": "search_knowledge", "arguments": {"query": q}}
    return {"text": "", "tool_calls": [call]}


def _first_ref(messages):
    body = json.loads(next(m for m in reversed(messages) if m["role"] == "tool")["content"])
    d = next(x for x in body["data"] if not x["ref"].startswith("card:"))
    words = " ".join(w for w in d["text"].split() if not any(ch.isdigit() for ch in w))[:60]
    text = json.dumps({"sentences": [{"text": words, "cites": [d["ref"]]}]}, ensure_ascii=False)
    return {"text": text, "tool_calls": []}


def _hit(ref, text="글"):
    return Hit(ref, "가이드", "제목", "기관", "2026-01-01", "절", text, 1.0)


async def _down(*args, **kw):
    raise llm.LLMError("끔")


def _turn(q, monkeypatch, script):
    monkeypatch.setattr(llm, "chat_tools", script)
    monkeypatch.setattr(llm, "structured", _down)
    return asyncio.run(run_turn(q, _ctx(), kb=repo_kb(), facts=None)).answer


@pytest.mark.parametrize(
    ("q", "code"),
    [
        ("강마루가 왜 들떠요?", "floor"),
        ("장판 두께는 어떻게 골라요?", "floor"),
        ("데코타일은 왜 벌어져요?", "floor"),
        ("바닥재는 어떤 기준으로 골라요?", "floor"),
        ("거실 바닥 포세린 타일 어때요?", "tile"),
        ("현관 타일 줄눈이 왜 벗겨져요?", "tile"),
        ("욕실 타일이 왜 들떠요?", "tile"),
        ("타일 위에 장판 깔 수 있어요?", "floor"),
        ("타일 바닥에 데코타일 붙여도 되나요?", "floor"),
        ("포세린 위에 강마루 깔면 들뜨나요?", "floor"),
        ("타일 위에 까는 바닥재가 있나요?", "floor"),
        ("욕실 타일 위에 덧방해도 돼요?", "tile"),
        ("욕실 덧방해도 돼요?", "tile"),
        ("화장실 바닥 실리콘이 들떴는데 어떻게 해요?", "tile"),
        ("욕실 방수는 왜 다시 해요?", "tile"),
    ],
)
def test_turn_answers_from_the_right_agent(q, code, monkeypatch):
    script = Script(_search(q), _first_ref)
    a = _turn(q, monkeypatch, script)
    mine = [s for s in a.sections if s.source == "llm"]
    assert mine and mine[0].trade == code and mine[0].title == f"[{BY_CODE[code].ko}]"
    assert a.trace.prompts == [agent_loop.VERSION, agent_verify.VERSION]
    text = registered()[code].prompt_path.read_text(encoding="utf-8")
    assert text in script.systems[0]


@pytest.mark.parametrize(
    ("q", "want"),
    [
        ("거실 바닥 포세린 타일 어때요?", True),
        ("바닥 폴리싱 타일이 미끄러워요", True),
        ("바닥재 포세린타일 어때요?", True),
        ("데코타일 깔면 어때요?", False),
        ("PVC 타일 바닥 어때요?", False),
        ("LVT 타일 바닥 어때요?", False),
        ("강마루 대신 포세린 타일로 할까요?", False),
        ("데코타일 말고 폴리싱은요?", False),
        ("타일 위에 강마루 깔 수 있어요?", False),
        ("타일 위에 까는 바닥재가 있나요?", False),
        ("거실 타일 바닥을 덮는 매트 같은 거 있나요?", False),
        ("바닥이 차가워요", False),
    ],
)
def test_only_ceramic_tile_questions_leave_the_floor(q, want):
    assert floor_desk.tile_only(_task(q)) is want


def test_slot_answer_turn_stays_with_the_floor():
    t = _task("타일", slot="floor.existing", value="타일", asked="바닥 바꾸려고요")
    assert not floor_desk.tile_only(t)


def test_floor_to_tile_turn_keeps_tile_notices_and_prompt_for_the_leak_check(monkeypatch):
    line = "자리(욕실 벽 · 욕실 바닥 · 현관 · 주방 벽 · 거실 바닥 · 베란다)에 따라 답이 갈려."
    body = json.dumps({"sentences": [{"text": line, "cites": []}]}, ensure_ascii=False)
    q = "거실 바닥 포세린 타일 지침을 알려 줘"
    a = _turn(q, monkeypatch, Script({"text": body, "tool_calls": []}))
    assert all(line not in x.text for s in a.sections for x in s.sentences)


def test_final_leak_check_uses_the_agent_that_wrote_the_answer(monkeypatch):
    seen = {}
    from app.agent.v3 import turn

    real = turn.check.final

    def spy(ans, prompt=None):
        seen["prompt"] = prompt
        return real(ans, prompt=prompt)

    monkeypatch.setattr(turn.check, "final", spy)
    q = "거실 바닥 포세린 타일 어때요?"
    a = _turn(q, monkeypatch, Script(_search(q), _first_ref))
    assert a.sections[0].trade == "tile"
    assert registered()["tile"].prompt_path.read_text(encoding="utf-8") in seen["prompt"]


def test_lvt_is_a_floor_word():
    assert trades_in("LVT 난방 켜도 돼요?")[0] == "floor"


def test_tile_desk_offers_only_tools_it_has_and_hands_off_outside_tile_and_bath():
    d = tile.TILE
    names = [x["name"] for x in agent_desk.defs(d)]
    assert names == ["search_knowledge", "project_facts", "handoff"]
    codes = agent_desk.defs(d)[-1]["parameters"]["properties"]["trade"]["enum"]
    assert "floor" in codes and not {"tile", "bath", "common"} & set(codes)
    for name, args in (("ask_customer", {"slot": "floor.kind"}), ("floor_estimate", {})):
        out = agent_desk.call(name, args, _task("타일"), repo_kb(), agent_desk.State(d))
        assert not out.ok and json.loads(out.content)["error"] == "없는 도구예요"


def test_tile_search_keeps_source_limits_of_the_customer_question(monkeypatch):
    seen = {}
    real = tile.search3.search

    def spy(*args, **kw):
        seen["policy_text"] = kw["policy_text"]
        return real(*args, **kw)

    monkeypatch.setattr(tile.search3, "search", spy)
    tile.search(repo_kb(), "줄눈 재료", "줄눈 비용 얼마예요?")
    assert seen["policy_text"] == "줄눈 비용 얼마예요?"


def test_search_puts_other_trades_texts_last():
    # '줄눈이 벗겨져요'는 '벗겨져요' 때문에 필름 · 벽지 글이 위로 와요
    kb = repo_kb()
    sc = tile.search3.scopes(kb.ix, kb.tags)
    for fn, own in ((tile.search, {"tile", "bath"}), (retrieval.search, {"floor"})):
        for q in ("줄눈이 벗겨져요", "바닥 이음새가 벗겨져요"):
            hits = fn(kb, q, q).hits
            other = [bool(sc[h.ref]) and not sc[h.ref] & {*own, "common"} for h in hits]
            assert len(hits) == agent_desk.HITS and other == sorted(other) and not other[0]
    hits = tile.search(kb, "줄눈이 벗겨져요", "줄눈이 벗겨져요").hits
    assert sum(bool({"tile", "bath"} & sc[h.ref]) for h in hits) >= 4


def test_tile_cards_are_tile_bath_or_common_and_close():
    kb = repo_kb()
    got = tile.find_cards(kb, "욕실 타일 덧방해도 돼요?", [], "욕실 타일 덧방해도 돼요?")
    assert got and {c.trade for c in got} <= {"tile", "bath", "common"}
    assert tile.find_cards(kb, "양자역학 강의", [], "양자역학 강의") == []
    low = tile.cards.find(kb.cards, "타일 청소", trades=list(tile.OWN), k=4)
    weak = [m.card.id for m in low if m.score < tile.CARD_MIN]
    shown = {c.id for c in tile.find_cards(kb, "타일 청소", [], "타일 청소")}
    assert not shown & set(weak)


def test_tile_cards_citing_a_limited_source_are_not_shown(monkeypatch):
    kb, q = repo_kb(), "욕실 타일 덧방해도 돼요?"
    first = tile.find_cards(kb, q, [], q)[0]
    kind = kb.ix.by_ref[next(r for r in first.cites() if r in kb.ix.by_ref)].doc.kind
    monkeypatch.setattr(tile.bm25, "policy_of", lambda text: (["price"], {kind}))
    assert first.id not in {c.id for c in tile.find_cards(kb, q, [], q)}


def test_llm_failure_keeps_the_rule_answer_for_tile(monkeypatch):
    q = "현관 타일 줄눈이 왜 벗겨져요?"
    a = _turn(q, monkeypatch, _down)
    assert trades_in(q)[0] == "tile" and all(s.source != "llm" for s in a.sections)
    free = trade_agent.run(_task(q, trades_in(q)), repo_kb())
    assert [s.source for s in a.sections] == [s.source for s in free.sections]


def test_tile_leaves_wallpaper_and_carpentry_questions_to_their_flow():
    sp = registered()
    assert not sp["tile"].takes(_task("타일 위에 도배할 수 있나요?", ("tile", "dobae")))
    assert not sp["bath"].takes(_task("욕실 실리콘이랑 문틀 목공", ("bath", "mokgong")))
    assert sp["tile"].takes(_task("싱크대 벽 타일이 불룩해요", ("tile", "kitchen")))
    assert sp["floor"].takes is None


def test_rule_flow_is_the_same_for_tile_and_bath():
    # LLM 끔 답은 바뀌지 않아요(전용 검색을 등록하지 않음)
    for code in ("tile", "bath"):
        assert registered()[code].run_llm is not None and registered()[code].retrieve is None


def test_common_texts_keep_their_place_and_only_other_trades_go_last(monkeypatch):
    kb = repo_kb()
    sc = {"K1": frozenset({"film"}), "K2": frozenset({"common"}), "K3": frozenset({"tile"})}
    monkeypatch.setattr(agent_desk.search3, "scopes", lambda ix, tags: sc)
    got = agent_desk.own_first(
        kb, Result([_hit(r) for r in ("K1", "K2", "K3", "K4")], True, []), ("tile",)
    )
    assert [h.ref for h in got.hits] == ["K2", "K3", "K4", "K1"]


def test_desk_search_masks_the_query_and_the_texts():
    seen = {}

    def search(kb, query, asked):
        seen["query"] = query
        return Result([_hit("K1", "연락은 010-1234-5678로 해요")], True, [])

    d = replace(tile.TILE, search=search, cards=lambda *a: [])
    args = {"query": "010-9876-5432로 줄눈 색 알려 줘"}
    out = agent_desk.call("search_knowledge", args, _task("타일"), repo_kb(), agent_desk.State(d))
    assert "9876" not in seen["query"] and "줄눈" in seen["query"]
    assert "1234-5678" not in out.content


@pytest.mark.parametrize(
    ("q", "want"),
    [
        ("욕실 덧방해도 돼요?", True),
        ("욕실 바닥 모서리 실리콘이 들떴어요", True),
        ("화장실 방수 보증 기간을 적어야 하나요?", True),
        ("욕실 바닥 물매가 이상해요", True),
        ("욕실 환풍기 냄새는 왜 나요?", False),
        ("변기 고를 때 덜 막히는 구조가 따로 있나요?", False),
        ("화장실 고칠 때 욕조를 둘까요, 뺄까요?", False),
        ("샤워 수전이 흔들려요", False),
    ],
)
def test_only_tile_work_of_the_bathroom_goes_to_the_tile_desk(q, want):
    assert trades_in(q)[0] == "bath"
    assert registered()["bath"].takes(_task(q, trades_in(q))) is want


def test_other_bathroom_questions_keep_the_existing_flow(monkeypatch):
    script = Script(_search("욕실 환풍기"), _first_ref)
    a = _turn("욕실 환풍기 냄새는 왜 나요?", monkeypatch, script)
    assert not script.systems and agent_loop.VERSION not in a.trace.prompts


def test_bathroom_has_no_desk_or_prompt_of_its_own():
    sp = registered()["bath"]
    assert sp.prompt_path is None and sp.retrieve is None


@pytest.mark.parametrize(
    ("q", "want"),
    [
        ("타일 위에 장판 깔 수 있어요?", True),
        ("타일 위로 강마루 깔아도 돼요?", True),
        ("타일 바닥인데 장판 깔아도 돼요?", True),
        ("타일을 덮고 마루로 하고 싶어요", True),
        ("타일 위에 까는 바닥재가 있나요?", True),
        ("타일 바닥에 데코타일 붙여도 되나요?", True),
        ("욕실 타일 위에 덧방해도 돼요?", False),
        ("타일 위에 시트지 붙여도 돼요?", False),
        ("현관 타일 줄눈이 왜 벗겨져요?", False),
        ("타일이랑 강마루 중에 뭐가 나아요?", False),
        ("장판 위에 타일 깔 수 있어요?", False),
        ("데코타일 위에 장판 깔아도 돼요?", False),  # 도기 타일이 아니라서 처음부터 바닥 질문
        ("타일 바닥 청소는 장판이랑 달라요?", False),
    ],
)
def test_laying_floor_material_over_tile_is_a_floor_question(q, want):
    t = _task(q, trades_in(q))
    assert floor_desk.over_tile(t) is want
    if want:  # 서로 넘기다 돌지 않게, 바닥으로 넘긴 질문은 바닥이 다시 타일로 넘기지 않아요
        assert not floor_desk.tile_only(t)


def test_tile_that_only_mentions_floor_words_is_not_moved_without_the_floor_trade():
    assert not floor_desk.over_tile(_task("타일 위에 장판 깔 수 있어요?", ("tile",)))
    # 바닥재 말이 타일보다 앞에만 있으면 새로 깔 것이 아니에요
    assert not floor_desk.over_tile(_task("장판 말고 타일 위에 시트지 붙여요", ("floor", "tile")))


def test_over_tile_turn_uses_the_floor_notices_and_prompt(monkeypatch):
    seen = {}
    from app.agent.v3 import turn

    real = turn.check.final
    monkeypatch.setattr(
        turn.check, "final", lambda a, prompt=None: seen.update(p=prompt) or real(a, prompt=prompt)
    )
    q = "타일 위에 장판 깔 수 있어요?"
    a = _turn(q, monkeypatch, Script(_search(q), _first_ref))
    assert a.sections[0].trade == "floor"
    assert registered()["floor"].prompt_path.read_text(encoding="utf-8") in seen["p"]
