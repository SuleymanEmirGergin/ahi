from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from ahi.mandate import MandateChange
from ahi.report import build_report

AT = datetime(2026, 12, 12, 13, 0, tzinfo=ZoneInfo("Europe/Istanbul"))


def dec(verdict, rule=None, pct=None, qty=2):
    return {"kind": "decision", "at": AT, "payload": {
        "verdict": verdict, "rule": rule, "owner_pct": None,
        "request": {"items": [{"name": "tavuk döner dürüm", "qty": qty}],
                    "discount_pct": None if pct is None else str(pct)}}}


def order():
    return {"kind": "order", "at": AT, "payload": {"total": "360.00"}}


def test_report_counts_and_suggests_discount():
    rows = [dec("ok"), dec("ok"), order(), dec("needs_owner", "DISCOUNT", pct=10, qty=12),
            dec("needs_owner", "DISCOUNT", pct=10, qty=10), dec("needs_owner", "DISCOUNT", pct=15, qty=11)]
    text, changes = build_report(rows, date(2026, 12, 12))
    assert "1 sipariş" in text and "3 istek ustaya soruldu" in text
    assert changes == [MandateChange(op="add_discount", min_qty=10, max_pct=Decimal(10))]
    assert text.endswith("vekâlete ekleyelim mi?")


def test_report_ignores_other_days_and_suggests_nothing():
    text, changes = build_report([dec("ok"), order()], date(2026, 12, 13))
    assert "0 sipariş" in text and changes == []


def test_suggested_min_qty_ignores_drinks():
    from helpers import sample_mandate

    from ahi.mandate import Item
    m = sample_mandate()
    m.items.append(Item(name="kola", price=Decimal(40), counts_for_discount=False))
    m.discounts = []

    def ask(qty):
        r = dec("needs_owner", "DISCOUNT", pct=20, qty=qty)
        r["payload"]["request"]["items"].append({"name": "kola", "qty": 5})
        return r
    _, changes = build_report([ask(5), ask(6)], date(2026, 12, 12), m)
    assert changes == [MandateChange(op="add_discount", min_qty=5, max_pct=Decimal(20))]
