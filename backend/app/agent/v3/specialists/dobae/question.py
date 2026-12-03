"""도배 질문에서 검색과 응답에 필요한 조건을 읽는다."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict

from app.agent import llm
from app.agent.v3 import templates
from app.agent.v3.schemas import TradeCode
from app.agent.v3.trades import BY_CODE, trades_in
from app.knowledge import cards

if TYPE_CHECKING:
    from app.agent.v3.answer import KB

TILE_SURFACE = re.compile(r"타일(?:을 붙인|로 마감한)?\s*(?:벽|바탕|위)")
FURNITURE = re.compile(r"장롱|장농|붙박이\s*장|(?:장식|수납)장|가구|옷장")
ONE_WALL = re.compile(r"(?:한\s*쪽\s*벽|벽(?:면)?\s*(?:한\s*(?:면|쪽)|1\s*면))")
_LIVING = re.compile(r"살면서|사는\s*중|거주\s*(?:중|하면서)|생활하면서")
_CEILING_EXCLUDED = re.compile(
    r"천장\s*(?:은|을|도)?\s*(?:그대로|빼|제외|(?:아예\s*)?안\s*(?:해|하|할|건드))"
)
_CLAUSE = re.compile(r"[.!?\n,]+")
_WALLPAPER = re.compile(r"벽지|도배")
_LIFTING = re.compile(r"들뜨|들뜬|들뜸|들떠|들떴|벗겨|박리")
_DETACHED = re.compile(r"벽지(?:가|는|도)?\s*(?:벽(?:면)?에서\s*)?(?:떨어지|떨어져|떨어졌)")
_BEFORE_LIFTING = re.compile(r"(?:안|못)\s*$")
_AFTER_LIFTING = re.compile(
    r"(?:지\s*(?:않|못)|(?:는|\s*있으?)?\s*(?:다면|으면|면|경우)|도|\s*(?:은|이)?\s*없)"
)
_WATER_MARK = r"물\s*(?:자국|얼룩)"
_MOISTURE = rf"곰팡이|{_WATER_MARK}|결로|누수"
_MOISTURE_GROUP = re.compile(rf"(?:{_MOISTURE})(?:(?:이나|나|와|과|랑|하고)\s*(?:{_MOISTURE}))*")
_ABSENT = re.compile(r"\s*(?:(?:은|는|이|가|도)\s*)?(?:없|안\s*보|보이지\s*않)")
_WET_OBSERVED = re.compile(
    r"젖(?:은|었|어)|축축(?:해|하|했|한)|습기(?:가|는|도)?\s*(?:남아|있|차|느껴)"
)
_WET_NEGATED = re.compile(
    r"안\s*(?:젖(?:은|었|어)?|축축(?:해|하|했|한)?)|"
    r"젖지\s*않|젖(?:은|었|어)?\s*적(?:이)?\s*없|축축하지(?:는)?\s*않|"
    r"습기(?:가|는|도)?\s*(?:남아\s*)?있지\s*않|습기(?:가|는|도)?\s*없|"
    r"말랐|말라\s*있|건조(?:됐|되었|완료)"
)
_WET_UNCERTAIN = re.compile(r"(?:습기|축축|젖).{0,16}(?:있는지|있나요|한지|었는지|모르|의심)")


ComparisonCriterion = Literal["care", "price", "texture", "durability", "other"]

_COMPARISON_LABELS = {
    "care": "얼룩 제거 방법과 물걸레 사용 시 주의할 점",
    "price": "자재 가격 차이",
    "texture": "표면 질감과 광택 차이",
    "durability": "내구성과 유지 관리 차이",
    "other": "질문한 비교 기준",
}


class MaterialComparison(BaseModel):
    model_config = ConfigDict(extra="forbid")

    materials: list[str]
    criteria: list[ComparisonCriterion]
    quote: str
    price_scope: Literal["relative", "exact"] | None = None


@dataclass(frozen=True)
class Conditions:
    lifting: bool | None = None
    water_mark: bool | None = None
    mold: bool | None = None
    moisture: bool = False  # 습기 원인 점검 필요 여부
    observed_moisture: bool | None = None
    furniture: str | None = None
    one_wall: bool = False
    ceiling_excluded: bool = False
    ceiling_included: bool = False
    small_room: bool = False
    tile_surface: bool = False
    tile_excluded: bool = False
    existing_wallpaper_kept: bool = False
    existing_wallpaper: str | None = None
    new_wallpaper: str | None = None
    uncertain: frozenset[str] = frozenset()
    lookup_text: str | None = None
    preferred_cards: tuple[str, ...] = ()
    definition_only: bool = False
    duration_only: bool = False
    requested_trades: frozenset[TradeCode] = frozenset()
    contextual_trades: frozenset[TradeCode] = frozenset()
    inspection_location: bool = False
    comparison: MaterialComparison | None = None
    needs_clarification: bool = False

    @property
    def overlay_scope(self) -> str:
        old = f"기존 {self.existing_wallpaper} 벽지" if self.existing_wallpaper else "기존 벽지"
        new = f"{self.new_wallpaper} 벽지" if self.new_wallpaper else "새 벽지"
        return f"{old}를 남기고 그 위에 {new}를"

    @property
    def inspection_area(self) -> str:
        areas = [
            label
            for value, label in (
                (self.lifting, "벽지가 들뜬 부분"),
                (self.mold, "곰팡이가 보이는 부분"),
                (self.water_mark, "물자국이 생긴 부분"),
                (self.observed_moisture, "습기가 확인된 부분"),
            )
            if value is True
        ]
        return " 및 ".join(areas)

    @property
    def inspection_checks(self) -> tuple[str, ...]:
        checks = []
        area = self.inspection_area
        check_moisture = self.moisture or (
            self.lifting is True and self.observed_moisture is not False
        )
        if area:
            checks.append(
                f"{area} 및 주변 벽지·바탕을 중심으로 "
                + ("습기가 남아 있는지, 누수·결로 가능성이 있는지, " if check_moisture else "")
                + "벽지 뒤쪽 바탕이 손상됐는지"
            )
        for key, value, check in (
            ("lifting", self.lifting, "벽지가 들뜬 곳이 있는지"),
            ("mold", self.mold, "곰팡이 흔적이 있는지"),
            ("water_mark", self.water_mark, "물자국이 있는지"),
            ("moisture", self.observed_moisture, "습기가 남아 있는지"),
        ):
            if (
                key in self.uncertain
                or (self.mold is True and key in ("lifting", "water_mark") and value is None)
            ) and (key != "moisture" or not (area and check_moisture)):
                checks.append(check)
        return tuple(checks)

    @property
    def vendor_request(self) -> tuple[str, ...] | None:
        if self.duration_only:
            return ()
        checks = self.inspection_checks
        if not checks and self.comparison and self.comparison.criteria:
            names = self.comparison.materials
            materials = ", ".join(
                names[:-2] + [f"{templates.josa(names[-2], '과', '와')} {names[-1]}"]
            )
            criteria = " · ".join(_COMPARISON_LABELS[key] for key in self.comparison.criteria)
            return (
                f"{materials} 벽지의 {templates.josa(criteria, '을', '를')} 각각 알려 주세요.",
                "비교 결과를 보고 자재를 선택할 수 있도록 추천 이유도 함께 알려 주세요.",
            )
        if not checks and self.existing_wallpaper_kept:
            return (
                f"{self.overlay_scope} 덧바르고 싶어요.",
                "실측 때 기존 벽지의 종류와 상태를 보고 덧바를 수 있는지 알려 주세요.",
            )
        if not checks:
            return (
                ()
                if any(
                    value is False
                    for value in (self.lifting, self.mold, self.water_mark, self.observed_moisture)
                )
                else None
            )
        return (
            f"실측 때 {', '.join(checks)} 확인해 주세요. 의심되는 부분은 사진으로 보내 드릴게요.",
            "필요한 작업이 있다면 작업 범위와 비용을 견적서에 따로 적어 주세요.",
        )


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    field: Literal[
        "lifting",
        "water_mark",
        "mold",
        "moisture",
        "furniture",
        "one_wall",
        "ceiling_excluded",
        "small_room",
        "tile_surface",
        "existing_wallpaper_kept",
        "inspection_location",
    ]
    value: bool | Literal["uncertain"]
    quote: str


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str
    quote: str
    card_indices: list[int]
    definition_only: bool = False
    duration_only: bool = False
    tile_surface: bool | None = None
    inspection_location: bool = False
    furniture_handling: bool = False
    existing_wallpaper: Literal["합지", "실크", "발포"] | None = None
    new_wallpaper: Literal["합지", "실크", "발포"] | None = None
    surface_preparation: Literal["retain", "remove"] | None = None


class TradeMention(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trade: str
    role: Literal["requested", "context", "unclear"]
    quote: str


class SymptomGroup(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    symptoms: list[Literal["lifting", "mold", "water_mark", "moisture"]]
    value: bool | Literal["uncertain"]
    quote: str


class QuestionOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    facts: list[Observation]
    symptom_groups: list[SymptomGroup] = []
    request: Request | None
    trade_mentions: list[TradeMention] = []
    comparison: MaterialComparison | None = None


@cache
def _prompt() -> str:
    return Path(__file__).with_name("question_prompt_v1.md").read_text(encoding="utf-8")


async def interpret_question(question: str, *, context: str = "") -> Conditions:
    index = cards.default()
    candidates = cards.find(index, question, trades=["dobae"], k=8)
    if candidates and candidates[0].score == 1:
        candidates = []
    else:
        # 배경 설명과 질문이 나뉘면 카드 후보만 질문 문장으로 찾는다.
        sentences = re.split(r"(?<=[.!?。！？])\s+|\n+", question.strip())
        questions = [sentence for sentence in sentences if sentence.rstrip().endswith(("?", "？"))]
        if len(sentences) > 1 and len(questions) == 1:
            candidates = cards.find(index, questions[0], trades=["dobae"], k=8) or candidates
    examples = [(match.card.keys[0][:42], match.card.answer[0].text[:32]) for match in candidates]
    payload: dict[str, object] = {"질문": question}
    detected_trades = trades_in(question)
    trade_candidates = (
        {code: BY_CODE[code].ko for code in detected_trades} if len(detected_trades) > 1 else {}
    )
    if trade_candidates:
        payload["검토할 공종"] = trade_candidates
    if context:
        payload["문맥"] = context
    if examples:
        payload["카드 예시"] = examples
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    parsed = await llm.structured("trade", QuestionOutput, [("system", _prompt()), ("user", data)])
    # 확인 중인 AI 질문은 증상의 관찰 근거가 아니다.
    observed_context = context.partition("\n확인 중인 질문:")[0]
    claims = {}
    for claim in parsed.facts:
        quote = claim.quote.strip()
        if not quote:
            continue
        if quote not in question:
            if claim.field == "inspection_location" or quote not in observed_context:
                continue
            previous = claims.get(claim.field)
            if previous is not None and previous.quote.strip() in question:
                continue
        claims[claim.field] = claim
    facts = {field: claim.value for field, claim in claims.items()}
    groups: dict[str, tuple[bool | Literal["uncertain"], bool]] = {}
    for group in parsed.symptom_groups:
        quote = group.quote.strip()
        if not quote or (quote not in question and quote not in observed_context):
            continue
        current = quote in question
        for symptom in group.symptoms:
            if symptom not in groups or current:
                groups[symptom] = group.value, current
    for symptom, (value, current) in groups.items():
        claim = claims.get(symptom)
        # 이번 메시지의 관찰은 이전 메시지에서 가져온 관찰보다 우선한다.
        if claim is None or (current and claim.quote.strip() not in question):
            facts[symptom] = value
    values = {field: value for field, value in facts.items() if isinstance(value, bool)}
    roles: dict[TradeCode, set[str]] = {code: set() for code in trade_candidates}
    trade_names = {name: code for code, name in trade_candidates.items()}
    for mention in parsed.trade_mentions:
        quote = mention.quote.strip()
        code = trade_names.get(mention.trade, mention.trade)
        if code in roles and quote and quote in question:
            roles[code].add(mention.role)
    requested_trades = frozenset(
        code for code, evidence in roles.items() if "requested" in evidence
    )
    contextual_trades = frozenset(
        code for code, evidence in roles.items() if evidence == {"context"}
    )
    uncertain = frozenset(
        field
        for field in ("lifting", "water_mark", "mold", "moisture")
        if facts.get(field) == "uncertain"
    )
    ceiling_excluded = values.get("ceiling_excluded")
    tile_surface = values.get("tile_surface")
    furniture = values.get("furniture")
    inspection_location = values.get("inspection_location", False)
    request = parsed.request
    lookup_text = None
    preferred_cards = ()
    definition_only = duration_only = False
    old_material = new_material = None
    surface_preparation = None
    if request and (quote := request.quote.strip()) and quote in question:
        lookup_text = " ".join(request.question.split())[:80] or None
        if lookup_text:
            definition_only = request.definition_only
            duration_only = request.duration_only
            if tile_surface is None:
                tile_surface = request.tile_surface
            if furniture is None and request.furniture_handling:
                furniture = True
            inspection_location |= request.inspection_location
            surface_preparation = request.surface_preparation
            if request.existing_wallpaper and request.existing_wallpaper in question:
                old_material = request.existing_wallpaper
            if request.new_wallpaper and request.new_wallpaper in question:
                new_material = request.new_wallpaper
            preferred_cards = tuple(
                candidates[i].card.id
                for i in dict.fromkeys(request.card_indices[:3])
                if 0 <= i < len(candidates)
            )
    if not lookup_text and contextual_trades and (facts or requested_trades):
        # 요청 공종과 배경만 구분된 경우에도 검색에 원문을 이어서 쓴다.
        lookup_text = question
    comparison = None
    if (
        (candidate := parsed.comparison)
        and (quote := candidate.quote.strip())
        and quote in question
    ):
        names = list(dict.fromkeys(name.strip() for name in candidate.materials))
        subjects = {name.removesuffix("벽지").strip() for name in names}
        if (
            2 <= len(names) <= 4
            and len(subjects) == len(names)
            and "" not in subjects
            and all(len(name) <= 24 and name in quote for name in names)
        ):
            comparison = candidate.model_copy(
                update={"materials": names, "criteria": list(dict.fromkeys(candidate.criteria))}
            )
    keeps_wallpaper = surface_preparation == "retain" or (
        surface_preparation is None
        and values.get(
            "existing_wallpaper_kept", old_material is not None and new_material is not None
        )
    )
    return Conditions(
        lifting=values.get("lifting"),
        water_mark=values.get("water_mark"),
        mold=values.get("mold"),
        moisture=any(values.get(key) is True for key in ("moisture", "mold", "water_mark")),
        observed_moisture=values.get("moisture"),
        furniture="가구" if furniture else None,
        one_wall=values.get("one_wall", False),
        ceiling_excluded=ceiling_excluded is True,
        ceiling_included=ceiling_excluded is False,
        small_room=values.get("small_room", False),
        tile_surface=tile_surface is True,
        tile_excluded=tile_surface is False,
        existing_wallpaper_kept=keeps_wallpaper,
        existing_wallpaper=old_material,
        new_wallpaper=new_material,
        uncertain=uncertain,
        lookup_text=lookup_text,
        preferred_cards=preferred_cards,
        definition_only=definition_only,
        duration_only=duration_only,
        requested_trades=requested_trades,
        contextual_trades=contextual_trades,
        inspection_location=inspection_location,
        comparison=comparison,
        needs_clarification=not (lookup_text or facts or comparison),
    )


def conditions_for(kb: KB, question: str) -> Conditions:
    key = ("dobae", question)
    if key not in kb.interpretations:
        return read_conditions(question)
    parsed = kb.interpretations[key]
    return parsed if isinstance(parsed, Conditions) else Conditions()


def read_conditions(question: str) -> Conditions:
    lifting = False
    water_mark = mold = None
    other_moisture = False
    observed_moisture = None
    uncertain = set()
    for clause in _CLAUSE.split(question):
        wallpaper = _WALLPAPER.search(clause)
        if wallpaper and not lifting:
            # '떨어지다'는 가구 등에도 쓰이므로 벽지가 떨어지는 문장만 받는다.
            lifting = any(
                abs(match.start() - wallpaper.start()) <= 24
                and not _BEFORE_LIFTING.search(clause[: match.start()])
                and not _AFTER_LIFTING.match(clause, match.end())
                for match in _LIFTING.finditer(clause)
            )
            detached = _DETACHED.search(clause)
            lifting = lifting or bool(detached and not _AFTER_LIFTING.match(clause, detached.end()))
        # 부정은 연결된 증상 묶음에만 적용한다. 앞 절의 들뜸은 따로 판단한다.
        for group in _MOISTURE_GROUP.finditer(clause):
            present = not _ABSENT.match(clause, group.end())
            if re.search(_WATER_MARK, group[0]):
                water_mark = present
            if "곰팡이" in group[0]:
                mold = present
            if re.search(r"결로|누수", group[0]):
                other_moisture = present
        wet_events = [
            *((match.end(), True) for match in _WET_OBSERVED.finditer(clause)),
            *((match.end(), False) for match in _WET_NEGATED.finditer(clause)),
            *((match.end(), None) for match in _WET_UNCERTAIN.finditer(clause)),
        ]
        for _, observed_moisture in sorted(wet_events, key=lambda item: item[0]):
            if observed_moisture is None:
                uncertain.add("moisture")
            else:
                uncertain.discard("moisture")

    furniture = FURNITURE.search(question) if _LIVING.search(question) else None
    one_wall = ONE_WALL.search(question)
    return Conditions(
        lifting=lifting,
        water_mark=water_mark,
        mold=mold,
        moisture=mold is True or water_mark is True or other_moisture or observed_moisture is True,
        observed_moisture=observed_moisture,
        uncertain=frozenset(uncertain),
        furniture=furniture[0] if furniture else None,
        one_wall=bool(
            one_wall and re.match(r"\s*만(?!\s*(?:말고|아니라|빼고))", question[one_wall.end() :])
        ),
        ceiling_excluded=bool(_CEILING_EXCLUDED.search(question)),
        small_room=bool(re.search(r"작은\s*방", question)),
        tile_surface=bool(TILE_SURFACE.search(question)),
    )


def water_mark_choice(previous: str, value: str) -> Conditions | None:
    """물자국 확인 슬롯의 짧은 답을 이전 고객 관찰에 적용한다."""
    choices = {
        "있어요": True,
        "없어요": False,
        "아직 몰라요": None,
        "네": True,
        "아니요": False,
        "모르겠어요": None,
    }
    reply = value.strip()
    if reply not in choices:
        return None
    prior = read_conditions(previous)
    water_mark = choices[reply]
    uncertain = set(prior.uncertain)
    if water_mark is None:
        uncertain.add("water_mark")
    else:
        uncertain.discard("water_mark")
    return replace(
        prior,
        water_mark=water_mark,
        moisture=prior.mold is True or water_mark is True or prior.observed_moisture is True,
        uncertain=frozenset(uncertain),
    )
