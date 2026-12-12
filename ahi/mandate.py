"""The owner's mandate: a versioned, typed list of what the shop's AI agent may say and do.

The model only proposes MandateChange lists; apply_change runs after the owner says yes.
"""
import json
import re
from datetime import time
from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, model_validator

Stock = Literal["var", "az", "bitti"]


class Item(BaseModel):
    name: str = Field(min_length=1)
    price: Decimal = Field(gt=0)
    stock: Stock = "var"
    counts_for_discount: bool = True  # false for drinks: "5'li dürüm" counts food only


class Discount(BaseModel):
    min_qty: int = Field(ge=1)
    max_pct: Decimal = Field(gt=0, le=100)


class Hours(BaseModel):
    open: time
    close: time
    delivery_until: time


class HealthClaim(BaseModel):
    item: str
    claim: str


class Mandate(BaseModel):
    version: int
    items: list[Item]
    discounts: list[Discount]
    hours: Hours
    promises: list[str]
    remedies: list[str]
    health: list[HealthClaim]

    @model_validator(mode="after")
    def _unique_names(self):
        names = [fold(i.name) for i in self.items]
        if len(names) != len(set(names)):  # a duplicate would keep charging the old price
            raise ValueError("menüde aynı isimde iki kalem var")
        return self


class MandateChange(BaseModel):
    op: Literal["set_price", "set_stock", "add_item", "add_discount", "remove_discount",
                "set_hours", "add_promise", "add_remedy", "add_health", "remove_health"]
    item: str | None = None
    price: Decimal | None = None
    stock: Stock | None = None
    min_qty: int | None = None
    max_pct: Decimal | None = None
    hours: Hours | None = None
    text: str | None = None


class ShopInfo(BaseModel):
    slug: str
    name: str


_FOLD = str.maketrans("ÇĞİIÖŞÜçğıöşü", "cgiiosucgiosu")


def fold(name: str) -> str:
    return re.sub(r"\s+", " ", name.translate(_FOLD).lower()).strip()


def find_item(m: Mandate, name: str) -> Item | None:
    want = fold(name)
    for it in m.items:
        if fold(it.name) == want:
            return it
    # "tavuk dürüm" -> "tavuk döner dürüm": every asked word is in the item's name, one candidate only
    words = set(want.split())
    hits = [it for it in m.items if words and words <= set(fold(it.name).split())]
    return hits[0] if len(hits) == 1 else None


def _num(d: Decimal) -> str:
    return f"{d.normalize():f}"


def _item(m: Mandate, name: str | None) -> Item:
    it = find_item(m, name or "")
    if it is None:
        raise ValueError(f"no menu item {name!r}")
    return it


def apply_change(m: Mandate, ch: list[MandateChange]) -> Mandate:
    new = m.model_copy(deep=True)
    for c in ch:
        match c.op:
            case "set_price":
                _item(new, c.item).price = c.price
            case "set_stock":
                _item(new, c.item).stock = c.stock
            case "add_item":
                new.items.append(Item(name=c.item, price=c.price, stock=c.stock or "var"))
            case "add_discount":
                new.discounts = [d for d in new.discounts if d.min_qty != c.min_qty]
                new.discounts.append(Discount(min_qty=c.min_qty, max_pct=c.max_pct))
            case "remove_discount":
                if c.min_qty is None:
                    raise ValueError("remove_discount needs min_qty")
                new.discounts = [d for d in new.discounts if d.min_qty != c.min_qty]
            case "set_hours":
                new.hours = c.hours
            case "add_promise":
                new.promises.append(c.text)
            case "add_remedy":
                new.remedies.append(c.text)
            case "add_health":
                new.health.append(HealthClaim(item=c.item, claim=c.text))
            case "remove_health":
                new.health = [h for h in new.health
                              if not (fold(h.item) == fold(c.item or "") and fold(h.claim) == fold(c.text or ""))]
    new.version = m.version + 1
    return new


_STOCK = {"bitti": "bitti", "az": "azaldı", "var": "var"}


def _say(c: MandateChange) -> str:
    match c.op:
        case "set_price":
            return f"{c.item} {_num(c.price)} TL."
        case "set_stock":
            return f"{c.item} {_STOCK[c.stock]}."
        case "add_item":
            return f"Menüye {c.item} eklendi, {_num(c.price)} TL."
        case "add_discount":
            return f"{c.min_qty} porsiyon ve üstüne en fazla yüzde {_num(c.max_pct)} indirim."
        case "remove_discount":
            return f"{c.min_qty} porsiyon ve üstü indirimi kaldırıldı."
        case "set_hours":
            h = c.hours
            return (f"Açılış {h.open:%H:%M}, kapanış {h.close:%H:%M}, "
                    f"paket servis son saati {h.delivery_until:%H:%M}.")
        case "add_promise":
            return f"Verilebilecek söz: {c.text}"
        case "add_remedy":
            return f"Sunulabilecek telafi: {c.text}"
        case "add_health":
            return f"{c.item} için söylenebilir: {c.text}."
        case "remove_health":
            return f"{c.item} için artık söylenmez: {c.text}."


def readback(ch: list[MandateChange], ask: str = "Onaylıyor musun?") -> str:
    return " ".join(["Anladığım:", *(_say(c) for c in ch), ask])


def load_shop(path: str) -> tuple[ShopInfo, Mandate]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    return ShopInfo(**raw["shop"]), Mandate(**raw["mandate"])
