"""Evening report from the ledger, and the one mandate change it would suggest. Pure."""
from collections import Counter
from datetime import date
from decimal import Decimal
from zoneinfo import ZoneInfo

from vekalet.mandate import MandateChange, readback

IST = ZoneInfo("Europe/Istanbul")


def build_report(rows: list[dict], day: date) -> tuple[str, list[MandateChange]]:
    today = [r for r in rows if r["at"].astimezone(IST).date() == day]
    decisions = [r["payload"] for r in today if r["kind"] == "decision"]
    orders = sum(r["kind"] == "order" for r in today)
    auto = sum(d["verdict"] == "ok" and d.get("owner_pct") is None for d in decisions)
    asked = [d for d in decisions if d["verdict"] == "needs_owner"]
    text = (f"Bugünün raporu: {orders} sipariş. {auto} teklif kendiliğinden geçti, "
            f"{len(asked)} istek ustaya soruldu.")
    wanted = [(Decimal(d["request"]["discount_pct"]), sum(i["qty"] for i in d["request"]["items"]))
              for d in asked if d.get("rule") == "DISCOUNT" and d["request"].get("discount_pct")]
    if not wanted:
        return text, []
    pct = Counter(p for p, _ in wanted).most_common(1)[0][0]  # ties: the first one asked
    qty = min(q for p, q in wanted if p == pct)
    change = MandateChange(op="add_discount", min_qty=qty, max_pct=pct)
    suggestion = readback([change], ask="Bunu vekâlete ekleyelim mi?").removeprefix("Anladığım: ")
    return f"{text} Öneri: {suggestion}", [change]
