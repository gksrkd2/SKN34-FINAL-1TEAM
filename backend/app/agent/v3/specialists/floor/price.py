"""바닥 금액 질문에 쓸 계산 값 고르기. 금액은 facts.floor(계산 엔진)만 옮기고 여기서 만들지 않아요.

- 강마루 · 장판(두께 셋)만 금액이 있어요. 강화 · 원목 · 합판마루 · 데코타일은 업체 견적에서 확인해요.
- 종류를 모르면 금액보다 먼저 마루인지 장판인지 물어요. 그래도 모르면 네 값을 나란히 보여요.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from app.agent.v3.policy import policy_of

if TYPE_CHECKING:
    from app.agent.v3.answer import Part, Task
    from app.agent.v3.schemas import FloorQuoteFact, ProjectFacts

KANG, SHEETS = "kang", ("sheet22", "sheet32", "sheet50")
# 되묻기 단추(spec.py floor.sheet_thick) → 계산 값
THICK = {"얇은 편(2.2T)": "sheet22", "보통(3T 안팎)": "sheet32", "두꺼운 쿠션(4.5~5T)": "sheet50"}
SHEET = re.compile(r"장판|모노륨|펫\s?트|PVC\s?시트", re.IGNORECASE)
MM = re.compile(r"(\d(?:\.\d)?)\s?(?:T|㎜|mm|밀리|미리)", re.IGNORECASE)
MARU = re.compile(r"마루")
KANG_WORD = re.compile(r"강\s?마루")
TILE = re.compile(r"타일|포세린|폴리싱|테라조")
PYEONG = re.compile(r"\d\s?평")
NO_QUOTE = ("강화마루", "원목마루")  # 되묻기 단추에 있지만 견적 근거가 없는 마루
# 금액을 묻는 말. '얼마나 까다로워요' · '폼알데하이드는 얼마까지' · '두께가 얼마예요'는 금액이 아니에요
PRICE = re.compile(
    r"(?:시공|공사|자재|재료|인건|설치|교체)비|비용|가격|금액|평당|단가|시세|예산|비싸|비싼|저렴|싸게|싼\s*편|돈이?\s*(?:들|드|많이)"
    r"|(?<!까지 )얼마(?!까지|나)"
    r"|얼마나\s*(?:들|드나|드는|나와|나오|나가|하나|할까|해요|해야|돼요|되나|될까|비싸|싸)"
)
COST = re.compile(
    r"(?:시공|공사|자재|재료|인건|설치|교체)비(?:가|는|용)?\s*(?:얼마|알려|궁금|좀|요\s*\?|\?)"
)
# 값이 아니라 까닭 · 방식을 묻는 말('어떻게 정해져요' · '더 나오는 이유' · '더 비싸져요')과
# 돈을 더 줘야 하는지 묻는 말('추가 비용을 달라는데')은 카드가 답해요
WHY = re.compile(
    r"어떻게\s*(?:정해|계산|나뉘)|이유|왜\s|(?:뭐|무엇)에\s*따라|(?:뭘|무엇을)\s*보고"
    r"|비싸(?:져|지나|질)|(?:비용|금액|돈)(?:을|를)?\s*(?:더\s*)?(?:달라|요구|줘야|내야)"
)
NOT_PRICE = re.compile(
    r"(?:두께|폭|너비|길이|높이|크기|함수율|온도|농도|방출|기준|기간|수명)[가-힣]{0,4}\s*(?:보통|대략|대충)?\s*얼마나?\s*(?:예요|에요|인가|하나|돼요|되나|될까|일까)?"
)
# 바닥을 새로 까는 값이 아닌 일. 부분 수리 · 매트는 늘, 걷어내기 · 청소 등은 까는 말이 없을 때
PART = re.compile(r"부분|한\s?장|일부|보수|수리|고치|고쳐|때우|찍힌|매트")
WORK = re.compile(
    r"철거|걷어|뜯|제거|걸레받이|굽도리|문턱|왁스|광택|청소|코팅|난방|배관|보일러|레벨링|수평|방음|폐기물"
)
INSTALL = re.compile(r"깔|시공|새로|교체|바꾸|바꿔")
# 금액을 내지 않는 일의 이름. 앞의 넷은 '부분 보수'보다 먼저예요(보일러 수리 · 걸레받이 교체)
WORK_NAMES = (
    ("매트", re.compile(r"매트")),
    ("난방 배관 공사", re.compile(r"배관|보일러|난방\s*(?:공사|교체)")),
    ("걸레받이", re.compile(r"걸레받이|굽도리")),
    ("문턱", re.compile(r"문턱")),
    ("기존 바닥 걷어내기", re.compile(r"철거|걷어|뜯|제거")),
    ("폐기물 처리", re.compile(r"폐기물")),
    ("청소 · 코팅", re.compile(r"왁스|광택|청소|코팅")),
    ("바닥 수평 맞추기", re.compile(r"레벨링|수평")),
    ("방음 공사", re.compile(r"방음")),
    ("난방 공사", re.compile(r"난방")),
)
# 견적 근거가 없어 금액을 내지 않는 바닥재
OTHERS = (
    ("강화마루", re.compile(r"강화\s?마루")),
    ("원목마루", re.compile(r"원목\s?마루")),
    ("합판마루", re.compile(r"합판\s?마루|온돌\s?마루")),
    ("데코타일", re.compile(r"데코\s?타일|(?:PVC|비닐)\s?타일|LVT|LVP", re.IGNORECASE)),
)

CHECK = "금액은 실측 뒤 업체 견적서에서 확인해요."
INTRO = "시장 단가로 낸 참고 금액이라 우리 집 표준견적서 합계에는 안 들어가요."
MARU_KANG = "마루는 강마루 기준으로 계산했어요."
LEFT_OUT = "운송비와 이윤까지 넣었고, 걷어내기 · 걸레받이 · 현관과 발코니 타일은 빠졌어요."
OWN_AREA = "말씀하신 평수가 아니라 이 공사에 넣은 면적으로 계산했어요."
NO_PRICE = "{names} 금액은 업체 견적서에서 확인해요. 바닥재는 강마루 · 장판만 계산해요."
NO_PRICE_TOO = "{names} 금액은 믿집이 계산하지 않아요."  # 금액이 있는 바닥재와 같이 물었을 때
NO_THICK = "{names} 금액은 업체 견적서에서 확인해요. 장판은 2.2T · 2.7~3.2T · 4.5~5T만 계산해요."
OTHER_THICK = "말씀하신 두께의 장판"
NO_WORK = "{names} 금액은 업체 견적서에서 확인해요. 믿집은 바닥을 새로 까는 금액만 계산해요."
NO_AREA = "기본 정보에 집 면적을 넣어 두면 강마루 · 장판 금액을 계산해 드려요."
ASK_FIRST = "강마루와 장판만 금액을 계산해 드려요. 바닥재부터 골라 주세요."


@dataclass(frozen=True)
class Pick:
    """keys: 보일 계산 값. others: 금액이 없는 바닥재 이름. ask: 종류부터 물을지.
    work: 새로 까는 값이 아닌 일의 이름(걷어내기 · 부분 보수 등).
    maru: '마루'라고만 해서 강마루 값으로 보이는지."""

    keys: tuple[str, ...] = ()
    others: tuple[str, ...] = ()
    ask: bool = False
    work: str = ""
    maru: bool = False


@dataclass(frozen=True)
class Answer:
    """head: 금액을 말하는 첫 줄. lines: 그 뒤 글. refs: 계산 상자 번호. ask: 종류부터 물을지."""

    head: str = ""
    lines: list[str] = field(default_factory=list)
    refs: list[str] = field(default_factory=list)
    ask: bool = False


def asked_price(task: Task) -> bool:
    text = f"{task.asked} {task.text}"
    asked = "price" in policy_of(text) or COST.search(text)
    return bool(asked and not WHY.search(text) and PRICE.search(NOT_PRICE.sub("", text)))


def _thickness(text: str) -> tuple[str, ...] | None:
    """장판 두께 말 → 계산 값. 견적에 없는 두께(1.8 · 6T 등)면 빈 값, 두께 말이 없으면 None."""
    got = [float(m) for m in MM.findall(text)]
    if not got:
        return None
    out = []
    for t in got:
        if 2 <= t <= 2.3:
            out.append("sheet22")
        elif 2.5 <= t <= 3.2:
            out.append("sheet32")
        elif 4.5 <= t <= 5:
            out.append("sheet50")
    return tuple(dict.fromkeys(out))


def _work(text: str) -> str:
    """새로 까는 값이 아닌 일의 이름. 부분 수리는 무엇을 뜯는지보다 먼저예요."""
    names = [n for n, pat in WORK_NAMES if pat.search(text)]
    if PART.search(text):
        return next((n for n, _ in WORK_NAMES[:4] if n in names), "부분 보수")
    return " · ".join(n for n in names if n != "난방 공사" or len(names) == 1)


def pick(text: str, brief: dict[str, str]) -> Pick:
    """고객 말과 고른 칸(brief: floor.kind · maru_type · sheet_thick) → 보일 계산 값."""
    if PART.search(text) or (WORK.search(text) and not INSTALL.search(text)):
        return Pick(work=_work(text))
    others = tuple(name for name, pat in OTHERS if pat.search(text))
    rest = text
    for _, pat in OTHERS:
        rest = pat.sub("", rest)
    keys: list[str] = []
    maru = False
    sort = brief.get("floor.maru_type")
    if MARU.search(rest):  # 강마루 · 그냥 마루
        if sort in NO_QUOTE and not KANG_WORD.search(rest):
            others += (sort,)
        else:
            keys.append(KANG)
            maru = not KANG_WORD.search(rest) and sort != "강마루"
    if SHEET.search(rest):
        thick = _thickness(rest)
        if thick is None and (t := THICK.get(brief.get("floor.sheet_thick", ""))):
            thick = (t,)
        if thick == ():
            others += (OTHER_THICK,)
        keys += thick if thick is not None else SHEETS
    if keys or others:
        return Pick(tuple(keys), others, maru=maru)
    if TILE.search(
        rest
    ):  # 도기질 타일. 바닥재 말과 같이 나오면 깔려 있던 타일일 수 있어 바닥재만 봐요
        return Pick((), ("타일",))
    kind = brief.get("floor.kind")
    if kind == "마루":
        if sort in NO_QUOTE:
            return Pick((), (sort,))
        return Pick((KANG,), maru=sort != "강마루")
    if kind == "장판":
        t = THICK.get(brief.get("floor.sheet_thick", ""))
        return Pick((t,) if t else SHEETS)
    if kind == "데코타일":
        return Pick((), ("데코타일",))
    if kind == "아직 몰라요":
        return Pick((KANG, *SHEETS))
    return Pick(ask=True)


def refs_of(quotes: list[FloorQuoteFact]) -> list[str]:
    """하나면 줄과 합계, 여럿이면 합계만(견주기)."""
    if len(quotes) == 1:
        q = quotes[0]
        return [*(f"floor.{q.key}.{ln.key}" for ln in q.lines), f"floor.{q.key}.total"]
    return [f"floor.{q.key}.total" for q in quotes]


def won(n: int) -> str:
    """문장 속 금액 표기(화면의 won과 같은 꼴). 값은 바꾸지 않고 모양만: 4609000 → '460만 9,000원'."""
    man, rest = divmod(n, 10_000)
    if not man:
        return f"{rest:,}원"
    return f"{man:,}만 {rest:,}원" if rest else f"{man:,}만 원"


def _area(f: ProjectFacts | None) -> str:
    """'전용 84.9㎡'. 면적을 모르면 빈 글."""
    if f is None or f.area_m2 is None:
        return ""
    basis = {"supply": "공급 ", "exclusive": "전용 "}.get(f.area_basis or "", "")
    return f"{basis}{f.area_m2:g}㎡"


def _name(q: FloorQuoteFact) -> str:
    """문장 속 이름: '장판 2.7 ~ 3.2T' → '2.7~3.2T 장판'(조사가 붙기 쉬운 차례)."""
    head, _, size = q.name.partition(" ")
    return f"{size.replace(' ~ ', '~')} {head}" if size else head


def _shown(quotes: list[FloorQuoteFact]) -> list[tuple[str, list[int]]]:
    """첫 줄에 보일 (이름, 금액). 장판 두께 셋을 다 보이면 '장판'으로 묶어 가장 싼 값과 비싼 값만."""
    sheets = [q.total for q in quotes if q.key in SHEETS]
    if len(sheets) < len(SHEETS):
        return [(_name(q), [q.total]) for q in quotes]
    out = [(_name(q), [q.total]) for q in quotes if q.key not in SHEETS]
    return [*out, ("장판", [min(sheets), max(sheets)])]


def head_of(quotes: list[FloorQuoteFact], facts: ProjectFacts | None) -> str:
    """첫 줄에 둘 금액 글. 계산 엔진 합계를 그대로 옮겨요."""
    from app.agent.v3.templates import josa

    where = f"우리 집({a}) 기준 " if (a := _area(facts)) else ""
    each = ", ".join(
        f"{josa(name, '은', '는')} {'~'.join(won(t) for t in totals)}"
        for name, totals in _shown(quotes)
    )
    return f"{where}{each}이에요(부가세 포함)."


def said(task: Task, got: Answer, texts: list[str]) -> bool:
    """앞 두 문장 안에 첫 줄 금액을 모두 말했는지(말했으면 첫 줄을 더 붙이지 않아요)."""
    keys = {r.split(".")[1] for r in got.refs}
    quotes = [q for q in (task.facts.floor if task.facts else []) if q.key in keys]
    text = " ".join(texts[:2])
    totals = [t for _, each in _shown(quotes) for t in each]
    return all(f"{t:,}" in text or won(t).removesuffix("원").strip() in text for t in totals)


def _no_price(others: tuple[str, ...]) -> list[str]:
    """금액이 없는 바닥재 글. 견적에 없는 두께의 장판은 계산하는 두께를 알려요."""
    names = " · ".join(n for n in others if n != OTHER_THICK)
    out = [NO_PRICE.format(names=names)] if names else []
    return [*out, NO_THICK.format(names=OTHER_THICK)] if OTHER_THICK in others else out


def answer(task: Task, brief: dict[str, str]) -> Answer:
    p = pick(task.asked if task.slot else task.text, brief)  # 칸 답은 brief에 들어 있어요
    if p.ask:
        return Answer(lines=[ASK_FIRST], ask=True)
    if p.work:
        return Answer(lines=[NO_WORK.format(names=p.work)])
    no_price = _no_price(p.others)
    if not p.keys:
        return Answer(lines=no_price)
    have = {q.key: q for q in (task.facts.floor if task.facts else [])}
    quotes = [have[k] for k in p.keys if k in have]
    if not quotes:
        return Answer(lines=[NO_AREA, *no_price])
    own = [OWN_AREA] if PYEONG.search(task.asked if task.slot else task.text) else []
    kang = [MARU_KANG] if p.maru else []
    too = [NO_PRICE_TOO.format(names=" · ".join(p.others))] if p.others else []
    lines = [*kang, INTRO, *own, LEFT_OUT, *too, CHECK]
    return Answer(head_of(quotes, task.facts), lines, refs_of(quotes))


def apply(task: Task, part: Part, knowledge_line: str) -> Part:
    """규칙 흐름 답의 '도배 · 목공만 계산' 글을 바닥 금액 글과 계산 상자로 바꿔요."""
    from app.agent.v3 import templates
    from app.agent.v3.agent_desk import picked
    from app.agent.v3.answer import calc_box
    from app.agent.v3.schemas import AskSlot, Sentence
    from app.agent.v3.trades import BY_CODE

    got = answer(task, picked(task, "floor"))
    texts = [got.head, *got.lines] if got.head else got.lines
    for sec in part.sections:
        i = next((n for n, x in enumerate(sec.sentences) if x.text == knowledge_line), None)
        if sec.source == "template" and i is not None:
            sec.sentences[i : i + 1] = [Sentence(text=t) for t in texts]
            break
    else:  # 칸 답 턴처럼 정책 글이 없으면 앞에 둬요
        sec = templates.section(texts, title="[바닥]", route="trade", trade="floor")
        part.sections.insert(0, sec)
    part.calc += [b for r in got.refs if (b := calc_box(r, task.facts)) is not None]
    # 금액 글에 확인할 곳이 들어 있어서 '모름 · 물어보세요' 줄은 겹쳐요
    where = templates.UNKNOWN_WHERE.format(where=BY_CODE["floor"].check_where)
    part.unknown = [u for u in part.unknown if u not in (templates.UNKNOWN, where)]
    if got.ask and part.ask is None and not task.slot:
        s = next(s for s in BY_CODE["floor"].slots if s.key == "floor.kind")
        part.ask = AskSlot(trade="floor", slot=s.key, question=s.question, options=list(s.options))
    return part


def estimate(task: Task, brief: dict[str, str]) -> dict | None:
    """floor_estimate 도구가 돌려줄 금액 값. 표준견적서에 바닥 줄이 있으면 그 줄을 쓰게 None.
    금액을 묻지 않았으면(기간 질문 등) 금액 상자 · 종류 되묻기를 붙이지 않아요."""
    f = task.facts
    if f and f.standard and any(ln.trade == "floor" for ln in f.standard.lines):
        return None
    got = answer(task, brief) if asked_price(task) else Answer()
    have = {q.key: q for q in (f.floor if f else [])}
    keys = list(dict.fromkeys(r.split(".")[1] for r in got.refs))
    return {
        "refs": got.refs,
        "say": got.lines,
        "ask_first": "floor.kind" if got.ask else None,
        "quotes": [
            {
                "ref": f"floor.{k}.total",
                "name": have[k].name,
                "total": have[k].total,
                "note": f"{_area(f)} 집 전체(욕실 · 현관 · 발코니 빼고), 부가세 포함".strip(),
                "lines": [ln.model_dump(include=LINE) for ln in have[k].lines],
            }
            for k in keys
        ]
        or "아직 계산이 없어요",
    }


LINE = {"name", "qty", "unit", "unit_price", "amount"}
