"""도배 상담의 키워드·의미 검색 후보 결합."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from time import perf_counter
from typing import TYPE_CHECKING

from app.agent import usage_diagnostics
from app.knowledge import bm25, extract, search3, search_diagnostics, summaries

from .question import FURNITURE, ONE_WALL, Conditions, SearchCondition, conditions_for

if TYPE_CHECKING:
    from app.agent.v3.answer import KB

_TILE_WALLPAPER = re.compile(
    r"(?:타일\s*(?:벽(?:면)?|바탕(?:면)?)\s*(?:위|에|의)|타일\s*위)"
    r"[^\n.?!]{0,45}(?:도배|벽지)"
)
_FURNITURE_PREP = re.compile(r"옮기|이동|보양|보호|덮어")
_PARTIAL_WALLPAPER = re.compile(r"부분\s*(?:도배|시공|보수)")
_QUERY_LIMIT = 80  # search3는 앞 80자만 쓴다.
_WRAPPED_LINE = re.compile(r"\n[ \t]*(?=[가-힣])")

# 기준 자료의 행 키, 본문 지문, 적용 조건별 발췌 구절. 본문이 바뀌면 다시 검토한다.
_REVIEWED: dict[str, tuple[str, dict[str, str]]] = {
    "05_lhcs_wallpaper_rag/WP-0010": (
        "d2d6374392d4bae8",
        {
            "material_storage": (
                "건조하고 청결하며 환기가 원활한 장소에 보관하고 제품훼손이 발생하지 않도록 한다."
            ),
        },
    ),
    "consult_knowledge_rag/construction:lx-865-003": (
        "304a6d8e3b81b7de",
        {
            "post_installation": (
                "마무리는 창문과 출입문을 닫아 찬 바람을 막고 일정한 온도에서 말리며, "
                "다 붙은 뒤 들뜨거나 벌어진 곳을 점검한다."
            ),
        },
    ),
    "consult_knowledge_rag/materials_cost:lx_guide_wallpaper#009": (
        "ec730cd27fb27a79",
        {
            "post_installation": "도배 뒤에는 창문을 닫아 바깥 바람을 막고 직사광선을 피해 자연 건조해요."
        },
    ),
}


def _excerpt_text(text: str) -> str:
    # 적재 문맥은 검색에만 쓰고, 발췌는 원문 본문에서 PDF 줄바꿈을 이어서 한다.
    body = text.split("\n[원문]\n", 1)[-1]
    return _WRAPPED_LINE.sub(" ", body)


def _search_query(question: str, conditions: Conditions) -> str:
    if conditions.tile_surface:
        terms = ["타일 바탕면"]
    else:
        terms = []
        if conditions.lifting:
            terms.append("벽지 들뜸 박리 바탕면")
        if conditions.moisture:
            terms.append("벽지 습기 바탕면 점검")
        if conditions.furniture:
            terms.append(
                "거주 중 도배 가구 제자리 보양"
                if conditions.furniture_action == "keep"
                else "거주 중 도배 가구 이동 보양"
            )
        if conditions.one_wall:
            terms.append("부분 도배 벽 한 면 경계 마감")
    prefix = " ".join(terms)
    query = prefix
    # 확인 사항에 담긴 바탕·시점은 다시 붙이지 않아 질문 표현이 검색어를 덮지 않게 한다.
    for kind in ("check", "target"):
        for condition in conditions.search_conditions:
            term = condition.term
            if condition.kind != kind or not term or term in query:
                continue
            expanded = f"{query} {term}".lstrip()
            if len(expanded) <= _QUERY_LIMIT:
                query = expanded
        if query == prefix:
            return " ".join([*terms, question])
    return query


def is_tile_wallpaper_evidence(kb: KB, ref: str) -> bool:
    item = kb.ix.by_ref.get(ref)
    if item is None or item.doc.kind not in {
        "kcs",
        "official",
        "gov_guide",
        "maker",
        "maker_guide",
    }:
        return False
    scope = search3.scopes(kb.ix, kb.tags).get(ref, frozenset())
    if "dobae" not in scope and scope != {"common"}:
        return False
    # 바닥 타일에 접한 일반 벽의 기준과 타일 자체에 도배하는 기준을 구분한다.
    return bool(_TILE_WALLPAPER.search(item.chunk.text))


@usage_diagnostics.stage("dobae_search")
def _search(kb: KB, question: str, conditions: Conditions) -> bm25.Result:
    started = perf_counter() if search_diagnostics.active.get() is not None else None
    query = _search_query(conditions.lookup_text or question, conditions)
    scopes = search3.scopes(kb.ix, kb.tags)
    dense = tuple(
        dict.fromkeys(
            rid
            for rid in kb.vector_rids.get(("dobae", question), ())
            if (item := kb.ix.by_rid.get(rid)) is not None
            and ("dobae" in scopes[item.chunk.ref] or scopes[item.chunk.ref] == {"common"})
        )
    )
    if dense:
        # 활성 색인에 남아 있는 후보만 기존 RRF에 전달한다. 별도 DB 조회는 하지 않는다.
        found = bm25.search(
            kb.ix,
            query,
            trade="도배",
            k=10 if started is not None else 8,
            policy_text=question,
            dense=dense,
        )
        # 실제 후보 8개는 유지하고 진단에만 같은 순위의 10위까지 남긴다.
        result = replace(found, hits=found.hits[:8])
        search_diagnostics.record_decision(
            "dobae_hybrid",
            {
                "dense_count": len(dense),
                "reranker": "not_installed",
            },
        )
        return search_diagnostics.record(
            query,
            result,
            top10=found.hits[:10],
            trades=("dobae",),
            actual_k=8,
            elapsed_ms=(perf_counter() - started) * 1000 if started is not None else None,
        )
    # 검색어를 보강해도 출처 제한은 고객의 원래 질문으로 판단한다.
    return search3.search(
        kb.ix,
        query,
        trades=["dobae"],
        tags=kb.tags,
        k=8,
        policy_text=question if query != question else None,
    )


def vector_query(question: str) -> str | None:
    """기존 서버 벡터 도구를 사용한다. DB·임베딩 호출은 공통 실행 경계가 맡는다."""
    return question.strip() or None


def reviewed_quotes(
    kb: KB,
    question: str,
    conditions: Conditions,
    scopes: set[str],
    other_checks: tuple[SearchCondition, ...],
) -> tuple[dict[str, extract.Quote], dict[SearchCondition, extract.Quote]]:
    """하나의 검색 결과에서 적용 조건별 근거와 그 밖의 질문별 발췌를 고른다."""
    observed = search_diagnostics.active.get()
    before = len(observed.searches) if observed is not None else 0
    result = _search(kb, question, conditions)
    by_scope: dict[str, extract.Quote] = {}
    other_hits = []
    for hit in result.hits:
        item = kb.ix.by_ref.get(hit.ref)
        if item is None:
            continue
        limit = extract.MAX_LEN.get(extract.display_of(item.doc.kind))
        if limit is None:
            continue
        text = " ".join(_excerpt_text(item.chunk.text).split())
        if (reviewed := _REVIEWED.get(item.chunk.rid)) is None:
            other_hits.append(replace(hit, text=text))
            continue
        digest, passages = reviewed
        if summaries.sha(item.chunk.text) != digest:
            continue
        for scope, passage in passages.items():
            if (
                scope in scopes
                and scope not in by_scope
                and len(passage) <= limit
                and passage in text
            ):
                by_scope[scope] = extract.Quote(
                    ref=hit.ref,
                    text=passage,
                    title=hit.title,
                    kind=item.doc.kind,
                    kind_ko=hit.source_type,
                    publisher=hit.publisher,
                    score=hit.score,
                )
    by_check = {}
    for condition in other_checks:
        if quotes := extract.pick(kb.ix, condition.term or condition.quote, other_hits, k=1):
            by_check[condition] = quotes[0]
    if observed is not None and len(observed.searches) > before:
        retained = {quote.ref for quote in (*by_scope.values(), *by_check.values())}
        observed.searches[-1].retained = retained
        observed.searches[-1].enough = bool(retained)
    return by_scope, by_check


def retrieve(kb: KB, question: str) -> bm25.Result:
    conditions = conditions_for(kb, question)
    result = _search(kb, question, conditions)
    if conditions.evidence_reviewed:
        return bm25.Result([], False, result.policy)
    if ("dobae", question) in kb.interpretations and (
        conditions.tile_surface
        or conditions.furniture
        or conditions.one_wall is not None
        or any(check.work_stage for check in conditions.search_conditions)
    ):
        # 정책이나 되물음으로 공통 응답을 쓰더라도 검토가 필요한 근거를 낱말로 채택하지 않는다.
        return bm25.Result([], False, result.policy)
    if conditions.focused_extract and conditions.evidence_focus:
        scopes = search3.scopes(kb.ix, kb.tags)
        # 도배와 함께 태그된 타 공종 기준은 이 발췌에서 빼고, 원문 표시 정책은 발췌기가 검사한다.
        direct = [
            replace(hit, text=_excerpt_text(hit.text))
            for hit in result.hits
            if scopes.get(hit.ref) == {"dobae"}
        ]
        quotes = (
            extract.pick(kb.ix, conditions.evidence_focus, direct, k=1) if result.enough else []
        )
        refs = {quote.ref for quote in quotes}
        return bm25.Result([hit for hit in direct if hit.ref in refs], bool(refs), result.policy)
    if conditions.tile_surface:
        hits = [hit for hit in result.hits if is_tile_wallpaper_evidence(kb, hit.ref)]
    elif conditions.furniture or conditions.one_wall:
        hits = []
        for hit in result.hits:
            text = kb.ix.by_ref[hit.ref].chunk.text
            if conditions.furniture and not (
                FURNITURE.search(text) and _FURNITURE_PREP.search(text)
            ):
                continue
            if conditions.one_wall and not (
                _PARTIAL_WALLPAPER.search(text) or ONE_WALL.search(text)
            ):
                continue
            hits.append(hit)
    else:
        return result
    enough = bool(hits and result.enough and hits[0].ref == result.hits[0].ref)
    return bm25.Result(hits, enough, result.policy)


def question_context(kb: KB, question: str, previous: str) -> str:
    """기존 해석 한 번에 근거 후보를 함께 검토한다. 원문은 데이터로만 전달한다."""
    result = _search(kb, question, Conditions())
    candidates = []
    positions = []
    for rank, hit in enumerate(result.hits[:6], 1):
        item = kb.ix.by_ref.get(hit.ref)
        if item is None or extract.display_of(item.doc.kind) == "none":
            continue
        body = " ".join(_excerpt_text(item.chunk.text).split())
        text = body[:600]
        candidates.append(
            {
                "ref": hit.ref,
                "text": text,
                "max_chars": extract.MAX_LEN[extract.display_of(item.doc.kind)],
                "source_type": item.doc.kind,
            }
        )
        positions.append(
            {
                "ref": hit.ref,
                "rid": item.chunk.rid,
                "rank": rank,
                "body_start": 0,
                "body_end": len(text),
                "body_chars": len(body),
                "truncated": len(body) > len(text),
                "offset_basis": "normalized_body",
            }
        )
    search_diagnostics.record_decision(
        "dobae_candidates", {"candidates": positions, "retrieved_count": len(result.hits)}
    )
    return json.dumps(
        {"previous": previous, "evidence_candidates": candidates},
        ensure_ascii=False,
    )


@usage_diagnostics.stage("dobae_quote_validation")
def selected_quotes(kb: KB, conditions: Conditions) -> list[extract.Quote]:
    """해석이 채택한 구절도 실제 원문·표시 정책·공종 범위를 다시 검증한다."""
    scopes = search3.scopes(kb.ix, kb.tags)
    result = []
    for selected in conditions.evidence_quotes:
        item = kb.ix.by_ref.get(selected.ref)
        if item is None:
            search_diagnostics.record_decision("dobae_grounding", {"reason": "missing_ref"})
            continue
        limit = extract.MAX_LEN.get(extract.display_of(item.doc.kind))
        scope = scopes.get(selected.ref, frozenset())
        text = " ".join(selected.quote.split())
        body = " ".join(_excerpt_text(item.chunk.text).split())
        reason = (
            "source_policy"
            if not limit
            else "quote_missing"
            if not text or text not in body
            else "quote_length"
            if len(text) > limit
            else "trade_scope"
            if "dobae" not in scope and scope != {"common"}
            else "accepted"
        )
        search_diagnostics.record_decision(
            "dobae_grounding",
            {
                "ref": selected.ref,
                "rid": item.chunk.rid,
                "reason": reason,
                "body_start": body.find(text) if text else None,
                "quote_chars": len(text),
                "offset_basis": "normalized_body",
            },
        )
        if reason != "accepted":
            continue
        result.append(
            extract.Quote(
                ref=selected.ref,
                text=text,
                title=item.doc.title,
                kind=item.doc.kind,
                kind_ko=item.doc.kind,
                publisher=item.doc.pub,
                score=1.0,
            )
        )
    return result
