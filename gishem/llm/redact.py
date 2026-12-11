"""Strip customer PII before any text reaches an LLM."""
import re

from gishem.llm.names import AMBIGUOUS_NAMES, GIVEN_NAMES, SURNAMES, fold_name

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# shortcut: only names after a self-introduction ("my name is alice smith", "adım Ayşe") are
# caught; a name typed without one still passes. A later name part that is a stop word ("Ali
# Can") or starts with a date stem ("Ayşe Martı", "John Mayer") stays unmasked, and so does a
# month after a bare lower-case "adım" ("adım Ekim, iki bilet"). Upgrade to an NER model when a
# pilot venue's customers routinely type their names.
# Function, number and booking words never start or continue a name ("my name is on the list").
# Only the whole word stops: "Da'Quan" is a name.
_FUNC = (
    "bir|iki|üç|dört|beş|altı|yedi|sekiz|dokuz|on|one|two|three|four|five|six|seven|eight|nine"
    "|ten|için|ve|ile|ama|de|da|ne|şu|daha|yanlış|yazılı|bilet|biletler|yetişkin|çocuk|öğrenci"
    "|kişi|kişilik|yarın|bugün|saat|lütfen|merhaba|and|or|but|for|with|ticket|tickets|adult"
    "|adults|child|children|student|students|people|person|tomorrow|today|tonight|please|hi"
    "|hello|in|at|on|the|a|an|not|is|are|am|was|i|we|you|it|could|would|do|does|here"
    "|there|great|wrong|spelled|speaking|eleven|twelve|twenty|senior|seniors|infant|infants"
    "|baby|babies|bebek|öbür|ertesi|gelecek|haftaya|sonraki|öğleden"
)
# "can" is a Turkish first name ("My name is Can"), so it stops only a later word ("I can").
_LATER = f"{_FUNC}|can"
# Date stems end a name as a prefix, so a Turkish case suffix does too ("Cumartesiye",
# "yarına", "Aralık'ta"). After an explicit introduction they may start one ("May Smith").
_DATE = (
    "pazartesi|salı|çarşamba|perşembe|cuma|cumartesi|pazar|ocak|şubat|mart|nisan|mayıs|haziran"
    "|temmuz|ağustos|eylül|ekim|kasım|aralık|yarın|bugün|hafta|akşam|sabah|monday|tuesday"
    "|wednesday|thursday|friday|saturday|sunday|january|february|march|april|may|june|july"
    "|august|september|october|november|december"
)
_LETTERS = r"[^\W\d_]"


def _word(func: str, dates: bool) -> str:
    stop = rf"(?i:{func})(?!{_LETTERS}|['’-])" + (rf"|(?i:{_DATE})" if dates else "")
    return rf"(?!{stop})(?:{_LETTERS})+(?:['’-]{_LETTERS}+)*"


def _name(first: str) -> str:
    return rf"{first}(?:[ \t]+{_word(_LATER, True)}){{0,2}}"


_INTRO = re.compile(
    rf"(?P<intro>(?i:(?<!\w)(?:my name is|my name's|i am called|i'm called|benim adım"
    rf"|adım soyadım|ismim)[ \t]+)){_name(_word(_FUNC, False))}"
    # a bare "adım" is also "step": never after "bu/bir/ilk/her/son/şu/adım" ("adım adım")
    rf"|(?P<bare>(?i:(?<!\w)(?<!bu )(?<!bir )(?<!ilk )(?<!her )(?<!son )(?<!şu )(?<!adım )"
    rf"adım[ \t]+))"
    rf"{_name(_word(f'adım|{_FUNC}', True))}"
    rf"|(?P<this>(?i:(?<!\w)this is[ \t]+)){_name(_word(_FUNC, False))}"
    rf"(?=[ \t]+(?i:speaking)(?!\w))"
)


def _mask_name(m: re.Match) -> str:
    return (m["intro"] or m["bare"] or m["this"]) + "[AD]"

# Titles. A word after "Sayın"/"Mr" or before "Bey"/"Hanım" is a name, whatever it is (even an
# ordinary word like "Ekim" or "deniz"); the title stays, and up to two more capitalised words
# (the surname) join the name. Titles match in any case; "Bay"/"Bayan" need a capital.
_W = rf"{_LETTERS}+(?:-{_LETTERS}+)*"
# another title ends the name, so "Mr Mason and Mrs Leo" is two names
_TITLE_WORD = r"(?i:sayın|dr|mr|mrs|ms|miss|bay|bayan|bey|hanım|hn|hnm)(?!\w)"
_TITLE_BEFORE = re.compile(
    rf"(?<!\w)(?P<t>(?:(?i:sayın|dr|mr|mrs|ms)|(?-i:Bay|Bayan|Miss|MISS))\.?[ 	]+)"
    rf"(?P<n>{_W}(?:[ 	]+(?!{_TITLE_WORD}){_W}){{0,2}})(?!\w)"
)
# Lower-case "miss" is usually the verb, so it is a title only before a capitalised known
# surname ("miss Qureshi"; "I miss Paris", "miss June bookings" stay). A given name after it is
# masked anyway by _mask_given.
_MISS = re.compile(rf"(?<!\w)(?P<t>miss\.?[ 	]+)(?P<n>{_W})(?!\w)")


def _miss(m: re.Match) -> str:
    n = m["n"]
    return m["t"] + "[AD]" if n[0].isupper() and fold_name(n) in SURNAMES else m.group()


_TITLE_AFTER = re.compile(
    rf"(?<![\w\[])(?P<n>{_W}(?:[ 	]+{_W}){{0,2}})(?P<t>[ 	]+(?i:bey|hanım|hn|hnm)(?![^\W\d_]))"
)
_TITLES = {"bey", "hanim", "hn", "hnm", "bay", "bayan", "dr", "mr", "mrs", "ms", "miss", "sayin"}
_WORD = re.compile(r"(?<!\w)[^\W\d_]+(?!\w)")
# Booking and venue vocabulary: a capitalised "Müze" or "Tam" after a name is not a surname.
# Whole-word entries are short or could start a real surname; stems also catch "Müzesi'ne".
_VENUE_WORD = frozenset(
    "tam tamam evet hayir kapali acik kac gelir nerede nasil var yok tur vip".split()  # noqa: SIM905
)
_VENUE_STEM = (  # noqa: SIM905
    "muze kule rezervasyon tesekkur sergi akvaryum indirim fiyat ucret giris seans gosteri"
    " konser program sahne galeri rehber grup bilet gise ogrenci aksam acil iptal tiyatro"
    " salon kafe cafe sinema opera festival kulup club studyo studio center centre theatre"
    " theater museum"
).split()
# Listed surnames that are also everyday Turkish words; lower-case after a name they are the
# word ("Ahmet kim?", "ali bilir"), so only a capitalised one is a surname.
_SURNAME_WORD = frozenset(
    "kim bilir inan dursun guler korkmaz sonmez caglar yuksel vural okumus kacar sezer".split()  # noqa: SIM905
)
_HARD = re.compile(rf"(?i:{_FUNC})$")
_DATE_RX = re.compile(rf"(?i:{_DATE})")
_JOIN = re.compile(r"[ 	]+$")


# A venue stem only counts with a Turkish inflection ("Müzesi", "Müzeye", "Biletler"), so a
# surname that merely starts with one ("Girişgin", "Kulaksız") stays a name. Case endings take
# the n buffer after a possessive ("Müzesine", "Biletini") and include the instrumental
# ("Müzesiyle", "Biletle").
_PLURAL = r"(?:l[ae]r)"
_POSS = r"(?:s[iu]|[iu]m[iu]z|[iu]n[iu]z|[iu]m|[iu]n|[iu])"
_CASE = r"(?:[yn]?[ae]|[yn]?[iu]|n?[iu]n|n?[dt][ae]n?|y?l[ae])"
_STEM_RX = re.compile(rf"(?:{'|'.join(_VENUE_STEM)}){_PLURAL}?{_POSS}?{_CASE}?$")


def _stop(w: str) -> bool:
    f = fold_name(w)
    return bool(_HARD.match(w) or _DATE_RX.match(w) or f in _VENUE_WORD or _STEM_RX.match(f))


def _cap(w: str) -> bool:
    return w[0].isupper()


def _titled_before(m: re.Match) -> str:
    parts = re.split(r"([ 	]+)", m["n"])
    if _HARD.match(parts[0]):
        return m.group()
    k = 1
    while k < 3 and 2 * k < len(parts) and _cap(parts[2 * k]) and not _stop(parts[2 * k]):
        k += 1
    return m["t"] + "[AD]" + "".join(parts[2 * k - 1:])


def _titled_after(m: re.Match) -> str:
    parts = re.split(r"([ 	]+)", m["n"])
    last = parts[-1]
    if _HARD.match(last) or not (_cap(last) or fold_name(last) in GIVEN_NAMES):
        return m.group()
    k = len(parts) - 1
    while k >= 2 and _cap(parts[k - 2]) and not _stop(parts[k - 2]):
        k -= 2
    return "".join(parts[:k]) + "[AD]" + m["t"]


_NOT_ALONE = {"ben", "mine"}  # pronouns: "Ben Smith" is not enough


def _mask_given(text: str) -> str:
    """Mask a run of given names and the one capitalised word after it as a surname."""
    words = list(_WORD.finditer(text))
    out, last, i = [], 0, 0

    def adjacent(k: int) -> bool:
        return k < len(words) and bool(_JOIN.fullmatch(text[words[k - 1].end():words[k].start()]))

    def ok(k: int) -> bool:
        return k < len(words) and text[words[k].start() - 1:][:1] != "["

    def fold(k: int) -> str:
        return fold_name(words[k].group())

    def surname(k: int) -> bool:
        w, f = words[k].group(), fold(k)
        if not ok(k) or len(w) < 2 or f in _TITLES:
            return False
        if not w[0].isupper():
            return f in SURNAMES and f not in _SURNAME_WORD  # "ahmet yilmaz"
        # shortcut: a surname spelled like a venue word ("John Sinema") stays, because "Elif
        # Rezervasyon" must; a venue-supplied staff/customer name list would settle it
        return not _stop(w)

    while i < len(words):
        if not ok(i):
            i += 1
            continue
        if fold(i) in GIVEN_NAMES - AMBIGUOUS_NAMES:
            j = i
            # a capitalised ambiguous name ("Ali Kerem") continues the run
            while adjacent(j + 1) and ok(j + 1) and (
                fold(j + 1) in GIVEN_NAMES - AMBIGUOUS_NAMES
                or (
                    fold(j + 1) in GIVEN_NAMES and words[j + 1].group()[0].isupper()
                    and not _stop(words[j + 1].group())
                )
            ):
                j += 1
        elif (
            fold(i) in AMBIGUOUS_NAMES and fold(i) not in _NOT_ALONE and words[i].group()[0].isupper()
            and adjacent(i + 1) and ok(i + 1) and fold(i + 1) in SURNAMES
            and words[i + 1].group()[0].isupper()
        ):
            # "Chris Smith": only a known surname turns an ambiguous name into a name
            out += [text[last:words[i].start()], "[AD]"]
            last, i = words[i + 1].end(), i + 2
            continue
        else:
            i += 1
            continue
        if adjacent(j + 1) and surname(j + 1):
            j += 1
        out += [text[last:words[i].start()], "[AD]"]
        last, i = words[j].end(), j + 1
    return "".join(out) + text[last:]


# Up to two spaces (NBSP included), dots or dashes between digit groups.
_SEP = r"[\s.\-]{0,2}"
_PREFIX = rf"(?:(?:\+|00)90{_SEP}|0{_SEP})"
_TAIL = rf"\)?{_SEP}\d{{3}}{_SEP}\d{{2}}{_SEP}\d{{2}}(?!\d)"
# Mobiles (5xx) with or without a prefix; landlines (2xx-4xx, 850) only with one.
# Boundaries are digits only, so "tel05321234567" or "TC10000000146" are still caught.
_PHONE = re.compile(
    rf"(?<![\d+])(?:{_PREFIX}?\(?5\d\d{_TAIL}|{_PREFIX}\(?[2-48]\d\d{_TAIL})"
)
# International: "+" or "00", then 8-15 digits in total (E.164: country code 1-3 + national
# number 7-12) with up to 4 separator chars between digits ("-", " - ", "/", parentheses).
# "+" needs no left guard ("tel+44..."); "00" does, so refs like "A0012345678" stay.
# Run after _PHONE, so Turkish numbers keep their form.
_INTL = re.compile(
    r"(?:\+|(?<!\w)00)[\s.\-]?\d(?:[\s.\-/()]{0,4}\d){7,14}(?!\d)"
)
# A 1-2 digit group that follows the number and precedes a word is a count ("2 bilet").
_COUNT_TAIL = re.compile(r"[\s.\-/]+\d{1,2}$")
_WORD_NEXT = re.compile(r"\s+[^\W\d_]")


def _mask_intl(m: re.Match) -> str:
    num = m.group()
    tail = _COUNT_TAIL.search(num)
    if tail and _WORD_NEXT.match(m.string, m.end()) and sum(c.isdigit() for c in num) - len(
        tail.group().strip(" .-/")
    ) >= 8:
        return "[TELEFON]" + tail.group()
    return "[TELEFON]"


# Digit groups joined by separators: "4111 1111 1111 1111", "10000000146".
_RUN = re.compile(r"(?<!\d)\d+(?:[\s.\-]{1,2}\d+)*(?!\d)")
_GROUP = re.compile(r"\d+")


def _luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch) * (2 if i % 2 else 1)
        total += d - 9 if d > 9 else d
    return total % 10 == 0


def _tckn(digits: str) -> bool:
    d = [int(c) for c in digits]
    return (
        d[0] != 0
        and (sum(d[0:9:2]) * 7 - sum(d[1:8:2])) % 10 == d[9]
        and sum(d[:10]) % 10 == d[10]
    )


def _label(digits: str) -> str | None:
    if 13 <= len(digits) <= 19 and _luhn(digits):
        return "[KART]"
    if len(digits) == 11 and _tckn(digits):
        return "[TCKN]"
    return None


def _mask_run(run: str) -> str:
    # Leftmost-longest window of whole groups, so a count next to a card cannot hide it.
    # Cards and TCKNs are written in groups of 3+ digits; 1-2 digit groups (days, months,
    # hours, counts) end a window, so dates, times and lists never glue into a fake card.
    groups = list(_GROUP.finditer(run))
    out, last, i = [], 0, 0
    while i < len(groups):
        digits, hit = "", None
        for j in range(i, len(groups)):
            if len(groups[j].group()) < 3:
                break
            digits += groups[j].group()
            if len(digits) > 19:
                break
            if label := _label(digits):
                hit = (j, label)
        if hit:
            j, label = hit
            out += [run[last:groups[i].start()], label]
            last, i = groups[j].end(), j + 1
        else:
            i += 1
    return "".join(out) + run[last:]


def redact(text: str) -> str:
    text = _INTRO.sub(_mask_name, text)
    text = _EMAIL.sub("[EPOSTA]", text)
    text = _PHONE.sub("[TELEFON]", text)
    text = _INTL.sub(_mask_intl, text)
    text = _RUN.sub(lambda m: _mask_run(m.group()), text)
    text = _TITLE_BEFORE.sub(_titled_before, text)
    text = _MISS.sub(_miss, text)
    text = _TITLE_AFTER.sub(_titled_after, text)
    # last, so "ahmet@x.com" and "ayşe 0532…" are masked as e-mail and phone first
    return _mask_given(text)
