"""No-network tests for the evaluation-only budget guard."""

import asyncio
import unittest
from decimal import Decimal

import httpx
from api_usage import BudgetStop, Guard


class GuardTests(unittest.TestCase):
    def test_target_budget_uses_observed_cost_and_stops_next_call(self):
        async def case():
            import json

            sent = []
            body = {
                "model": "gpt-6.1-terra",
                "messages": [{"role": "user", "content": "test"}],
            }

            async def mock(req):
                sent.append(json.loads(req.content))
                return httpx.Response(
                    200,
                    json={
                        "model": "gpt-6.1-terra",
                        "service_tier": "default",
                        "usage": {
                            "prompt_tokens": 100,
                            "completion_tokens": 120000,
                            "prompt_tokens_details": {
                                "cached_tokens": 0,
                                "cache_write_tokens": 0,
                            },
                        },
                    },
                )

            g = Guard("2", target=True)
            with g.install():
                async with httpx.AsyncClient(transport=httpx.MockTransport(mock)) as c:
                    for _ in range(3):
                        await c.post(
                            "https://api.openai.com/v1/chat/completions", json=body
                        )
                    self.assertTrue(g.target_reached)
                    self.assertEqual(g.stop_at, Decimal("1.8"))
                    self.assertGreaterEqual(g.spent, g.stop_at)
                    self.assertTrue(g.summary()["usage_complete"])
                    with self.assertRaises(BudgetStop):
                        await c.post(
                            "https://api.openai.com/v1/chat/completions", json=body
                        )
            self.assertEqual(sent, [body] * 3)
            self.assertEqual(g.summary()["budget_mode"], "actual_usage_target")
            self.assertTrue(g.summary()["budget_target_reached"])

        asyncio.run(case())

    def test_target_budget_missing_usage_stops(self):
        async def case():
            sent = []

            async def mock(req):
                sent.append(req.url.path)
                return httpx.Response(200, json={})

            g = Guard("2", target=True)
            with g.install():
                async with httpx.AsyncClient(transport=httpx.MockTransport(mock)) as c:
                    for _ in range(2):
                        with self.assertRaises(BudgetStop):
                            await c.post(
                                "https://api.openai.com/v1/chat/completions",
                                json={"model": "gpt-6.1-terra", "messages": []},
                            )
            self.assertEqual(len(sent), 1)
            self.assertFalse(g.summary()["usage_complete"])
            self.assertIsNotNone(g.stopped)

        asyncio.run(case())

    def test_installed_sdk_routes(self):
        from unittest.mock import patch

        from langchain_openai import ChatOpenAI
        from openai import BadRequestError
        from pydantic import BaseModel

        class Answer(BaseModel):
            value: str

        async def case():
            paths = []

            async def intercept(client, req):
                paths.append(req.url.path)
                return httpx.Response(
                    400, request=req, json={"error": {"message": "mock only"}}
                )

            with patch.object(httpx.AsyncClient, "_send_single_request", intercept):
                for name in ("gpt-6.1-terra", "gpt-6-luna"):
                    model = ChatOpenAI(
                        model=name,
                        api_key="fake-test-key",
                        reasoning_effort="low",
                        timeout=30,
                        max_retries=1,
                    )
                    with self.assertRaises(BadRequestError):
                        await model.with_structured_output(
                            Answer, method="json_schema", strict=True
                        ).ainvoke([("system", "test"), ("user", "test")])
            self.assertEqual(paths, ["/v1/chat/completions", "/v1/chat/completions"])

        asyncio.run(case())

    def test_mock_providers(self):
        async def case():
            sent = []

            async def mock(req):
                sent.append(req.url.path)
                if req.url.path == "/v1/responses/input_tokens":
                    return httpx.Response(
                        200,
                        json={"object": "response.input_tokens", "input_tokens": 1000},
                    )
                if req.url.host == "openrouter.ai":
                    return httpx.Response(
                        200,
                        json={
                            "model": "typesafe/jev-1.14-20261014",
                            "usage": {
                                "input_tokens": 100,
                                "output_tokens": 20,
                                "cost": 0.0000042,
                            },
                        },
                    )
                if req.url.path == "/v1/embeddings":
                    return httpx.Response(200, json={"usage": {"prompt_tokens": 100}})
                return httpx.Response(
                    200,
                    json={
                        "usage": {
                            "input_tokens": 1000,
                            "output_tokens": 100,
                            "input_tokens_details": {
                                "cached_tokens": 100,
                                "cache_write_tokens": 0,
                            },
                        },
                        "service_tier": "default",
                    },
                )

            g = Guard("2")
            with g.install():
                async with httpx.AsyncClient(transport=httpx.MockTransport(mock)) as c:
                    await c.post(
                        "https://api.openai.com/v1/responses",
                        json={"model": "gpt-6-luna", "input": "test"},
                    )
                    await c.post(
                        "https://api.openai.com/v1/embeddings",
                        json={"model": "text-embedding-3-small", "input": ["test"]},
                    )
                    await c.post(
                        "https://openrouter.ai/api/alpha/decisions",
                        json={"model": "typesafe/jev-1.14", "state": "test"},
                    )
                    with self.assertRaises(BudgetStop):
                        await c.post(
                            "https://api.openai.com/v1/chat/completions",
                            json={
                                "model": "gpt-6.1-terra",
                                "messages": [{"role": "user", "content": "test"}],
                            },
                        )
            self.assertEqual(len(sent), 4)
            self.assertTrue(g.summary()["usage_complete"])
            self.assertEqual(g.summary()["usage"]["input_tokens"], 1200)
            self.assertEqual(g.summary()["usage"]["cached_tokens"], 100)
            self.assertEqual(g.summary()["usage"]["output_tokens"], 120)
            self.assertLess(g.spent, Decimal(2))

        asyncio.run(case())

    def test_responses_count_and_cache_pricing(self):
        async def case():
            import json

            sent = []
            body = {
                "model": "gpt-6.1-terra",
                "input": "test",
                "text": {
                    "format": {
                        "type": "json_schema",
                        "name": "test",
                        "schema": {"type": "object"},
                    }
                },
                "max_output_tokens": 200,
            }

            async def mock(req):
                sent.append(req.url.path)
                if req.url.path.endswith("input_tokens"):
                    self.assertEqual(
                        json.loads(req.content),
                        {k: v for k, v in body.items() if k != "max_output_tokens"},
                    )
                    return httpx.Response(
                        200,
                        json={"object": "response.input_tokens", "input_tokens": 12000},
                    )
                return httpx.Response(
                    200,
                    json={
                        "service_tier": "default",
                        "usage": {
                            "input_tokens": 12000,
                            "output_tokens": 100,
                            "total_tokens": 12100,
                            "input_tokens_details": {
                                "cached_tokens": 4000,
                                "cache_write_tokens": 7000,
                                "cache_write_tokens_details": {
                                    "ttl_30m_tokens": 3000,
                                    "ttl_12h_tokens": 4000,
                                },
                            },
                        },
                    },
                )

            g = Guard("2")
            with g.install():
                async with httpx.AsyncClient(transport=httpx.MockTransport(mock)) as c:
                    await c.post("https://api.openai.com/v1/responses", json=body)
            self.assertEqual(sent, ["/v1/responses/input_tokens", "/v1/responses"])
            self.assertEqual(g.calls[0]["input_bound_source"], "provider_count")
            self.assertEqual(Decimal(g.calls[0]["cost_usd"]), Decimal(".01545"))
            self.assertTrue(g.summary()["cost_complete"])

        asyncio.run(case())

    def test_count_failure_blocks_inference(self):
        async def case():
            sent = []

            async def mock(req):
                sent.append(req.url.path)
                return httpx.Response(429)

            g = Guard("2")
            with g.install():
                async with httpx.AsyncClient(transport=httpx.MockTransport(mock)) as c:
                    with self.assertRaises(BudgetStop):
                        await c.post(
                            "https://api.openai.com/v1/responses",
                            json={
                                "model": "gpt-6.1-terra",
                                "input": "test",
                                "max_output_tokens": 100,
                            },
                        )
            self.assertEqual(sent, ["/v1/responses/input_tokens"])
            self.assertEqual(g.spent, 0)

        asyncio.run(case())

    def test_missing_usage_stops_and_retains_reservation(self):
        async def case():
            sent = []

            async def mock(req):
                sent.append(req.url.path)
                return httpx.Response(200, json={})

            g = Guard("2")
            with g.install():
                async with httpx.AsyncClient(transport=httpx.MockTransport(mock)) as c:
                    for _ in range(2):
                        with self.assertRaises(BudgetStop):
                            await c.post(
                                "https://api.openai.com/v1/embeddings",
                                json={
                                    "model": "text-embedding-3-small",
                                    "input": "test",
                                },
                            )
            self.assertEqual(len(sent), 1)
            self.assertGreater(g.spent, 0)
            self.assertIsNone(g.summary()["usage"])

        asyncio.run(case())

    def test_chat_usage_without_cache_write_details(self):
        async def case():
            async def mock(req):
                return httpx.Response(
                    200,
                    json={
                        "model": "gpt-6-luna",
                        "service_tier": "default",
                        "usage": {
                            "prompt_tokens": 100,
                            "completion_tokens": 20,
                            "total_tokens": 120,
                            "prompt_tokens_details": {"cached_tokens": 10},
                        },
                    },
                )

            g = Guard("2")
            with g.install():
                async with httpx.AsyncClient(transport=httpx.MockTransport(mock)) as c:
                    await c.post(
                        "https://api.openai.com/v1/chat/completions",
                        json={
                            "model": "gpt-6-luna",
                            "messages": [{"role": "user", "content": "test"}],
                        },
                    )
            self.assertTrue(g.summary()["usage_complete"])
            self.assertFalse(g.summary()["cost_complete"])
            self.assertIsNone(g.summary()["usage"]["cache_write_tokens"])
            self.assertEqual(
                g.calls[0]["cost_basis"], "conservative_cache_cost_estimate"
            )

        asyncio.run(case())

    def test_sdk_retry_blocked(self):
        from openai import AsyncOpenAI

        async def case():
            sent = []

            async def mock(req):
                sent.append(req.url.path)
                return httpx.Response(429)

            g = Guard("2")
            with g.install():
                async with (
                    httpx.AsyncClient(transport=httpx.MockTransport(mock)) as c,
                    AsyncOpenAI(
                        api_key="fake-test-key", http_client=c, max_retries=1
                    ) as sdk,
                ):
                    with self.assertRaises(BudgetStop):
                        await sdk.embeddings.create(
                            model="text-embedding-3-small", input="test"
                        )
            self.assertEqual(sent, ["/v1/embeddings"])
            self.assertFalse(g.summary()["usage_complete"])

        asyncio.run(case())

    def test_http_error_and_unknown_model(self):
        async def case():
            count = []

            async def mock(req):
                count.append(1)
                return httpx.Response(429)

            g = Guard("2", estimated=True)
            with g.install():
                async with httpx.AsyncClient(transport=httpx.MockTransport(mock)) as c:
                    with self.assertRaises(BudgetStop):
                        await c.post(
                            "https://api.openai.com/v1/responses",
                            json={
                                "model": "gpt-6.1-terra",
                                "input": "test",
                                "max_output_tokens": 100,
                            },
                        )
            self.assertEqual(len(count), 1)
            self.assertFalse(g.summary()["usage_complete"])
            g = Guard("2")
            with g.install():
                async with httpx.AsyncClient(transport=httpx.MockTransport(mock)) as c:
                    with self.assertRaises(BudgetStop):
                        await c.post(
                            "https://api.openai.com/v1/responses",
                            json={"model": "unknown", "input": "test"},
                        )
            self.assertEqual(len(count), 1)

        asyncio.run(case())


if __name__ == "__main__":
    unittest.main()
