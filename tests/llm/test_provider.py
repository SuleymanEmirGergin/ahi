import asyncio
import json
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest
import respx
from pydantic import BaseModel

from gishem.config import Settings
from gishem.llm import LLM, Abstain, BudgetExceeded
from gishem.llm.backends import BackendResult, FakeBackend, OpenAICompatBackend

WIRO = "https://llm.wiro.test/v1"  # never routable, in case a mock ever misses


def settings(**kw):
    # no .env: a developer's local prices must not move the exact-cost assertions
    return Settings(_env_file=None, customer_hash_salt="t", **kw)


class Answer(BaseModel):
    text: str


class Stub:
    """A backend returning a fixed result; records the user text it was sent."""

    def __init__(self, result=None, exc=None, gate=None):
        self.result, self.exc, self.gate = result, exc, gate
        self.users = []

    async def parse(self, model, system_prefix, user, schema, max_out):
        self.users.append(user)
        if self.gate:
            await self.gate.wait()
        if self.exc:
            raise self.exc
        return self.result


def result(tokens_in=1000, tokens_out=100, cache=0, cost=None, request_id="req-1"):
    return BackendResult(Answer(text="ok"), tokens_in, tokens_out, cache, cost, request_id)


async def venue(conn, cap=None, tz="Europe/Istanbul"):
    cur = await conn.execute(
        "insert into venues (slug, name, kind, city, status, llm_cap_usd, timezone)"
        " values (%s, 'V', 'museum', 'Ankara', 'demo', %s, %s) returning id",
        (f"v-{uuid4().hex[:8]}", cap, tz))
    return (await cur.fetchone())[0]


async def calls(conn):
    cur = await conn.execute(
        "select role, model, tokens_in, tokens_out, tokens_cache_read, duration_ms, cost_usd,"
        " request_id, error from llm_calls order by id")
    return await cur.fetchall()


async def test_parse_sends_redacted_text_to_backend(conn, pool):
    fake = FakeBackend(lambda schema, user: schema(text=user))
    llm = LLM(settings(), pool, fake)
    out = await llm.parse("intent", "small", "sys", "beni 0555 111 22 33 ara", Answer,
                          await venue(conn))
    assert fake.seen == ["beni [TELEFON] ara"]
    assert out == Answer(text="beni [TELEFON] ara")


async def test_parse_logs_tokens_and_cost(conn, pool):
    s = settings()
    await LLM(s, pool, Stub(result())).parse("intent", "small", "sys", "u", Answer,
                                             await venue(conn))
    [row] = await calls(conn)
    assert row[:5] == ("intent", s.llm_model_small, 1000, 100, 0)
    assert row[5] >= 0
    assert row[6:] == (Decimal("0.000325"), "req-1", None)


async def test_gateway_reported_cost_wins(conn, pool):
    await LLM(settings(), pool, Stub(result(cost=0.01))).parse(
        "intent", "mid", "sys", "u", Answer, await venue(conn))
    [row] = await calls(conn)
    assert row[6] == Decimal("0.01")


async def test_cache_read_priced_at_tenth(conn, pool):
    await LLM(settings(), pool, Stub(result(tokens_out=0, cache=800))).parse(
        "intent", "small", "sys", "u", Answer, await venue(conn))
    [row] = await calls(conn)
    # 200 fresh * 0.20 + 800 cached * 0.02, per million
    assert (row[4], row[6]) == (800, Decimal("0.000056"))


async def test_budget_exceeded_fails_closed(conn, pool):
    stub = Stub(result())
    with pytest.raises(BudgetExceeded):
        await LLM(settings(), pool, stub).parse("intent", "small", "sys", "u", Answer,
                                                await venue(conn, cap=0.0001))
    assert stub.users == []
    assert await calls(conn) == []


async def test_backend_error_logged_and_raised_as_abstain(conn, pool):
    with pytest.raises(Abstain):
        await LLM(settings(), pool, Stub(exc=RuntimeError("boom"))).parse(
            "intent", "small", "sys", "u", Answer, await venue(conn))
    [row] = await calls(conn)
    assert row[8] == "RuntimeError"  # never the message: an SDK error can echo credentials
    assert row[6] > 0  # nothing known about what was billed: the reserve stays booked


async def test_backend_abstain_is_reraised_unchanged_and_its_usage_booked(conn, pool):
    abstain = Abstain("refused", BackendResult(None, 2000, 200, 0, None, "r-9"))
    with pytest.raises(Abstain) as info:
        await LLM(settings(), pool, Stub(exc=abstain)).parse(
            "intent", "small", "sys", "u", Answer, await venue(conn))
    assert info.value is abstain
    [row] = await calls(conn)
    assert row[2:4] == (2000, 200)
    assert row[6:] == (Decimal("0.000650"), "r-9", "Abstain: refused")


async def test_cancelled_call_does_not_stay_in_flight(conn, pool):
    stub = Stub(result(), gate=asyncio.Event())  # never released
    task = asyncio.create_task(LLM(settings(), pool, stub).parse(
        "intent", "small", "sys", "u", Answer, await venue(conn)))
    while not stub.users:
        await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    [row] = await calls(conn)
    assert row[8].startswith("CancelledError") and row[6] > 0


async def test_reserve_is_one_attempt(conn, pool):
    # one attempt's worst case (max_out=100) is ~0.000125: it fits 0.0002, not 0.0001
    llm = LLM(settings(), pool, Stub(result()))
    await llm.parse("intent", "small", "s", "u", Answer, await venue(conn, cap=0.0002),
                    max_out=100)
    with pytest.raises(BudgetExceeded):
        await llm.parse("intent", "small", "s", "u", Answer, await venue(conn, cap=0.0001),
                        max_out=100)


async def test_nan_spend_fails_closed(conn, pool):
    v = await venue(conn, cap=1.0)
    await conn.execute(
        "insert into llm_calls (venue_id, role, model, tokens_in, tokens_out, duration_ms,"
        " cost_usd) values (%s, 'x', 'm', 0, 0, 0, 'NaN')", (v,))
    with pytest.raises(BudgetExceeded):
        await LLM(settings(), pool, Stub(result())).parse("intent", "small", "s", "u", Answer, v)


def test_settings_repr_hides_the_wiro_key():
    s = settings(wiro_api_key="key-123:secret-456")
    assert "secret-456" not in repr(s) and "key-123" not in repr(s)
    assert s.wiro_api_key.get_secret_value() == "key-123:secret-456"


async def test_budget_counts_only_this_month_in_venue_timezone(conn, pool):
    tz = "Pacific/Kiritimati"  # UTC+14: its month starts half a day before UTC's
    v = await venue(conn, cap=1.0, tz=tz)
    insert = ("insert into llm_calls (venue_id, role, model, tokens_in, tokens_out, duration_ms,"
              " cost_usd, created_at) values (%s, 'x', 'm', 0, 0, 0, 5,"
              " date_trunc('month', now(), %s) + %s::interval)")
    await conn.execute(insert, (v, tz, "-1 minute"))  # last month there
    llm = LLM(settings(), pool, Stub(result()))
    await llm.parse("intent", "small", "sys", "u", Answer, v, max_out=100)
    await conn.execute(insert, (v, tz, "1 minute"))  # this month there
    with pytest.raises(BudgetExceeded):
        await llm.parse("intent", "small", "sys", "u", Answer, v, max_out=100)


async def test_concurrent_calls_reserve_worst_case(conn, pool):
    # reserve per call: (1 in * 0.20 + 100 out * 1.25) / 1e6 ~ 0.000125; cap fits one
    v = await venue(conn, cap=0.0002)
    gate = asyncio.Event()
    stub = Stub(result(), gate=gate)
    llm = LLM(settings(), pool, stub)
    tasks = [asyncio.create_task(llm.parse("intent", "small", "s", "u", Answer, v, max_out=100))
             for _ in range(2)]
    done, pending = await asyncio.wait(tasks, timeout=5, return_when=asyncio.FIRST_COMPLETED)
    # one call fails on budget while the other is still inside the backend: no lock held there
    [first] = done
    assert isinstance(first.exception(), BudgetExceeded)
    gate.set()
    [second] = pending
    assert await second == Answer(text="ok")
    [row] = await calls(conn)
    assert (row[6], row[8]) == (Decimal("0.000325"), None)


def completion(content, refusal=None, usage_extra=None):
    usage = {"prompt_tokens": 1200, "completion_tokens": 50, "total_tokens": 1250,
             **(usage_extra or {})}
    return {
        "id": "c1", "object": "chat.completion", "created": 0, "model": "m",
        "choices": [{"index": 0, "finish_reason": "stop", "message": {
            "role": "assistant", "content": content, "refusal": refusal}}],
        "usage": usage,
    }


@respx.mock
async def test_wiro_backend_maps_usage_and_cost():
    route = respx.post(f"{WIRO}/chat/completions").mock(side_effect=[
        httpx.Response(200, headers={"request-id": "r-2"}, json=completion(
            '{"text": "ok"}',
            usage_extra={"cost": 0.0042, "prompt_tokens_details": {"cached_tokens": 1024}})),
    ])
    res = await OpenAICompatBackend(WIRO, "key:secret").parse("m", "sys", "hi", Answer, 256)
    assert route.call_count == 1
    assert (res.parsed, res.tokens_in, res.tokens_out, res.tokens_cache_read) == (
        Answer(text="ok"), 1200, 50, 1024)
    assert (res.cost_usd, res.request_id) == (0.0042, "c1")
    body = json.loads(route.calls.last.request.content)
    assert body["messages"] == [{"role": "system", "content": "sys"},
                                {"role": "user", "content": "hi"}]
    assert body["reasoning_effort"] == "low"
    assert body["max_completion_tokens"] == 256
    assert body["response_format"]["type"] == "json_schema"
    assert "temperature" not in body


@respx.mock
async def test_wiro_backend_without_gateway_cost():
    respx.post(f"{WIRO}/chat/completions").mock(
        return_value=httpx.Response(200, json=completion('{"text": "ok"}')))
    res = await OpenAICompatBackend(WIRO, "k").parse("m", "sys", "hi", Answer, 256)
    assert (res.cost_usd, res.tokens_cache_read, res.request_id) == (None, 0, "c1")


@respx.mock
async def test_wiro_backend_refusal_abstains_once_and_carries_its_usage():
    route = respx.post(f"{WIRO}/chat/completions").mock(return_value=httpx.Response(
        200, json=completion(None, refusal="no", usage_extra={"cost": 0.001})))
    with pytest.raises(Abstain) as info:
        await OpenAICompatBackend(WIRO, "k").parse("m", "sys", "hi", Answer, 256)
    assert route.call_count == 1
    used = info.value.usage
    assert (used.tokens_in, used.tokens_out, used.cost_usd, used.request_id) == (
        1200, 50, 0.001, "c1")


@respx.mock
async def test_wiro_backend_abstain_without_billed_attempt_carries_no_usage():
    route = respx.post(f"{WIRO}/chat/completions").mock(
        return_value=httpx.Response(200, json={"error": {"message": "down"}}))
    with pytest.raises(Abstain) as info:
        await OpenAICompatBackend(WIRO, "k").parse("m", "sys", "hi", Answer, 256)
    assert route.call_count == 1
    assert info.value.usage is None


@respx.mock
@pytest.mark.parametrize("cost", [float("nan"), -0.01, "abc", None])
async def test_wiro_backend_ignores_unusable_gateway_cost(cost):
    body = json.dumps(completion('{"text": "ok"}', usage_extra={"cost": cost}))  # NaN allowed
    respx.post(f"{WIRO}/chat/completions").mock(return_value=httpx.Response(
        200, content=body, headers={"content-type": "application/json"}))
    res = await OpenAICompatBackend(WIRO, "k").parse("m", "sys", "hi", Answer, 256)
    assert (res.parsed, res.cost_usd) == (Answer(text="ok"), None)


@respx.mock
async def test_backend_never_retries_a_server_error(conn, pool):
    route = respx.post(f"{WIRO}/chat/completions").mock(return_value=httpx.Response(500))
    llm = LLM(settings(), pool, OpenAICompatBackend(WIRO, "k:s"))
    with pytest.raises(Abstain):
        await llm.parse("r", "small", "sys", "hi", Answer, await venue(conn))
    assert route.call_count == 1


@respx.mock
async def test_request_id_comes_from_the_body_id_not_the_header(conn, pool):
    respx.post(f"{WIRO}/chat/completions").mock(return_value=httpx.Response(
        200, headers={"request-id": "h-1"}, json={**completion('{"text": "ok"}'), "id": "gen-abc"}))
    llm = LLM(settings(), pool, OpenAICompatBackend(WIRO, "k:s"))
    await llm.parse("r", "small", "sys", "hi", Answer, await venue(conn))
    cur = await conn.execute("select request_id from llm_calls order by id desc limit 1")
    assert (await cur.fetchone())[0] == "gen-abc"


@respx.mock
async def test_request_id_falls_back_to_the_header():
    body = {k: v for k, v in completion('{"text": "ok"}').items() if k != "id"}
    respx.post(f"{WIRO}/chat/completions").mock(
        return_value=httpx.Response(200, headers={"request-id": "h-1"}, json=body))
    res = await OpenAICompatBackend(WIRO, "k").parse("m", "sys", "hi", Answer, 256)
    assert res.request_id == "h-1"


async def test_small_tier_goes_to_its_own_backend(conn, pool):
    mid, small = Stub(result()), Stub(result())
    llm = LLM(settings(), pool, mid, small)
    v = await venue(conn)
    await llm.parse("extract", "small", "s", "u", Answer, v)
    await llm.parse("audit", "small", "s", "u2", Answer, v)
    await llm.parse("write", "mid", "s", "u3", Answer, v)
    assert small.users == ["u", "u2"] and mid.users == ["u3"]


async def test_without_a_small_backend_both_tiers_use_the_one_backend(conn, pool):
    only = Stub(result())
    llm = LLM(settings(), pool, only)
    v = await venue(conn)
    await llm.parse("extract", "small", "s", "u", Answer, v)
    await llm.parse("write", "mid", "s", "u2", Answer, v)
    assert only.users == ["u", "u2"]


async def test_call_without_gateway_cost_is_priced_from_tokens(conn, pool):
    # OpenAI direct returns no usage.cost, so cost_usd is None and the llm_price_* settings apply
    v = await venue(conn)
    llm = LLM(settings(), pool, Stub(), Stub(result(tokens_in=1000, tokens_out=100, cost=None)))
    await llm.parse("extract", "small", "s", "u", Answer, v)
    row = (await calls(conn))[-1]
    assert float(row[6]) == pytest.approx((1000 * 0.20 + 100 * 1.25) / 1e6)


async def test_provider_error_text_never_reaches_the_row_or_the_abstain(conn, pool):
    class ApiError(Exception):
        status_code = 401

    exc = ApiError("Incorrect API key provided: sk-secret-123")
    with pytest.raises(Abstain) as info:
        await LLM(settings(), pool, Stub(exc=exc)).parse(
            "intent", "small", "sys", "u", Answer, await venue(conn))
    [row] = await calls(conn)
    assert row[8] == "ApiError 401"
    assert "sk-secret" not in row[8] and "sk-secret" not in str(info.value)


async def test_same_model_id_on_both_tiers_still_routes_by_tier(conn, pool):
    mid, small = Stub(result()), Stub(result())
    llm = LLM(settings(llm_model_small="gpt-x", llm_model_mid="gpt-x"), pool, mid, small)
    v = await venue(conn)
    await llm.parse("extract", "small", "s", "u", Answer, v)
    await llm.parse("write", "mid", "s", "u2", Answer, v)
    assert small.users == ["u"] and mid.users == ["u2"]
