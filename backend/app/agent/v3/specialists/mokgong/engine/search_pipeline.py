"""Mokgong's recorded-pool and relation-aware search pipeline."""

from __future__ import annotations

import asyncio
import re
from collections import defaultdict
from dataclasses import dataclass, replace

from app.knowledge import bm25

from .. import topics
from . import evidence as ev
from . import generation, question_plan, retrieval_rules, validation
from .evidence import match_for, meaningful_grams, requirement_scope, subject_set
from .evidence import support_for as evidence_support_for
from .schemas import QuestionPlan, SearchResult, Subquestion
from .state import family

R22_POOL_LIMIT = 30
R22_FINAL_LIMIT = 12
_R22_LANE_LIMIT = 12
_R22_LANE_HITS = 12
r22_query_plan = retrieval_rules.r18_query_plan

# Information roles are generic lexical cues, not source-specific rules.
# A role becomes a retrieval preference only when the active literal asks
# about it (or its already-validated intent indicates it).
_ROLES = (
    (
        "measure",
        r"실측|치수|측정|재야|재는|규격|폭|높이|간격",
        "실측 치수 측정 폭 높이 두께 간격",
        {"prep"},
    ),
    ("condition", r"조건|상태|확인|점검|준비|검토", "조건 상태 확인 점검 검사", {"prep"}),
    ("contrast", r"비교|차이|장단점|구분|선택|각각", "비교 차이 장단점 구분 각각", {"choose"}),
    ("sequence", r"순서|먼저|나중|언제|전후|협의|마감\s*전", "순서 전후 먼저 협의 마감", {"order"}),
    (
        "diagnosis",
        r"원인|증상|왜|하자|결로|누수|불량|손상",
        "원인 증상 조사 진단 손상 재발",
        {"defect"},
    ),
    ("scope", r"범위|포함|별도|제외|항목|구성", "범위 포함 별도 제외 구성 항목", {"price"}),
    (
        "document",
        r"서류|증빙|인정|성적서|인증|증명|기준|도면",
        "서류 증빙 인정 시험성적서 인증 도면 기준",
        {"legal"},
    ),
    ("cost", r"견적|비용|가격|금액|단가|산정", "견적 비용 자재비 인건비 단가 산정", {"price"}),
    (
        "limit",
        r"안전|위험|가능|주의|제한|금지|하중|내화",
        "안전 위험 제한 금지 적용 조건",
        {"safety"},
    ),
    (
        "method",
        r"방법|공법|설치|시공|고정|보수",
        "방법 공법 설치 시공 고정 보수",
        {"method", "diy"},
    ),
    ("material", r"자재|재질|재료|성능|등급|제품", "자재 재질 재료 성능 등급 제품", {"material"}),
    ("duration", r"기간|며칠|몇\s*일|시간|일정", "기간 시간 일정 공정", {"period"}),
)
_ROLES = tuple((name, re.compile(cue), words, intents) for name, cue, words, intents in _ROLES)


def _r22_groups(plan, sub, scope):
    """Only groups grounded in the actual active request, never model queries."""
    active = scope.sub.text
    facets = [
        ("facet", text)
        for text in retrieval_rules._facets(plan, sub, scope)
        if retrieval_rules._ordered_terms(text)
    ]
    subjects = [
        ("subject", name)
        for name in dict.fromkeys(topics.topics(active))
        if name not in topics.CONTEXT_TOPICS and name not in scope.excluded_topics
    ]
    roles = [
        ("role", name)
        for name, cue, _, intents in _ROLES
        if cue.search(active) or sub.intent in intents
    ]
    return tuple(dict.fromkeys([*facets, *subjects, *roles]))


def _r22_role_words(role):
    return next(words for name, _, words, _ in _ROLES if name == role)


def _r22_group_text(kind, value):
    if kind == "subject":
        return topics.BY_TOPIC[value].aliases
    if kind == "role":
        return _r22_role_words(value)
    return value


def _r22_body_hits(groups, body):
    offered = set(topics.topics(body))
    hits = set()
    for kind, value in groups:
        if kind == "subject":
            hit = value in offered
        elif kind == "facet":
            hit = retrieval_rules.r18_facet_hit(kind, value, body)
        else:
            # At least one complete role term, not arbitrary bigram overlap.
            hit = retrieval_rules._purpose_signal(_r22_role_words(value), body) >= 1 / 3
        if hit:
            hits.add((kind, value))
    return frozenset(hits)


def r22_literal_hits(plan, sub, match):
    """Public diagnostic: lexical coverage only, not a grading or proof API."""
    scope = requirement_scope(sub, plan)
    if scope is None:
        return frozenset()
    return _r22_body_hits(_r22_groups(plan, sub, scope), validation.evidence_text(match.evidence))


def _r22_quality(kb, plan, sub, match, groups):
    body = validation.evidence_text(match.evidence)
    scope = requirement_scope(sub, plan)
    if scope is None:
        return 0.0, frozenset()
    old, _ = retrieval_rules.r18_features(kb, plan, sub, match)
    hits = _r22_body_hits(groups, body)
    base = kb
    literal = retrieval_rules._signal(base, scope.sub.text, body)
    target = {g for g in groups if g[0] in {"facet", "subject"}}
    target_fit = len(hits & target) / max(1, len(target))
    roles = {g for g in groups if g[0] == "role"}
    role_fit = len(hits & roles) / max(1, len(roles))
    # Do not give free role diversity to unrelated bodies merely mentioning
    # a generic term such as '확인'. Policy eligibility is checked separately.
    if target and not hits & target and literal < 0.20:
        hits = frozenset(g for g in hits if g[0] != "role")
        role_fit = 0.0
    return 0.57 * old + 0.23 * literal + 0.13 * target_fit + 0.07 * role_fit, hits


def _r22_rank_candidates(kb, plan, batches, limit=R22_FINAL_LIMIT):
    """Deterministic rank of observed canonical IDs only; no search/injection.

    limit may be up to 30 for the observation pool; retrieve always caps at 12.
    Batches are EvidenceMatch lists (same interface as R18).
    """
    if not 1 <= limit <= R22_POOL_LIMIT:
        raise ValueError("R22 candidate limit")
    issues = []
    pool = {}
    positions = defaultdict(dict)
    for batch in batches:
        eligible, found = retrieval_rules.r18_eligible(kb, plan, batch)
        issues.extend(found)
        for rank, m in enumerate(eligible):
            eid = m.evidence.id
            observed = tuple(m.subquestion_ids)
            old = pool.get(eid)
            if old is not None:
                if old.evidence != m.evidence:
                    issues.append("r22_evidence_identity_conflict")
                    continue
                m = old.model_copy(
                    update={
                        "subquestion_ids": list(dict.fromkeys([*old.subquestion_ids, *observed])),
                        "support": "conditional"
                        if "conditional" in {old.support, m.support}
                        else "direct",
                        "score": max(old.score, m.score),
                    },
                    deep=True,
                )
            pool[eid] = m
            for sid in observed:
                positions[sid][eid] = min(rank, positions[sid].get(eid, rank))

    duplicate = {eid: kb.records[eid].duplicate_group or eid for eid in pool}
    by_sid, features = {}, {}
    body_grams = {
        eid: retrieval_rules._grams(validation.evidence_text(m.evidence)) for eid, m in pool.items()
    }
    for sub in plan.subquestions:
        sid = sub.id
        scope = requirement_scope(sub, plan)
        groups = _r22_groups(plan, sub, scope) if scope else ()
        by_sid[sid] = [eid for eid, m in pool.items() if sid in m.subquestion_ids]
        for eid in by_sid[sid]:
            q, hits = _r22_quality(kb, plan, sub, pool[eid], groups)
            # IDF sums inside legacy features iterate sets. Quantize below
            # meaningful precision so hash-seed-dependent floating point
            # accumulation cannot break otherwise identical rank ties.
            features[sid, eid] = (round(q + 0.07 / (1 + positions[sid][eid] / 5), 12), hits)

    selected, occupied = {}, set()
    used, covered, cards, words, source_roles = (defaultdict(set) for _ in range(5))
    weights = {"facet": 0.15, "subject": 0.10, "role": 0.09}
    order = sorted(by_sid, key=lambda sid: (len({duplicate[e] for e in by_sid[sid]}), sid))

    def card_key(eid):
        return kb.records[eid].card_id or pool[eid].evidence.doc_id

    def source_role(eid):
        item = pool[eid].evidence
        # Diversity of evidence authority/type, not a bonus for a named
        # source or a specific overlay ID. This only breaks close relevance
        # competition and does not confer any eligibility or proof status.
        return (item.source_type, item.authority.rsplit(":", 1)[-1])

    def pick(sid):
        choices = [
            eid for eid in by_sid[sid] if eid not in selected and duplicate[eid] not in occupied
        ]
        if not choices:
            return False
        best = max(features[sid, e][0] for e in choices)

        def priority(eid):
            quality, hits = features[sid, eid]
            if quality < best * 0.65:
                return quality, eid
            new = hits - covered[sid]
            gain = sum(weights[k] for k, _ in new)
            terms = body_grams[eid]
            novelty = len(terms - words[sid]) / max(1, len(terms))
            # Small independent bonuses; never discard a relevant source
            # solely because another claim has the same card or document.
            return (
                round(
                    quality
                    + min(0.28, gain)
                    + 0.04 * (card_key(eid) not in cards[sid])
                    + 0.08 * (source_role(eid) not in source_roles[sid])
                    + 0.04 * novelty,
                    12,
                ),
                eid,
            )

        eid = max(choices, key=priority)
        m = pool[eid]
        selected[eid] = m
        occupied.add(duplicate[eid])
        for owner in m.subquestion_ids:
            used[owner].add(eid)
            covered[owner].update(features[owner, eid][1])
            cards[owner].add(card_key(eid))
            words[owner].update(body_grams[eid])
            source_roles[owner].add(source_role(eid))
        return True

    for sid in order:
        if len(selected) >= limit:
            break
        if not used[sid]:
            pick(sid)
    while len(selected) < limit:
        progress = False
        for sid in sorted(order, key=lambda s: len(used[s])):
            if len(selected) >= limit:
                break
            progress |= pick(sid)
        if not progress:
            break
    return list(selected.values()), list(dict.fromkeys(issues))


def _r22_lexical_lanes(kb, plan):
    """Search the eligible legacy index locally before either output cap.

    No supplemental records are inferred from the base corpus or accepted by name.
    """
    out = []
    for sub in plan.subquestions:
        scope = requirement_scope(sub, plan)
        if scope is None:
            continue
        active = scope.sub.text
        groups = _r22_groups(plan, sub, scope)
        primary = " ".join(retrieval_rules._labels(active)[:3])
        # Alternate literal facets, subjects and requested roles so a long
        # list of one kind cannot monopolize the bounded lexical lanes.
        buckets = [[g for g in groups if g[0] == kind] for kind in ("facet", "subject", "role")]
        ordered = [
            bucket[i]
            for i in range(max(map(len, buckets), default=0))
            for bucket in buckets
            if i < len(bucket)
        ]
        queries = [active]
        for kind, value in ordered:
            text = _r22_group_text(kind, value)
            if kind == "role" and primary:
                text = primary + " " + text
            queries.append(text)
        queries = list(dict.fromkeys(retrieval_rules._clean(q) for q in queries if q))[
            :_R22_LANE_LIMIT
        ]

        # The same prefilter as LocalSearch plus source-policy dispatch. Queries
        # cannot supply additional positive source conditions.
        allowed = {}
        qgrams = meaningful_grams(f"{sub.subject} {sub.text}")
        qsubjects = subject_set(sub, plan) - topics.CONTEXT_TOPICS
        for eid, rec in kb.records.items():
            support = evidence_support_for(rec, sub, plan, scope=scope)
            if support not in {"direct", "conditional"}:
                continue
            if not qsubjects and len(qgrams & meaningful_grams(rec.body)) < min(2, len(qgrams)):
                continue
            allowed[eid] = support
        scores = defaultdict(float)
        for i, query in enumerate(queries):
            hits = bm25._bm25(
                kb.lexical,
                query,
                n=_R22_LANE_HITS,
                only=lambda x, allowed=allowed: x.chunk.ref in allowed,
            )
            for rank, item in enumerate(hits, 1):
                scores[item.chunk.ref] += (1.0 if i == 0 else 0.55) / (60 + rank)
        out.extend(
            match_for(kb.records[eid], allowed[eid], [sub.id], score)
            for eid, score in sorted(scores.items(), key=lambda x: (-x[1], x[0]))
        )
    return out


@dataclass
class _WideDelegate:
    """한 번의 실제 base 검색 결과를 넓은 관측 범위로 보관한다.

    넓은 base 관측은 기록기 바깥에서 후보를 추가하지 않고 같은 검색 호출 안에 보관한다.
    """

    base_search: object
    wide_limit: int
    result: SearchResult | None = None

    async def search(self, kb, plan, *, mode, limit):
        if self.result is not None:
            raise RuntimeError("R22 repeated base delegate")
        self.result = await self.base_search.search(kb, plan, mode=mode, limit=self.wide_limit)
        kept = self.result.matches[:limit]
        seen = {sid for m in kept if m.support != "background" for sid in m.subquestion_ids}
        return self.result.model_copy(
            update={
                "matches": kept,
                "unresolved_subquestions": list(
                    dict.fromkeys(
                        [
                            *self.result.unresolved_subquestions,
                            *(s.id for s in plan.subquestions if s.id not in seen),
                        ]
                    )
                ),
            },
            deep=True,
        )


class R22Search:
    """기본 LocalSearch를 기록기 안에서 넓게 관측하고 기존 순위 규칙을 적용."""

    def __init__(self, base_search):
        self.base_search = base_search

    async def search(self, kb, plan, *, mode, limit):
        if not 1 <= limit <= R22_POOL_LIMIT:
            raise ValueError("R22 observation limit")
        if mode == "oracle" or not getattr(plan, "requirement_mode", False):
            return await self.base_search.search(kb, plan, mode=mode, limit=limit)
        delegate = _WideDelegate(self.base_search, R22_POOL_LIMIT)
        await delegate.search(kb, plan, mode=mode, limit=limit)
        raw = delegate.result
        if raw is None:
            raise RuntimeError("R22 missing base observation")
        wide, issues = validation.canonical_matches(raw, kb, plan, R22_POOL_LIMIT)
        if "query_embedding_failed_bm25_fallback" in raw.warnings:
            # Keep failure semantics; do not start supplemental retrieval.
            bounded, found = retrieval_rules.r18_eligible(kb, plan, wide)
            bounded = bounded[:limit]
            seen = {sid for m in bounded for sid in m.subquestion_ids}
            return raw.model_copy(
                update={
                    "matches": bounded,
                    "unresolved_subquestions": [
                        s.id for s in plan.subquestions if s.id not in seen
                    ],
                    "warnings": list(dict.fromkeys([*raw.warnings, *issues, *found])),
                },
                deep=True,
            )
        local = await asyncio.to_thread(_r22_lexical_lanes, kb, plan)
        ranked, rank_issues = _r22_rank_candidates(kb, plan, [wide, local], limit)
        covered = {sid for m in ranked for sid in m.subquestion_ids}
        return raw.model_copy(
            update={
                "matches": ranked,
                "unresolved_subquestions": [s.id for s in plan.subquestions if s.id not in covered],
                "warnings": list(
                    dict.fromkeys(
                        [
                            *raw.warnings,
                            *issues,
                            *rank_issues,
                            "r22_expanded_recorded_pool",
                        ]
                    )
                ),
                "reranker_used": True,
            },
            deep=True,
        )


def _r22_gap_targets(kb, plan, ranked, unresolved):
    """Public shared gap decision for runner audit and exact replay."""
    gaps = retrieval_rules.r18_targets(kb, plan, ranked, unresolved)
    for sub in plan.subquestions:
        scope = requirement_scope(sub, plan)
        if scope is None:
            continue
        actual = {g for g in _r22_groups(plan, sub, scope) if g[0] == "facet"}
        seen = set().union(
            *(r22_literal_hits(plan, sub, m) for m in ranked if sub.id in m.subquestion_ids)
        )
        if actual - seen:
            gaps.add(sub.id)
    return gaps


# R24 phase consumes the R22 recorded result, then adds its own scoped perspectives.
POOL_LIMIT = R22_POOL_LIMIT
FINAL_LIMIT = R22_FINAL_LIMIT
query_plan = r22_query_plan

_ALLOWED = frozenset({"direct", "conditional"})
_WOOD_BASEBOARD_MATERIAL_RID = "16_mokgong_verified_rag/MOK-VER-0007"
_WOOD_BASEBOARD_MATERIAL_SCOPE = "verified_storage"
_DOOR_CORE_SOURCE_RID = "consult_knowledge_rag/materials_cost:lx_guide_door#003"
_CARD_TARGETS = re.compile(r"(?:^|;\s*)대상:\s*([^;]+)")
_PRODUCT_NEUTRAL_TARGETS = frozenset({"wood", "general"})
_PRODUCT_APPLICABILITY_CARD_KINDS = frozenset({"material", "choose", "defect"})
_DOOR_CORE_REQUEST = re.compile(r"문짝|도어\s*코어|문\s*코어")
_BASEBOARD_MATERIAL_SELECTION = re.compile(
    r"(?:걸레\s*받이|굽도리).{0,32}(?:재질|재료|소재|자재|목재)|"
    r"(?:재질|재료|소재|자재|목재).{0,32}(?:걸레\s*받이|굽도리)"
)
_BASEBOARD_MATERIAL_ACTION = re.compile(r"고르|선택|확인|점검|검사")
_BASEBOARD_MATERIAL_OUT_OF_SCOPE = re.compile(
    r"비교|차이|장단점|대조|우열|MDF|PVC|BMC|인조\s*대리석|엔지니어드\s*스톤|"
    r"더\s*(?:좋|낫)|어느\s*(?:쪽|것)|(?:^|\s)vs(?:\s|$)|"
    r"가격|비용|견적|단가|공사비|자재비|원가|품셈|생산성|공수|작업량|시공량|노무비|인건비|"
    r"작업\s*속도|내수성|내구성|청소성|유지\s*관리|수명|성능|방수|내화|강도|구조용\s*등급|"
    r"비목재|금속|알루미늄|스테인리스|세라믹|타일|석재|합성수지|아크릴|폴리우레탄|우레탄|고무",
    re.IGNORECASE,
)

# 긍정 조건/제한/가정의 일부만 잘라서 적용하지 않는다. 아래 문형에
# 해당하지 않으면 기존 전체 요구의 정책만 사용한다.
_REQUEST = re.compile(
    r"[?？]\s*$|(?:알고|확인하고)\s*싶(?:어요|습니다|은데요)\s*[.!。]?$|"
    r"(?:알려|설명해|비교해|검토해|확인해)\s*(?:주세요|줘)\s*[.!。]?$"
)
_STATEMENT = re.compile(
    r"(?:있어요|있습니다|이에요|예요|입니다|생겨요|생깁니다|보여요|보입니다|"
    r"젖어요|젖습니다|했어요|했습니다|됐어요|됐습니다)\s*[.。]?$"
)
_COMPARE = re.compile(r"비교|차이|장단점|대조")
# 앞에서 작업 대상을 소개하고 다른 객체의 위치를 설명하는 연결형.
_INTRO = re.compile(r"(?:으려는데|려는데|려고\s*하는데|하려고\s*하는데)")
_METHOD_QUESTION = re.compile(
    r"(?:하면|해도|한\s*뒤|한\s*후|하면\s*해결).{0,24}"
    r"(?:되는지|되나요|될까요|될지|괜찮은지|괜찮을까요|가능한지|해결되는지)"
)
_RESTRICT = re.compile(
    r"하지\s*마|쓰지\s*마|사용하지\s*마|금지|불가|못\s|"
    r"한정|제한|제외|취소|철회|말고|빼고|"
    r"[가-힣A-Za-z0-9]+만(?=\s|[.!?。？,;]|$)|"
    r"(?:자료|출처|근거|문서|기준|법령|규정|시방|매뉴얼|가이드|고시).{0,15}(?:우선|사용)"
)
_AMBIGUOUS = re.compile(r"예를\s*들|가령|만약|가정|아마|같(?:아|아요|은데|습니다)|모르|일지도")
_EXCLUSIVE = re.compile(r"(?<![가-힣A-Za-z0-9])([가-힣A-Za-z0-9]{2,20})만(?=\s|[.!?。？,;]|$)")
_ALTERNATE_SCOPE = re.compile(
    r"함께\s*(?:교체|시공|철거|설치)|까지\s*(?:교체|시공|철거|설치)|"
    r"전체\s*(?:교체|시공|철거|설치)"
)
_FINANCIAL_BODY = re.compile(r"견적|비용|단가|가격|공사비|품셈|인건비|자재비|계상")
_DOCUMENT_REQUEST = re.compile(r"서류|증빙|인정서|성적서|인증서|증명서")
_DOCUMENT_BODY = re.compile(
    r"품질관리서|인정서|성적서|인정(?:받은)?\s*내용|"
    r"서류|증빙|인증|납품확인|설계도서|작업설명서|품질인정"
)
# 검색 관점은 기존 원문 범위 내에서만 사용할 어휘이다. 역할 검색어는
# eligibility 검사에 공급하지 않고 의미 검증의 근거로 사용하지 않는다.
_PERSPECTIVES = (
    (
        "mechanism",
        r"방식|구조|원리|레일|개폐|작동|차이|장단점",
        "방식 구조 원리 작동 차이",
        {"choose", "meaning", "method"},
    ),
    (
        "dimensions",
        r"실측|치수|폭|너비|높이|두께|길이|깊이|규격",
        "실측 치수 폭 높이 두께 규격",
        {"prep", "choose", "method"},
    ),
    (
        "clearance",
        r"여유|간섭|이격|간격|개폐\s*공간|통로|틈",
        "여유 간섭 이격 간격 개폐 공간",
        {"prep", "choose", "method"},
    ),
    (
        "finish_clearance",
        r"(?:바닥|마감|하부|아래|접합|이음|틀).{0,24}(?:여유|간섭|틈|이격)|(?:여유|간섭|틈|이격).{0,24}(?:바닥|마감|하부|아래|접합|이음|틀)",
        "바닥 마감 하부 접합 여유 간섭",
        {"prep", "method"},
    ),
    (
        "specification",
        r"제품\s*(?:규격|사양|선택)|기구\s*(?:규격|사양)|부품\s*(?:규격|사양)|호환",
        "제품 기구 규격 사양 호환",
        {"prep", "choose", "method", "material"},
    ),
    (
        "material_selection",
        r"재질|재료|소재|자재|목재|함수율|변형|손상|오염",
        "재질 재료 소재 자재 목재 함수율 젖음 오염 변형 손상",
        {"material", "choose"},
    ),
    (
        "components",
        r"철물|경첩|손잡이|부품|레일|부속|배관|배선",
        "철물 부품 부속 배관 배선",
        {"prep", "choose", "method", "material"},
    ),
    (
        "placement",
        r"위치|배치|동선|경로|방향",
        "위치 배치 설치 방향 경로",
        {"prep", "choose", "method", "order"},
    ),
    (
        "support",
        r"지지|고정|하중|보강|바탕|골조",
        "지지 고정 하중 보강 구조",
        {"prep", "method", "safety"},
    ),
    (
        "condition",
        r"변형|휨|흔들|손상|균열|수직|수평|상태|적용\s*조건",
        "변형 손상 상태 적용 조건",
        {"prep", "choose", "defect"},
    ),
    (
        "sequence",
        r"먼저|이전|이후|한\s*뒤|하기\s*전|마감\s*전|은폐\s*전|협의|순서",
        "공정 순서 먼저 협의 마감 전",
        {"prep", "order", "method", "defect"},
    ),
    (
        "cause",
        r"원인|때문|관련|영향|열교|누수|침투|온도|습도|재발",
        "원인 관련 물리 상태 온도 습도",
        {"defect", "method"},
    ),
    (
        "diagnostic",
        r"조사|진단|계측|측정|육안|점검|검사|기록|확인\s*항목",
        "조사 점검 계측 확인 항목",
        {"defect", "prep", "safety"},
    ),
    (
        "remedy",
        r"보수|건조|수리|교체|복구|환기|원인\s*제거",
        "원인 보수 건조 수리 재발",
        {"defect", "method"},
    ),
    (
        "documents",
        r"품질관리서|인정서|성적서|인정(?:받은)?\s*내용|서류|증빙|인증|납품확인|도면|설계도서|작업설명서",
        "증빙 서류 인정 내용 설계도서",
        {"legal", "safety"},
    ),
    (
        "scope",
        r"공사\s*범위|작업\s*범위|시공\s*범위|포함|별도|추가\s*작업|제외|구성",
        "공사 범위 포함 별도 추가 작업",
        {"price"},
    ),
    ("cost", r"인건비|자재비|단가|가격|금액|공사비|견적", "인건비 자재비 단가 견적", {"price"}),
    (
        "limit",
        r"단정|보장|확정|금지|위험|안전|예외|적용\s*범위",
        "제한 적용 범위 안전 예외",
        {"safety", "legal", "defect", "price"},
    ),
)
_PERSPECTIVES = tuple(
    (name, re.compile(pattern), words, frozenset(intents))
    for name, pattern, words, intents in _PERSPECTIVES
)
_LANE_HITS = 8
_LANE_LIMIT = 12


@dataclass(frozen=True)
class ScopeView:
    plan: QuestionPlan
    sub: Subquestion
    scope: ev.RequirementScope
    projected: bool = False


def _card_product_scope_conflict(record, view):
    """제품별 재료·선택·하자 카드의 적용 대상을 같은 제품 요청에만 연결한다."""
    if not record.card_id or record.evidence.source_type != "reviewed_claim":
        return False
    card_parts = record.card_id.split(".", 2)
    if (
        len(card_parts) != 3
        or card_parts[0] != "mokgong"
        or card_parts[1] not in _PRODUCT_APPLICABILITY_CARD_KINDS
        or view.sub.intent not in {"material", "choose"}
    ):
        # 준비·점검·공법 카드는 제품의 대체 사례가 아니라 선행 확인 범위를
        # 설명할 수 있다. 이들의 topic label은 제품 전용 범위로 취급하지 않는다.
        return False
    match = _CARD_TARGETS.search(record.evidence.applicability)
    if match is None:
        # 제품 범위 카드의 구조화된 대상 범위가 없으면 제품 적용성을 추정하지 않는다.
        return True
    declared = {part.strip() for part in match.group(1).split(",") if part.strip()}
    product_targets = declared - _PRODUCT_NEUTRAL_TARGETS
    if not product_targets:
        return False

    requested = ev.subject_set(view.scope.sub, view.scope.plan) - topics.CONTEXT_TOPICS
    requested -= view.scope.excluded_topics
    negated = {topic for clause in view.scope.negated_clauses for topic in topics.topics(clause)}
    # 요청 절에 명시적으로 부정된 대상은 R14 주제 추정과 무관하게 제외한다.
    requested -= negated
    requested -= _PRODUCT_NEUTRAL_TARGETS
    return not bool(product_targets & requested)


def _door_core_source_scope_conflict(record, view):
    """문짝 코어 전용 원문은 문짝 코어를 명시한 요청에만 연결한다."""
    if record.evidence.stable_rid != _DOOR_CORE_SOURCE_RID:
        return False
    question = ev.policy_question(view.scope.sub, view.scope.plan)
    return not bool(_DOOR_CORE_REQUEST.search(question))


def _wood_baseboard_material_target(record, view):
    item = record.original
    question = ev.policy_question(view.scope.sub, view.scope.plan)
    return bool(
        item is not None
        and item.chunk.rid == _WOOD_BASEBOARD_MATERIAL_RID
        and _BASEBOARD_MATERIAL_SELECTION.search(question)
    )


def _wood_baseboard_material_record(record, view):
    """정확한 KCS 목재 요약을 안전한 걸레받이 재질 확인 절에만 투영한다."""
    item = record.original
    question = ev.policy_question(view.scope.sub, view.scope.plan)
    policy = ev.source_policy.entry(item) if item is not None else None
    if (
        not _wood_baseboard_material_target(record, view)
        or record.evidence.stable_rid != _WOOD_BASEBOARD_MATERIAL_RID
        or record.evidence.source_type != "reviewed_claim"
        or record.evidence.review_status != "verified_summary_identity"
        or view.sub.subject != "baseboard"
        or view.sub.intent not in {"material", "choose"}
        or not _BASEBOARD_MATERIAL_ACTION.search(question)
        or _BASEBOARD_MATERIAL_OUT_OF_SCOPE.search(question)
        or view.plan.risk_flags
        or view.scope.plan.risk_flags
        or ev.risk_for(view.sub, view.plan)
        or ev.risk_for(view.scope.sub, view.scope.plan)
        or view.scope.negated_clauses
        or view.scope.excluded_topics
        or view.scope.restrictions
        or "wood" not in record.subjects
        or "목재" not in record.body
        or "함수율" not in record.body
        or policy is None
        or policy.scope != _WOOD_BASEBOARD_MATERIAL_SCOPE
        or policy.raw_extract != "conditional"
        or policy.retrieval != "conditional"
    ):
        return record
    # 색인·원문·provenance는 그대로 두고 요청별 대상 집합에만 baseboard를 더한다.
    return replace(record, subjects=record.subjects | {"baseboard"})


def _wood_baseboard_material_policy_scope(scope):
    """기존 정책에 전달할 검색어만 정규화하며 원래 질문·조건은 보존한다."""
    policy_sub = scope.sub.model_copy(
        update={"text": f"{scope.sub.text} 목재 자재 점검"},
        deep=True,
    )
    policy_plan = scope.plan.model_copy(
        update={"subquestions": [policy_sub]},
        deep=True,
    )
    return replace(scope, sub=policy_sub, plan=policy_plan)


def _families(text):
    return {family(t) for t in topics.topics(text) if t not in topics.CONTEXT_TOPICS}


def _projection(plan, sub, original):
    """전체 요청 절 하나만 투영. 원문 밖의 문장은 그대로 제한으로 남는다."""
    if len(plan.subquestions) != 1 or original.excluded_topics or original.negated_clauses:
        return None
    quote = getattr(sub, "request_quote", "")
    current = plan.requested_scope
    # 다른 활성 요구/취소/공통 조건의 귀속이 애매한 경우 기존 정책 유지.
    if (
        quote.strip() != current.strip()
        or _RESTRICT.search(current)
        or ev._CANCEL_ACTION.search(current)
    ):
        return None
    if ev._NEGATED_SCOPE.search(current) or _AMBIGUOUS.search(current):
        return None
    clauses = [quote[a:b].strip() for a, b in ev._clause_spans(quote) if quote[a:b].strip()]
    if len(clauses) < 2 or len(clauses) > 4:
        return None
    active = clauses[-1]
    context = clauses[:-1]
    if not _REQUEST.search(active) or any(
        _REQUEST.search(x) or not _STATEMENT.search(x) or ev._qualified(x) for x in context
    ):
        return None
    if current.count(active) != 1 or ev._anchor_context(current, active) is None:
        return None
    target = family(sub.subject)
    active_topics = tuple(t for t in topics.topics(active) if t not in topics.CONTEXT_TOPICS)
    if not active_topics or _families(active) != {target}:
        return None
    # Intent 변경은 독립된 실제 문의 절에 명시된 공법 판단에만 한정.
    # 문맥 설명이나 역할/검색어만으로 새로운 의도를 만들지 않는다.
    intent = sub.intent
    if intent == "choose" and _COMPARE.search(active):
        if ev._qualified(active):
            return None
        # 앞에서 소개한 비교 대상과 다른 배경 객체의 문법상 분리,
        # 그리고 원문에 실제 존재하는 동일 계열 비교 표기를 모두 확인.
        antecedents = []
        for clause in context:
            parts = _INTRO.split(clause)
            if len(parts) == 2 and _families(parts[0]) == {target}:
                other = _families(parts[1])
                if other and target not in other and _STATEMENT.search(parts[1]):
                    antecedents.append(parts[0])
        if len(antecedents) != 1:
            return None
        atoms = [
            a.request_quote
            for a in getattr(plan, "atoms", ())
            if a.subquestion_id == sub.id
            and a.kind == "facet"
            and a.request_quote
            and quote.count(a.request_quote) == 1
            and _families(a.request_quote) == {target}
        ]
        if not any(a in antecedents[0] for a in atoms) or not any(a in active for a in atoms):
            return None
    elif intent in {"defect", "choose", "prep", "method"} and _METHOD_QUESTION.search(active):
        if not getattr(plan, "question_frame_projection", False):
            intent = "method"
    else:
        # 독립 요청으로 이미 분리된 경우는 기존 정책을 그대로 사용.
        return None

    subject = (
        sub.subject
        if getattr(plan, "question_frame_projection", False) or sub.subject in active_topics
        else active_topics[0]
    )
    projected = sub.model_copy(
        update={
            "text": active,
            "request_quote": active,
            "subject": subject,
            "intent": intent,
            "queries": [],
        },
        deep=True,
    )
    # 원문 전반의 위험은 요청 절의 목표를 바꾸더라도 해제할 수 없다.
    flags = set(plan.risk_flags) | set(original.plan.risk_flags)
    if ev.risk_for(original.sub, original.plan):
        flags.add("unassigned_scope_risk")
    view = plan.model_copy(
        update={
            "subquestions": [projected],
            "risk_flags": sorted(flags),
            "queries": [],
        },
        deep=True,
    )
    scope = question_plan.requirement_scope(projected, view)
    if (
        scope is None
        or not set(original.negated_clauses) <= set(scope.negated_clauses)
        or not original.excluded_topics <= scope.excluded_topics
        or not flags <= set(scope.plan.risk_flags)
        or any(x not in scope.restrictions for x in context)
    ):
        return None
    return ScopeView(view, projected, scope, True)


def scope_views(plan, sub):
    """검증된 원래 요구 및 최대 한 개의 좁은 요청 절."""
    if (
        not getattr(plan, "requirement_mode", False)
        or sum(s.id == sub.id for s in plan.subquestions) != 1
    ):
        return ()
    actual = next(s for s in plan.subquestions if s.id == sub.id)
    if actual != sub:
        return ()
    scope = question_plan.requirement_scope(sub, plan)
    if scope is None:
        return ()
    main = ScopeView(plan, sub, scope)
    projected = _projection(plan, sub, scope)
    return (main, projected) if projected is not None else (main,)


def _support(record, views, *, allow_projection=True):
    if not views:
        return None, None
    original = views[0]
    if _card_product_scope_conflict(record, original) or _door_core_source_scope_conflict(
        record, original
    ):
        return None, None
    material_target = _wood_baseboard_material_target(record, original)
    scoped_record = _wood_baseboard_material_record(record, original)
    if material_target and scoped_record is record:
        # 이 RID의 걸레받이 재질 문의가 제한 조건을 통과하지 못하면
        # 원래 verified_storage 범위로 되돌아가 우회 검색하지 않는다.
        return None, None
    scope = (
        _wood_baseboard_material_policy_scope(original.scope) if material_target else original.scope
    )
    support = question_plan.support_for(scoped_record, original.sub, original.plan, scope)
    if support in _ALLOWED:
        return support, original
    # 배경/공식 증분/원문/권리·출처 실패를 승격하지 않는다.
    if support is not None or not allow_projection or len(views) != 2:
        return None, None
    if (
        record.original is not None
        or not record.card_id
        or not record.citations
        or record.evidence.source_type != "reviewed_claim"
        or not validation._usable_evidence(record.evidence)
    ):
        return None, None
    projected = views[1]
    # 기존 대상/의도 게이트에서 탈락한 경우만 검토한다.
    original_scope = original.scope
    topic_mismatch = not ev._topic_fit(record, original.sub, original.plan) or not ev._topic_fit(
        record, original_scope.sub, original_scope.plan
    )
    old_goals = (
        {original.sub.intent}
        if getattr(original.plan, "question_frame_projection", False)
        else ev.goal_set(original_scope.sub)
    )
    goal_mismatch = bool(old_goals and not old_goals & record.intents)
    if not (topic_mismatch or goal_mismatch):
        return None, None
    if not ({family(t) for t in record.subjects} & _families(projected.sub.text)):
        return None, None
    # 원문 전체의 적용 제한, scope 충돌 및 출처 종류 제한도 보존.
    full_question = ev.policy_question(original_scope.sub, original_scope.plan)
    _, excluded_kinds = bm25.policy_of(full_question + " " + original_scope.restrictions)
    if ev._scope_conflict("", full_question, record.body):
        return None, None
    for item in record.citations:
        policy = ev.source_policy.entry(item)
        if item.doc.kind in excluded_kinds:
            return None, None
        if policy and (
            ev._scope_conflict(policy.scope, full_question, record.body)
            or ev._negated_source_scope(policy.scope, original_scope.negated_clauses)
        ):
            return None, None
    # 전체 문장을 원문 그대로 유지한 projected plan에 기존 정책을 적용.
    # 조건부 후보로만 제공하며 선택 근거/생성/검토에는 원래 owner 사용.
    allowed = question_plan.support_for(record, projected.sub, projected.plan, projected.scope)
    return ("conditional", projected) if allowed in _ALLOWED else (None, None)


def _base_index(kb):
    """R18/R22 wrapper는 원본 색인을, base-only 런타임은 자기 자신을 반환."""
    return getattr(kb, "base", kb)


def support_for(kb, plan, sub, evidence_id):
    """감사/재생용: 기존 정책 또는 적법한 요청 절에서 허용된 지원 수준."""
    masked = generation.search_plan(plan)
    found = next((s for s in masked.subquestions if s.id == sub.id), None)
    if found is None or sub not in plan.subquestions:
        return None
    record = kb.records.get(evidence_id)
    if record is None:
        return None
    return _support(
        record, scope_views(masked, found), allow_projection=evidence_id in _base_index(kb).records
    )[0]


def eligible_matches(kb, plan, batch):
    """원본 identity와 요청별 exact policy를 실제 관측 후보마다 재검사."""
    canonical, issues = validation.canonical_matches(
        SearchResult(matches=list(batch), mode="r24"),
        kb,
        plan,
        max(1, len(batch)),
    )
    masked = generation.search_plan(plan)
    views = {s.id: scope_views(masked, s) for s in masked.subquestions}
    base = _base_index(kb)
    out = []
    for match in canonical:
        eid = match.evidence.id
        record = kb.records.get(eid)
        if record is None:
            issues.append("r24_missing_record")
            continue
        owners, supports = [], []
        for sid in match.subquestion_ids:
            actual, _ = _support(record, views.get(sid, ()), allow_projection=eid in base.records)
            if actual not in _ALLOWED:
                issues.append("r24_policy_ineligible")
                continue
            owners.append(sid)
            supports.append(actual)
        if owners:
            support = "conditional" if "conditional" in [match.support, *supports] else "direct"
            out.append(
                match.model_copy(update={"subquestion_ids": owners, "support": support}, deep=True)
            )
    return out, list(dict.fromkeys(issues))


_eligible = eligible_matches


def _wanted_roles(views):
    result = {}
    for view in views:
        text = view.scope.sub.text
        if getattr(view.plan, "question_frame_projection", False):
            from .question_plan import action_text

            text = action_text(text)
        for name, pattern, words, intents in _PERSPECTIVES:
            if view.sub.intent in intents or pattern.search(text):
                result[name] = (pattern, words)
    return result


def _perspectives(views, body):
    roles = _wanted_roles(views)
    found = {name for name, (pattern, _) in roles.items() if pattern.search(body)}
    # 배경 객체와 주된 요청의 연결 관점도 유지한다. 배경 객체만으로
    # 실제 작업을 추가하지 않으며 eligibility에는 사용하지 않는다.
    context = _families(views[0].scope.sub.text) - {family(views[0].sub.subject)}
    if found:
        found.update("context:" + t for t in context & _families(body))
    return frozenset(found)


def _comparison_targets(plan, sub):
    """Use literal alternatives of a neutral, validated comparison owner."""
    if (
        not getattr(plan, "question_frame_projection", False)
        or sub.intent != "meaning"
        or plan.decision_impact != "general"
        or plan.risk_flags
        or plan.explicit_conditions
        or plan.unknown_conditions
        or sub not in plan.subquestions
        or sub.text != sub.request_quote
        or not _COMPARE.search(sub.request_quote)
        or _RESTRICT.search(sub.request_quote)
        or _AMBIGUOUS.search(sub.request_quote)
        or ev._NEGATED_SCOPE.search(sub.request_quote)
    ):
        return ()
    owner_atoms = [a for a in plan.atoms if a.subquestion_id == sub.id]
    roots = [
        a
        for a in owner_atoms
        if a.kind == "request" and a.relation == "compares" and a.request_quote == sub.request_quote
    ]
    if len(roots) != 1:
        return ()
    root = roots[0]
    targets = tuple(
        dict.fromkeys(
            a.request_quote
            for a in owner_atoms
            if a.kind == "facet"
            and a.role == "comparison_alternative"
            and a.relation == "alternative_of"
            and a.id in root.related_atom_ids
            and root.id in a.related_atom_ids
            and a.request_quote
            and sub.request_quote.count(a.request_quote) == 1
        )
    )
    return targets if len(targets) >= 2 else ()


def _comparison_definition_hits(targets, body):
    """A term used as the subject of an explanatory clause is a recall hint."""
    hits = set()
    for target in targets:
        # A mention inside a different component's example is not coverage.
        # Copula/role grammar is a ranking signal only; review decides entailment.
        pattern = (
            r"(?:^|[.!?。！？\n])\s*"
            + re.escape(target)
            + r"\s*(?:은|는|이|가)\s*[^.!?。！？\n,]{2,180}?"
            + r"(?:이에요|예요|입니다|이다|이고|이며|(?:역할|기능)\s*(?:을|를))"
        )
        if re.search(pattern, body):
            hits.add(target)
    return frozenset(hits)


def _quality(kb, plan, sub, match, views):
    body = validation.evidence_text(match.evidence)
    base = getattr(kb, "base", kb)
    record = kb.records[match.evidence.id]
    groups = _r22_groups(plan, sub, views[0].scope)
    q, hits = _r22_quality(kb, plan, sub, match, groups)
    # 원문 전체의 요구 관련성과 좁은 요청 절의 관련성 중 유효한 큰 값.
    for view in views[1:]:
        vgroups = _r22_groups(view.plan, view.sub, view.scope)
        projected_q, _ = _r22_quality(kb, view.plan, view.sub, match, vgroups)
        q = max(q, projected_q)
    target = _families(views[0].scope.sub.text)
    actual = _families(body)
    literal = retrieval_rules._signal(base, views[0].scope.sub.text, body)
    roles = _perspectives(views, body)
    wood_baseboard_material = _wood_baseboard_material_record(record, views[0]) is not record
    related = not target or bool(target & actual) or literal >= 0.15 or wood_baseboard_material
    if not related:
        roles = frozenset()
        q *= 0.78
    # 본문에 나타나는 주제/행위와 검토된 카드의 상담 목적을 함께
    # 사용한다. 다른 목적의 부수적인 일치어가 직접 요청을 앞서지 않는다.
    if sub.intent in record.intents and related:
        q += 0.10
    if (
        sub.intent != "price"
        and not _FINANCIAL_BODY.search(views[0].scope.sub.text)
        and _FINANCIAL_BODY.search(body)
    ):
        q *= 0.68
    if _DOCUMENT_REQUEST.search(views[0].scope.sub.text):
        if _DOCUMENT_BODY.search(body):
            q += 0.27
        else:
            q *= 0.72
    # 명시된 작업 대상만 유지하는 경우 전체 교체 등 다른 범위의 근거는
    # 우선하지 않는다. 적용 가능 여부 자체는 기존 policy에서만 판정.
    exclusive = [m.group(1) for m in _EXCLUSIVE.finditer(views[0].scope.sub.text)]
    if exclusive and _ALTERNATE_SCOPE.search(body):
        q *= 0.58
    if exclusive:
        # 실제 색인에 검토된 카드의 검색 문맥은 범위 정합성의 힌트로만
        # 사용하며, 원문 없는 주장을 허용하는 근거가 될 수 없다.
        if any(re.search(re.escape(x) + r"\s*만", body) for x in exclusive):
            q += 0.17
        elif any(re.search(re.escape(x) + r"\s*만", record.search_text) for x in exclusive):
            q += 0.15
        else:
            q *= 0.86
    return round(q, 12), hits, roles


def rank_candidates(kb, plan, batches, limit=FINAL_LIMIT):
    """기록된 canonical 후보만 선택. 측면 신규성과 관련성을 함께 평가."""
    if not 1 <= limit <= POOL_LIMIT:
        raise ValueError("R24 candidate limit")
    pool, issues = {}, []
    positions = defaultdict(dict)
    for batch in batches:
        # canonical_matches는 점수순으로 정렬하지만 실제 pool 순위와
        # owner는 그대로 검증해 기록 순위 신호를 보존한다.
        eligible, found = eligible_matches(kb, plan, batch)
        issues.extend(found)
        rank_by_id = {m.evidence.id: i for i, m in enumerate(batch)}
        for match in eligible:
            eid = match.evidence.id
            for sid in match.subquestion_ids:
                pos = rank_by_id[eid]
                positions[sid][eid] = min(pos, positions[sid].get(eid, pos))
            if eid in pool:
                old = pool[eid]
                match = old.model_copy(
                    update={
                        "subquestion_ids": list(
                            dict.fromkeys([*old.subquestion_ids, *match.subquestion_ids])
                        ),
                        "support": "conditional"
                        if "conditional" in {old.support, match.support}
                        else "direct",
                        "score": max(old.score, match.score),
                    },
                    deep=True,
                )
            pool[eid] = match
    if not pool:
        return [], list(dict.fromkeys(issues))
    records = {eid: kb.records[eid] for eid in pool}
    duplicate = {eid: record.duplicate_group or eid for eid, record in records.items()}
    cards = {eid: record.card_id or pool[eid].evidence.doc_id for eid, record in records.items()}
    grams = {
        eid: retrieval_rules._grams(validation.evidence_text(match.evidence))
        for eid, match in pool.items()
    }
    by_sid, features, definition_hits = {}, {}, {}
    for sub in plan.subquestions:
        views = scope_views(plan, sub)
        if not views:
            continue
        sid = sub.id
        comparison_targets = _comparison_targets(plan, sub)
        by_sid[sid] = [eid for eid, match in pool.items() if sid in match.subquestion_ids]
        for eid in by_sid[sid]:
            q, hits, roles = _quality(kb, plan, sub, pool[eid], views)
            features[sid, eid] = (round(q + 0.035 / (1 + positions[sid][eid] / 5), 12), hits, roles)
            definition_hits[sid, eid] = _comparison_definition_hits(
                comparison_targets,
                validation.evidence_text(pool[eid].evidence),
            )
    selected = {}
    occupied = set()
    used, covered, covered_roles, card_counts = (defaultdict(set) for _ in range(4))
    chosen_grams = defaultdict(list)
    covered_definitions = defaultdict(set)

    def pick(sid):
        choices = [
            eid for eid in by_sid[sid] if eid not in selected and duplicate[eid] not in occupied
        ]
        if not choices:
            return False
        best = max(features[sid, e][0] for e in choices)

        def priority(eid):
            q, hits, roles = features[sid, eid]
            if q < best * 0.58:
                return q, eid
            new_roles = roles - covered_roles[sid]
            new_hits = hits - covered[sid]
            gain = 0.075 * len(new_roles) + 0.045 * len(new_hits)
            novelty = max(
                (
                    len(grams[eid] & old) / max(1, len(grams[eid] | old))
                    for old in chosen_grams[sid]
                ),
                default=0.0,
            )
            # 신규 관점이 있는 같은 카드 문장은 보존하되 반복은 낮춘다.
            bonus = 0.025 if cards[eid] not in card_counts[sid] else 0
            score = q + min(0.32, gain) + bonus - 0.13 * novelty
            return round(score, 12), eid

        # Keep a direct explanatory contribution for each actually compared
        # alternative before filling the remaining pool with generic relevance.
        # All choices have already passed the original canonical eligibility.
        definition_choices = [
            eid for eid in choices if definition_hits[sid, eid] - covered_definitions[sid]
        ]
        if definition_choices:
            eid = max(
                definition_choices,
                key=lambda e: (
                    len(definition_hits[sid, e] - covered_definitions[sid]),
                    priority(e),
                ),
            )
        else:
            eid = max(choices, key=priority)
        selected[eid] = pool[eid]
        occupied.add(duplicate[eid])
        for owner in pool[eid].subquestion_ids:
            if (owner, eid) not in features:
                continue
            _, hits, roles = features[owner, eid]
            used[owner].add(eid)
            covered[owner].update(hits)
            covered_roles[owner].update(roles)
            covered_definitions[owner].update(definition_hits[owner, eid])
            card_counts[owner].add(cards[eid])
            chosen_grams[owner].append(grams[eid])
        return True

    order = sorted(by_sid, key=lambda sid: (len({duplicate[e] for e in by_sid[sid]}), sid))
    while len(selected) < limit:
        progress = False
        for sid in sorted(order, key=lambda sid: len(used[sid])):
            if len(selected) >= limit:
                break
            progress |= pick(sid)
        if not progress:
            break
    # canonical identity 검사에서 순서가 뒤집히지 않도록 실제 정렬 결과를
    # 단조로운 ordinal score로 기록. 의미/확률 점수는 아니다.
    ranked = [
        m.model_copy(update={"score": float(len(selected) - i)}, deep=True)
        for i, m in enumerate(selected.values())
    ]
    return ranked, list(dict.fromkeys(issues))


def _lexical_lanes(kb, plan):
    """기존 base 색인에서 실제 BM25 결과만, 검색어를 적격성으로 쓰지 않는다."""
    base = _base_index(kb)
    out = []
    for sub in plan.subquestions:
        views = scope_views(plan, sub)
        if not views:
            continue
        allowed = {}
        material_check_query = False
        for eid, record in base.records.items():
            support, view = _support(record, views)
            if support not in _ALLOWED:
                continue
            qsubjects = ev.subject_set(view.sub, view.plan) - topics.CONTEXT_TOPICS
            qgrams = ev.meaningful_grams(f"{view.sub.subject} {view.sub.text}")
            if not qsubjects and len(qgrams & ev.meaningful_grams(record.body)) < min(
                2, len(qgrams)
            ):
                continue
            allowed[eid] = support
            if (
                _wood_baseboard_material_target(record, views[0])
                and _wood_baseboard_material_record(record, views[0]) is not record
            ):
                material_check_query = True
        if not allowed:
            continue
        queries = [v.scope.sub.text for v in views]
        if material_check_query:
            queries.append("목재 자재 점검")
        substrate_query = question_plan.substrate_precheck_query(plan, sub, views[0].scope)
        if substrate_query:
            queries.append(substrate_query)
        # Separate literal alternatives can share one taxonomy subject. Search
        # each without changing the approved owner, scope, or search-call cap.
        queries.extend(f"{target} 정의 역할 기능" for target in _comparison_targets(plan, sub))
        # 대상 어휘는 실제 요청 절의 표준 별칭과 원문 라벨에서만 얻는다.
        primary = " ".join(retrieval_rules._labels(views[-1].scope.sub.text)[:3])
        if not primary and sub.subject in topics.BY_TOPIC:
            primary = topics.BY_TOPIC[sub.subject].aliases
        roles = _wanted_roles(views)
        queries.extend(f"{primary} {words}" for _, words in roles.values())
        queries = list(dict.fromkeys(retrieval_rules._clean(q) for q in queries if q))[:_LANE_LIMIT]
        scores = defaultdict(float)
        for i, query in enumerate(queries):
            found = bm25._bm25(
                base.lexical,
                query,
                n=_LANE_HITS,
                only=lambda item, allowed=allowed: item.chunk.ref in allowed,
            )
            for rank, item in enumerate(found, 1):
                scores[item.chunk.ref] += (1.0 if i < len(views) else 0.55) / (60 + rank)
        out.extend(
            ev.match_for(base.records[eid], allowed[eid], [sub.id], score)
            for eid, score in sorted(scores.items(), key=lambda x: (-x[1], x[0]))
        )
    return out


class R24Search:
    """기록기 안에서 R22 검색 한 번 및 추가 로컬 관점 검색을 결합."""

    def __init__(self, base_search):
        self.base_search = base_search

    async def search(self, kb, plan, *, mode, limit):
        if not 1 <= limit <= POOL_LIMIT:
            raise ValueError("R24 observation limit")
        previous = await R22Search(self.base_search).search(kb, plan, mode=mode, limit=limit)
        if mode == "oracle" or not getattr(plan, "requirement_mode", False):
            return previous
        if "query_embedding_failed_bm25_fallback" in previous.warnings:
            return previous
        local = await asyncio.to_thread(_lexical_lanes, kb, plan)
        ranked, issues = rank_candidates(kb, plan, [previous.matches, local], limit)
        covered = {sid for m in ranked for sid in m.subquestion_ids}
        return previous.model_copy(
            update={
                "matches": ranked,
                "unresolved_subquestions": [s.id for s in plan.subquestions if s.id not in covered],
                "warnings": list(
                    dict.fromkeys([*previous.warnings, *issues, "r24_scope_perspective_pool"])
                ),
                "reranker_used": True,
            },
            deep=True,
        )


def gap_targets(kb, plan, ranked, unresolved):
    return _r22_gap_targets(kb, plan, ranked, unresolved)


async def retrieve(run, plan):
    """기존 dense 요청 형식 유지, 기록 pool30, 최종12, gap 검색 최대 한 번."""
    if not plan.subquestions or run.search_left <= 0 or run.trace.api_failed:
        return []
    old_mode, old_options = run.mode, run.options
    limit = min(FINAL_LIMIT, old_options.evidence_limit)
    try:
        run.options = old_options.model_copy(update={"evidence_limit": POOL_LIMIT})
        run.mode = "rerank"
        first, unresolved = await run.search(query_plan(plan))
        ranked, issues = rank_candidates(run.kb, plan, [first], limit)
        run.trace.validation_issues.extend(issues)
        gaps = gap_targets(run.kb, plan, ranked, unresolved)
        if gaps and run.search_left and not run.trace.api_failed:
            run.mode = "bm25"
            second, _ = await run.search(
                query_plan(plan, second=True, targets=gaps, matches=ranked)
            )
            ranked, issues = rank_candidates(run.kb, plan, [first, second], limit)
            run.trace.validation_issues.extend(issues)
            run.trace.warnings.append("r24_lexical_gap_search")
        return ranked
    finally:
        run.mode, run.options = old_mode, old_options
