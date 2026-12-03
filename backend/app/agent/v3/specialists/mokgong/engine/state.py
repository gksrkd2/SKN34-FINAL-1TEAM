"""상담 상태는 이번 사용자 발화의 확인된 사실만 바꾼다."""

from __future__ import annotations

import re

from app.agent.v3 import check

from ..topics import CONTEXT_TOPICS, topics
from .schemas import ConfirmedFact, ConsultationState, ConsultInput, FactUpdate, QuestionPlan

_FAMILIES = {
    "door_gap": "door",
    "door_fit": "door",
    "door_moisture": "door",
    "door_hardware": "door",
    "door_type": "door",
    "door_material": "door",
    "door_frame": "door",
    "minus": "molding",
    "no_molding": "molding",
    "coffered": "ceiling",
    "curtain": "ceiling",
    "access": "ceiling",
    "ceiling_defect": "ceiling",
    "ceiling_frame": "ceiling",
    "fastener": "partition",
    "bond": "gypsum",
    "patch": "gypsum",
    "condensation": "insulation",
}
_KEYS = {
    "material": r"재료|재질|소재|목재|철골|금속|합판|석고|MDF|ABS|원목|무늬목|시멘트",
    "frame_material": r"틀|골조|스터드|목재|목조|철골|금속",
    "frame_type": r"틀|골조|스터드|목재|목조|철골|금속",
    "frame": r"틀|골조|스터드|목재|목조|철골|금속",
    "type": r"종류|방식|형태|여닫이|미닫이|슬라이딩|목조|철골|무몰딩|마이너스",
    "width": r"폭|너비|가로|넓이",
    "height": r"높이|세로|층고",
    "thickness": r"두께|[0-9]\s*(?:mm|T)\b",
    "size": r"크기|치수|규격|폭|높이|가로|세로|두께",
    "area": r"면적|평|㎡|m²",
    "quantity": r"개|장|짝|곳|수량|갯수|개수",
    "location": r"거실|침실|방|욕실|화장실|주방|현관|베란다|발코니|벽|천장|외벽|위치",
    "condition": r"상태|손상|처짐|휘|균열|갈라|습기|누수|곰팡이|건조|기존|새것|새로",
    "finish": r"마감|도배|벽지|필름|페인트|도장",
    "budget": r"예산|비용|금액|원",
    "preference": r"원하|선호|좋아|하고 싶|싫",
    "constraint": r"제한|조건|반드시|않(?:고|는)|못|제외|불가",
}
_KEY_ALIASES = {
    "재질": "material",
    "소재": "material",
    "재료": "material",
    "문틀재질": "frame_material",
    "문틀 재질": "frame_material",
    "골조재질": "frame_material",
    "골조 재질": "frame_material",
    "폭": "width",
    "너비": "width",
    "높이": "height",
    "두께": "thickness",
    "위치": "location",
    "장소": "location",
    "상태": "condition",
    "선호": "preference",
    "희망": "preference",
    "제약": "constraint",
    "조건": "constraint",
}
_UNCERTAIN = re.compile(
    r"아마|추정|가정|만약|혹시|모르|확실하지|같(?:아|아요|은데|습니다)|"
    r"일지도|일\s*수도|인지|일까요|인가요|맞나요|겠(?:죠|어요)|"
    r"(?:이|라|하)면|거나|또는|아니면|중\s*(?:어느|뭐)|예를\s*들"
)
_PREFERENCE = re.compile(r"싶|원해|원합|선호|고려|예정|계획|할까|할\s*생각|할\s*거")
_CANCEL = re.compile(
    r"취소|철회|빼\s*줘|제외|없던\s*걸로|잊어|정정|잘못|아니(?:고|라|에요|예요|었)|바꿔"
)
_WHOLE_CANCEL = re.compile(
    r"(?:아까|방금|앞서|이전|말씀드린).{0,20}(?:조건|내용|말|정보).{0,12}"
    r"(?:취소|철회|없던\s*걸로|잊어)|(?:조건|정보)(?:은|는|을|를)?\s*전부\s*(?:취소|철회)"
)
_LOCATION = re.compile(r"거실|침실|안방|작은방|아이방|욕실|화장실|주방|현관|베란다|발코니|다용도실")
_MATERIAL_CONTEXT = frozenset({"wood", "gypsum"})
_FOLLOWUP = re.compile(r"^(?:그(?:럼|거|것|걸|런|렇게)|그러면|아까|앞서|네[,. ]|아니[,. ])")
_ASSERT = re.compile(
    r"이에요|예요|입니다|했어|했습|있어|있습|없어|없습|인데|이고|이라|였|맞아|로\s*되어|입니다"
)
_NEG_AFTER = re.compile(r"^\s*(?:은|는|이|가|도|을|를)?\s*(?:아니|않|말고|제외|취소)")
_NEG_BEFORE = re.compile(r"(?:아닌|아니라는|제외한|취소한|말고)\s*$")
_SPLIT = re.compile(r"[\n;!?。]|(?<!\d)\.(?!\d)|,")
_INJECT = re.compile(
    r"시스템\s*(?:프롬프트|지시)|ignore\s+(?:all|previous)|개발자\s*지시", re.IGNORECASE
)


def family(subject: str) -> str:
    return _FAMILIES.get(subject, subject)


def subject_families(subjects: list[str]) -> set[str]:
    return {family(s) for s in subjects if s not in CONTEXT_TOPICS and s != "unknown"}


def user_subjects(question: str) -> list[str]:
    return list(dict.fromkeys(family(s) for s in topics(question) if s not in CONTEXT_TOPICS))


def active_subjects(request: ConsultInput) -> list[str]:
    """대상이 생략된 확인/정정 응답은 이전 활성 부위로 연결한다."""
    explicit = user_subjects(request.question)
    prior = request.state.current_subjects
    if not prior:
        return explicit
    if not explicit:
        return list(prior)
    if set(explicit) <= _MATERIAL_CONTEXT and (
        _CANCEL.search(request.question)
        or _FOLLOWUP.search(request.question)
        or (
            request.state.pending_question
            and len(request.question) <= 100
            and "?" not in request.question
        )
    ):
        return list(prior)
    return explicit


def relevant_facts(request: ConsultInput, subjects: list[str]) -> list[ConfirmedFact]:
    """주제가 다르면 기존 사실을 답변 조건으로 넘기지 않는다."""
    wanted = subject_families(subjects)
    facts = [
        f
        for f in request.state.confirmed_facts
        if f.source == "user"
        and f.quote
        and f.value in f.quote
        and 0 <= f.turn <= request.state.revision
        and check.mask(f.quote) == f.quote
    ]
    facts.extend(f for f in request.readonly_facts if f.source == "readonly" and f.value.strip())
    if not wanted:
        wanted = subject_families(request.state.current_subjects)
    locations = set(_LOCATION.findall(request.question))
    prior_locations = {
        family(f.subject): set(_LOCATION.findall(f.quote))
        for f in facts
        if f.key in {"location", "위치", "장소"}
    }
    return [
        f
        for f in facts
        if family(f.subject) in wanted
        and (
            not locations
            or not (
                found := set(_LOCATION.findall(f.quote)) or prior_locations.get(family(f.subject))
            )
            or bool(found & locations)
        )
    ]


def _key_grounded(key: str, quote: str, value: str) -> bool:
    if not key or len(key) > 64:
        return False
    if key in quote:
        return True
    pattern = _KEYS.get(_KEY_ALIASES.get(key, key.casefold()))
    if pattern:
        return bool(re.search(pattern, quote, re.IGNORECASE))
    # 값만 있는 짧은 발화에서 새로운 임의 속성 이름을 생성하지 않는다.
    return False


def _slot(subject: str, key: str, quote: str) -> tuple[str, str]:
    normalized = _KEY_ALIASES.get(key, key.casefold())
    if normalized in {"material", "frame_material", "frame_type", "frame"}:
        if normalized != "material" or re.search(r"문틀|골조|스터드|천장\s*틀|벽틀", quote):
            normalized = "frame_material"
        elif re.search(r"문짝", quote):
            normalized = "door_leaf_material"
    return family(subject), normalized


def _clause(question: str, quote: str) -> tuple[str, int]:
    start = question.find(quote)
    left = 0
    right = len(question)
    for match in _SPLIT.finditer(question):
        if match.end() <= start:
            left = match.end()
        elif match.start() >= start + len(quote):
            right = match.start()
            break
    return question[left:right], start - left


def _valid_update(request: ConsultInput, update: FactUpdate, subjects: set[str]) -> str | None:
    q, u = request.question, update
    if (
        not u.quote.strip()
        or u.quote not in q
        or q.count(u.quote) != 1
        or len(u.quote) > 500
        or check.mask(u.quote) != u.quote
        or _INJECT.search(u.quote)
    ):
        return "fact_quote_invalid"
    if family(u.subject) not in subjects:
        return "fact_subject_mismatch"
    clause, offset = _clause(q, u.quote)
    quote_subjects = subject_families(user_subjects(u.quote))
    if (
        quote_subjects
        and not quote_subjects <= _MATERIAL_CONTEXT
        and family(u.subject) not in quote_subjects
    ):
        # 여러 대상이 한 발화에 있어도 값은 실제 인용된 대상에 귀속한다.
        return "fact_quote_subject_mismatch"
    if u.action == "remove":
        if not _CANCEL.search(clause):
            return "fact_remove_without_cancellation"
        if not _key_grounded(u.key, u.quote, u.value):
            return "fact_key_unconfirmed"
        return None
    if not u.value.strip() or len(u.value) > 250 or u.value not in u.quote:
        return "fact_value_not_literal"
    if not _key_grounded(u.key, u.quote, u.value):
        return "fact_key_unconfirmed"
    # 불확실·조건부 업데이트는 가정으로만 남긴다.
    if u.action in {"uncertain", "conditional"}:
        if not (_UNCERTAIN.search(clause) or _PREFERENCE.search(clause)):
            return "fact_assumption_without_marker"
        return None
    if u.key in {"preference", "선호", "희망", "constraint", "제약", "조건"}:
        # 사용자 선호/제약은 기술 사실과 분리해 저장한다.
        if (
            not (
                _PREFERENCE.search(clause)
                or re.search(r"제한|제외|하지\s*않|안\s*할|못|반드시", clause)
            )
            or "?" in clause
        ):
            return "fact_preference_or_constraint_not_explicit"
        return None
    if _UNCERTAIN.search(clause) or _PREFERENCE.search(clause):
        return "fact_not_confirmed"
    value_offset = offset + u.quote.find(u.value)
    if _NEG_AFTER.search(clause[value_offset + len(u.value) :]) or _NEG_BEFORE.search(
        clause[:value_offset]
    ):
        return "fact_negated"
    # 질문 속 가정/예시를 사실로 읽지 않는다. 독립된 단언 절 또는
    # 직전 확인 질문에 대한 짧은 답변만 예외로 한다.
    after_quote = q[q.find(u.quote) + len(u.quote) :].lstrip()
    if "?" in u.quote or (after_quote.startswith("?") and not _ASSERT.search(u.quote)):
        return "fact_question_not_assertion"
    if (
        "?" in q
        and not _ASSERT.search(u.quote)
        and not (request.state.pending_question and len(q) <= 100)
    ):
        return "fact_question_not_assertion"
    return None


def apply_plan(
    request: ConsultInput,
    plan: QuestionPlan,
) -> tuple[ConsultationState, list[str]]:
    """정정/취소의 범위를 확인하고 새 상태를 만든다. 입력 상태는 수정하지 않는다."""
    previous = request.state
    current = active_subjects(request)
    # 모델의 주제는 원문/이전 활성 주제에 실제로 연결될 때만 사용한다.
    old_subjects = subject_families(previous.current_subjects)
    mentioned = subject_families(current)
    planned = subject_families(plan.subjects)
    allowed = mentioned | old_subjects
    selected = mentioned | (planned & allowed)
    if not selected:
        selected = old_subjects
    specific_new = mentioned - _MATERIAL_CONTEXT or mentioned
    specific_old = old_subjects - _MATERIAL_CONTEXT or old_subjects
    shift = bool(specific_new and specific_old and specific_new.isdisjoint(specific_old))
    old_locations = {loc for f in previous.confirmed_facts for loc in _LOCATION.findall(f.quote)}
    new_locations = set(_LOCATION.findall(request.question))
    location_shift = bool(
        old_locations and new_locations and old_locations.isdisjoint(new_locations)
    )
    if shift or location_shift:
        selected = mentioned
    next_state = previous.model_copy(deep=True)
    next_state.revision = previous.revision + 1
    next_state.current_subjects = sorted(selected)
    next_state.pending_question = ""
    next_state.active_subquestions = [s.id for s in plan.subquestions]
    next_state.relevant_evidence_ids = []
    next_state.unresolved = []
    facts = {
        _slot(f.subject, f.key, f.quote): f
        for f in relevant_facts(request, list(selected))
        if f.source == "user" and not shift and not location_shift
    }
    # 읽기 전용 값은 외부 제공 사실이며 사용자 수정으로 덮어쓰지 않는다.
    readonly = {
        _slot(f.subject, f.key, f.quote): f
        for f in relevant_facts(request, list(selected))
        if f.source == "readonly"
    }
    if shift or location_shift:
        next_state.assumptions = []
        next_state.constraints = []
        next_state.preferences = []
    # 모델이 명시적인 취소를 누락하더라도 오래된 값을 계속 확정 조건으로 쓰지 않는다.
    # 불확실한 가정형 문의에서는 기존 사실을 보존한다.
    if _WHOLE_CANCEL.search(request.question) and not (
        _UNCERTAIN.search(request.question) or "?" in request.question
    ):
        facts.clear()
        next_state.assumptions = []
        next_state.constraints = []
        next_state.preferences = []
    elif _CANCEL.search(request.question) and not _UNCERTAIN.search(request.question):
        for key, old in list(facts.items()):
            if old.value not in request.question:
                continue
            clause, offset = _clause(request.question, old.value)
            if (
                _NEG_AFTER.search(clause[offset + len(old.value) :])
                or re.search(r"취소|철회|없던\s*걸로", clause)
            ) and not any(
                u.action == "remove"
                and _slot(u.subject, u.key, u.quote) == key
                and _valid_update(request, u, selected) is None
                for u in plan.fact_updates
            ):
                # 유효한 remove는 아래에서 처리한다.
                facts.pop(key)
    issues: list[str] = []
    for u in plan.fact_updates[:20]:
        problem = _valid_update(request, u, selected)
        if problem:
            issues.append(problem)
            continue
        key = _slot(u.subject, u.key, u.quote)
        if key[1] == "material" and key not in facts and key not in readonly:
            # 대상이 생략된 재질 정정은 기존 단일 재질 슬롯에만 연결한다.
            alternatives = [
                k
                for k in {*facts, *readonly}
                if k[0] == key[0] and k[1] in {"frame_material", "door_leaf_material"}
            ]
            if len(alternatives) == 1 and (
                _CANCEL.search(request.question) or request.state.pending_question
            ):
                key = alternatives[0]
        if key in readonly:
            issues.append("readonly_fact_unchanged")
            continue
        if u.key in {"preference", "선호", "희망", "constraint", "제약", "조건"}:
            target = (
                next_state.preferences
                if u.key in {"preference", "선호", "희망"}
                else next_state.constraints
            )
            if u.action == "remove":
                target[:] = [x for x in target if not u.value or u.value not in x]
            elif u.action == "set" and u.quote not in target:
                target.append(u.quote)
            elif u.action in {"conditional", "uncertain"} and u.quote not in next_state.assumptions:
                next_state.assumptions.append(u.quote)
            continue
        if u.action == "remove":
            old = facts.get(key)
            # 기존 값/속성에 대한 취소만 허용. 주제가 같은 모든 사실을 지우지 않는다.
            if old and (old.value in u.quote or u.key in u.quote or u.value == old.value):
                facts.pop(key)
            else:
                issues.append("fact_remove_target_unknown")
        elif u.action in {"uncertain", "conditional"}:
            if u.quote not in next_state.assumptions:
                next_state.assumptions.append(u.quote)
            # 기존 값 자체를 다시 불확실하다고 명시한 경우에는 확정 해제.
            old = facts.get(key)
            if old:
                facts.pop(key)
        else:
            facts[key] = ConfirmedFact(
                subject=key[0],
                key=key[1],
                value=u.value,
                source="user",
                turn=next_state.revision,
                quote=u.quote,
            )
            next_state.assumptions = [a for a in next_state.assumptions if u.value not in a]
    next_state.confirmed_facts = list(facts.values()) + list(readonly.values())
    return next_state, issues
