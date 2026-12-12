"""Regression tests for the final whole-branch review findings (C1-C3, I1-I9)."""
from datetime import date, datetime
from decimal import Decimal
from functools import partial
from zoneinfo import ZoneInfo

import httpx
import pytest
from helpers import at, current_version, ledger_kinds, req, sample_mandate, txt

from vekalet import store
from vekalet.audit import audit
from vekalet.channels import telegram
from vekalet.channels.telegram import TelegramChannel
from vekalet.decide import decide_quote
from vekalet.ledger import append
from vekalet.mandate import MandateChange
from vekalet.owner import handle_owner
from vekalet.report import build_report
from vekalet.roles import ProposedChanges
from vekalet.textgate import check_text
from vekalet.tools import ask_shop, menu, place_order, quote, wait_owner


def _changes(*cs):
    return ProposedChanges(understood=True, changes=list(cs))


# C1: a failed send must not carry the bot token anywhere
async def test_telegram_send_error_hides_token(monkeypatch):
    fail = httpx.MockTransport(lambda r: httpx.Response(400))
    monkeypatch.setattr(telegram.httpx, "AsyncClient", partial(httpx.AsyncClient, transport=fail))
    with pytest.raises(RuntimeError) as e:
        await TelegramChannel("SECRET123", "1").send("x" * 5000)
    assert "SECRET123" not in str(e.value) and e.value.__cause__ is None


async def test_oversized_customer_text_is_refused(deps):
    assert (await ask_shop(deps, "x" * 2000))["status"] == "denied"
    q = await quote(deps, req(("tavuk döner dürüm", 1)))
    assert (await place_order(deps, q["quote_id"], True, "n" * 2000))["status"] == "denied"
    assert deps.owner_channel.sent == []


# C2: one owner yes gives one discounted quote, however often wait_owner is called
async def test_one_yes_one_quote(deps):
    q = await quote(deps, req(("tavuk döner dürüm", 2), pct=20))
    await handle_owner(deps, txt("evet"))
    a = await wait_owner(deps, q["request_id"], timeout_s=0)
    b = await wait_owner(deps, q["request_id"], timeout_s=0)
    assert a["quote"]["quote_id"] == b["quote"]["quote_id"] and b["quote"]["total"] == "288.00"


# C3: a new read-back closes the unanswered one, and the confirmation says what changed
async def test_report_readback_replaces_older_one(deps, fake_llm):
    for _ in range(2):
        await quote(deps, req(("tavuk döner dürüm", 12), pct=15))
        await handle_owner(deps, txt("hayır"))
    fake_llm.returns(_changes(MandateChange(op="set_price", item="tavuk döner dürüm",
                                            price=Decimal(20))))
    await handle_owner(deps, txt("tavuk 20 lira"))
    await handle_owner(deps, txt("rapor"))
    await handle_owner(deps, txt("evet"))
    items = {i["name"]: i["price"] for i in (await menu(deps))["items"]}
    assert items["tavuk döner dürüm"] == "180"
    assert "yüzde 15" in deps.owner_channel.sent[-1]


# I3: a fuller yes still answers the read-back, a garbled message keeps it
async def test_long_yes_applies_readback(deps, fake_llm):
    fake_llm.returns(_changes(MandateChange(op="set_stock", item="mercimek çorbası", stock="bitti")))
    await handle_owner(deps, txt("çorba bitti"))
    await handle_owner(deps, txt("Evet, onaylıyorum 👍"))
    assert await current_version(deps) == 2


async def test_garbled_message_keeps_readback(deps, fake_llm):
    fake_llm.returns(_changes(MandateChange(op="set_stock", item="mercimek çorbası", stock="bitti")),
                     ProposedChanges(understood=False, changes=[]))
    await handle_owner(deps, txt("çorba bitti"))
    await handle_owner(deps, txt("şey hmm"))
    await handle_owner(deps, txt("evet"))
    assert await current_version(deps) == 2


async def test_yes_with_condition_is_not_a_bare_yes(deps, fake_llm):
    fake_llm.returns(ProposedChanges(understood=False, changes=[]))
    q = await quote(deps, req(("tavuk döner dürüm", 2), pct=20))
    await handle_owner(deps, txt("Olur ama 10 porsiyon üstüne olsun"))
    assert (await wait_owner(deps, q["request_id"], timeout_s=0))["status"] == "pending"


# I2: a bare yes goes to the discount, not to an older open question, and stale asks expire
async def test_bare_yes_goes_to_discount_not_question(deps, fake_llm):
    from vekalet.roles import ShopAnswer
    fake_llm.returns(ShopAnswer(answer=None, out_of_mandate=True))
    a = await ask_shop(deps, "Dürüm glutensiz mi?")
    q = await quote(deps, req(("tavuk döner dürüm", 2), pct=20))
    await handle_owner(deps, txt("evet"))
    assert (await wait_owner(deps, q["request_id"], timeout_s=0))["status"] == "approved"
    assert (await wait_owner(deps, a["request_id"], timeout_s=0))["status"] == "pending"
    assert "yüzde 20" in deps.owner_channel.sent[-1]


async def test_stale_approval_is_not_answered(deps):
    q = await quote(deps, req(("tavuk döner dürüm", 2), pct=20))
    async with deps.pool.connection() as c:
        await c.execute("update owner_requests set created_at = now() - interval '1 hour'")
    await handle_owner(deps, txt("evet"))
    assert (await wait_owner(deps, q["request_id"], timeout_s=0))["status"] == "pending"


# I1: an unreachable owner never leaves a silent request behind
async def test_unreachable_owner_denies_request(deps):
    async def down(text):
        raise RuntimeError("owner channel send failed")
    deps.owner_channel.send = down
    r = await quote(deps, req(("tavuk döner dürüm", 2), pct=20))
    assert r["rule"] == "OWNER_UNREACHABLE"
    async with deps.pool.connection() as c:
        assert await store.pending_request(c, deps.venue_id) is None


async def test_unreachable_owner_still_records_order(deps):
    q = await quote(deps, req(("tavuk döner dürüm", 1)))
    async def down(text):
        raise RuntimeError("owner channel send failed")
    deps.owner_channel.send = down
    o = await place_order(deps, q["quote_id"], True, None)
    assert o["status"] == "alindi" and o["owner_notified"] is False


# I4: changes that would defeat the read-back are refused before it
@pytest.mark.parametrize("change", [
    MandateChange(op="add_item", item="Tavuk Döner Dürüm", price=Decimal(200)),
    MandateChange(op="set_price", item="mercimek çorbası", price=Decimal(-5)),
    MandateChange(op="add_discount", min_qty=0, max_pct=Decimal(100)),
    MandateChange(op="remove_discount"),
])
async def test_bad_change_not_read_back(deps, fake_llm, change):
    fake_llm.returns(_changes(change))
    await handle_owner(deps, txt("bir şey"))
    assert deps.owner_channel.sent[-1] == "Anlayamadım, yazar mısın?"


# I5 and I6: health claims are per item and by stem; "yüzde 10" is a number, not a word
@pytest.mark.parametrize("text,rule", [
    ("Tavuk döner dürüm vejetaryen.", "HEALTH"),
    ("Dürümde gluten yok.", "HEALTH"),
    ("Dürümde fıstık yok, alerji yapmaz.", "HEALTH"),
    ("Mercimek çorbası vejetaryen.", None),
    ("Yüzde 10 indirim var.", None),
])
def test_text_gate_health_and_percent(text, rule):
    d = check_text(text, sample_mandate(), at("12:00"), kill=False)
    assert (d.rule if d else None) == rule


# I7: a row the auditor cannot rerun turns the screen red instead of crashing it
async def test_unreadable_row_is_red(deps):
    async with deps.pool.connection() as c:
        await append(c, deps.venue_id, "decision", {"mandate_version": 1, "now": "bozuk"})
        r = await audit(c)
    assert not r.ok and r.bad_row is not None


# I8: no suggestion from a single ask, nor one the mandate already covers
AT = datetime(2026, 12, 12, 13, 0, tzinfo=ZoneInfo("Europe/Istanbul"))


def _ask(pct, qty):
    return {"kind": "decision", "at": AT, "payload": {
        "verdict": "needs_owner", "rule": "DISCOUNT", "owner_pct": None,
        "request": {"items": [{"name": "x", "qty": qty}], "discount_pct": str(pct)}}}


def test_report_needs_two_asks_and_no_cover():
    assert build_report([_ask(20, 2)], date(2026, 12, 12))[1] == []
    assert build_report([_ask(10, 12), _ask(10, 11)], date(2026, 12, 12), sample_mandate())[1] == []
    assert build_report([_ask(15, 12), _ask(15, 11)], date(2026, 12, 12), sample_mandate())[1] \
        == [MandateChange(op="add_discount", min_qty=11, max_pct=Decimal(15))]


# I10: name folding without Turkish letters and with dotted capital İ
def test_ascii_and_dotted_names_match():
    m = sample_mandate()
    for name in ("TAVUK DONER DURUM", "MERCİMEK ÇORBASI"):
        assert decide_quote(m, req((name, 1)), at("12:00")).verdict == "ok"
    d = decide_quote(m, req(("dürüm", 1)), at("12:00"))
    assert d.rule == "MENU" and "tavuk döner dürüm" in d.reason


# I9: the open stage API shows no free text from owner replies
def test_stage_summary_hides_owner_words(monkeypatch):
    monkeypatch.setenv("CUSTOMER_HASH_SALT", "x")
    from vekalet.app import summary
    s = summary("owner_reply", {"status": "approved", "answer": "Ali Bey 0532 000 00 00"})
    assert "0532" not in s and s == "Usta onayladı"
