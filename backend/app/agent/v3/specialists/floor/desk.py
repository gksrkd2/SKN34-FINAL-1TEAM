"""바닥 담당(마루 · 장판 · 데코타일). 도기 · 포세린 타일만 묻는 질문은 타일 담당 몫이에요."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from app.agent.v3.agent_desk import Desk
from app.agent.v3.specialists.floor import price, retrieval, tools

if TYPE_CHECKING:
    from app.agent.v3.answer import Task

FLOOR = Desk(
    code="floor",
    name="바닥",
    search=retrieval.search,
    cards=retrieval.find_cards,
    own=("floor",),
    hint="'마루 밑 스펀지' → '강화마루 PE폼 밑깔기'",
    others="욕실 · 현관 타일, 걸레받이 목공, 난방 배관 설비",
    scope=tools.scope,
    estimate=price.estimate,
)
MATERIAL = re.compile(
    r"마루|플로어링|장판|모노륨|펫\s?트|데코\s?타일|(?:PVC|비닐)\s?(?:타일|시트(?!지))|LVT|LVP|루즈\s?레이",
    re.IGNORECASE,
)
# 도기질 타일. 데코타일 · PVC 타일의 '타일'은 빼요
TILE = re.compile(
    r"(?<!데코)(?<!데코 )(?<!PVC)(?<!PVC )(?<!비닐)(?<!비닐 )(?<!LVT)(?<!LVT )타일|포세린|폴리싱|테라조",
    re.IGNORECASE,
)
# '타일 위에 까는 바닥재'는 타일이 아니라 새로 깔 바닥재를 묻는 말이에요
OVER_TILE = re.compile(r"(?:타일|포세린|폴리싱)[^.?!]{0,8}(?:위에|덮)")
# 깔려 있는 타일을 말하는 앞부분('타일 위에 · 타일 바닥에 · 타일 바닥인데 · 타일을 덮고')
ON_TILE = re.compile(
    r"(?:(?<!데코)(?<!데코 )(?<!PVC)(?<!PVC )(?<!비닐)(?<!비닐 )타일|포세린|폴리싱)"
    r"[^.?!]{0,8}(?:위에|위로|덮|바닥(?:에|인데|이라|이고|이에요|위))",
    re.IGNORECASE,
)


def tile_only(task: Task) -> bool:
    """바닥재 말은 없고 도기질 타일만 묻는 질문(거실 바닥 포세린 등). 되물은 칸의 답은 바닥이 이어서 본다."""
    q = task.text
    return bool(TILE.search(q)) and not (MATERIAL.search(q) or OVER_TILE.search(q) or task.slot)


def over_tile(task: Task) -> bool:
    """깔려 있는 타일 위에 바닥재(마루 · 장판 · 데코타일)를 까는 질문. 타일이 먼저 나와도 바닥이 답한다."""
    m = ON_TILE.search(task.text)
    if m is None or "floor" not in task.trades:
        return False
    after = task.text[m.end() :]
    return bool(MATERIAL.search(after) or "바닥재" in after)
