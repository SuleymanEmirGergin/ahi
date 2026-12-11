from decimal import Decimal

from helpers import (current_version, fake_transcribe, is_killed_flag, owner_reply_count, req,
                     txt, voice)

from vekalet import owner
from vekalet.mandate import MandateChange
from vekalet.owner import handle_owner
from vekalet.roles import ProposedChanges
from vekalet.tools import menu, quote, wait_owner


async def test_stop_and_resume(deps):
    await handle_owner(deps, txt("Dur"))
    assert await is_killed_flag(deps)
    await handle_owner(deps, txt("devam"))
    assert not await is_killed_flag(deps)


async def test_yes_approves_pending_discount_once(deps):
    q = await quote(deps, req(("tavuk döner dürüm", 2), pct=20))
    await handle_owner(deps, txt("evet"))
    await handle_owner(deps, txt("evet"))  # second yes: nothing pending, goes to update path
    w = await wait_owner(deps, q["request_id"])
    assert w["status"] == "approved" and w["quote"]["total"] == "288.00"
    assert await owner_reply_count(deps) == 1


async def test_rule_reply_resolves_then_asks_permanent(deps, fake_llm):
    fake_llm.returns(ProposedChanges(understood=True,
        changes=[MandateChange(op="add_discount", min_qty=10, max_pct=Decimal(10))]))
    q = await quote(deps, req(("tavuk döner dürüm", 2), pct=20))
    await handle_owner(deps, txt("10 porsiyon üstüne yüzde 10 olur"))
    assert (await wait_owner(deps, q["request_id"]))["status"] == "denied"  # 2 portions, 20%: out
    assert deps.owner_channel.sent[-1].endswith("Bunu kalıcı madde yapayım mı?")
    await handle_owner(deps, txt("evet"))
    assert (await current_version(deps)) == 2


async def test_readback_no_keeps_mandate(deps, fake_llm):
    fake_llm.returns(ProposedChanges(understood=True,
        changes=[MandateChange(op="set_stock", item="tavuk döner dürüm", stock="bitti")]))
    await handle_owner(deps, txt("tavuk bitti"))
    await handle_owner(deps, txt("hayır"))
    assert (await current_version(deps)) == 1


async def test_readback_yes_changes_menu(deps, fake_llm):
    fake_llm.returns(ProposedChanges(understood=True,
        changes=[MandateChange(op="set_stock", item="tavuk döner dürüm", stock="bitti")]))
    await handle_owner(deps, txt("tavuk bitti"))
    assert deps.owner_channel.sent[-1] == "Anladığım: tavuk döner dürüm bitti. Onaylıyor musun?"
    await handle_owner(deps, txt("evet"))
    items = {i["name"]: i["stock"] for i in (await menu(deps))["items"]}
    assert items["tavuk döner dürüm"] == "bitti"


async def test_empty_transcript_changes_nothing(deps, monkeypatch):
    monkeypatch.setattr(owner, "transcribe", fake_transcribe(""))
    await handle_owner(deps, voice("F1"))
    assert deps.owner_channel.sent[-1] == "Anlayamadım, yazar mısın?"
    assert (await current_version(deps)) == 1


async def test_change_naming_unknown_item_is_not_read_back(deps, fake_llm):
    fake_llm.returns(ProposedChanges(understood=True,
        changes=[MandateChange(op="set_price", item="lahmacun", price=Decimal(90))]))
    await handle_owner(deps, txt("lahmacun 90 olsun"))
    assert deps.owner_channel.sent[-1] == "Anlayamadım, yazar mısın?"


async def test_late_reply_still_resolves(deps):
    q = await quote(deps, req(("tavuk döner dürüm", 2), pct=20))
    assert (await wait_owner(deps, q["request_id"], timeout_s=0))["status"] == "pending"
    await handle_owner(deps, txt("olur"))
    assert (await wait_owner(deps, q["request_id"], timeout_s=0))["status"] == "approved"


async def test_rapor_sends_report(deps):
    await quote(deps, req(("tavuk döner dürüm", 2)))
    await handle_owner(deps, txt("Rapor"))
    assert deps.owner_channel.sent[-1].startswith("Bugünün raporu:")
