"""로컬 평가용 공급자 HTTP 사용량 관측. 요청·응답 본문은 보존하지 않는다."""

import json
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from decimal import Decimal
from time import perf_counter

import httpx

# evaluation/v3/api_usage.py와 같은 2026-11-30 고정 요율(USD/백만 토큰).
# https://developers.openai.com/api/docs/models/gpt-6.1-terra
# https://developers.openai.com/api/docs/models/gpt-6-luna
# https://developers.openai.com/api/docs/guides/prompt-caching
# https://developers.openai.com/api/docs/models/text-embedding-3-small
# https://openrouter.ai/typesafe/jev-1.14
PRICING_DATE = "2026-11-30"
RATES = {
    "gpt-6.1-terra": ("1", ".05", "5"),
    "gpt-6-luna": (".1", ".01", ".5"),
    "text-embedding-3-small": (".02", "0", "0"),
}
D = Decimal
M = D(1_000_000)


def _count(value):
    return type(value) is int and value >= 0


def _settle(entry: dict, data: dict, price_eligible: bool) -> None:
    """공급자가 보고한 토큰과 표준 요율 추정을 분리한다."""
    u = data["usage"]
    kind = entry["kind"]
    details = u.get("input_tokens_details") or u.get("prompt_tokens_details") or {}
    i = u.get("input_tokens", u.get("prompt_tokens"))
    o = u.get("output_tokens", u.get("completion_tokens", 0 if kind == "embedding" else None))
    c = details.get("cached_tokens", u.get("cached_tokens", 0 if kind != "openai" else None))
    w = details.get("cache_write_tokens") if kind == "openai" else 0
    if (
        not all(_count(x) for x in (i, o, c))
        or c > i
        or ("total_tokens" in u and u["total_tokens"] != i + o)
        or (w is not None and (not _count(w) or w > i - c))
    ):
        return
    entry.update(
        input_tokens=i, output_tokens=o, cached_tokens=c, cache_write_tokens=w, usage_complete=True
    )
    returned = data.get("model")
    model = entry["model"]
    if returned not in (None, model) and not (
        kind == "jev" and returned == "typesafe/jev-1.14-20261014"
    ):
        return
    if kind == "jev":
        cost = D(str(u["cost"]))
        basis, complete = "provider_reported", True
    elif not price_eligible or model not in RATES:
        return
    else:
        inp, cache, out = map(D, RATES[model])
        if kind == "embedding":
            cost = D(i) * inp / M
            basis, complete = "published_token_rate", True
        else:
            tier = data.get("service_tier")
            if tier not in (None, "default", "standard", "priority", "fast", "flex"):
                return
            tier_factor = (
                D(2) if tier in ("priority", "fast") else D(".5") if tier == "flex" else D(1)
            )
            complete = w is not None
            if w is None:
                weighted = D(i - c) * inp * D("2.5")
            else:
                weighted = D(i - c - w) * inp
                ttl = details.get("cache_write_tokens_details")
                if ttl is None:
                    weighted += D(w) * inp * D("2.5")
                    complete = w == 0
                else:
                    short, long = ttl["ttl_30m_tokens"], ttl["ttl_12h_tokens"]
                    if not all(_count(x) for x in (short, long)) or short + long != w:
                        return
                    weighted += inp * (D(short) * D("1.25") + D(long) * D("2.5"))
            factor = 2 if i > 272000 else 1
            output_factor = D("1.5") if factor == 2 else D(1)
            cost = (
                ((weighted + D(c) * cache) * factor + D(o) * out * output_factor) * tier_factor / M
            )
            basis = (
                "standard_token_rate_estimate" if complete else "conservative_cache_cost_estimate"
            )
            if tier is None:
                complete = False
                basis = "unknown_tier_token_rate_estimate"
    if cost.is_finite() and cost >= 0:
        entry.update(cost_usd=float(cost), cost_basis=basis, cost_complete=complete)


def _price_eligible(request: httpx.Request, model: str) -> bool:
    """표준 텍스트 요율 적용 범위만 확인한다. 원문 저장·출력 금지."""
    try:
        body = json.loads(request.content)
        return (
            body.get("model") == model
            and not any(
                body.get(k)
                for k in ("stream", "background", "previous_response_id", "conversation", "audio")
            )
            and body.get("n", 1) == 1
            and body.get("modalities", ["text"]) == ["text"]
            and all(t.get("type") == "function" for t in body.get("tools", []))
            and not any(
                s in request.content
                for s in (
                    b'"image_url"',
                    b'"input_image"',
                    b'"input_file"',
                    b'"input_audio"',
                    b'"file_url"',
                    b'"video_url"',
                    b"data:image/",
                )
            )
        )
    except (ValueError, TypeError, AttributeError, RuntimeError):
        return False


@dataclass
class Diagnostics:
    calls: list[dict] = field(default_factory=list)
    unobserved_calls: int = 0
    stages: list[dict] = field(default_factory=list)
    started: float = field(default_factory=perf_counter)

    def summary(self) -> dict:
        valid = [c for c in self.calls if c["usage_complete"]]
        priced = [c for c in valid if c["cost_usd"] is not None]
        complete = len(valid) == len(self.calls) and self.unobserved_calls == 0
        observed = {
            **{
                k: sum(c[k] for c in valid)
                for k in ("input_tokens", "cached_tokens", "output_tokens")
            },
            "cache_write_tokens": sum(c["cache_write_tokens"] for c in valid)
            if all(c["cache_write_tokens"] is not None for c in valid)
            else None,
            "cost_usd": float(sum((D(str(c["cost_usd"])) for c in priced), D(0)))
            if priced or not self.calls and not self.unobserved_calls
            else None,
        }
        total = dict(observed) if complete else None
        if total is not None and len(priced) != len(self.calls):
            total["cost_usd"] = None
        return {
            "scope": "provider_http_observation",
            "pricing_date": PRICING_DATE,
            "usage_complete": complete,
            "cost_complete": complete and all(c["cost_complete"] for c in self.calls),
            "usage": total,
            "observed_usage": observed,
            "observed_attempts": len(valid),
            "priced_attempts": len(priced),
            "attempt_count": len(self.calls),
            "failed_attempts": sum(c["status"] != "ok" for c in self.calls),
            "unobserved_calls": self.unobserved_calls,
            "calls": self.calls,
            "stages": self.stages,
            "timing_aggregation": "nested_intervals_do_not_sum",
        }


active: ContextVar[Diagnostics | None] = ContextVar("usage_diagnostics", default=None)


def failure_reason(error: BaseException) -> str:
    """예외 본문 대신 고정 코드만 남기며 SDK가 감싼 원인도 구분한다."""
    chain = []
    while error is not None and id(error) not in {id(e) for e in chain}:
        chain.append(error)
        error = error.__cause__ or error.__context__
    names = {type(e).__name__ for e in chain}
    if (
        any(isinstance(e, (TimeoutError, httpx.TimeoutException)) for e in chain)
        or "APITimeoutError" in names
    ):
        return "timeout"
    if "ValidationError" in names:
        return "schema_error"
    if names & {"JSONDecodeError", "OutputParserException"}:
        return "parse_error"
    if any(isinstance(e, httpx.HTTPStatusError) for e in chain) or names & {
        "APIStatusError",
        "RateLimitError",
        "BadRequestError",
        "AuthenticationError",
        "InternalServerError",
    }:
        return "http_error"
    if any(isinstance(e, httpx.TransportError) for e in chain) or "APIConnectionError" in names:
        return "transport_error"
    return "processing_error"


@contextmanager
def stage(name: str):
    """로컬 진단 전용 구간. 중첩 구간과 HTTP 시간을 더하지 않는다."""
    observed = active.get()
    if observed is None:
        yield
        return
    start = perf_counter()
    entry = {
        "stage": name,
        "start_ms": (start - observed.started) * 1000,
        "status": "ok",
        "reason": None,
    }
    observed.stages.append(entry)
    try:
        yield
    except Exception as error:
        entry.update(status="error", reason=failure_reason(error))
        raise
    finally:
        entry["elapsed_ms"] = (perf_counter() - start) * 1000


@contextmanager
def observe(kind: str, model: str, operation: str):
    """클라이언트 단위 이벤트 훅으로 SDK 재시도를 포함한 실제 요청 시도를 관측한다."""
    observed = active.get()
    if observed is None:
        yield {}
        return
    attempts: dict[int, tuple[dict, bool, float]] = {}

    async def request_hook(request: httpx.Request):
        started = perf_counter()
        entry = {
            "provider": "openrouter" if kind == "jev" else "openai",
            "kind": kind,
            "model": model,
            "operation": operation,
            "status": "no_response",
            "usage_complete": False,
            "cost_complete": False,
            "input_tokens": None,
            "cached_tokens": None,
            "output_tokens": None,
            "cache_write_tokens": None,
            "cost_usd": None,
            "cost_basis": None,
            "start_ms": (started - observed.started) * 1000,
            "elapsed_ms": None,
            "reason": None,
        }
        observed.calls.append(entry)
        attempts[id(request)] = (entry, _price_eligible(request, model), started)

    async def response_hook(response: httpx.Response):
        attempt = attempts.get(id(response.request))
        if attempt is None:
            return
        entry, eligible, started = attempt
        entry["status"] = "response_read_failed" if response.is_success else "http_error"
        entry["elapsed_ms"] = (perf_counter() - started) * 1000
        if not response.is_success:
            entry["reason"] = "http_error"
            return
        # 기존 SDK도 비스트리밍 응답 본문을 읽는다. 같은 버퍼를 사용한다.
        # 본문 읽기 네트워크 오류는 원래 SDK의 예외/재시도 경로로 전달한다.
        try:
            await response.aread()
        finally:
            entry["elapsed_ms"] = (perf_counter() - started) * 1000
        entry["status"] = "ok"
        try:
            _settle(entry, response.json(), eligible)
        except (ValueError, KeyError, TypeError, ArithmeticError, AttributeError):
            pass

    try:
        yield {"event_hooks": {"request": [request_hook], "response": [response_hook]}}
    except Exception as error:
        for entry, _, started in attempts.values():
            if entry["status"] in {"no_response", "response_read_failed"}:
                entry.update(
                    reason=failure_reason(error), elapsed_ms=(perf_counter() - started) * 1000
                )
        raise
    finally:
        if not attempts:
            observed.unobserved_calls += 1


@asynccontextmanager
async def openai_client(kind: str, model: str, operation: str, timeout: int, client_key: str):
    """관측 활성 시에만 SDK 기본 HTTP 클라이언트와 동일한 기본값으로 훅을 추가한다."""
    with observe(kind, model, operation) as kwargs:
        if not kwargs:
            yield {}
            return
        from openai import DefaultAsyncHttpxClient

        client = DefaultAsyncHttpxClient(timeout=timeout, **kwargs)
        try:
            yield {client_key: client}
        finally:
            if not client.is_closed:
                await client.aclose()
