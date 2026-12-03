"""R27 질문의 의미를 한 번 확정하고 기존 실행 계약으로 투영한다."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, replace
from typing import ClassVar

from .. import topics
from . import evidence as ev
from . import relation_requirements as relations
from . import requirements as req
from . import stateful_requirements as stateful
from . import understanding
from .evidence import _exclusion_parts
from .relation_requirements import R15Plan, RequirementAtom, build_r15_plan, validate_relation_graph
from .schemas import ConsultInput, QuestionPlan
from .state import family


class R27QuestionPlan(R15Plan):
    """기존 직렬화 계약을 유지하는 R27 전용 의미 투영."""

    question_frame_projection: ClassVar[bool] = True


_DEFINITION_REQUEST = re.compile(
    r"(?:어떤|무슨|무엇|뭐|뭘).{0,18}(?:역할|기능|뜻|의미|부분|부재|하는\s*일)|"
    r"(?:역할|기능|뜻|의미).{0,12}(?:뭐|무엇|어떤|무슨)"
)
_DEPENDENT_WORK = re.compile(
    r"(?:교체|설치|철거|보수|시공|변경|추가|수리|공사|작업|바꾸)"
    r"(?:고|하고|하려고|하려는데|하는데|한\s*뒤)\s*[,，]?$"
)
_BARE_TRADE_CONNECTOR = re.compile(r"^(?:목공|목수|내장\s*공)\s*(?:하고|과|와|이랑|랑)\s*[,，]?$")
_ORDER_QUESTION = re.compile(r"(?:순서(?:는|가|를)?|어떤\s*순서로|무슨\s*순서로)")
_WOOD_ELECTRIC_TEMPORAL_LEAD = re.compile(
    r"목공.{0,12}(?:공사|작업|시공).{0,8}(?:전에|이전에|먼저|뒤에|후에|이후)$"
)
_FINISH_WORK = re.compile(r"교체|설치|시공|붙이|붙여|부착|고정|달(?:기|아|면)")
_PRECHECK_REQUEST = re.compile(
    r"확인|점검|검사|준비|살펴|(?:해|하여|붙여)도\s*(?:되|괜찮|될)|"
    r"괜찮(?:을까요|습니까|나요|은가요)|(?:바로|즉시)\s*(?:교체|설치|시공|부착|붙여)"
)
_OTHER_METHOD = re.compile(
    r"(?P<work>방수|방습|누수\s*보수|전기|배선|콘센트)\s*(?:공사|시공|처리|수리|교체)?\s*(?:방법|공법|어떻게)"
)
_FINISH_SUBJECTS = frozenset({"baseboard", "molding", "minus", "no_molding"})
_SUBSTRATE_SURFACE = re.compile(
    r"벽지|벽면|벽체|벽(?=이|은|는|에|을|\s|$)|천[장정]|바닥|바탕|걸레\s*받이|굽도리|몰딩|석고\s*보드"
)
_ROOM_LOCATION = re.compile(
    r"거실|침실|안방|(?:작은|큰|아이|자녀|공부)\s*방|서재|게스트룸|욕실|화장실|"
    r"주방|부엌|현관|베란다|발코니|다용도실|드레스룸|세탁실|복도|다락|팬트리|"
    r"방\s*\d+|\d+\s*번\s*방"
)
_ELECTRICAL_OBSERVATION = re.compile(r"전기|배선|콘센트|스위치|전등|조명|차단기|멀티탭|감전")
_RESOLVED_WETNESS = re.compile(
    r"말랐|말라\s*(?:있|버렸)|건조\s*(?:됐|되었|완료|했|한\s*상태)|(?:물기|습기|젖음|누수|결로|곰팡이).{0,12}(?:없|사라졌|해결됐|해결되었|멈췄)|(?:^|\s)안\s*젖|젖지\s*않"
)
_CURRENT_CORRECTION = re.compile(r"지금|이제|현재|방금")
_CAUSE_RESOLVED = re.compile(
    r"(?:원인|누수|결로).{0,20}(?:찾|확인|해결|보수|수리|차단)|"
    r"(?:누수|결로).{0,20}(?:보수|수리|해결|차단)"
)


def _surface_labels(text):
    return tuple(dict.fromkeys(match.group() for match in _SUBSTRATE_SURFACE.finditer(text)))


def _room_labels(text):
    return tuple(
        dict.fromkeys(match.group().replace(" ", "") for match in _ROOM_LOCATION.finditer(text))
    )


def _resolved_substrate_observation_indexes(clauses):
    """Only a correction for the same room and surface supersedes earlier wetness."""
    latest_active = {}
    superseded = set()
    for index, clause in enumerate(clauses):
        resolved = list(_RESOLVED_WETNESS.finditer(clause))
        labels = _surface_labels(clause)
        rooms = _room_labels(clause)
        if (
            resolved
            and not _ELECTRICAL_OBSERVATION.search(clause)
            and not stateful._MOISTURE.search(clause[resolved[-1].end() :])
        ):
            if len(labels) == 1 and len(rooms) == 1:
                if stateful._MOISTURE.search(clause[: resolved[-1].start()]):
                    superseded.add(index)
                identity = (rooms[0], labels[0])
                previous = latest_active.pop(identity, ())
                superseded.update(previous)
                continue
            if (
                len(labels) == 1
                and not rooms
                and stateful._MOISTURE.search(clause[: resolved[-1].start()])
            ):
                # One clause can describe its own wet-to-dry correction even
                # when the room is unnamed. Separate clauses need a room match.
                superseded.add(index)
                continue
            if not labels and not rooms and _CURRENT_CORRECTION.search(clause):
                # A location-free follow-up can correct one location-free
                # observation. It cannot choose among rooms or clear a named room.
                if len(latest_active) == 1:
                    identity, previous = next(iter(latest_active.items()))
                    if identity[0] is None:
                        latest_active.pop(identity, None)
                        superseded.update(previous)
                continue
        if (
            len(labels) == 1
            and len(rooms) <= 1
            and stateful._MOISTURE.search(clause)
            and not ev._qualified(clause)
            and not _ELECTRICAL_OBSERVATION.search(clause)
            and not re.search(r"젖(?:으)?면|물기(?:가)?\s*있으면|습기(?:가)?\s*차면", clause)
        ):
            identity = (rooms[0] if rooms else None, labels[0])
            latest_active.setdefault(identity, []).append(index)
    return frozenset(superseded)


def active_substrate_observations(texts):
    """실제 표면의 미해결 젖음만 선택한다. 정정/건조를 긍정 관찰로 쓰지 않는다."""
    clauses = [c for t in texts for c in stateful._clauses(t)]
    superseded = _resolved_substrate_observation_indexes(clauses)
    return tuple(
        dict.fromkeys(
            c
            for index, c in enumerate(clauses)
            if index not in superseded
            and _SUBSTRATE_SURFACE.search(c)
            and stateful._MOISTURE.search(c)
            and not ev._qualified(c)
            and not _ELECTRICAL_OBSERVATION.search(c)
            and not re.search(r"젖(?:으)?면|물기(?:가)?\s*있으면|습기(?:가)?\s*차면", c)
        )
    )


def _contextual_wood_electric_order_root(part, context_conditions=()):
    clauses = [part[a:b].strip() for a, b in req._clause_spans(part) if part[a:b].strip()]
    return bool(
        len(clauses) == 2
        and _WOOD_ELECTRIC_TEMPORAL_LEAD.search(clauses[0])
        and any(
            condition.startswith("함께 언급된 공종 문맥:")
            and "electrical" in topics.topics(condition)
            for condition in context_conditions
        )
    )


def _dependent_order_root(part, context_conditions=()):
    """연결어 뒤 순서 문의는 두 개의 독립 요청이 아니다."""
    clauses = [part[a:b].strip() for a, b in req._clause_spans(part) if part[a:b].strip()]
    if len(clauses) < 2:
        return False
    lead, tail_clauses = clauses[0], clauses[1:]
    order_clauses = [clause for clause in tail_clauses if _ORDER_QUESTION.search(clause)]
    if len(order_clauses) != 1 or any(
        stateful._REQUEST.search(clause) for clause in tail_clauses if clause not in order_clauses
    ):
        return False
    tail = " ".join(tail_clauses)
    labels = relations._clause_topic_labels(lead)
    dependent_work = (
        _DEPENDENT_WORK.search(lead) and sum(len(values) for values in labels.values()) == 1
    )
    bare_trade = _BARE_TRADE_CONNECTOR.fullmatch(lead)
    contextual_electric = _contextual_wood_electric_order_root(part, context_conditions)
    return bool(
        (dependent_work or bare_trade or contextual_electric)
        and not stateful._REQUEST.search(lead)
        and stateful._REQUEST.search(tail)
        and not (set(topics.topics(tail)) - topics.CONTEXT_TOPICS)
    )


def substrate_precheck_query(plan, sub, scope):
    """젖음 관찰이 있는 마감재 작업의 일반 바탕 확인만 검색한다.

    관찰은 원인이나 현장 적용 확정의 증거가 아니며 요청 소유자를 바꾸지 않는다.
    """
    if (
        not getattr(plan, "question_frame_projection", False)
        or scope is None
        or len(plan.subquestions) != 1
        or "moisture" not in scope.plan.risk_flags
        or sub.intent not in {"prep", "method"}
        or not (ev.subject_set(scope.sub, scope.plan) & _FINISH_SUBJECTS)
        or not _FINISH_WORK.search(scope.sub.text)
        or not _PRECHECK_REQUEST.search(scope.sub.text)
        or _OTHER_METHOD.search(scope.sub.text)
        or scope.negated_clauses
        or scope.excluded_topics
    ):
        return ""
    if not active_substrate_observations([scope.sub.text, *plan.explicit_conditions]):
        return ""
    return "마감재 부착 전 바탕면 상태 방수 방습 건조 확인"


def _reviewed_substrate_check(record):
    return not (
        record.original is not None
        or not record.card_id
        or record.evidence.source_type != "reviewed_claim"
        or not record.citations
        or "prep" not in record.intents
        or "substrate" not in record.subjects
        or not re.search(r"마감재|마감.{0,16}바탕|바탕.{0,16}마감", record.body)
        or not re.search(r"확인|점검|검사", record.body)
        or any(
            (p := ev.source_policy.entry(item)) is None or p.scope != "verified_substrate"
            for item in record.citations
        )
    )


def _substrate_card_support(record, sub, plan, scope):
    query = substrate_precheck_query(plan, sub, scope)
    # 검토 카드의 일반 바탕공사 근거에 한한다. 다른 출처의 적용 범위나
    # 위험 문맥의 원문 발췌 제한은 변경하지 않는다.
    if not query or not _reviewed_substrate_check(record):
        return None
    # 소유자 원문은 그대로 두고 바탕 확인이라는 작업의 전제만 정책에
    # 전달한다. 기존 카드 심사 및 후속 원본/출처/독립 검증은 그대로 적용한다.
    local = scope.sub.model_copy(update={"text": scope.sub.text + " " + query})
    scoped = replace(scope, sub=local, plan=scope.plan.model_copy(update={"subquestions": [local]}))
    projected = sub.model_copy(update={"text": sub.text + " " + query})
    allowed = ev.support_for(record, projected, plan, scope=scoped)
    return "conditional" if allowed in {"direct", "conditional"} else None


@dataclass(frozen=True, slots=True)
class QuestionFrame:
    """이미 검증한 계획과 지시를 바꾸지 못하는 직렬화 스냅샷으로 보관."""

    plan_snapshot: str
    deferred_snapshots: tuple[str, ...]
    directives_snapshot: tuple[str, ...]
    analysis_fallback: bool
    analysis_rejected_count: int

    def __post_init__(self):
        sequences = (self.deferred_snapshots, self.directives_snapshot)
        if not isinstance(self.plan_snapshot, str) or any(
            not isinstance(items, tuple) or any(not isinstance(item, str) for item in items)
            for items in sequences
        ):
            raise ValueError("question_frame_snapshot_invalid")
        _validated_frame_plan(self)


def _validated_frame_plan(frame: QuestionFrame) -> R27QuestionPlan:
    """직렬화 스냅샷과 소유자·원문 범위·관계 그래프를 다시 검증."""
    plan = R27QuestionPlan.model_validate_json(frame.plan_snapshot, strict=True)
    deferred = tuple(
        req.RequirementSubquestion.model_validate_json(item, strict=True)
        for item in frame.deferred_snapshots
    )
    for item in frame.directives_snapshot:
        stateful.StateDirective.model_validate_json(item, strict=True)

    intents = tuple(_unique(sub.intent for sub in plan.subquestions))
    owners = {sub.id: sub for sub in plan.subquestions}
    all_requirements = (*plan.subquestions, *deferred)
    if (
        tuple(plan.intents) != intents
        or (intents and plan.operation != intents[0])
        or not {sub.subject for sub in plan.subquestions} <= set(plan.subjects)
        or len(owners) != len(plan.subquestions)
        or len(plan.subquestions) > req.MAX_REQUIREMENTS
        or len({sub.id for sub in all_requirements}) != len(all_requirements)
        or len({(sub.request_quote, sub.subject, sub.intent) for sub in all_requirements})
        != len(all_requirements)
        or any(sub.queries for sub in deferred)
        or any(
            sub.text != sub.request_quote
            or frame_anchor_context(plan.requested_scope, sub.request_quote) is None
            for sub in all_requirements
        )
        or tuple(plan.queries)
        != tuple(_unique(q for sub in plan.subquestions for q in sub.queries)[:24])
        or frame.analysis_fallback != plan.analysis_fallback
        or frame.analysis_rejected_count != plan.analysis_rejected_count
    ):
        raise ValueError("question_frame_projection_inconsistent")

    for atom in plan.atoms:
        owner = owners.get(atom.subquestion_id)
        owner_span = (
            frame_anchor_context(plan.requested_scope, owner.request_quote) if owner else None
        )
        relative = owner.request_quote.find(atom.request_quote) if owner else -1
        if owner_span is None or relative < 0:
            raise ValueError("question_frame_projection_inconsistent")
        start = owner_span[0] + relative
        end = start + len(atom.request_quote)
        if not (
            owner_span[0] <= start < end <= owner_span[1]
            and plan.requested_scope[start:end] == atom.request_quote
        ):
            raise ValueError("question_frame_projection_inconsistent")
    if not validate_relation_graph(plan):
        raise ValueError("question_frame_projection_invalid")
    return plan


def _unique(values):
    return list(dict.fromkeys(values))


def _span(text: str, quote: str) -> tuple[int, int]:
    start = text.index(quote)
    return start, start + len(quote)


def frame_anchor_context(current: str, quote: str) -> tuple[int, int] | None:
    """원문과 상태 범위가 모두 확인하는 유일한 활성 인용."""
    parts, cancelled = stateful._split_scope(current)
    if not quote or current.count(quote) != 1 or any(quote in c for c in cancelled):
        return None
    owners = [part for part in parts if quote in part]
    if len(owners) != 1:
        return None
    direct = ev._anchor_context(current, quote)
    if direct is not None:
        return direct
    if not cancelled or ev._anchor_context(owners[0], quote) is None:
        return None
    return _span(current, quote)


def _canonical_active_anchor(current: str, quote: str) -> str:
    """Share one literal owner with the unchanged legacy execution contract.

    A verified replacement clause can start with the discourse prefix
    '그 대신', whereas the legacy transition starts at '대신'.  Only the
    non-semantic prefix may be omitted; preserve the complete user utterance,
    all active/cancelled spans, and policy conditions in the frame.
    """
    if ev._anchor_context(current, quote) is not None:
        return quote
    active = frame_anchor_context(current, quote)
    if active is None:
        return quote
    boundary = ev._scope_transition(current)
    start, end = active
    if not start < boundary < end:
        return quote
    if not re.fullmatch(r"그\s+", current[start:boundary]):
        return quote
    literal = current[boundary:end]
    if ev._anchor_context(current, literal) == (boundary, end) and frame_anchor_context(
        current, literal
    ) == (boundary, end):
        return literal
    return quote


def _active_scope_view(plan):
    """원문은 보존하고 취소된 구간만 기존 scope 검증기의 임시 뷰에서 가린다."""
    current = plan.requested_scope
    _, cancelled = stateful._split_scope(current)
    chars = list(current)
    for part in cancelled:
        if current.count(part) == 1:
            start, end = _span(current, part)
            chars[start:end] = " " * (end - start)
    return plan.model_copy(update={"requested_scope": "".join(chars)}, deep=True)


def requirement_scope(sub, plan):
    """R27 의미 projection에 한해 검증된 취소 경계와 주제를 전달한다."""
    if not getattr(plan, "question_frame_projection", False):
        return ev.requirement_scope(sub, plan)
    quote = getattr(sub, "request_quote", "")
    if frame_anchor_context(plan.requested_scope, quote) is None:
        return None
    scope = ev.requirement_scope(sub, plan)
    if scope is None:
        scope = ev.requirement_scope(sub, _active_scope_view(plan))
    if scope is None:
        return None
    local = scope.sub.model_copy(update={"subject": sub.subject})
    local_plan = scope.plan.model_copy(
        update={
            "subquestions": [local],
            "operation": sub.intent,
            "intents": [sub.intent],
        }
    )
    return replace(scope, sub=local, plan=local_plan)


def support_for(record, sub, plan, scope):
    """고정된 정책/색인 파일의 기존 심사를 보존하며 요청 목적을 전달."""
    if not getattr(plan, "question_frame_projection", False):
        return ev.support_for(record, sub, plan, scope=scope)
    if not record.searchable or scope is None:
        return None
    if scope.excluded_topics & set(topics.topics(record.body)):
        return None
    # 다른 공종의 명시 공법 문의에서 마감재 이름만 겹치는 일반 카드가
    # 답변 근거로 재진입하지 않게 한다. 해당 작업 자체의 원문 근거를
    # 요구하며 이후 기존 출처 심사는 그대로 유지한다.
    other = _OTHER_METHOD.search(scope.sub.text)
    if (
        other
        and sub.intent in {"prep", "method"}
        and ev.subject_set(scope.sub, scope.plan) & _FINISH_SUBJECTS
    ):
        work = re.escape(other.group("work"))
        if not re.search(work + r"\s*(?:공사|시공|처리|수리|교체|설치|방법|공법)", record.body):
            return None
    substrate = _substrate_card_support(record, sub, plan, scope)
    if substrate:
        return substrate
    if not ev._topic_fit(record, sub, plan):
        return None
    if record.original is None:
        # 기존 카드 심사에 더해 실제 요청 목적과의 교집합을 필수로 둔다.
        if sub.intent not in record.intents:
            return None
        return ev.support_for(record, sub, plan, scope=scope)

    # 원문 후보의 기존 출처 정책을 그대로 호출한다. 정책 호출에 공급하는
    # 목적만 프레임의 의도로 정하며, 위험 통제는 기존 원문 검사를 유지한다.
    local, local_plan = scope.sub, scope.plan
    if not ev._topic_fit(record, local, local_plan):
        return None
    question = ev.policy_question(local, local_plan)
    subjects = ev.subject_set(local, local_plan) | set(topics.topics(question))
    risky = ev.risk_for(local, local_plan)
    goal = "safety" if local_plan.risk_flags or subjects & topics.RISK_TOPICS else sub.intent
    _, excluded = ev.bm25.policy_of(local.text)
    restrictions = scope.restrictions
    if restrictions:
        _, extra = ev.bm25.policy_of(restrictions)
        excluded |= extra
        if ev._scope_conflict("", restrictions, record.body):
            return None
    item = record.original
    policy = ev.source_policy.entry(item)
    if item.doc.kind in excluded or not ev.source_policy.candidate_allowed(
        item,
        question,
        subjects,
        goal,
    ):
        return None
    if policy and (
        ev._scope_conflict(policy.scope, question, record.body)
        or (restrictions and ev._scope_conflict(policy.scope, restrictions, record.body))
        or ev._negated_source_scope(policy.scope, scope.negated_clauses)
    ):
        return None
    if risky and restrictions and ev.source_policy._risky(restrictions, set(), ""):
        return "background"
    if record.evidence.source_type == "background" or not ev.source_policy.evidence_allowed(
        item,
        question,
        subjects,
        goal,
    ):
        return "background"
    return "conditional"


def _positive_text(quote: str) -> str:
    parts = []
    for start, end in req._clause_spans(quote):
        clause = quote[start:end]
        split = _exclusion_parts(clause)
        parts.append(split[1] if split else clause)
    return " ".join(parts)


def action_text(quote: str) -> str:
    """명시 문의 절을 배경 진술과 구분하되 원문 적용 조건은 변경하지 않는다."""
    positive = _positive_text(quote)
    clauses = relations._request_clauses(positive)
    return " ".join(clauses) if clauses else positive


def _intent_cues(quote: str) -> set[str]:
    action = action_text(quote)
    result = set(topics.goals(action))
    if _DEFINITION_REQUEST.search(action):
        result.add("meaning")
    if relations._COMPARE.search(action):
        result.add("choose")
    return result


def _cancelled_labels(scope) -> set[str]:
    # 취소된 대상의 표면형만 제거한다. 동일 계열의 다른 활성 대상은 유지.
    active = " ".join(scope.parts)
    return {
        m.group().strip()
        for part in scope.cancelled
        for topic in topics.TOPICS
        if topic.name not in topics.CONTEXT_TOPICS
        for m in topic.pattern.finditer(part)
        if m.group().strip() and m.group().strip() not in active
    }


def _query_allowed(query: str, scope, question: str) -> bool:
    return (
        req._preserves_restrictions(query, question)
        and not any(c in query for c in scope.cancelled)
        and not any(label in query for label in _cancelled_labels(scope))
    )


def _grounded_subjects(quote, baseline, history, scope):
    positive = _positive_text(quote)
    action = action_text(quote)
    literal = set(topics.topics(action)) | set(understanding._question_subjects(action))
    if not (literal - topics.CONTEXT_TOPICS):
        literal = set(topics.topics(positive)) | set(understanding._question_subjects(positive))
    allowed = literal | {family(s) for s in literal}
    if not (literal - topics.CONTEXT_TOPICS):
        # 열린 후속 질문에는 검증된 사용자 이력만 연결한다.
        for text in history:
            found = set(topics.topics(text)) | set(understanding._question_subjects(text))
            allowed.update(found | {family(s) for s in found})
        allowed.update(scope.subjects)
    if positive.strip() == quote.strip() and not (literal - topics.CONTEXT_TOPICS):
        # 결정적 특수 감지(부착 하중 등) 역시 현재 원문에 근거한다.
        allowed.update(s.subject for s in baseline)
    if scope.moisture and (
        stateful._MOISTURE.search(action) or not (literal - topics.CONTEXT_TOPICS)
    ):
        allowed.add("condensation")
    return allowed or {"general"}


def _validated_candidate(item, root, baseline, request, scope, history):
    quote = item.request_quote
    text = item.text.strip()
    active_part = next((part for part in scope.parts if quote in part), "")
    if (
        not req._literal_anchor(quote, request.question)
        or not req._restricted_anchor(quote, active_part)
        or frame_anchor_context(request.question, quote) is None
        or quote not in root
        or not active_part
        or any(quote in part for part in scope.cancelled)
        or (quote != root and not stateful._REQUEST.search(quote))
        or item.subject not in req._ALLOWED_SUBJECTS
        or item.intent not in req._ALLOWED_INTENTS
        or not req._safe_generated(text, 600)
        or not req._preserves_restrictions(text, request.question)
    ):
        return False
    allowed = _grounded_subjects(root, baseline, history, scope)
    if item.subject not in allowed:
        return False
    # 원문 그대로인 복합 발화는 사실/조건을 버리지 않는다. 재서술은
    # 기존 요청문, 수치, 재료, 제한 검증을 모두 통과해야 한다.
    if text != quote and not (
        req._request_text(text, quote)
        and req._related(text, quote, {family(s) for s in allowed})
        and req._specific_families(text) <= {family(s) for s in allowed}
    ):
        return False
    # 정책 목적은 단순 분석 라벨로 새로 만들어 낼 수 없다.
    cues = _intent_cues(root)
    policy_goals = cues & req._POLICY_INTENTS
    if item.intent in req._POLICY_INTENTS and item.intent not in policy_goals:
        return False
    if item.intent == "choose" and "choose" not in cues:
        return False
    if _dependent_order_root(root) and item.intent != "order":
        return False
    if (
        "meaning" in cues
        and _DEFINITION_REQUEST.search(action_text(root))
        and (item.intent not in cues)
    ):
        return False
    return not (text != quote and (set(topics.goals(text)) & req._POLICY_INTENTS) - policy_goals)


def _candidate_queries(item, root, baseline, request, scope, history):
    allowed = {family(s) for s in _grounded_subjects(root, baseline, history, scope)}
    policies = _intent_cues(root) & req._POLICY_INTENTS
    candidates = req._query_list(
        root,
        [*item.queries, item.text],
        root,
        allowed,
        policies,
        request.question,
    )
    # 검색 확장은 의미와 별개다. 취소된 범위를 되살리는 질의는 사용하지 않는다.
    return [
        q
        for q in candidates
        if _query_allowed(q, scope, request.question)
        and (q == root or req._specific_families(q) <= allowed)
    ][: req._MAX_QUERIES]


def _fallback_groups(request, scoped, base, scope):
    groups = defaultdict(list)
    bases = []
    for part in scope.parts:
        current = scoped.model_copy(update={"question": part})
        part_base = base if part == scoped.question else understanding.deterministic_plan(current)
        part_base = stateful._diagnostic_base(request, current, part_base, scope)
        bases.append((current, part_base))
        requirements = req._base_requirements(current, part_base)
        if _dependent_order_root(part):
            # 연결된 대상/작업 조각을 별도 공법 요청으로 만들지 않는다.
            subjects = {family(s.subject) for s in requirements if s.subject != "general"}
            ordered = [s for s in requirements if s.intent == "order"]
            if len(subjects) <= 1 and len(ordered) == 1:
                chosen = ordered[0]
                requirements = [
                    chosen.model_copy(
                        update={
                            "request_quote": part,
                            "text": part,
                            "subject": next(iter(subjects), chosen.subject),
                            "queries": [part, *chosen.queries],
                        }
                    )
                ]
        for sub in requirements:
            quote = sub.request_quote
            if request.question.count(quote) != 1 and request.question.count(part) == 1:
                # 같은 요청을 반복한 경우 위치가 모호한 짧은 인용 대신
                # 유일한 활성 구간 전체를 검토할 수 있도록 보존한다.
                quote = part
                sub = sub.model_copy(update={"request_quote": quote, "text": quote})
            if (
                not req._literal_anchor(quote, request.question)
                or frame_anchor_context(request.question, quote) is None
                or any(quote in c for c in scope.cancelled)
            ):
                continue
            if not any(
                (old.subject, old.intent) == (sub.subject, sub.intent) for old in groups[quote]
            ):
                groups[quote].append(sub)
    return groups, bases


_NEUTRAL_COMPARISON_JOIN = r"\s*(?:과|와|이랑|랑|및|하고|·|ㆍ|,|/|vs\.?)\s*"
_NEUTRAL_COMPARISON_TAIL = (
    r"(?:은|는|의|이|가|을|를)?\s*(?:"
    r"(?:어떤|무슨)\s*차이(?:가|는)?\s*(?:있나요|있습니까|있어요|있죠)|"
    r"차이(?:점)?(?:가|는|은)?\s*(?:무엇인가요|뭔가요|뭐예요|뭐죠|무엇입니까)|"
    r"차이(?:점)?(?:을|를)?\s*(?:알려|설명해)\s*(?:주세요|줘)|"
    r"비교해\s*(?:주세요|줘))\s*[?？.!。]?"
)


def _neutral_comparison_root(plan):
    """조건 없는 단일 일반 용어 비교의 원문과 소유자를 보존한다."""
    if (
        not isinstance(plan, R27QuestionPlan)
        or len(plan.subquestions) != 1
        or plan.risk_flags
        or plan.explicit_conditions
        or plan.unknown_conditions
        or plan.fact_updates
        or plan.decision_impact != "general"
    ):
        return None
    sub = plan.subquestions[0]
    quote = sub.request_quote
    if (
        sub.intent != "meaning"
        or quote != plan.requested_scope
        or quote != sub.text
        or req._RESTRICTION.search(quote)
        or req._UNCERTAIN_CONDITION.search(quote)
        or not validate_relation_graph(plan)
    ):
        return None
    root = next(a for a in plan.atoms if a.kind == "request")
    if root.request_quote != quote or any(a.context_status != "none" for a in plan.atoms):
        return None
    return root


def _neutral_comparison_atoms(plan):
    """원문 전체가 두 대안의 일반 차이만 묻는 경우의 정확한 관계."""
    root = _neutral_comparison_root(plan)
    if root is None:
        return None
    quote = root.request_quote
    alternatives = [a for a in plan.atoms if a.role == "comparison_alternative"]
    if (
        root.relation != "compares"
        or len(alternatives) != 2
        or any(
            a.kind != "facet"
            or a.relation != "alternative_of"
            or a.id not in root.related_atom_ids
            or root.id not in a.related_atom_ids
            or not a.request_quote
            or quote.count(a.request_quote) != 1
            for a in alternatives
        )
    ):
        return None
    first, second = sorted(alternatives, key=lambda a: quote.index(a.request_quote))
    if not re.fullmatch(
        re.escape(first.request_quote)
        + _NEUTRAL_COMPARISON_JOIN
        + re.escape(second.request_quote)
        + _NEUTRAL_COMPARISON_TAIL,
        quote,
        flags=re.IGNORECASE,
    ):
        return None
    return root, (first, second)


def _canonicalize_cross_family_comparison(plan):
    """서로 다른 계열의 명시된 두 용어도 같은 단일 비교 관계로 정리한다."""
    root = _neutral_comparison_root(plan)
    if root is None or root.relation != "root":
        return plan
    quote = root.request_quote
    facets = [a for a in plan.atoms if a.kind == "facet"]
    if (
        len(facets) != 3
        or set(root.related_atom_ids) != {a.id for a in facets}
        or any(a.role != "facet" or a.related_atom_ids != [root.id] for a in facets)
    ):
        return plan
    full = [a for a in facets if a.relation == "requires" and a.request_quote == quote]
    pieces = [a for a in facets if a.relation == "part_of"]
    if (
        len(full) != 1
        or len(pieces) != 2
        or any(not a.request_quote or quote.count(a.request_quote) != 1 for a in pieces)
    ):
        return plan
    first, second = sorted(pieces, key=lambda a: quote.index(a.request_quote))
    if not quote.startswith(first.request_quote):
        return plan
    # 원문 뒷부분에 있는 실제 용어와 문법상 질문 꼬리만 분리한다.
    # 각 표기가 기존 주제의 정확한 별칭인 경우에만 관계를 확정한다.
    match = re.fullmatch(
        r"(?P<label>.+?)" + _NEUTRAL_COMPARISON_TAIL,
        second.request_quote,
        flags=re.IGNORECASE,
    )
    if match is None:
        return plan
    left, right = first.request_quote, match.group("label")

    def families(label):
        return {
            family(t.name)
            for t in topics.TOPICS
            if t.name not in topics.CONTEXT_TOPICS | topics.RISK_TOPICS
            and t.pattern.fullmatch(label)
        }

    left_families, right_families = families(left), families(right)
    if (
        not left_families
        or not right_families
        or left_families & right_families
        or quote.count(left) != 1
        or quote.count(right) != 1
        or not re.fullmatch(
            re.escape(left)
            + _NEUTRAL_COMPARISON_JOIN
            + re.escape(right)
            + _NEUTRAL_COMPARISON_TAIL,
            quote,
            flags=re.IGNORECASE,
        )
    ):
        return plan
    atoms = [
        root.model_copy(
            update={
                "relation": "compares",
                "related_atom_ids": [first.id, second.id],
            },
            deep=True,
        ),
        first.model_copy(
            update={
                "role": "comparison_alternative",
                "relation": "alternative_of",
                "related_atom_ids": [root.id, second.id],
            },
            deep=True,
        ),
        second.model_copy(
            update={
                "request_quote": right,
                "role": "comparison_alternative",
                "relation": "alternative_of",
                "related_atom_ids": [root.id, first.id],
            },
            deep=True,
        ),
    ]
    result = plan.model_copy(update={"atoms": atoms}, deep=True)
    return result if neutral_comparison_alternatives(result) else plan


def neutral_comparison_alternatives(plan):
    """정규화된 R27 비교의 독립 검토 항목. 미확정 관계는 사용하지 않는다."""
    parsed = _neutral_comparison_atoms(plan)
    if parsed is None:
        return ()
    root, alternatives = parsed
    if {a.id for a in plan.atoms} != {root.id, *(a.id for a in alternatives)}:
        return ()
    return alternatives


def _canonicalize_neutral_comparison(plan):
    parsed = _neutral_comparison_atoms(plan)
    if parsed is None:
        return _canonicalize_cross_family_comparison(plan)
    root, alternatives = parsed
    retained = {root.id, *(a.id for a in alternatives)}
    quote = root.request_quote
    # 단일 문의 절 전체와 마지막 대안 뒤의 문법상 질문 꼬리만
    # 중복이다. 별도 조건·관점·역할이나 다른 요청은 제거하지 않는다.
    tail = quote[quote.index(alternatives[-1].request_quote) :].strip(" \t\r\n.!?？。;")
    extra = [a for a in plan.atoms if a.id not in retained]
    if any(
        a.kind != "facet"
        or a.role != "facet"
        or not (
            (a.relation == "requires" and a.request_quote == quote)
            or (a.relation == "part_of" and a.request_quote == tail)
        )
        for a in extra
    ):
        return plan
    atoms = [
        a.model_copy(
            update={
                "related_atom_ids": [ref for ref in a.related_atom_ids if ref in retained],
            },
            deep=True,
        )
        for a in plan.atoms
        if a.id in retained
    ]
    result = plan.model_copy(update={"atoms": atoms}, deep=True)
    if not validate_relation_graph(result):
        raise ValueError("question_frame_invalid_comparison_graph")
    return result


def _literal_relations(request, plan):
    # 기존의 원문 관계 추출기는 의미/주제 분류 없이 facet과 검색어만
    # 보강한다. 이 함수는 불변 프레임 발행 전 한 번만 실행한다.
    # 레거시 관계 추출기는 변경하지 않는다. 같은 절의 취소 경계가
    # 존재할 때만 임시 활성 뷰를 사용하며 발행 시 원문을 복원한다.
    active_view = _active_scope_view(plan)
    initial = build_r15_plan(request, active_view)
    initial = R27QuestionPlan.model_validate(initial.model_dump(), strict=True)
    result = relations._attach_relation_atoms(request, initial)
    before = [(s.id, s.text, s.subject, s.intent, s.request_quote) for s in initial.subquestions]
    after = [(s.id, s.text, s.subject, s.intent, s.request_quote) for s in result.subquestions]
    if before != after:
        raise ValueError("question_frame_relation_changed_semantics")
    if not validate_relation_graph(result):
        # 관계가 잘못되면 검증되지 않은 그래프를 발행하지 않는다.
        raise ValueError("question_frame_invalid_relation_graph")
    owners = {a.subquestion_id for a in result.atoms if a.kind == "facet"}
    atoms = []
    for atom in result.atoms:
        if atom.kind != "request" or atom.subquestion_id in owners:
            atoms.append(atom)
            continue
        facet_id = f"{atom.subquestion_id}.a2"
        atoms.append(atom.model_copy(update={"related_atom_ids": [facet_id]}, deep=True))
        atoms.append(
            RequirementAtom(
                id=facet_id,
                subquestion_id=atom.subquestion_id,
                kind="facet",
                request_quote=atom.request_quote,
                role="facet",
                relation="part_of",
                related_atom_ids=[atom.id],
            )
        )
    result = result.model_copy(
        update={
            "atoms": atoms,
            "requested_scope": plan.requested_scope,
        },
        deep=True,
    )
    # 순서 문의의 유일한 facet에 실제 작업 대상까지 남긴다.
    dependent = {
        s.id: s.request_quote
        for s in result.subquestions
        if s.intent == "order"
        and _dependent_order_root(s.request_quote)
        and sum(a.kind == "facet" and a.subquestion_id == s.id for a in atoms) == 1
    }
    result = result.model_copy(
        update={
            "atoms": [
                a.model_copy(update={"request_quote": dependent[a.subquestion_id]})
                if a.kind == "facet" and a.subquestion_id in dependent
                else a
                for a in result.atoms
            ]
        },
        deep=True,
    )
    if not validate_relation_graph(result):
        raise ValueError("question_frame_invalid_facet_graph")
    return _canonicalize_neutral_comparison(result)


def build_question_frame(
    request: ConsultInput,
    scoped: ConsultInput,
    base: QuestionPlan,
    analysis: stateful.R14Analysis | None,
) -> QuestionFrame:
    """검증된 원문 단위와 분석 후보로 의미를 확정한다."""
    scope = stateful._scope(request)
    checked = stateful._validated(analysis)
    history = tuple(m.text for m in scope.history if m.role == "user")
    groups, bases = _fallback_groups(request, scoped, base, scope)
    candidates = defaultdict(list)
    if checked is not None:
        for index, item in enumerate(checked.subquestions[: req._MAX_DRAFT_ITEMS]):
            owners = [root for root in groups if item.request_quote in root]
            if len(owners) != 1:
                continue
            root = owners[0]
            if _validated_candidate(item, root, groups[root], request, scope, history):
                candidates[root].append((index, item))

    accepted = set()
    chosen = []
    fallback_used = not groups
    for group_index, (root, baseline) in enumerate(groups.items()):
        # 독립 원문을 먼저 확보하고 분석의 의미를 해당 원문에 한 번만
        # 귀속한다. 결정적 intent/subject는 승인된 후보를 덮지 않는다.
        available = req.MAX_REQUIREMENTS - len(chosen) - (len(groups) - group_index - 1)
        selected = []
        seen = set()
        for index, item in candidates[root]:
            key = (item.subject, item.intent)
            if key in seen:
                continue
            # 하나의 좁은 후보를 여러 독립 질문의 대표로 쓰지 않는다.
            clauses = relations._request_clauses(root)
            if len(clauses) > 1 and any(c not in item.request_quote for c in clauses):
                continue
            seen.add(key)
            selected.append((index, item))
        if selected and len(selected) <= max(1, available):
            for index, item in selected:
                accepted.add(index)
                chosen.append(
                    req.RequirementSubquestion(
                        id="",
                        text=root,
                        subject=item.subject,
                        intent=item.intent,
                        request_quote=root,
                        queries=_candidate_queries(item, root, baseline, request, scope, history),
                    )
                )
            # 명시적으로 함께 묻는 정책 목적은 분석의 누락으로 삭제하지
            # 않는다. 안전 위험 플래그 자체는 독립 문의로 승격하지 않는다.
            policy_cues = _intent_cues(root) & {"price", "period", "legal"}
            if len(policy_cues) > 1:
                missing = policy_cues - {item.intent for _, item in selected}
                for s in baseline:
                    if s.intent in missing and len(chosen) < req.MAX_REQUIREMENTS:
                        chosen.append(
                            s.model_copy(
                                deep=True,
                                update={
                                    "text": root,
                                    "queries": [
                                        q
                                        for q in s.queries
                                        if _query_allowed(q, scope, request.question)
                                    ],
                                },
                            )
                        )
                        missing.remove(s.intent)
                        fallback_used = True
        else:
            fallback_used = True
            action = action_text(root)
            cues = _intent_cues(root)
            for s in baseline:
                intent = s.intent
                if _DEFINITION_REQUEST.search(action):
                    intent = "meaning"
                elif intent in req._POLICY_INTENTS and intent not in cues:
                    intent = topics.main_goal(action) or "method"
                allowed = _grounded_subjects(root, baseline, history, scope)
                subject = s.subject
                if subject not in allowed:
                    found = [
                        t
                        for t in topics.topics(action)
                        if t in allowed and t not in topics.CONTEXT_TOPICS
                    ]
                    subject = found[0] if found else subject
                queries = [q for q in s.queries if _query_allowed(q, scope, request.question)]
                candidate = s.model_copy(
                    deep=True,
                    update={
                        "text": root,
                        "intent": intent,
                        "subject": subject,
                        "queries": queries,
                    },
                )
                if not any(
                    (x.request_quote, x.subject, x.intent)
                    == (candidate.request_quote, candidate.subject, candidate.intent)
                    for x in chosen
                ):
                    chosen.append(candidate)
    for i, sub in enumerate(chosen):
        literal = _canonical_active_anchor(request.question, sub.request_quote)
        if literal != sub.request_quote:
            chosen[i] = sub.model_copy(update={"text": literal, "request_quote": literal})
    deferred = []
    if len(chosen) > req.MAX_REQUIREMENTS:
        # 호출 상한을 유지하면서 모든 초과 요청을 원문과 의미 단위로 보존한다.
        priority = [
            next(s for s in chosen if s.intent == intent)
            for intent in _unique(s.intent for s in chosen)
            if intent in req._POLICY_INTENTS
        ]
        ordered = [*priority, *(s for s in chosen if s not in priority)]
        chosen = ordered[: req.MAX_REQUIREMENTS]
        deferred = [
            s.model_copy(update={"id": f"q{i}"})
            for i, s in enumerate(ordered[req.MAX_REQUIREMENTS :], req.MAX_REQUIREMENTS + 1)
        ]
        fallback_used = True
    subs = [s.model_copy(update={"id": f"q{i}"}) for i, s in enumerate(chosen, 1)]
    if (
        not scope.cancelled
        and not deferred
        and _dependent_order_root(request.question, request.context_conditions)
    ):
        order_subs = [sub for sub in subs if sub.intent == "order"]
        subjects = {family(sub.subject) for sub in subs if sub.subject != "general"}
        contextual_electric = _contextual_wood_electric_order_root(
            request.question, request.context_conditions
        )
        if (
            order_subs
            and len(subjects) <= 1
            and (len(order_subs) == 1 or (contextual_electric and len(order_subs) == len(subs)))
        ):
            order_sub = order_subs[0].model_copy(
                update={"queries": _unique(q for sub in order_subs for q in sub.queries)}
            )
            subs = [
                order_sub.model_copy(
                    update={
                        "id": "q1",
                        "text": request.question.strip(),
                        "request_quote": request.question.strip(),
                        "subject": next(iter(subjects), order_sub.subject),
                    }
                )
            ]
            fallback_used = fallback_used or len(chosen) > 1

    context_conditions = list(request.context_conditions)
    # Literal observations inform precaution only; they cannot assert a cause.
    # A negative moisture statement is not an observation of wetness.
    context_clauses = [
        clause for condition in context_conditions for clause in stateful._clauses(condition)
    ]
    superseded_context = _resolved_substrate_observation_indexes(context_clauses)
    context_risks = []
    for index, clause in enumerate(context_clauses):
        flags = understanding.risks(clause)
        wet = stateful._MOISTURE.search(clause)
        if wet:
            negated = bool(
                ev._NEGATED_SCOPE.search(clause)
                or re.search(
                    r"(?:^|\s)안\s*젖|(?:젖|누수|결로|물기|습기|곰팡이|물방울|물자국).{0,12}없",
                    clause,
                )
            )
            if negated or index in superseded_context:
                flags = [flag for flag in flags if flag != "moisture"]
            elif "moisture" not in flags:
                flags.append("moisture")
        context_risks.extend(flags)
    risks = _unique(
        [
            *(r for current, part_base in bases for r in part_base.risk_flags),
            *(r for part in scope.parts for r in understanding.risks(part)),
            *context_risks,
        ]
    )
    conditions = req._literal_conditions(
        request,
        base.model_copy(update={"explicit_conditions": []}),
        checked,
    )
    # 검증된 모델의 세부 원문 조건도 유지한다. 완전한 절은 제한과
    # 불확실성 검증을 위해 함께 남기며, 부정/가정의 일부는 따로 떼지 않는다.
    literal_conditions = []
    if checked is not None:
        for quote in checked.explicit_conditions[: req._MAX_DRAFT_ITEMS]:
            if (
                req._literal_anchor(quote, request.question)
                and req._safe_generated(quote, 600)
                and req._restricted_anchor(quote, request.question)
                and frame_anchor_context(request.question, quote) is not None
                and any(quote in part for part in scope.parts)
            ):
                literal_conditions.append(quote)
    conditions = _unique(
        [
            *conditions,
            *scope.cancelled,
            *literal_conditions,
            *(
                c
                for c in stateful._clauses(request.question)
                if scope.moisture and stateful._MOISTURE.search(c)
            ),
        ]
    )[: req._MAX_CONDITIONS]
    # 별도 비요청 조건은 원문 요청 원자나 사실로 만들지 않는다.
    conditions = _unique([*conditions, *context_conditions])
    unknowns = _unique(
        condition
        for current, part_base in bases
        for condition in req._unknown_conditions(
            current,
            part_base,
            stateful._project(checked, current.question, request),
            req._allowed_history(current, part_base),
        )
    )[: req._MAX_CONDITIONS]
    resolved_surfaces = {
        label
        for clause in context_clauses
        if (resolved := list(_RESOLVED_WETNESS.finditer(clause)))
        and not stateful._MOISTURE.search(clause[resolved[-1].end() :])
        for label in _surface_labels(clause)
    }
    resolved_surfaces.update(
        label for index in superseded_context for label in _surface_labels(context_clauses[index])
    )
    cause_clauses = [
        clause for text in (*history, *context_conditions) for clause in stateful._clauses(text)
    ]
    cause_unknowns = []
    for surface in sorted(resolved_surfaces):
        wet_observed = any(
            surface in _surface_labels(clause)
            and stateful._MOISTURE.search(clause)
            and not _ELECTRICAL_OBSERVATION.search(clause)
            for clause in cause_clauses
        )
        cause_confirmed = any(
            _CAUSE_RESOLVED.search(clause)
            and (
                surface in _surface_labels(clause)
                or (not _surface_labels(clause) and len(resolved_surfaces) == 1)
            )
            for clause in cause_clauses
        )
        if wet_observed and not cause_confirmed:
            cause_unknowns.append(
                f"이전에 관찰된 {surface} 젖음의 원인과 재발 여부는 확인되지 않았습니다."
            )
    unknowns = _unique([*unknowns, *cause_unknowns])[: req._MAX_CONDITIONS]
    subjects = _unique(
        [*(s.subject for s in subs), *(s.subject for s in deferred), *scope.subjects]
    )
    intents = _unique(s.intent for s in subs)
    plan = R27QuestionPlan(
        subjects=subjects,
        operation=intents[0] if intents else base.operation,
        intents=intents,
        subquestions=subs,
        explicit_conditions=conditions,
        unknown_conditions=unknowns,
        risk_flags=risks,
        queries=_unique(q for s in subs for q in s.queries)[:24],
        requested_scope=request.question.strip(),
        decision_impact="risk" if risks else "general",
        fact_updates=checked.fact_updates[:20] if checked is not None else [],
        topic_shift=scope.reset or base.topic_shift,
        analysis_fallback=fallback_used or checked is None,
        analysis_rejected_count=max(0, len(checked.subquestions) - len(accepted)) if checked else 0,
    )
    related = _literal_relations(request, plan)
    for sub in related.subquestions:
        sub.queries = [q for q in sub.queries if _query_allowed(q, scope, request.question)]
    related.queries = _unique(q for s in related.subquestions for q in s.queries)[:24]
    parts, cancelled = stateful._split_scope(related.requested_scope)
    if tuple(parts) != scope.parts or tuple(cancelled) != scope.cancelled:
        raise ValueError("question_frame_projection_inconsistent")
    return QuestionFrame(
        plan_snapshot=related.model_dump_json(),
        deferred_snapshots=tuple(
            sub.model_copy(update={"text": sub.request_quote, "queries": []}).model_dump_json()
            for sub in deferred
        ),
        directives_snapshot=tuple(directive.model_dump_json() for directive in checked.directives)
        if checked
        else (),
        analysis_fallback=related.analysis_fallback,
        analysis_rejected_count=related.analysis_rejected_count,
    )


def project_r15_plan(frame: QuestionFrame) -> R15Plan:
    """검증된 불변 스냅샷에서 독립 실행 모델을 복원."""
    return _validated_frame_plan(frame)


def project_directives(frame: QuestionFrame) -> list[stateful.StateDirective]:
    """기존 apply_transition이 검증할 변경 제안을 프레임에서만 복원."""
    return [
        stateful.StateDirective.model_validate_json(item, strict=True)
        for item in frame.directives_snapshot
    ]
