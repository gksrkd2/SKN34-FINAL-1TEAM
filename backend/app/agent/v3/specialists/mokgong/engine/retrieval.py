"""독립 BM25 / exact cosine / RRF 검색 및 검증된 임베딩 캐시."""

from __future__ import annotations

import asyncio
import json
import math
import re
from collections import Counter
from collections.abc import Awaitable, Callable, Mapping, Sequence
from pathlib import Path
from typing import Literal

from app.agent.v3.check import mask
from app.knowledge import bm25

from .. import topics
from .evidence import (
    goal_set,
    match_for,
    meaningful_grams,
    requirement_scope,
    subject_set,
    support_for,
)
from .index import MAX_EMBED_CHARS, MokgongIndex, canonical, digest
from .schemas import EvidenceMatch, KnowledgeIndex, QuestionPlan, SearchResult

Embedder = Callable[[list[str]], Awaitable[tuple[str, list[list[float]]] | None]]
Mode = Literal["bm25", "hybrid", "rerank", "oracle"]
CACHE_VERSION = "mokgong-embedding-cache-v1"
_HASH = re.compile(r"[0-9a-f]{64}")


def _unit(vector: Sequence[float], dimensions: int) -> tuple[float, ...]:
    if len(vector) != dimensions:
        raise ValueError("임베딩 차원 불일치")
    if any(isinstance(x, bool) or not isinstance(x, (int, float)) for x in vector):
        raise ValueError("임베딩 값 형식 오류")
    result = tuple(float(x) for x in vector)
    if not all(math.isfinite(x) for x in result):
        raise ValueError("유한하지 않은 임베딩")
    norm = math.hypot(*result)
    if not math.isfinite(norm) or norm == 0:
        raise ValueError("영벡터 또는 잘못된 임베딩 크기")
    return tuple(x / norm for x in result)


class EmbeddingCache:
    """정확한 300자 이하 입력의 SHA256 + 모델 + 차원으로만 재사용.

    원문/질문 텍스트·키는 저장하지 않는다. 실제 공급자 호출은
    명시적으로 주입된 embedder에서만 일어난다.
    """

    def __init__(
        self,
        model: str = "text-embedding-3-small",
        dimensions: int = 1536,
        vectors: Mapping[str, Sequence[float]] | None = None,
    ):
        if not model.strip() or dimensions < 1:
            raise ValueError("잘못된 임베딩 모델/차원")
        self.model = model
        self.dimensions = dimensions
        # 원 벡터를 저장하고 정규화한 벡터는 별도로 관리한다.
        self._vectors: dict[str, tuple[float, ...]] = {}
        self._normalized: dict[str, tuple[float, ...]] = {}
        if vectors:
            self._insert(vectors)

    def _insert(self, vectors: Mapping[str, Sequence[float]]) -> None:
        prepared = {}
        for key, v in vectors.items():
            if not _HASH.fullmatch(key):
                raise ValueError("임베딩 입력 해시 형식 오류")
            normalized = _unit(v, self.dimensions)
            prepared[key] = (tuple(float(x) for x in v), normalized)
        for key, (raw, norm) in prepared.items():
            self._vectors[key] = raw
            self._normalized[key] = norm

    @property
    def count(self) -> int:
        return len(self._vectors)

    def vector(self, key: str) -> tuple[float, ...] | None:
        return self._normalized.get(key)

    def missing(self, index: MokgongIndex) -> dict[str, str]:
        return {k: v for k, v in index.embedding_texts().items() if k not in self._vectors}

    def coverage(self, index: MokgongIndex) -> dict[str, int]:
        keys = index.embedding_texts().keys()
        return {"total": len(keys), "available": sum(k in self._vectors for k in keys)}

    async def populate(
        self,
        index: MokgongIndex,
        *,
        embedder: Embedder,
        batch_size: int = 64,
        max_batches: int | None = None,
    ) -> dict[str, int]:
        """승인된 호출자만 공급자 함수를 주입하여 문서 벡터를 채운다."""
        if not 1 <= batch_size <= 64:
            raise ValueError("임베딩 배치 크기 범위")
        if max_batches is not None and max_batches < 0:
            raise ValueError("잘못된 배치 상한")
        pending = list(self.missing(index).items())
        calls = 0
        inserted = 0
        for i in range(0, len(pending), batch_size):
            if max_batches is not None and calls >= max_batches:
                break
            batch = pending[i : i + batch_size]
            texts = [v for _, v in batch]
            if any(not t or len(t) > MAX_EMBED_CHARS for t in texts):
                raise ValueError("임베딩 입력 길이 위반")
            calls += 1
            output = await embedder(texts)
            if output is None:
                raise RuntimeError("임베딩 생성 실패")
            model, vectors = output
            if model != self.model or len(vectors) != len(batch):
                raise ValueError("임베딩 모델 또는 응답 개수 불일치")
            self._insert({key: vector for (key, _), vector in zip(batch, vectors, strict=True)})
            inserted += len(batch)
        return {"batches": calls, "inserted": inserted, **self.coverage(index)}

    def save(self, path: Path | str) -> None:
        path = Path(path)
        payload = {
            "format": CACHE_VERSION,
            "model": self.model,
            "dimensions": self.dimensions,
            "max_input_chars": MAX_EMBED_CHARS,
            "vectors": self._vectors,
        }
        envelope = {"sha256": digest(canonical(payload)), "payload": payload}
        path.parent.mkdir(parents=True, exist_ok=True)
        # 임시 파일 쓰기 후 교체. 원본 검색 데이터에는 쓰지 않는다.
        temp = path.with_name(path.name + ".tmp")
        temp.write_text(json.dumps(envelope, separators=(",", ":")), encoding="utf-8")
        temp.replace(path)

    @classmethod
    def load(
        cls,
        path: Path | str,
        *,
        model: str = "text-embedding-3-small",
        dimensions: int = 1536,
    ) -> EmbeddingCache:
        env = json.loads(Path(path).read_text(encoding="utf-8"))
        data = env["payload"]
        if (
            env["sha256"] != digest(canonical(data))
            or data["format"] != CACHE_VERSION
            or data["model"] != model
            or data["dimensions"] != dimensions
            or data["max_input_chars"] != MAX_EMBED_CHARS
        ):
            raise ValueError("임베딩 캐시 identity 또는 모델/차원 불일치")
        return cls(model, dimensions, data["vectors"])


def _queries(plan: QuestionPlan) -> dict[str, list[str]]:
    out = {}
    for sub in plan.subquestions:
        if getattr(plan, "requirement_mode", False):
            # 요구별 최초 질의와 확장만 사용한다. 전체 질문의 확장으로
            # 다른 요구 후보가 상위를 차지하지 않도록 한다.
            scope = requirement_scope(sub, plan)
            if scope is None:
                out[sub.id] = []
                continue
            candidates = [sub.text, *sub.queries[:3], topics.expansion(sub.text)]
            cap = 5
        else:
            candidates = [
                sub.text,
                f"{sub.subject} {sub.text}".strip(),
                *sub.queries,
                topics.expansion(sub.text),
            ]
            if len(plan.subquestions) == 1:
                candidates.extend(plan.queries)
            cap = 4
        # 최초 질의와 확장 질의를 함께 사용하되 모델의 다량 확장을 제한한다.
        seen = set()
        texts = []
        for q in candidates:
            q = " ".join(mask(q).split())[:MAX_EMBED_CHARS]
            if q and q not in seen:
                texts.append(q)
                seen.add(q)
            if len(texts) >= cap:
                break
        out[sub.id] = texts
    return out


def _fair_query_texts(queries: dict[str, list[str]]) -> list[str]:
    """모든 요구의 첫 질의부터 순환한다. 동일 문자열은 한 번만 임베딩."""
    return list(
        dict.fromkeys(
            batch[i]
            for i in range(max(map(len, queries.values()), default=0))
            for batch in queries.values()
            if i < len(batch)
        )
    )


def _requirement_matches(
    kb: MokgongIndex,
    per_sub: dict[str, list[tuple[str, str, float]]],
    limit: int,
) -> dict[str, EvidenceMatch]:
    """정책 통과 후보를 요구별로 최소 확보한 뒤 남은 예산을 순환 배분."""
    matches: dict[str, EvidenceMatch] = {}
    group_owner: dict[str, str] = {}
    used: dict[str, set[str]] = {sid: set() for sid in per_sub}
    cards_used: dict[str, set[str]] = {sid: set() for sid in per_sub}

    def pick(sid: str) -> bool:
        available = []
        for eid, support, score in per_sub[sid]:
            if support not in {"direct", "conditional"} or eid in used[sid]:
                continue
            rec = kb.records[eid]
            group = rec.duplicate_group or eid
            if group in group_owner and group_owner[group] != eid:
                # 동일 본문이더라도 다른 identity에 요청을 옮기지 않는다.
                continue
            if len(matches) >= limit and eid not in matches:
                continue
            available.append((eid, support, score))
        if not available:
            return False
        chosen = available[0]
        if used[sid]:
            # 최상위 후보와 유사한 점수라면 아직 쓰지 않은 카드/원자료를
            # 우선한다. 한 카드의 다른 필수 근거를 하드캡으로 버리지 않는다.
            best_score = chosen[2]
            for candidate in available:
                eid, _, score = candidate
                if score < best_score * 0.85:
                    break
                rec = kb.records[eid]
                key = rec.card_id or rec.evidence.doc_id
                if key not in cards_used[sid]:
                    chosen = candidate
                    break
        eid, support, score = chosen
        rec = kb.records[eid]
        used[sid].add(eid)
        cards_used[sid].add(rec.card_id or rec.evidence.doc_id)
        if eid in matches:
            match = matches[eid]
            match.subquestion_ids.append(sid)
            match.score = max(match.score, score)
            if support == "conditional":
                match.support = "conditional"
        else:
            matches[eid] = match_for(rec, support, [sid], score)
            group_owner[rec.duplicate_group or eid] = eid
        return True

    # 중복 충돌 시 다음 적격 후보를 탐색하므로 첫 후보 충돌로 인해
    # 요구 전체가 사라지지 않는다. 한도 미만이면 전 요구를 먼저 방문한다.
    # 적격 그룹이 적은 요구를 먼저 확보한다. 중복 그룹 충돌 때문에
    # 선택지가 넓은 요구가 유일한 근거를 선점하는 경우를 줄인다.
    reserve_order = sorted(
        per_sub,
        key=lambda sid: len(
            {
                kb.records[eid].duplicate_group or eid
                for eid, support, _ in per_sub[sid]
                if support in {"direct", "conditional"}
            }
        ),
    )
    for sid in reserve_order:
        pick(sid)
    while len(matches) < limit:
        progress = False
        for sid in per_sub:
            if len(matches) >= limit:
                break
            progress = pick(sid) or progress
        if not progress:
            break
    # 예산 소진 후에도 실제 동일 ID가 별도 요구에서 독립 검색된 경우에만
    # 미확보 요구에 연결할 수 있다.
    for sid in per_sub:
        if not used[sid]:
            pick(sid)
    return matches


def _cosine(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    return math.fsum(x * y for x, y in zip(a, b, strict=True))


class LocalSearch:
    """SearchPort 구현. 기본은 네트워크 없는 BM25."""

    def __init__(
        self,
        cache: EmbeddingCache | None = None,
        embedder: Embedder | None = None,
        *,
        max_query_texts: int = 24,
    ):
        if not 1 <= max_query_texts <= 64:
            raise ValueError("쿼리 임베딩 수 범위")
        self.cache = cache
        self.embedder = embedder
        self.max_query_texts = max_query_texts

    async def _query_vectors(
        self,
        kb: MokgongIndex,
        queries: dict[str, list[str]],
        mode: Mode,
        *,
        fair: bool = False,
    ) -> tuple[dict[str, tuple[float, ...]], list[str]]:
        if mode == "bm25":
            return {}, []
        if self.cache is None or self.embedder is None:
            return {}, ["dense_unavailable_bm25_fallback"]
        coverage = self.cache.coverage(kb)
        if not coverage["available"]:
            return {}, ["dense_index_empty_bm25_fallback"]
        warnings = []
        if coverage["available"] < coverage["total"]:
            warnings.append("partial_dense_index")
        texts = (
            _fair_query_texts(queries)
            if fair
            else list(dict.fromkeys(q for batch in queries.values() for q in batch))
        )
        if len(texts) > self.max_query_texts:
            warnings.append("query_embedding_limit")
        texts = texts[: self.max_query_texts]
        if not texts:
            return {}, warnings
        # 호출 경계에서도 개인정보를 가리고 질의 벡터는 파일에 저장하지 않는다.
        sanitized = {q: mask(q)[:MAX_EMBED_CHARS] for q in texts}
        sent = list(dict.fromkeys(sanitized.values()))
        try:
            output = await self.embedder(sent)
            if output is None:
                return {}, warnings + ["query_embedding_failed_bm25_fallback"]
            model, vectors = output
            if model != self.cache.model or len(vectors) != len(sent):
                raise ValueError("질의 임베딩 identity 불일치")
            normalized = {
                q: _unit(v, self.cache.dimensions) for q, v in zip(sent, vectors, strict=True)
            }
            return {q: normalized[sanitized[q]] for q in texts}, warnings
        except Exception:  # noqa: BLE001
            # 공급자 실패/예산 차단/잘못된 벡터는 실제 dense 사용으로 표시하지 않는다.
            return {}, warnings + ["query_embedding_failed_bm25_fallback"]

    async def search(
        self,
        kb: KnowledgeIndex,
        plan: QuestionPlan,
        *,
        mode: Mode,
        limit: int,
    ) -> SearchResult:
        if not isinstance(kb, MokgongIndex):
            raise TypeError("LocalSearch에는 MokgongIndex가 필요해요")
        if not 1 <= limit <= 30:
            raise ValueError("근거 개수 범위")
        if mode not in {"bm25", "hybrid", "rerank", "oracle"}:
            raise ValueError("알 수 없는 검색 모드")
        if mode == "oracle":
            return SearchResult(
                matches=[],
                mode=mode,
                unresolved_subquestions=[s.id for s in plan.subquestions],
                warnings=["oracle_requires_explicit_selections"],
            )
        if len({s.id for s in plan.subquestions}) != len(plan.subquestions):
            raise ValueError("하위 질문 ID 중복")
        queries = _queries(plan)
        vectors, warnings = await self._query_vectors(
            kb,
            queries,
            mode,
            fair=bool(getattr(plan, "requirement_mode", False)),
        )
        return await asyncio.to_thread(
            self._rank,
            kb,
            plan,
            mode,
            limit,
            queries,
            vectors,
            warnings,
        )

    def _rank(
        self,
        kb: MokgongIndex,
        plan: QuestionPlan,
        mode: Mode,
        limit: int,
        queries: dict[str, list[str]],
        vectors: dict[str, tuple[float, ...]],
        warnings: list[str],
    ) -> SearchResult:
        dense_used = False
        reranker_used = False
        requirement_mode = bool(getattr(plan, "requirement_mode", False))
        per_sub: dict[str, list[tuple[str, str, float]]] = {}
        # 원본 문서와 카드 주장 모두 같은 검색 identity를 사용한다.
        for sub in plan.subquestions:
            allowed = {}
            scope = requirement_scope(sub, plan) if requirement_mode else None
            if requirement_mode and scope is None:
                per_sub[sub.id] = []
                warnings.append("requirement_anchor_invalid")
                continue
            qgrams = meaningful_grams(f"{sub.subject} {sub.text}")
            qsubjects = subject_set(sub, plan) - topics.CONTEXT_TOPICS
            qgoals = goal_set(sub)
            for eid, rec in kb.records.items():
                support = (
                    support_for(rec, sub, plan, scope=scope)
                    if requirement_mode
                    else support_for(rec, sub, plan)
                )
                if support is None:
                    continue
                if requirement_mode and support == "background":
                    # 배경 근거가 직접 후보의 순위나 최종 예산을 점유하지 않게 한다.
                    continue
                overlap = qgrams & meaningful_grams(rec.body)
                # 명확한 대상이 없는 질의는 단순 일반어/벡터 유사도만으로
                # 범위가 불명확한 원문/카드를 선택하지 않는다.
                if not qsubjects and len(overlap) < min(2, len(qgrams)):
                    continue
                allowed[eid] = support
            fused: dict[str, float] = {}
            pool_size = max(20, min(60, limit * 3)) if requirement_mode else 20
            for n, q in enumerate(queries[sub.id]):
                weight = 1.0 if n == 0 else 0.55
                lexical = bm25._bm25(
                    kb.lexical,
                    q,
                    n=pool_size,
                    only=lambda x, allowed=allowed: x.chunk.ref in allowed,
                )
                for i, item in enumerate(lexical, 1):
                    eid = item.chunk.ref
                    fused[eid] = fused.get(eid, 0.0) + weight / (60 + i)
                query_vector = vectors.get(q)
                if query_vector is None or self.cache is None:
                    continue
                dense = []
                for eid in allowed:
                    candidates = [self.cache.vector(k) for k in kb.embedding_keys.get(eid, ())]
                    sim = max(
                        (_cosine(query_vector, v) for v in candidates if v is not None),
                        default=-1.0,
                    )
                    if sim > 0:
                        dense.append((eid, sim))
                dense.sort(key=lambda x: (-x[1], x[0]))
                for i, (eid, _) in enumerate(dense[:pool_size], 1):
                    fused[eid] = fused.get(eid, 0.0) + 0.75 * weight / (60 + i)
                    dense_used = True

            ordered = sorted(fused, key=lambda e: (-fused[e], e))[: max(30, pool_size)]
            if mode == "rerank" and ordered:
                reranker_used = True
                # 규칙 재순위는 적용 조건/대상/실제 본문 관련성만 보정한다.
                # 의미 모델 reranker를 사용했다고 주장하지 않는다.
                for eid in ordered:
                    rec = kb.records[eid]
                    body_overlap = len(qgrams & meaningful_grams(rec.body)) / max(1, len(qgrams))
                    subject_overlap = len(qsubjects & rec.subjects) / max(1, len(qsubjects))
                    intent_overlap = bool(qgoals & rec.intents)
                    support_bonus = 0.004 if allowed[eid] != "background" else 0.0
                    fused[eid] += (
                        0.008 * body_overlap
                        + 0.008 * subject_overlap
                        + 0.004 * intent_overlap
                        + support_bonus
                    )
                ordered.sort(key=lambda e: (-fused[e], e))
            if requirement_mode:
                # 전체 예산 안에서 요구마다 필요한 서로 다른 주장에 기회를 준다.
                # 기존 top5/동일 카드 3개 제한은 기존 경로에서만 유지한다.
                per_sub[sub.id] = [(eid, allowed[eid], fused[eid]) for eid in ordered]
                continue
            # 같은 카드의 다른 주장은 서로 다른 근거이므로 완전 중복만 접는다.
            # 직접 사용할 수 있는 후보를 우선하며 검색 문맥은 최대 1건.
            selected: list[tuple[str, str, float]] = []
            groups = set()
            card_counts: Counter = Counter()
            bg_count = 0
            for eid in sorted(ordered, key=lambda e: allowed[e] == "background"):
                rec = kb.records[eid]
                support = allowed[eid]
                group = rec.duplicate_group or eid
                if group in groups:
                    continue
                if rec.card_id and card_counts[rec.card_id] >= 3:
                    continue
                if support == "background" and bg_count >= 1:
                    continue
                if support == "background":
                    bg_count += 1
                groups.add(group)
                if rec.card_id:
                    card_counts[rec.card_id] += 1
                selected.append((eid, support, fused[eid]))
                if len(selected) >= 5:
                    break
            per_sub[sub.id] = selected

        if requirement_mode:
            matches = _requirement_matches(kb, per_sub, limit)
            usable = {sid for match in matches.values() for sid in match.subquestion_ids}
            if mode != "bm25" and not dense_used:
                warnings.append("dense_not_used")
            if reranker_used:
                warnings.append("rule_based_rerank_not_learned")
            return SearchResult(
                matches=list(matches.values()),
                mode=mode,
                unresolved_subquestions=[s.id for s in plan.subquestions if s.id not in usable],
                dense_used=dense_used,
                reranker_used=reranker_used,
                warnings=list(dict.fromkeys(warnings)),
            )

        # 하위 목적별 최소 한 후보를 먼저 선택한다. 같은 identity를 합쳐 전체 한도를 지킨다.
        matches: dict[str, EvidenceMatch] = {}
        group_owner: dict[str, str] = {}
        for i in range(5):
            for sub in plan.subquestions:
                choices = per_sub[sub.id]
                if i >= len(choices):
                    continue
                eid, support, score = choices[i]
                rec = kb.records[eid]
                group = rec.duplicate_group or eid
                owner = group_owner.get(group)
                if owner is not None and owner != eid:
                    # 동일 본문 그룹이라도 별개 출처의 범위가 다를 수 있어
                    # 다른 근거 ID에 하위 질문을 몰래 붙이지 않는다.
                    continue
                if eid in matches:
                    m = matches[eid]
                    if m.support == "background" and support != "background":
                        # 배경 결과를 직접 결과로 덮으면 기존 하위질문에서도 인용 가능한
                        # 것으로 오해되므로 직접 허용된 하위질문만 새로 유지한다.
                        matches[eid] = match_for(rec, support, [sub.id], max(m.score, score))
                    elif m.support != "background" and support == "background":
                        continue
                    else:
                        if sub.id not in m.subquestion_ids:
                            m.subquestion_ids.append(sub.id)
                        m.score = max(m.score, score)
                        if support == "conditional":
                            m.support = "conditional"
                elif len(matches) < limit:
                    matches[eid] = match_for(rec, support, [sub.id], score)
                    group_owner[group] = eid
        usable = {
            sid
            for match in matches.values()
            if match.support != "background"
            for sid in match.subquestion_ids
        }
        if mode != "bm25" and not dense_used:
            warnings.append("dense_not_used")
        if reranker_used:
            warnings.append("rule_based_rerank_not_learned")
        return SearchResult(
            matches=list(matches.values()),
            mode=mode,
            unresolved_subquestions=[s.id for s in plan.subquestions if s.id not in usable],
            dense_used=dense_used,
            reranker_used=reranker_used,
            warnings=list(dict.fromkeys(warnings)),
        )
