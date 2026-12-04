"""프로젝트 채팅의 로컬 수동 테스트용 검색 정보."""

from contextvars import ContextVar
from dataclasses import dataclass, field

from app.knowledge.bm25 import Hit, Result


@dataclass
class Search:
    query: str
    hits: list[Hit]
    enough: bool
    retained: set[str]
    top10: list[Hit] = field(default_factory=list)
    trades: tuple[str, ...] = ()
    elapsed_ms: float | None = None
    actual_k: int | None = None


@dataclass
class Diagnostics:
    searches: list[Search] = field(default_factory=list)
    analysis: dict | None = None
    decisions: dict[str, list[dict]] = field(default_factory=dict)


active: ContextVar[Diagnostics | None] = ContextVar("search_diagnostics", default=None)


def record(
    query: str,
    result: Result,
    *,
    top10: list[Hit] | None = None,
    trades: tuple[str, ...] = (),
    elapsed_ms: float | None = None,
    actual_k: int | None = None,
) -> Result:
    if (observed := active.get()) is not None:
        observed.searches.append(
            Search(
                query,
                result.hits[:3],
                result.enough,
                {hit.ref for hit in result.hits},
                top10=result.hits[:10] if top10 is None else top10,
                trades=trades,
                elapsed_ms=elapsed_ms,
                actual_k=actual_k,
            )
        )
    return result


def record_decision(stage: str, values: dict) -> None:
    """로컬 관측이 켜진 요청에 원문 없는 판정 값만 기록한다."""
    if (observed := active.get()) is not None:
        observed.decisions.setdefault(stage, []).append(values)
