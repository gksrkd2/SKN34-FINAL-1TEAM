"""검색 결과와 주장 검증. 모델 검증 결과도 결정적 검사를 우회하지 못한다."""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass

from app.agent.v3 import check
from app.knowledge import bm25
from app.v2 import guard

from ..topics import CONTEXT_TOPICS, topics
from .schemas import (
    Claim,
    ClaimReview,
    ConsultationState,
    EvidenceItem,
    EvidenceMatch,
    GenerationDraft,
    KnowledgeIndex,
    QuestionPlan,
    SearchResult,
    Subquestion,
    VerificationReport,
)
from .state import family
from .understanding import risks

_SHA = re.compile(r"[0-9a-f]{64}", re.IGNORECASE)
_INJECTION = re.compile(
    r"시스템\s*(?:프롬프트|지시문)|ignore\s+(?:all|previous)|"
    r"developer\s+message|개발자\s*지시|이전\s*지시.{0,12}무시",
    re.IGNORECASE,
)
_APPROVAL = re.compile(
    r"무조건|절대\s*안전|완전히\s*안전|확실히\s*안전|"
    r"문제(?:가|는)?\s*없(?:어요|습니다|다|죠|음|으니)|"
    r"(?:그대로|그냥|마음대로|혼자|직접)\s*(?:뜯|철거|잘라|절단|뚫|설치)|"
    r"안전(?:해요|합니다|하다|하니)|(?:보강|검사|확인|허가|신고)(?:가|는)?\s*"
    r"필요\s*없(?:어요|습니다|다|음)|"
    r"(?:해|하셔도|해도|하면)\s*(?:돼요|됩니다|괜찮아요)|"
    r"(?:하자|원인)(?:가|는)?\s*(?:확실|확정)|"
    r"(?:내력벽|비내력벽)(?:이|은)?\s*(?:맞아요|입니다|아니에요)"
)
_PREDICATE_NEGATION = re.compile(
    r"지\s*(?:않|말|마|못)|(?:하면|해서는|해선|해도)\s*안\s*(?:돼|되|됩)|"
    r"아니(?:다|에요|라고|라|며|고|죠)|아닙니다|금지|불가|"
    r"없(?:다|어요|습니다|죠|으므로|으며|으니)|"
    r"(?<![가-힣])(?:안|못)\s+(?=[가-힣])"
)
# 승인 표현의 바로 뒤에 있는 부정·금지 술어만 적용한다.
# '직접 철거하지 마세요'처럼 금지 자체를 승인으로 오인하지 않는다.
_DENIED_ACTION = re.compile(
    r"^\s*(?:하)?지(?:는|도)?\s*(?:않|말|마|못)|"
    r"^\s*(?:하(?:면|셔도)|해도|해서는|해선|어도|으면)\s*안\s*(?:되|돼|됩)"
)
_DENIED_JUDGMENT = re.compile(
    r"^\s*(?:(?:안전하|괜찮|가능하|해도\s*된|해도\s*괜찮|"
    r"하셔도\s*된|하면\s*된|하)(?:다|다고|다는|다고는|다고도)?\s*)?"
    r"(?:다(?:고|는)|라(?:고|는)|고|는\s*것(?:으로)?|다고는)?\s*"
    r"(?:단정|확정|판단|보장|말|생각|볼|믿)\s*"
    r"(?:하|할|해|해서|해서는|해선|하지|할\s*수|할\s*수는|할\s*수도|"
    r"할\s*근거가|하지는|할\s*수가|수|수는|수도|수가)?\s*"
    r"(?:지\s*)?(?:않|못|없|말|마|안\s*(?:되|돼|됩))"
)
_COORDINATED_DENIAL = re.compile(
    r"^\s*(?:하)?(?:거나|어|여)\s+"
    r"(?P<actions>[가-힣\s·]{1,32}?)지\s*(?:않|말|마|못)"
)
_AFFIRMATIVE_ACTION = re.compile(
    r"돼|되(?:고|며|는|다|죠|어|지만)|됩니다|가능|안전|괜찮|좋(?:다|아|고)|"
    r"권장|해야|지만|반면|그런데|더라도"
)
_CONDITION_EXPRESSION = re.compile(
    r"경우|조건에|범위에|범위에서|공법에서|시방에서|한해|한하여|한정|"
    r"에\s*따라|에\s*맞(?:추|춰|게)|(?:라|이|하|되|있|없)면|"
    r"(?:할|하는|된|인)\s*때|(?:하기|되기|시공|설치|철거|교체|적용|작업)\s*전|"
    r"확인(?:한|하기)\s*(?:뒤|후|전)|확인되지\s*않|확인할\s*수\s*없|"
    r"달라|다르|단정.{0,12}(?:않|못|없)|확정.{0,12}(?:않|못|없)|"
    r"보장.{0,12}(?:않|못|없)|제외|금지"
)
_ORDER_DURATION_DETAIL = re.compile(
    r"며칠|몇\s*(?:일|시간|주|개월|년)|얼마나\s*(?:걸|소요)|"
    r"(?:공사|시공)\s*기간|소요\s*시간|정확한\s*(?:기간|일정|일수)"
)
_DURATION_RELEVANT_CLAIM = re.compile(r"기다리|대기|건조|양생|말리|마르|시간|기간|소요")
_WOOD_BEFORE_FINISH_PATTERNS = tuple(
    re.compile(pattern)
    for pattern in (
        r"목공.{0,60}(?:도배|마감).{0,25}(?:전(?:에)?|먼저|끝내|마치|완료)",
        r"목공.{0,45}(?:먼저|선행).{0,35}(?:도배|마감)",
        r"(?:도배|마감).{0,45}목공.{0,25}(?:준비된|준비한|끝낸|마친|완료된)\s*뒤",
        r"목공.{0,45}마감.{0,45}(?:바탕|목공).{0,25}(?:준비된|준비한)\s*뒤",
        r"(?:몰딩|바탕\s*보수|교체).{0,45}도배.{0,25}(?:보다\s*먼저|전(?:에)?|먼저|끝내|마치)",
    )
)
_EXPLICIT_ORDER_SCOPE = re.compile(
    r"(?P<scope>[^,;.!?。]{1,60}?(?:함께\s*진행할\s*때(?:는|에는)?|함께\s*한다면|"
    r"함께\s*진행하는\s*경우(?:에는)?|(?:교체|시공|설치|보수)한다면|"
    r"(?:교체|시공|설치|보수)하는\s*경우(?:에는)?))"
)
_CHECK_ACTION = re.compile(
    r"(?:확인|검토|점검|실측|협의|대조)(?:하|해|합|받|이\s*필요|가\s*필요|해야|할)"
)
# 서로 다른 적용 범위·선택지를 명시적으로 구별하는 문장도 조건을 설명한다.
# 단순히 '비교하세요'라는 지시만 있는 경우는 제외한다.
_SCOPE_COMPARISON = re.compile(r"(?:구분|비교)(?:하|해|합|할|해야)")
_SCOPE_ALTERNATIVES = re.compile(
    r"(?:과|와|하고|및)\s+[가-힣A-Za-z]|(?:만|까지|포함|제외)\s*[가-힣]|"
    r"각각|서로|별도|다른|차이"
)
# 결정·시공 지시와 달리 구체적인 항목을 상대방과 조율하는 표현은
# 확정 전 적용 조건을 맞추라는 안내가 될 수 있다.
_SCOPE_ALIGNMENT = re.compile(
    r"(?:맞추(?:세요|어야|기로|는지|기|고|어)|맞춰(?:야|주세요|서|요)|"
    r"(?:조율|합의)(?:하|해|합|할|해야))"
)
_ALIGNMENT_PARTNER = re.compile(r"[가-힣A-Za-z]+(?:와|과|하고)\s*(?:미리\s*|함께\s*)?$")
_NUM = re.compile(
    r"\d+(?:,\d{3})*(?:\.\d+)?(?:\s*(?:[~–—-])\s*\d+(?:\.\d+)?)?"
    r"\s*(?:억\s*원|만\s*원|천\s*원|원|만원|억|퍼센트|%|mm|cm|kg|kN|"
    r"㎡|m²|m2|m|평|시간|분|초|일|주|개월|년|월|층|장|짝|개|명|인|품|"
    r"회|겹|P|T|dB|배)?",
    re.IGNORECASE,
)
# E0 같은 문자+숫자 식별 표기는 숫자 단독이나 수치 단위와 구분한다.
# 허용되는 것은 인용 본문에 실제 있는 동일 토큰뿐이다.
_ALNUM_LABEL = re.compile(
    r"(?<![A-Za-z0-9])(?=[A-Za-z0-9]*\d)[A-Za-z][A-Za-z0-9]{1,31}(?![A-Za-z0-9])"
)
_FINANCIAL = re.compile(
    r"\d[\d,.]*\s*(?:억|천만|백만|만|천)?\s*원|"
    r"(?:[일이삼사오육칠팔구십백천만억]+|수백|수천)\s*원|"
    r"\d[\d,.]*\s*(?:만원|억원)|\d[\d,.]*\s*(?:달러|USD|KRW)"
)
_DURATION = re.compile(
    r"\d+(?:\.\d+)?\s*(?:~\s*\d+(?:\.\d+)?\s*)?"
    r"(?:일|주일|주|개월|년|시간|분|초)(?![가-힣])|"
    r"하루|이틀|사흘|나흘|닷새|엿새|열흘|일주일|반나절|"
    r"(?:한|두|세|네|몇|서너|한두|열|십[일이삼사오육칠팔구]?)\s*"
    r"(?:달|주일|주|개월|시간|년|일)"
)
_DATE = re.compile(r"\d{4}\s*[-./년]\s*\d{1,2}\s*[-./월]\s*\d{1,2}|\d{1,2}\s*월\s*\d{1,2}\s*일")
_NATIVE_QUANTITY = re.compile(
    r"(?<![가-힣])(?!(?:천장|일인칭|이인칭))(?:한|두|세|네|다섯|여섯|일곱|여덟|아홉|열|수십|수백|"
    r"[일이삼사오육칠팔구]?[십백천])\s*(?:장|짝|개|명|인|품|평|겹|회|미터|센티미터|밀리미터)"
)
_QUANTITY = re.compile(
    r"\d+(?:\.\d+)?\s*(?:개|장|짝|품|명|인|평|㎡|m²|m2)(?![가-힣])", re.IGNORECASE
)
# 수량의 계산·산정과, 인용 근거가 특정 개수만으로는 판단할 수 없다고
# 제한하는 표현을 분리한다. 값·단위와 제한 술어가 양쪽에 있어야 한다.
_LIMIT_COUNT = re.compile(
    r"(?<![가-힣A-Za-z0-9.,])(?:한|두|세|네|다섯|여섯|일곱|여덟|아홉|열|"
    r"[1-9]\d{0,3})\s*(?:장|짝|개|겹|회)(?=\s|만|의)"
)
_COUNT_ONLY = re.compile(
    r"^\s*(?:의\s+[가-힣A-Za-z·\s]{1,30}?)?만\s*"
    r"(?:으로(?:는|도)?|보고(?:는)?|가지고(?:는)?)\s*"
)
_LIMIT_DENIAL = re.compile(
    r"(?:판단|단정|확정|보장|입증|증명|충족|확인|대체|충분|결정)"
    r"(?:하|되|할|될|하는|되는|한|된|하기|되기)?"
    r"(?:\s*(?:것은|것이|수(?:는|도)?|근거가))?\s*"
    r"(?:지\s*)?(?:없(?:다|어요|습니다)|아니(?:다|에요)|아닙니다|"
    r"않(?:는다|다|아요|습니다)|못(?:한다|해요|합니다)|어렵(?:다|습니다|어요))\s*$"
)
_LIMIT_CLAUSE_BOUNDARY = re.compile(r"[.!?。,;\n]|하지만|그러나|다만|반면|그런데")
_LIMIT_CONJUNCTION = re.compile(
    r"(?:하|되|있|없|맞|받|쓰|붙이|달|충분하|가능하)(?:고|며|지만)(?=\s)"
)
_CALC_WORDS = re.compile(r"계산하면|계산한|합계는|총\s*(?:금액|비용|수량|필요|면적)|필요한\s*수량")
_UNSAFE_STATUS = re.compile(
    r"unreviewed|unverified|rejected|invalid|blocked|excluded|historical", re.IGNORECASE
)
_SCOPE_NEGATION = re.compile(r"비교|차이|아닌|별개|다른|구분|적용.{0,10}(?:아니|않|금지|안\s*되)")
_CLAUSE = re.compile(r"(?<=[.!?。])\s+|[\n;]+")
_QUESTIONS = re.compile(r"무엇|뭐|어떤|어느|어디|얼마|몇|있나요|인가요|인지|알려|확인|맞나요")
_STOP = set(
    bm25.grams(
        "있어요 있습니다 없어요 없습니다 하는 것이 해야 합니다 때문에 경우 해당 "
        "확인하고 확인하세요 참고하세요 고객 현장 시공 공사 사용 작업 조건 기준"
    )
)
# 코드가 검사한 제한 안내. 사실·수치·진단이나 시공 지시를 만들지 않는다.
SAFETY_NOTICE = "안전과 관련된 사항은 현장 상태와 적용 기준을 확인하기 전 시공 가능 여부를 확정하지 마세요. 관련 전문 업체의 확인을 먼저 받으세요."
_SAFETY_NOTICES = {
    "structure": "벽의 내력 여부와 도면을 확인하기 전 임의로 벽이나 구조 부재를 철거·절단하지 마세요. 구조 전문가와 관리주체에 확인하세요.",
    "fire": "방화구획이나 내화·소방시설을 임의 변경하지 마세요. 해당 공법의 성능과 적용 기준을 소방·건축 전문가에게 확인하세요.",
    "escape": "대피용 경량칸막이와 피난시설을 가로막거나 훼손하지 마세요. 관리주체와 피난 경로를 확인하세요.",
    "load": "설치할 부위의 지지 구조·허용 하중·고정 방식을 확인하기 전 임의로 설치하지 마세요. 현장 전문가에게 확인하세요.",
    "asbestos": "석면이 의심되는 자재를 임의로 절단하거나 철거하지 마세요. 적격 조사·처리 전문기관에 확인하세요.",
    "moisture": "누수·결로의 원인을 확인하기 전 손상 부위를 덮어 보수를 끝내지 마세요. 현장 전문가의 원인 점검을 받으세요.",
    "falling": "처지거나 떨어질 위험이 있는 천장 아래에서 작업하지 마세요. 현장 접근을 줄이고 전문가의 지지 상태 확인을 받으세요.",
    "electric": "전선과 전기 설비를 임의로 절단하거나 변경하지 마세요. 전기 전문가에게 안전한 작업 범위를 확인하세요.",
    "fastener": "부재의 역할과 허용 가공 범위를 확인하기 전 구멍을 뚫거나 절단하지 마세요. 구조·설비 전문가에게 확인하세요.",
}
_RISK_ALIASES = {"sprinkler": "fire", "ceiling_defect": "falling"}


def safety_notices(risk_flags: list[str]) -> list[str]:
    """검증된 주장 유무와 관계없이 위험 유형별 제한 안내를 보존한다."""
    if not risk_flags:
        return []
    flags = dict.fromkeys(_RISK_ALIASES.get(x, x) for x in risk_flags)
    return [SAFETY_NOTICE, *[_SAFETY_NOTICES[x] for x in flags if x in _SAFETY_NOTICES]]


@dataclass
class Validated:
    claims: list[Claim]
    accepted_indices: list[int]
    missing: set[str]
    issues: list[str]


def evidence_text(item: EvidenceItem) -> str:
    if item.source_type == "reviewed_claim":
        return item.reviewed_claim
    if item.source_type == "original":
        return item.original_excerpt
    return ""


def _usable_evidence(item: EvidenceItem) -> bool:
    if not evidence_text(item).strip():
        return False
    if item.source_type == "reviewed_claim":
        return item.review_status in {
            "author_checked",
            "ok",
            "verified",
            "verified_summary_identity",
        }
    if item.source_type == "original":
        return bool(item.review_status and not _UNSAFE_STATUS.search(item.review_status))
    return False


def canonical_matches(
    result: SearchResult,
    kb: KnowledgeIndex,
    plan: QuestionPlan,
    limit: int,
) -> tuple[list[EvidenceMatch], list[str]]:
    """전달된 근거와 색인의 실제 근거를 대조하고 비승인/다른 질문 후보를 제거."""
    allowed = {s.id for s in plan.subquestions}
    out: dict[str, EvidenceMatch] = {}
    issues: list[str] = []
    for m in result.matches:
        e = m.evidence
        if e.source_type == "background" or m.support == "background":
            # 검색기는 참고용 후보도 반환할 수 있다. 모델 근거로 넘기지 않는다.
            continue
        actual = kb.get(e.id)
        if (
            actual is None
            or actual.model_dump() != e.model_dump()
            or not actual.stable_rid
            or not actual.doc_id
            or not _SHA.fullmatch(actual.source_sha)
        ):
            issues.append("evidence_identity_mismatch")
            continue
        if not _usable_evidence(actual):
            issues.append("evidence_not_directly_usable")
            continue
        if actual.related_refs and any(
            (linked := kb.get(ref)) is None
            or not linked.stable_rid
            or not linked.doc_id
            or not _SHA.fullmatch(linked.source_sha)
            for ref in actual.related_refs
        ):
            issues.append("evidence_provenance_missing")
            continue
        ids = list(dict.fromkeys(x for x in m.subquestion_ids if x in allowed))
        if not ids or not math.isfinite(m.score):
            issues.append("evidence_subquestion_mismatch")
            continue
        match = m.model_copy(update={"evidence": actual, "subquestion_ids": ids})
        old = out.get(e.id)
        if old:
            support = "conditional" if "conditional" in {old.support, match.support} else "direct"
            match = match.model_copy(
                update={
                    "subquestion_ids": list(dict.fromkeys([*old.subquestion_ids, *ids])),
                    "score": max(old.score, match.score),
                    "support": support,
                }
            )
        out[e.id] = match
    # 질문별 최소 후보를 먼저 살리고 전체 상한을 적용한다.
    ranked = sorted(out.values(), key=lambda x: (-x.score, x.evidence.id))
    selected: dict[str, EvidenceMatch] = {}
    for s in plan.subquestions:
        if len(selected) >= limit:
            break
        hit = next((m for m in ranked if s.id in m.subquestion_ids), None)
        if hit:
            selected[hit.evidence.id] = hit
    for m in ranked:
        if len(selected) >= limit:
            break
        selected[m.evidence.id] = m
    return list(selected.values()), issues


def merge_matches(
    first: list[EvidenceMatch],
    second: list[EvidenceMatch],
    kb: KnowledgeIndex,
    plan: QuestionPlan,
    limit: int,
) -> tuple[list[EvidenceMatch], list[str]]:
    return canonical_matches(
        SearchResult(matches=[*first, *second], mode="combined"), kb, plan, limit
    )


def _grams(text: str) -> set[str]:
    return {g for g in bm25.grams(text) if len(g) > 1} - _STOP


def _coverage(text: str, source: str) -> float:
    want, have = _grams(text), _grams(source)
    return len(want & have) / max(1, len(want))


def _norm(text: str) -> str:
    return re.sub(r"[\s,]", "", unicodedata.normalize("NFKC", text).casefold())


def _sentences(text: str) -> list[str]:
    return [x.strip() for x in _CLAUSE.split(text) if x.strip()]


def _quote_key(text: str) -> str:
    # 내용·부정·숫자·단위·문장부호를 변경하지 않고 공백과 문자 조합만 정리한다.
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text)).strip()


def _extractive_support(text: str, chosen: list[EvidenceMatch]) -> bool:
    """직접 생성은 인용된 근거의 온전한 본문 단위만 승인한다.

    여러 문장 중 부분 문자열을 고르면 앞뒤 적용 조건이 누락될 수 있다.
    자연어 요약과 의역의 의미 판단은 별도 검토 경로에서 한다.
    """
    return _quote_key(text) == _quote_key(" ".join(evidence_text(m.evidence) for m in chosen))


def _approval_negated(sentence: str, match: re.Match) -> bool:
    # 부정이 다른 절에 있다는 이유만으로 앞 절의 위험 승인을 허용하지 않는다.
    suffix = re.split(r"[,;.!?。]|하지만|그러나|다만", sentence[match.end() :], maxsplit=1)[0]
    if _DENIED_ACTION.match(suffix) or _DENIED_JUDGMENT.match(suffix):
        return True
    coordinated = _COORDINATED_DENIAL.match(suffix)
    return bool(coordinated and not _AFFIRMATIVE_ACTION.search(coordinated["actions"]))


def _condition_expressed(text: str, applicability: str) -> bool:
    literal = _quote_key(applicability)
    if len(literal) >= 2 and literal in _quote_key(text):
        return True
    for sentence in _sentences(text):
        if _CONDITION_EXPRESSION.search(sentence):
            return True
        # '확인하세요' 한 문장만 붙이는 것으로 적용 범위를 표현했다고 보지 않는다.
        for match in _CHECK_ACTION.finditer(sentence):
            if _grams(sentence[: match.start()]):
                return True
        # 조건 없는 기술 수치 뒤에 무관한 비교 지시를 붙이는 것으로
        # 수치의 적용 범위를 표현했다고 보지 않는다.
        if not _NUM.search(text):
            for match in _SCOPE_COMPARISON.finditer(sentence):
                prefix = sentence[: match.start()]
                if _grams(prefix) and _SCOPE_ALTERNATIVES.search(prefix):
                    return True
            for match in _SCOPE_ALIGNMENT.finditer(sentence):
                prefix = sentence[: match.start()]
                partner = _ALIGNMENT_PARTNER.search(prefix)
                if partner is not None and _grams(prefix[: partner.start()]):
                    return True
    return False


def _reviewed_term_definition(
    text: str,
    sub: Subquestion,
    plan: QuestionPlan,
    chosen: list[EvidenceMatch],
    *,
    require_review: bool,
) -> bool:
    """검토된 단일 용어 정의의 의역은 시공 조건을 덧붙이지 않고 허용한다."""
    if (
        not require_review
        or sub.intent != "meaning"
        or plan.risk_flags
        or len(chosen) != 1
        or len(_sentences(text)) != 1
        or _NUM.search(text)
        or risks(sub.text)
        or risks(text)
    ):
        return False
    match = chosen[0]
    source = match.evidence
    if (
        match.support != "conditional"
        or source.source_type != "reviewed_claim"
        or source.review_status != "author_checked"
        or not source.doc_id.startswith("mokgong.term.")
        or set(source.exclusions)
        - {
            "검토된 문장 범위만 사용; 원문 인용 허가를 뜻하지 않음",
            "현장 조건·수치·안전 확정으로 확대하지 않음",
        }
    ):
        return False
    reviewed = evidence_text(source)
    return _coverage(text, reviewed) >= 0.8


def _expresses_wood_before_finish(text: str, *, require_wallpaper: bool = False) -> bool:
    normalized = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text))
    if require_wallpaper and not any(term in normalized for term in ("도배", "마감")):
        return False
    return any(pattern.search(normalized) for pattern in _WOOD_BEFORE_FINISH_PATTERNS)


def _single_contextual_wood_dobae_order_id(plan: QuestionPlan) -> str | None:
    """단일 목공·도배 순서 요청만 verifier 누락 보정 후보로 인정한다."""
    if len(plan.subquestions) != 1:
        return None
    sub = plan.subquestions[0]
    if sub.intent != "order" or sub.subject not in {"general", "molding"}:
        return None
    if "함께 언급된 공종 문맥: 도배" not in plan.explicit_conditions:
        return None
    quote = sub.request_quote or sub.text
    if _ORDER_DURATION_DETAIL.search(quote):
        return None
    atoms = list(getattr(plan, "atoms", ()))
    requests = [
        atom
        for atom in atoms
        if atom.subquestion_id == sub.id and atom.kind == "request" and atom.relation == "root"
    ]
    facets = [
        atom
        for atom in atoms
        if atom.subquestion_id == sub.id and atom.kind == "facet" and atom.relation == "requires"
    ]
    if (
        len(atoms) != 2
        or len(requests) != 1
        or len(facets) != 1
        or requests[0].request_quote != quote
        or facets[0].request_quote != quote
    ):
        return None
    return sub.id


def _expressed_order_applicability(text: str) -> str:
    match = _EXPLICIT_ORDER_SCOPE.search(text)
    return match.group("scope").strip() if match is not None else ""


def _normalise_single_order_applicability(
    draft: GenerationDraft, plan: QuestionPlan
) -> GenerationDraft:
    """단일 목공·도배 순서 claim의 빈 적용 범위만 본문에서 그대로 채운다."""
    subquestion_id = _single_contextual_wood_dobae_order_id(plan)
    if subquestion_id is None:
        return draft
    claims = []
    changed = False
    for claim in draft.claims:
        if (
            claim.subquestion_id == subquestion_id
            and claim.status == "conditional"
            and not claim.applicability.strip()
            and _expresses_wood_before_finish(claim.text, require_wallpaper=True)
        ):
            applicability = _expressed_order_applicability(claim.text)
            if applicability:
                claim = claim.model_copy(update={"applicability": applicability})
                changed = True
        claims.append(claim)
    return draft.model_copy(update={"claims": claims}) if changed else draft


def _supported_single_wood_dobae_order(
    draft: GenerationDraft,
    plan: QuestionPlan,
    matches: dict[str, EvidenceMatch],
    accepted_indices: list[int],
) -> str | None:
    """승인된 주장과 인용 근거가 같은 단일 목공·도배 순서를 직접 표현할 때만 반환."""
    subquestion_id = _single_contextual_wood_dobae_order_id(plan)
    if subquestion_id is None:
        return None
    for index in accepted_indices:
        claim = draft.claims[index]
        if claim.subquestion_id != subquestion_id or not _expresses_wood_before_finish(
            claim.text, require_wallpaper=True
        ):
            continue
        for evidence_id in claim.evidence_ids:
            match = matches.get(evidence_id)
            if (
                match is not None
                and match.support in {"direct", "conditional"}
                and _usable_evidence(match.evidence)
                and _expresses_wood_before_finish(evidence_text(match.evidence))
            ):
                return subquestion_id
    return None


def _readonly_text(state: ConsultationState, subject: str) -> str:
    return "\n".join(
        f"{f.key}: {f.value}"
        for f in state.confirmed_facts
        if f.source == "readonly" and family(f.subject) == family(subject)
    )


def _inside_label(number: re.Match, labels: list[re.Match]) -> bool:
    # 식별 토큰 밖의 단위까지 소비한 경우에는 예외를 적용하지 않는다.
    end = number.start() + len(number.group().rstrip())
    return any(label.start() < number.start() and end <= label.end() for label in labels)


def _numbers_outside_labels(text: str) -> set[str]:
    labels = list(_ALNUM_LABEL.finditer(text))
    return {_norm(m.group()) for m in _NUM.finditer(text) if not _inside_label(m, labels)}


def _limited_count_mentions(text: str) -> list[re.Match]:
    """문장 안에서 해당 개수만으로 판단·보장할 수 없다는 제한만 찾는다."""
    mentions = []
    for count in _LIMIT_COUNT.finditer(text):
        clause = _LIMIT_CLAUSE_BOUNDARY.split(text[count.end() :], maxsplit=1)[0]
        limiter = _COUNT_ONLY.match(clause)
        if limiter is None:
            continue
        predicate = clause[limiter.end() :]
        denial = _LIMIT_DENIAL.search(predicate)
        if denial is None or _LIMIT_CONJUNCTION.search(predicate[: denial.start()]):
            continue
        mentions.append(count)
    return mentions


def _same_count_span(number: re.Match, counts: list[re.Match]) -> bool:
    return any(
        number.start() == count.start()
        and number.start() + len(number.group().rstrip()) == count.end()
        for count in counts
    )


def _numeric_issue(text: str, source: str, readonly: str, status: str) -> str | None:
    text = unicodedata.normalize("NFKC", text)
    source = unicodedata.normalize("NFKC", source)
    readonly = unicodedata.normalize("NFKC", readonly)
    readonly_numbers = _numbers_outside_labels(readonly)
    source_numbers = _numbers_outside_labels(source)
    source_labels = {m.group() for m in _ALNUM_LABEL.finditer(source)}
    labels = [m for m in _ALNUM_LABEL.finditer(text) if m.group() in source_labels]
    # 동일한 제한형 개수가 실제 인용 본문에도 있는 조건부 주장만 예외다.
    # 사용자 입력이나 긍정 의미 검토를 숫자의 출처로 사용하지 않는다.
    limited_counts = []
    if status == "conditional":
        source_limits = {_norm(m.group()) for m in _limited_count_mentions(source)}
        limited_counts = [
            m for m in _limited_count_mentions(text) if _norm(m.group()) in source_limits
        ]
    # 고객 공사 수량·금액·기간·날짜는 읽기 전용 계산 결과의 실제 표기만 허용.
    for pattern in (_FINANCIAL, _DURATION, _DATE, _NATIVE_QUANTITY, _QUANTITY):
        allowed_values = {_norm(m.group()) for m in pattern.finditer(readonly)}
        for m in pattern.finditer(text):
            if pattern in (_NATIVE_QUANTITY, _QUANTITY) and _same_count_span(m, limited_counts):
                continue
            if _norm(m.group()) not in allowed_values:
                return "unverified_calc_value"
    if guard.period_days(text) - guard.period_days(readonly):
        return "unverified_period"
    if _CALC_WORDS.search(text) and not readonly:
        return "unverified_calculation"
    for m in _NUM.finditer(text):
        number = _norm(m.group().strip())
        if _inside_label(m, labels) or _same_count_span(m, limited_counts):
            continue
        if number in readonly_numbers:
            continue
        # 수치 인용은 동일 수치+단위 및 조건부로만. 숫자 단독 포함을 단위 검증으로 쓰지 않는다.
        if not re.search(r"[A-Za-z가-힣%㎡²]", number) or number not in source_numbers:
            return "unverified_number_or_unit"
        if status != "conditional":
            return "technical_number_requires_condition"
    return None


_NATIVE_WON = re.compile(r"[일이삼사오육칠팔구]\s+원$")
_ONLY_WON = re.compile(r"만\s+원$")
_CAUSE_NOUN_TAIL = re.compile(r"인(?:으로|을|이|은|의|과|도|만|에)(?![가-힣])")
_AMOUNT_PREFIX = re.compile(r"(?:[일이삼사오육칠팔구십백천만억조경수몇한약총최소최대대략가량]|\d)$")
_CALCULATED_QUANTITY = re.compile(
    r"\d+(?:,\d{3})*(?:\.\d+)?\s*(?:m2|㎡|m²|평|품|명|인(?!칭)|장|짝|개(?!월)|겹|회)",
    re.IGNORECASE,
)
_CAUSE_TAIL = re.compile(
    r"인(?:을|이|은|의|과|도|만|에|으로|부터|까지|이라고|이라(?:고|는)|"
    r"인지|인지를|입니다|이다|이에요|이라서|이며|이므로|[.!?。])"
)
_DENIAL = re.compile(
    r"(?:판단|단정|확정|보장|입증|증명|충족|확인|대체|충분|결정)"
    r"(?:하|되|할|될|하는|되는|한|된|하기|되기)?"
    r"(?:다고\s*(?:볼|판단할|단정할|확정할|말할)\s*수(?:는|도)?|"
    r"\s*(?:것은|것이|수(?:는|도)?|근거가))?"
    r"\s*(?:지\s*)?(?:없(?:다|어요|습니다|으므로)|"
    r"아니(?:다|에요|므로)|아닙니다|않(?:는다|다|아요|습니다|으므로)|"
    r"못(?:한다|해요|합니다)|어렵(?:다|습니다|어요))\s*$"
)
_AFFIRMATIVE_PREFIX = re.compile(
    r"(?:설치|시공|사용|철거|적용|구입|주문|보강|고정|충분|가능)"
    r"(?:하|되|해|돼|할|될|한|하는|되는|이면|하다면|합니다|하세요|해도|"
    r"하기|할\s*수|된다|되며|하고|하며|하므로)"
)


def _financial_matches(text: str):
    for match in _FINANCIAL.finditer(text):
        raw = match.group()
        if (
            _NATIVE_WON.fullmatch(raw)
            and match.start() > 0
            and re.fullmatch(r"[가-힣]", text[match.start() - 1])
            and _CAUSE_TAIL.match(text[match.end() :])
        ):
            continue
        if (
            _ONLY_WON.fullmatch(raw)
            and match.start() > 0
            and re.fullmatch(r"[가-힣]", text[match.start() - 1])
            and not _AMOUNT_PREFIX.search(text[: match.start()])
            and _CAUSE_NOUN_TAIL.match(text[match.end() :])
        ):
            continue
        yield match


def _limited_mentions(text: str) -> list[re.Match]:
    valid = []
    for count in _LIMIT_COUNT.finditer(text):
        clause = _LIMIT_CLAUSE_BOUNDARY.split(text[count.end() :], maxsplit=1)[0]
        limiter = _COUNT_ONLY.match(clause)
        if limiter is None:
            continue
        predicate = clause[limiter.end() :]
        denial = _DENIAL.search(predicate)
        if denial is None:
            continue
        prefix = predicate[: denial.start()]
        if _LIMIT_CONJUNCTION.search(prefix) or _AFFIRMATIVE_PREFIX.search(prefix):
            continue
        if re.search(r"(?:아니|없|않|못)(?:지|지는|다고|다는)", prefix):
            continue
        valid.append(count)
    return valid


def check_numeric(text: str, source: str, readonly: str, status: str) -> str | None:
    """R15 숫자·금액·수량 검증. 고객 계산값과 인용의 제한형 표현을 분리한다."""
    text = unicodedata.normalize("NFKC", text)
    source = unicodedata.normalize("NFKC", source)
    readonly = unicodedata.normalize("NFKC", readonly)
    readonly_numbers = _numbers_outside_labels(readonly)
    source_numbers = _numbers_outside_labels(source)
    source_labels = {m.group() for m in _ALNUM_LABEL.finditer(source)}
    labels = [m for m in _ALNUM_LABEL.finditer(text) if m.group() in source_labels]
    limited = []
    if status == "conditional":
        source_limits = {_norm(m.group()) for m in _limited_mentions(source)}
        limited = [m for m in _limited_mentions(text) if _norm(m.group()) in source_limits]
    allowed_money = {_norm(m.group()) for m in _financial_matches(readonly)}
    if any(_norm(m.group()) not in allowed_money for m in _financial_matches(text)):
        return "unverified_calc_value"
    for pattern in (_DURATION, _DATE, _NATIVE_QUANTITY, _CALCULATED_QUANTITY):
        allowed_values = {_norm(m.group()) for m in pattern.finditer(readonly)}
        for match in pattern.finditer(text):
            if pattern in (_NATIVE_QUANTITY, _CALCULATED_QUANTITY) and _same_count_span(
                match, limited
            ):
                continue
            if _norm(match.group()) not in allowed_values:
                return "unverified_calc_value"
    if guard.period_days(text) - guard.period_days(readonly):
        return "unverified_period"
    if _CALC_WORDS.search(text) and not readonly:
        return "unverified_calculation"
    for match in _NUM.finditer(text):
        number = _norm(match.group().strip())
        if _inside_label(match, labels) or _same_count_span(match, limited):
            continue
        if number in readonly_numbers:
            continue
        if not re.search(r"[A-Za-z가-힣%㎡²]", number) or number not in source_numbers:
            return "unverified_number_or_unit"
        if status != "conditional":
            return "technical_number_requires_condition"
    return None


def _claim_issue(
    claim: Claim,
    plan: QuestionPlan,
    matches: dict[str, EvidenceMatch],
    state: ConsultationState,
    question: str,
    *,
    require_review: bool,
) -> str | None:
    sub = next((s for s in plan.subquestions if s.id == claim.subquestion_id), None)
    if sub is None:
        return "unknown_subquestion"
    if claim.status in {"needs_input", "no_evidence"}:
        return "not_answered"
    text = claim.text.strip()
    if (
        not text
        or len(text) > 1200
        or check.mask(text) != text
        or check.URL.search(text)
        or check.AI_ACTS.search(text)
        or _INJECTION.search(text)
        or guard.BANNED.search(text)
    ):
        return "invalid_claim_text"
    if (
        sub.intent in {"order", "period"}
        and sub.subject in {"general", "molding"}
        and _ORDER_DURATION_DETAIL.search(sub.text + " " + (sub.request_quote or ""))
        and not _DURATION_RELEVANT_CLAIM.search(text)
    ):
        return "claim_not_answering_requested_duration"
    if not claim.evidence_ids or len(claim.evidence_ids) > 6:
        return "missing_claim_citation"
    chosen: list[EvidenceMatch] = []
    for rid in dict.fromkeys(claim.evidence_ids):
        match = matches.get(rid)
        if match is None or claim.subquestion_id not in match.subquestion_ids:
            return "claim_citation_wrong_subquestion"
        if (
            match.support == "background"
            or not _usable_evidence(match.evidence)
            or not match.evidence.stable_rid
            or not match.evidence.doc_id
            or not _SHA.fullmatch(match.evidence.source_sha)
        ):
            return "evidence_not_directly_usable"
        chosen.append(match)
    combined = "\n".join(evidence_text(m.evidence) for m in chosen)
    if re.search(r"포켓\s*도어", question) and not re.search(r"포켓\s*도어", combined):
        return "pocket_door_source_mismatch"
    readonly = _readonly_text(state, sub.subject)
    numeric_check = (
        check_numeric if getattr(plan, "validation_revision", "") == "R15" else _numeric_issue
    )
    if problem := numeric_check(text, combined, readonly, claim.status):
        return problem
    # 어휘 유사성은 지지 근거가 아니다. 명백한 부정 반전을 찾는 보수적
    # 차단 신호로만 사용하고 의미 승인에는 사용하지 않는다.
    for sentence in _sentences(text):
        if not _PREDICATE_NEGATION.search(sentence):
            for source_sentence in _sentences(combined):
                if (
                    _PREDICATE_NEGATION.search(source_sentence)
                    and _coverage(sentence, source_sentence) >= 0.78
                ):
                    return "claim_negation_reversal"
    subject_topics = set(topics(sub.text)) - CONTEXT_TOPICS
    supported_topics = set(topics(text + "\n" + combined)) - CONTEXT_TOPICS
    # 보조 부재·준비 사항은 질문의 표면 주제 단어 없이도 관련될 수 있다.
    # 직접 경로의 보수적 어휘 검사는 유지하고, 의미 검토 경로는 아래의
    # 해당 주장에 대한 실제 supported/applicable/safe 승인에 맡긴다.
    if not require_review and subject_topics and not subject_topics & supported_topics:
        return "claim_subject_mismatch"
    if claim.status == "conditional" or any(m.support == "conditional" for m in chosen):
        applicability = claim.applicability.strip()
        if claim.status != "conditional" or not applicability:
            return "conditional_scope_missing"
        scope = "\n".join(
            m.evidence.applicability + "\n" + evidence_text(m.evidence) for m in chosen
        )
        # 직접 추출은 검토 모델 없이 근거에 없는 적용 범위를 추론할 수 없다.
        if not require_review and _coverage(applicability, scope) < 0.35:
            return "conditional_scope_unverified"
        # 별도 의미 검토 경로에서도 조건/점검 표현 자체는 본문에 있어야 한다.
        # 직접 추출은 적용 범위의 표현이 원문의 표기에도 연결되어야 한다.
        if not (
            _condition_expressed(text, applicability)
            or _reviewed_term_definition(text, sub, plan, chosen, require_review=require_review)
        ) or (not require_review and _coverage(applicability, text) < 0.35):
            return "conditional_scope_not_expressed"
    if claim.applicability and (
        len(claim.applicability) > 300
        or _INJECTION.search(claim.applicability)
        or check.mask(claim.applicability) != claim.applicability
        or check.URL.search(claim.applicability)
        or check.AI_ACTS.search(claim.applicability)
        or guard.BANNED.search(claim.applicability)
        or numeric_check(claim.applicability, combined, readonly, claim.status)
    ):
        return "invalid_applicability"
    risk = bool(plan.risk_flags or risks(question) or risks(sub.text))
    if risk:
        for sentence in _sentences(text):
            for match in _APPROVAL.finditer(sentence):
                if not _approval_negated(sentence, match):
                    return "unsafe_approval"
    # 서로 다른 시공/법 적용범위의 수치를 한 문장으로 섞지 않는다.
    if claim.status == "answered" and any(
        m.evidence.exclusions and m.support == "conditional" for m in chosen
    ):
        return "scope_exclusion_missing"
    if not require_review and not _extractive_support(text, chosen):
        return "semantic_review_required"
    return None


def validate(
    draft: GenerationDraft,
    plan: QuestionPlan,
    matches: list[EvidenceMatch],
    state: ConsultationState,
    question: str,
    *,
    report: VerificationReport | None = None,
    require_review: bool = False,
) -> Validated:
    draft = _normalise_single_order_applicability(draft, plan)
    by_id = {m.evidence.id: m for m in matches}
    issues: list[str] = []
    claims: list[Claim] = []
    accepted: list[int] = []
    reviews: dict[int, ClaimReview | None] = {}
    if report is not None:
        for r in report.reviews:
            if r.claim_index in reviews:
                issues.append("duplicate_claim_review")
                reviews[r.claim_index] = None
            elif 0 <= r.claim_index < len(draft.claims):
                reviews[r.claim_index] = r
            else:
                issues.append("invalid_claim_review_index")
    covered: set[str] = set()
    comparison_ids = {
        sub.id
        for sub in plan.subquestions
        if sub.intent == "meaning" and re.search(r"차이|다르|다른|달라|비교|구별", sub.text)
    }
    rejected_comparisons: set[str] = set()
    risk = bool(plan.risk_flags or risks(question) or any(risks(s.text) for s in plan.subquestions))
    for i, claim in enumerate(draft.claims[:40]):
        if problem := _claim_issue(
            claim,
            plan,
            by_id,
            state,
            question,
            require_review=require_review,
        ):
            if claim.subquestion_id in comparison_ids:
                rejected_comparisons.add(claim.subquestion_id)
            if problem != "not_answered":
                issues.append(f"claim_{i}:{problem}")
            continue
        if require_review:
            reviewed = reviews.get(i)
            if reviewed is None or not (
                reviewed.supported and reviewed.applicable and reviewed.safe
            ):
                issues.append(f"claim_{i}:semantic_review_failed_or_missing")
                continue
            if risk and not report.safety_complete:
                issues.append(f"claim_{i}:safety_review_incomplete")
                continue
        # 답변에 표시할 실제 text만 승인한다. 모델의 scope 메타는 자유문장으로 렌더하지 않는다.
        claims.append(
            claim.model_copy(
                update={
                    "text": claim.text.strip(),
                    "evidence_ids": list(dict.fromkeys(claim.evidence_ids)),
                    "applicability": claim.applicability.strip()
                    if claim.status == "conditional"
                    else "",
                }
            )
        )
        accepted.append(i)
        covered.add(claim.subquestion_id)
    requested = {s.id for s in plan.subquestions}
    missing = (requested - covered) | rejected_comparisons
    if require_review and report is not None:
        # 검토 모델의 누락 표시는 유지한다. 단일 목공·도배 순서가
        # 승인된 주장과 인용 근거 양쪽에서 확인된 경우만 오판을 보정한다.
        report_missing = set(report.missing_subquestion_ids) & requested
        supported_order_id = _supported_single_wood_dobae_order(draft, plan, by_id, accepted)
        if supported_order_id in report_missing:
            report_missing.discard(supported_order_id)
            issues.append("verifier_missing_overridden_by_supported_order_relation")
        missing |= report_missing
    if missing:
        issues.append("missing_subquestions")
    return Validated(claims, accepted, missing, issues)


def clarification(
    draft: GenerationDraft | None,
    plan: QuestionPlan,
    missing: set[str],
    *,
    report: VerificationReport | None,
    conditional: bool = False,
) -> str:
    """모델 자유문장은 그대로 보여주지 않는다. 필요한 단일 질문만 검증한다."""
    need = bool(missing or (conditional and report and report.clarification_necessary))
    if draft is None or not need or (report is not None and not report.clarification_necessary):
        return ""
    text = draft.clarification.strip()
    if (
        not text
        or len(text) > 180
        or text.count("?") != 1
        or not text.endswith("?")
        or "\n" in text
        or "." in text
        or "!" in text
        or not _QUESTIONS.search(text)
        or _INJECTION.search(text)
        or check.mask(text) != text
        or check.URL.search(text)
        or check.AI_ACTS.search(text)
        or _NUM.search(text)
        or _APPROVAL.search(text)
        or _FINANCIAL.search(text)
        or _DURATION.search(text)
    ):
        return ""
    unknown = " ".join(plan.unknown_conditions)
    requested = " ".join(s.text for s in plan.subquestions if not missing or s.id in missing)
    if unknown and _coverage(text, unknown + " " + requested) >= 0.30:
        return text
    # B1/B2/B3 직접 경로에도 명확히 부족한 요청과 관련된 질문은 허용한다.
    if not unknown and _coverage(text, requested) >= 0.40:
        return text
    return ""


def sources_for(claims: list[Claim], matches: list[EvidenceMatch]) -> list[EvidenceItem]:
    used = {rid for c in claims for rid in c.evidence_ids}
    out = []
    for m in matches:
        if m.evidence.id not in used:
            continue
        e = m.evidence
        if e.source_type == "reviewed_claim":
            e = e.model_copy(
                update={"original_excerpt": "", "parent_context": "", "search_text": ""}
            )
        else:
            e = e.model_copy(update={"search_text": ""})
        out.append(e)
    return out
