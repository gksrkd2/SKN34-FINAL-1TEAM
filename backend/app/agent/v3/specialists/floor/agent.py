"""바닥 상담 시작점.

- 기본 모드(LLM 꺼짐): run_common(규칙 기반 기본 응답)에 실측 때 볼 것을 더해요.
- LLM 모드: turn이 규칙 기반 기본 응답을 만든 뒤 run_llm을 불러 판단 루프(agent_loop)를 돌려요.
  실패하면 None을 돌려주고, turn은 기본 응답을 폴백으로 그대로 써요.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.agent.v3.agent_loop import Result
    from app.agent.v3.answer import KB, Part, Task
    from app.agent.v3.specialists import TradeRunner

SURVEY = "집 상태는 직접 봐야 정확히 알 수 있어요. 실측 때 업체가 {items} 확인해요."


def run(task: Task, kb: KB, run_common: TradeRunner) -> Part:
    return with_price(task, with_survey(run_common(task, kb)))


def with_price(task: Task, part: Part) -> Part:
    """금액 질문이면 '도배 · 목공만 계산' 글을 강마루 · 장판 계산 값으로 바꿔요."""
    from app.agent.v3 import templates
    from app.agent.v3.specialists.floor import price
    from app.agent.v3.trades import BY_CODE

    if not price.asked_price(task):
        return part
    return price.apply(task, part, templates.PRICE_KNOWLEDGE.format(ko=BY_CODE["floor"].ko))


def with_survey(part: Part) -> Part:
    """'우리 집 상태' 고지(MY_HOUSE)를 실측 때 업체가 보는 것(spec.survey)까지 말하는 글로 바꿔요."""
    from app.agent.v3 import templates
    from app.agent.v3.trades import BY_CODE

    items = templates.josa(", ".join(BY_CODE["floor"].survey), "을", "를")
    for sec in part.sections:
        for i, x in enumerate(sec.sentences if sec.source == "template" else []):
            if x.text == templates.MY_HOUSE:
                sec.sentences[i] = x.model_copy(update={"text": SURVEY.format(items=items)})
                return part
    return part


async def loop(task: Task, kb: KB, free: Part) -> Result:
    from app.agent.v3 import agent_desk, agent_loop
    from app.agent.v3.specialists.floor import desk

    return await agent_loop.run(task, kb, free, agent_desk.toolbox(desk.FLOOR))


async def run_llm(task: Task, kb: KB, free: Part) -> Part | None:
    from app.agent.v3 import trade_agent
    from app.agent.v3.agent_desk import picked
    from app.agent.v3.schemas import Sentence
    from app.agent.v3.specialists import registered
    from app.agent.v3.specialists.floor import desk, price

    tile = registered().get("tile")
    if desk.tile_only(task) and tile is not None and tile.run_llm is not None:
        task = replace(task, trades=["tile", *(t for t in task.trades if t != "tile")])
        return await tile.run_llm(task, kb, trade_agent.run(task, kb))
    got = price.answer(task, picked(task, "floor")) if price.asked_price(task) else price.Answer()
    part = (await loop(task, kb, without(free, got.head))).part
    if part is not None and part.ask is None:
        # 에이전트가 계산 도구를 안 불러도 금액 상자 · 첫 줄 금액 · 종류 되묻기는 빠지지 않아요
        part.calc = part.calc or list(free.calc)
        if free.ask is not None and free.ask.slot == "floor.kind" and not part.calc:
            part.ask = free.ask
        first = part.sections[0]
        if got.head and not price.said(task, got, [x.text for x in first.sentences]):
            first.sentences.insert(0, Sentence(text=got.head))
    return part


def without(part: Part, text: str) -> Part:
    """그 문장을 뺀 사본. 첫 줄 금액은 답 뒤 고지로 되풀이하지 않게 루프에 넘기지 않아요(원래 몫은 그대로)."""
    if not text:
        return part
    secs = [
        s.model_copy(update={"sentences": [x for x in s.sentences if x.text != text]})
        for s in part.sections
    ]
    return replace(part, sections=secs)
