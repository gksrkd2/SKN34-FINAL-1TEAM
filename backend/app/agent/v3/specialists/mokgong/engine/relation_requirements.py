"""Build and validate Mokgong request plans and their relation graphs."""

from __future__ import annotations

import itertools
import re
from typing import Literal

from pydantic import Field, model_serializer

from .. import topics
from ..topics import CONTEXT_TOPICS, TOPICS
from . import generation
from . import requirements as req
from . import stateful_requirements as stateful
from .evidence import requirement_scope
from .schemas import ConsultInput, QuestionPlan, StrictModel
from .state import family

# 열거와 비교의 명시 구문만 보강한다. 제품별 정답을 코드에 등록하지 않는다.
_LIST_LINK = re.compile(
    r"(?<!\d),|,(?!\d)|[·ㆍ]|"
    # "이랑" is an unambiguous attached conjunction. Bare "랑" is only
    # split with the normal following whitespace so lexical words such as
    # "가랑비" are not cut into unrelated request atoms.
    r"(?<=[가-힣A-Za-z0-9])이랑\s*(?=[가-힣A-Za-z0-9])"
    r"|(?<=[가-힣A-Za-z0-9])랑\s+"
    r"|(?<=[가-힣A-Za-z0-9])(?:및|그리고|또는|혹은)\s*(?=[가-힣A-Za-z0-9])"
    r"|(?<=[가-힣A-Za-z0-9])(?:과|와|하고|이나)\s+"
    r"|\s+(?:및|그리고|또한|또는|혹은|하고)\s+"
)
_QUESTION = re.compile(
    r"[?？]|알려\s*(?:주세요|줘)|설명해\s*(?:주세요|줘)|"
    r"비교해\s*(?:주세요|줘)|확인해\s*(?:주세요|줘)|"
    r"어떤|어떻게|무엇|뭐|뭘|(?:알고|확인하고)\s*싶|궁금"
)
_COMPARISON = re.compile(r"비교|차이|대조|장단점|어느\s*쪽")
# 원문 내 긍정 요구의 분해에만 사용한다. 위험 키워드가 과거 이력에
# 존재하더라도 그것만으로 현재 위험을 부활시키지 않는다.
_CEILING = re.compile(r"천[장정]|반자|단\s*내림|등\s*박스|조명\s*박스|우물\s*천장")
_CEILING_EQUIPMENT = re.compile(
    r"배관|덕트|환기\s*설비|시스템\s*에어컨|냉난방|간접\s*조명|간접\s*등|"
    r"매입\s*등|다운\s*라이트|스프링클러|감지기|소방"
)
_CHANGE = re.compile(
    r"시공|공사|설치|만들|달[아고]|단\s*내림|박스|도면|배치|이동|변경|"
    r"닫기|막[아고]|내리|넣|매립|보강|열[어고]|확인|준비|살펴|정해|정하"
)
_POCKET = re.compile(
    r"포켓\s*(?:도어|문)|벽\s*(?:안|속|내부|체\s*속).{0,18}(?:문짝|미닫이|슬라이딩)"
)
_WALL_WORK = re.compile(
    r"벽(?:체|면|을|에|의|속|안)?|가벽|칸막이|개구부|공간|프레임|"
    r"시공|설치|넣|철거|보강|구조|두께"
)
_MAX_FACETS = 12


class RequirementAtom(StrictModel):
    id: str
    subquestion_id: str
    kind: Literal["request", "facet"]
    request_quote: str
    # 관계는 요청 원문을 바꾸지 않고 원자 사이의 검토 연결만 표현한다.
    role: Literal[
        "request",
        "facet",
        "comparison_alternative",
        "design_target",
        "design_deliverable",
        "clearance_check",
        "assembly_subject",
        "performance",
        "applicability",
        "document",
        "load_subject",
        "load_requirement",
        "support_component",
        "fixing_position",
        "sequence_check",
        "first_inspection",
    ] = "facet"
    relation: Literal[
        "root",
        "part_of",
        "compares",
        "alternative_of",
        "describes",
        "requires",
        "applies_to",
        "documents",
        "precedes",
        "supports",
        "locates",
        "first_check",
    ] = "part_of"
    related_atom_ids: list[str] = Field(default_factory=list)
    # 이전 발화는 현재 요구 인용에 합치지 않고, 출처와 불확실성을 따로 보존한다.
    context_quote: str = ""
    context_history_index: int | None = Field(default=None, ge=0)
    context_source: Literal["none", "prior_user_history"] = "none"
    context_status: Literal["none", "unconfirmed_user_observation"] = "none"

    @model_serializer(mode="wrap")
    def _serialize_atom(self, handler):
        """Preserve exact legacy receipt identity; never omit an explicit R27 field."""
        data = handler(self)
        extensions = {
            "role",
            "relation",
            "related_atom_ids",
            "context_quote",
            "context_history_index",
            "context_source",
            "context_status",
        }
        if (
            not (self.model_fields_set & extensions)
            and self.role == "facet"
            and self.relation == "part_of"
            and not self.related_atom_ids
            and not self.context_quote
            and self.context_history_index is None
            and self.context_source == self.context_status == "none"
        ):
            for name in extensions:
                data.pop(name, None)
        return data


class R15Plan(req.RequirementPlan):
    validation_revision: Literal["R15"] = "R15"
    atoms: list[RequirementAtom] = Field(default_factory=list)


def _facet_terms(text: str) -> set[str]:
    return req._request_terms(text)


def _comparison_labels(quote: str) -> list[str]:
    """앞 문장에 소개한 대상과 뒤 문장의 비교 대상도 실제 표기로 보존."""
    if (
        not _COMPARISON.search(quote)
        or req._RESTRICTION.search(quote)
        or req._UNCERTAIN_CONDITION.search(quote)
    ):
        return []
    groups: dict[str, list[tuple[int, int, str]]] = {}
    for topic in TOPICS:
        if topic.name in CONTEXT_TOPICS:
            continue
        for match in topic.pattern.finditer(quote):
            label = match.group().strip()
            # 대상과 여러 동작이 함께 잡힌 넓은 감지 표현은
            # 비교 대상 자체를 나타내는 짧은 표기로 사용하지 않는다.
            if 2 <= len(label) <= 30 and not re.search(r"[.!?？。;\n]", label):
                groups.setdefault(family(topic.name), []).append(
                    (match.start(), match.end(), label)
                )
    out = []
    for spans in groups.values():
        kept = []
        for start, end, label in sorted(spans, key=lambda s: (-(s[1] - s[0]), s[0])):
            if not any(start < b and end > a for a, b, _ in kept):
                kept.append((start, end, label))
        labels = list(dict.fromkeys(label for _, _, label in sorted(kept)))
        if len(labels) >= 2:
            out.extend(label for label in labels if label not in out)
    return out


def _literal_facets(quote: str) -> list[str]:
    """질문 문장의 명시 목록을 원문 부분 문자열로만 추출한다."""
    pieces = []
    for a, b in req._clause_spans(quote):
        clause = quote[a:b].strip()
        if not clause or not _QUESTION.search(clause):
            continue
        # 제외·가정·선택 범위가 섞인 문장을 긍정 목록으로 바꾸지 않는다.
        # 해당 전체 원문은 별도 request atom에서 그대로 검토한다.
        if req._RESTRICTION.search(clause) or req._UNCERTAIN_CONDITION.search(clause):
            continue
        spans = _LIST_LINK.split(clause)
        if len(spans) < 2:
            # "장단점" 자체는 의미상 두 부분이지만 원문에 없는 항목을
            # 합성 anchor로 만들지 않는다. 비교 전체의 검토를 요구한다.
            continue
        candidates = [s.strip(" \t\r\n.!?？。;") for s in spans]
        meaningful = [s for s in candidates if s and _facet_terms(s)]
        if len(meaningful) < 2:
            continue
        for part in meaningful:
            if part in quote and part not in pieces:
                pieces.append(part)
    for label in _comparison_labels(quote):
        if not any(label in part for part in pieces):
            pieces.append(label)
    # 제한보다 많은 항목은 전체 request atom으로 남는다. 잘린 목록을
    # 모두 충족한 것으로 해석하지 않도록 전체 검토도 반드시 수행한다.
    return pieces[:_MAX_FACETS]


def _owner(facet: str, subs: list[req.RequirementSubquestion]) -> str:
    terms = _facet_terms(facet)
    # 동일 원문을 여러 분석 요구가 공유하면 실제로 해당 항목을 다룬
    # 요구에 한 번만 배정한다. 불명확할 때도 항목을 버리지 않는다.
    return max(
        subs,
        key=lambda s: (
            sum(t in s.text.casefold() for t in terms),
            int(facet in s.text),
            int(s.text == s.request_quote),
            -len(s.text),
        ),
    ).id


def _active_quote(original: ConsultInput, sub, plan) -> str | None:
    quote = sub.request_quote
    if not quote or original.question.count(quote) != 1:
        return None
    scope = requirement_scope(sub, plan)
    return scope.sub.text if scope is not None else None


def build_r15_plan(original: ConsultInput, plan: req.RequirementPlan) -> R15Plan:
    """검증된 R14 계획의 ID, 조건, 사실, 검색 의도를 그대로 유지한다."""
    data = plan.model_dump(exclude={"validation_revision", "atoms"})
    atoms: list[RequirementAtom] = []
    by_anchor: dict[str, list[req.RequirementSubquestion]] = {}
    active_quotes = {}
    flags = list(plan.risk_flags)
    for sub in plan.subquestions:
        active = _active_quote(original, sub, plan)
        if active is None:
            # 유효하지 않은 anchor는 새로운 긍정 범위나 위험 근거가 될 수 없다.
            continue
        active_quotes[sub.id] = active
        atoms.append(
            RequirementAtom(
                id=f"{sub.id}.a1",
                subquestion_id=sub.id,
                kind="request",
                request_quote=sub.request_quote,
            )
        )
        by_anchor.setdefault(sub.request_quote, []).append(sub)
    for quote, owners in by_anchor.items():
        active = active_quotes[owners[0].id]
        # 기존 evidence scope가 제외 문구를 분리한 경우에는 실제 원문
        # 전체만 request atom으로 남기고 합성된 구간을 facet으로 쓰지 않는다.
        if active != quote:
            continue
        facets = _literal_facets(quote)
        for facet in facets:
            sid = _owner(facet, owners)
            n = 1 + sum(a.subquestion_id == sid for a in atoms)
            atoms.append(
                RequirementAtom(
                    id=f"{sid}.a{n}",
                    subquestion_id=sid,
                    kind="facet",
                    request_quote=facet,
                )
            )
    # 독립 요구의 단어끼리 합쳐 위험을 새로 만들지 않는다. 같은 활성
    # 원문에서만 위험 대상과 실제 작업 맥락을 함께 확인한다.
    active_texts = list(dict.fromkeys(active_quotes.values()))
    if any(
        _CEILING.search(text) and _CEILING_EQUIPMENT.search(text) and _CHANGE.search(text)
        for text in active_texts
    ):
        flags.append("fire")
    if any(
        _POCKET.search(text) and _WALL_WORK.search(text) and _CHANGE.search(text)
        for text in active_texts
    ):
        flags.append("structure")
    data.update(
        validation_revision="R15",
        atoms=atoms,
        risk_flags=list(dict.fromkeys(flags)),
        decision_impact="risk" if flags else plan.decision_impact,
    )
    return R15Plan.model_validate(data, strict=True)


def validate_relation_graph(plan: R15Plan) -> bool:
    """원자 관계가 같은 요구 안의 실제 원자만 가리키는지 확인한다."""
    if not isinstance(plan, R15Plan):
        return False
    by_id = {atom.id: atom for atom in plan.atoms}
    if len(by_id) != len(plan.atoms):
        return False
    roots = {sub.id: [] for sub in plan.subquestions}
    for atom in plan.atoms:
        if atom.subquestion_id not in roots:
            return False
        if atom.kind == "request":
            roots[atom.subquestion_id].append(atom)
            if atom.role != "request" or atom.relation not in {"root", "compares"}:
                return False
        elif atom.role == "request" or atom.relation == "root":
            return False
        if len(atom.related_atom_ids) != len(set(atom.related_atom_ids)) or any(
            ref == atom.id or ref not in by_id or by_id[ref].subquestion_id != atom.subquestion_id
            for ref in atom.related_atom_ids
        ):
            return False
        if atom.context_status == "unconfirmed_user_observation":
            if (
                atom.kind != "request"
                or not atom.context_quote
                or atom.context_history_index is None
                or atom.context_source != "prior_user_history"
            ):
                return False
        elif (
            atom.context_quote
            or atom.context_history_index is not None
            or atom.context_source != "none"
        ):
            return False
    return all(len(items) == 1 for items in roots.values())


_COMPARE = re.compile(r"비교|차이|장단점|어느\s*쪽|(?:바꿀|유지할|살릴)지|살려도|재사용")
_REQUEST = re.compile(
    r"[?？]|(?:알고|확인하고|비교하고)\s*싶|궁금|(?:알려|설명|비교|확인|검토)\s*해?\s*(?:주세요|줘)"
)
_UNCONFIRMED = re.compile(r"아마|만약|가정|모르|같(?:아|아요|은데|습니다)|일지도")
_FOLLOW_UP_CHECK = re.compile(
    r"^(?:(?:먼저|그럼|그러면)\s*){0,2}(?:뭐부터|뭘부터|무엇부터|어디부터|"
    r"뭐|뭘|무엇|어디).{0,36}(?:확인|점검|살펴|시작|검토)"
    r"|^(?:그럼|그러면).{0,36}(?:확인|점검|살펴)"
)
_DESIGN_TARGET = re.compile(
    r"(?:시스템\s*)?에어컨.{0,12}(?:매립|단내림)|"
    r"(?:매립|단내림).{0,12}(?:시스템\s*)?에어컨|"
    r"시스템\s*에어컨|에어컨|냉난방기|실내기|실외기|"
    r"간접\s*조명(?:\s*박스)?|간접등|코브\s*조명(?:\s*박스)?|"
    r"조명\s*박스|단내림"
)
_DESIGN_DELIVERABLE = re.compile(r"평면도|단면도|천장도|상세도|배치도|도면|스케치")
_CLEARANCE_CHECK = re.compile(r"간섭|설치\s*여유|여유|간격|공간|높이|배관|덕트|점검\s*공간")
_CLOSE_SEQUENCE = re.compile(
    r"시공\s*순서|작업\s*순서|공정\s*순서|"
    r"(?:천장|천정).{0,18}(?:닫|마감|막)(?:기|은|을|고)?\s*전(?:에)?|"
    r"(?:닫|마감).{0,12}(?:천장|천정)|은폐\s*전|마감\s*전|닫기\s*전"
)
_ASSEMBLY_SUBJECT = re.compile(
    r"조립(?:된)?\s*(?:벽체|구성체)|구성된\s*벽체|구성체|조립체|"
    r"벽체\s*(?:전체|구성|시스템)|내화구조|방화구획"
)
_ASSEMBLY_PERFORMANCE = re.compile(r"내화\s*성능|방화\s*성능|차음\s*성능|단열\s*성능|내화시간|성능")
_APPLICABILITY = re.compile(
    r"적용\s*(?:범위|대상|조건|여부)|인정\s*(?:대상|범위|내용)|"
    r"건축물|부위|예외|경과\s*규정|적용\s*시점"
)
_DOCUMENTS = re.compile(
    r"품질관리서|시험성적서|인정\s*서류|인정서|인증서|납품확인서|설계도서|"
    r"작업설명서|증빙\s*서류|제출\s*서류|서류"
)
_LOAD_SUBJECT = re.compile(
    r"펜던트(?:\s*조명)?|실링\s*팬|실링팬|무거운\s*(?:조명|기구|설비)|"
    r"등기구|조명\s*기구|중량물"
)
_LOAD_REQUIREMENT = re.compile(r"무게|하중|중량|무거운")
_SUPPORT_COMPONENT = re.compile(r"브라켓|브래킷|보강|지지|고정|체결|앵커|앙카")
_FIXING_POSITION = re.compile(r"고정\s*위치|설치\s*위치|보강\s*위치|지지\s*위치|위치")
_ALTERNATIVE_MODIFIER = re.compile(
    r"(?:벽면\s*)?(?:노출|매립|숨김|히든|일반|접이식|여닫이|미닫이)(?:형|식)?\s*$"
)
_COMPARISON_LINK = re.compile(
    r"와|과|이랑|랑|대|vs\.?|또는|혹은|중(?:에서|에)?|비교|차이|대조|장단점"
)


def analysis_messages(
    request: ConsultInput, scoped: ConsultInput, base: QuestionPlan
) -> list[tuple[str, str]]:
    return stateful.analysis_messages(request, scoped, base)


def _request_clauses(text: str) -> list[str]:
    return [text[a:b].strip() for a, b in req._clause_spans(text) if _REQUEST.search(text[a:b])]


def _safe_atom_quote(quote: str, anchor: str) -> bool:
    return bool(
        quote
        and quote == quote.strip()
        and anchor.count(quote) == 1
        and generation._mask_data(quote) == quote
        and req._literal_anchor(quote, anchor)
    )


def _positive_relation_clauses(text: str) -> list[str]:
    """부정·가정 문장을 긍정으로 바꾸지 않고 명시된 대조 뒤의 활성 절만 사용."""
    out = []
    for a, b in req._clause_spans(text):
        clause = text[a:b].strip()
        if not clause:
            continue
        if _UNCONFIRMED.search(clause):
            continue
        if req._RESTRICTION.search(clause):
            parts = re.split(r"(?:아니라|말고)\s*", clause)
            if len(parts) < 2:
                continue
            clause = parts[-1].strip()
            if not clause or req._RESTRICTION.search(clause) or _UNCONFIRMED.search(clause):
                continue
        out.append(clause)
    return out


def _relation_span_matches(pattern: re.Pattern, clause: str) -> list[str]:
    spans = []
    for match in pattern.finditer(clause):
        quote = match.group().strip()
        if _safe_atom_quote(quote, clause):
            spans.append((match.start(), match.end(), quote))
    kept = []
    for start, end, quote in sorted(spans, key=lambda item: (-(item[1] - item[0]), item[0])):
        if not any(start < other_end and end > other_start for other_start, other_end, _ in kept):
            kept.append((start, end, quote))
    return list(dict.fromkeys(quote for _, _, quote in sorted(kept)))


def _comparison_alternatives(clause: str, *, anchor: str | None = None) -> list[str]:
    """같은 주제 계열의 서로 다른 실제 표기만 비교 대안으로 연결한다."""
    labels = _comparison_labels(clause)
    if len(labels) < 2:
        return []
    spans = []
    for label in labels:
        start = clause.rfind(label)
        if start < 0:
            return []
        spans.append((start, start + len(label), label))
    # 짧은 별칭과 긴 표기가 같은 위치를 가리키면 하나의 대상으로 취급한다.
    kept = []
    for start, end, label in sorted(spans, key=lambda item: (-(item[1] - item[0]), item[0])):
        if not any(start < other_end and end > other_start for other_start, other_end, _ in kept):
            kept.append((start, end, label))
    positions = sorted(kept)
    if len(positions) < 2:
        return []
    families = [
        {family(name) for name in topics.topics(label) if name not in topics.CONTEXT_TOPICS}
        for _, _, label in positions
    ]
    common_families = set.intersection(*families) if families and all(families) else set()
    if len(common_families) != 1:
        return []
    linked = any(
        _COMPARISON_LINK.search(clause[left_end:right_start])
        for (_, left_end, _), (right_start, _, _) in itertools.pairwise(positions)
    ) or bool(_COMPARISON_LINK.search(clause[positions[-1][1] :]))
    if not linked:
        return []
    expanded = []
    target_anchor = anchor or clause
    for label_start, label_end, label in positions:
        start = label_start
        prefix = clause[:label_start]
        modifier = _ALTERNATIVE_MODIFIER.search(prefix)
        if modifier:
            start = modifier.start()
        quote = clause[start:label_end]
        # The span must still be an exact literal and contain the topic label.
        if label not in quote or not _safe_atom_quote(quote, target_anchor):
            quote = label
        if not _safe_atom_quote(quote, target_anchor):
            return []
        if quote not in expanded:
            expanded.append(quote)
    return expanded if len(expanded) >= 2 else []


def _clause_topic_labels(clause: str) -> dict[str, list[str]]:
    """비교 후보 절에서 기존 주제 사전의 실제 표기를 계열별로 추출한다."""
    grouped: dict[str, list[tuple[int, int, str]]] = {}
    for topic in topics.TOPICS:
        if topic.name in topics.CONTEXT_TOPICS:
            continue
        for match in topic.pattern.finditer(clause):
            label = match.group().strip()
            if not 2 <= len(label) <= 30 or re.search(r"[.!?？。;\n]", label):
                continue
            start = match.start()
            modifiers = list(_ALTERNATIVE_MODIFIER.finditer(clause[:start]))
            if modifiers and not clause[modifiers[-1].end() : start].strip():
                start = modifiers[-1].start()
                label = clause[start : match.end()].strip()
            grouped.setdefault(family(topic.name), []).append((start, match.end(), label))
    result = {}
    for family_name, spans in grouped.items():
        kept = []
        for start, end, label in sorted(spans, key=lambda item: (-(item[1] - item[0]), item[0])):
            if not any(
                start < other_end and end > other_start for other_start, other_end, _ in kept
            ):
                kept.append((start, end, label))
        labels = list(dict.fromkeys(label for _, _, label in sorted(kept)))
        if labels:
            result[family_name] = labels
    return result


def _prior_rain_observation(request: ConsultInput, sub) -> tuple[str, int] | None:
    """현재의 열린 확인 질문에 허용된 과거 사용자 관찰을 미확정 문맥으로만 연결."""
    scope = stateful._scope(request)
    if (
        scope.reset
        or not _FOLLOW_UP_CHECK.search(sub.request_quote)
        or not any(sub.request_quote in part for part in scope.parts)
    ):
        return None
    allowed = {(message.role, message.text) for message in scope.history if message.role == "user"}
    for index in range(len(request.history) - 1, -1, -1):
        message = request.history[index]
        if message.role != "user" or (message.role, message.text) not in allowed:
            continue
        if req._INJECTION.search(message.text):
            continue
        for clause in reversed(stateful._clauses(message.text)):
            if (
                stateful._RAIN.search(clause)
                and stateful._MOISTURE.search(clause)
                and stateful._ASSERTION.search(clause)
                and not stateful._REQUEST.search(clause)
                and not stateful._is_cancel(clause)
                and _safe_atom_quote(clause, message.text)
            ):
                return clause, index
    return None


def _first_inspection_quote(quote: str) -> str | None:
    """현재 질문에서 첫 점검을 묻는 정확한 부분 문자열만 분리한다."""
    for a, b in req._clause_spans(quote):
        clause = quote[a:b].strip()
        match = re.search(r"뭐부터|뭘부터|무엇부터|어디부터", clause)
        if match is None:
            continue
        candidate = clause[match.start() :]
        if (
            re.search(r"확인|점검|살펴|검사|조사", candidate)
            and _REQUEST.search(candidate)
            and not _UNCONFIRMED.search(candidate)
            and not req._RESTRICTION.search(candidate)
            and _safe_atom_quote(candidate, quote)
        ):
            return candidate
    return None


def _attach_relation_atoms(request: ConsultInput, plan: R15Plan) -> R15Plan:
    """원문 facet에만 일반 관계를 연결하고 계획·사실·위험 값은 바꾸지 않는다."""
    atoms = list(plan.atoms)
    by_sub = {sub.id: sub for sub in plan.subquestions}
    query_updates: dict[str, str] = {}
    for sid, sub in by_sub.items():
        own = [atom for atom in atoms if atom.subquestion_id == sid]
        root = next((atom for atom in own if atom.kind == "request"), None)
        if root is None:
            return plan
        for atom in own:
            if atom.kind == "facet":
                atoms[atoms.index(atom)] = atom.model_copy(
                    update={
                        "role": "facet",
                        "relation": "part_of",
                        "related_atom_ids": [root.id],
                    }
                )
        root = root.model_copy(
            update={
                "role": "request",
                "relation": "root",
                "related_atom_ids": list(
                    dict.fromkeys(atom.id for atom in own if atom.kind == "facet")
                ),
            }
        )
        atoms[atoms.index(next(a for a in atoms if a.id == root.id))] = root
        scope = requirement_scope(sub, plan)
        if scope is None:
            continue
        # Scope가 원문 전체와 다르면 취소·제외된 절을 관계 facet으로 복원하지 않는다.
        active_text = scope.sub.text
        if active_text == sub.request_quote:
            clauses = _positive_relation_clauses(active_text)
            raw_clauses = [
                active_text[a:b].strip()
                for a, b in req._clause_spans(active_text)
                if active_text[a:b].strip()
            ]
            eligible_context_clauses = list(clauses)
            eligible_context_clauses.extend(
                clause
                for clause in raw_clauses
                if clause not in clauses
                and not req._RESTRICTION.search(clause)
                and (_UNCONFIRMED.search(clause) or req._UNCERTAIN_CONDITION.search(clause))
            )
            eligible_context_clauses = list(dict.fromkeys(eligible_context_clauses))
            node_specs: dict[str, tuple[str, str, set[str]]] = {}
            action_quotes: list[str] = []
            comparison_quotes: list[str] = []

            def add_nodes(
                quotes,
                role,
                relation,
                related_roles=(),
                *,
                request_quote=sub.request_quote,
                target_specs=node_specs,
            ):
                for quote in quotes:
                    if not _safe_atom_quote(quote, request_quote):
                        continue
                    if quote not in target_specs:
                        target_specs[quote] = (role, relation, set(related_roles))
                    else:
                        target_specs[quote][2].update(related_roles)

            def add_comparison(alternatives, comparison_quotes, current_atoms):
                nonlocal root
                if not alternatives:
                    return
                comparison_quotes.extend(alternatives)
                add_nodes(
                    alternatives,
                    "comparison_alternative",
                    "alternative_of",
                    {"request", "comparison_alternative"},
                )
                current_root = next(a for a in current_atoms if a.id == root.id)
                root = current_root.model_copy(update={"relation": "compares"})
                current_atoms[current_atoms.index(current_root)] = root

            # 마지막 활성 요청 절을 검토 가능한 작업 단위로 보존한다.
            # 원문 전체는 root에 남기고, 이 절은 검색과 생성에 전달한다.
            request_clauses = [clause for clause in clauses if _REQUEST.search(clause)]
            if request_clauses:
                action_quote = request_clauses[-1]
                needs_action_facet = len(clauses) > 1 or bool(_COMPARE.search(action_quote))
                if needs_action_facet and _safe_atom_quote(action_quote, sub.request_quote):
                    action_quotes.append(action_quote)
                    add_nodes([action_quote], "facet", "requires", {"comparison_alternative"})

            for clause in clauses:
                targets = _relation_span_matches(_DESIGN_TARGET, clause)
                deliverables = _relation_span_matches(_DESIGN_DELIVERABLE, clause)
                clearances = _relation_span_matches(_CLEARANCE_CHECK, clause)
                sequences = _relation_span_matches(_CLOSE_SEQUENCE, clause)
                if targets and (deliverables or clearances or sequences):
                    add_nodes(
                        targets,
                        "design_target",
                        "requires",
                        {"design_deliverable", "clearance_check", "sequence_check"},
                    )
                    add_nodes(deliverables, "design_deliverable", "describes", {"design_target"})
                    add_nodes(clearances, "clearance_check", "applies_to", {"design_target"})
                    add_nodes(
                        sequences,
                        "sequence_check",
                        "precedes",
                        {"design_target", "clearance_check"},
                    )

                assemblies = _relation_span_matches(_ASSEMBLY_SUBJECT, clause)
                performances = _relation_span_matches(_ASSEMBLY_PERFORMANCE, clause)
                applicability = _relation_span_matches(_APPLICABILITY, clause)
                documents = _relation_span_matches(_DOCUMENTS, clause)
                if assemblies and (performances or applicability or documents):
                    add_nodes(
                        assemblies,
                        "assembly_subject",
                        "requires",
                        {"performance", "applicability", "document"},
                    )
                    add_nodes(performances, "performance", "applies_to", {"assembly_subject"})
                    add_nodes(applicability, "applicability", "applies_to", {"assembly_subject"})
                    add_nodes(
                        documents,
                        "document",
                        "documents",
                        {"assembly_subject", "applicability", "performance"},
                    )
                elif applicability and documents:
                    add_nodes(applicability, "applicability", "part_of")
                    add_nodes(documents, "document", "documents", {"applicability"})

                load_subjects = _relation_span_matches(_LOAD_SUBJECT, clause)
                loads = _relation_span_matches(_LOAD_REQUIREMENT, clause)
                supports = _relation_span_matches(_SUPPORT_COMPONENT, clause)
                positions = _relation_span_matches(_FIXING_POSITION, clause)
                close_steps = _relation_span_matches(_CLOSE_SEQUENCE, clause)
                if load_subjects and (loads or supports or positions or close_steps):
                    add_nodes(
                        load_subjects,
                        "load_subject",
                        "requires",
                        {
                            "load_requirement",
                            "support_component",
                            "fixing_position",
                            "sequence_check",
                        },
                    )
                    add_nodes(loads, "load_requirement", "applies_to", {"load_subject"})
                    add_nodes(
                        supports,
                        "support_component",
                        "supports",
                        {"load_subject", "load_requirement"},
                    )
                    add_nodes(
                        positions,
                        "fixing_position",
                        "locates",
                        {"support_component", "load_subject"},
                    )
                    add_nodes(
                        close_steps,
                        "sequence_check",
                        "precedes",
                        {"support_component", "fixing_position"},
                    )

                add_comparison(
                    _comparison_alternatives(clause, anchor=sub.request_quote),
                    comparison_quotes,
                    atoms,
                )

            # 첫 대안은 앞 문장에, 비교 요청은 마지막 문장에 있을 수 있다.
            # 긍정 절만 연결하고 모든 인용이 원문에 그대로 있는지 다시 확인한다.
            comparison_request = next(
                (clause for clause in reversed(request_clauses) if _COMPARE.search(clause)),
                None,
            )
            if comparison_request:
                marker = _COMPARE.search(comparison_request)
                request_labels = _clause_topic_labels(comparison_request)
                for family_name, labels in request_labels.items():
                    combined_labels = []
                    for clause in eligible_context_clauses:
                        if clause == comparison_request:
                            continue
                        combined_labels.extend(_clause_topic_labels(clause).get(family_name, []))
                    combined_labels.extend(labels)
                    combined_labels = list(dict.fromkeys(combined_labels))
                    if len(combined_labels) < 2:
                        continue
                    probe = " ".join([*combined_labels, marker.group()])
                    add_comparison(
                        _comparison_alternatives(probe, anchor=sub.request_quote),
                        comparison_quotes,
                        atoms,
                    )

            if action_quotes:
                action_quote = action_quotes[-1]
                context_clauses = [
                    condition
                    for condition in plan.explicit_conditions
                    if condition in raw_clauses
                    and condition != action_quote
                    and not req._RESTRICTION.search(condition)
                    and _safe_atom_quote(condition, sub.request_quote)
                ]
                context_clauses.extend(
                    clause
                    for clause in eligible_context_clauses
                    if clause != action_quote
                    and any(label in clause for label in comparison_quotes)
                )
                context_clauses = list(dict.fromkeys(context_clauses))
                query = action_quote.rstrip(" \t\r\n.!?？。;")
                for context_clause in reversed(context_clauses):
                    candidate = f"{context_clause.rstrip(' \t\r\n.!?？。;')} {query}".strip()
                    if len(candidate) <= 300:
                        query = candidate
                facet_count = sum(
                    atom.subquestion_id == sid and atom.kind == "facet" for atom in atoms
                )
                if (
                    (
                        action_quote.rstrip(" \t\r\n.!?？。;") != sub.text.rstrip(" \t\r\n.!?？。;")
                        or context_clauses
                        or facet_count >= _MAX_FACETS
                    )
                    and req._safe_generated(query, 300)
                    and req._preserves_restrictions(query, request.question)
                ):
                    query_updates[sid] = query
            # Reuse existing exact facets. Add only missing literal spans and
            # never exceed the existing per-request facet ceiling.
            current = [a for a in atoms if a.subquestion_id == sid]
            root_id = root.id
            next_index = (
                max(
                    (
                        int(m.group(1))
                        for a in current
                        if (m := re.fullmatch(re.escape(sid) + r"\.a(\d+)", a.id))
                    ),
                    default=0,
                )
                + 1
            )
            quote_to_id = {a.request_quote: a.id for a in current if a.kind == "facet"}
            for quote, (role, relation, related_roles) in node_specs.items():
                atom_id = quote_to_id.get(quote)
                if atom_id is None:
                    if role == "comparison_alternative":
                        equivalent = [
                            atom
                            for atom in current
                            if atom.kind == "facet"
                            and atom.role == "facet"
                            and atom.relation == "part_of"
                            and atom.request_quote != quote
                            and atom.request_quote in quote
                            and req._specific_families(atom.request_quote)
                            & req._specific_families(quote)
                        ]
                        if len(equivalent) == 1:
                            old = equivalent[0]
                            canonical_quote = max((old.request_quote, quote), key=len)
                            promoted = old.model_copy(
                                update={
                                    "request_quote": canonical_quote,
                                    "role": role,
                                    "relation": relation,
                                    "related_atom_ids": [root_id],
                                }
                            )
                            atoms[atoms.index(old)] = promoted
                            current[current.index(old)] = promoted
                            quote_to_id[quote] = old.id
                            quote_to_id[old.request_quote] = old.id
                            atom_id = old.id
                    if atom_id is None:
                        facet_count = sum(a.kind == "facet" for a in current)
                        if facet_count >= _MAX_FACETS:
                            # 기존의 독립 점검 항목을 버려 새 작업 facet을 만들지 않는다.
                            # 이 경우에도 root와 우선 검색 질의에 요청 전체를 보존한다.
                            continue
                        atom_id = f"{sid}.a{next_index}"
                        next_index += 1
                        atom = RequirementAtom(
                            id=atom_id,
                            subquestion_id=sid,
                            kind="facet",
                            request_quote=quote,
                            role=role,
                            relation=relation,
                            related_atom_ids=[root_id],
                        )
                        atoms.append(atom)
                        current.append(atom)
                        quote_to_id[quote] = atom_id
                else:
                    old = next(a for a in current if a.id == atom_id)
                    atom = old.model_copy(
                        update={
                            "role": role,
                            "relation": relation,
                            "related_atom_ids": list(
                                dict.fromkeys([root_id, *old.related_atom_ids])
                            ),
                        }
                    )
                    atoms[atoms.index(old)] = atom
                    current[current.index(old)] = atom
            # Resolve role links only after every exact quote has an atom ID.
            role_ids: dict[str, list[str]] = {}
            for atom in current:
                if atom.kind == "facet":
                    role_ids.setdefault(atom.role, []).append(atom.id)
            for quote, (role, relation, related_roles) in node_specs.items():
                atom_id = quote_to_id.get(quote)
                if atom_id is None:
                    continue
                old = next(a for a in atoms if a.id == atom_id)
                links = [root_id]
                links.extend(
                    candidate
                    for related_role in sorted(related_roles)
                    for candidate in role_ids.get(related_role, [])
                    if candidate != atom_id
                )
                new = old.model_copy(
                    update={
                        "role": role,
                        "relation": relation,
                        "related_atom_ids": list(dict.fromkeys(links)),
                    }
                )
                atoms[atoms.index(old)] = new
            current_ids = {a.id for a in atoms if a.subquestion_id == sid and a.kind == "facet"}
            root = next(a for a in atoms if a.id == root_id)
            root_links = list(
                dict.fromkeys(
                    [
                        *root.related_atom_ids,
                        *sorted(current_ids),
                    ]
                )
            )
            atoms[atoms.index(root)] = root.model_copy(
                update={
                    "related_atom_ids": root_links,
                }
            )
            action_ids = {quote_to_id[quote] for quote in action_quotes if quote in quote_to_id}
            if action_ids:
                positions = [i for i, atom in enumerate(atoms) if atom.subquestion_id == sid]
                if positions:
                    first = positions[0]
                    before = atoms[:first]
                    after = [atom for atom in atoms[first:] if atom.subquestion_id != sid]
                    sub_atoms = [atom for atom in atoms if atom.subquestion_id == sid]
                    sub_root = next(atom for atom in sub_atoms if atom.kind == "request")
                    ordered_facets = [
                        atom for atom in sub_atoms if atom.kind == "facet" and atom.id in action_ids
                    ]
                    ordered_facets.extend(
                        atom
                        for atom in sub_atoms
                        if atom.kind == "facet" and atom.id not in action_ids
                    )
                    atoms = [*before, sub_root, *ordered_facets, *after]
        # 과거 강우 관련 증상은 열린 점검 요청에 미확정 사용자 관찰로만 연결한다.
        context = _prior_rain_observation(request, sub)
        if context is not None:
            quote, history_index = context
            root = next(a for a in atoms if a.subquestion_id == sid and a.kind == "request")
            first_quote = _first_inspection_quote(sub.request_quote)
            first_atom_id = None
            if first_quote is not None:
                existing = next(
                    (
                        a
                        for a in atoms
                        if a.subquestion_id == sid
                        and a.kind == "facet"
                        and a.request_quote == first_quote
                    ),
                    None,
                )
                if existing is not None:
                    first_atom = existing.model_copy(
                        update={
                            "role": "first_inspection",
                            "relation": "first_check",
                            "related_atom_ids": [root.id],
                        }
                    )
                    atoms[atoms.index(existing)] = first_atom
                    first_atom_id = first_atom.id
                elif (
                    sum(a.subquestion_id == sid and a.kind == "facet" for a in atoms) < _MAX_FACETS
                ):
                    next_index = (
                        max(
                            (
                                int(m.group(1))
                                for a in atoms
                                if a.subquestion_id == sid
                                and (m := re.fullmatch(re.escape(sid) + r"\.a(\d+)", a.id))
                            ),
                            default=0,
                        )
                        + 1
                    )
                    first_atom = RequirementAtom(
                        id=f"{sid}.a{next_index}",
                        subquestion_id=sid,
                        kind="facet",
                        request_quote=first_quote,
                        role="first_inspection",
                        relation="first_check",
                        related_atom_ids=[root.id],
                    )
                    atoms.append(first_atom)
                    first_atom_id = first_atom.id
            root = next(a for a in atoms if a.id == root.id)
            links = list(
                dict.fromkeys(
                    [
                        *root.related_atom_ids,
                        *([first_atom_id] if first_atom_id else []),
                    ]
                )
            )
            atoms[atoms.index(root)] = root.model_copy(
                update={
                    "context_quote": quote,
                    "context_history_index": history_index,
                    "context_source": "prior_user_history",
                    "context_status": "unconfirmed_user_observation",
                    "related_atom_ids": links,
                }
            )
    updates = {"atoms": atoms}
    if query_updates:
        subquestions = []
        for sub in plan.subquestions:
            if sub.id not in query_updates:
                subquestions.append(sub)
                continue
            # R18 query_plan은 0번 슬롯에 원문을 두고 1번 슬롯을 첫 검색 질의로 쓴다.
            queries = req._unique([sub.text, query_updates[sub.id], *sub.queries])[
                : req._MAX_QUERIES
            ]
            subquestions.append(sub.model_copy(update={"queries": queries}, deep=True))
        updates.update(
            {
                "subquestions": subquestions,
                "queries": req._unique(q for sub in subquestions for q in sub.queries)[:24],
            }
        )
    updated = plan.model_copy(update=updates, deep=True)
    return updated if validate_relation_graph(updated) else plan
