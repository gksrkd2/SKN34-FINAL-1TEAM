"""원질문 보존, 주제/위험 및 복합 요청 분리."""

from __future__ import annotations

import re
from itertools import pairwise

from ..topics import BY_TOPIC, CONTEXT_TOPICS, RISK_TOPICS, expansion, goals, main_goal, topics
from .schemas import ConsultInput, QuestionPlan, Subquestion
from .state import active_subjects, family, subject_families, user_subjects

_RISK = {
    "structure": r"내력벽|구조벽|기둥|구조체|벽.{0,10}(?:철거|절단|헐|뚫|없애)|포켓\s*도어.{0,20}벽체|벽체.{0,20}포켓\s*도어",
    "fire": r"방화|내화|난연|불연|화재|스프링클러|소방",
    "escape": r"피난|대피|경량칸막이.{0,10}(?:베란다|발코니)",
    "load": r"하중|버텨|실링\s*팬|벽걸이|브라[켓킷]|무거운",
    "asbestos": r"석면|밤라이트|천장\s*텍스",
    "moisture": r"누수|곰팡이|결로",
    "falling": r"천[장정].{0,20}(?:처[졌짐]|떨어|내려앉)",
    "electric": r"감전|누전|전선.{0,12}(?:잘라|절단|끊)",
    "fastener": r"스터드.{0,10}(?:구멍|천공|잘라|따내)",
}
_COMPLEX = re.compile(
    r"그리고|또한|동시에|비교|장단점|대신|각각|그러면|그럼|아까|앞서|방금|"
    r"정정|취소|말고|아니고|바뀌|바꿔|둘\s*다"
)
_REFERENT = re.compile(r"^(?:그(?:럼|거|것|걸|런|렇게)|그러면|아까|앞서|네[,. ]|아니[,. ])")
_SPLIT = re.compile(r"(?<=[?？])\s*|[\n;]+|(?:\s+(?:그리고|또한|또)\s+)")
_MULTI = re.compile(r"\s*(?:그리고|및|랑|하고|과|와)\s*")

# 지식 색인 자체의 분류를 바꾸지 않고 질문에서 명시한 대상만 보완한다.
_WOOD_PANEL = re.compile(r"(?:목질|목재)\s*(?:계열\s*)?판재", re.IGNORECASE)
_FURNITURE_PANEL = re.compile(r"가구\s*용\s*판재", re.IGNORECASE)
_WOOD_GRADE = re.compile(
    r"(?<![A-Za-z0-9])(?:SE[01]|E[012])(?![A-Za-z0-9])|(?:포름|폼)알데(?:히드|하이드)",
    re.IGNORECASE,
)
_OTHER_PANEL = re.compile(
    r"(?:금속|철재|스틸|알루미늄|유리|아크릴|플라스틱|PVC|석고|시멘트|세라믹)"
    r"\s*(?:제|계열|재질의)?\s*(?:가구\s*용\s*)?(?:판재|패널|보드)",
    re.IGNORECASE,
)
_GRADE_ERROR = re.compile(r"(?<![A-Za-z0-9])(?:SE[01]|E[012])\s*(?:오류|에러)", re.IGNORECASE)
_ATTACH_TARGET = (
    r"(?:벽(?:체|면|틀|\s*바탕)?|가벽|칸막이|천[장정](?:\s*틀|\s*바탕)?|반자|석고\s*(?:보드|판))"
    r"\s*(?:에(?:다(?:가)?)?|으로|로)(?!서|의|게)"
)
_ATTACH_OBJECT = (
    r"(?:붙박이\s*수납장|붙박이\s*장|수납장|상부장|찬장|벽\s*선반|선반|"
    r"가구|TV|티비|텔레비전|모니터|빔\s*프로젝터|프로젝터|샹들리에|"
    r"펜던트\s*(?:등|조명)|실링\s*팬)"
)
_SUSPENDED_OBJECT = (
    r"(?:상부장|벽\s*선반|빔\s*프로젝터|프로젝터|샹들리에|"
    r"펜던트\s*(?:등|조명)|실링\s*팬)"
)
_OBJECT_MODIFIER = r"(?:(?:새|새로운|큰|작은|긴|맞춤형|주방용|욕실용|거실용|무거운|붙박이)\s+)*"
_ATTACH_MODIFIER = r"(?:(?:새로|직접|단단히|튼튼하게|안전하게|어떻게|미리|제대로)\s+)*"
_OBJECT_MARKER = r"\s*(?:을|를)?\s*"
_ATTACH_VERB = (
    r"(?:고정|부착|매달|걸(?:어|고|기|려|다|\s*(?:예정|계획|생각|수|거|까요))|"
    r"달(?:아|고|기|려|다|\s*(?:예정|계획|생각|수|거|까요)))"
)


def _attachment_patterns(obj: str, verb: str) -> tuple[re.Pattern, ...]:
    # 대상과 부착 행위가 같은 구문에 있어야 한다. 문짝/경첩의 고정이나
    # 벽 옆 가구 배치 등 별개의 동작은 공백·수식어만 허용하는 경계에서 제외된다.
    object_phrase = _OBJECT_MODIFIER + obj + _OBJECT_MARKER
    return (
        re.compile(rf"{_ATTACH_TARGET}\s*{object_phrase}{_ATTACH_MODIFIER}{verb}", re.IGNORECASE),
        re.compile(
            rf"{object_phrase}{_ATTACH_MODIFIER}{_ATTACH_TARGET}\s*{_ATTACH_MODIFIER}{verb}",
            re.IGNORECASE,
        ),
    )


_LOAD_ATTACHMENT = (
    *_attachment_patterns(_ATTACH_OBJECT, _ATTACH_VERB),
    *_attachment_patterns(_SUSPENDED_OBJECT, r"설치"),
)


def _attached_load(text: str) -> bool:
    return any(pattern.search(text) for pattern in _LOAD_ATTACHMENT)


def _wood_panel_subject(text: str) -> bool:
    # E0 단독이나 무종류 판재는 목재라고 추정하지 않는다.
    return bool(
        _WOOD_PANEL.search(text)
        or (
            _FURNITURE_PANEL.search(text)
            and _WOOD_GRADE.search(text)
            and not _OTHER_PANEL.search(text)
            and not _GRADE_ERROR.search(text)
        )
    )


def _question_subjects(text: str) -> list[str]:
    subjects = user_subjects(text)
    if _wood_panel_subject(text) and "wood" not in subjects:
        subjects.append("wood")
    if _attached_load(text) and "load" not in subjects:
        subjects.append("load")
    return subjects


def _question_goal(text: str) -> str:
    goal = main_goal(text)
    if _wood_panel_subject(text) and _WOOD_GRADE.search(text) and goal in {"", "method", "meaning"}:
        return "material"
    return goal or "method"


def risks(text: str) -> list[str]:
    found = [name for name, pat in _RISK.items() if re.search(pat, text, re.IGNORECASE)]
    if "load" not in found and _attached_load(text):
        found.append("load")
    for name in topics(text):
        if name in RISK_TOPICS and name not in found:
            found.append(name)
    if "safety" in goals(text) and not found:
        found.append("safety")
    return found


def _segments(q: str) -> list[str]:
    parts = [p.strip() for p in _SPLIT.split(q) if p.strip()]
    out: list[str] = []
    for p in parts:
        # 접속사 앞뒤가 독립된 문의인 경우만 나눈다. 재료 비교는 유지한다.
        possible = _MULTI.split(p)
        if 1 < len(possible) <= 4 and all(
            goals(x) and set(topics(x)) - CONTEXT_TOPICS for x in possible
        ):
            families = [subject_families(user_subjects(x)) for x in possible]
            if all(families) and all(a.isdisjoint(b) for a, b in pairwise(families)):
                out.extend(possible)
                continue
        out.append(p)
    return out[:12] or [q]


def _queries(text: str) -> list[str]:
    extra = [
        f"{BY_TOPIC[s].aliases} {text}"[:500]
        for s in _question_subjects(text)
        if s not in user_subjects(text)
    ]
    return list(dict.fromkeys([text[:4000], expansion(text)[:500], *extra]))


def deterministic_plan(request: ConsultInput) -> QuestionPlan:
    """비용 없는 기준선. 쉬운 질문에서는 그대로 사용한다."""
    q = request.question.strip()
    raw_subjects = user_subjects(q)
    explicit_subjects = _question_subjects(q)
    subjects = active_subjects(request)
    if explicit_subjects != raw_subjects:
        subjects = (
            list(dict.fromkeys([*subjects, *explicit_subjects]))
            if raw_subjects
            else explicit_subjects
        )
    followup = (
        not explicit_subjects
        or subjects != explicit_subjects
        or (
            bool(_REFERENT.search(q))
            and bool(subject_families(subjects) & subject_families(request.state.current_subjects))
        )
    )
    if followup:
        subjects = list(dict.fromkeys([*subjects, *request.state.current_subjects]))
    context = " ".join(BY_TOPIC[s].aliases for s in subjects if s in BY_TOPIC)
    subquestions = []
    for p in _segments(q):
        subjects_here = _question_subjects(p)
        subject = ((subjects if followup else subjects_here) or subjects or ["general"])[0]
        intent = _question_goal(p)
        # 같은 대상의 명시적 금액/공기/법/안전 등은 별도 요청으로 보존.
        intents = [intent]
        for other in goals(p):
            if other in {"price", "period", "legal", "safety"} and other not in intents:
                intents.append(other)
        for intent in intents:
            queries_here = _queries(p)
            if followup and context:
                queries_here.append(f"{context} {p}"[:500])
            subquestions.append(
                Subquestion(
                    id=f"q{len(subquestions) + 1}",
                    text=p,
                    subject=subject,
                    intent=intent,
                    queries=list(dict.fromkeys(queries_here)),
                )
            )
    queries = _queries(q)
    if followup and context:
        queries += [f"{context} {q}"[:500]]
    risk_flags = risks(q)
    if followup:
        risk_flags += [s for s in request.state.current_subjects if s in RISK_TOPICS]
    return QuestionPlan(
        subjects=subjects or ["general"],
        operation=_question_goal(q),
        intents=list(dict.fromkeys(s.intent for s in subquestions)),
        subquestions=subquestions,
        explicit_conditions=[],
        unknown_conditions=[],
        risk_flags=list(dict.fromkeys(risk_flags)),
        queries=list(dict.fromkeys(queries)),
        requested_scope=q,
        decision_impact="risk" if risk_flags else "general",
        fact_updates=[],
        topic_shift=bool(
            subject_families(subjects)
            and subject_families(request.state.current_subjects)
            and subject_families(subjects).isdisjoint(
                subject_families(request.state.current_subjects)
            )
        ),
    )


def needs_analysis(request: ConsultInput, plan: QuestionPlan) -> bool:
    return bool(
        plan.risk_flags
        or len(plan.subquestions) > 1
        or set(plan.intents) & {"defect", "choose", "legal", "price", "period"}
        or _COMPLEX.search(request.question)
        or request.state.pending_question
        or request.state.confirmed_facts
        or request.history
        or not user_subjects(request.question)
    )


def _grams(text: str) -> set[str]:
    words = re.findall(r"[가-힣A-Za-z0-9]+", text.casefold())
    return {w[i : i + 2] for w in words for i in range(len(w) - 1)}


def _overlap(a: str, b: str) -> float:
    x, y = _grams(a), _grams(b)
    return len(x & y) / max(1, len(x))


def merge_plan(request: ConsultInput, base: QuestionPlan, draft: QuestionPlan) -> QuestionPlan:
    """모델이 누락한 명시 요청과 코드가 찾은 위험을 삭제하지 못하게 한다."""
    known_subjects = subject_families(base.subjects) | subject_families(
        request.state.current_subjects
    )
    q = request.question.strip()
    seen = set()
    subs: list[Subquestion] = []
    for s in draft.subquestions[:12]:
        text = s.text.strip()
        if not text or len(text) > 1000 or _overlap(text, q) < 0.12:
            continue
        if family(s.subject) not in known_subjects and s.subject not in q:
            continue
        key = (text, s.intent)
        if key in seen:
            continue
        seen.add(key)
        subs.append(
            s.model_copy(
                update={
                    "id": f"q{len(subs) + 1}",
                    "text": text,
                    "queries": list(
                        dict.fromkeys(
                            [text, *[x[:500] for x in s.queries[:4] if _overlap(x, q) >= 0.1]]
                        )
                    ),
                }
            )
        )
    # 원문 분리와 중요 목적이 모델 분석으로 사라지는 것을 방지.
    for s in base.subquestions:
        if not any(
            (
                s.intent == x.intent
                or (s.intent == "method" and x.intent in {"prep", "meaning", "material", "method"})
            )
            and _overlap(s.text, x.text) >= 0.5
            for x in subs
        ):
            subs.append(s.model_copy(update={"id": f"q{len(subs) + 1}"}))
    queries = list(
        dict.fromkeys(
            [*base.queries, *[x[:500] for x in draft.queries[:8] if _overlap(x, q) >= 0.1]]
        )
    )
    return draft.model_copy(
        update={
            "subjects": base.subjects,
            "subquestions": subs or base.subquestions,
            "intents": list(dict.fromkeys([*base.intents, *[s.intent for s in subs]])),
            "risk_flags": list(dict.fromkeys([*base.risk_flags, *draft.risk_flags[:12]])),
            "queries": queries[:12],
            "requested_scope": q,
            "explicit_conditions": [x for x in draft.explicit_conditions[:20] if x in q],
            "unknown_conditions": [x[:200] for x in draft.unknown_conditions[:12] if x.strip()],
            "fact_updates": draft.fact_updates[:20],
            "topic_shift": base.topic_shift,
        }
    )


def focused_plan(plan: QuestionPlan, missing: set[str]) -> QuestionPlan:
    """부족한 요청만 재검색. 원래 주제/요청 ID를 유지한다."""
    subs = [s for s in plan.subquestions if s.id in missing]
    return plan.model_copy(
        update={
            "subquestions": subs,
            "queries": list(dict.fromkeys(q for s in subs for q in [s.text, *s.queries])),
        }
    )
