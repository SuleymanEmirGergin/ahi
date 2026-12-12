import asyncio
from decimal import Decimal

from helpers import ledger_kinds, txt

from ahi import customer
from ahi.channels.meta import MetaChannel
from ahi.customer import CustomerIntent, Line, handle_customer
from ahi.owner import handle_owner


def _chat():
    out: list[str] = []

    async def send(t: str) -> None:
        out.append(t)
    return out, send


def _order(*items, pct=None):
    return CustomerIntent(kind="order", items=[Line(name=n, qty=q) for n, q in items],
                          discount_pct=None if pct is None else Decimal(pct))


async def _settle():
    await asyncio.gather(*list(customer._tasks))


async def test_order_within_mandate_needs_plain_yes(deps, fake_llm):
    customer._chats.clear()
    fake_llm.returns(_order(("tavuk döner dürüm", 2)))
    out, send = _chat()
    await handle_customer(deps, send, "905551112233", "2 tavuk dürüm")
    assert "toplam 360.00 TL" in out[-1]
    await handle_customer(deps, send, "905551112233", "evet")
    assert out[-1].startswith("Siparişin alındı. Toplam 360.00 TL")
    assert "Yeni sipariş" in deps.owner_channel.sent[-1]
    assert await ledger_kinds(deps) == ["mandate", "decision", "order"]


async def test_discount_goes_to_owner_then_customer_says_yes(deps, fake_llm):
    customer._chats.clear()
    fake_llm.returns(_order(("tavuk döner dürüm", 2), pct=20))
    out, send = _chat()
    await handle_customer(deps, send, "905551112233", "2 tavuk dürüm, yüzde 20 indirim?")
    assert "ustaya soruyorum" in out[-1].lower() and "yüzde 20" in deps.owner_channel.sent[-1]
    await handle_owner(deps, txt("evet"))
    await _settle()
    assert out[-1].startswith("Usta onayladı.") and "288.00 TL" in out[-1]
    assert "yüzde 20 indirimle: toplam" in out[-1]
    await handle_customer(deps, send, "905551112233", "evet")
    assert "Toplam 288.00 TL" in out[-1]


async def test_owner_no_falls_back_to_full_price(deps, fake_llm):
    customer._chats.clear()
    fake_llm.returns(_order(("tavuk döner dürüm", 2), pct=20))
    out, send = _chat()
    await handle_customer(deps, send, "905551112233", "indirim olur mu")
    await handle_owner(deps, txt("hayır"))
    await _settle()
    assert out[-2] == "Usta bu indirimi onaylamadı." and "toplam 360.00 TL" in out[-1]


async def test_yes_without_offer_and_no_cancels(deps, fake_llm):
    customer._chats.clear()
    out, send = _chat()
    await handle_customer(deps, send, "905551112233", "evet")
    assert out[-1].startswith("Bekleyen bir teklif yok")
    fake_llm.returns(_order(("tavuk döner dürüm", 1)))
    await handle_customer(deps, send, "905551112233", "1 dürüm")
    await handle_customer(deps, send, "905551112233", "hayır")
    assert out[-1] == "Tamam, siparişi iptal ettim."
    assert "order" not in await ledger_kinds(deps)


def test_meta_splits_owner_and_customers():
    ch = MetaChannel("t", "1", owner_id="900")

    def hook(sender):
        return {"entry": [{"changes": [{"value": {"messages": [
            {"from": sender, "type": "text", "text": {"body": "selam"}}]}}]}]}
    assert ch.parse(hook("900")).sender == "900" and ch.parse_customer(hook("900")) is None
    assert ch.parse(hook("777")) is None and ch.parse_customer(hook("777")).sender == "777"
