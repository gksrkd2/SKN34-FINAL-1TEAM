"""R14 전용 상담 범위 분리와 사용자 상태 분석 계약."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from pydantic import ValidationError

from ..topics import CONTEXT_TOPICS
from . import generation
from . import requirements as req
from .schemas import ConsultInput, FactUpdate, HistoryMessage, QuestionPlan, StrictModel
from .state import family, user_subjects

# 의문·가정의 취소 여부와 실제 취소 결정을 구분한다.
_CANCEL = re.compile(
    r"취소\s*(?:할게|하겠|했|합니다|해\s*(?:줘|주세요)|하기로|하고|할래)"
    r"|철회\s*(?:할게|하겠|했|합니다|해\s*(?:줘|주세요)|하기로|하고)"
    r"|제외\s*(?:할게|하겠|했|합니다|해\s*(?:줘|주세요)|하기로|하고)"
    r"|(?:하지\s*않|안\s*하)기로|없던\s*걸로|빼\s*(?:기로|겠습니다|겠어요|줘|주세요)"
)
_CANCEL_LINK = re.compile(r"(?:취소|철회|제외)하고\s*[,，]?\s*")
_HYPOTHETICAL = re.compile(
    r"만약|가정하면|혹시|예를\s*들|취소\s*(?:하면|할까|할지|해도|하는\s*게)|"
    r"철회\s*(?:하면|할까|할지|해도)|제외\s*(?:하면|할까|할지|해도)"
)
_REFERENCE_CANCEL = re.compile(
    r"^\s*(?:그(?:건|거|것|걸|\s*요청)|아까|방금|이전|앞서|해당\s*(?:요청|작업))"
)
_NEW_TOPIC = re.compile(r"^\s*(?:대신|다른\s*(?:공사|작업|주제)|새\s*(?:질문|주제)|별개)")
_RESET_TOPIC = re.compile(r"^\s*(?:다른\s*(?:공사|작업|주제)|새\s*(?:질문|주제)|별개)")
_ASSERTION = re.compile(
    r"(?:있어요|없어요|있습니다|없습니다|생겨요|생깁니다|젖어요|젖습니다|보여요|같네요|같아요|입니다|이에요|예요|했어요|했습니다|두었어요|됩니다)\s*[.!。]?$"
)
_REQUEST = re.compile(
    r"[?？]|알려\s*(?:주세요|줘)|설명해\s*(?:주세요|줘)|확인해\s*(?:주세요|줘)|"
    r"비교해\s*(?:주세요|줘)|검토해\s*(?:주세요|줘)|"
    r"어떻게|어떤|무엇|뭐부터|뭘|해야\s*(?:할지|하는지)|"
    r"알고\s*싶|궁금|(?:확인|검토|상담)\s*부탁"
)
_MOISTURE = re.compile(r"젖|물방울|물기|누수|결로|곰팡이|물\s*샌|물자국|습기")
_RAIN = re.compile(r"비가?\s*(?:올|오[는면]|내릴|내리[는면])|강우|빗물|우천")
_WORK = re.compile(r"교체|철거|설치|추가|변경|시공|보강|수리|보수|공사|작업|주문")
_WORK_CANCEL = re.compile(
    r"(?:요청|계획|예정|작업|공사|추가|설치|교체|철거|보강|시공)\s*(?:은|는|을|를)?"
)
_LOCATION = re.compile(r"거실|침실|안방|작은방|아이방|욕실|화장실|주방|현관|베란다|발코니|다용도실")
_SHARED_MATERIAL = {"wood", "gypsum"}


class StateDirective(StrictModel):
    subject: str
    target: str
    action: Literal["activate", "cancel", "correct", "complete"]
    quote: str


class R14Analysis(req.RequirementAnalysis):
    fact_updates: list[FactUpdate]
    directives: list[StateDirective]


@dataclass(frozen=True)
class _Scope:
    parts: tuple[str, ...]
    cancelled: tuple[str, ...]
    subjects: tuple[str, ...]
    cancelled_subjects: frozenset[str]
    reset: bool
    moisture: bool
    history: tuple[HistoryMessage, ...]


def _unique(values):
    return list(dict.fromkeys(values))


def _subjects(text: str) -> set[str]:
    return {family(s) for s in user_subjects(text)} - CONTEXT_TOPICS - {"unknown"}


def _clauses(text: str) -> list[str]:
    return [text[a:b].strip() for a, b in req._clause_spans(text) if text[a:b].strip()]


def _is_cancel(text: str) -> bool:
    return bool(
        _CANCEL.search(text)
        and not _HYPOTHETICAL.search(text)
        and not re.search(r"[?？]\s*$", text)
    )


def valid_context_conditions(conditions: list[str] | tuple[str, ...]) -> bool:
    """비요청 원문 조건은 요청/취소 지시와 분리한다."""
    return len(conditions) <= req._MAX_CONDITIONS and all(
        isinstance(text, str)
        and req._safe_generated(text, 600)
        and not _REQUEST.search(text)
        and not _is_cancel(text)
        for text in conditions
    )


def _split_scope(question: str) -> tuple[list[str], list[str]]:
    """실제 연속 구간만 만든다. 취소된 구간과 활성 구간을 이어 붙이지 않는다."""
    groups: list[tuple[int, int]] = []
    cancelled: list[str] = []
    start = None
    end = 0
    for a, b in req._clause_spans(question):
        clause = question[a:b]
        if not clause.strip():
            continue
        # 연결형의 명시 취소와 이후 요청이 같은 절에 있는 경우.
        link = _CANCEL_LINK.search(clause)
        if (
            link
            and not _HYPOTHETICAL.search(clause[: link.end()])
            and _WORK_CANCEL.search(clause[: link.start()])
            and _REQUEST.search(clause[link.end() :])
        ):
            if start is not None:
                groups.append((start, end))
                start = None
            cancelled.append(clause[: link.end()].strip())
            a += link.end()
            clause = question[a:b]
        elif _is_cancel(clause):
            if start is not None:
                # 직전 사용자 발화의 지시형 취소는 앞의 독립 요청도 취소할 수 있다.
                prior = question[start:end].strip()
                if (
                    _REFERENCE_CANCEL.search(clause)
                    and _WORK.search(prior)
                    and not _MOISTURE.search(prior)
                ):
                    cancelled.append(prior)
                else:
                    groups.append((start, end))
                start = None
            cancelled.append(clause.strip())
            continue
        if _RESET_TOPIC.search(clause) and start is not None:
            groups.append((start, end))
            start = None
        if start is None:
            start = a
        end = b
    if start is not None:
        groups.append((start, end))
    parts = [question[a:b].strip() for a, b in groups if question[a:b].strip()]
    if not cancelled:
        return [question.strip()], []
    # 취소만 있는 경우 조건 진술 자체를 검색 요구로 만들지 않는다.
    return [p for p in parts if _REQUEST.search(p)], cancelled


def _history(
    original: ConsultInput,
    allowed: set[str],
    cancelled: set[str],
    reset: bool,
    partial_cancel: bool,
) -> tuple[HistoryMessage, ...]:
    if reset:
        return ()
    kept: list[HistoryMessage] = []
    for msg in reversed(original.history[-12:]):
        if msg.role != "user":
            continue
        if req._INJECTION.search(msg.text):
            continue
        previous_parts, previous_cancelled = _split_scope(msg.text)
        if previous_cancelled or _NEW_TOPIC.search(msg.text):
            # 과거 전환 턴의 취소된 작업은 그 다음 후속 질문에서도 복원하지 않는다.
            # 남은 사용자 원문만 해당 전환 이후의 이력으로 보존한다.
            if not partial_cancel:
                kept.extend(
                    HistoryMessage(role="user", text=part)
                    for part in reversed(previous_parts)
                    if not _subjects(part) or _subjects(part) & allowed
                )
            break
        found = _subjects(msg.text)
        if found and allowed and found.isdisjoint(allowed | cancelled):
            break
        if partial_cancel:
            # 작업 취소 후에는 사용자 관찰만 참고한다. 이전 작업 요청/답변은 재생하지 않는다.
            texts = [
                c
                for c in _clauses(msg.text)
                if _ASSERTION.search(c)
                and not _REQUEST.search(c)
                and not _is_cancel(c)
                and not (_subjects(c) & cancelled and not _MOISTURE.search(c))
                and not (_WORK.search(c) and not _MOISTURE.search(c))
            ]
            kept.extend(HistoryMessage(role="user", text=c) for c in reversed(texts))
        else:
            kept.append(msg.model_copy(deep=True))
        if len(kept) >= 3:
            break
    return tuple(reversed(kept[:3]))


def _scope(original: ConsultInput) -> _Scope:
    parts, cancelled = _split_scope(original.question)
    active = set().union(*(_subjects(p) for p in parts)) if parts else set()
    prior = {family(s) for s in original.state.current_subjects} - CONTEXT_TOPICS
    canceled_subjects = set().union(*(_subjects(c) for c in cancelled)) if cancelled else set()
    referent = any(_REFERENCE_CANCEL.search(c) for c in cancelled)
    explicit_reset = any(_RESET_TOPIC.search(c) for c in _clauses(original.question))
    replacement = any(_NEW_TOPIC.search(p) for p in parts)
    meaningful_old = prior - _SHARED_MATERIAL or prior
    meaningful_new = active - _SHARED_MATERIAL or active
    reset = bool(
        explicit_reset
        or (meaningful_old and meaningful_new and meaningful_old.isdisjoint(meaningful_new))
        or (
            cancelled
            and replacement
            and (not meaningful_new or meaningful_old.isdisjoint(meaningful_new))
        )
    )
    old_locations = {
        loc for f in original.state.confirmed_facts for loc in _LOCATION.findall(f.quote)
    }
    new_locations = set(_LOCATION.findall(" ".join(parts)))
    if old_locations and new_locations and old_locations.isdisjoint(new_locations):
        reset = True
    if referent and not canceled_subjects and len(prior) == 1:
        canceled_subjects = set(prior)
    # 지시 대상이 불명확하면 과거 작업 전체를 새 질의에 자동 연결하지 않는다.
    if referent and not canceled_subjects and not active:
        reset = True
    retained = set() if reset else prior - canceled_subjects
    if active:
        # 명시 부위가 있는 새 문의는 이전의 관련 부위만 보존한다.
        retained &= active
    selected = retained | active
    history = _history(original, selected, canceled_subjects, reset, bool(cancelled))
    # 취소 앞의 관찰도 현재 사용자 문장 그대로 참고한다.
    observations = [
        c for c in _clauses(original.question) if not _is_cancel(c) and _MOISTURE.search(c)
    ]
    moisture = bool(
        cancelled
        and parts
        and not reset
        and (not active or active <= {"cabinet", "insulation"})
        and (
            any(_MOISTURE.search(t) and _RAIN.search(t) for t in observations)
            or any(_MOISTURE.search(t) for t in observations)
            and any(_MOISTURE.search(m.text) for m in history)
        )
    )
    if moisture:
        # 단열 시공의 취소를 물기 원인 진단 자체의 취소로 확대하지 않는다.
        # 주제는 실제 부위만 유지하고, 결로/누수는 별도 검색 분류로 취급한다.
        selected |= {s for m in history for s in _subjects(m.text) if s != "insulation"}
        if "insulation" in canceled_subjects and "insulation" not in active:
            selected.discard("insulation")
    return _Scope(
        tuple(parts),
        tuple(cancelled),
        tuple(sorted(selected)),
        frozenset(canceled_subjects),
        reset,
        moisture,
        history,
    )


def _keep_fact(f, scope: _Scope) -> bool:
    # 현재 외부 읽기 전용 데이터는 별도 필드에서 처리한다.
    if f.source != "user" or not f.quote or f.value not in f.quote:
        return False
    if scope.reset or family(f.subject) not in scope.subjects:
        return False
    return not (scope.cancelled and _WORK.search(f.quote))


def _keep_note(text: str, scope: _Scope) -> bool:
    if scope.reset:
        return False
    found = _subjects(text)
    if found and not found <= set(scope.subjects):
        return False
    return not (scope.cancelled and (_WORK.search(text) or not found))


def prepare_request(original: ConsultInput) -> ConsultInput:
    """이전 작업과 현 요청의 경계만 정리한다. 원래 사용자 원문은 호출자가 보존한다."""
    scope = _scope(original)
    question = scope.parts[-1] if scope.parts else original.question
    changed = (
        scope.reset
        or bool(scope.cancelled)
        or (
            {family(s) for s in original.state.current_subjects} - CONTEXT_TOPICS
            != set(scope.subjects)
        )
    )
    previous = original.state
    scoped_state = previous.model_copy(
        deep=True,
        update={
            "current_subjects": list(scope.subjects),
            "confirmed_facts": [
                f.model_copy(deep=True) for f in previous.confirmed_facts if _keep_fact(f, scope)
            ],
            "constraints": [x for x in previous.constraints if _keep_note(x, scope)],
            "preferences": [x for x in previous.preferences if _keep_note(x, scope)],
            "assumptions": [x for x in previous.assumptions if _keep_note(x, scope)],
            "pending_question": "" if changed else previous.pending_question,
            "active_subquestions": [] if changed else list(previous.active_subquestions),
            "relevant_evidence_ids": [] if changed else list(previous.relevant_evidence_ids),
            "unresolved": [] if changed else list(previous.unresolved),
        },
    )
    # 이번 턴에 명시 공급된 읽기 전용 값도 이전 부위의 사실을 새 부위에 옮기지 않는다.
    readonly = [
        f.model_copy(deep=True)
        for f in original.readonly_facts
        if family(f.subject) in scope.subjects
        or family(f.subject) == "general"
        or (not changed and not scope.subjects)
    ]
    return original.model_copy(
        deep=True,
        update={
            "question": question,
            "history": list(scope.history),
            "state": scoped_state,
            "readonly_facts": readonly,
        },
    )


def analysis_messages(
    original: ConsultInput, scoped: ConsultInput, base: QuestionPlan
) -> list[tuple[str, str]]:
    scope = _scope(original)
    # 요청 레코드의 이력은 현재 요구의 자동 활성 조건이 아니다. 기존 상태 필드만 제공.
    state_fields = {
        "current_subjects",
        "confirmed_facts",
        "constraints",
        "preferences",
        "assumptions",
        "pending_question",
        "revision",
    }
    payload = {
        "question": original.question,
        "active_scope": scoped.question if scope.parts else "",
        "active_request_spans": list(scope.parts),
        "cancelled_spans": list(scope.cancelled),
        "prior_user_context": [m.text for m in scoped.history if m.role == "user"],
        "prior_user_state": scoped.state.model_dump(include=state_fields),
        "previous_user_requests": [
            m.text
            for m in original.history[-12:]
            if m.role == "user" and not req._INJECTION.search(m.text)
        ][-3:]
        if scope.cancelled
        else [],
        "readonly_facts": [f.model_dump() for f in scoped.readonly_facts],
        "baseline_plan": base.model_dump(exclude={"fact_updates"}),
        "allowed_subjects": sorted(req._ALLOWED_SUBJECTS),
        "allowed_intents": sorted(req._ALLOWED_INTENTS),
        "max_requirements": req.MAX_REQUIREMENTS,
    }
    if original.context_conditions:
        payload["current_user_context_conditions"] = list(original.context_conditions)
    result = generation.messages("stateful_requirements", payload)
    if original.context_conditions:
        result[0] = (
            result[0][0],
            result[0][1]
            + "\n\nCurrent user context conditions are non-actionable literal observations or conditions. "
            "Preserve uncertainty; do not make them separate requests, directives or confirmed facts.",
        )
    return result


def _validated(analysis: R14Analysis | None) -> R14Analysis | None:
    if analysis is None:
        return None
    try:
        return R14Analysis.model_validate(analysis.model_dump(warnings=False), strict=True)
    except (ValidationError, AttributeError, TypeError, ValueError):
        return None


def _project(analysis: R14Analysis | None, part: str, original: ConsultInput):
    if analysis is None:
        return None
    return req.RequirementAnalysis(
        subquestions=[
            s
            for s in analysis.subquestions
            if s.request_quote
            and s.request_quote in part
            and original.question.count(s.request_quote) == 1
            and req._preserves_restrictions(s.text, original.question)
        ],
        explicit_conditions=[s for s in analysis.explicit_conditions if s and s in part],
        unknown_conditions=[
            s
            for s in analysis.unknown_conditions
            if req._preserves_restrictions(s, original.question)
        ],
    )


def _diagnostic_base(
    original: ConsultInput, scoped: ConsultInput, base: QuestionPlan, scope: _Scope
) -> QuestionPlan:
    if not scope.moisture:
        return base
    observations = [
        c for c in _clauses(original.question) if _MOISTURE.search(c) and not _is_cancel(c)
    ]
    observations += [m.text for m in scope.history if _MOISTURE.search(m.text)]
    query = " ".join(
        [
            *(
                generation._mask_data(s)
                for s in observations
                if req._safe_generated(generation._mask_data(s), 600)
            ),
            "결로 누수 가능성 원인 확인",
        ]
    )[:500]
    # 진단 분류는 검색 후보를 좁히는 용도뿐이다. 실제 원문 anchor와 출처 정책은 기존 검증을 거친다.
    # 원문 문의의 확인 목적을 습기 원인 조사로 구체화하되,
    # 원문 인용은 질문 프레임을 만들 때 현재 발화의 연속 부분으로 검증한다.
    diagnostic = "젖음 원인과 결로·누수 가능성 확인"
    subs = [
        s.model_copy(
            update={
                "text": diagnostic,
                "subject": "condensation",
                "intent": "defect",
                "queries": _unique([diagnostic, query, s.text]),
            }
        )
        for s in base.subquestions
        if s.intent not in req._POLICY_INTENTS
    ]
    # 명시 비용·안전 등 별도 정책 요구는 변환하지 않는다.
    subs.extend(s for s in base.subquestions if s.intent in req._POLICY_INTENTS)
    return base.model_copy(
        update={
            "subquestions": subs,
            "subjects": list(scope.subjects) or ["general"],
            "intents": _unique(s.intent for s in subs),
            "operation": subs[0].intent if subs else base.operation,
            "queries": _unique([scoped.question, query]),
        }
    )
