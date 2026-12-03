"""검색 후보의 출처·대상·목적 검증과 직접 근거 묶음."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from app.knowledge import bm25

from .. import source_policy, topics
from .index import MokgongIndex, Record
from .schemas import EvidenceMatch, QuestionPlan, SearchResult, Subquestion
from .understanding import _question_subjects, risks

_INTENTS = {
    "compare": "choose",
    "comparison": "choose",
    "selection": "choose",
    "definition": "meaning",
    "explain": "meaning",
    "material": "material",
    "materials": "material",
    "installation": "method",
    "repair": "defect",
    "cost": "price",
    "estimate": "price",
    "quote": "price",
    "duration": "period",
    "schedule": "order",
    "sequence": "order",
    "risk": "safety",
    "inspection": "prep",
    "preparation": "prep",
    "비교": "choose",
    "선택": "choose",
    "뜻": "meaning",
    "용어": "meaning",
    "시공": "method",
    "공법": "method",
    "자재": "material",
    "하자": "defect",
    "견적": "price",
    "비용": "price",
    "금액": "price",
    "기간": "period",
    "순서": "order",
    "공정": "order",
    "안전": "safety",
    "점검": "prep",
    "준비": "prep",
    "법": "legal",
    "셀프": "diy",
}
_RISK_GOALS = frozenset({"safety", "legal", "defect", "price", "period"})
_HIGH_RISK_GOALS = frozenset({"safety", "legal", "defect"})
_EXPLICIT_ORDER_CONTEXTS = frozenset({"electrical"})
_GENERIC_WOOD_FINISH_ORDER = re.compile(
    r"(?:마감|도배).{0,35}목공.{0,15}바탕|목공.{0,15}바탕.{0,35}(?:마감|도배)"
)
_LOW_AUTHORITY = frozenset({"blog", "community", "platform", "experience", "news", "book"})
_CARD_GENERAL_SCOPES = frozenset(
    {
        "cross_trade_consult",
        "cross_trade_summary",
        "mokgong_consult",
        "mokgong_summary",
        "site_book_example",
        "anecdote_or_term_only",
    }
)
_WOOD_SCOPES = frozenset(
    {
        "wood_material_or_structural_joinery",
        "specific_wood_ceiling_or_nonbearing_partition",
        "wood_general_conditional",
    }
)
_LOCATION_SCOPES = frozenset(
    {
        "stairs_railing_outdoor_deck",
        "lowest_floor_or_roof_insulation",
        "new_concrete_formwork_condensation",
        "verified_excs_gypsum",
    }
)
_METAL = re.compile(r"경량\s*철골|철골|금속\s*(?:틀|스터드|샛기둥|골조)|스틸\s*스터드")
_WOOD = re.compile(r"목조|목재\s*(?:틀|스터드|샛기둥|골조)|각재|나무\s*틀")
_COMPARE = re.compile(r"비교|차이|중\s*뭐|어느\s*쪽|장단점")
_CLAUSE_BREAK = re.compile(r"[!?？。;\n]|(?<!\d)\.(?!\d)")
_NEGATED_SCOPE = re.compile(
    r"아니|아닌|아닙|아닐|않|말고|제외|취소|철회|"
    r"빼(?:고|면|서|줘|\s*주세요|기로)|없던\s*걸로|"
    r"(?:^|\s)안\s*(?:하|해|쓸|쓰|사용|넣|달|할)|"
    r"무관|상관\s*없"
)
_HYPOTHETICAL_SCOPE = re.compile(
    r"만약|가정(?!집|용)|가령|예를\s*들|아마|"
    r"(?:이|라|하|되|있|없|일|인|한다|된다)면|"
    r"이라고\s*(?:치|보면)|(?:인지|일지)\s*모르|확정되지\s*않"
)
_CANCEL_ACTION = re.compile(
    r"(?:취소|철회|제외)\s*(?:합|할게|하겠|했|해(?:줘|\s*주세요)|하고|하지만|하기로|할래)|"
    r"빼\s*(?:고|줘|주세요|기로|겠습니다|겠어요)|"
    r"없던\s*걸로|안\s*하기로|하지\s*않기로"
)
_EXCLUSION_LINK = re.compile(r"제외\s*하고|빼\s*고|말고")
_NEW_SCOPE = re.compile(r"대신|다른\s*(?:공사|작업|주제)|새\s*(?:질문|주제)|별개")
_REFERENTIAL_CANCEL = re.compile(
    r"^\s*(?:그(?:건|거|것|걸|\s*요청)|앞(?:의|서)|이전|아까|방금|"
    r"해당\s*(?:요청|작업)|위(?:의|에서))"
)
_STOP = frozenset(
    {
        "어떻",
        "떻게",
        "나요",
        "까요",
        "해요",
        "는지",
        "인지",
        "있어",
        "있나",
        "방법",
        "할수",
        "하나",
        "해야",
        "어떤",
        "그런",
        "에서",
        "되는",
        "되는지",
    }
)


def meaningful_grams(text: str) -> set[str]:
    return set(bm25.grams(text)) - _STOP


def subject_set(sub: Subquestion, plan: QuestionPlan) -> set[str]:
    """확장문이 아닌 질문/대상에 근거해 범위를 판정한다."""
    result = set(topics.topics(f"{sub.subject} {sub.text}"))
    if sub.subject in topics.BY_TOPIC:
        result.add(sub.subject)
    if len(plan.subquestions) == 1 and not getattr(plan, "requirement_mode", False):
        for name in plan.subjects:
            result.update(topics.topics(name))
            if name in topics.BY_TOPIC:
                result.add(name)
    return result


def goal_set(sub: Subquestion) -> set[str]:
    stated = _INTENTS.get(sub.intent.strip().lower(), sub.intent.strip().lower())
    detected = set(topics.goals(sub.text))
    main = topics.main_goal(sub.text)
    if main:
        detected.add(main)
    if stated in {name for name, _ in topics.GOALS}:
        detected.add(stated)
    return detected


def policy_question(sub: Subquestion, plan: QuestionPlan) -> str:
    # 계획의 확장 질의는 출처의 적용 조건을 충족시키는 증거가 아니다.
    return " ".join((sub.text, sub.subject, *plan.explicit_conditions))


def risk_for(sub: Subquestion, plan: QuestionPlan) -> bool:
    return bool(
        plan.risk_flags
        or subject_set(sub, plan) & topics.RISK_TOPICS
        or goal_set(sub) & _RISK_GOALS
        or source_policy._risky(policy_question(sub, plan), subject_set(sub, plan), "")
    )


def _policy_goal(sub: Subquestion, plan: QuestionPlan) -> str:
    goals = goal_set(sub)
    if plan.risk_flags or subject_set(sub, plan) & topics.RISK_TOPICS:
        return "safety"
    for goal in ("safety", "legal", "defect", "price", "period"):
        if goal in goals:
            return goal
    return topics.main_goal(sub.text) or _INTENTS.get(sub.intent, sub.intent)


def _topic_fit(record: Record, sub: Subquestion, plan: QuestionPlan) -> bool:
    q = subject_set(sub, plan)
    wanted = q - topics.CONTEXT_TOPICS
    offered = record.subjects - topics.CONTEXT_TOPICS
    if wanted and offered and not wanted & offered:
        return False
    if not wanted and "order" in goal_set(sub):
        # Electrical fixtures remain explicit subjects even though electrical
        # is also a cross-trade context topic. Generic wood/finish order queries
        # must not pull unrelated door, floor or baseboard records.
        explicit_contexts = set(topics.topics(sub.text)) & _EXPLICIT_ORDER_CONTEXTS
        if not explicit_contexts and sub.intent == "order" and len(plan.subquestions) == 1:
            explicit_contexts = {
                topic
                for condition in getattr(plan, "explicit_conditions", ())
                if condition.startswith("함께 언급된 공종 문맥:")
                for topic in topics.topics(condition)
                if topic in _EXPLICIT_ORDER_CONTEXTS
            }
        if explicit_contexts:
            if not explicit_contexts & record.subjects or not explicit_contexts & set(
                topics.topics(record.body)
            ):
                return False
        elif (
            getattr(record, "card_id", "") != "mokgong.order.mokgong-timing"
            or offered
            or not _GENERIC_WOOD_FINISH_ORDER.search(record.body)
        ):
            return False
    # 가구와 건축 출입문은 단어가 겹쳐도 적용 범위가 다르다.
    door_topics = {
        "door",
        "door_frame",
        "door_fit",
        "door_gap",
        "door_hardware",
        "door_type",
        "door_material",
        "door_moisture",
    }
    return not (
        (
            "cabinet" in q
            and not q & {"partition", "load", "structure"}
            and offered & door_topics
            and "cabinet" not in record.subjects
        )
        or (
            q & door_topics
            and "cabinet" not in q
            and "cabinet" in offered
            and not q & {"load", "partition"}
        )
    )


def _scope_conflict(scope: str, question: str, body: str) -> bool:
    """원문/카드 내용 자체가 사용자의 공법 조건을 충족한 것으로 바뀌지 않게 한다."""
    return bool(
        not (_COMPARE.search(question) and _METAL.search(question) and _WOOD.search(question))
        and (
            (
                _METAL.search(question)
                and (scope in _WOOD_SCOPES or (_WOOD.search(body) and not _METAL.search(body)))
            )
            or (_WOOD.search(question) and _METAL.search(body) and not _WOOD.search(body))
        )
    )


@dataclass(frozen=True)
class RequirementScope:
    """검색용 재서술과 실제 사용자 적용 조건을 분리한 지역 정책 문맥."""

    sub: Subquestion
    plan: QuestionPlan
    restrictions: str
    negated_clauses: tuple[str, ...] = ()
    excluded_topics: frozenset[str] = frozenset()


def _clause_spans(text: str) -> list[tuple[int, int]]:
    """문장부호 경계, 소수점 제외. 쉼표로 연결된 조건은 같은 절에 남긴다."""
    spans = []
    start = 0
    for match in _CLAUSE_BREAK.finditer(text):
        spans.append((start, match.end()))
        start = match.end()
    if start < len(text):
        spans.append((start, len(text)))
    return spans


def _qualified(text: str) -> bool:
    return bool(_NEGATED_SCOPE.search(text) or _HYPOTHETICAL_SCOPE.search(text))


def _exclusion_parts(clause: str) -> tuple[str, str] | None:
    """완결된 'X 제외하고 Y 요청'에서만 별개 정상 요청의 범위를 분리."""
    links = list(_EXCLUSION_LINK.finditer(clause))
    if len(links) != 1:
        return None
    link = links[0]
    excluded = clause[: link.start()].strip()
    active = clause[link.end() :].strip(" \t,")
    before = set(_question_subjects(excluded)) - topics.CONTEXT_TOPICS
    after = set(_question_subjects(active)) - topics.CONTEXT_TOPICS
    if not before or not after or before & after or not topics.goals(active):
        return None
    if _qualified(excluded) or _CANCEL_ACTION.search(active):
        return None
    return excluded, active


def _scope_transition(current: str) -> int:
    for marker in _NEW_SCOPE.finditer(current):
        if _CANCEL_ACTION.search(current[: marker.start()]) and current[marker.end() :].strip():
            return marker.start()
    return 0


def _cancelled_spans(current: str, transition: int) -> list[tuple[int, int]]:
    """명시 취소 절만 제외한다. 앞쪽의 별도 공통 안전 조건은 보존."""
    clauses = _clause_spans(current[:transition]) if transition else []
    out = []
    for i, (left, right) in enumerate(clauses):
        clause = current[left:right]
        if not _CANCEL_ACTION.search(clause):
            continue
        out.append((left, right))
        if i and _REFERENTIAL_CANCEL.search(clause):
            out.append(clauses[i - 1])
    return out


def _anchor_context(current: str, quote: str) -> tuple[int, int] | None:
    """긍정 substring이 원문의 부정/취소/가정을 잘라내면 사용하지 않는다."""
    hits = list(re.finditer(re.escape(quote), current))
    # 동일 인용이 취소/활성 요청 등 여러 곳에 있으면 소유 위치가 불명확하다.
    if len(hits) != 1:
        return None
    start, end = hits[0].span()
    transition = _scope_transition(current)
    if start < transition:
        return None
    clauses = [(a + transition, b + transition) for a, b in _clause_spans(current[transition:])]
    for i, (left, right) in enumerate(clauses):
        if start >= right or end <= left:
            continue
        clause = current[left:right]
        if _qualified(clause):
            outside = current[left : max(left, start)] + current[min(right, end) : right]
            if outside.strip(" \t\r\n.!?？。;"):
                return None
        if _CANCEL_ACTION.search(clause) and _exclusion_parts(clause) is None:
            # 취소 자체는 원래 작업의 검색 요청으로 재해석하지 않는다.
            return None
        if i + 1 < len(clauses):
            a, b = clauses[i + 1]
            following = current[a:b]
            if _REFERENTIAL_CANCEL.search(following) and _CANCEL_ACTION.search(following):
                return None
    return start, end


def _negated_source_scope(scope: str, clauses: tuple[str, ...]) -> bool:
    """부정 문맥의 특정 현장/공법 이름을 원자료 허용 조건으로 사용하지 않는다."""
    if not clauses or scope not in (_LOCATION_SCOPES | _WOOD_SCOPES):
        return False
    rule = source_policy._manifest().scope_rules.get(scope)
    if rule and rule.required_question_regex:
        return any(rule.required_question_regex.search(clause) for clause in clauses)
    return scope in _WOOD_SCOPES and any(_WOOD.search(clause) for clause in clauses)


def requirement_scope(sub: Subquestion, plan: QuestionPlan) -> RequirementScope | None:
    """정확한 anchor만 긍정 적용 조건에 사용한다.

    다른 요구 anchor 밖에 남은 공통 조건은 보수적 제한에만 쓴다.
    """
    quote = getattr(sub, "request_quote", "")
    current = plan.requested_scope
    if not quote or not quote.strip() or not current or quote not in current:
        return None
    local_span = _anchor_context(current, quote)
    if local_span is None:
        return None

    # 다른 요구의 명시 조건을 현재 요구에 섞지 않는다. 어느 요구에도
    # 배정되지 않은 원문은 허용 근거가 아니라 누락된 제한 검사에만 사용한다.
    local_spans = [local_span]
    inactive = _cancelled_spans(current, _scope_transition(current))
    spans = [*local_spans, *inactive]
    assigned_risks = {risk for a, b in inactive for risk in risks(current[a:b])}
    for other in plan.subquestions:
        other_quote = getattr(other, "request_quote", "")
        if not other_quote or not other_quote.strip() or other_quote not in current:
            continue
        other_span = _anchor_context(current, other_quote)
        if other_span is None:
            continue
        other_spans = [other_span]
        # 전체 원문 fallback처럼 현재 anchor를 포함/중첩하는 요구는
        # 그 바깥의 공통 조건을 독립 요구로 가려서는 안 된다.
        if any(a < d and c < b for a, b in other_spans for c, d in local_spans):
            continue
        assigned_risks.update(risks(other_quote))
        spans.extend(other_spans)
    rest = list(current)
    for start, end in spans:
        rest[start:end] = " " * (end - start)
    restrictions = "".join(rest).strip()

    active_parts = []
    excluded_parts = []
    for a, b in _clause_spans(quote):
        clause = quote[a:b]
        split = _exclusion_parts(clause)
        if split is None:
            active_parts.append(clause)
        else:
            excluded, active = split
            excluded_parts.append(excluded)
            active_parts.append(active)
    active_quote = " ".join(active_parts) if excluded_parts else quote
    excluded_topics = frozenset(
        t
        for part in excluded_parts
        for t in _question_subjects(part)
        if t not in topics.CONTEXT_TOPICS
    )
    local_subjects = _question_subjects(active_quote)
    literal_topics = set(topics.topics(active_quote))
    subject = (
        sub.subject if sub.subject in literal_topics or sub.subject in local_subjects else "general"
    )
    local_risks = set(risks(quote)) | set(risks(restrictions))
    if source_policy._risky(restrictions, set(), ""):
        local_risks.add("unassigned_scope_risk")
    # 모델이나 기존 계획이 보존한 위험 중 anchor로 귀속할 수 없는 것은
    # 안전 제한을 해제하는 근거로 삼지 않는다.
    local_risks.update(set(plan.risk_flags) - assigned_risks)
    contextual_order_conditions = {
        condition
        for condition in plan.explicit_conditions
        if condition.startswith("함께 언급된 공종 문맥:")
        and set(topics.topics(condition)) & _EXPLICIT_ORDER_CONTEXTS
    }
    conditions = [
        x
        for x in plan.explicit_conditions
        if x
        and (
            x in active_quote
            or (
                sub.intent == "order"
                and len(plan.subquestions) == 1
                and x in contextual_order_conditions
            )
        )
    ]
    local_sub = Subquestion(
        id=sub.id,
        text=active_quote,
        subject=subject,
        intent=sub.intent,
        queries=[],
    )
    unknown = list(plan.unknown_conditions)
    if _HYPOTHETICAL_SCOPE.search(quote):
        unknown.append("원문 가정 조건의 실제 현장 적용 여부")
    local_plan = QuestionPlan(
        subjects=local_subjects or ["general"],
        operation=sub.intent,
        intents=[sub.intent],
        subquestions=[local_sub],
        explicit_conditions=conditions,
        unknown_conditions=list(dict.fromkeys(unknown)),
        risk_flags=sorted(local_risks),
        queries=[],
        requested_scope=active_quote,
        decision_impact=plan.decision_impact,
        fact_updates=[],
        topic_shift=plan.topic_shift,
    )
    negated_clauses = tuple(
        text[a:b]
        for text in (active_quote, restrictions)
        for a, b in _clause_spans(text)
        if _NEGATED_SCOPE.search(text[a:b])
    ) + tuple(excluded_parts)
    return RequirementScope(local_sub, local_plan, restrictions, negated_clauses, excluded_topics)


def support_for(
    record: Record,
    sub: Subquestion,
    plan: QuestionPlan,
    *,
    scope: RequirementScope | None = None,
) -> str | None:
    """직접 답변 사용 가능성과 검색 문맥을 구분한다.

    direct/conditional은 검색 단계의 인용 허용 후보일 뿐, 생성된 주장을
    의미적으로 입증했다는 판정이 아니다.
    """
    restrictions = ""
    negated_clauses: tuple[str, ...] = ()
    if getattr(plan, "requirement_mode", False):
        # 재서술은 검색 대상·관련성의 추가 제한일 뿐 출처 승격에 쓰지 않는다.
        if not _topic_fit(record, sub, plan):
            return None
        scope = scope or requirement_scope(sub, plan)
        if scope is None:
            return None
        if scope.excluded_topics & set(topics.topics(record.body)):
            return None
        restrictions = scope.restrictions
        negated_clauses = scope.negated_clauses
        sub, plan = scope.sub, scope.plan
    if not record.searchable or not _topic_fit(record, sub, plan):
        return None
    question = policy_question(sub, plan)
    subjects = subject_set(sub, plan) | set(topics.topics(question))
    goal = _policy_goal(sub, plan)
    risky = risk_for(sub, plan)
    _, excluded = bm25.policy_of(sub.text)
    if restrictions:
        _, extra_excluded = bm25.policy_of(restrictions)
        excluded = excluded | extra_excluded
        # 미배정 공통 공법 제한은 긍정 조건을 만들지 않고 충돌만 차단한다.
        if _scope_conflict("", restrictions, record.body):
            return None

    if record.original is not None:
        item = record.original
        policy = source_policy.entry(item)
        if item.doc.kind in excluded or not source_policy.candidate_allowed(
            item,
            question,
            subjects,
            goal,
        ):
            return None
        if policy and (
            _scope_conflict(policy.scope, question, record.body)
            or (restrictions and _scope_conflict(policy.scope, restrictions, record.body))
            or _negated_source_scope(policy.scope, negated_clauses)
        ):
            return None
        if risky and restrictions and source_policy._risky(restrictions, set(), ""):
            return "background"
        if record.evidence.source_type == "background" or not source_policy.evidence_allowed(
            item,
            question,
            subjects,
            goal,
        ):
            return "background"
        # 원문 자체가 시방/제조사 조건부 자료이며 현장 적용 확정 아님.
        return "conditional"

    # 카드 원문은 검토된 정확한 문장만 이용. 프로필에 없는 의도로 일반화 금지.
    if (
        not record.card_id
        or not record.citations
        or record.evidence.review_status not in {"author_checked", "ok"}
    ):
        return None
    requested = goal_set(sub)
    if requested and not requested & record.intents:
        return None
    conditional_scope = False
    if _scope_conflict("", question, record.body):
        return None
    for item in record.citations:
        p = source_policy.entry(item)
        known = source_policy._known(item)
        if known and (p is None or known.retrieval == "exclude"):
            return None
        if p and (
            _scope_conflict(p.scope, question, record.body)
            or (restrictions and _scope_conflict(p.scope, restrictions, record.body))
            or _negated_source_scope(p.scope, negated_clauses)
        ):
            return None
        # 질문의 조건을 먼저 평가하고, 카드 내용이 조건을 새로 만드는
        # 방식으로 특정 공법/장소를 직접 적용하지 않는다.
        if (
            p
            and p.scope not in _CARD_GENERAL_SCOPES
            and not source_policy._scope_matches(item, p.scope, question, subjects)
        ):
            rule = source_policy._manifest().scope_rules.get(p.scope)
            if (
                rule is None
                or p.scope in _LOCATION_SCOPES
                or (rule.required_topics_any and not subjects & rule.required_topics_any)
                or not source_policy._scope_matches(
                    item,
                    p.scope,
                    record.body,
                    set(topics.topics(record.body)),
                )
            ):
                return None
            conditional_scope = True
    # 위험한 현장 판단에서 경험담만 연결된 카드 문장은 직접 근거로 승격하지 않는다.
    high_risk = bool(
        plan.risk_flags or subjects & topics.RISK_TOPICS or requested & _HIGH_RISK_GOALS
    )
    if high_risk and all(item.doc.kind in _LOW_AUTHORITY for item in record.citations):
        return "background"
    if risky or plan.unknown_conditions or conditional_scope:
        return "conditional"
    if any(
        (p := source_policy.entry(item)) is not None
        and (p.scope not in _CARD_GENERAL_SCOPES or p.retrieval == "background_only")
        for item in record.citations
    ):
        return "conditional"
    return "direct"


def match_for(
    record: Record,
    support: str,
    subquestion_ids: list[str],
    score: float,
) -> EvidenceMatch:
    evidence = record.evidence.model_copy(deep=True)
    if support == "background":
        evidence.source_type = "background"
        evidence.original_excerpt = ""
        evidence.reviewed_claim = ""
        evidence.search_text = ""
    return EvidenceMatch(
        evidence=evidence,
        subquestion_ids=subquestion_ids,
        score=score,
        support=support,
    )


def eligible_claim_ids(kb: MokgongIndex, plan: QuestionPlan, subquestion_id: str) -> list[str]:
    """Oracle 선택용: 동일 정책을 통과한 검토 카드 주장 ID만 반환."""
    sub = next((s for s in plan.subquestions if s.id == subquestion_id), None)
    if sub is None:
        raise ValueError("알 수 없는 하위 질문")
    return [
        eid
        for eid, rec in kb.records.items()
        if rec.card_id
        and rec.evidence.source_type == "reviewed_claim"
        and support_for(rec, sub, plan) in {"direct", "conditional"}
    ]


def oracle_result(
    kb: MokgongIndex,
    plan: QuestionPlan,
    selections: Mapping[str, Iterable[str]],
    *,
    limit: int = 12,
) -> SearchResult:
    """외부 평가자가 명시적으로 고른 근거를 동일 정책으로 검증한다."""
    if not 1 <= limit <= 30:
        raise ValueError("근거 개수 범위")
    matches: dict[str, EvidenceMatch] = {}
    warnings = []
    for sub in plan.subquestions:
        for eid in selections.get(sub.id, ()):
            rec = kb.records.get(eid)
            support = support_for(rec, sub, plan) if rec is not None else None
            if (
                rec is None
                or not rec.card_id
                or rec.evidence.source_type != "reviewed_claim"
                or support not in {"direct", "conditional"}
            ):
                warnings.append("oracle_candidate_rejected")
                continue
            if eid in matches:
                m = matches[eid]
                if sub.id not in m.subquestion_ids:
                    m.subquestion_ids.append(sub.id)
                if support == "conditional":
                    m.support = "conditional"
            elif len(matches) < limit:
                matches[eid] = match_for(rec, support, [sub.id], 1.0)
    covered = {s for m in matches.values() for s in m.subquestion_ids}
    return SearchResult(
        matches=list(matches.values()),
        mode="oracle",
        unresolved_subquestions=[s.id for s in plan.subquestions if s.id not in covered],
        warnings=list(dict.fromkeys(warnings)),
    )
