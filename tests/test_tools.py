from decimal import Decimal

from helpers import bump_price, ledger_kinds, req, set_kill_flag

from vekalet.tools import menu, order_status, place_order, quote


async def test_quote_then_order_once(deps):
    q = await quote(deps, req(("tavuk döner dürüm", 2)))
    a = await place_order(deps, q["quote_id"], customer_confirmed=True, note=None)
    b = await place_order(deps, q["quote_id"], customer_confirmed=True, note=None)
    assert a["order_id"] == b["order_id"]
    assert sum("Yeni sipariş" in s for s in deps.owner_channel.sent) == 1
    assert (await order_status(deps, a["order_id"]))["status"] == "alindi"


async def test_order_needs_customer_yes(deps):
    q = await quote(deps, req(("tavuk döner dürüm", 2)))
    r = await place_order(deps, q["quote_id"], customer_confirmed=False, note=None)
    assert r["rule"] == "CONSENT"


async def test_stale_quote_after_mandate_change(deps):
    q = await quote(deps, req(("tavuk döner dürüm", 2)))
    await bump_price(deps, "tavuk döner dürüm", Decimal(200))
    r = await place_order(deps, q["quote_id"], customer_confirmed=True, note=None)
    assert r["rule"] == "QUOTE"


async def test_discount_beyond_mandate_pings_owner(deps):
    q = await quote(deps, req(("tavuk döner dürüm", 2), pct=20))
    assert q["verdict"] == "needs_owner" and "quote_id" not in q
    assert "yüzde 20" in deps.owner_channel.sent[-1]


async def test_every_quote_is_in_ledger(deps):
    await quote(deps, req(("lahmacun", 1)))
    assert await ledger_kinds(deps) == ["mandate", "decision"]


async def test_kill_closes_all_tools(deps):
    await set_kill_flag(deps, True)
    assert (await menu(deps))["status"] == "closed"


async def test_quote_returns_strings(deps):
    q = await quote(deps, req(("tavuk döner dürüm", 2)))
    assert q["total"] == "360.00" and isinstance(q["quote_id"], str)
