import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol, TypeVar

from openai import AsyncOpenAI
from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


class Abstain(Exception):
    """The model refused, returned nothing usable, or the provider failed.

    `usage` totals the attempts that were billed, or is None when none was.
    """

    def __init__(self, message: str = "", usage: "BackendResult | None" = None):
        super().__init__(message)
        self.usage = usage


class BudgetExceeded(Exception):
    pass


@dataclass
class BackendResult:
    parsed: BaseModel | None  # None only on the usage an Abstain carries
    tokens_in: int
    tokens_out: int
    tokens_cache_read: int
    cost_usd: float | None  # what the gateway billed, when it says
    request_id: str | None


class Backend(Protocol):
    async def parse(self, model: str, system_prefix: str, user: str, schema: type[T],
                    max_out: int) -> BackendResult: ...


class OpenAICompatBackend:
    """Any OpenAI-compatible chat completions endpoint: Wiro, or OpenAI itself."""

    def __init__(self, base_url: str, api_key: str):
        self._client = AsyncOpenAI(base_url=base_url, api_key=api_key, timeout=30,
                                   max_retries=0)  # a paid call is never retried by the client

    async def parse(self, model: str, system_prefix: str, user: str, schema: type[T],
                    max_out: int) -> BackendResult:
        raw = await self._client.chat.completions.with_raw_response.parse(
            model=model,
            messages=[{"role": "system", "content": system_prefix},
                      {"role": "user", "content": user}],
            response_format=schema,
            max_completion_tokens=max_out,
            reasoning_effort="low",
        )
        # Wiro may report a failed long request as a 200 whose body carries `error` and no
        # choices; the SDK's parse() would crash on it, so look before parsing.
        body = raw.http_response.json()
        body = body if isinstance(body, dict) else {}
        # the gateway puts the completion id in the body; the header is only a fallback
        request_id = body.get("id") or raw.headers.get("request-id")
        usage = [body["usage"]] if isinstance(body.get("usage"), dict) else []
        problem = body.get("error") or (None if body.get("choices") else "no choices")
        if not problem:
            message = raw.parse().choices[0].message
            if message.refusal:
                problem = "refusal"
            elif message.parsed is None:
                problem = "empty"
            else:
                return _totals(usage, message.parsed, request_id)
        # never retried: the answer is paid for, so the template fallback takes over
        raise Abstain(f"no usable answer: {str(problem)[:200]}",
                      _totals(usage, None, request_id) if usage else None)


def _gateway_cost(value) -> float | None:
    """Wiro's extra `usage.cost`, only when it is a finite, non-negative number."""
    try:
        cost = float(value)
    except (TypeError, ValueError):
        return None
    return cost if math.isfinite(cost) and cost >= 0 else None


def _totals(usages: list[dict], parsed: BaseModel | None, request_id: str | None) -> BackendResult:
    costs = [_gateway_cost(u.get("cost")) for u in usages]
    return BackendResult(
        parsed=parsed,
        tokens_in=sum(int(u.get("prompt_tokens") or 0) for u in usages),
        tokens_out=sum(int(u.get("completion_tokens") or 0) for u in usages),
        tokens_cache_read=sum(
            int((u.get("prompt_tokens_details") or {}).get("cached_tokens") or 0) for u in usages),
        # one attempt without a usable gateway cost: price all of them from tokens instead
        cost_usd=sum(costs) if costs and None not in costs else None,
        request_id=request_id,
    )


class FakeBackend:
    """For tests and --fake-llm: answers via `responder(schema, user)` and costs nothing."""

    def __init__(self, responder: Callable[[type[T], str], T]):
        self.responder = responder
        self.seen: list[str] = []

    async def parse(self, model: str, system_prefix: str, user: str, schema: type[T],
                    max_out: int) -> BackendResult:
        self.seen.append(user)
        return BackendResult(self.responder(schema, user), 0, 0, 0, None, None)
