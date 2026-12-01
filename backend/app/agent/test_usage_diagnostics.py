"""공급자 모의 HTTP 응답으로만 로컬 사용량 관측을 검증한다."""

import asyncio
import json

import httpx
import openai
import pytest
from pydantic import BaseModel, SecretStr

from app.agent import usage_diagnostics as diag


def test_inactive_and_empty():
    with diag.observe("openai", "gpt-6-luna", "trade") as kwargs:
        assert kwargs == {}
    observed = diag.Diagnostics()
    assert observed.summary()["usage"]["cost_usd"] == 0
    assert observed.summary()["usage_complete"] is True


def test_actual_attempts_and_partial_totals():
    async def run():
        observed = diag.Diagnostics()
        token = diag.active.set(observed)
        count = 0

        async def provider(request):
            nonlocal count
            count += 1
            if count == 1:
                return httpx.Response(429)
            return httpx.Response(
                200,
                json={
                    "model": "gpt-6-luna",
                    "service_tier": "default",
                    "usage": {
                        "prompt_tokens": 1000,
                        "completion_tokens": 100,
                        "total_tokens": 1100,
                        "prompt_tokens_details": {"cached_tokens": 100, "cache_write_tokens": 0},
                    },
                },
            )

        try:
            with diag.observe("openai", "gpt-6-luna", "trade") as hooks:
                async with httpx.AsyncClient(
                    transport=httpx.MockTransport(provider), **hooks
                ) as client:
                    for _ in range(2):
                        await client.post(
                            "https://api.openai.com/v1/chat/completions",
                            json={"model": "gpt-6-luna", "messages": ["private"]},
                            headers={"Authorization": "secret"},
                        )
        finally:
            diag.active.reset(token)
        summary = observed.summary()
        assert summary["attempt_count"] == 2
        assert summary["failed_attempts"] == 1
        assert summary["usage_complete"] is False
        assert summary["usage"] is None
        assert summary["observed_usage"]["input_tokens"] == 1000
        assert summary["observed_usage"]["cost_usd"] == pytest.approx(0.000141)
        assert "private" not in json.dumps(summary) and "secret" not in json.dumps(summary)

    asyncio.run(run())


def test_unknown_cost_and_no_attempt():
    async def run():
        observed = diag.Diagnostics()
        token = diag.active.set(observed)
        try:
            with diag.observe("openai", "unknown-model", "trade") as hooks:
                async with httpx.AsyncClient(
                    transport=httpx.MockTransport(
                        lambda request: httpx.Response(
                            200,
                            json={
                                "usage": {
                                    "input_tokens": 10,
                                    "output_tokens": 2,
                                    "input_tokens_details": {"cached_tokens": 0},
                                },
                            },
                        )
                    ),
                    **hooks,
                ) as client:
                    await client.post(
                        "https://api.openai.com/v1/responses", json={"model": "unknown-model"}
                    )
            assert observed.summary()["usage_complete"] is True
            assert observed.summary()["usage"]["cost_usd"] is None
            with diag.observe("openai", "unknown-model", "trade"):
                pass
            assert observed.summary()["unobserved_calls"] == 1
            assert observed.summary()["usage"] is None
        finally:
            diag.active.reset(token)

    asyncio.run(run())


def test_sdk_retry_observed_without_paid_call(monkeypatch):
    """실제 OpenAI SDK의 재시도·사용량 응답을 모의 전송 계층에서 관측."""

    async def run():
        observed = diag.Diagnostics()
        token = diag.active.set(observed)
        attempts = 0

        async def provider(request):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                return httpx.Response(
                    429, headers={"retry-after-ms": "1"}, json={"error": {"message": "retry"}}
                )
            return httpx.Response(
                200,
                json={
                    "object": "list",
                    "model": "text-embedding-3-small",
                    "data": [{"object": "embedding", "index": 0, "embedding": [1.0]}],
                    "usage": {"prompt_tokens": 10, "total_tokens": 10},
                },
            )

        def mock_client(**kwargs):
            return httpx.AsyncClient(transport=httpx.MockTransport(provider), **kwargs)

        monkeypatch.setattr(openai, "DefaultAsyncHttpxClient", mock_client)
        try:
            async with (
                diag.openai_client(
                    "embedding", "text-embedding-3-small", "embed", 10, "http_client"
                ) as kwargs,
                openai.AsyncOpenAI(api_key="mock-key", max_retries=1, **kwargs) as client,
            ):
                result = await client.embeddings.create(
                    model="text-embedding-3-small", input=["mock"]
                )
            assert result.data[0].embedding == [1.0]
        finally:
            diag.active.reset(token)
        summary = observed.summary()
        assert attempts == summary["attempt_count"] == 2
        assert summary["usage"] is None
        assert summary["observed_usage"]["cost_usd"] == pytest.approx(0.0000002)

    asyncio.run(run())


def test_jev_provider_cost_and_missing_cache_write():
    async def run():
        observed = diag.Diagnostics()
        token = diag.active.set(observed)
        try:
            cases = [
                (
                    "jev",
                    "typesafe/jev-1.14",
                    {
                        "model": "typesafe/jev-1.14-20261014",
                        "usage": {"prompt_tokens": 100, "completion_tokens": 0, "cost": 0.001},
                    },
                ),
                (
                    "openai",
                    "gpt-6-luna",
                    {
                        "model": "gpt-6-luna",
                        "service_tier": "default",
                        "usage": {
                            "input_tokens": 100,
                            "output_tokens": 10,
                            "input_tokens_details": {"cached_tokens": 20},
                        },
                    },
                ),
            ]
            for kind, model, payload in cases:
                with diag.observe(kind, model, kind) as hooks:
                    async with httpx.AsyncClient(
                        transport=httpx.MockTransport(
                            lambda request, payload=payload: httpx.Response(200, json=payload)
                        ),
                        **hooks,
                    ) as client:
                        await client.post(
                            "https://api.openai.com/v1/responses", json={"model": model}
                        )
        finally:
            diag.active.reset(token)
        summary = observed.summary()
        assert summary["usage_complete"] is True
        assert summary["cost_complete"] is False
        assert summary["calls"][0]["cost_basis"] == "provider_reported"
        assert summary["calls"][1]["cost_basis"] == "conservative_cache_cost_estimate"
        assert summary["usage"]["cost_usd"] == pytest.approx(0.0010252)
        assert summary["usage"]["cache_write_tokens"] is None

    asyncio.run(run())


def test_structured_llm_uses_observed_http_client(monkeypatch):
    """실제 LangChain 구조화 호출 경로에서 모의 공급자 사용량을 보존한다."""
    import langchain_openai

    from app.agent import llm

    assert langchain_openai.ChatOpenAI

    class Result(BaseModel):
        answer: str

    async def run():
        observed = diag.Diagnostics()
        token = diag.active.set(observed)

        async def no_network(self, request):
            raise AssertionError("Network must not be used in diagnostics tests")

        async def provider(request):
            if request.url.path.endswith("/responses"):
                return httpx.Response(
                    200,
                    json={
                        "id": "resp_test",
                        "object": "response",
                        "created_at": 123,
                        "status": "completed",
                        "model": "gpt-6-luna",
                        "service_tier": "default",
                        "output": [
                            {
                                "id": "msg_test",
                                "type": "message",
                                "status": "completed",
                                "role": "assistant",
                                "content": [
                                    {
                                        "type": "output_text",
                                        "text": '{"answer":"ok"}',
                                        "annotations": [],
                                    }
                                ],
                            }
                        ],
                        "usage": {
                            "input_tokens": 100,
                            "output_tokens": 10,
                            "total_tokens": 110,
                            "input_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0},
                            "output_tokens_details": {"reasoning_tokens": 0},
                        },
                    },
                )
            return httpx.Response(
                200,
                json={
                    "id": "chatcmpl-test",
                    "object": "chat.completion",
                    "created": 123,
                    "model": "gpt-6-luna",
                    "service_tier": "default",
                    "choices": [
                        {
                            "index": 0,
                            "finish_reason": "stop",
                            "message": {"role": "assistant", "content": '{"answer":"ok"}'},
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 100,
                        "completion_tokens": 10,
                        "total_tokens": 110,
                        "prompt_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0},
                    },
                },
            )

        def mock_client(**kwargs):
            return httpx.AsyncClient(transport=httpx.MockTransport(provider), **kwargs)

        monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", no_network)
        monkeypatch.setattr(openai, "DefaultAsyncHttpxClient", mock_client)
        monkeypatch.setattr(llm.settings, "llm_live", True)
        monkeypatch.setattr(llm.settings, "openai_api_key", SecretStr("mock-key"))
        monkeypatch.setattr(llm, "model_for", lambda role: ("gpt-6-luna", "none"))
        try:
            result = await llm.structured("trade", Result, [("user", "mock")])
            assert result.answer == "ok"
        finally:
            diag.active.reset(token)
        summary = observed.summary()
        assert summary["attempt_count"] == 1
        assert summary["usage"]["input_tokens"] == 100
        assert summary["usage"]["cost_usd"] == pytest.approx(0.000015)

    asyncio.run(run())
