import re
from datetime import date, datetime, timedelta
from decimal import Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from pydantic import BaseModel

from gishem.contracts import BookingFields, Lang, Quote
from gishem.db import canonical_json
from gishem.safety.numbers import format_amount
from gishem.venue.pricing import (
    PriceRule,
    in_force,
    match_rules,
    price_lines,
    specificity,
    valid_on,
)

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DAY_NAMES = {
    "tr": ("Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"),
    "en": ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"),
}
LABELS = {
    "tr": {
        "every_day": "her gün",  # the value sits mid-sentence: "saatlerimiz her gün ..."
        "closed": "kapalı",
        "weekday": "hafta içi",
        "weekend": "hafta sonu",
        "online": "online",
        "box_office": "gişede",
        "group": "en az {n} kişilik grup",
        "combo": "{c} paketi",
        "domestic": "yerli",
        "foreign": "yabancı",
        "student": "öğrenci",
        "child": "çocuk",
    },
    "en": {
        "every_day": "every day",
        "closed": "closed",
        "weekday": "weekdays",
        "weekend": "weekends",
        "online": "online",
        "box_office": "at the box office",
        "group": "groups of {n}+",
        "combo": "{c} package",
    },
}


class DateOutsideFacts(Exception):
    """The date lies outside the window load_facts covered, so its prices are unknown here."""

    def __init__(self, visit_date: date, on_date: date, days: int):
        super().__init__(f"{visit_date} outside facts window {on_date} +{days}d")
        self.visit_date = visit_date


class VenueRow(BaseModel):
    id: UUID
    slug: str
    name: str
    kind: str
    city: str
    timezone: str
    languages: list[str]
    status: str
    opening_hours: dict | None
    link_template: str | None
    product_url: str | None
    llm_cap_usd: Decimal | None
    notify_email: str | None


class TicketType(BaseModel):
    id: UUID
    code: str
    name: str
    name_en: str | None = None
    age_rule: str | None
    description: str | None


def ticket_name(t: "TicketType", lang: Lang) -> str:
    """The English name for English replies when the venue gave one, else the Turkish name."""
    return t.name_en if lang == "en" and t.name_en else t.name


class SessionRow(BaseModel):
    id: UUID
    starts_at: datetime
    capacity: int | None
    remaining: int | None
    source: str


class VenueFacts(BaseModel):
    venue: VenueRow
    ticket_types: list[TicketType]
    sessions: list[SessionRow]
    has_sessions: bool  # any session row at any time, removed or not: a venue without one is dateless
    rules: list[PriceRule]
    knowledge: list[tuple[str, str]]
    on_date: date
    days: int


def _check_window(facts: VenueFacts, d: date) -> None:
    if not facts.on_date <= d < facts.on_date + timedelta(days=facts.days):
        raise DateOutsideFacts(d, facts.on_date, facts.days)


async def load_facts(
    conn: AsyncConnection, venue_id: UUID, on_date: date, days: int = 14
) -> VenueFacts:
    """Rules overlapping [on_date, on_date + days) and sessions inside it, in venue local time."""
    last = on_date + timedelta(days=days - 1)
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute("select * from venues where id = %s", [venue_id])
        venue = await cur.fetchone()
        if venue is None:
            raise LookupError(f"venue {venue_id} not found")
        await cur.execute(
            "select * from ticket_types where venue_id = %s order by code", [venue_id]
        )
        ticket_types = [TicketType(**r) for r in await cur.fetchall()]
        await cur.execute(
            "select * from sessions where venue_id = %s and removed_at is null"
            " and (starts_at at time zone %s)::date between %s and %s order by starts_at, id",
            [venue_id, venue["timezone"], on_date, last],
        )
        sessions = [SessionRow(**r) for r in await cur.fetchall()]
        await cur.execute("select exists(select 1 from sessions where venue_id = %s)", [venue_id])
        has_sessions = (await cur.fetchone())["exists"]
        # Rules whose ticket type is missing drop out of the join: no ticket code, no price.
        await cur.execute(
            "select r.*, t.code as ticket_code from price_rules r"
            " join ticket_types t on t.id = r.ticket_type_id and t.venue_id = r.venue_id"
            " where r.venue_id = %s and r.valid_from <= %s"
            " and (r.valid_to is null or r.valid_to >= %s)"
            " order by t.code, r.valid_from, r.id",
            [venue_id, last, on_date],
        )
        rules = [PriceRule(**r) for r in await cur.fetchall()]
    knowledge = await (
        await conn.execute(
            "select topic, body from knowledge where venue_id = %s order by topic, body", [venue_id]
        )
    ).fetchall()
    return VenueFacts(
        venue=VenueRow(**venue),
        ticket_types=ticket_types,
        sessions=sessions,
        has_sessions=has_sessions,
        rules=rules,
        knowledge=knowledge,
        on_date=on_date,
        days=days,
    )


def _cond_key(r: PriceRule) -> tuple:
    return (
        r.ticket_code,
        specificity(r),
        r.customer_group,
        r.day_type,
        r.channel,
        r.min_group_size,
        r.combo_code or "",
    )


def _conditions(r: PriceRule, lang: Lang) -> list[str]:
    lab = LABELS[lang]
    out = [] if r.customer_group == "any" else [lab.get(r.customer_group, r.customer_group)]
    out += [lab[v] for v in (r.day_type, r.channel) if v != "any"]
    if r.min_group_size > 1:
        out.append(lab["group"].format(n=r.min_group_size))
    if r.combo_code:
        out.append(lab["combo"].format(c=r.combo_code))
    return out


def facts_prefix(facts: VenueFacts) -> str:
    """Stable LLM prefix: no prices, no sessions, no dates, so the prompt cache survives."""
    v = facts.venue
    out = [
        f"Venue: {v.name} ({v.kind}, {v.city}). Languages: {', '.join(sorted(v.languages))}.",
        "Opening hours:",
        render_hours(facts, "en"),
        "",
        "Ticket types:",
    ]
    for t in sorted(facts.ticket_types, key=lambda t: t.code):
        extra = "; ".join(x for x in (t.age_rule, t.description) if x)
        out.append(f"- {t.code}: {t.name}" + (f" ({extra})" if extra else ""))
    out += ["", "Priced conditions (amounts are not listed here):"]
    conds = {
        (_cond_key(r), f"- {r.ticket_code}: {', '.join(_conditions(r, 'en')) or 'standard'}")
        for r in facts.rules
    }
    out += [line for _, line in sorted(conds)]
    out += ["", "Venue information:"]
    for topic, body in sorted(facts.knowledge):
        out.append(f"## {topic}\n{body}")
    return "\n".join(out)


def _price_rows(facts: VenueFacts, visit_date: date | None, lang: Lang) -> list[tuple[str, str]]:
    """(label, amount) per price rule, in price table order."""
    if visit_date is not None:
        _check_window(facts, visit_date)
        rules = [r for r in facts.rules if valid_on(r, visit_date)]
    else:  # undated: the rules in force on the load date, both day types
        rules = [r for r in facts.rules if in_force(r, facts.on_date)]
    names = {t.code: ticket_name(t, lang) for t in facts.ticket_types}
    out = []
    for r in sorted(rules, key=_cond_key):
        conds = _conditions(r, lang)
        label = names.get(r.ticket_code, r.ticket_code) + (
            f" ({', '.join(conds)})" if conds else ""
        )
        out.append((label, format_amount(r.price, r.currency, lang)))
    return out


def render_price_table(facts: VenueFacts, visit_date: date | None, lang: Lang) -> str:
    return "\n".join(f"{label}: {amount}" for label, amount in _price_rows(facts, visit_date, lang))


def price_slots(facts: VenueFacts, lang: Lang) -> list[tuple[str, str, str]]:
    """(placeholder name, label, amount) per row of the undated price table."""
    return [(f"price_{i}", label, amount)
            for i, (label, amount) in enumerate(_price_rows(facts, None, lang), 1)]


def render_hours(facts: VenueFacts, lang: Lang) -> str:
    hours = facts.venue.opening_hours
    if not hours:
        return ""
    spans = [f"{h[0]}-{h[1]}" if h else LABELS[lang]["closed"] for h in map(hours.get, DAYS)]
    if len(set(spans)) == 1:
        return f"{LABELS[lang]['every_day']} {spans[0]}"
    return "\n".join(f"{n}: {s}" for n, s in zip(DAY_NAMES[lang], spans))


def number_tokens(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:[.,:/]\d+)*", text))


_SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n")


def venue_phrases(facts: "VenueFacts") -> tuple[str, ...]:
    """Wording the venue wrote itself (information sentences, ticket and venue names), which a
    reply may repeat as it stands: "Tur iki saat sürer." is venue data, not a model-made time."""
    out = {facts.venue.name}
    for t in facts.ticket_types:
        out |= {t.name, t.name_en or ""}
    for _, body in facts.knowledge:
        out |= {p.strip().rstrip(".!?") for p in _SENTENCE_END.split(body)}
    return tuple(sorted((p for p in out if p.strip()), key=lambda p: (-len(p), p)))


def knowledge_numbers(facts: VenueFacts) -> set[str]:
    return {n for _, body in facts.knowledge for n in number_tokens(body)}


async def create_quote(
    conn: AsyncConnection,
    facts: VenueFacts,
    conversation_id: UUID,
    fields: BookingFields,
    now: datetime,
    ttl_min: int,
) -> Quote:
    if fields.visit_date is None:
        raise ValueError("visit_date missing")
    if not fields.items or any(i.ticket_code is None for i in fields.items):
        raise ValueError("ticket_code missing")
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    _check_window(facts, fields.visit_date)
    session_id = None
    if fields.session_time is not None:
        tz = ZoneInfo(facts.venue.timezone)
        local = datetime.combine(fields.visit_date, fields.session_time, tz)
        session_id = next(
            (s.id for s in facts.sessions if s.starts_at == local and s.starts_at > now), None
        )
        if session_id is None:
            raise ValueError(f"no session at {local.isoformat()}")
    # The quote currency is the winners' (match_rules raises MixedCurrency if they differ).
    currency = match_rules(facts.rules, fields.visit_date, fields.items)[0].currency
    lines = price_lines(facts.rules, fields.visit_date, fields.items)
    total = sum((ln.line_total for ln in lines), Decimal(0))
    expires_at = now + timedelta(minutes=ttl_min)
    row = await (
        await conn.execute(
            "insert into quotes (venue_id, conversation_id, visit_date, session_id, lines, total,"
            " currency, expires_at) values (%s, %s, %s, %s, %s::jsonb, %s, %s, %s) returning id",
            [
                facts.venue.id,
                conversation_id,
                fields.visit_date,
                session_id,
                canonical_json([ln.model_dump(mode="json") for ln in lines]),
                total,
                currency,
                expires_at,
            ],
        )
    ).fetchone()
    return Quote(
        id=row[0],
        venue_id=facts.venue.id,
        conversation_id=conversation_id,
        visit_date=fields.visit_date,
        session_id=session_id,
        lines=lines,
        total=total,
        currency=currency,
        expires_at=expires_at,
    )
