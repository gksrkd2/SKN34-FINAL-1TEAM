"""도배 질문에서 검색과 응답에 필요한 조건을 읽는다."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.agent import llm, usage_diagnostics
from app.agent.v3 import templates
from app.agent.v3.schemas import OrderPair, TradeCode
from app.agent.v3.trades import BY_CODE
from app.knowledge import cards, search_diagnostics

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
_MOISTURE = rf"곰팡이|{_WATER_MARK}|결로|누수|젖(?:은|었|어)"
_MOISTURE_GROUP = re.compile(rf"(?:{_MOISTURE})(?:(?:이나|나|와|과|랑|하고)\s*(?:{_MOISTURE}))*")
_ABSENT = re.compile(r"\s*(?:(?:은|는|이|가|도)\s*)?(?:없|안\s*보|보이지\s*않)")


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
    needs_confirmation: bool = False


class SearchCondition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["target", "surface", "timing", "check"]
    quote: str
    term: str | None = None
    site_check: str | None = None
    work_stage: Literal["material_storage", "post_installation"] | None = None


class InspectionDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    quote: str
    observation: str
    installation_time: str | None = None
    discovery_time: str | None = None
    location: str | None = None


class InquiryDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    quote: str
    scope: str | None = None
    contract_request_quote: str | None = None


class EvidenceSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    ref: str
    quote: str


class AnswerPoint(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    item: str
    explanation: str = Field(default="", max_length=240)
    evidence: list[EvidenceSelection] = Field(min_length=1, max_length=3)
    support: Literal["direct", "conditional", "unsupported"]
    conditions: list[str] = Field(default_factory=list, max_length=4)
    applicability: Literal["general", "confirmed", "unconfirmed"] = "general"
    customer_facts: list[str] = Field(default_factory=list, max_length=4)


@dataclass(frozen=True)
class Conditions:
    lifting: bool | None = None
    water_mark: bool | None = None
    mold: bool | None = None
    moisture: bool = False  # 습기 원인 점검 필요 여부
    observed_moisture: bool | None = None
    furniture: str | None = None
    furniture_action: Literal["move", "keep"] | None = None
    one_wall: bool | None = None  # False는 여러 면을 명시한 경우다.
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
    requested_work: str | None = None
    preferred_cards: tuple[str, ...] = ()
    definition_only: bool = False
    duration_only: bool = False
    requested_trades: frozenset[TradeCode] = frozenset()
    contextual_trades: frozenset[TradeCode] = frozenset()
    inspection_location: bool = False
    comparison: MaterialComparison | None = None
    needs_clarification: bool = False
    search_conditions: tuple[SearchCondition, ...] = ()
    cards_reviewed: bool = False
    evidence_reviewed: bool = False
    evidence_quotes: tuple[EvidenceSelection, ...] = ()
    evidence_focus: str | None = None
    focused_extract: bool = False
    scope_needs_confirmation: bool = False
    problem_area: str | None = None
    surface_needs_confirmation: bool = False
    surface_kind: Literal["wallpaper", "film", "other"] | None = None
    inspection_draft: InspectionDraft | None = None
    inquiry_draft: InquiryDraft | None = None
    continues_previous: bool = False
    request_scope: Literal["construction", "outside", "unclear"] | None = None
    price_requested: bool | None = None
    calc_requested_trades: tuple[TradeCode, ...] = ()
    requested_routes: tuple[str, ...] = ()
    quote_target: str | None = None
    order_requested: bool | None = None
    order_pairs: tuple[OrderPair, ...] = ()
    request_purpose: str | None = None
    answer_items: tuple[str, ...] = ()
    observations: tuple[Observation, ...] = ()
    answer_points: tuple[AnswerPoint, ...] = ()
    generation_failed: bool = False
    generation_skipped: bool = False

    @property
    def continue_waiting(self) -> bool:
        return (
            self.inspection_location
            or bool(self.problem_area)
            or bool(self.surface_kind)
            or bool(self.comparison and self.comparison.criteria)
        )

    @property
    def followup_trade(self) -> str | None:
        return "film" if self.surface_kind == "film" else None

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
            if self.requested_work:
                return (
                    f"실측 때 요청한 항목(‘{self.requested_work}’)을 확인해 주세요.",
                    "작업 범위와 비용을 견적서에 따로 적어 주세요.",
                )
            return (
                ()
                if self.lookup_text
                or any(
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
    scope_trade: TradeCode | None = None
    operation: Literal["set", "retract"] = "set"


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
    furniture_action: Literal["move", "keep"] | None = None
    requested_work: str | None = None
    existing_wallpaper: Literal["합지", "실크", "발포"] | None = None
    new_wallpaper: Literal["합지", "실크", "발포"] | None = None
    surface_preparation: Literal["retain", "remove"] | None = None
    search_conditions: list[SearchCondition] = []
    evidence_focus: str | None = None
    scope_needs_confirmation: bool = False
    problem_area: str | None = None
    surface_needs_confirmation: bool = False
    surface_kind: Literal["wallpaper", "film", "other"] | None = None
    surface_quote: str | None = None
    inspection_draft: InspectionDraft | None = None
    inquiry_draft: InquiryDraft | None = None
    purpose: Literal["explain", "compare", "inspect", "order", "draft", "other"] | None = None
    answer_items: list[str] = Field(default_factory=list, max_length=8)


class TradeMention(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trade: TradeCode = Field(json_schema_extra={"enum": list(BY_CODE)})
    role: Literal["requested", "context", "unclear"]
    quote: str

    @field_validator("trade", mode="before")
    @classmethod
    def registered_name(cls, value):
        return next((code for code, spec in BY_CODE.items() if spec.ko == value), value)


class SymptomGroup(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    symptoms: list[Literal["lifting", "mold", "water_mark", "moisture"]]
    value: bool | Literal["uncertain"]
    quote: str
    operation: Literal["set", "retract"] = "set"


class RequestIntent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: Literal["construction", "outside", "unclear"]
    quote: str
    price_requested: bool | None = None
    calc_requested_trades: list[TradeCode] = []
    requested_routes: list[Literal["trade", "quote_explanation", "schedule", "guide"]] = []
    quote_target: str | None = None
    quote_target_quote: str | None = None
    order_requested: bool | None = None
    order_pairs: list[OrderPair] = []


class QuestionOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    facts: list[Observation]
    symptom_groups: list[SymptomGroup] = []
    request: Request | None
    trade_mentions: list[TradeMention] = []
    comparison: MaterialComparison | None = None
    intent: RequestIntent | None = None
    continues_previous: bool = False
    evidence: list[EvidenceSelection] = []


@cache
def _prompt() -> str:
    return Path(__file__).with_name("question_prompt_v1.md").read_text(encoding="utf-8")


async def interpret_question(question: str, *, context: str = "") -> Conditions:
    evidence_candidates = None
    quote_lines = None
    try:
        prepared = json.loads(context)
    except (ValueError, TypeError):
        prepared = None
    if isinstance(prepared, dict) and "evidence_candidates" in prepared:
        evidence_candidates = prepared["evidence_candidates"]
        context = prepared.get("previous", "")
    if isinstance(prepared, dict) and "standard_quote_lines" in prepared:
        quote_lines = prepared["standard_quote_lines"]
        context = prepared.get("previous", "")
    index = cards.default()
    candidates = cards.find(index, question, trades=["dobae"], k=8)
    exact_card = bool(candidates and candidates[0].score == 1)
    if exact_card:
        candidates = []
    else:
        # 배경 설명과 질문이 나뉘면 카드 후보만 질문 문장으로 찾는다.
        sentences = re.split(r"(?<=[.!?。！？])\s+|\n+", question.strip())
        questions = [sentence for sentence in sentences if sentence.rstrip().endswith(("?", "？"))]
        if len(sentences) > 1 and len(questions) == 1:
            candidates = cards.find(index, questions[0], trades=["dobae"], k=8) or candidates
    examples = [
        (match.card.keys[0][:42], " ".join(sentence.text for sentence in match.card.answer)[:320])
        for match in candidates
    ]
    payload: dict[str, object] = {"질문": question}
    # 낱말 후보에서 빠진 실제 요청도 같은 해석 한 번으로 복구한다.
    trade_candidates = {code: spec.ko for code, spec in BY_CODE.items()}
    payload["검토할 공종"] = trade_candidates
    if evidence_candidates is not None:
        payload["검색 근거 후보"] = evidence_candidates
    if quote_lines is not None:
        payload["표준견적서 항목"] = quote_lines
    if context:
        payload["문맥"] = context
    if examples:
        payload["카드 예시"] = examples
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    with usage_diagnostics.stage("dobae_semantic_interpretation"):
        parsed = await llm.structured(
            "trade", QuestionOutput, [("system", _prompt()), ("user", data)]
        )
    search_diagnostics.record_decision(
        "dobae_interpretation",
        {
            "continues_previous": parsed.continues_previous,
            "mentions": [
                {
                    "code": mention.trade
                    if mention.trade in BY_CODE
                    else next(
                        (code for code, spec in BY_CODE.items() if spec.ko == mention.trade), None
                    ),
                    "role": mention.role,
                    "quote_present": bool(mention.quote.strip()),
                    "quote_current": bool(mention.quote.strip())
                    and mention.quote.strip() in question,
                    "quote_previous_customer": bool(mention.quote.strip())
                    and context.startswith("이전 고객 질문:")
                    and mention.quote.strip() in context.partition("\n이전 상담 답변:")[0],
                }
                for mention in parsed.trade_mentions
            ],
            "intent_scope": parsed.intent.scope if parsed.intent else None,
            "requested_routes": list(parsed.intent.requested_routes) if parsed.intent else [],
            "intent_quote_valid": bool(
                parsed.intent
                and parsed.intent.quote.strip()
                and parsed.intent.quote.strip() in question
            ),
        },
    )
    intent = parsed.intent
    if intent and not (0 < len(intent.quote.strip()) <= 160 and intent.quote.strip() in question):
        intent = None
    quote_target = None
    if (
        intent
        and intent.scope == "construction"
        and "quote_explanation" in intent.requested_routes
        and quote_lines is not None
        and intent.quote_target_quote
        and 0 < len(intent.quote_target_quote.strip()) <= 160
        and intent.quote_target_quote.strip() in question
    ):
        allowed = {"standard_total", "line_missing", "other", "unclear"} | {
            f"line:{line['key']}" for line in quote_lines
        }
        if intent.quote_target in allowed:
            quote_target = intent.quote_target
    # 확인 중인 AI 질문은 증상의 관찰 근거가 아니다.
    observed_context = context.partition("\n확인 중인 질문:")[0]
    if context.startswith("이전 고객 질문:"):
        observed_context = (
            context.partition("\n이전 상담 답변:")[0] if parsed.continues_previous else ""
        )
    claims: dict[str, Observation] = {}
    priorities: dict[str, tuple[bool, int, bool]] = {}
    observations = [
        (
            Observation(
                field=symptom, value=group.value, quote=group.quote, operation=group.operation
            ),
            False,
        )
        for group in parsed.symptom_groups
        for symptom in group.symptoms
    ] + [(claim, True) for claim in parsed.facts]
    for claim, individual in observations:
        quote = claim.quote.strip()
        if not quote:
            continue
        # 다른 마감의 부분 조건을 도배의 면수·천장 범위로 옮기지 않는다.
        if claim.field in ("one_wall", "ceiling_excluded") and claim.scope_trade != "dobae":
            continue
        if quote not in question and (
            claim.field == "inspection_location" or quote not in observed_context
        ):
            continue
        current = quote in question
        # 모델 배열의 순서 대신 고객 원문에서 뒤에 나온 정정을 우선한다.
        source = question if current else observed_context
        priority = (current, source.rfind(quote) + len(quote), individual)
        if claim.field not in claims or priority >= priorities[claim.field]:
            claims[claim.field] = claim
            priorities[claim.field] = priority
    facts = {field: claim.value for field, claim in claims.items() if claim.operation == "set"}
    values = {field: value for field, value in facts.items() if isinstance(value, bool)}
    roles: dict[TradeCode, set[str]] = {code: set() for code in trade_candidates}
    current_roles: dict[TradeCode, set[str]] = {code: set() for code in trade_candidates}
    trade_names = {name: code for code, name in trade_candidates.items()}
    for mention in parsed.trade_mentions:
        quote = mention.quote.strip()
        code = trade_names.get(mention.trade, mention.trade)
        if code not in roles or not quote:
            continue
        if quote in question:
            current_roles[code].add(mention.role)
        elif parsed.continues_previous and quote in observed_context:
            roles[code].add(mention.role)
    # 이전 고객의 요청보다 현재 정정·제외를 우선한다.
    roles = {code: current_roles[code] or evidence for code, evidence in roles.items()}
    requested_trades = frozenset(
        code
        for code, evidence in roles.items()
        if "requested" in evidence and (intent is None or intent.scope == "construction")
    )
    contextual_trades = frozenset(
        code for code, evidence in roles.items() if evidence == {"context"}
    )
    search_diagnostics.record_decision(
        "dobae_roles",
        {
            "requested_codes": sorted(requested_trades),
            "contextual_codes": sorted(contextual_trades),
        },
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
    search_conditions: dict[tuple[str, str, str | None], SearchCondition] = {}
    evidence_focus = None
    definition_only = duration_only = False
    old_material = new_material = None
    surface_preparation = None
    furniture_action = None
    requested_work = None
    problem_area = None
    scope_needs_confirmation = False
    surface_needs_confirmation = False
    surface_kind = None
    inspection_draft = None
    inquiry_draft = None
    request_purpose = None
    answer_items: tuple[str, ...] = ()
    if request and (quote := request.quote.strip()) and quote in question:
        request_purpose = request.purpose
        answer_items = tuple(
            dict.fromkeys(
                item.strip()
                for item in request.answer_items
                if 0 < len(item.strip()) <= 160 and item.strip() in question
            )
        )
        customer_source = (
            f"{observed_context}\n{question}" if parsed.continues_previous else question
        )
        if request.inquiry_draft:
            inquiry = {
                name: value.strip()
                if value and value.strip() in question and len(value.strip()) <= 160
                else None
                for name, value in request.inquiry_draft.model_dump().items()
            }
            if inquiry["quote"]:
                inquiry_draft = InquiryDraft.model_validate(inquiry)
        draft = request.inspection_draft
        if draft:
            valid = {
                name: value.strip()
                if value and value.strip() in question and len(value.strip()) <= 160
                else None
                for name, value in draft.model_dump().items()
            }
            if valid["quote"] and valid["observation"]:
                inspection_draft = InspectionDraft.model_validate(valid)
        surface_quote = (request.surface_quote or "").strip()
        if surface_quote and surface_quote in question:
            surface_kind = request.surface_kind
        surface_needs_confirmation = request.surface_needs_confirmation and not surface_kind
        area = (request.problem_area or "").strip()
        if area and len(area) <= 100 and area in question:
            problem_area = area
        scope_needs_confirmation = request.scope_needs_confirmation and not problem_area
        lookup_text = " ".join(request.question.split())[:80] or None
        if lookup_text:
            definition_only = request.definition_only
            duration_only = request.duration_only
            work = (request.requested_work or "").strip()
            if work in question and re.fullmatch(r"[가-힣A-Za-z· /-]{1,48}", work):
                requested_work = work
            if tile_surface is None:
                tile_surface = request.tile_surface
            if furniture is None and (request.furniture_handling or request.furniture_action):
                furniture = True
            if furniture:
                furniture_action = request.furniture_action
            inspection_location |= request.inspection_location
            surface_preparation = request.surface_preparation
            if request.existing_wallpaper and request.existing_wallpaper in customer_source:
                old_material = request.existing_wallpaper
            if request.new_wallpaper and request.new_wallpaper in customer_source:
                new_material = request.new_wallpaper
            preferred_cards = tuple(
                candidates[i].card.id
                for i in dict.fromkeys(request.card_indices[:3])
                if 0 <= i < len(candidates)
            )
            for condition in request.search_conditions[:6]:
                source = condition.quote.strip()
                if not source or source not in customer_source:
                    continue
                # 검색할 확인 사항만 용어를 정리하고, 대상·바탕·시점은 원문 조건을 보존한다.
                term = source
                site_check = None
                work_stage = None
                if condition.kind == "check":
                    term = " ".join((condition.term or "").split())
                    work_stage = condition.work_stage
                    item = " ".join((condition.site_check or "").split())
                    if re.fullmatch(r"[가-힣A-Za-z·, /-]{1,80}", item):
                        site_check = item
                if term and len(term) <= 80:
                    search_conditions.setdefault(
                        (condition.kind, term, work_stage),
                        SearchCondition(
                            kind=condition.kind,
                            quote=source,
                            term=term,
                            site_check=site_check,
                            work_stage=work_stage,
                        ),
                    )
            focus = " ".join((request.evidence_focus or "").split())
            if 0 < len(focus) <= 40 and any(c.kind == "check" for c in search_conditions.values()):
                evidence_focus = focus
    if not lookup_text and (requested_trades or (contextual_trades and facts)):
        # 상담 대상이 확인됐으면 관찰 증상 없이도 현재 질문으로 검색한다.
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
            and all(
                len(name) <= 24
                and (name in quote or (candidate.criteria and name in observed_context))
                for name in names
            )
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
    conditions = Conditions(
        lifting=values.get("lifting"),
        water_mark=values.get("water_mark"),
        mold=values.get("mold"),
        moisture=any(values.get(key) is True for key in ("moisture", "mold", "water_mark")),
        observed_moisture=values.get("moisture"),
        furniture="가구" if furniture else None,
        furniture_action=furniture_action,
        one_wall=values.get("one_wall"),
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
        requested_work=requested_work,
        preferred_cards=preferred_cards,
        definition_only=definition_only,
        duration_only=duration_only,
        requested_trades=requested_trades,
        contextual_trades=contextual_trades,
        inspection_location=inspection_location,
        scope_needs_confirmation=scope_needs_confirmation,
        problem_area=problem_area,
        surface_needs_confirmation=surface_needs_confirmation,
        surface_kind=surface_kind,
        inspection_draft=inspection_draft,
        inquiry_draft=inquiry_draft,
        continues_previous=parsed.continues_previous,
        request_purpose=request_purpose,
        answer_items=answer_items,
        observations=tuple(claims.values()),
        request_scope=intent.scope if intent else None,
        price_requested=intent.price_requested if intent else None,
        calc_requested_trades=tuple(intent.calc_requested_trades) if intent else (),
        order_requested=intent.order_requested if intent else None,
        order_pairs=tuple(intent.order_pairs) if intent else (),
        requested_routes=tuple(intent.requested_routes) if intent else (),
        quote_target=quote_target,
        comparison=comparison,
        needs_clarification=not (
            lookup_text
            or facts
            or comparison
            or (intent and intent.scope == "construction" and intent.requested_routes)
        ),
        search_conditions=tuple(search_conditions.values()),
        cards_reviewed=not exact_card
        and bool(candidates or evidence_focus)
        and any(c.kind == "check" for c in search_conditions.values()),
        evidence_reviewed=evidence_candidates is not None,
        evidence_quotes=tuple(
            pick
            for pick in parsed.evidence[:3]
            if any(
                item["ref"] == pick.ref
                and pick.quote.strip()
                and pick.quote.strip() in item["text"]
                for item in (evidence_candidates or [])
            )
        ),
        evidence_focus=evidence_focus,
    )
    # 비동기 진입점을 재사용해 공통 담당 호출 계약을 바꾸지 않는다.
    from .generation import generate_answer

    return await generate_answer(
        question, conditions, evidence_candidates or [], waiting="확인 중인 질문:" in context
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
