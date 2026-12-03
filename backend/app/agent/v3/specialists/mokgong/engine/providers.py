"""기존 프로젝트 LLM 경계만 사용하는 목공 실행용 어댑터.

비밀값·질문·응답 원문을 사용량 로그에 남기지 않는다. SDK 재시도는
공통 경계에서 최대 1회이므로 실제 HTTP 횟수는 상한만 기록한다.
"""

from __future__ import annotations

import math
import time
from dataclasses import asdict, dataclass, field
from typing import TypeVar

from pydantic import BaseModel

from app.agent import llm
from app.config import settings

T = TypeVar("T", bound=BaseModel)


class LiveConfigurationError(RuntimeError):
    pass


class ApiBudgetExceeded(RuntimeError):
    pass


@dataclass
class CallRecord:
    operation: str
    model: str
    elapsed_ms: float = 0.0
    ok: bool = False
    error_type: str = ""
    usage: dict | None = None


@dataclass
class ApiBudget:
    """평가 프로세스 전체의 논리 요청 한도. 자동 재시도는 하지 않는다."""

    max_generation_calls: int
    max_embedding_calls: int
    generation_calls: int = 0
    embedding_calls: int = 0
    records: list[CallRecord] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.max_generation_calls < 0 or self.max_embedding_calls < 0:
            raise ValueError("호출 한도는 음수일 수 없습니다.")

    def begin(self, operation: str, model: str) -> CallRecord:
        if operation == "structured":
            if self.generation_calls >= self.max_generation_calls:
                raise ApiBudgetExceeded("생성 호출 한도 도달")
            self.generation_calls += 1
        elif operation == "embedding":
            if self.embedding_calls >= self.max_embedding_calls:
                raise ApiBudgetExceeded("임베딩 호출 한도 도달")
            self.embedding_calls += 1
        else:
            raise ValueError("지원하지 않는 호출 종류")
        record = CallRecord(operation=operation, model=model)
        self.records.append(record)
        return record

    def report(self) -> dict:
        counts = self.generation_calls + self.embedding_calls
        return {
            "generation_logical_calls": self.generation_calls,
            "embedding_logical_calls": self.embedding_calls,
            "physical_http_calls": None,
            "physical_http_upper_bound": counts * 2,
            "successful_logical_calls": sum(r.ok for r in self.records),
            "failed_logical_calls": sum(not r.ok for r in self.records),
            "records": [asdict(r) for r in self.records],
            "embedding_token_usage_available": False,
            "cost": None,
        }


def require_live() -> None:
    if not settings.llm_live:
        raise LiveConfigurationError("LLM_LIVE=false: 실제 호출을 수행하지 않습니다.")
    if not settings.openai_api_key.get_secret_value().strip():
        raise LiveConfigurationError("프로젝트 OpenAI API 키가 설정되지 않았습니다.")


class ProjectModel:
    def __init__(self, budget: ApiBudget):
        self.budget = budget

    async def structured(self, schema: type[T], messages: list[tuple[str, str]]) -> T:
        require_live()
        model, _ = llm.model_for("trade")
        record = self.budget.begin("structured", model)
        start = time.perf_counter()
        try:
            from langchain_core.callbacks import get_usage_metadata_callback

            with get_usage_metadata_callback() as cb:
                try:
                    result = await llm.structured("trade", schema, messages)
                finally:
                    record.usage = cb.usage_metadata or None
            record.ok = True
            return result
        except Exception as exc:
            record.error_type = type(exc).__name__
            raise
        finally:
            record.elapsed_ms = (time.perf_counter() - start) * 1000


class ProjectEmbedder:
    def __init__(self, budget: ApiBudget):
        self.budget = budget

    async def embed_texts(self, texts: list[str]) -> tuple[str, list[list[float]]] | None:
        if not texts:
            return None
        require_live()
        # 기존 공통 경계가 300자까지만 전송한다. 호출자는 색인 입력을 먼저 정제해야 한다.
        if any(not text.strip() or len(text) > 300 for text in texts):
            raise ValueError("임베딩 입력은 비어 있지 않은 300자 이하여야 합니다.")
        if len(texts) > 64:
            raise ValueError("한 임베딩 배치는 최대 64개입니다.")
        model = settings.openai_embedding_model
        record = self.budget.begin("embedding", model)
        start = time.perf_counter()
        try:
            result = await llm.embed_texts(texts)
            if result is None:
                record.error_type = "EmbeddingUnavailable"
                return None
            actual_model, vectors = result
            if actual_model != model or len(vectors) != len(texts):
                raise ValueError("임베딩 모델 또는 응답 수 불일치")
            if any(
                len(vec) != llm.EMBED_DIMENSIONS
                or not all(math.isfinite(x) for x in vec)
                or not any(x != 0 for x in vec)
                for vec in vectors
            ):
                raise ValueError("임베딩 차원 또는 유효성 오류")
            record.ok = True
            return result
        except Exception as exc:
            record.error_type = type(exc).__name__
            raise
        finally:
            record.elapsed_ms = (time.perf_counter() - start) * 1000
