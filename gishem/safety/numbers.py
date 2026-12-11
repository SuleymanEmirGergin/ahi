"""Find and format the money amounts, dates and times in a message.

Everything fails closed: text is NFKC-normalized first, dates are found and blanked, then
currency-marked amounts, then times, then bare numbers. A bare number joined to a marked amount
("1.350, çocuk 900 TL", "900-1.400 TL", "2 x 1.400 = 2.800 TL") takes that amount's currency.
What cannot be checked (an impossible date, a signed amount, a time with seconds) is reported by
number_problems() so the gate can deny it.
"""
import itertools
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, time
from decimal import Decimal

from gishem.contracts import Lang

MONTHS = {
    "tr": ("Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran",
           "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"),
    "en": ("January", "February", "March", "April", "May", "June",
           "July", "August", "September", "October", "November", "December"),
}


def _fold(name: str) -> str:
    return name.translate({0x130: "i", 0x131: "i"}).casefold()  # KASIM, Kasım and kasim alike


_MONTH_NO = {_fold(n): i for names in MONTHS.values() for i, n in enumerate(names, 1)}
_MONTH_NO |= {_fold(n[:3]): i for i, n in enumerate(MONTHS["en"], 1)} | {"sept": 9}


def _alt(names) -> str:
    return "|".join(sorted(map(re.escape, names), key=len, reverse=True))


_LETTER = r"[^\W\d_]"
_NOT_LETTER_BEFORE, _NOT_LETTER_AFTER = rf"(?<!{_LETTER})", rf"(?!{_LETTER})"
_CUR = (
    rf"₺|€|\$|{_NOT_LETTER_BEFORE}(?:"
    rf"(?i:tl|try|eur|usd){_NOT_LETTER_AFTER}"
    rf"|(?i:(?:türk\s+)?lira|euro|dolar|dollar){_LETTER}*)"  # with suffixes: "liralık"
)
_SP = r"[^\S\r\n]*"  # spaces, tabs and no-break spaces
# a sign touches its number or sits between the number and its mark ("TL - 1.350", "1.350- TL");
# "3 kişi - 4.050 TL" and a "- 1.350 TL" bullet are dashes
_MINUS = r"[-\N{MINUS SIGN}]"
_NUM = r"[0-9]{1,3}(?:[.,][0-9]{3})+(?:[.,][0-9]{1,2})?|[0-9]+(?:[.,][0-9]{1,2})?"
_NUM_END = r"(?![.,]?[0-9])"
_AMOUNT = re.compile(
    rf"(?P<sa>{_MINUS})?(?P<ma>{_CUR}){_SP}(?P<sa2>{_MINUS}{_SP})?(?P<a>{_NUM}){_NUM_END}"
    rf"|(?<![0-9.,])(?P<sb>{_MINUS})?(?P<b>{_NUM}){_NUM_END}(?P<sb2>{_SP}{_MINUS})?{_SP}"
    rf"(?P<mb>{_CUR})"
)
_BARE = re.compile(rf"(?<![0-9.,])(?P<s>{_MINUS})?(?P<n>{_NUM}){_NUM_END}")
_RANGE_BEFORE = re.compile(rf"(?:[0-9]|{_CUR})\s*$")  # "900 -1.400": the dash joins, not a sign
_JOIN = r"\s*(?:[,=x×–-]|\bve\b|\bile\b)\s*"
_JOIN_FORWARD = re.compile(rf"{_JOIN}(?:{_LETTER}+\s+){{0,3}}", re.IGNORECASE)
_JOIN_BACK = re.compile(r"\s*(?:[=x×–-]|\bile\b)\s*", re.IGNORECASE)
_ARASI = re.compile(r"\s+aras[ıi]", re.IGNORECASE)

_TIME = re.compile(r"(?<![0-9.,:/])([01]?[0-9]|2[0-3])[:.]([0-5][0-9])(?![0-9]|[.,:][0-9])")
_TIME_SECONDS = re.compile(
    r"(?<![0-9.,:/])(?:[01]?[0-9]|2[0-3])(?P<s>[:.])[0-5][0-9](?P=s)[0-9]{1,2}(?![0-9])"
)

# a year must not be the number of a following amount ("30 Kasım 2000 TL")
_YEAR = rf"(?P<y>[0-9]{{4}})(?![0-9]|[.,:][0-9]|{_SP}(?:{_CUR}))"
_TR_MONTH = rf"(?P<tr>{_alt(MONTHS['tr'])})[a-zçğıöşü]*"  # Turkish case suffix: "Kasımda"
_EN_MONTH = rf"(?P<en>{_alt(MONTHS['en'] + tuple(n[:3] for n in MONTHS['en']) + ('Sept',))})"
_EN_MONTH += rf"\.?{_NOT_LETTER_AFTER}"
_DAY = r"(?<![0-9.,:/])(?P<d>[0-9]{1,2})(?:st|nd|rd|th)?"
_DAY_RANGE = rf"(?:(?<![0-9.,:/])(?P<d0>[0-9]{{1,2}}){_SP}[-–]{_SP})?"  # "15-20 Aralık"
_DATE_END = r"(?![0-9]|[.,:/-][0-9])"
_DATES = [
    re.compile(r"(?<![0-9.,:/-])(?P<y>[0-9]{4})-(?P<m>[0-9]{1,2})-(?P<d>[0-9]{1,2})" + _DATE_END),
    re.compile(r"(?<![0-9.,:/-])(?P<d>[0-9]{1,2})(?P<s>[./-])(?P<m>[0-9]{1,2})(?P=s)"
               r"(?P<y>[0-9]{4})" + _DATE_END),
    re.compile(rf"{_DAY_RANGE}{_DAY}\.?\s+(?:{_TR_MONTH}|{_EN_MONTH})(?:\s+{_YEAR})?",
               re.IGNORECASE),
    re.compile(rf"{_NOT_LETTER_BEFORE}{_EN_MONTH}\s+{_DAY}(?![0-9])(?:,?\s+{_YEAR})?",
               re.IGNORECASE),
]


def _iso(mark: str) -> str:
    m = _fold(mark)
    if m in ("₺", "tl", "try") or "lira" in m:
        return "TRY"
    return "EUR" if m == "€" or m.startswith("eur") else "USD"


def _to_decimal(num: str) -> Decimal:
    last = max(num.rfind("."), num.rfind(","))
    if last < 0 or len(num) - last - 1 == 3:  # "1.350", "1,350,000": all separators group thousands
        return Decimal(num.replace(".", "").replace(",", ""))
    whole = num[:last].replace(".", "").replace(",", "")
    return Decimal(f"{whole}.{num[last + 1:]}")


def _blank(text: str, spans) -> str:
    for start, end in spans:
        text = text[:start] + " " * (end - start) + text[end:]
    return text


@dataclass
class _Num:
    start: int
    end: int
    value: Decimal
    currency: str | None
    signed: bool
    separator: bool = False


@dataclass
class _Scan:
    dates: list[tuple[int, int, int | None]]  # (day, month, year or None)
    money: list[_Num]
    unmarked: list[_Num]  # bare amounts the caller reads in its own currency
    times: list[time]
    problems: list[str]


def _is_sign(text: str, m: re.Match, group: str) -> bool:
    return bool(m[group]) and not _RANGE_BEFORE.search(text, 0, m.start(group))


def _scan(text: str) -> _Scan:
    text = unicodedata.normalize("NFKC", text)
    problems, found = [], []
    for pattern in _DATES:
        matches = list(pattern.finditer(text))
        for m in matches:
            g = m.groupdict()
            month = int(g["m"]) if g.get("m") else _MONTH_NO[_fold(g.get("tr") or g["en"])]
            year = int(g["y"]) if g["y"] else None
            if g.get("d0"):
                found.append((m.start(), (int(g["d0"]), month, year)))
            found.append((m.start("d"), (int(g["d"]), month, year)))
        text = _blank(text, [m.span() for m in matches])
    dates = [parts for _, parts in sorted(found)]
    for d, mo, y in dates:
        try:
            date(y or 2000, mo, d)  # 2000 is a leap year, so a yearless 29 February is possible
        except ValueError:
            problems.append(f"impossible date {d}.{mo}.{y or ''}")

    nums, taken = [], []
    for m in _AMOUNT.finditer(text):
        signed = _is_sign(text, m, "sa" if m["ma"] else "sb") or bool(m["sa2"] or m["sb2"])
        start = m.start() if signed else m.start("ma" if m["ma"] else "b")
        nums.append(_Num(start, m.end(), _to_decimal(m["a"] or m["b"]), _iso(m["ma"] or m["mb"]),
                         signed))
        taken.append(m.span())
    for m in _TIME_SECONDS.finditer(_blank(text, taken)):
        problems.append(f"time with seconds {m[0]}")
        taken.append(m.span())
    times = []
    for m in _TIME.finditer(_blank(text, taken)):
        times.append(time(int(m[1]), int(m[2])))
        taken.append(m.span())
    for m in _BARE.finditer(_blank(text, taken)):
        signed = _is_sign(text, m, "s")
        nums.append(_Num(m.start() if signed else m.start("n"), m.end(), _to_decimal(m["n"]),
                         None, signed, bool(set(m["n"]) & set(".,"))))

    nums.sort(key=lambda n: n.start)
    changed = True
    while changed:  # spread currencies along joined numbers until nothing changes
        changed = False
        for left, right in itertools.pairwise(nums):
            gap = text[left.end:right.start]
            if left.currency is None and right.currency and _JOIN_FORWARD.fullmatch(gap):
                left.currency, changed = right.currency, True
            elif right.currency is None and left.currency and (
                _JOIN_BACK.fullmatch(gap)
                or (_JOIN_FORWARD.fullmatch(gap) and _ARASI.match(text, right.end))
            ):
                right.currency, changed = left.currency, True
    money = [n for n in nums if n.currency]
    # every other number with a separator or of 100 and over is an amount too; smaller whole
    # numbers stay counts, ages and hours ("2 yetişkin", "24 saat")
    unmarked = [n for n in nums if not n.currency and (n.separator or n.value >= 100)]
    problems += [f"signed amount {n.value}" for n in money + unmarked if n.signed]
    return _Scan(dates, money, unmarked, times, problems)


def extract_money(text: str) -> list[tuple[Decimal, str]]:
    """Every amount with a currency mark, or joined to one, as (value, ISO code)."""
    return [(n.value, n.currency) for n in _scan(text).money]


def extract_amounts(text: str) -> list[Decimal]:
    return [n.value for n in _scan(text).money]


def extract_unmarked_amounts(text: str) -> list[Decimal]:
    """Numbers with no currency that still count as amounts: a separator, or 100 and over."""
    return [n.value for n in _scan(text).unmarked]


def extract_times(text: str) -> list[time]:
    return _scan(text).times


def extract_dates(text: str, today: date) -> list[date]:
    out = []
    for day, month, year in _scan(text).dates:
        # a yearless date is the first one on or after today; an impossible date is left out
        # here and reported by number_problems()
        for y in [year] if year else range(today.year, today.year + 9):
            try:
                d = date(y, month, day)
            except ValueError:
                continue
            if year or d >= today:
                out.append(d)
                break
    return out


def number_problems(text: str) -> list[str]:
    """Numbers the gate cannot check: impossible dates, signed amounts, times with seconds."""
    return _scan(text).problems


def format_amount(value: Decimal, currency: str, lang: Lang) -> str:
    s = f"{value:,.0f}" if value == value.to_integral_value() else f"{value:,.2f}"
    if lang == "tr":
        s = s.translate(str.maketrans(",.", ".,"))
        return f"{s} {'TL' if currency == 'TRY' else currency}"
    return f"{currency} {s}"


def format_date(d: date, lang: Lang) -> str:
    return f"{d.day} {MONTHS[lang][d.month - 1]} {d.year}"


def format_time(t: time) -> str:
    return f"{t:%H:%M}"
