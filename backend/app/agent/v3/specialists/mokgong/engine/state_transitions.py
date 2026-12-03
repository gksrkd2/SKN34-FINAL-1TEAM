"""R14 상담 상태 전이. 현재 사용자 원문에서 입증된 변경만 저장한다."""

from __future__ import annotations

import re

from app.agent.v3 import check
from app.v2 import guard

from . import state as legacy
from .schemas import (
    ConfirmedFact,
    ConsultationState,
    ConsultInput,
    FactUpdate,
    QuestionPlan,
    StateRequest,
)

_CANCEL = re.compile(r"취소|철회|없던\s*걸로|하지\s*않기로|안\s*하기로|그만\s*두|빼\s*줘")
_CORRECT = re.compile(r"정정|잘못\s*말|아니(?:고|라)|바꾸기로|변경")
_COMMIT = re.compile(
    r"(?:하|바꾸|교체하|유지하|살리|남기|두|쓰|사용하|설치하|보수하|철거하)기로|확정했|결정했|(?:할|바꿀|교체할|유지할|살릴|남길|쓸|설치할)게요"
)
_COMPLETE = re.compile(r"완료했|끝냈|마쳤|(?:설치|교체|철거|보수|실측|측정|점검|확인)했")
_UNCERTAIN = re.compile(
    r"아마|추정|가정|만약|혹시|모르|확실하지|것\s*같|같(?:네요|겠|은데|아요|습니다)|"
    r"일지도|일\s*수도|(?:이|라|하|되)면|거나|또는|아니면|예를\s*들|"
    r"(?:인가|일까|맞나|가능한가|될까|할까)(?:요)?\s*[?.？]?$"
)
_ASSERT = re.compile(
    r"(?:입니다|이에요|예요|있(?:어요|습니다)|없(?:어요|습니다)|"
    r"했(?:어요|습니다)|됐(?:어요|습니다)|아닙니다|아니에요|"
    r"않(?:아요|습니다)|보입니다|확인했(?:어요|습니다)|"
    r"생겨요|생깁니다|보여요|젖어요|젖습니다|맺혀요|맺힙니다|"
    r"나타나요|발생해요|발생합니다|받았어요|받았습니다|줬어요|줬습니다)\s*[.。]?$"
)
_REFERENCE = re.compile(r"^(?:그(?:건|거|것|걸|대로)|아까|앞서|이전|방금)")
_OBSERVATION = re.compile(
    r"젖|물방울|습기|누수|결로|곰팡이|흔들|단단|휨|휘|뒤틀|변형|갈라|균열|처짐|손상|고정|건조"
)
_QUOTE_RECEIPT = re.compile(
    r"(?:견적(?:서)?|총액|단가|금액).{0,70}(?:받았|받지\s*않|못\s*받|안\s*받|줬|주지\s*않|안\s*줬|제시했|제시하지\s*않)"
)
_SCOPE = re.compile(r"그대로|유지|제외|(?:만|빼고)\s*(?:바꾸|교체|하|쓰|시공|설치)|않기로")
_QUESTION = re.compile(
    r"[?？]|(?:알려|설명|추천|확인|비교)(?:해)?\s*(?:주세요|줘)|(?:인가|나요|까요|하죠|해야\s*해요)\s*[.。]?$"
)
_QUESTION_EXPLICIT = re.compile(
    r"[?？]|(?:알려|설명|추천|확인|비교)(?:해)?\s*(?:주세요|줘)|(?:어떤|어떻|무엇|무슨|뭐가|뭐를|언제|어디|왜|어느|몇\s*(?:개|장|mm|cm))"
)
_CLAUSE = re.compile(r"[^!?？。;\n]+?(?:[!?？。;\n]|(?<!\d)\.(?!\d)|$)")
_KEYS = {
    "condition": _OBSERVATION,
    "frame_condition": re.compile(r"문틀|골조|스터드|틀"),
    "door_frame_condition": re.compile(r"문틀"),
    "door_leaf_condition": re.compile(r"문짝"),
    "frame_stability": re.compile(r"틀.*(?:흔들|단단|고정)|(?:흔들|단단|고정).*틀"),
    "frame_deformation": re.compile(r"휨|휘|뒤틀|변형|틀어"),
    "moisture_observation": re.compile(r"비|젖|물방울|습기|누수|결로|곰팡이"),
    "quote_status": _QUOTE_RECEIPT,
    "color": re.compile(r"색|컬러"),
    "finish_color": re.compile(r"색|컬러"),
    "work_scope": re.compile(r"교체|시공|작업|공사|설치|철거|보수|바꾸|유지|그대로"),
    "scope": re.compile(r"교체|시공|작업|공사|설치|철거|보수|바꾸|유지|그대로"),
}
_DECISION_KEYS = {"work_scope", "scope"}
_PREF = {"preference", "선호", "희망"}
_CONSTRAINT = {"constraint", "제약", "조건"}
_MAX_RECORDS = 64


def _safe(text: str, limit: int = 500) -> bool:
    return bool(
        text.strip()
        and len(text) <= limit
        and check.mask(text) == text
        and not legacy._INJECT.search(text)
        and not check.URL.search(text)
        and not check.AI_ACTS.search(text)
        and not guard.BANNED.search(text)
    )


def _clauses(question: str) -> list[str]:
    return [m.group().strip() for m in _CLAUSE.finditer(question) if m.group().strip()]


def _is_question(clause: str) -> bool:
    # 관찰형 동사의 어미(예: 나타나요)는 의문형 어미와 겹칠 수 있다.
    if _QUESTION_EXPLICIT.search(clause):
        return True
    return bool(_QUESTION.search(clause) and not _ASSERT.search(clause))


def _grounded_clause(question: str, quote: str) -> str | None:
    if not _safe(quote) or question.count(quote) != 1:
        return None
    return next(
        (clause for clause in _clauses(question) if quote in clause and _safe(clause)), None
    )


def _subjects(text: str) -> set[str]:
    return legacy.subject_families(legacy.user_subjects(text))


def _subject_for(clause: str, selected: set[str]) -> str | None:
    found = _subjects(clause) & selected
    if len(found) == 1:
        return next(iter(found))
    if not found and len(selected) == 1:
        return next(iter(selected))
    return None


def _key(u: FactUpdate | ConfirmedFact, clause: str) -> tuple[str, str]:
    subject, key = legacy._slot(u.subject, u.key, clause)
    if key == "door_frame_condition":
        key = "frame_condition"
    if key == "condition":
        if "문틀" in clause:
            key = "frame_condition"
        elif "문짝" in clause:
            key = "door_leaf_condition"
    if key == "scope":
        key = "work_scope"
    if key == "finish_color":
        key = "color"
    return subject, key


def _literal_update(
    request: ConsultInput, u: FactUpdate, selected: set[str]
) -> tuple[str | None, str]:
    clause = _grounded_clause(request.question, u.quote)
    if clause is None:
        return "state_fact_quote_invalid", ""
    subject = legacy.family(u.subject)
    if subject not in selected:
        return "state_fact_subject_inactive", clause
    mentioned = _subjects(u.quote) - legacy._MATERIAL_CONTEXT
    if mentioned and subject not in mentioned:
        return "state_fact_subject_mismatch", clause
    if u.value and (not _safe(u.value, 250) or u.value not in u.quote):
        return "state_fact_value_not_literal", clause
    key = legacy._KEY_ALIASES.get(u.key, u.key.casefold())
    if key not in _KEYS and not legacy._key_grounded(u.key, u.quote, u.value):
        return "state_fact_key_unconfirmed", clause
    if key in _KEYS and not _KEYS[key].search(clause):
        return "state_fact_key_unconfirmed", clause
    uncertainty = bool(_UNCERTAIN.search(clause) or legacy._UNCERTAIN.search(clause))
    if u.action == "remove":
        if (
            uncertainty
            or _is_question(clause)
            or not (
                _CANCEL.search(clause) or _CORRECT.search(clause) or legacy._CANCEL.search(clause)
            )
        ):
            return "state_fact_remove_unconfirmed", clause
        return None, clause
    if u.action in {"uncertain", "conditional"}:
        if not (uncertainty or legacy._PREFERENCE.search(clause)):
            return "state_fact_assumption_unconfirmed", clause
        return None, clause
    if not u.value or uncertainty or _is_question(clause):
        return "state_fact_not_confirmed", clause
    if key in _PREF | _CONSTRAINT | _DECISION_KEYS:
        if not (
            legacy._PREFERENCE.search(clause)
            or _COMMIT.search(clause)
            or _SCOPE.search(clause)
            or re.search(r"반드시|제한|불가|못", clause)
        ):
            return "state_preference_not_explicit", clause
        return None, clause
    if not _ASSERT.search(clause) and not (
        request.state.pending_question
        and len(clause) <= 100
        and not legacy._PREFERENCE.search(clause)
    ):
        return "state_fact_not_assertion", clause
    if legacy._PREFERENCE.search(clause) or _COMMIT.search(clause):
        return "state_fact_decision_not_observation", clause
    # 명시 부정은 제거가 아니라 사실일 수 있다. 부분 인용의 긍정 전환은 금지한다.
    if (
        legacy._NEG_AFTER.search(clause[clause.find(u.value) + len(u.value) :])
        or legacy._NEG_BEFORE.search(clause[: clause.find(u.value)])
    ) and not re.search(r"없|않|아니", u.value):
        return "state_fact_negated", clause
    return None, clause


def _upsert(records: list[StateRequest], entry: StateRequest) -> None:
    key = (entry.subject, re.sub(r"\s+", "", entry.target))
    for i, old in enumerate(records):
        if (old.subject, re.sub(r"\s+", "", old.target)) == key:
            records[i] = entry
            return
    records.append(entry)


def _prior_target(original: ConsultInput, records: list[StateRequest], subject: str) -> str | None:
    active = [r.target for r in records if r.subject == subject and r.status == "active"]
    if len(active) == 1:
        return active[0]
    if active:
        return None
    if legacy.subject_families(original.state.current_subjects) == {subject}:
        for m in reversed(original.history):
            if m.role == "user" and _safe(m.text) and not _CANCEL.search(m.text):
                if _subjects(m.text) <= {subject}:
                    return m.text
                break
    return None


def _cancel_target(clause: str) -> str:
    prefix = _CANCEL.split(clause, maxsplit=1)[0]
    prefix = re.sub(r"\s*(?:일단|우선|이번에는|이제)?\s*$", "", prefix).strip()
    return re.sub(r"(?:은|는|을|를|이|가)\s*$", "", prefix).strip()


def _directive_entries(
    original: ConsultInput,
    selected: set[str],
    records: list[StateRequest],
    directives: list,
    revision: int,
    issues: list[str],
) -> list[StateRequest]:
    previous = legacy.subject_families(original.state.current_subjects)
    entries: list[StateRequest] = []
    for d in directives[:24]:
        clause = _grounded_clause(original.question, d.quote)
        subject = legacy.family(d.subject)
        if clause is None or not _safe(d.target) or subject not in selected | previous:
            issues.append("state_directive_invalid")
            continue
        if _UNCERTAIN.search(clause) or _is_question(clause):
            issues.append("state_directive_uncertain")
            continue
        literal = d.target in d.quote
        context_target = _prior_target(original, records, subject)
        referenced = bool(_REFERENCE.search(clause) and context_target)
        if d.action == "cancel":
            # 참조형 취소는 모델이 새 주제에 귀속하거나 대명사를 target으로
            # 제출해도 그대로 저장하지 않는다. 아래에서 이전 문맥만으로 해결한다.
            if _REFERENCE.search(clause):
                continue
            if not _CANCEL.search(clause) or not (
                literal or (referenced and d.target == context_target)
            ):
                issues.append("state_cancel_not_grounded")
                continue
            target = (
                context_target
                if referenced and (d.target in clause or d.target == context_target)
                else d.target
            )
            status = "cancelled"
        elif d.action == "activate":
            if (
                subject not in selected
                or not literal
                or not _COMMIT.search(clause)
                or _CANCEL.search(clause)
            ):
                issues.append("state_activation_not_grounded")
                continue
            target, status = d.target, "active"
        elif d.action == "correct":
            if not literal or not _CORRECT.search(clause):
                issues.append("state_correction_not_grounded")
                continue
            target, status = d.target, "corrected"
        elif d.action == "complete":
            if not literal or not _COMPLETE.search(clause) or _CANCEL.search(clause):
                issues.append("state_completion_not_grounded")
                continue
            target, status = d.target, "completed"
        else:
            issues.append("state_directive_invalid")
            continue
        found = _subjects(d.quote) - legacy._MATERIAL_CONTEXT
        if found and subject not in found and not referenced:
            issues.append("state_directive_subject_mismatch")
            continue
        entries.append(
            StateRequest(subject=subject, target=target, status=status, quote=clause, turn=revision)
        )
    # 모델이 생략해도 분명한 취소/결정의 원문 절을 기록한다.
    for clause in _clauses(original.question):
        if not _safe(clause) or _UNCERTAIN.search(clause) or _is_question(clause):
            continue
        if _CANCEL.search(clause) and not any(
            e.status == "cancelled" and e.quote == clause for e in entries
        ):
            is_reference = bool(_REFERENCE.search(clause))
            if is_reference:
                named = _subjects(clause) - {"general"} - legacy._MATERIAL_CONTEXT
                found = previous & named if named else previous
            else:
                found = _subjects(clause) & (selected | previous)
            if len(found) != 1:
                if is_reference:
                    issues.append("state_cancel_reference_ambiguous")
                continue
            subject = next(iter(found))
            target = (
                _prior_target(original, records, subject)
                if is_reference
                else _cancel_target(clause)
            )
            if target and _safe(target):
                entries.append(
                    StateRequest(
                        subject=subject,
                        target=target,
                        status="cancelled",
                        quote=clause,
                        turn=revision,
                    )
                )
            elif is_reference:
                issues.append("state_cancel_reference_unresolved")
        elif (
            _COMMIT.search(clause)
            and not _CANCEL.search(clause)
            and not any(e.status == "active" and e.quote == clause for e in entries)
        ):
            subject = _subject_for(clause, selected)
            if subject:
                entries.append(
                    StateRequest(
                        subject=subject,
                        target=clause.rstrip(".。"),
                        status="active",
                        quote=clause,
                        turn=revision,
                    )
                )
    return entries


def apply_transition(
    original: ConsultInput,
    scoped: ConsultInput,
    plan: QuestionPlan,
    directives: list,
) -> tuple[ConsultationState, list[str]]:
    """R14의 현재 범위와 이번 원문의 사실/상태 변경을 단일 전이로 적용."""
    previous = original.state
    next_state = scoped.state.model_copy(deep=True)
    revision = previous.revision + 1
    selected = legacy.subject_families(plan.subjects)
    # B가 필터한 범위에서만 이전 상태를 읽고, plan은 원문/현재 scope가 정한 대상만 갖는다.
    allowed = _subjects(scoped.question) | legacy.subject_families(scoped.state.current_subjects)
    allowed.add("general")
    selected &= allowed
    if not selected and plan.subquestions:
        selected = _subjects(scoped.question) or {"general"}
    issues: list[str] = []
    next_state.current_subjects = sorted(selected)
    next_state.revision = revision
    next_state.pending_question = ""
    next_state.unresolved = []
    next_state.active_subquestions = [s.id for s in plan.subquestions]
    next_state.relevant_evidence_ids = []
    facts = {}
    readonly = {}
    for f in legacy.relevant_facts(scoped, list(selected)):
        if legacy.family(f.subject) not in selected:
            continue
        key = _key(f, f.quote)
        (readonly if f.source == "readonly" else facts)[key] = f
    records = [
        r.model_copy(deep=True)
        for r in previous.request_records
        if 0 < r.turn <= previous.revision and _safe(r.quote) and _safe(r.target)
    ]
    if (
        legacy.subject_families(scoped.state.current_subjects).isdisjoint(
            legacy.subject_families(previous.current_subjects)
        )
        and previous.current_subjects
    ):
        next_state.constraints = []
        next_state.preferences = []
        next_state.assumptions = []
    changes = _directive_entries(original, selected, records, directives, revision, issues)
    for entry in changes:
        if entry.status in {"cancelled", "corrected", "completed"}:
            for i, old in enumerate(records):
                if (
                    old.subject == entry.subject
                    and old.status == "active"
                    and (
                        old.target == entry.target
                        or entry.target in old.target
                        or old.target in entry.target
                    )
                ):
                    records[i] = old.model_copy(
                        update={"status": entry.status, "quote": entry.quote, "turn": revision}
                    )
            if entry.status in {"cancelled", "corrected"}:
                for field in ("constraints", "preferences"):
                    setattr(
                        next_state,
                        field,
                        [x for x in getattr(next_state, field) if entry.target not in x],
                    )
        _upsert(records, entry)
    records = [
        r.model_copy(update={"status": "inactive"})
        if r.status == "active" and r.subject not in selected
        else r
        for r in records
    ]
    updates = list(plan.fact_updates[:24])
    for clause in _clauses(original.question):
        if not _safe(clause) or _is_question(clause):
            continue
        subject = _subject_for(clause, selected)
        if not subject:
            continue
        if _OBSERVATION.search(clause) and not _CANCEL.search(clause):
            key = "condition"
            if "문틀" in clause:
                key = "frame_condition"
            elif "문짝" in clause:
                key = "door_leaf_condition"
            elif re.search(r"젖|물방울|습기|누수|결로|곰팡이", clause):
                key = "moisture_observation"
            if _UNCERTAIN.search(clause) or legacy._UNCERTAIN.search(clause):
                updates.append(
                    FactUpdate(
                        subject=subject,
                        key=key,
                        value=clause.rstrip(".。"),
                        action="uncertain",
                        quote=clause,
                    )
                )
            elif (
                _ASSERT.search(clause)
                and not _COMMIT.search(clause)
                and not legacy._PREFERENCE.search(clause)
            ):
                updates.append(
                    FactUpdate(
                        subject=subject,
                        key=key,
                        value=clause.rstrip(".。"),
                        action="set",
                        quote=clause,
                    )
                )
        # 견적 수신 여부는 사용자 관찰이며 금액 산정이나 업체 확정을 뜻하지 않는다.
        if (
            _QUOTE_RECEIPT.search(clause)
            and _ASSERT.search(clause)
            and not (
                _UNCERTAIN.search(clause)
                or legacy._UNCERTAIN.search(clause)
                or _CANCEL.search(clause)
            )
        ):
            updates.append(
                FactUpdate(
                    subject=subject,
                    key="quote_status",
                    value=clause.rstrip(".。"),
                    action="set",
                    quote=clause,
                )
            )
        if (
            _COMMIT.search(clause)
            and _SCOPE.search(clause)
            and not _CANCEL.search(clause)
            and not _UNCERTAIN.search(clause)
        ):
            updates.append(
                FactUpdate(
                    subject=subject,
                    key="work_scope",
                    value=clause.rstrip(".。"),
                    action="set",
                    quote=clause,
                )
            )
    for u in updates[:48]:
        issue, clause = _literal_update(original, u, selected)
        if issue:
            issues.append(issue)
            continue
        key = _key(u, clause)
        if key in readonly:
            issues.append("readonly_fact_unchanged")
            continue
        if key[1] in _PREF | _CONSTRAINT | _DECISION_KEYS:
            target = next_state.preferences if key[1] in _PREF else next_state.constraints
            if u.action == "set" and clause not in target:
                target.append(clause)
            elif u.action == "remove":
                if u.value:
                    target[:] = [x for x in target if u.value not in x]
            elif u.action in {"uncertain", "conditional"} and clause not in next_state.assumptions:
                next_state.assumptions.append(clause)
            continue
        old = facts.get(key)
        if u.action == "remove":
            if old and (
                (u.value and u.value == old.value) or old.value in clause or u.key in clause
            ):
                facts.pop(key, None)
            else:
                issues.append("state_fact_remove_target_unknown")
        elif u.action in {"uncertain", "conditional"}:
            if clause not in next_state.assumptions:
                next_state.assumptions.append(clause)
            # 불확실한 관측을 기존 확정값으로 재해석하지 않는다.
            if old and u.action == "uncertain" and (old.value in clause or _CORRECT.search(clause)):
                facts.pop(key, None)
        else:
            # 문장 전체를 보존하여 부정, 복합 관측, 대상의 귀속을 잃지 않는다.
            value = clause.rstrip(".。") if key[1] in _KEYS and key[1] != "color" else u.value
            facts[key] = ConfirmedFact(
                subject=key[0], key=key[1], value=value, source="user", quote=clause, turn=revision
            )
            next_state.assumptions = [a for a in next_state.assumptions if value not in a]
    next_state.confirmed_facts = list(facts.values()) + list(readonly.values())
    active = [r for r in records if r.status == "active"]
    inactive = [r for r in records if r.status != "active"]
    next_state.request_records = (active + inactive[-max(0, _MAX_RECORDS - len(active)) :])[
        :_MAX_RECORDS
    ]
    return next_state, list(dict.fromkeys(issues))
