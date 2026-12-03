"""공종 에이전트 답의 뜻 검사(LLM 켬에서만). 작은 모델이 문장마다 근거 글과 견줘 하나로 판정한다.

- supported(근거에 있음) · no_claim(사실을 말하지 않는 안내 · 단정하지 않는 말 · 몸을 지키는 말 · 고지) ·
  unsupported(근거에 없는 사실) · unsafe(위험한 일을 시키거나 안심시킴).
- 낱말이 달라도 뜻이 같으면 남기고, 낱말만 비슷한 지어낸 말은 빼려고 써요. 글을 고치지 않고 판정만 해요.
- 호출이 실패하면 None을 돌려줘요. 부르는 쪽은 낱말 겹침 검사와 plain(보수적인 규칙)으로 돌아가요.
- 판정과 상관없이 막는 말(blocked)은 no_claim으로 받지 않아요.
"""

from __future__ import annotations

import json
import re
from functools import cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from app.agent import llm
from app.agent.v3 import check
from app.agent.v3.llm_mode import _data as data_text

VERSION = "trade_check_v1"
PROMPT = Path(__file__).with_name("prompts") / f"{VERSION}.md"
Verdict = Literal["supported", "no_claim", "unsupported", "unsafe"]
EVIDENCE_TEXT = 700  # 근거 글 한 개의 앞부분(카드 길이만큼)
RANK = {"supported": 0, "no_claim": 1, "unsupported": 2, "unsafe": 3}  # 겹치면 더 나쁜 판정

# 할 일 안내로 끝나는 문장(호출이 실패했을 때만 씀). 물을 곳이나 남길 것이 있어야 해요
GUIDE = re.compile(
    r"(?:확인|문의|요청|상담|상의|신청|기록|점검|비교|(?<!허)물어|남겨|보여)(?!돼|되|됐|된)[가-힣\s]{0,12}"
    r"(?:세요|돼요|좋아요)\s*[.!]?$"
)
TARGET = re.compile(r"업체|제조사|관리사무소|주인|센터|사진|견적|계약|샘플|견본|날짜")
# 직접 하면 위험한 행동 · 약속과 책임 단정. 하지 말라는 말(NOT)이면 막지 않아요
BLOCK = re.compile(
    r"뜯어(?:서|\s*보|\s*내서|\s*내\s*보)|직접\s*(?:뜯|깨|갈|자르|잘라|떼)|깨(?:서|\s*보|뜨려)|갈아\s*(?:내서|내\s*보|서\s)"
    r"|그을려|태워|토치|(?<![구충])분해|퍼내|들이마|냄새를?\s*맡아|드릴로|뚫어|허물|톱으로|풀어\s*보"
    r"|(?:무상|환불|보상)[^.]{0,10}(?:해\s*드|해\s*줘|해야|받을\s*수|보장)|믿집이[^.]{0,24}(?:드려|드릴|고쳐|보상해|대신)"
    r"|물어\s*줘야|책임져야|(?:소송|재판)[^.]{0,12}이겨|명백한|명백히"
)
NOT = re.compile(r"지\s*(?:말|마|않|못)|안\s*돼")
HAZARD = re.compile(
    r"휘발유|시너|신나|락스|염산|석면|가스|누전|감전|전선|콘센트|멀티탭|차단기|화재"
)
CALM = re.compile(r"괜찮|돼요|상관없|문제없|필요(?:는|가)?\s*없|없이")
BECAUSE = re.compile(r"(?:으니|니까|므로|라서|때문에|(?<!아)니)[,\s]")


class Item(BaseModel):
    i: int
    v: Verdict


class Verdicts(BaseModel):
    items: list[Item]


@cache
def prompt() -> str:
    return PROMPT.read_text(encoding="utf-8")


def blocked(text: str) -> bool:
    """판정과 상관없이 근거 없이는 두지 않는 문장: 위험한 행동 · 약속, 위험물을 별일 아니라고 하는 말."""
    if NOT.search(text):
        return False
    return bool(BLOCK.search(text) or (HAZARD.search(text) and CALM.search(text)))


def plain(text: str) -> bool:
    """뜻 검사를 못 했을 때 근거 번호 없이 둘 문장: 까닭 · 위험 · 약속이 없는 할 일 안내만."""
    return bool(GUIDE.search(text) and TARGET.search(text)) and not (
        blocked(text) or HAZARD.search(text) or BECAUSE.search(text)
    )


async def judge(
    question: str,
    sentences: list[str],
    evidence: dict[str, str],
    notes: list[str],
    other: list[str] | None = None,
) -> dict[str, Verdict] | None:
    """문장(가린 글) → 판정. 호출 실패 · 빠진 판정이 있으면 None."""
    if not sentences:
        return {}
    data = {
        "근거": [{"ref": k, "글": data_text(v[:EVIDENCE_TEXT])} for k, v in evidence.items()],
        "고지": notes,
        "도구 결과": [data_text(x) for x in other or []],
        "고객 질문": data_text(check.mask(question)),
        "문장": [{"i": i, "글": data_text(t)} for i, t in enumerate(sentences)],
    }
    user = f"<자료>{json.dumps(data, ensure_ascii=False)}</자료>\n문장마다 판정해."
    try:
        out = await llm.structured("trade", Verdicts, [("system", prompt()), ("user", user)])
    except llm.LLMError:
        return None
    got: dict[int, Verdict] = {}
    for x in out.items:
        got[x.i] = max(got.get(x.i, x.v), x.v, key=RANK.__getitem__)
    if any(i not in got for i in range(len(sentences))):
        return None
    res: dict[str, Verdict] = {}
    for i, t in enumerate(sentences):
        res[t] = max(res.get(t, got[i]), got[i], key=RANK.__getitem__)
    return res
