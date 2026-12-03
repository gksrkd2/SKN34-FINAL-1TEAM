"""목공 자료별 검색·발췌·LLM 근거 제한.

검색 조각 번호는 활성 자료 구성에 따라 달라진다. 행 키와 본문 해시가
일치하는 정책만 사용하고 실제 인용 번호는 현재 색인의 번호를 유지한다.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from app.knowledge import bm25, extract

from .topics import CONTEXT_TOPICS, RISK_TOPICS, goals
from .topics import topics as detect_topics

_RISK_GOALS = frozenset({"safety", "legal", "defect", "price", "period"})
_BACKGROUND_KINDS = frozenset(
    {
        "blog",
        "community",
        "platform",
        "experience",
        "news",
        "book",
        "pumsem",
        "public_data",
        "industry",
    }
)
_CROSS_TRADE = frozenset({"cross_trade_consult", "cross_trade_summary"})
_COMMON_TAGS = frozenset({"전체", "공통"})
_HISTORICAL_DOCS = frozenset(
    {"team:07_housing_management_rules_rag", "team:12_housing_bylaws_commentary_rag"}
)
_WOOD_SCOPE = "specific_wood_ceiling_or_nonbearing_partition"
_ADDITIONAL_RISK = re.compile(
    r"계약|분쟁|소송|배상|위약|등록|규약|민원|환불|지체상금|법령|법률|"
    r"가스|누전|누수|새집증후군|폼알데|라돈|계약금|잔금|부가세|예산|"
    r"(?:^|\s)법(?:[은이에도]|\s|$)"
)


@dataclass(frozen=True)
class PolicyEntry:
    rid: str
    content_sha256: str
    doc: str
    source_type: str
    scope: str
    raw_extract: str
    retrieval: str
    baseline_ref: str
    duplicate_group: str | None


@dataclass(frozen=True)
class ScopeRule:
    required_topics_any: frozenset[str]
    required_question_regex: re.Pattern[str] | None


@dataclass(frozen=True)
class Manifest:
    entries: dict[str, PolicyEntry]
    supplemental_entries: dict[str, PolicyEntry]
    scope_rules: dict[str, ScopeRule]
    source_rules: dict[str, str]
    kind_rules: dict[str, str]


@cache
def _manifest() -> Manifest:
    """배포된 specialist 자체 파일만 읽는다. 평가·적재 파일은 읽지 않는다."""
    raw = json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf-8"))
    if raw["schema_version"] != 1 or raw["fields"] != [
        "content_sha256",
        "doc",
        "source_type",
        "scope",
        "raw_extract",
        "retrieval",
        "baseline_ref",
        "duplicate_group",
    ]:
        raise ValueError("목공 지식 정책 형식이 맞지 않아요")

    def records(name: str) -> dict[str, PolicyEntry]:
        return {rid: PolicyEntry(rid, *values) for rid, values in raw[name].items()}

    return Manifest(
        entries=records("entries"),
        supplemental_entries=records("supplemental_entries"),
        scope_rules={
            key: ScopeRule(
                frozenset(rule.get("required_topics_any", ())),
                re.compile(rule["required_question_regex"], re.IGNORECASE)
                if rule.get("required_question_regex")
                else None,
            )
            for key, rule in raw["scope_rules"].items()
        },
        source_rules=raw["source_rules"],
        kind_rules=raw["kind_rules"],
    )


def _known(item: bm25.Item) -> PolicyEntry | None:
    manifest = _manifest()
    # 보완 지식도 별도 검토된 행 키와 본문 해시를 등록해야 한다.
    # K26001 같은 번호 또는 새 자료라는 사실만으로 검증된 근거가 되지 않는다.
    return manifest.entries.get(item.chunk.rid) or manifest.supplemental_entries.get(item.chunk.rid)


def entry(item: bm25.Item) -> PolicyEntry | None:
    """정확한 원본 행 키·본문·출처가 일치하는 정책. 변경/미등록은 None."""
    row = _known(item)
    if row is None or row.doc != item.chunk.doc or row.source_type != item.doc.kind:
        return None
    sha = hashlib.sha256(item.chunk.text.encode("utf-8")).hexdigest()
    return row if sha == row.content_sha256 else None


def _risky(question: str, topics: set[str], goal: str) -> bool:
    # 대표 목적이 선택/방법이어도 원래 문장의 안전·법·금액 등 복합 목적을 놓치지 않는다.
    return bool(
        goal in _RISK_GOALS
        or topics & RISK_TOPICS
        or set(detect_topics(question)) & RISK_TOPICS
        or set(goals(question)) & _RISK_GOALS
        or _ADDITIONAL_RISK.search(question)
    )


def _body(item: bm25.Item) -> str:
    text = item.chunk.text
    if "[원문]" in text:
        text = text.split("[원문]", 1)[1]
    elif item.chunk.doc == "team:04_lhcs_gypsum_rag":
        marker = "보온벽틀 설치공사에 대해 규정한다."
        if marker in text:
            text = text.split(marker, 1)[1]
    return f"{item.chunk.sec} {text}"


def _relevant(item: bm25.Item, topics: set[str]) -> bool:
    subjects = topics - CONTEXT_TOPICS
    return not subjects or bool(subjects & set(detect_topics(_body(item))))


def _scope_matches(item: bm25.Item, scope: str, question: str, topics: set[str]) -> bool:
    rule = _manifest().scope_rules.get(scope)
    if rule is None:
        return False
    if rule.required_topics_any and not topics & rule.required_topics_any:
        return False
    if rule.required_question_regex and not rule.required_question_regex.search(question):
        return False
    # 타 공종의 일반 설명은 목공의 실제 접점이 확인될 때만 후보에 둔다.
    if scope in _CROSS_TRADE and (not topics - CONTEXT_TOPICS or not _relevant(item, topics)):
        return False
    # 비교 문의와 달리 철골 시공 문의에서 목조 수치를 검색 근거로 우선하지 않는다.
    return not (
        scope == _WOOD_SCOPE
        and re.search(r"철골|금속\s*(?:틀|스터드)", question)
        and not re.search(r"비교|차이|중\s*뭐|어느\s*쪽|장단점", question)
    )


def _fallback_scope(item: bm25.Item) -> str | None:
    """새 행/변경된 행에는 문서·출처 기본 제한만 적용한다."""
    manifest = _manifest()
    doc = item.chunk.doc
    kind = item.doc.kind
    if doc in _HISTORICAL_DOCS:
        # 과거 법령·해설 자료를 현행 답변 후보로 보내지 않는다.
        return None
    if doc == "team:08_kcs_carpentry_rag":
        section = item.chunk.sec
        if section.startswith(("3.6.2", "3.6.3")):
            return _WOOD_SCOPE
        if section.startswith(("3.6.4", "3.6.5")):
            return "stairs_railing_outdoor_deck"
        if section.startswith(("2.1", "3.2", "3.3")):
            return "wood_material_or_structural_joinery"
    if doc == "team:09_kcs_insulation_rag" and item.chunk.sec.startswith(("3.2", "3.5")):
        return "lowest_floor_or_roof_insulation"
    if doc == "team:10_kcs_condensation_rag" and item.chunk.sec.startswith(("3.2", "3.3")):
        return "new_concrete_formwork_condensation"
    if doc in manifest.source_rules:
        return manifest.source_rules[doc]
    tags = set(item.chunk.trades)
    if "목공" not in tags and not tags <= _COMMON_TAGS:
        return None
    if kind in manifest.kind_rules:
        return manifest.kind_rules[kind]
    if kind in {"maker", "maker_guide", "kcs", "official", "guide", "gov"}:
        return "mokgong_consult"
    return None


def candidate_allowed(item: bm25.Item, question: str, topics: set[str], goal: str) -> bool:
    """검색/카드 맞물림 후보 허용. 직접 답변 근거 허용과 구분한다."""
    known = _known(item)
    # 정정된 행은 재감사 후 등록하기 전까지 기존 오류 행 키를 검색에서 제외한다.
    if known is not None and known.retrieval == "exclude":
        return False
    row = entry(item)
    risk = _risky(question, topics, goal)
    if row is not None:
        if row.retrieval == "exclude":
            return False
        if risk and (row.retrieval == "background_only" or item.doc.kind in _BACKGROUND_KINDS):
            return False
        return _scope_matches(item, row.scope, question, topics)
    if risk and (
        item.doc.kind in _BACKGROUND_KINDS
        or (known is not None and known.retrieval == "background_only")
    ):
        return False
    if known is not None and not _scope_matches(item, known.scope, question, topics):
        # 변경된 행이 이전보다 넓은 기본 범위로 넘어가지 않도록 한다.
        return False
    if known is None and item.chunk.doc.startswith("mokgong-verified:"):
        # 보완 전용 출처는 검토된 manifest에 등록된 행만 후보가 된다.
        return False
    scope = _fallback_scope(item)
    return (
        scope is not None
        and _scope_matches(item, scope, question, topics)
        and _relevant(item, topics)
    )


def _direct_allowed(item: bm25.Item, question: str, topics: set[str], goal: str) -> bool:
    row = entry(item)
    if row is None or row.raw_extract != "conditional" or row.retrieval != "conditional":
        return False
    if _risky(question, topics, goal) or item.doc.kind in _BACKGROUND_KINDS:
        return False
    # 검토된 바탕공사 요약은 일반 바탕 조건을 다루므로 개별 마감재
    # 명칭이 본문에 없더라도 전용 범위 조건이 맞으면 활용한다.
    relevant = row.scope == "verified_substrate" or _relevant(item, topics)
    return candidate_allowed(item, question, topics, goal) and relevant


def extract_allowed(item: bm25.Item, question: str, topics: set[str], goal: str) -> bool:
    """검증된 조건부 근거만 원문/요약 발췌 대상으로 사용한다."""
    return extract.display_of(item.doc.kind) != "none" and _direct_allowed(
        item, question, topics, goal
    )


def evidence_allowed(item: bm25.Item, question: str, topics: set[str], goal: str) -> bool:
    """LLM에 전달할 원문 근거. 카드 자체의 기존 출처 기록은 삭제하지 않는다."""
    return _direct_allowed(item, question, topics, goal)


def duplicate_group(item: bm25.Item) -> str | None:
    """정확한 본문 중복 그룹. 같은 질문에서 허용된 후보끼리만 하나로 접는다."""
    row = entry(item)
    return row.duplicate_group if row is not None else None
