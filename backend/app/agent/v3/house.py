"""이 집 답 모양(agent-08 2-0 · 2-0b의 무료 모드 판): 결론 한 줄 · 이 집 견적서 카드 · 업체에 요청할 말.

- 결론: 담당이 만든 첫 문장을 그대로 올린다(새 글을 짓지 않음).
- 이 집 견적서 카드: 질문과 맞는 표준견적서 줄을 계산 엔진 값 그대로 옮긴다(수량 · 단가 · 금액). 금액을 만들지 않는다.
- 업체에 요청할 말: 정해 둔 정중한 부탁 2줄. 숫자는 그 줄의 계산 값 글자만, 계산 값이 없으면 숫자를 쓰지 않는다.
  판정(하자예요 · 보상하세요)은 쓰지 않는다. 전문 공종이 제공한 문구를 쓰고, 기존 문구는 도배 · 목공 · 바닥 · 견적서 줄 질문에 붙인다.
"""

import re

from app.agent.v3.answer import Task
from app.agent.v3.quote_explain import match_line
from app.agent.v3.schemas import AgentAnswer, CompareTable, StandardLineFact, TableRow, UiCard
from app.agent.v3.templates import EXTRACT_SUMMARY_LEAD, josa

ON_ROUTES = ("trade", "quote_explanation")
ON_TRADES = ("dobae", "mokgong")  # 바닥은 주 담당이 바닥일 때만
PROBLEM = re.compile(
    r"곰팡|들뜸|들떠|들뜨|금\s*갔|갈라|누수|물\s*자국|결로|썩|깨짐|깨졌|벗겨|안\s*닫|흔들|그을|냄새|벌어|빈\s*소리|하자|보수|울어|운\s*곳"
)
# 고객이 물은 작업 이름(질문 글자 그대로 쓴다). 긴 것부터
WORK = re.compile(
    r"(퍼티\s*작업|빠데\s*작업|퍼티|빠데|핸디코트|초배지?|정배|부분\s*도배|천장\s*도배|철거|몰딩|걸레받이|문선|석고\s*보드|평탄화|단열\s*벽지|곰팡이\s*방지\s*처리|합지|실크\s*벽지|실크)"
)
TRADE_WORD = re.compile(r"도배|목공")
MONEY = re.compile(
    r"견적|얼마(?!나\s*(?:가|걸|버텨|써|오래|지나|갈))|금액|비용|단가|수량|합계|비싸|싸요|왜\s*\d|몇\s*(?:평|㎡|품)|\d\s*품|평이|㎡"
)
# 기간 · 보증을 묻는 말(문제 낱말이 있어도 원인 확인 부탁을 쓰지 않음)
PERIOD = re.compile(r"기간|언제|며칠|몇\s*(?:년|개월|달)|보증|얼마나\s*(?:가|돼|걸려|버텨|써)")
# 문제 낱말 → 업체에 말할 이름
PROBLEM_NAME = {
    "곰팡": "곰팡이",
    "들뜸": "벽지 들뜸",
    "들떠": "벽지 들뜸",
    "들뜨": "벽지 들뜸",
    "누수": "물 새는 곳",
    "물": "물 자국",
    "결로": "물방울 맺힘(결로)",
    "갈라": "갈라진 곳",
    "금": "금 간 곳",
    "벌어": "벌어진 틈",
    "울어": "벽지가 운 곳",
    "운": "벽지가 운 곳",
}
# 바닥 질문(공종 floor)의 문제 낱말 · 작업 이름 · 업체에 말할 이름
FLOOR_PROBLEM = re.compile(PROBLEM.pattern + r"|들떴|삐걱|단차|솟|찍혔|찍힌|긁혔|긁힌|변색")
FLOOR_WORK = re.compile(r"(레벨링|바탕\s*처리|걸레받이|덧방|철거)")
FLOOR_PROBLEM_NAME = {
    **PROBLEM_NAME,
    "들뜸": "바닥 들뜸",
    "들떠": "바닥 들뜸",
    "들뜨": "바닥 들뜸",
    "들떴": "바닥 들뜸",
    "벌어": "벌어진 이음매",
    "삐걱": "삐걱거리는 곳",
    "단차": "높이 차이",  # 괄호로 끝나면 조사가 '이(가)'가 돼요
    "솟": "솟아오른 곳",
    "찍": "찍힌 곳",
    "긁": "긁힌 곳",
    "변색": "색이 변한 곳",
    "울어": "바닥재가 운 곳",
    "운": "바닥재가 운 곳",
}
# 아직 생기지 않은 일을 묻는 바닥 질문('러그 깔면 썩어요?' · '오래 되면 냄새나나요?')에는 원인 확인 부탁이 딴말이에요
FLOOR_ASK = re.compile(
    r"(?:깔면|깔아도|덮으면|덮어도|붙이면|붙여도|오래\s*(?:되|쓰|두|깔)[가-힣]*)"
    r".{0,16}(?:썩|곰팡|냄새|들뜨|들떠|변색|벌어|울)[가-힣]{0,6}(?:나요|어요|아요|까요|음|함|피나요|나나요)\s*\?*$"
    r"|(?:심함|심한가요)\s*\?*$"
    r"|기\s?쉬(?:워요|운가요|울까요)\s*\?*$|(?:으면|[지나되]면)[^.?!]{0,24}수\s?있(?:어요|나요|을까요)\s*\?*$"
)
FLOOR_HAPPENED = re.compile(r"[았었였했됐졌났떴겼렸혔폈랐]|(?<!수 )있어요|있는데|는데")
STATE_NOTE = {
    "included": "합계에 들어가요",
    "bundled": "다른 줄에 묶여 있어요",
    "separate": "합계에 따로 들어가요",
    "optional": "고르면 더해요",
    "after_visit": "실측 뒤 업체가 정해요",
    "excluded": "이 집은 하지 않아요",
}


def _won(n: int) -> str:
    return f"{n:,}원"


def _qty(ln: StandardLineFact) -> str:
    if ln.qty is None:
        return ""
    q = int(ln.qty) if float(ln.qty).is_integer() else ln.qty
    return f"{q}{ln.unit}"


def _card(ln: StandardLineFact) -> UiCard | None:
    """이 집 견적서 줄 카드: 계산 값이 하나라도 있을 때만."""
    rows: list[TableRow] = []
    if ln.qty is not None or ln.unit_price is not None:
        here = " · ".join(x for x in (_qty(ln), _won(ln.unit_price) if ln.unit_price else "") if x)
        rows.append(
            TableRow(cells=["수량 · 단가", here, "실제로 할 곳만 셌는지, 공급 평 전체로 셌는지"])
        )
    if ln.amount is not None:
        rows.append(
            TableRow(cells=["금액", _won(ln.amount), f"업체 견적서에 {ln.name} 금액이 따로 있는지"])
        )
    elif ln.state == "after_visit":
        rows.append(
            TableRow(cells=["금액", "실측 뒤 업체가 정해요", "대략적인 범위를 먼저 물어보기"])
        )
    if not rows:
        return None
    rows.append(TableRow(cells=["합계", STATE_NOTE.get(ln.state, ""), "견적서 합계에 들었는지"]))
    return UiCard(
        kind="house",
        title=f"이 집 견적서의 {ln.name}",
        table=CompareTable(
            cols=["항목", "이 집", "확인할 점"], rows=rows, sources=["이 집 표준견적서(믿집 계산)"]
        ),
    )


def _vendor(q: str, ln: StandardLineFact | None, floor: bool = False) -> tuple[str, ...]:
    """업체에 그대로 보낼 정중한 부탁 2줄(고객이 먼저 줄 것 하나 · 마지막은 견적서에 적어 달라)."""
    if ln is not None:
        name = ln.name
        qty = f" 수량은 {_qty(ln)}로 표시되어 있어요." if ln.qty is not None else ""
        first = (
            f"이 집 표준견적서의 {name} 항목은 ‘{STATE_NOTE[ln.state]}’로 표시되어 있어요."
            f"{qty} 업체 견적에도 같은 작업 범위가 적용되는지 확인해 주세요."
        )
        return (
            first,
            f"실제로 진행할 작업 범위와 추가 금액이 있으면 {name} 항목과 구분해 견적서에 적어 주세요.",
        )
    work = (FLOOR_WORK if floor else WORK).search(q)
    bad = (FLOOR_PROBLEM if floor else PROBLEM).search(q)
    names = FLOOR_PROBLEM_NAME if floor else PROBLEM_NAME
    photo = "바닥 사진" if floor else "벽 사진"
    if floor and bad and FLOOR_ASK.search(q) and not FLOOR_HAPPENED.search(q):
        return ()
    if bad and not PERIOD.search(
        q
    ):  # '보수 기간은 언제까지?'처럼 기간을 물으면 원인 확인 부탁이 아니에요
        stem = next((v for k, v in names.items() if k in bad.group(0)), "")
        what = stem or (work.group(1) if work else "이 부분")
        return (
            f"{josa(what, '이', '가')} 왜 그런지 원인부터 확인해 주실 수 있을까요? 그 자리 사진을 먼저 보내 드릴게요.",
            "어떻게 고칠지와 그 비용을 견적서에 따로 나눠 적어 주세요.",
        )
    if work and not (floor and PERIOD.search(q)):  # 바닥 기간 질문에 작업 부탁 줄은 딴말이에요
        w = work.group(1)
        return (
            f"우리 집에 {josa(w, '이', '가')} 필요한지 알고 싶어요. {photo}을 보내 드리면 확인해 주실 수 있을까요?",
            f"필요하면 작업 범위와 금액을 견적서에 {w} 줄로 나눠 적어 주세요.",
        )
    return ()


def shape(
    ans: AgentAnswer,
    task: Task,
    trade: str | None = None,
    *,
    vendor_request: tuple[str, ...] | None = None,
    price_requested: bool | None = None,
) -> AgentAnswer:
    """마지막 검사를 마친 답에 이 집 답 모양을 입힌다. 해당하지 않으면 답을 그대로 돌려준다."""
    trades = set(task.trades) | ({trade} if trade else set())
    floor = (trade or (task.trades[0] if task.trades else "")) == "floor"
    has_house_rules = bool(trades & set(ON_TRADES)) or floor or task.route == "quote_explanation"
    if task.route not in ON_ROUTES or not (has_house_rules or vendor_request):
        return ans
    if ans.failed or ans.ask is not None or not ans.sections or not ans.sections[0].sentences:
        return ans  # 되묻는 턴은 결론 · 부탁 줄을 붙이지 않는다
    ln = None
    shows_quote_total = task.route == "quote_explanation" and any(
        box.ref == "standard.total" for box in ans.calc
    )
    # 견적 설명 길이거나 금액 · 수량을 묻는 말이 있을 때만 이 집 견적서 줄을 붙여요(곰팡이 질문에 '벽지' 줄이 붙지 않게)
    if (
        has_house_rules
        and not shows_quote_total
        and task.facts
        and task.facts.standard
        and (
            task.route == "quote_explanation"
            or (price_requested is not False and MONEY.search(task.text))
        )
    ):
        # 공종 이름(도배 · 목공)만으로는 줄을 고르지 않아요('도배 얼마예요?'에 벽 도배 줄 하나만 붙지 않게)
        if task.ctx.mode == "llm":
            ln = next(
                (
                    line
                    for line in task.facts.standard.lines
                    if any(box.ref == f"standard.lines.{line.key}" for box in ans.calc)
                ),
                None,
            )
        else:
            ln = match_line(TRADE_WORD.sub(" ", task.text), task.facts.standard.lines)
    # 칸 답 턴('네' · '거실')은 되물은 원래 질문과 합쳐 부탁 줄을 고른다
    question = f"{task.asked} {task.text}" if task.slot else task.text
    if vendor_request is not None and ln is None:
        vendor = vendor_request
    else:
        vendor = _vendor(question, ln, floor) if has_house_rules else ()
    card = _card(ln) if ln is not None else None
    if not vendor and card is None:
        return ans
    first, *rest = ans.sections
    said = list(first.sentences)
    if (
        said[0].text == EXTRACT_SUMMARY_LEAD
    ):  # 채움 글('믿집 자료를 보면 이래요.')은 결론이 아니에요
        said = said[1:]
    if not said:
        return ans
    # 인용 필드가 없는 lead로 옮기면 문장별 근거가 사라지므로 본문에 한 번만 둔다.
    lead = "" if said[0].cites else said[0].text
    remaining = said if said[0].cites else said[1:]
    sections = rest
    if remaining or first.caution or first.tip or first.sources:
        sections = [first.model_copy(update={"sentences": remaining}), *rest]
    cards = list(ans.cards)
    if card is not None:
        cards.insert(0, card)
    return ans.model_copy(
        update={
            "lead": lead,
            "vendor": list(vendor),
            "sections": sections,
            "cards": cards,
        }
    )
