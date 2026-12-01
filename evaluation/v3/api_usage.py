"""Evaluation-only HTTP usage guard; never imported by the application."""

import json
from contextlib import contextmanager
from decimal import Decimal
from unittest.mock import patch

D = Decimal
M = D(1_000_000)
# USD per million tokens: input, cache read, output, maximum input/output.
# Official model pages, checked 2026-11-30. Standard text only.
# https://developers.openai.com/api/docs/models/gpt-6.1-terra
# https://developers.openai.com/api/docs/models/gpt-6-luna
# https://developers.openai.com/api/docs/guides/prompt-caching
# https://help.openai.com/en/articles/4936856-understanding-and-counting-tokens
# https://openrouter.ai/typesafe/jev-1.14
RATES = {
    "gpt-6.1-terra": ("1", ".05", "5", 1_050_000, 128_000),
    "gpt-6-luna": (".1", ".01", ".5", 1_050_000, 128_000),
    "text-embedding-3-small": (".02", "0", "0", 8192, 0),
    "typesafe/jev-1.14": (".042", ".042", "0", 262144, 0),
}
ENDPOINTS = {
    ("api.openai.com", "/v1/responses"): "openai",
    ("api.openai.com", "/v1/chat/completions"): "openai",
    ("api.openai.com", "/v1/embeddings"): "embedding",
    ("openrouter.ai", "/api/alpha/decisions"): "jev",
}


class BudgetStop(BaseException):
    """Not caught by application fallbacks or SDK retry handlers."""


class Guard:
    def __init__(self, budget="2", *, estimated=False, target=False):
        self.budget = D(str(budget))
        if not self.budget.is_finite() or not 0 < self.budget <= 2:
            raise ValueError("Budget must be within (0, 2] USD")
        self.estimated = estimated
        if estimated and target:
            raise ValueError("Choose only one budget mode")
        self.target = target
        self.stop_at = self.budget * D(".9") if target else self.budget
        self.spent = D(0)
        self.calls = []
        self.stopped = None

    @property
    def budget_mode(self):
        if self.target:
            return "actual_usage_target"
        return "estimated" if self.estimated else "published_maximum"

    @property
    def target_reached(self):
        return self.target and self.spent >= self.stop_at

    def stop(self, reason):
        self.stopped = reason
        raise BudgetStop(reason)

    def reserve(self, request, *, input_count=None, preview=False):
        if self.stopped:
            self.stop(self.stopped)
        if self.target_reached:
            self.stop("Target spending threshold reached; no further calls")
        kind = ENDPOINTS.get((request.url.host, request.url.path))
        if (
            request.method != "POST"
            or request.url.scheme != "https"
            or request.url.port not in (None, 443)
            or request.url.query
            or not kind
        ):
            self.stop("Unrecognized HTTP endpoint")
        try:
            body = json.loads(request.content)
            model = body["model"]
            inp, _cached, out, context, max_out = RATES[model]
            if (kind == "jev") != (model == "typesafe/jev-1.14"):
                raise ValueError()
            if (kind == "embedding") != (model == "text-embedding-3-small"):
                raise ValueError()
            if (
                body.get("stream")
                or body.get("background")
                or body.get("previous_response_id")
                or body.get("conversation")
            ):
                raise ValueError()
            if body.get("service_tier") not in (None, "default", "standard"):
                raise ValueError()
            if body.get("n", 1) != 1:
                raise ValueError()
            if body.get("modalities", ["text"]) != ["text"] or body.get("audio"):
                raise ValueError()
            if (body.get("reasoning") or {}).get("mode") not in (None, "standard"):
                raise ValueError()
            # Only text and local function tools; hosted tools may incur separate fees.
            if any(t.get("type") != "function" for t in body.get("tools", [])):
                raise ValueError()
            raw = json.dumps(body, ensure_ascii=False)
            if any(
                s in raw
                for s in (
                    '"image_url"',
                    '"input_image"',
                    '"input_file"',
                    '"input_audio"',
                    '"file_url"',
                    '"video_url"',
                    "data:image/",
                )
            ):
                raise ValueError()
            if kind == "embedding":
                inputs = body["input"]
                if isinstance(inputs, str):
                    inputs = [inputs]
                if not inputs or not all(isinstance(x, str) for x in inputs):
                    raise ValueError()
                context *= len(inputs)
            if kind == "openai":
                limits = [
                    body[k]
                    for k in (
                        "max_output_tokens",
                        "max_completion_tokens",
                        "max_tokens",
                    )
                    if k in body and body[k] is not None
                ]
                if len(limits) > 1:
                    raise ValueError()
                limit = limits[0] if limits else None
                if limit is not None:
                    if type(limit) is not int or limit <= 0:
                        raise ValueError()
                    max_out = min(max_out, limit)
            # Estimated mode is explicitly opt-in: byte count plus generous framing margin,
            # not a provider-certified bound. Strict uses published context limits instead.
            input_bound = (
                min(context, len(request.content) * 2 + 8192)
                if self.estimated
                else context
            )
            if input_count is not None:
                if type(input_count) is not int or not 0 <= input_count <= context:
                    raise ValueError()
                input_bound = input_count
            if kind == "openai":
                # Highest input price (12h write), long context, regional uplift.
                # An omitted service tier uses the project default (possibly Fast).
                tier_bound = 2 if body.get("service_tier") is None else 1
                long_context = input_bound > 272000 or (
                    self.estimated and input_count is None
                )
                reserve = (
                    (
                        D(input_bound) * D(inp) * D("2.5") * (2 if long_context else 1)
                        + D(max_out) * D(out) * (D("1.5") if long_context else 1)
                    )
                    * D("1.1")
                    * tier_bound
                    / M
                )
            else:
                tier_bound = 1
                reserve = D(input_bound) * D(inp) / M
            if kind == "jev":
                reserve *= D("1.2")
        except (ValueError, KeyError, TypeError, AttributeError):
            self.stop("Unsupported request or model; no API call sent")
        if preview:
            return body
        if not self.target and self.spent + reserve > self.budget:
            self.stop("Remaining budget is below the next call reservation")
        entry = {
            "provider": "openrouter" if kind == "jev" else "openai",
            "model": model,
            "kind": kind,
            "input_bound": input_bound,
            "output_bound": max_out if kind == "openai" else None,
            "input_bound_source": "provider_count"
            if input_count is not None
            else ("byte_estimate" if self.estimated else "published_maximum"),
            "tier_bound": tier_bound,
            "reserved_usd": str(reserve),
            "charged_upper_usd": str(reserve),
            "usage_complete": False,
        }
        self.calls.append(entry)
        self.spent += reserve
        return entry

    def settle(self, entry, data):
        try:
            if entry.get("usage_complete"):
                raise ValueError()
            usage = data["usage"]
            kind, model = entry["kind"], entry["model"]
            returned_model = data.get("model")
            if (
                returned_model is not None
                and returned_model != model
                and not (
                    kind == "jev" and returned_model == "typesafe/jev-1.14-20261014"
                )
            ):
                raise ValueError()
            inp, cache, out, _, _ = RATES[model]
            input_tokens = usage.get("input_tokens", usage.get("prompt_tokens"))
            output_tokens = usage.get(
                "output_tokens",
                usage.get("completion_tokens", 0 if kind == "embedding" else None),
            )
            details = (
                usage.get("input_tokens_details")
                or usage.get("prompt_tokens_details")
                or {}
            )
            cached_tokens = details.get(
                "cached_tokens",
                usage.get("cached_tokens", None if kind == "openai" else 0),
            )
            write_tokens = details.get("cache_write_tokens") if kind == "openai" else 0
            write_details = details.get("cache_write_tokens_details")
            reasoning_tokens = (
                usage.get("output_tokens_details")
                or usage.get("completion_tokens_details")
                or {}
            ).get("reasoning_tokens")
            if (
                any(
                    type(x) is not int or x < 0
                    for x in (input_tokens, output_tokens, cached_tokens)
                )
                or cached_tokens > input_tokens
                or (
                    "total_tokens" in usage
                    and usage["total_tokens"] != input_tokens + output_tokens
                )
            ):
                raise ValueError()
            if reasoning_tokens is not None and (
                type(reasoning_tokens) is not int
                or not 0 <= reasoning_tokens <= output_tokens
            ):
                raise ValueError()
            cost_complete = True
            write_30m = write_12h = None
            if kind == "jev":
                cost = D(str(usage["cost"]))
                upper = cost
                basis = "provider_reported"
            elif kind == "embedding":
                cost = upper = D(input_tokens) * D(inp) / M
                basis = "published_token_rate"
            else:
                tier = data.get("service_tier")
                if tier not in (
                    None,
                    "default",
                    "standard",
                    "priority",
                    "fast",
                    "flex",
                ):
                    raise ValueError()
                tier_factor = (
                    D(2)
                    if tier in ("priority", "fast")
                    else D(".5")
                    if tier == "flex"
                    else D(1)
                )
                factor = 2 if input_tokens > 272000 else 1
                out_factor = D("1.5") if factor == 2 else D(1)
                # Reads, ordinary inputs and writes are disjoint. Missing write
                # accounting uses the most expensive possible write rate and is
                # explicitly marked as incomplete cost accounting, never zero.
                if write_tokens is None:
                    if write_details is not None:
                        raise ValueError()
                    cost_complete = False
                    weighted = D(input_tokens - cached_tokens) * D("2.5") * D(inp)
                else:
                    if (
                        type(write_tokens) is not int
                        or not 0 <= write_tokens <= input_tokens - cached_tokens
                    ):
                        raise ValueError()
                    weighted = D(input_tokens - cached_tokens - write_tokens) * D(inp)
                    if write_details is not None:
                        write_30m = write_details["ttl_30m_tokens"]
                        write_12h = write_details["ttl_12h_tokens"]
                        if (
                            any(
                                type(x) is not int or x < 0
                                for x in (write_30m, write_12h)
                            )
                            or write_30m + write_12h != write_tokens
                        ):
                            raise ValueError()
                        weighted += D(inp) * (
                            D(write_30m) * D("1.25") + D(write_12h) * D("2.5")
                        )
                    else:
                        # Lifetime breakdown is optional (e.g. Chat Completions).
                        cost_complete = write_tokens == 0
                        weighted += D(write_tokens) * D(inp) * D("2.5")
                cost = (
                    (
                        (weighted + D(cached_tokens) * D(cache)) * factor
                        + D(output_tokens) * D(out) * out_factor
                    )
                    * tier_factor
                    / M
                )
                # Standard token pricing estimate; allow unknown regional uplift.
                upper = cost * D("1.1") * (entry["tier_bound"] if tier is None else 1)
                basis = (
                    "standard_token_rate_estimate"
                    if cost_complete
                    else "conservative_cache_cost_estimate"
                )
                if tier is None and entry["tier_bound"] != 1:
                    cost_complete = False
                    basis = "unknown_tier_token_rate_estimate"
            if not cost.is_finite() or cost < 0 or not upper.is_finite():
                raise ValueError()
        except (KeyError, TypeError, ValueError, ArithmeticError, AttributeError):
            self.stop("Provider usage missing or invalid; reserved cost retained")
        reserved = D(entry["reserved_usd"])
        self.spent += upper - reserved
        entry.update(
            input_tokens=input_tokens,
            cached_tokens=cached_tokens,
            output_tokens=output_tokens,
            reasoning_tokens=reasoning_tokens,
            cache_write_tokens=write_tokens,
            cache_write_30m_tokens=write_30m,
            cache_write_12h_tokens=write_12h,
            cost_complete=cost_complete,
            cost_usd=str(cost),
            cost_basis=basis,
            response_model=returned_model,
            charged_upper_usd=str(upper),
            usage_complete=True,
        )
        if (
            upper > reserved
            or (not self.target and self.spent > self.budget)
            or input_tokens > entry["input_bound"]
            or (
                entry["output_bound"] is not None
                and output_tokens > entry["output_bound"]
            )
        ):
            self.stop("Observed cost exceeded reservation; stopped")

    def summary(self, start=0):
        calls = self.calls[start:]
        complete = all(c["usage_complete"] for c in calls)
        return {
            "usage_complete": complete,
            "cost_complete": complete
            and all(c.get("cost_complete", False) for c in calls),
            "usage": {
                "input_tokens": sum(c.get("input_tokens", 0) for c in calls),
                "cached_tokens": sum(c.get("cached_tokens", 0) for c in calls),
                "output_tokens": sum(c.get("output_tokens", 0) for c in calls),
                "cache_write_tokens": sum(c["cache_write_tokens"] for c in calls)
                if all(c.get("cache_write_tokens") is not None for c in calls)
                else None,
                "cost_usd": float(
                    sum((D(c.get("cost_usd", "0")) for c in calls), D(0))
                ),
            }
            if complete
            else None,
            "calls": calls,
            "budget_upper_usd": str(self.spent),
            "budget_stop": self.stopped,
            "budget_mode": self.budget_mode,
            "budget_stop_at_usd": str(self.stop_at),
            "budget_target_reached": self.target_reached,
        }

    @contextmanager
    def install(self):
        import httpx

        # Hook the individual HTTP request instead of public send(), which may
        # include additional requests from authentication or redirect flows.
        send = httpx.AsyncClient._send_single_request
        guard = self

        async def observed(client, request):
            input_count = None
            if (
                not guard.estimated
                and not guard.target
                and request.url.host == "api.openai.com"
                and request.url.path == "/v1/responses"
            ):
                # Same Responses input format, including tools and JSON schema.
                # Counting is officially free; no model generation here.
                body = guard.reserve(request, preview=True)
                count_fields = {
                    "model",
                    "input",
                    "instructions",
                    "tools",
                    "tool_choice",
                    "parallel_tool_calls",
                    "reasoning",
                    "text",
                    "truncation",
                    "conversation",
                    "previous_response_id",
                    "prompt_cache_options",
                }
                generation_fields = {
                    "max_output_tokens",
                    "service_tier",
                    "store",
                    "stream",
                    "background",
                    "temperature",
                    "top_p",
                    "metadata",
                    "user",
                    "safety_identifier",
                    "prompt_cache_key",
                    "prompt_cache_retention",
                    "include",
                    "top_logprobs",
                    "max_tool_calls",
                }
                # Unknown fields could affect count. Fall back to published bounds.
                if set(body) <= count_fields | generation_fields:
                    try:
                        headers = {
                            k: v
                            for k, v in request.headers.items()
                            if k.lower()
                            not in {
                                "content-length",
                                "transfer-encoding",
                                "content-type",
                            }
                        }
                        count_request = client.build_request(
                            "POST",
                            "https://api.openai.com/v1/responses/input_tokens",
                            headers=headers,
                            json={k: v for k, v in body.items() if k in count_fields},
                            extensions=request.extensions,
                        )
                        response = await send(client, count_request)
                        await response.aread()
                        result = response.json()
                        if (
                            not response.is_success
                            or result.get("object") != "response.input_tokens"
                        ):
                            raise ValueError()
                        input_count = result["input_tokens"]
                        if type(input_count) is not int or input_count < 0:
                            raise ValueError()
                    except Exception:  # noqa: BLE001 - no inference without a verified count
                        guard.stop("Input token count failed; no inference sent")
            entry = guard.reserve(request, input_count=input_count)
            try:
                response = await send(client, request)
                await response.aread()
                if not response.is_success:
                    guard.stop("Provider HTTP error; reserved cost retained")
                guard.settle(entry, response.json())
                return response
            except BudgetStop:
                raise
            except Exception:  # noqa: BLE001 - any uncertainty must stop paid execution
                guard.stop("Transport/response failure; reserved cost retained")
            except BaseException:
                guard.stopped = "Cancelled HTTP request; reserved cost retained"
                raise

        def blocked_sync(*args, **kwargs):
            guard.stop("Unexpected synchronous HTTP request")

        with (
            patch.object(httpx.AsyncClient, "_send_single_request", observed),
            patch.object(httpx.Client, "send", blocked_sync),
        ):
            yield self
