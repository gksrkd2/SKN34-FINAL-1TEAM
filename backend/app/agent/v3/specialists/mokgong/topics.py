"""목공 대상과 상담 목적을 분리한다. 질문 문장 대신 자재·작업 개념으로 후보를 고른다."""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Topic:
    name: str
    pattern: re.Pattern
    aliases: str
    weight: float = 1.0


def _topic(name: str, pattern: str, aliases: str, weight: float = 1.0) -> Topic:
    return Topic(name, re.compile(pattern, re.IGNORECASE), aliases, weight)


TOPICS = (
    _topic("asbestos", r"석면|밤라이트|천장\s*텍스", "석면 천장재 조사 전문기관", 2.5),
    _topic(
        "escape",
        r"경량\s*칸막이.{0,15}(?:대피|피난)|(?:대피|피난|옆집|옆\s*세대).{0,15}(?:벽|칸막이)|경량\s*칸막이.{0,12}(?:베란다|발코니)",
        "발코니 경량칸막이 피난 대피",
        2.4,
    ),
    _topic(
        "structure",
        r"(?<!비)내력벽|비내력벽|구조벽|기둥|보\s*(?:철거|절단)|(?:벽|가벽|칸막이).{0,18}(?:헐|허물|철거|두드려|부수|없애|뜯)|벽을?\s*터",
        "내력벽 비내력벽 철거 구조 도면",
        2.4,
    ),
    _topic(
        "sprinkler",
        r"스프링클러|화재\s*감지기|소방\s*설비|방화\s*구획",
        "소방 설비 스프링클러 헤드",
        2.4,
    ),
    _topic(
        "load",
        r"벽걸이|브라[켓킷]|브래[킷켓]|매립.{0,8}(?:TV|티비)|(?:TV|티비|텔레비전).{0,12}(?:매립|걸|고정|보강)|실링\s*팬|무거운\s*(?:선반|조명|장|물건)|(?:하중|보강재)",
        "하중 보강 고정 벽체 천장",
        2.1,
    ),
    _topic(
        "door_gap",
        r"문턱|(?:문|문짝|방문)\s*(?:밑|아래|하부)|모헤어|도어\s*스윕|(?:문|문짝).{0,10}(?:바람|문풍지|틈새)",
        "방문 문턱 문짝 하부 틈 모헤어",
        2.1,
    ),
    _topic(
        "door_fit",
        r"(?:문짝|문틀|방문|도어|문이).{0,24}(?:안\s*맞|않\s*맞|뒤틀|휘|뻑뻑|안\s*닫|잘\s*닫히지|닫히지|안\s*열|끌리|걸리|흔들|처[졌짐]|수직|수평)|(?:뒤틀|휘|안\s*맞|경첩).{0,10}(?:문짝|문틀|방문)",
        "문짝 문틀 경첩 수직 수평 여닫힘",
        2.0,
    ),
    _topic(
        "door_moisture",
        r"(?:욕실|화장실|물기|습기).{0,15}(?:문짝|나무\s*문|문틀|방문|도어)|(?:문짝|문틀|방문|도어).{0,15}(?:불어|부풀|썩|습기|물기|벗겨)",
        "욕실 문짝 습기 하부 손상",
        1.9,
    ),
    _topic(
        "door_hardware",
        r"경첩|힌지|손잡이|래치|캐치박스|도어\s*록|도어\s*락|철물",
        "문 경첩 힌지 손잡이 철물",
        1.65,
    ),
    _topic(
        "door_type",
        r"여닫이|미닫이|슬라이딩\s*(?:도어|문)|포켓\s*도어|히든\s*도어|숨김\s*문",
        "여닫이 미닫이 슬라이딩 도어",
        1.9,
    ),
    _topic(
        "door_material",
        r"\bABS\b|멤브레인|무늬목|(?:문|도어).{0,10}(?:소재|재질)|원목\s*(?:문|도어)",
        "ABS 원목 무늬목 멤브레인 문짝",
        1.9,
    ),
    _topic(
        "door_frame", r"문틀|문선|문\s*틀|문\s*선|케이싱|도어\s*프레임", "문틀 문선 프레임", 1.35
    ),
    _topic(
        "door",
        r"문짝|방문(?!판매|객|하(?:다|시|세|실)|\s*(?:예약|일정|요청|시간|날짜))|실내\s*문|나무\s*문|(?:방|거실|욕실|화장실)\s*문(?!제|의)|도어(?!락|록)|출입문",
        "방문 문짝 문틀",
        1.0,
    ),
    _topic(
        "minus",
        r"마이너스\s*몰딩|마이너스몰딩|쉐도우\s*(?:갭|라인)|섀도우\s*갭|음각\s*몰딩",
        "마이너스 몰딩 홈",
        2.0,
    ),
    _topic(
        "no_molding",
        r"무\s*몰딩|몰딩\s*(?:없[이애]|안\s*달)|제로\s*몰딩",
        "무몰딩 벽 천장 평탄",
        2.0,
    ),
    _topic(
        "baseboard",
        r"걸레\s*받이|굽도리|스커팅|스커트\s*보드|히든\s*걸레받이",
        "걸레받이 굽도리",
        1.7,
    ),
    _topic("molding", r"몰딩|몰딩재|크라운\s*몰딩|갈매기\s*몰딩|평몰딩", "천장 몰딩", 1.2),
    _topic(
        "coffered",
        r"우물\s*천장|우물천정|등\s*박스|단\s*내림|평\s*천장|평천정",
        "우물천장 평천장 단내림",
        1.8,
    ),
    _topic("curtain", r"커튼\s*박스|커텐\s*박스|커튼\s*레일", "커튼박스 천장", 2.0),
    _topic("access", r"점검구|검사구|점검\s*패널", "천장 점검구 검사구", 2.0),
    _topic(
        "ceiling_frame",
        r"천[장정]\s*틀|반자\s*대|달대|반자\s*틀|천장\s*골조",
        "목조 천장틀 반자대 달대",
        1.9,
    ),
    _topic(
        "ceiling_defect",
        r"천[장정].{0,20}(?:단차|처[짐졌]|내려앉|기울|떨어|갈라|균열)|(?:단차|처짐|내려앉).{0,12}천[장정]",
        "천장 단차 처짐 지지 상태",
        2.2,
    ),
    _topic(
        "ceiling",
        r"천[장정]\s*(?:틀|수평|평탄|공사|목공|마감|석고|높이)|평탄화|천[장정]",
        "천장 평탄화 천장틀",
        1.0,
    ),
    _topic(
        "partition",
        r"가\s*벽|칸막이|파티션|경량\s*(?:벽|철골|칸막이)|스[터타]드|깔도리|샛기둥",
        "가벽 칸막이 스터드",
        1.5,
    ),
    _topic("soundproof", r"방음|차음|흡음|소리\s*(?:차단|새)", "칸막이 차음 흡음 방음", 2.0),
    _topic(
        "fastener",
        r"(?:스터드|각재|샛기둥).{0,18}(?:구멍|홈|따내|절단|천공)|(?:배관|배선).{0,15}(?:스터드|각재)",
        "스터드 구멍 홈 배관",
        2.1,
    ),
    _topic(
        "bond",
        r"떡\s*가베|석고\s*본드|(?:석고|합판).{0,12}(?:접착|본드|직접\s*붙|틀\s*없이)|접착\s*붙임",
        "석고보드 본드 접착 붙임",
        2.0,
    ),
    _topic(
        "patch",
        r"(?:석고|보드|벽).{0,15}(?:구멍|흠집|깨졌|이음매.{0,8}갈라|보수)|조인트\s*테이프|메쉬\s*테이프",
        "석고보드 이음매 퍼티 보수",
        2.0,
    ),
    _topic("gypsum", r"석고\s*(?:보드|판)|석고|방수\s*보드|방화\s*보드", "석고보드 방화 방수", 1.4),
    _topic(
        "wood",
        r"목재|각재|각목|다루끼|다루키|투바이(?:포)?|합판|MDF|PB\b|OSB|집성목|원목|함수율|방부\s*목|방부처리",
        "목재 각재 합판 함수율",
        1.35,
    ),
    _topic("foam", r"우레탄\s*폼|우레탄폼|폼건|발포\s*폼|충전\s*폼", "우레탄폼 충전 팽창", 2.0),
    _topic("condensation", r"결로|곰팡이|열교|물방울\s*맺|습기\s*차", "결로 단열 누수 습기", 1.9),
    _topic(
        "insulation",
        r"단열|보온재|압출법|압축\s*스티로폼|\bXPS\b|\bEPS\b|\bPF\b|열반사|방습층|기밀",
        "단열재 열교 방습",
        1.45,
    ),
    _topic(
        "wainscot",
        r"웨인스코팅|웨인스코트|템바\s*보드|루버|벽\s*장식",
        "웨인스코팅 템바보드 벽 장식",
        1.8,
    ),
    _topic(
        "cabinet", r"붙박이장|붙박이\s*장|수납장|상부장|장롱|옷장", "붙박이장 문 개폐 치수", 1.3
    ),
    _topic(
        "cure",
        r"양생|경화|굳[기을고]|마르[기고면]|건조|(?:목공|석고|폼).{0,20}(?:바로|곧바로).{0,12}도배|보양",
        "경화 건조 석고본드 도배",
        1.65,
    ),
    _topic("protection", r"보양|손상\s*방지|오염\s*방지", "보양 기존 마감 보호", 1.85),
    _topic(
        "substrate",
        r"바탕면|바탕\s*(?:강도|상태|검사)|면의\s*정밀도|평활도",
        "바탕면 강도 건조 평활도",
        1.85,
    ),
    _topic(
        "storage",
        r"자재.{0,12}(?:보관|반입|적치)|보드.{0,12}(?:젖|보관)|목재.{0,12}(?:젖|보관|적치)|고임목",
        "목공 자재 보관 반입",
        1.85,
    ),
    _topic(
        "finish",
        r"도배|벽지|필름|시트지|도장|페인트|도색|칠(?:하|해|할|하면)",
        "마감 도배 필름 도장",
        0.6,
    ),
    _topic(
        "electrical",
        r"전기|배선|콘센트|스위치|조명|매입등|다운라이트|전등",
        "전기 배선 조명 목공 순서",
        0.7,
    ),
    _topic("general", r"목공|목수|내장\s*공", "목공", 0.65),
)
BY_TOPIC = {t.name: t for t in TOPICS}

_GOALS = (
    ("safety", r"안전|위험|위해|화재|피난|내력벽|내화|난연|불연|추락|감전|석면|유해|하중|버텨"),
    ("legal", r"법적|허가|신고|규정|책임|보상|보증|하자.{0,8}(?:판정|기준|요구)|요구.{0,8}가능"),
    ("price", r"얼마(?!나\s*(?:걸|오래))|비용|가격|금액|단가|인건비|자재비|시공비|견적|품셈|일당"),
    ("period", r"며칠|몇\s*일|기간|얼마나\s*걸|하루|이틀|언제\s*끝|시간.{0,5}걸"),
    (
        "defect",
        r"하자|고장|불량|뒤틀|휘[어었]|안\s*맞|안\s*닫|잘\s*닫히지|닫히지|벌어|틈|떨어|들뜨|들떠|흔들|부풀|썩|처[짐졌]|내려앉|단차|금\s*가|갈라|곰팡이|물자국|바람.{0,8}(?:들어|새)|왜\s*그",
    ),
    ("diy", r"셀프|직접\s*(?:하|해|교체|바꾸|달|시공|붙|칠)|혼자|DIY"),
    ("order", r"순서|먼저|나중|전[에후]|다음|끝나고|이후|뒤에|후에|이어서|같이|도배\s*없이"),
    (
        "choose",
        r"추천|골라|고르|선택|어떤\s*(?:게|것|걸|쪽)|뭐가\s*(?:나|좋)|뭘로|중\s*뭐|할지|갈지|바꿀지|차이|비교|대신|리폼|어울",
    ),
    ("material", r"종류|재질|소재|등급|두께|재료|제품별|특성|성능"),
    ("meaning", r"뭐예요|뭔가요|뭐야|무슨\s*뜻|무엇|정의|무슨\s*말"),
    ("prep", r"준비|확인|점검|체크|실측|치수|어디까지|무엇을\s*정|뭘\s*정"),
    (
        "method",
        r"방법|어떻게|가능|할\s*수|해도|돼요|되나요|해야|해야\s*하|시공|교체|붙이|달아|설치|보강|바꾸|고치",
    ),
)
GOALS = tuple((k, re.compile(p, re.IGNORECASE)) for k, p in _GOALS)
RISK_TOPICS = frozenset(
    {"escape", "structure", "sprinkler", "load", "fastener", "ceiling_defect", "asbestos"}
)
CONTEXT_TOPICS = frozenset({"finish", "electrical", "general"})


def topics(text: str) -> tuple[str, ...]:
    return tuple(t.name for t in TOPICS if t.pattern.search(text or ""))


def goals(text: str) -> tuple[str, ...]:
    return tuple(k for k, p in GOALS if p.search(text or ""))


def main_goal(text: str, ts: tuple[str, ...] | None = None) -> str:
    ts = topics(text) if ts is None else ts
    gs = goals(text)
    if set(ts) & {"escape", "structure", "sprinkler", "asbestos"}:
        return "safety"
    if "door_fit" in ts or "ceiling_defect" in ts or "door_moisture" in ts and "defect" in gs:
        return "defect"
    if "price" in gs:
        return "price"
    if (
        "finish" in ts
        and re.search(r"교체|바꾸|갈면|갈아|새로|철거", text)
        and re.search(r"벽지|도배", text)
        and set(ts) & {"molding", "door_frame", "door"}
    ):
        return "order"
    if "order" in gs and ("finish" in ts or "electrical" in ts or "cure" in ts):
        return "order"
    if "period" in gs:
        return "period"
    if "safety" in gs and set(ts) & RISK_TOPICS:
        return "safety"
    if "load" in ts:
        return "method"
    if set(ts) & {"door_hardware", "door_frame", "door"} and re.search(
        r"(?:경첩|손잡이|문틀).{0,10}(?:바꿔|바꾸|교체)|(?:리폼|교체|바꿀지).{0,25}(?:틀|문짝|필름)",
        text,
    ):
        return "choose"
    if "legal" in gs:
        return "legal"
    if "defect" in gs and not ({"minus", "no_molding"} & set(ts) and "meaning" in gs):
        return "defect"
    if "diy" in gs:
        return "diy"
    if "choose" in gs:
        return "choose"
    if "material" in gs:
        return "material"
    if "meaning" in gs:
        return "meaning"
    if "prep" in gs:
        return "prep"
    if "order" in gs:
        return "order"
    return "method" if "method" in gs else ""


def expansion(text: str) -> str:
    """원문을 유지하면서 명확한 목공 대상의 표준 명칭을 검색에 더한다."""
    ts = [t for t in topics(text) if t not in CONTEXT_TOPICS]
    if not ts:
        return text
    ordered = sorted(ts, key=lambda x: -BY_TOPIC[x].weight)
    terms = BY_TOPIC[ordered[0]].aliases
    if len(ordered) > 1 and BY_TOPIC[ordered[1]].weight >= 1.65:
        terms += " " + BY_TOPIC[ordered[1]].aliases
    return f"{terms} {text}"[:80]


def prefer_mokgong(text: str) -> bool:
    """장소/마감 언급보다 실제 문·벽·천장 시공 대상을 우선한다."""
    ts = set(topics(text))
    # 주방 가구 문짝과 방 사이 출입문은 다른 대상이다.
    if (
        re.search(r"싱크대|상부장|하부장|붙박이장|수납장|가구|장롱|옷장", text)
        and not re.search(r"방문|실내\s*문|방\s*문|출입문|(?:방|거실|욕실)\s*문", text)
        and not ts & {"load", "partition", "ceiling_frame", "structure"}
    ):
        return False
    # 마감재 오염과 필름 자체 수명·접착 문의는 해당 작업 공종이 담당한다.
    if re.search(r"줄눈|타일", text) and re.search(r"묻었|오염|얼룩|닦|청소", text):
        return False
    if re.search(r"필름|시트지", text) and re.search(r"버텨|수명|내구|몇\s*년|얼마나\s*가", text):
        return False
    if ts & {"escape", "structure", "sprinkler", "door_fit", "door_moisture", "door_gap"}:
        return True
    if ts & {"door", "door_frame", "door_hardware", "door_type"}:
        if re.search(r"문(?:짝|틀|선)|방문|틀까지|경첩|손잡이|도어", text) and re.search(
            r"교체|리폼|갈[지아면]|바꾸|바꿀|바꿔|포함|맞추|설치|달[아지]|새로\s*달|고정|차이", text
        ):
            return True
        if "cabinet" in ts and re.search(
            r"(?:사이|가운데|옆).{0,12}(?:방문|실내\s*문|출입문)", text
        ):
            return True
    if ts & {"molding", "baseboard", "minus", "no_molding"} and re.search(
        r"몰딩.{0,16}(?:교체|바꾸|새로|제거)|걸레받이.{0,12}(?:교체|바꾸|새로)|(?:작은|얇은|낮은).{0,8}몰딩",
        text,
    ):
        return True
    return bool(ts & {"load", "ceiling_defect", "curtain", "fastener", "bond"})


# 카드별 설명 가능한 대상과 목적. 답변 원문과 인용은 카드 파일에서만 관리한다.
PROFILES: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "material.molding-types": (("molding",), ("material", "meaning", "choose")),
    "method.minus-molding": (("minus",), ("method", "meaning", "material", "choose", "prep")),
    "method.no-molding": (("no_molding",), ("method", "meaning", "choose", "prep")),
    "diy.molding-color": (("molding", "finish"), ("diy", "method", "choose")),
    "material.baseboard": (("baseboard",), ("material", "meaning", "choose", "method")),
    "order.baseboard-timing": (("baseboard",), ("order", "period")),
    "period.mokgong-duration": (("general", "molding", "door", "ceiling"), ("period",)),
    "method.door-replace-or-reform": (
        ("door", "door_frame", "door_hardware", "finish"),
        ("choose", "method", "order"),
    ),
    "material.door-materials": (("door_material", "door"), ("material", "choose", "meaning")),
    "material.threshold-frame": (
        ("door_gap", "door_frame"),
        ("choose", "method", "meaning", "material"),
    ),
    "term.door-casing": (("door_frame",), ("meaning", "material", "choose")),
    "material.door-types": (("door_type", "door"), ("material", "choose", "meaning", "method")),
    "safety.door-pinch": (("door", "door_hardware"), ("safety",)),
    "method.ceiling-flattening": (("ceiling", "coffered"), ("method", "meaning", "prep")),
    "method.coffered-vs-flat": (("coffered", "ceiling"), ("choose", "method", "material")),
    "safety.sprinkler": (("sprinkler", "ceiling"), ("safety", "method", "prep")),
    "method.wainscoting": (("wainscot",), ("method", "meaning", "choose", "material")),
    "material.gypsum-board": (("gypsum",), ("material", "choose", "meaning", "safety", "method")),
    "method.gypsum-bond": (("bond", "gypsum"), ("method", "meaning", "choose", "prep")),
    "method.partition-wall": (("partition",), ("method", "meaning", "material", "choose", "prep")),
    "method.heavy-load": (("load", "partition", "ceiling"), ("method", "safety", "prep")),
    "safety.wall-removal": (("structure", "partition"), ("safety", "legal", "method")),
    "safety.balcony-escape-wall": (("escape",), ("safety", "legal", "method")),
    "material.insulation": (("insulation",), ("material", "choose", "meaning", "method")),
    "method.balcony-insulation": (("insulation", "condensation"), ("method", "prep")),
    "diy.urethane-foam": (("foam",), ("diy", "method", "safety", "prep")),
    "order.molding-and-wallpaper": (("molding", "finish"), ("order", "method", "defect")),
    "order.mokgong-timing": (("general", "finish", "electrical"), ("order",)),
    "order.film-before-wallpaper": (("finish", "general"), ("order",)),
    "period.cure-before-wallpaper": (
        ("cure", "bond", "foam", "finish", "general"),
        ("order", "period", "method"),
    ),
    "prep.decide-before-mokgong": (("general", "electrical", "cabinet"), ("prep",)),
    "defect.door-not-closing": (
        ("door_fit", "door_frame", "door_hardware", "door"),
        ("defect", "method", "legal"),
    ),
    "defect.door-bottom-gap": (("door_gap", "door"), ("defect", "method", "legal")),
    "defect.bath-door": (("door_moisture", "door"), ("defect", "choose", "method")),
    "defect.condensation": (("condensation", "insulation"), ("defect", "method", "legal")),
    "defect.wood-crack": (("wood",), ("defect", "prep", "method")),
    "defect.ceiling-step": (("ceiling_defect", "ceiling"), ("defect", "safety", "legal")),
    "prep.mokgong-inspection": (("general", "molding", "partition", "electrical"), ("prep",)),
    "diy.door-replace": (("door", "door_frame", "door_hardware"), ("diy", "prep", "method")),
    "price.labor-structure": (("general",), ("price",)),
    "price.quote-units": (("molding", "baseboard", "ceiling", "general"), ("price",)),
    "price.door-quote": (("door", "door_frame", "door_hardware"), ("price",)),
    "contract.insulation-in-quote": (("insulation", "condensation"), ("price", "legal")),
    "term.site-words": (("wood", "partition", "bond"), ("meaning", "material")),
    "method.stud-hole": (("fastener", "partition"), ("method", "safety")),
    "material.preservative": (("wood", "insulation"), ("material", "method", "prep")),
    "prep.hidden-work-check": (("insulation", "gypsum", "partition"), ("prep", "order")),
    "prep.demolition-who": (("structure", "partition", "general"), ("prep", "order")),
    "diy.own-materials": (("wood", "gypsum", "general"), ("diy", "prep")),
    "method.gypsum-patch": (("patch", "gypsum"), ("method", "defect", "diy")),
    "method.curtain-box": (("curtain", "ceiling"), ("method", "price", "prep")),
    "order.downlight-ceiling": (("ceiling", "electrical", "load"), ("order", "prep", "method")),
    "prep.builtin-closet": (("cabinet", "door"), ("prep", "method", "choose")),
    "choose.molding": (("molding",), ("choose",)),
    "choose.molding-full": (("molding", "ceiling", "minus", "no_molding"), ("choose",)),
    "choose.molding-dobae-only": (("molding", "finish"), ("choose", "order")),
    "choose.door-leaf-only": (
        ("door", "door_frame", "door_hardware"),
        ("choose", "method", "prep"),
    ),
    "choose.door-frame-full": (
        ("door_frame", "door", "finish"),
        ("choose", "method", "prep", "order"),
    ),
    "choose.door-condition": (
        ("door", "door_frame", "door_hardware"),
        ("choose", "prep", "method"),
    ),
    "choose.door-film-reform": (("door", "finish"), ("choose", "method")),
    "material.wood-panels": (("wood",), ("material", "choose", "safety", "method")),
    "method.ceiling-frame": (
        ("ceiling_frame", "wood", "ceiling"),
        ("method", "prep", "material", "meaning"),
    ),
    "method.partition-soundproof": (
        ("soundproof", "partition", "insulation"),
        ("method", "material", "choose", "prep"),
    ),
    "prep.ceiling-access-panel": (("access", "ceiling"), ("prep", "method", "price")),
    "safety.asbestos-ceiling": (("asbestos", "ceiling"), ("safety", "method", "prep")),
    "prep.protection-and-cure": (
        ("protection", "cure", "general"),
        ("meaning", "choose", "method", "prep", "order"),
    ),
    "prep.base-condition": (("substrate", "molding", "gypsum", "ceiling"), ("prep", "method")),
    "prep.material-storage": (
        ("storage", "wood", "gypsum"),
        ("prep", "method", "defect", "material"),
    ),
}
