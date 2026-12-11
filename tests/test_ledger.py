from helpers import at, req, sample_mandate, seed_mandate

from vekalet.audit import audit
from vekalet.ledger import append, decision_payload

M = sample_mandate()


async def test_clean_ledger_is_green(conn, venue):
    await seed_mandate(conn, venue, M)
    await append(conn, venue, "decision", decision_payload(M, req(("tavuk döner dürüm", 2)), at("12:00")))
    assert (await audit(conn)).ok


async def test_edited_payload_is_red_at_that_row(conn, venue):
    await seed_mandate(conn, venue, M)
    rid = await append(conn, venue, "decision",
                       decision_payload(M, req(("tavuk döner dürüm", 2)), at("12:00")))
    await conn.execute(
        "update ledger set payload = jsonb_set(payload, '{total}', '\"1.00\"') where id = %s", (rid,))
    r = await audit(conn)
    assert (r.ok, r.bad_row) == (False, rid)


async def test_deleted_tail_is_red(conn, venue):
    await seed_mandate(conn, venue, M)
    rid = await append(conn, venue, "order", {"quote_id": "q", "order_id": "o"})
    await conn.execute("delete from ledger where id = %s", (rid,))
    assert not (await audit(conn)).ok


async def test_rederivation_catches_consistent_lie(conn, venue):
    # a row written with a wrong verdict but a valid hash: the chain is fine, the rerun disagrees
    await seed_mandate(conn, venue, M)
    p = decision_payload(M, req(("tavuk döner dürüm", 2), pct=20), at("12:00")) | {
        "verdict": "ok", "rule": None}
    rid = await append(conn, venue, "decision", p)
    r = await audit(conn)
    assert (r.ok, r.bad_row) == (False, rid)
