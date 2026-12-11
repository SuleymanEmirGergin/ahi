from helpers import at, sample_mandate, seed_mandate

from vekalet.audit import audit
from vekalet.ledger import append
from vekalet.textgate import check_text

M = sample_mandate()


def test_price_from_mandate_passes():
    assert check_text("Tavuk döner dürüm 180 TL.", M, at("12:00"), kill=False) is None


def test_invented_price_denied():
    assert check_text("Tavuk döner dürüm 155 TL.", M, at("12:00"), kill=False).rule == "NUMBERS"


def test_listed_health_claim_passes_unlisted_denied():
    assert check_text("Mercimek çorbası vejetaryen.", M, at("12:00"), kill=False) is None
    assert check_text("Dürüm glutensiz.", M, at("12:00"), kill=False).rule == "HEALTH"


def test_payment_link_denied():
    assert check_text("Ödeme için www.ornek.com", M, at("12:00"), kill=False).rule == "LINK"


def test_refund_promise_denied():
    assert check_text("Merak etmeyin, iade ederiz.", M, at("12:00"), kill=False).rule == "PROMISE"


def test_kill_denies_everything():
    assert check_text("Merhaba.", M, at("12:00"), kill=True).rule == "KILL"


async def test_audit_reruns_text_gate(conn, venue):
    await seed_mandate(conn, venue, M)
    rid = await append(conn, venue, "text_gate", {
        "mandate_version": 1, "text": "Dürüm 155 TL.", "now": at("12:00").isoformat(),
        "kill": False, "verdict": "approved", "rule": None})
    r = await audit(conn)
    assert (r.ok, r.bad_row) == (False, rid)
