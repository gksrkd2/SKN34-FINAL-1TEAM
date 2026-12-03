"""목공 원문 identity와 검토 주장으로 만든 독립 색인."""

from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from app.knowledge import bm25, cards, sources, v3_csv

from .. import source_policy, topics
from .schemas import EvidenceItem

FORMAT_VERSION = "mokgong-index-v2.2"
MAX_EMBED_CHARS = 300
ROOT = Path(__file__).resolve().parents[7]
ENGINE_DATA = ROOT / "backend/app/agent/v3/specialists/mokgong/engine/data"


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def source_id(item: bm25.Item) -> str:
    # 검색 시 부여되는 K번호와 독립적인 본문 버전 identity.
    return f"source:{item.chunk.rid}@{digest(item.chunk.text)}"


@dataclass(frozen=True)
class Record:
    evidence: EvidenceItem
    search_text: str
    body: str
    subjects: frozenset[str]
    intents: frozenset[str]
    searchable: bool
    original: bm25.Item | None = None
    citations: tuple[bm25.Item, ...] = ()
    card_id: str = ""
    duplicate_group: str = ""


def _pieces(text: str, header: str) -> tuple[str, ...]:
    """300자 API 경계에 맞춰 본문 전체를 겹치는 의미 후보 조각으로 저장."""
    text = " ".join(text.split())
    header = " ".join(header.split())[:68]
    prefix = f"{header}\n" if header else ""
    size = MAX_EMBED_CHARS - len(prefix)
    if not text:
        return ()
    out = []
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        if end < len(text):
            # 끝에 가까운 문장/단어 경계가 있으면 그곳에서 자른다.
            cut = max(
                text.rfind(" ", start + size // 2, end), text.rfind(".", start + size // 2, end)
            )
            if cut > start:
                end = cut + 1
        out.append((prefix + text[start:end]).strip())
        if end == len(text):
            break
        start = max(start + 1, end - 24)
    return tuple(dict.fromkeys(out))


class MokgongIndex:
    """내부 검색 텍스트와 모델에 공개되는 근거를 분리한 읽기 전용 색인."""

    def __init__(
        self,
        records: list[Record],
        *,
        source_hashes: dict[str, str],
        card_count: int,
        source_count: int,
        rejected: list[dict[str, str]],
    ):
        by_id = {r.evidence.id: r for r in records}
        if len(by_id) != len(records):
            raise ValueError("중복 근거 identity")
        self.records = MappingProxyType(by_id)
        # 현 K번호 및 고정 manifest의 K번호를 분리한다.
        self.current_ref_to_id = MappingProxyType(
            {r.original.chunk.ref: r.evidence.id for r in records if r.original is not None}
        )
        fixed_refs = {}
        for r in records:
            if r.original is not None:
                policy = source_policy.entry(r.original)
                if policy is not None:
                    fixed_refs[policy.baseline_ref] = r.evidence.id
        card_claim_ids: dict[str, list[str]] = {}
        source_claim_ids: dict[str, list[str]] = {}
        for r in records:
            if r.card_id:
                card_claim_ids.setdefault(r.card_id, []).append(r.evidence.id)
                for linked in r.evidence.related_refs:
                    source_claim_ids.setdefault(linked, []).append(r.evidence.id)
        self.ref_to_id = MappingProxyType(fixed_refs)
        self.card_claim_ids = MappingProxyType({k: tuple(v) for k, v in card_claim_ids.items()})
        self.source_claim_ids = MappingProxyType({k: tuple(v) for k, v in source_claim_ids.items()})
        self._source_hashes = dict(source_hashes)
        self.card_count = card_count
        self.source_count = source_count
        self.rejected = tuple(dict(r) for r in rejected)
        # 실제 발췌 금지 원문도 검색에는 정책이 허용하는 범위에서만 사용한다.
        lexical_chunks = []
        lexical_docs = {}
        for rec in records:
            if not rec.searchable:
                continue
            e = rec.evidence
            lexical_docs[e.id] = bm25.Doc(title="", kind="", rel="")
            lexical_chunks.append(
                bm25.Chunk(
                    ref=e.id,
                    doc=e.id,
                    text=rec.search_text,
                    rid=e.id,
                )
            )
        self.lexical = bm25.build(lexical_chunks, lexical_docs, FORMAT_VERSION)
        self._texts: dict[str, str] = {}
        self.embedding_keys: dict[str, tuple[str, ...]] = {}
        for rec in records:
            if not rec.searchable:
                continue
            # 원문 인용과 별개인 색인 텍스트다. 제목/절은 각 조각의 문맥에 넣는다.
            e = rec.evidence
            # 임베딩은 본문 중심이다. 카드 전체 질문 키를 모든 주장 벡터에
            # 반복하거나 원문 뒤의 힌트만 별도 벡터로 만들지 않는다.
            if rec.card_id:
                aliases = " ".join(
                    topics.BY_TOPIC[t].aliases for t in sorted(rec.subjects) if t in topics.BY_TOPIC
                )
                header = aliases
            else:
                header = f"{e.title} {e.section}"
            pieces = _pieces(rec.body, header)
            keys = tuple(digest(t) for t in pieces)
            self.embedding_keys[e.id] = keys
            self._texts.update(zip(keys, pieces, strict=True))
        self.fingerprint = digest(
            canonical(
                {
                    "format": FORMAT_VERSION,
                    "inputs": self._source_hashes,
                    "records": [
                        [
                            r.evidence.id,
                            r.searchable,
                            digest(r.search_text),
                            self.embedding_keys.get(r.evidence.id, ()),
                            digest(canonical(r.evidence.model_dump(mode="json"))),
                        ]
                        for r in sorted(records, key=lambda r: r.evidence.id)
                    ],
                }
            )
        )

    @property
    def items(self) -> dict[str, EvidenceItem]:
        return {k: r.evidence.model_copy(deep=True) for k, r in self.records.items()}

    def get(self, evidence_id: str) -> EvidenceItem | None:
        rec = self.records.get(evidence_id)
        return rec.evidence.model_copy(deep=True) if rec else None

    def embedding_texts(self) -> dict[str, str]:
        return dict(self._texts)

    def manifest(self) -> dict:
        return {
            "format": FORMAT_VERSION,
            "fingerprint": self.fingerprint,
            "source_files": dict(self._source_hashes),
            "policy_sources": self.source_count,
            "cards": self.card_count,
            "indexed_cards": len(
                {r.card_id for r in self.records.values() if r.card_id and r.searchable}
            ),
            "records": len(self.records),
            "searchable_records": len(self.lexical.items),
            "types": dict(Counter(r.evidence.source_type for r in self.records.values())),
            "embedding_segments": len(self._texts),
            "embedding_max_chars": max(map(len, self._texts.values()), default=0),
            "rejected": list(self.rejected),
        }


def _source_record(item: bm25.Item, *, policy_source: bool, metadata: dict) -> Record:
    c, d = item.chunk, item.doc
    p = source_policy.entry(item)
    excluded = p is not None and p.retrieval == "exclude"
    can_search = policy_source and p is not None and not excluded
    direct = bool(
        can_search and p and p.raw_extract == "conditional" and p.retrieval == "conditional"
    )
    # 원문과 요약을 혼동하지 않는다. 원자료 요약도 검토된 카드 주장과는 별개다.
    scope = p.scope if p is not None else "card_provenance_only"
    body = c.text
    raw_note = p.raw_extract if p else "provenance_only"
    restrictions = [f"원문 사용 정책: {raw_note}", "출처 범위 밖 수치·현장 확정 금지"]
    if p is not None and p.retrieval == "background_only":
        restrictions.append("참고 전용: 직접 근거로 인용 금지")
    if excluded:
        restrictions.append("직접 제외 자료: 검색·답변 사용 금지")
    if not direct:
        restrictions.append("검토된 카드 주장과 별도로 원문 직접 노출 금지")
    scope_note = metadata.get("application_scope") or ""
    edition = (
        d.date or metadata.get("effective_date") or metadata.get("effective_date_original") or ""
    )
    # 기존 v3 CSV와 별도 검증 요지는 원전의 직인용으로 표시하지 않는다.
    summary = c.doc.startswith("v3:") or metadata.get("knowledge_form") == "verified_summary"
    e = EvidenceItem(
        id=source_id(item),
        stable_rid=c.rid,
        source_sha=digest(body),
        doc_id=c.doc,
        title=d.title,
        edition=edition,
        section=c.sec,
        original_excerpt=body if direct and not summary else "",
        reviewed_claim=body if direct and summary else "",
        source_type=("reviewed_claim" if summary else "original") if direct else "background",
        authority=d.kind,
        applicability="; ".join(x for x in (scope, scope_note) if x),
        exclusions=restrictions,
        parent_context=f"{d.title} · {c.sec}",
        related_refs=[],
        risk_class="source_policy",
        review_status=("verified_summary_identity" if summary else "verified_policy_identity")
        if p
        else "citation_identity_only",
        # 내부 검색 텍스트는 Record에만 둔다. 프롬프트/인용 필드에 복제하지 않는다.
        search_text="",
    )
    search_text = " ".join((d.title, c.sec, body, *c.hints)) if can_search else ""
    return Record(
        e,
        search_text,
        body,
        frozenset(topics.topics(f"{c.sec} {source_policy._body(item)}")),
        frozenset(topics.goals(body)),
        can_search,
        original=item,
        duplicate_group=p.duplicate_group or "" if p else "",
    )


def _units(card: cards.AnswerCard):
    for i, sentence in enumerate(card.answer):
        yield f"answer:{i}", sentence.text, sentence.cites
    for key in ("caution", "tip"):
        sentence = getattr(card, key)
        if sentence:
            yield key, sentence.text, sentence.cites
    if card.compare:
        for i, row in enumerate(card.compare.rows):
            yield (
                f"compare:{i}",
                " · ".join(
                    f"{col}: {cell}" for col, cell in zip(card.compare.cols, row.cells, strict=True)
                ),
                row.cites,
            )


def from_corpus(
    corpus: bm25.Index,
    card_list: list[cards.AnswerCard],
    citation_refs: dict,
    *,
    source_hashes: dict[str, str] | None = None,
    row_metadata: dict[str, dict] | None = None,
) -> MokgongIndex:
    """기존 데이터 조립 결과를 입력받아 재사용한다. 잘못된 identity는 승격하지 않는다."""
    row_metadata = row_metadata or {}
    if len(corpus.by_rid) != corpus.n or any(not c.chunk.rid for c in corpus.items):
        raise ValueError("원문 행 키 누락 또는 중복")
    policy_rows = [x for x in corpus.items if source_policy._known(x) is not None]
    records = [
        _source_record(x, policy_source=True, metadata=row_metadata.get(x.chunk.rid, {}))
        for x in policy_rows
    ]
    existing = {r.evidence.id for r in records}
    rejected = [
        {"id": x.chunk.rid, "reason": "source_policy_identity_mismatch"}
        for x in policy_rows
        if source_policy.entry(x) is None
    ]

    # K번호를 현재 색인의 행으로 추측하지 않는다. 검토 manifest의 rid·본문 해시·doc·kind 검증.
    resolved = {}
    for ref, identity in citation_refs.items():
        if not isinstance(identity, list) or len(identity) != 4:
            raise ValueError("잘못된 카드 출처 manifest")
        rid, sha, doc, kind = identity
        item = corpus.by_rid.get(rid)
        if item and (digest(item.chunk.text), item.chunk.doc, item.doc.kind) == (sha, doc, kind):
            resolved[ref] = item

    for card in card_list:
        card_name = card.id.removeprefix("mokgong.")
        profile = topics.PROFILES.get(card_name)
        if (
            card.trade != "mokgong"
            or card.verified.status not in {"author_checked", "ok"}
            or profile is None
        ):
            rejected.append({"id": card.tag, "reason": "unreviewed_or_unprofiled_card"})
            continue
        declared = {s.ref: s for s in card.sources}
        if len(declared) != len(card.sources):
            rejected.append({"id": card.tag, "reason": "duplicate_card_source"})
            continue
        for slot, text, refs in _units(card):
            unit_id = f"{card.tag}:{slot}"
            linked = []
            reason = ""
            for ref in refs:
                item = resolved.get(ref)
                declared_source = declared.get(ref)
                if item is None or declared_source is None:
                    reason = "citation_identity_mismatch"
                    break
                if (declared_source.title, declared_source.kind, declared_source.publisher) != (
                    item.doc.title,
                    item.doc.kind,
                    item.doc.pub,
                ):
                    reason = "citation_metadata_mismatch"
                    break
                known = source_policy._known(item)
                policy = source_policy.entry(item)
                if known and (policy is None or known.retrieval == "exclude"):
                    reason = "citation_policy_excluded_or_changed"
                    break
                linked.append(item)
            if reason or not linked:
                rejected.append({"id": unit_id, "reason": reason or "missing_citation"})
                continue

            linked_ids = list(dict.fromkeys(source_id(item) for item in linked))
            for item in linked:
                rid = source_id(item)
                if rid not in existing:
                    records.append(
                        _source_record(
                            item,
                            policy_source=False,
                            metadata=row_metadata.get(item.chunk.rid, {}),
                        )
                    )
                    existing.add(rid)

            claim_hash = digest(
                canonical(
                    {
                        "card": card.tag,
                        "slot": slot,
                        "text": text,
                        "sources": sorted(linked_ids),
                        "profile": profile,
                        "verified": card.verified.model_dump(mode="json"),
                    }
                )
            )
            stable_rid = f"{card.tag}:{slot}"
            claim_id = f"claim:{stable_rid}@{claim_hash}"
            scope_notes = list(
                dict.fromkeys(
                    (
                        source_policy.entry(item).scope
                        if source_policy.entry(item)
                        else "card_provenance_only"
                    )
                    for item in linked
                )
            )
            e = EvidenceItem(
                id=claim_id,
                stable_rid=stable_rid,
                source_sha=claim_hash,
                doc_id=card.id,
                title=" / ".join(dict.fromkeys(item.doc.title for item in linked)),
                edition=" / ".join(
                    dict.fromkeys(item.doc.date for item in linked if item.doc.date)
                ),
                section=" / ".join(
                    dict.fromkeys(item.chunk.sec for item in linked if item.chunk.sec)
                ),
                reviewed_claim=text,
                original_excerpt="",
                source_type="reviewed_claim",
                authority="reviewed_card:"
                + ",".join(dict.fromkeys(item.doc.kind for item in linked)),
                applicability=(
                    "대상: "
                    + ", ".join(profile[0])
                    + "; 상담 목적: "
                    + ", ".join(profile[1])
                    + "; 원자료 범위: "
                    + ", ".join(scope_notes)
                ),
                exclusions=[
                    "검토된 문장 범위만 사용; 원문 인용 허가를 뜻하지 않음",
                    "현장 조건·수치·안전 확정으로 확대하지 않음",
                ],
                parent_context=f"{card.tag} · {card.kind} · {slot}",
                related_refs=linked_ids,
                risk_class=",".join(card.policy) or "reviewed_claim",
                review_status=card.verified.status,
                search_text="",
            )
            # 카드 키는 검색용 힌트이며 인용 근거가 아니다. 정확한 주장/대상부터 넣는다.
            grams = set(bm25.grams(text))
            hints = sorted(card.keys, key=lambda k: -len(grams & set(bm25.grams(k))))[:3]
            aliases = [topics.BY_TOPIC[t].aliases for t in profile[0] if t in topics.BY_TOPIC]
            text_for_search = " ".join((text, text, card.kind, *aliases, *hints))
            records.append(
                Record(
                    e,
                    text_for_search,
                    text,
                    frozenset(profile[0]) | frozenset(topics.topics(text)),
                    frozenset(profile[1]),
                    True,
                    citations=tuple(linked),
                    card_id=card.id,
                    duplicate_group="claim:" + digest("".join(text.split()).casefold()),
                )
            )

    index = MokgongIndex(
        records,
        source_hashes=source_hashes or {},
        card_count=len(card_list),
        source_count=len(policy_rows),
        rejected=rejected,
    )
    # 카드 출처 중 다른 공종 참조도 identity 검증 성공한 경우에만 연결한다.
    fixed_refs = dict(index.ref_to_id)
    for ref, item in resolved.items():
        eid = source_id(item)
        if eid not in existing:
            continue
        if ref in fixed_refs and fixed_refs[ref] != eid:
            raise ValueError("고정 K번호의 출처 identity 충돌")
        fixed_refs[ref] = eid
    index.ref_to_id = MappingProxyType(fixed_refs)
    index.ref_to_claim_ids = MappingProxyType(
        {ref: index.source_claim_ids.get(eid, ()) for ref, eid in fixed_refs.items()}
    )
    return index


def build_index(root: Path | str | None = None) -> MokgongIndex:
    """지정된 저장소의 기존 CSV·요지·목공 카드만 읽는다. 평가 질문/DB 접근 없음."""
    root = Path(root) if root is not None else ROOT
    hashes = {}
    datasets = []
    metadata = {}

    def read(path: Path) -> bytes:
        data = path.read_bytes()
        hashes[path.relative_to(root).as_posix()] = hashlib.sha256(data).hexdigest()
        return data

    specialist = root / "backend/app/agent/v3/specialists/mokgong"
    private_data = specialist / "engine/data"
    for directory in (root / "data/processed", root / "data/consult"):
        for path in sorted(directory.glob("*_rag.csv")):
            if path.name == "16_mokgong_verified_rag.csv":
                raise ValueError("목공 전용 보완 CSV가 공통 자료 경로에 있어요")
            raw = read(path)
            rows = list(csv.DictReader(raw.decode("utf-8-sig").splitlines(keepends=True)))
            datasets.append((path.stem, rows))
    supplemental = private_data / "16_mokgong_verified_rag.csv"
    raw = read(supplemental)
    rows = list(csv.DictReader(raw.decode("utf-8-sig").splitlines(keepends=True)))
    datasets.append((supplemental.stem, rows))
    for path, key in (
        (root / "data/v3/knowledge/chunks.jsonl", "v3_knowledge_rag"),
        (root / "data/v3/knowledge/iter2/chunks.jsonl", "v3_knowledge_iter2_rag"),
    ):
        raw = read(path)
        rows = v3_csv.rows(
            [json.loads(line) for line in raw.decode("utf-8-sig").splitlines() if line.strip()],
            hashlib.sha256(raw).hexdigest(),
            v3_csv.start_for(path),
        )
        datasets.append((key, rows))
    for key, rows in datasets:
        for row in rows:
            metadata[f"{key}/{row['id']}"] = row
    chunks, docs = sources.assemble(datasets)
    corpus = bm25.build(chunks, docs)
    card_file = private_data / "mokgong.jsonl"
    card_list = [
        cards.AnswerCard.model_validate_json(line)
        for line in read(card_file).decode("utf-8-sig").splitlines()
        if line.strip()
    ]
    if len({c.id for c in card_list}) != len(card_list):
        raise ValueError("목공 카드 ID 중복")
    # 현재 import된 정책과 지정한 자료의 정책이 같아야 한다.
    policy_raw = read(specialist / "source_policy.json")
    if policy_raw != Path(source_policy.__file__).with_suffix(".json").read_bytes():
        raise ValueError("목공 정책 버전 불일치")
    citation = json.loads(read(specialist / "citation_manifest.json"))
    for path in (
        specialist / "source_policy.py",
        specialist / "topics.py",
        specialist / "engine/index.py",
        specialist / "engine/evidence.py",
        specialist / "engine/retrieval.py",
    ):
        read(path)
    if citation["schema_version"] != 1:
        raise ValueError("카드 출처 manifest 버전 불일치")
    return from_corpus(
        corpus,
        card_list,
        citation["refs"],
        source_hashes=hashes,
        row_metadata=metadata,
    )
