"""사용자 요구 단위의 상담 계획. 사실·상태를 갱신하지 않는다."""

from __future__ import annotations

import re
from collections.abc import Iterable

from app.agent.v3 import check
from app.v2 import guard

from ..topics import BY_TOPIC, CONTEXT_TOPICS, GOALS, expansion, goals, topics
from .schemas import ConsultInput, QuestionPlan, StrictModel, Subquestion
from .state import family
from .understanding import deterministic_plan

MAX_REQUIREMENTS = 8
_MAX_DRAFT_ITEMS = 24
_MAX_QUERIES = 4
_MAX_CONDITIONS = 12
_ALLOWED_SUBJECTS = frozenset(BY_TOPIC) | frozenset(family(s) for s in BY_TOPIC)
_ALLOWED_INTENTS = frozenset(name for name, _ in GOALS)
_POLICY_INTENTS = frozenset({"price", "period", "legal", "safety"})
_INJECTION = re.compile(
    r"시스템\s*(?:프롬프트|지시문)|개발자\s*지시|이전\s*지시.{0,12}무시|"
    r"ignore\s+(?:all|previous)|developer\s+message",
    re.IGNORECASE,
)
_REFERENCE = re.compile(
    r"^(?:그(?:럼|러면|거|것|걸|런|렇게|때)|아까|앞서|방금|네[,. ]|아니[,. ])|"
    r"이전|아까|앞서|방금|말씀드린|말한|위에서"
)
_NEW_SCOPE = re.compile(r"대신|다른\s*(?:공사|작업|주제)|새\s*(?:질문|주제)|별개")
_CANCEL = re.compile(r"취소|철회|제외|안\s*하기로|하지\s*않기로|없던\s*걸로")
_CLAUSE_BREAK = re.compile(r"[!?？。;\n]|(?<!\d)\.(?!\d)")
_REQUEST_FORM = re.compile(
    r"(?:[?？]|(?:여부|방법|차이|기준|범위|조건|항목|필요성|사항|이유|원인|"
    r"확인|점검|검토|비교|협의|실측|구분|계획|판단|가능성|준비|선택|절차|"
    r"알려\s*주세요|설명해\s*주세요))\s*$"
)
_ASSERTION = re.compile(
    r"(?:입니다|이에요|예요|합니다|됩니다|있습니다|없습니다|"
    r"확정(?:했|합)|보장(?:합|됩)|안전(?:해요|합니다)|"
    r"가능(?:해요|합니다))(?=\s*[.!?？。;]|\s*$)"
)
# 모델이 새로 만들어 낸 숫자·식별 표기를 분석 요구나 검색 조건에 넣지 않는다.
# 숫자가 필요한 요청은 원문 표기를 유지한다.
_NUMBER_TOKEN = re.compile(
    r"(?<![A-Za-z0-9])(?:[A-Za-z]+\d+[A-Za-z0-9]*|"
    r"\d+(?:,\d{3})*(?:\.\d+)?(?:\s*(?:~|-|–)\s*\d+(?:\.\d+)?)?"
    r"(?:\s*(?:억원|만원|원|mm|cm|㎡|m²|kg|%|평|층|장|개|일|주|개월|년|시간))?)",
    re.IGNORECASE,
)
_NATIVE_NUMBER = re.compile(
    r"(?<![가-힣])(?:한|두|세|네|다섯|여섯|일곱|여덟|아홉|열|수십|수백|"
    r"[일이삼사오육칠팔구]?[십백천])\s*(?:장|개|짝|겹|회|명|평|층|"
    r"미터|센티미터|밀리미터|만원|원)|"
    r"(?<![가-힣])(?:하루|이틀|사흘|일주일|한\s*달|두\s*달)(?![가-힣])"
)
_GENERIC_ANCHORS = frozenset(
    {
        "그리고",
        "또한",
        "또",
        "및",
        "과",
        "와",
        "알려주세요",
        "설명해주세요",
        "무엇",
        "뭐",
        "어떤",
        "확인",
        "방법",
    }
)
_FILLER = frozenset(
    {
        "어떻",
        "떻게",
        "어떤",
        "무엇",
        "무슨",
        "인가",
        "나요",
        "까요",
        "는지",
        "인지",
        "해야",
        "해요",
        "세요",
        "알려",
        "주세",
        "하는",
        "하기",
        "확인",
        "점검",
        "검토",
        "필요",
        "가능",
        "여부",
        "방법",
        "조건",
        "항목",
        "사항",
        "비교",
        "설명",
        "대해",
        "관련",
        "공사",
        "작업",
        "요청",
        "문의",
        "실제",
        "현장",
    }
)
_WORD_SUFFIX = re.compile(
    r"(?:으로부터|에서부터|까지는|에서는|에게서|으로는|이라면|라면|이라도|"
    r"부터|까지|에서|에게|에는|으로|처럼|만큼|와도|과도|이나|라도|"
    r"하고|이며|이나|랑|으로|은|는|을|를|이|가|의|와|과|에|도|만|로)$"
)
_REQUEST_WORD = re.compile(
    r"^(?:어떻|어떤|어느|무엇|무슨|뭐|뭘|몇|알려|설명|확인|점검|검토|"
    r"비교|실측|준비|필요|정해|정하|살펴|해야|할까|보려|볼까|"
    r"가능|되나요|되겠|있나요|인가|하나요|할지|방법|기준|항목|사항|"
    r"부탁|주세요|싶어|싶습|관련|대해|여부|먼저|미리|같이|함께|각각)"
)
_CONDITION_MARKER = re.compile(
    r"아니|아닌|아닙|않|말고|취소|철회|제외|그대로|유지|가정|만약|아마|(?:이|라|하|되)면|"
    r"같(?:아|아요|은데|습니다)|예정|계획|원하|싶|반드시|못|안\s*할"
)
_CONTEXT_STATEMENT = re.compile(
    r"(?:입니다|이에요|예요|있어요|있습니다|없어요|없습니다|"
    r"했어요|했습니다|됐어요|됐습니다|않아요|않습니다)\s*[.!。]?$"
)
_EXPLICIT_REQUEST = re.compile(
    r"[?？]$|(?:알려|설명해|확인해|비교해|정리해|말해|추천해|"
    r"검토해|보여|가르쳐)\s*(?:주세[요]|줘|주실래요|주시겠어요)\s*[.!。]?$"
)
_SCOPE_LABELS = (
    re.compile(r"목조|목재\s*(?:틀|스터드|샛기둥|골조)|나무\s*틀"),
    re.compile(r"경량\s*철골|철골|금속\s*(?:틀|스터드|샛기둥|골조)|스틸\s*스터드"),
    re.compile(r"(?<![A-Za-z0-9])(?:ABS|MDF|OSB|XPS|EPS|PF|PVC)(?![A-Za-z0-9])", re.IGNORECASE),
    re.compile(r"목재|원목|합판|금속|알루미늄|스테인리스|유리|아크릴|플라스틱"),
)
_RESTRICTION = re.compile(
    r"아닌|아니(?:라|고|에요|예요)|아닙니다|말고|취소|철회|제외|빼고|"
    r"하지\s*않|안\s*하기로|없던\s*걸로"
)
_EXCLUSIVE = re.compile(r"[가-힣A-Za-z0-9]+만\s+(?=[가-힣])")
_ACTION_NOUN = re.compile(r"^(?:교체|철거|설치|추가|변경|시공|수리|보수|작업|공사)$")
_OPEN_REQUEST = re.compile(
    r"무엇을|뭘|뭐를|어떤\s*(?:점|사항|조건|항목)|무슨\s*(?:점|사항|조건|항목)"
)
_CONFIRMED_CHECK = re.compile(r"확인했|점검했|정했|결정했|실측했|측정했")
_UNCERTAIN_CONDITION = re.compile(
    r"아마|가정|만약|모르|같(?:아|아요|은데|습니다)|일지도|(?:이|라|하)면"
)


class RequirementSubquestion(Subquestion):
    """요구의 출처는 반드시 이번 사용자 발화의 연속 인용이다."""

    request_quote: str


class RequirementPlan(QuestionPlan):
    subquestions: list[RequirementSubquestion]
    requirement_mode: bool = True
    analysis_fallback: bool = False
    analysis_rejected_count: int = 0


class RequirementItem(StrictModel):
    text: str
    request_quote: str
    subject: str
    intent: str
    queries: list[str]


class RequirementAnalysis(StrictModel):
    """모델 출력에는 요청 분석만 포함한다."""

    subquestions: list[RequirementItem]
    explicit_conditions: list[str]
    unknown_conditions: list[str]


def _unique(values: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(values))


def _families(subjects: Iterable[str]) -> set[str]:
    return {family(s) for s in subjects if s in _ALLOWED_SUBJECTS}


def _specific_families(text: str) -> set[str]:
    return _families(s for s in topics(text) if s not in CONTEXT_TOPICS)


def _allowed_history(request: ConsultInput, base: QuestionPlan) -> list[str]:
    """명시적인 새 주제나 취소에는 과거 사용자 요구를 되살리지 않는다."""
    current = request.question
    current_families = _specific_families(current)
    if (
        base.topic_shift
        or _NEW_SCOPE.search(current)
        or _CANCEL.search(current)
        or not (_REFERENCE.search(current) or not current_families)
    ):
        return []
    active = _families(base.subjects)
    prior: list[str] = []
    for m in reversed(request.history[-12:]):
        if m.role != "user":
            continue
        if _CANCEL.search(m.text) or _NEW_SCOPE.search(m.text):
            break
        found = _specific_families(m.text)
        if found:
            if current_families and found.isdisjoint(current_families):
                break
            if active - {"general"} and found.isdisjoint(active):
                break
        if not m.text.strip() or _INJECTION.search(m.text):
            continue
        prior.append(m.text[:4000])
        if len(prior) == 3:
            break
    return list(reversed(prior))


def _active_scope(question: str) -> str:
    """명시적인 취소 뒤 새 요청이 나오면 새 요청의 범위만 분석 대상으로 삼는다."""
    if _CANCEL.search(question):
        for marker in _NEW_SCOPE.finditer(question):
            if _CANCEL.search(question[: marker.start()]) and question[marker.end() :].strip():
                return question[marker.end() :]
    return question


def _context_families(request: ConsultInput, base: QuestionPlan, history: list[str]) -> set[str]:
    current = _families(topics(_active_scope(request.question)))
    # 기존 계획의 특수 감지(부착 하중, 판재 등)도 존중한다.
    allowed = set(current)
    if not (
        base.topic_shift or _NEW_SCOPE.search(request.question) or _CANCEL.search(request.question)
    ) and (current - CONTEXT_TOPICS or history):
        allowed |= _families(base.subjects) | _families(s.subject for s in base.subquestions)
    for text in history:
        allowed |= _specific_families(text)
    return allowed or {"general"}


def _safe_generated(text: str, limit: int) -> bool:
    return bool(
        text.strip()
        and len(text) <= limit
        and check.mask(text) == text
        and not check.URL.search(text)
        and not check.AI_ACTS.search(text)
        and not guard.BANNED.search(text)
        and not _INJECTION.search(text)
    )


def _tokens(text: str) -> set[str]:
    return {
        re.sub(r"\s|,", "", m.group()).casefold()
        for pattern in (_NUMBER_TOKEN, _NATIVE_NUMBER)
        for m in pattern.finditer(text)
    }


def _grounded_numbers(text: str, context: str) -> bool:
    return _tokens(text) <= _tokens(context)


def _scope_labels(text: str) -> set[str]:
    return {
        re.sub(r"\s+", "", m.group()).casefold()
        for pattern in _SCOPE_LABELS
        for m in pattern.finditer(text)
    }


def _grounded_scope(text: str, context: str) -> bool:
    # 검색 목적은 새 공법/제품을 실제 현장 조건으로 설정할 권한이 아니다.
    return _scope_labels(text) <= _scope_labels(context)


def _request_text(text: str, context: str, limit: int = 600) -> bool:
    if (
        not _safe_generated(text, limit)
        or "\n" in text
        or ";" in text
        or not _grounded_numbers(text, context)
        or not _grounded_scope(text, context)
        or _ASSERTION.search(text)
        or not _REQUEST_FORM.search(text.strip())
    ):
        return False
    # 한 분석 항목 안에 독립된 답변/단정 문장을 넣지 않는다.
    return not _CLAUSE_BREAK.search(text.strip().rstrip("?？"))


def _literal_anchor(quote: str, question: str) -> bool:
    compact = re.sub(r"[^가-힣A-Za-z0-9]", "", quote)
    return bool(
        len(compact) >= 2
        and compact not in _GENERIC_ANCHORS
        and quote == quote.strip()
        and len(quote) <= 4000
        and quote in question
        and not _INJECTION.search(quote)
        and check.mask(quote) == quote
    )


def _clause_spans(text: str) -> list[tuple[int, int]]:
    start = 0
    spans = []
    for match in _CLAUSE_BREAK.finditer(text):
        spans.append((start, match.end()))
        start = match.end()
    spans.append((start, len(text)))
    return spans


def _restricted_anchor(quote: str, question: str) -> bool:
    """부정·취소·한정이 있는 절을 잘라 긍정 범위로 바꾸지 않는다."""
    if question.count(quote) != 1:
        return False
    offset = question.index(quote)
    end = offset + len(quote)
    for a, b in _clause_spans(question):
        clause = question[a:b].strip()
        if end <= a or offset >= b or not clause:
            continue
        if (_RESTRICTION.search(clause) or _EXCLUSIVE.search(clause)) and (
            clause.rstrip(".!?？。;").strip() not in quote
        ):
            return False
    return True


def _excluded_units(text: str) -> list[tuple[str, ...]]:
    """명시적으로 제외된 바로 앞 대상/행위의 표면형만 추출한다."""
    excluded = []
    for a, b in _clause_spans(text):
        clause = text[a:b]
        start = 0
        for marker in _RESTRICTION.finditer(clause):
            prefix = clause[start : marker.start()]
            start = marker.end()
            words = re.findall(r"[가-힣A-Za-z0-9]+", prefix)
            if not words:
                continue
            last = _WORD_SUFFIX.sub("", words[-1])
            if not last:
                continue
            if _ACTION_NOUN.fullmatch(last) and len(words) > 1:
                target = _WORD_SUFFIX.sub("", words[-2])
                if target:
                    excluded.append((target, last))
            elif len(last) >= 2:
                excluded.append((last,))
    return excluded


def _preserves_restrictions(text: str, context: str) -> bool:
    # 정반대의 전제를 새 분석 항목/확장 질의에 넣지 않는다. 일부 단어가
    # 반복되더라도 같은 제한 표현이 유지되면 허용한다.
    own = set(_excluded_units(text))
    compact = re.sub(r"\s+", "", text)
    for unit in _excluded_units(context):
        if unit in own:
            continue
        if all(word in compact for word in unit):
            return False
    return True


def _content_grams(text: str) -> set[str]:
    return {
        word[i : i + 2]
        for word in re.findall(r"[가-힣A-Za-z0-9]+", text.casefold())
        for i in range(len(word) - 1)
    } - _FILLER


def _related(text: str, anchor: str, allowed: set[str]) -> bool:
    # 이 검사는 완전한 의미 검증이 아니라 무관한 항목의 명백한 유입만 막는다.
    # 새 분석 항목이 보조 부재라면 원래 상담 대상도 함께 나타내도록 요구한다.
    if _content_grams(text) & _content_grams(anchor):
        return True
    if (set(topics(text)) & set(topics(anchor))) - CONTEXT_TOPICS:
        return True
    return bool(_OPEN_REQUEST.search(anchor) and _specific_families(text) & allowed)


def _query_list(
    text: str,
    raw: Iterable[str],
    context: str,
    allowed: set[str],
    policy_intents: set[str],
    restriction_context: str,
) -> list[str]:
    queries = [text[:500]]
    for value in raw:
        q = value.strip()
        if (
            not _safe_generated(q, 500)
            or not _grounded_numbers(q, context)
            or not _grounded_scope(q, context)
            or not _preserves_restrictions(q, restriction_context)
            or _ASSERTION.search(q)
            or "\n" in q
            or (set(goals(q)) & _POLICY_INTENTS) - policy_intents
        ):
            continue
        found = _specific_families(q)
        if found and found.isdisjoint(allowed):
            continue
        if not _related(q, text, allowed):
            continue
        queries.append(q)
        if len(_unique(queries)) >= _MAX_QUERIES:
            break
    expanded = expansion(text)
    if (
        _safe_generated(expanded, 500)
        and _grounded_numbers(expanded, context)
        and _grounded_scope(expanded, context)
        and _preserves_restrictions(expanded, restriction_context)
        and not ((set(goals(expanded)) & _POLICY_INTENTS) - policy_intents)
    ):
        queries.append(expanded)
    return _unique(queries)[:_MAX_QUERIES]


def _fallback_sub(request: ConsultInput, sub: Subquestion) -> RequirementSubquestion:
    # 기준 분석이 접속사를 분리해도 실제 인용만 사용한다.
    text = sub.text.strip()
    quote = text if text and text in request.question else request.question.strip()
    return RequirementSubquestion(
        id=sub.id,
        text=text or quote,
        subject=sub.subject,
        intent=sub.intent,
        queries=_unique([text or quote, *sub.queries])[:_MAX_QUERIES],
        request_quote=quote,
    )


def _base_requirements(request: ConsultInput, base: QuestionPlan) -> list[RequirementSubquestion]:
    result = []
    seen = set()
    question = request.question
    active = _active_scope(question)
    baseline = base.subquestions
    if active != question:
        # 취소된 대상은 새 요청의 fallback 검색 대상이 아니다.
        # 원문 전체와 취소 조건은 plan에 그대로 보존하고 새 절의
        # 대상·목적만 이전 상담 상태 없이 다시 판별한다.
        prefix = question[: len(question) - len(active)]
        clauses = [prefix[a:b].strip() for a, b in _clause_spans(prefix)]
        cancelled = {i for i, clause in enumerate(clauses) if _CANCEL.search(clause)}
        for i in tuple(cancelled):
            if i and _REFERENCE.search(clauses[i]):
                cancelled.add(i - 1)
        parts = [
            clause
            for i, clause in enumerate(clauses)
            if i not in cancelled and _EXPLICIT_REQUEST.search(clause)
        ] + [active.strip()]
        baseline = [
            sub
            for part in parts
            for sub in deterministic_plan(ConsultInput(question=part)).subquestions
        ]
    for sub in baseline:
        item = _fallback_sub(request, sub)
        key = (item.request_quote, family(item.subject), item.intent)
        if key not in seen:
            seen.add(key)
            result.append(item)
    # 기준 분해의 절 상한 때문에 뒤쪽의 독립 요청이 누락될 수 있다.
    # 실제 기준 anchor가 끝난 뒤의 명시 요청만 같은 기준 분석으로 복원한다.
    if result and len(baseline) >= 12:
        end = max(question.rfind(s.request_quote) + len(s.request_quote) for s in result)
        for a, b in _clause_spans(question):
            clause = question[a:b].strip()
            if a < end or not _EXPLICIT_REQUEST.search(clause):
                continue
            tail = deterministic_plan(ConsultInput(question=clause))
            for sub in tail.subquestions:
                item = _fallback_sub(request, sub)
                key = (item.request_quote, family(item.subject), item.intent)
                if key not in seen:
                    seen.add(key)
                    result.append(item)
    if not result:
        quote = request.question.strip()
        result.append(
            RequirementSubquestion(
                id="",
                text=quote,
                subject=base.subjects[0] if base.subjects else "general",
                intent=base.operation if base.operation in _ALLOWED_INTENTS else "method",
                queries=[quote],
                request_quote=quote,
            )
        )
    return result


def _request_terms(text: str) -> set[str]:
    """대체 시 지워서는 안 되는 명시 명사·표기. 의미 동일성 판정은 아니다."""
    # 앞의 독립 조건 문장은 request_quote로 보존한다. 실제 문의의
    # 마지막 절에서 명시한 대상·항목은 요구 text에도 남아야 한다.
    clauses = []
    start = 0
    for match in _CLAUSE_BREAK.finditer(text):
        clauses.append(text[start : match.end()].strip())
        start = match.end()
    clauses.append(text[start:].strip())
    # 하나의 기준 요구 안에 여러 독립 요청문이 포함되기도 한다.
    # 문장부호가 다른 요청까지 마지막 질문으로 덮어쓰지 않는다.
    explicit = [clause for clause in clauses if _EXPLICIT_REQUEST.search(clause)]
    clause = " ".join(explicit) if explicit else text
    terms = set()
    for word in re.findall(r"[가-힣A-Za-z0-9]+", clause.casefold()):
        if len(word) < 2 or _REQUEST_WORD.match(word):
            continue
        stripped = _WORD_SUFFIX.sub("", word)
        word = stripped if len(stripped) >= 2 else word
        if _REQUEST_WORD.match(word) or word in {"그럼", "그것", "그건", "이것", "공사", "작업"}:
            continue
        terms.add(word)
    return terms


def _literal_conditions(
    request: ConsultInput, base: QuestionPlan, draft: RequirementAnalysis | None
) -> list[str]:
    result = list(base.explicit_conditions)
    # 부분 인용으로 부정·가정·취소의 뜻을 바꾸지 않도록 같은 원문 절
    # 전체를 보존한다. 이 필드는 상담 범위이며 확정 사실 갱신이 아니다.
    spans = _clause_spans(request.question)
    # 원문의 제약·취소·가정 조건은 모델이 빼더라도 독립 조건 절로
    # 유지한다. 문장 전체를 보존해 불확실성을 확정 사실로 바꾸지 않는다.
    for a, b in spans:
        complete = request.question[a:b].strip()
        if (
            _CONDITION_MARKER.search(complete) or _CONTEXT_STATEMENT.search(complete)
        ) and _safe_generated(complete, 600):
            result.append(complete)
    for quote in draft.explicit_conditions[:_MAX_DRAFT_ITEMS] if draft else []:
        if not _literal_anchor(quote, request.question):
            continue
        offset = request.question.find(quote)
        if request.question.count(quote) != 1:
            continue
        for a, b in spans:
            if a <= offset and offset + len(quote) <= b:
                complete = request.question[a:b].strip()
                if _safe_generated(complete, 600):
                    result.append(complete)
                break
    return _unique(result)[:_MAX_CONDITIONS]


def _unknown_conditions(
    request: ConsultInput,
    base: QuestionPlan,
    draft: RequirementAnalysis | None,
    history: list[str],
) -> list[str]:
    result = list(base.unknown_conditions)
    if draft is None:
        return _unique(result)
    context = _active_scope(request.question)
    related_context = "\n".join([context, *history])
    allowed = _context_families(request, base, history)
    for condition in draft.unknown_conditions[:_MAX_DRAFT_ITEMS]:
        text = condition.strip()
        if not _request_text(text, context, 200):
            continue
        if not _preserves_restrictions(text, "\n".join([request.question, *history])):
            continue
        found = _specific_families(text)
        if found and found.isdisjoint(allowed):
            continue
        if not _related(text, related_context, allowed):
            continue
        terms = _request_terms(text)
        if terms and any(
            terms <= _request_terms(clause)
            and not _UNCERTAIN_CONDITION.search(clause)
            and (
                _CONFIRMED_CHECK.search(clause)
                or (_CONTEXT_STATEMENT.search(clause) and _tokens(clause))
            )
            for a, b in _clause_spans(context)
            if (clause := context[a:b].strip())
        ):
            continue
        result.append(text)
    return _unique(result)[:_MAX_CONDITIONS]
