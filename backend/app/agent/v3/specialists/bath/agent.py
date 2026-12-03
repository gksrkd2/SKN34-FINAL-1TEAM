"""욕실 질문 가운데 타일 몫(덧방 · 줄눈 · 실리콘 · 방수)만 타일 담당에게 넘겨요. 욕실 담당은 따로 두지 않아요.

변기 · 수전 · 욕조 · 환풍기 같은 나머지 질문은 기존 흐름(카드 · 조각 문장)이 답해요.
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.agent.v3.answer import KB, Part, Task
    from app.agent.v3.specialists import TradeRunner

TILE_WORK = re.compile(r"타일|덧방|줄눈|메지|실리콘|방수|물매|구배")


def run(task: Task, kb: KB, run_common: TradeRunner) -> Part:
    return run_common(task, kb)


def takes(task: Task) -> bool:
    from app.agent.v3.specialists.tile import agent as tile

    return bool(TILE_WORK.search(task.text)) and tile.takes(task)


async def run_llm(task: Task, kb: KB, free: Part) -> Part | None:
    from app.agent.v3 import trade_agent
    from app.agent.v3.specialists.tile import agent as tile

    task = replace(task, trades=["tile", *(t for t in task.trades if t != "tile")])
    return await tile.run_llm(task, kb, trade_agent.run(task, kb))
