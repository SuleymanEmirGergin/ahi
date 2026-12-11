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


async def test_answer_inside_mandate(deps, fake_llm):
    from vekalet.roles import ShopAnswer
    from vekalet.tools import ask_shop
    fake_llm.returns(ShopAnswer(answer="Mercimek çorbası vejetaryen.", out_of_mandate=False))
    assert (await ask_shop(deps, "Çorba vejetaryen mi?"))["status"] == "answered"
    assert await ledger_kinds(deps) == ["mandate", "text_gate"]


async def test_gate_denied_answer_goes_to_owner(deps, fake_llm):
    from vekalet.roles import ShopAnswer
    from vekalet.tools import ask_shop
    fake_llm.returns(ShopAnswer(answer="Dürüm glutensiz.", out_of_mandate=False))
    r = await ask_shop(deps, "Dürüm glutensiz mi?")
    assert r["status"] == "asked_owner" and "glutensiz" in deps.owner_channel.sent[-1]


async def test_owner_free_text_answer_returned(deps, fake_llm):
    from helpers import txt

    from vekalet.owner import handle_owner
    from vekalet.roles import ShopAnswer
    from vekalet.tools import ask_shop, wait_owner
    fake_llm.returns(ShopAnswer(answer=None, out_of_mandate=True))
    r = await ask_shop(deps, "Acılı yapabilir misiniz?")
    await handle_owner(deps, txt("Yaparız, not düşün."))
    assert (await wait_owner(deps, r["request_id"], timeout_s=0))["answer"] == "Yaparız, not düşün."
