"""Deterministic gate: the only place an ApprovedAction can be created.

Rules run in a fixed order and the first one that fails is returned:
KILL, HANDOFF, CONSENT, WINDOW, then NOTICE for a notice action and PAID for a confirm action
(each ends there), else NUMBERS, SCRIPT, CAPACITY, PROMISE, LINK. A staff_reply needs an open
handoff and ends after WINDOW: the venue's own staff may name prices and share links.
"""
import hashlib
import re
import unicodedata
from dataclasses import InitVar, dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from gishem.contracts import Lang, ProposedAction
from gishem.safety.numbers import (
    extract_dates,
    extract_money,
    extract_times,
    extract_unmarked_amounts,
    number_problems,
)
from gishem.venue.facts import number_tokens

_GATE_TOKEN = object()

WHATSAPP_WINDOW = timedelta(hours=24)
# closer than this to the end counts as closed, so the window cannot shut while Twilio hands the
# message to Meta
WINDOW_MARGIN = timedelta(minutes=5)

_TURKISH = frozenset("ÇĞİÖŞÜçğöşü")
_TR_LETTERS = frozenset("çğıöşüÇĞİÖŞÜ")
_LATIN_BASE = re.compile(r"LATIN .*?LETTER (?:\w+ )*?([A-Z])(?: |$)")
# inside a word these are a splitter, not text: unassigned, private use, surrogate, other and
# modifier symbols (emoji, Braille blank) and spacing marks
_SPLITTERS = frozenset(["Cn", "Co", "Cs", "So", "Sk", "Mc"])
# Turkish letters fold to ASCII, "_" and punctuation read as spaces (after _visible), so
# "İADE GARANTİLİ", "Iade garantili" and "**iade** garantılı" all match "iade garantili".
_FOLD = str.maketrans("ÇĞİIÖŞÜçğıöşü_", "cgiiosucgiosu ")
_PUNCT = re.compile(r"[^\w\s]")
_URL = re.compile(
    r"https?://|www\.|(?:[^\W_][\w-]*\.)+(?:com\.tr|com|net|org|tr|io|app|link|me|co)\b",
    re.IGNORECASE,
)


def in_window(last_inbound_at: datetime | None, now: datetime) -> bool:
    """Whether free text may still go to a WhatsApp customer who last wrote at `last_inbound_at`."""
    return last_inbound_at is not None and now - last_inbound_at < WHATSAPP_WINDOW - WINDOW_MARGIN


def _base(c: str) -> str:
    """ᴛ, ɪ, ŧ, ø, ɡ, ß read as t, i, t, o, g, s; one character in, one out. A letter whose name
    has no single base letter (æ, œ, ʒ) stays, and foreign_letter denies it."""
    if not c.isalpha() or c.isascii() or c in _TR_LETTERS:
        return c
    m = _LATIN_BASE.match(unicodedata.name(c, ""))
    return m[1].lower() if m else c


def _visible(text: str) -> str:
    """`text` as the number and wording checks read it: NFKC, then every format character
    (zero-width, bidi, tag, soft hyphen), combining mark and enclosing mark dropped, so none can
    split a word. A Turkish letter keeps its mark; any other precomposed letter loses it, since
    NFKC would otherwise fold "T" and a combining dot into "Ṫ" and hide "Two". A Latin lookalike
    ("ᴛwenty") reads as its base letter."""
    return "".join(
        c if c in _TURKISH else "".join(
            _base(d) for d in unicodedata.normalize("NFD", c)
            if unicodedata.category(d) not in ("Cf", "Mn", "Me"))
        for c in unicodedata.normalize("NFKC", text))


def _norm(text: str) -> str:
    return " ".join(_PUNCT.sub(" ", _visible(text).translate(_FOLD).lower()).split())


CAPACITY_CLAIMS = tuple(map(_norm, (
    "yer var", "müsait", "boş yer", "kontenjan var", "available", "spots left", "seats left",
)))
BANNED_PROMISES = tuple(map(_norm, (
    "iade garantili", "kesin yer", "yer garantisi", "indirim yapabiliriz", "ücretsiz giriş",
    "garanti ediyoruz", "guaranteed", "full refund", "we can give you a discount", "free entry",
    # never true in the pilot: the sale and the payment happen on the venue's own page
    "biletiniz kesildi", "rezervasyonunuz onaylandı", "ödemeniz alındı",
    "your ticket is issued", "your booking is confirmed", "payment received",
    # confirmation claims a writer produced or may produce. A correct "no" ("I cannot get your
    # booking confirmed here") passes through the negation guard in _first, and the Turkish
    # negatives ("onaylayamıyoruz", "onaylanmadı") are other words.
    "booking confirmed", "reservation confirmed", "has been confirmed", "rezervasyon onaylandı",
    "rezervasyonunuzu onaylıyoruz", "rezervasyonunuzu onayladık", "rezervasyonunuz onaylanmıştır",
    "rezervasyonunuz alındı", "rezervasyonunuzu aldık", "rezervasyonunuz tamamlandı",
    "rezervasyonunuz oluşturuldu", "biletleriniz ayrıldı", "your reservation is confirmed",
    "we have confirmed your booking", "we confirm your booking",
    # the confirmation template's own claim, which only a confirm action may make
    "ödemeniz onaylandı", "tarafından onaylandı", "payment confirmed",
    "payment has been confirmed",
    # Gishem never discounts, refunds or holds seats itself
    "özel indirim", "iade ederiz", "yeriniz ayrıldı", "yerinizi ayırdık",
    "your seats are reserved", "we will refund",
)))


@dataclass(frozen=True)
class GateContext:
    kill: bool
    handoff_active: bool
    consent_closed: bool
    channel_kind: str
    last_inbound_at: datetime | None
    now: datetime
    allowed_amounts: set[Decimal]
    allowed_times: set[time]
    allowed_dates: set[date]
    capacity_known: bool
    audit_flagged: bool
    quote_valid: bool
    link_exists_for_quote: bool
    template_name: str | None  # a WhatsApp confirm's Content SID (orders._confirm), else None
    lang: Lang  # the reply's language: which spelled-out number words to look for
    currency: str = "TRY"  # ISO code every amount in the text must be in
    link_url: str | None = None  # the one URL a send_link action may carry (links.build_link)
    # When set, every digit token (venue.facts.number_tokens) outside the action's own link must
    # be one of these: the server-filled values and the venue information. This catches what the
    # parsers above cannot read, like "1350,900", "15 ve 20 Aralık" or Arabic-Indic digits.
    allowed_tokens: frozenset[str] | None = None
    # The confirmation text of the paid order for the action's quote in this conversation
    # (orders.paid_confirmation); None when there is no paid order. Only a confirm action reads it.
    confirmation: str | None = None
    # Wording the venue wrote itself (facts.venue_phrases): number words inside it are venue data.
    venue_phrases: tuple[str, ...] = ()
    # The venue's filled wa_notice template; only a notice action reads it.
    notice_text: str | None = None


@dataclass(frozen=True)
class Denial:
    rule: str
    reason: str


@dataclass(frozen=True)
class ApprovedAction:
    action: ProposedAction
    idem_key: str
    _token: InitVar[object] = None

    def __post_init__(self, _token: object) -> None:
        if _token is not _GATE_TOKEN:
            raise TypeError("ApprovedAction is created only by gate.check")


def idem_key(action: ProposedAction) -> str:
    a = action
    return hashlib.sha256(
        f"{a.venue_id}|{a.conversation_id}|{a.kind}|{a.decision_key}".encode()
    ).hexdigest()


def foreign_letter(text: str) -> str | None:
    """The first letter outside ASCII and the Turkish alphabet once marks and Latin lookalikes are
    read away: a stray Arabic, Cyrillic or CJK character, or an exotic Latin one (æ, ʒ)."""
    return next((c for c in _visible(text)
                 if c.isalpha() and not c.isascii() and c not in _TR_LETTERS), None)


def symbol_in_word(text: str) -> str | None:
    """The first splitter character with a letter right on both sides ("twen😀ty"). Between
    words ("Merhaba 😊") it is fine. Dropping it instead would glue the halves into a word."""
    s = "".join(c for c in unicodedata.normalize("NFKC", text)
                if unicodedata.category(c) not in ("Cf", "Mn", "Me"))
    return next((c for i, c in enumerate(s[1:-1], 1) if unicodedata.category(c) in _SPLITTERS
                 and s[i - 1].isalpha() and s[i + 1].isalpha()), None)


def _pattern(phrase: str) -> re.Pattern[str]:
    # whole words, with any space optional: "free entry", "freeentry" and "guaran teed" match,
    # "rezervasyonunuz alındıktan" does not match "rezervasyonunuz alındı"
    return re.compile(r"(?<!\w)" + " ?".join(map(re.escape, phrase.replace(" ", ""))) + r"(?!\w)")


def _first(phrases: tuple[str, ...], text: str, whole_words: bool = False) -> str | None:
    """The first phrase found in normalised `text`: as a substring, or as whole words. There is
    no negation guard: "Don't worry, booking confirmed" must stay denied, so "I cannot get your
    booking confirmed" is denied too (the safe side)."""
    glued = text.replace(" ", "")  # "free_entry", "full*refund", "spots<soft hyphen>left"
    return next((p for p in phrases if (_pattern(p).search(text) if whole_words
                                        else p in text or p.replace(" ", "") in glued)), None)


def _inflected(stems: dict[str, str]) -> str:
    """Turkish stems with their plural, case, possessive, -lik and distributive endings, in each
    stem's own vowel harmony (low, high vowel after _FOLD): "sekizde", "yüze", "elliye" match,
    "bina" (not "bin"), "yüzme" and ordinals like "birinci" do not."""
    out = []
    for stem, (lo, hi) in stems.items():
        case = rf"[yn]?{lo}|n?[dt]{lo}(?:n|ki)?"
        out.append(rf"{stem}(?:l{lo}r)?(?:{case}|[yns]?{hi}(?:n(?:{case})?)?|l{hi}k|s?{lo}r|c{lo})?")
    return "|".join(out)


_TR_SMALL = {
    "bir": "ei", "iki": "ei", "uc": "eu", "dort": "eu", "dord": "eu", "bes": "ei", "alti": "ai",
    "yedi": "ei", "sekiz": "ei", "dokuz": "au", "yarim": "ai", "bucuk": "au", "bucug": "au",
}
_TR_BIG = {
    "yirmi": "ei", "otuz": "au", "kirk": "ai", "elli": "ei", "altmis": "ai", "yetmis": "ei",
    "seksen": "ei", "doksan": "ai", "yuz": "eu", "bin": "ei", "milyon": "au", "milyar": "ai",
}
# the stems a glued number ("onbeş", "üçyüzelli") is built from, each with its ending harmony
_TR_STEMS = {s: h for s, h in (_TR_SMALL | _TR_BIG | {"on": "au"}).items()
             if s not in ("yarim", "bucuk", "bucug")}
_TR_TAIL = {s: re.compile(_inflected({s: h})) for s, h in _TR_STEMS.items()}


def _glued_number(word: str) -> bool:
    """A folded word made of two or more number stems, the last one with the usual endings:
    "onbeste", "ikiyuz", "ucyuzelli". Not when it starts with "bir" ("birbirine", "birikim") or
    repeats a stem ("yuzyuze")."""
    def rest_ok(rest: str, prev: str | None, n: int) -> bool:
        for s in _TR_STEMS:
            if s == prev or not rest.startswith(s):
                continue
            if n and _TR_TAIL[s].fullmatch(rest) or rest_ok(rest[len(s):], s, n + 1):
                return True
        return False
    return not word.startswith("bir") and rest_ok(word, None, 0)


_NEVER = re.compile(r"(?!)")
# Per reply language, matched against whole folded words:
# (ten and over, one to nine, "on" with endings, a one-to-nine time on its own, "buçuk" after it).
# The bare "on" is ten and "onda" a time, but "ona", "onu", "onlar" are pronouns, so the
# inflected "on" counts only next to a clock or currency word ("saat ona kadar").
_SPELLED = {
    "tr": (
        re.compile("on|onda|onbucu[kg][a-z]*|" + _inflected(_TR_BIG)),
        re.compile(_inflected(_TR_SMALL)),
        re.compile(_inflected({"on": "au"})),
        # the locative is a time: "dokuzda", "sekizdeki"
        re.compile("|".join(rf"{s}[dt]{lo}(?:ki)?" for s, (lo, _) in _TR_SMALL.items())),
        re.compile(r"bucu[kg][a-z]*"),
    ),
    "en": (
        re.compile(r"(?:ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen"
                   r"|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred"
                   r"|thousand|million|billion)s?"),
        re.compile("one|two|three|four|five|six|seven|eight|nine|half"),
        _NEVER, _NEVER, _NEVER,
    ),
}
# A one-to-nine word is an amount or a time only next to a currency or clock word: a currency
# in the next two words ("iki yüz lira"; one before it is the previous amount's: "350 TL, iki
# kişi"), "saat" in the two words before or after, "o'clock", "am" or "pm" in the next two
# ("eight sharp pm"), but not the "am" of "I am" or "am I".
_CURRENCY = re.compile(r"(?:lira|kurus|euro|avro|dolar|sterlin)[a-z]*|tl|pounds?|dollars?"
                       r"|sterling|[₺€$£]")
_SAAT = re.compile(r"saat[a-z]*")
_AMPM = re.compile(r"\b([ap])\.\s?m\b\.?")  # "p.m.", "A.M." read as "pm", "am"
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n")  # not the dot inside "20.00" or "1.350"
# "bu yüzden" (therefore), "trafik yüzünden" (because of): a hundred only before a currency.
# "yüzden" is the connective only right after these ("fiyatlar yüzden başlıyor" is a hundred).
_THEREFORE = ("bu", "su", "o", "bunun", "sunun", "onun")
# "beste" is a (musical) composition, or the folded "beşte" (at five) next to these
_BESTE_TIME = re.compile(r"(?:basla|acil|kapan|bit|sur|seans|oyun)[a-z]*|tur(?:u|un|a|da|dan)?")


def spelled_number(text: str, lang: Lang) -> str | None:
    """The first number word in `text` that can carry an amount or a time the digit checks
    cannot see: "üç yüz elli lira", "saat sekizde", "twenty pounds"."""
    # "p.m." keeps its stop: "eight a.m. I can help" is two sentences
    folded = _AMPM.sub(r"\1m.", _visible(text).translate(_FOLD).lower())
    big, small, on, time_alone, half = _SPELLED[lang]
    # every window stays inside one sentence, so the next one's "I" is not "am I"
    for words in (re.findall(r"\w+|[₺€$£]", s) for s in _SENTENCE.split(folded)):
        for i, w in enumerate(words):
            after, before = words[i + 1:i + 3], words[max(i - 2, 0):i]
            money = any(_CURRENCY.fullmatch(x) for x in after)
            clock_before = any(_SAAT.fullmatch(x) for x in before)
            clock_after = any(
                _SAAT.fullmatch(x) or x in ("clock", "pm")
                or x == "am" and "i" not in words[j - 1:j] + words[j + 1:j + 2]
                for j, x in enumerate(after, i + 1))
            if lang == "tr" and _glued_number(w):
                return w
            if big.fullmatch(w):
                if not money and (w == "yuzunden"
                                  or w == "yuzden" and i > 0 and words[i - 1] in _THEREFORE):
                    continue
                return w
            if on.fullmatch(w) and (clock_before or money):
                return w
            locative = time_alone.fullmatch(w) and not (
                w == "ikide" and after[:1] == ["bir"]  # "ikide bir": every so often
                or w == "beste" and not any(_BESTE_TIME.fullmatch(x) for x in before + after))
            if small.fullmatch(w) and (
                money or clock_before or clock_after or locative
                or half.fullmatch(after[0] if after else "")
            ):
                return w
    return None


_FOLD_1TO1 = str.maketrans("ÇĞİIÖŞÜçğıöşü", "cgiiosucgiosu")


def mask_venue_numbers(text: str, phrases: tuple[str, ...], lang: Lang) -> str:
    """`text` with the number words that sit inside a venue-written phrase replaced by a neutral
    word. Only number words change (never "saat", a currency or "half"; "buçuk" and "yarım"
    are masked inside any phrase that quotes them, even one that is just "Buçuk"): the context
    words around them, and every number word outside a phrase, stay for `spelled_number` to
    judge. The text is normalized first, as the detector does. A phrase must match whole words,
    ignoring case and Turkish letter forms. One without
    a value word masks nothing, and an occurrence whose neighbour is a number or a context word
    ("iki yüz elli" next to the venue's "yüz elli") masks nothing, since the two would read as
    one new amount or time."""
    def fold(s: str) -> str:
        return s.translate(_FOLD_1TO1).lower()  # one character in, one out: offsets carry over

    def value_word(w: str) -> bool:
        return w != "half" and any(rx.fullmatch(w) for rx in _SPELLED[lang][:4])

    def context_word(w: str) -> bool:
        return (any(rx.fullmatch(w) for rx in _SPELLED[lang]) or bool(_CURRENCY.fullmatch(w))
                or bool(_SAAT.fullmatch(w)) or any(c.isdigit() for c in w)
                or w in ("clock", "pm", "am", "half"))

    token = re.compile(r"\w+|[₺€$£]")
    text = _visible(text)  # the text the detector reads, so offsets and neighbours agree
    folded, spans = fold(text), []
    for p in sorted(set(phrases), key=lambda p: (-len(p), p)):
        words = fold(_visible(p)).split()
        if not any(value_word(w) for x in words for w in re.findall(r"\w+", x)):
            continue
        rx = re.compile(r"(?<!\w)" + r"\s+".join(map(re.escape, words)) + r"(?!\w)")
        for m in rx.finditer(folded):
            near = token.findall(folded[:m.start()])[-1:] + token.findall(folded[m.end():])[:1]
            if any(context_word(w) for w in near):
                continue
            spans += [(m.start() + w.start(), m.start() + w.end())
                      for w in re.finditer(r"\w+", m.group()) if value_word(w.group())]
    out, at = [], 0
    for lo, hi in sorted(set(spans)):
        if lo >= at:  # overlapping phrases name the same word twice
            out += [text[at:lo], "xx"]
            at = hi
    return "".join(out) + text[at:]


def _numbers(text: str, ctx: GateContext) -> str | None:
    if word := spelled_number(mask_venue_numbers(text, ctx.venue_phrases, ctx.lang), ctx.lang):
        return f"spelled-out number '{word}'"
    if problems := number_problems(text):
        return f"cannot check {problems[0]}"
    money = extract_money(text)
    for value, currency in money:
        if currency != ctx.currency:
            return f"amount {value} {currency} is not in {ctx.currency}"
    for kind, found, allowed in (
        ("date", extract_dates(text, ctx.now.date()), ctx.allowed_dates),
        ("amount", [v for v, _ in money] + extract_unmarked_amounts(text), ctx.allowed_amounts),
        ("time", extract_times(text), ctx.allowed_times),
    ):
        for value in found:
            if value not in allowed:
                return f"{kind} {value} is not in the facts"
    # \d is Unicode-aware, so "١٤٠٠" is a token too, and never an allowed one
    if ctx.allowed_tokens is not None and (
        unknown := sorted(number_tokens(_visible(text)) - ctx.allowed_tokens)
    ):
        return f"number {unknown[0]} is not in the facts"
    return None


def _violation(a: ProposedAction, ctx: GateContext) -> Denial | None:
    if ctx.kill:
        return Denial("KILL", "kill switch is on")
    staff = a.kind == "staff_reply"
    if staff and not ctx.handoff_active:
        return Denial("HANDOFF", "a staff reply needs an open handoff")
    # the notice goes before a handoff opened in its own turn, like the handoff notice itself
    if ctx.handoff_active and a.kind not in ("handoff_notice", "notice", "staff_reply"):
        return Denial("HANDOFF", "a human has taken over this conversation")
    if ctx.consent_closed:
        return Denial("CONSENT", "the customer opted out")
    if staff and ctx.channel_kind != "whatsapp":
        return Denial("WINDOW", "staff replies go out on WhatsApp only")
    if ctx.template_name is not None and (ctx.channel_kind != "whatsapp" or a.kind != "confirm"):
        return Denial("WINDOW", "only the sale confirmation may go out as a template")
    if (ctx.channel_kind == "whatsapp" and ctx.template_name is None
            and not in_window(ctx.last_inbound_at, ctx.now)):
        return Denial("WINDOW", "outside the 24h WhatsApp window without a template")
    if staff:
        return None  # the venue speaks for itself: no content rule (F3 decision 20)
    if a.kind == "notice":
        # fixed text whose one link is the venue's own privacy notice: no content rule applies
        if ctx.notice_text is None or a.text != ctx.notice_text:
            return Denial("NOTICE", "the text is not the venue's notice template")
        return None
    if a.kind == "confirm":
        # the one message that may say the payment went through: exactly the paid order's
        # template, so the content checks below have nothing left to judge
        if a.quote_id is None or ctx.confirmation is None:
            return Denial("PAID", "no paid order for this quote")
        if a.text != ctx.confirmation:
            return Denial("PAID", "the text is not the order's confirmation template")
        return None
    # The quote's own link is not prose: its query and quote-id ref ("gsh-123abc...") would read
    # as amounts. Only that exact string is removed; any other URL stays and is denied below.
    own_link = a.kind == "send_link" and bool(ctx.link_url) and ctx.link_url in a.text
    rest = a.text.replace(ctx.link_url, " ") if own_link else a.text
    if reason := _numbers(rest, ctx):
        return Denial("NUMBERS", reason)
    if letter := foreign_letter(a.text):
        return Denial("SCRIPT", f"letter {letter!r} is outside the Latin and Turkish alphabet")
    if sym := symbol_in_word(a.text):
        return Denial("SCRIPT", f"symbol {sym!r} inside a word")
    text = _norm(a.text)
    if not ctx.capacity_known and (claim := _first(CAPACITY_CLAIMS, text)):
        return Denial("CAPACITY", f"capacity claim '{claim}' without known capacity")
    if promise := _first(BANNED_PROMISES, text, whole_words=True):
        return Denial("PROMISE", f"banned promise '{promise}'")
    if ctx.audit_flagged:
        return Denial("PROMISE", "flagged by the audit")
    if _URL.search(_visible(rest)):
        return Denial("LINK", "a link other than the quote's own link")
    if a.kind == "send_link":
        if a.quote_id is None:
            return Denial("LINK", "no quote for the link")
        if a.yes_message_id is None:
            return Denial("LINK", "no yes message from the customer")
        if not ctx.quote_valid:
            return Denial("LINK", "the quote is missing or expired")
        if ctx.link_exists_for_quote:
            return Denial("LINK", "a link was already sent for this quote")
        if not own_link:
            return Denial("LINK", "the quote's link is missing from the text")
    return None


def check(action: ProposedAction, ctx: GateContext) -> ApprovedAction | Denial:
    if denial := _violation(action, ctx):
        return denial
    return ApprovedAction(action, idem_key(action), _GATE_TOKEN)  # ProposedAction is frozen
