"""타일 상담 시작점. 욕실 벽 · 바닥 타일과 방수도 여기서 봐요.

LLM 모드에서만 판단 루프를 돌려요. 실패하면 None을 돌려주고, turn은 규칙 기반 기본 응답을 그대로 써요.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from app.agent.v3.agent_desk import WIDE, Desk, own_first, toolbox
from app.agent.v3.trades import BY_CODE
from app.knowledge import bm25, cards, search3

if TYPE_CHECKING:
    from app.agent.v3.answer import KB, Part, Task
    from app.agent.v3.specialists import TradeRunner
    from app.knowledge.bm25 import Result

OWN = ("tile", "bath")  # 욕실 타일 · 방수 글은 욕실 공종에도 있어서 같이 찾아요
CARDS = 2
CARD_MIN = 0.3  # 바닥 담당과 같아요(쓸지는 LLM이 고름)


def search(kb: KB, query: str, asked: str) -> Result:
    res = search3.search(kb.ix, query, trades=list(OWN), tags=kb.tags, k=WIDE, policy_text=asked)
    return own_first(kb, res, OWN)


def find_cards(kb: KB, query: str, refs: list[str], asked: str) -> list[cards.AnswerCard]:
    found = cards.find(kb.cards, query, trades=list(OWN), k=4)
    _, banned = bm25.policy_of(asked)
    ok = [
        m.card
        for m in found
        if m.score >= CARD_MIN
        and not any(
            r in kb.ix.by_ref and kb.ix.by_ref[r].doc.kind in banned for r in m.card.cites()
        )
    ]
    return ok[:CARDS]


TILE = Desk(
    code="tile",
    name="타일",
    search=search,
    cards=find_cards,
    tools=("search_knowledge", "project_facts", "handoff"),
    own=OWN,
    hint="'타일 사이 하얀 가루' → '줄눈 백화'",
    others="거실 마루 · 장판 · 데코타일 바닥, 배관 누수 설비, 전기",
)


def run(task: Task, kb: KB, run_common: TradeRunner) -> Part:
    return run_common(task, kb)


def takes(task: Task) -> bool:
    """도배 · 목공이 함께 걸린 질문('타일 위에 도배')은 그쪽 흐름에 둔다."""
    return not any(BY_CODE[t].depth == "deep" for t in task.trades)


async def run_llm(task: Task, kb: KB, free: Part) -> Part | None:
    from app.agent.v3 import agent_loop, trade_agent
    from app.agent.v3.specialists import registered
    from app.agent.v3.specialists.floor import desk as floor_desk

    floor = registered().get("floor")
    if floor_desk.over_tile(task) and floor is not None and floor.run_llm is not None:
        task = replace(task, trades=["floor", *(t for t in task.trades if t != "floor")])
        return await floor.run_llm(task, kb, trade_agent.run(task, kb))
    return (await agent_loop.run(task, kb, free, toolbox(TILE))).part
