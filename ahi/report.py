"""Evening report from the ledger, and the one mandate change it would suggest. Pure."""
from collections import Counter
from datetime import date
from decimal import Decimal
from zoneinfo import ZoneInfo

from ahi.mandate import Mandate, MandateChange, find_item, readback

IST = ZoneInfo("Europe/Istanbul")


def build_report(rows: list[dict], day: date,
                 m: Mandate | None = None) -> tuple[str, list[MandateChange]]:
    today = [r for r in rows if r["at"].astimezone(IST).date() == day]
    decisions = [r["payload"] for r in today if r["kind"] == "decision"]
    orders = sum(r["kind"] == "order" for r in today)
    auto = sum(d["verdict"] == "ok" and d.get("owner_pct") is None for d in decisions)
    asked = [d for d in decisions if d["verdict"] == "needs_owner"]
    text = (f"Bugünün raporu: {orders} sipariş. {auto} teklif kendiliğinden geçti, "
            f"{len(asked)} istek ustaya soruldu.")
    def bulk(items) -> int:  # the same count decide_quote uses: drinks do not count
        return sum(i["qty"] for i in items
                   if not m or (it := find_item(m, i["name"])) is None or it.counts_for_discount)
    wanted = [(Decimal(d["request"]["discount_pct"]), bulk(d["request"]["items"]))
              for d in asked if d.get("rule") == "DISCOUNT" and d["request"].get("discount_pct")]
    # a rate asked at least twice today that the mandate does not already allow
    asked = Counter(p for p, _ in wanted)
    open_ = [(p, min(q for pp, q in wanted if pp == p)) for p, n in asked.most_common() if n >= 2]
    open_ = [(p, q) for p, q in open_
             if not (m and any(d.max_pct >= p and d.min_qty <= q for d in m.discounts))]
    if not open_:
        return text, []
    pct, qty = open_[0]  # ties: the first one asked
    change = MandateChange(op="add_discount", min_qty=qty, max_pct=pct)
    suggestion = readback([change], ask="Bunu vekâlete ekleyelim mi?").removeprefix("Anladığım: ")
    return f"{text} Öneri: {suggestion}", [change]
