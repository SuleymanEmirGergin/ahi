from datetime import time
from decimal import Decimal

from helpers import at, req, sample_mandate

from vekalet.decide import decide_quote
from vekalet.mandate import Hours

M = sample_mandate()


def test_price_comes_from_mandate():
    d = decide_quote(M, req(("tavuk döner dürüm", 2)), at("12:00"))
    assert d.verdict == "ok" and d.total == Decimal("360.00")


def test_name_variants_match():
    for n in ("Tavuk Döner Dürüm", "tavuk dürüm", "TAVUK DÖNER DÜRÜM"):
        assert decide_quote(M, req((n, 1)), at("12:00")).total == Decimal("180.00")


def test_unknown_item_denied_without_price():
    d = decide_quote(M, req(("lahmacun", 1)), at("12:00"))
    assert (d.verdict, d.rule, d.total) == ("denied", "MENU", None)


def test_out_of_stock_denied():
    assert decide_quote(M, req(("kuru fasulye", 1)), at("12:00")).rule == "STOCK"


def test_discount_within_mandate():
    d = decide_quote(M, req(("tavuk döner dürüm", 10), pct=10), at("12:00"))
    assert d.verdict == "ok" and d.total == Decimal("1620.00")


def test_discount_beyond_mandate_needs_owner():
    d = decide_quote(M, req(("tavuk döner dürüm", 2), pct=20), at("12:00"))
    assert (d.verdict, d.rule) == ("needs_owner", "DISCOUNT")


def test_owner_one_off_yes_allows_discount():
    d = decide_quote(M, req(("tavuk döner dürüm", 2), pct=20), at("12:00"), owner_pct=Decimal(20))
    assert d.verdict == "ok" and d.total == Decimal("288.00")


def test_after_delivery_hour_denied():
    assert decide_quote(M, req(("tavuk döner dürüm", 1)), at("22:30")).rule == "HOURS"


def test_past_midnight_hours():
    late = M.model_copy(update={"hours": Hours(open=time(11), close=time(2), delivery_until=time(2))})
    assert decide_quote(late, req(("tavuk döner dürüm", 1)), at("01:30")).verdict == "ok"
    assert decide_quote(late, req(("tavuk döner dürüm", 1)), at("03:00")).rule == "HOURS"
