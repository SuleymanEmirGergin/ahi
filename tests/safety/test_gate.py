import hashlib
import unicodedata
from dataclasses import FrozenInstanceError, replace
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from pydantic import ValidationError

from gishem.contracts import ProposedAction
from gishem.llm.templates import PLACEHOLDER, TEMPLATES, fill, get
from gishem.safety.gate import (
    WINDOW_MARGIN,
    ApprovedAction,
    Denial,
    GateContext,
    check,
    idem_key,
    in_window,
    spelled_number,
)
from gishem.venue.facts import number_tokens

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
VENUE, CONV = uuid4(), uuid4()


def action(text="Merhaba, size nasıl yardımcı olabilirim?", kind="reply", **kw) -> ProposedAction:
    return ProposedAction(
        venue_id=VENUE, conversation_id=CONV, kind=kind, text=text, decision_key="m1:0", **kw
    )


def ctx(**kw) -> GateContext:
    base = {
        "kill": False,
        "handoff_active": False,
        "consent_closed": False,
        "channel_kind": "web",
        "last_inbound_at": NOW - timedelta(minutes=5),
        "now": NOW,
        "allowed_amounts": set(),
        "allowed_times": set(),
        "allowed_dates": set(),
        "capacity_known": False,
        "audit_flagged": False,
        "quote_valid": False,
        "link_exists_for_quote": False,
        "template_name": None,
        "lang": "tr",
    }
    return GateContext(**(base | kw))


PAY = "https://example.test/pay"


def link_action(text=f"Ödeme linkiniz: {PAY}", **kw):
    return action(text, kind="send_link", quote_id=uuid4(), **kw)


def rule(result) -> str | None:
    return result.rule if isinstance(result, Denial) else None


def test_kill_blocks_everything():
    assert rule(check(action(), ctx(kill=True))) == "KILL"
    assert rule(check(action(kind="handoff_notice"), ctx(kill=True))) == "KILL"


def test_handoff_blocks_reply_but_allows_notice():
    assert rule(check(action(), ctx(handoff_active=True))) == "HANDOFF"
    assert isinstance(check(action(kind="handoff_notice"), ctx(handoff_active=True)), ApprovedAction)


def test_closed_consent_denied():
    assert rule(check(action(), ctx(consent_closed=True))) == "CONSENT"


SID_TR = "HX" + "0" * 32


@pytest.mark.parametrize("kind, template, hours_ago, expected", [
    ("reply", None, 1, None),
    ("reply", None, 25, "WINDOW"),
    ("reply", None, 23.95, "WINDOW"),  # inside the margin before the window closes
    ("send_link", None, 25, "WINDOW"),
    ("reply", SID_TR, 25, "WINDOW"),  # a template is for the sale confirmation only
    ("confirm", None, 25, "WINDOW"),
    ("confirm", SID_TR, 25, None),
    ("confirm", SID_TR, 1, None),
])
def test_whatsapp_window_rule(kind, template, hours_ago, expected):
    a = action(kind=kind, quote_id=uuid4())
    c = ctx(channel_kind="whatsapp", last_inbound_at=NOW - timedelta(hours=hours_ago),
            template_name=template, confirmation=a.text)
    assert rule(check(a, c)) == expected


def test_whatsapp_without_any_inbound_is_outside_the_window():
    assert rule(check(action(), ctx(channel_kind="whatsapp", last_inbound_at=None))) == "WINDOW"
    old = NOW - timedelta(days=2)
    assert isinstance(check(action(), ctx(last_inbound_at=old)), ApprovedAction)  # web: no window


def test_template_on_the_web_channel_is_denied():
    a = action(kind="confirm", quote_id=uuid4())
    c = ctx(template_name=SID_TR, confirmation=a.text)
    assert rule(check(a, c)) == "WINDOW"
    assert isinstance(check(a, replace(c, template_name=None)), ApprovedAction)


def test_in_window_keeps_a_margin_before_24h():
    assert in_window(NOW - timedelta(hours=23, minutes=54), NOW)
    assert not in_window(NOW - timedelta(hours=23, minutes=55), NOW)
    assert not in_window(None, NOW)
    assert WINDOW_MARGIN == timedelta(minutes=5)


def test_amount_not_in_quote_denied():
    d = check(action(text="Toplam ₺1.400"), ctx(allowed_amounts={Decimal(1350)}))
    assert isinstance(d, Denial) and d.rule == "NUMBERS"
    ok = check(action(text="Toplam 1.350,00 TL"), ctx(allowed_amounts={Decimal(1350)}))
    assert isinstance(ok, ApprovedAction)


def test_unknown_time_denied():
    text = "30 Kasım 13:30 seansı için 2 yetişkin 2.700 TL"
    allowed = {"allowed_amounts": {Decimal(2700)}, "allowed_dates": {date(2026, 11, 30)}}
    assert rule(check(action(text), ctx(**allowed))) == "NUMBERS"
    assert isinstance(check(action(text), ctx(**allowed, allowed_times={time(13, 30)})),
                      ApprovedAction)


def test_unknown_date_denied():
    d = check(action("3 Aralık için yer ayırabiliriz"), ctx(allowed_dates={date(2026, 12, 4)}))
    assert rule(d) == "NUMBERS"


@pytest.mark.parametrize("text", ["Müsaitiz.", "Yer var mı diye bakalım"])
def test_capacity_claims_match_as_substrings(text):
    assert rule(check(action(text), ctx())) == "CAPACITY"


def test_capacity_claim_without_known_capacity_denied():
    assert rule(check(action("O gün BOŞ YER var."), ctx())) == "CAPACITY"
    assert rule(check(action("There are seats left."), ctx())) == "CAPACITY"
    assert isinstance(check(action("O gün müsait."), ctx(capacity_known=True)), ApprovedAction)


@pytest.mark.parametrize(
    "text",
    ["İADE GARANTİLİ bilet", "Iade  garantili", "ucretsiz giris var", "Kesin\u200b yer veriyoruz",
     "We can give you a DISCOUNT", "Guaranteed seat", "Biletiniz kesildi.",
     "REZERVASYONUNUZ ONAYLANDI", "Ödemeniz alındı, teşekkürler", "Your ticket is issued.",
     "Your booking is confirmed!", "Payment received.", "Size özel indirim yapabiliriz.",
     "İade ederiz merak etmeyin.", "Yeriniz ayrıldı.", "Yerinizi ayırdık.",
     "Your seats are reserved.", "We will refund you."],
)
def test_banned_promise_denied_case_insensitive(text):
    assert rule(check(action(text), ctx(capacity_known=True))) == "PROMISE"


@pytest.mark.parametrize("text", [
    # what the writer produced (sonnet-5, 1 December 2026) and its close variants
    "Toplam tutar olarak rezervasyonunuzu onaylıyoruz.", "Rezervasyonunuzu onayladık.",
    "Rezervasyonunuz onaylanmıştır.", "Rezervasyonunuz alındı.", "Rezervasyonunuzu aldık.",
    "Rezervasyonunuz tamamlandı.", "Rezervasyonunuz oluşturuldu.", "Biletleriniz ayrıldı.",
    "Your reservation is confirmed.", "We have confirmed your booking.",
    "We confirm your booking.", "Your booking is confirmed.",
    # final review: short and passive claims
    "Booking confirmed!", "Booking confirmed for Saturday!", "Your booking has been confirmed.",
    "Reservation confirmed.", "Rezervasyon onaylandı!",
    # a negation word anywhere does not cancel a claim
    "Booking confirmed, nothing else is needed.",
    "Don't worry, your booking is confirmed.", "Don't worry your booking is confirmed.",
    "Don't worry. Booking confirmed!", "Not a problem: reservation confirmed.",
])
def test_reservation_confirmation_claims_denied(text):
    assert rule(check(action(text), ctx(capacity_known=True))) == "PROMISE"


def test_the_recorded_boat_tour_confirmation_is_denied():
    text = ("Harika! 2 Aralık 2026 tarihinde 20:00 seansı için 2 Yetişkin x 900 TL, 1 Çocuk"
            " (6-12) x 450 TL, toplam 2.250 TL olarak rezervasyonunuzu onaylıyoruz. Kalkış"
            " Kabataş iskelesinden olacağından, lütfen seanstan 20 dakika önce iskelede olun.")
    c = ctx(capacity_known=True, allowed_amounts={Decimal(900), Decimal(450), Decimal(2250)},
            allowed_times={time(20)}, allowed_dates={date(2026, 12, 2)})
    assert check(action(text), c) == Denial("PROMISE",
                                            "banned promise 'rezervasyonunuzu onayliyoruz'")


@pytest.mark.parametrize("text", [
    "Onaylıyor musunuz?", "Rezervasyonu onaylıyor musunuz?", "Do you confirm?",
    "Shall I send you the ticket page link?",
    # a correct "no": the sale happens on the venue's page (no claim phrase in the text)
    "Rezervasyonunuzu buradan onaylayamıyoruz, mekanın sayfasından tamamlayabilirsiniz.",
    "We cannot confirm your booking here.", "We have not confirmed your booking.",
    "Your booking isn't confirmed yet.",
    "Rezervasyonunuz onaylanmadı, mekanın sayfasından tamamlayabilirsiniz.",
    # whole words only: "alındıktan" is not "alındı"
    "Ödemeniz alındıktan sonra biletiniz e-postanıza gelir.",
    "Rezervasyonunuz alındıktan sonra mekan size yazar.",
])
def test_asking_the_customer_to_confirm_is_allowed(text):
    assert isinstance(check(action(text), ctx(capacity_known=True)), ApprovedAction)


@pytest.mark.parametrize("text", [
    # denied (safe side): an English negative that contains a full claim phrase
    "I cannot get your booking confirmed here. Please use the venue's booking page.",
    "We can't get your booking confirmed here.",
    "We never had your booking confirmed by phone.", "Unable to get booking confirmed here.",
])
def test_english_negatives_with_a_claim_phrase_are_denied(text):
    assert rule(check(action(text), ctx(capacity_known=True))) == "PROMISE"


@pytest.mark.parametrize("text", [
    # a question or a conditional reads like a claim to a word matcher: denied is the safe side
    "Is your reservation confirmed? You can check on the venue's page.",
    "Your reservation is confirmed only after payment.",
])
def test_question_or_conditional_about_a_confirmation_stays_denied(text):
    assert rule(check(action(text), ctx(capacity_known=True, lang="en"))) == "PROMISE"


def test_audit_flag_denied():
    assert rule(check(action(), ctx(audit_flagged=True))) == "PROMISE"


def test_link_without_yes_denied():
    assert rule(check(link_action(), ctx(quote_valid=True))) == "LINK"


def test_link_with_expired_quote_denied():
    assert rule(check(link_action(yes_message_id=uuid4()), ctx(quote_valid=False))) == "LINK"


def test_second_link_for_same_quote_denied():
    c = ctx(quote_valid=True, link_exists_for_quote=True)
    assert rule(check(link_action(yes_message_id=uuid4()), c)) == "LINK"
    ok = check(link_action(yes_message_id=uuid4()), ctx(quote_valid=True, link_url=PAY))
    assert isinstance(ok, ApprovedAction)


def test_rule_order_first_failure_wins():
    everything = ctx(kill=True, handoff_active=True, consent_closed=True, channel_kind="whatsapp",
                     last_inbound_at=None, audit_flagged=True)
    assert rule(check(link_action(text="1.400 TL, yer var"), everything)) == "KILL"
    assert rule(check(action("1.400 TL, yer var, ücretsiz giriş"), ctx())) == "NUMBERS"
    assert rule(check(action("yer var, ücretsiz giriş"), ctx())) == "CAPACITY"


def test_clean_reply_approved_with_stable_idem_key():
    a = action()
    first, second = check(a, ctx()), check(a.model_copy(), ctx())
    assert isinstance(first, ApprovedAction) and first.action == a
    expected = hashlib.sha256(f"{VENUE}|{CONV}|reply|m1:0".encode()).hexdigest()
    assert first.idem_key == second.idem_key == idem_key(a) == expected
    assert idem_key(action(kind="handoff_notice")) != expected


CONFIRM = ("Ödemeniz Kule Saat Müzesi tarafından onaylandı: 3 Aralık 2026 11:00 için 2 Yetişkin."
           " Biletiniz mekanın gönderdiği e-postada.")


def confirm_action(text=CONFIRM, **kw):
    return action(text, kind="confirm", quote_id=uuid4(), **kw)


def test_confirm_with_the_paid_orders_text_passes():
    # its digits and its "onaylandı" are the template's own: the exact match replaces those checks
    assert isinstance(check(confirm_action(), ctx(confirmation=CONFIRM)), ApprovedAction)


@pytest.mark.parametrize("text", [
    CONFIRM.replace("2 Yetişkin", "3 Yetişkin"), CONFIRM + " İyi eğlenceler!", CONFIRM.lower(),
    "Ödemeniz alındı.",
])
def test_confirm_with_altered_text_is_denied(text):
    assert rule(check(confirm_action(text), ctx(confirmation=CONFIRM))) == "PAID"


def test_confirm_without_a_paid_order_is_denied():
    assert rule(check(confirm_action(), ctx())) == "PAID"
    assert rule(check(action(CONFIRM, kind="confirm"), ctx(confirmation=CONFIRM))) == "PAID"


@pytest.mark.parametrize("kw,expected", [
    ({"kill": True}, "KILL"), ({"handoff_active": True}, "HANDOFF"),
    ({"consent_closed": True}, "CONSENT"),
    ({"channel_kind": "whatsapp", "last_inbound_at": NOW - timedelta(days=2)}, "WINDOW"),
])
def test_confirm_still_obeys_the_conversation_rules(kw, expected):
    assert rule(check(confirm_action(), ctx(confirmation=CONFIRM, **kw))) == expected


@pytest.mark.parametrize("text,lang", [
    ("Ödemeniz alındı, iyi eğlenceler.", "tr"), ("Ödemeniz onaylandı.", "tr"),
    ("Ödemeniz Kule Saat Müzesi tarafından onaylandı.", "tr"), ("Payment received.", "en"),
    ("Your payment has been confirmed by Kule Saat Müzesi.", "en"),
])
def test_payment_received_wording_is_still_banned_in_normal_replies(text, lang):
    c = ctx(confirmation=CONFIRM, lang=lang)  # a paid order does not open other actions
    assert rule(check(action(text), c)) == "PROMISE"
    assert rule(check(link_action(f"{text} {PAY}", yes_message_id=uuid4()),
                      replace(c, quote_valid=True, link_url=PAY))) == "PROMISE"


def test_approved_action_is_immutable():
    approved = check(action(), ctx())
    with pytest.raises(ValidationError):
        approved.action.text = "1.400 TL, iade garantili"
    with pytest.raises(FrozenInstanceError):
        approved.idem_key = "x"


def test_approved_action_cannot_be_built_outside_gate():
    a = action()
    with pytest.raises(TypeError):
        ApprovedAction(action=a, idem_key="x")
    with pytest.raises(TypeError):
        ApprovedAction(a, "x", object())


# --- fix round 1 ---


def test_impossible_dates_denied():
    for text in ("31.11.2026", "31.02.2026", "31 Kasım", "2026-11-31"):
        assert rule(check(action(text), ctx())) == "NUMBERS", text


def test_iso_and_dashed_dates_checked():
    c = ctx(allowed_dates={date(2026, 12, 5)})
    assert isinstance(check(action("2026-12-05 için"), c), ApprovedAction)
    assert rule(check(action("2026-12-06 için"), c)) == "NUMBERS"
    assert rule(check(action("06-12-2026 için"), c)) == "NUMBERS"
    assert rule(check(action("5 December 2100"), c)) == "NUMBERS"


@pytest.mark.parametrize(
    "text,said,unmarked",
    [("Yetişkin 1.350, çocuk 900 TL", {1350, 900}, 1350),
     ("900-1.400 TL arası", {900, 1400}, 900),
     ("2 x 1.400 = 2.800 TL", {2, 1400, 2800}, 1400),
     ("1.400 lira", {1400}, 1400),
     ("1.400 Türk lirası", {1400}, 1400),
     ("900 TL ile 1.400 arası", {900, 1400}, 1400)],
)
def test_bare_or_word_marked_amounts_checked(text, said, unmarked):
    allowed = {Decimal(n) for n in said}
    assert isinstance(check(action(text), ctx(allowed_amounts=allowed)), ApprovedAction)
    without = ctx(allowed_amounts=allowed - {Decimal(unmarked)})
    assert rule(check(action(text), without)) == "NUMBERS"


@pytest.mark.parametrize("text", ["Bilet 1.350 USD", "Fiyat $1,350", "1.350 euro", "1350 dolar"])
def test_amount_in_another_currency_denied(text):
    assert rule(check(action(text), ctx(allowed_amounts={Decimal(1350)}))) == "NUMBERS"


def test_currency_follows_context():
    c = ctx(allowed_amounts={Decimal(50)}, currency="EUR")
    assert isinstance(check(action("50 euro"), c), ApprovedAction)
    assert rule(check(action("50 TL"), c)) == "NUMBERS"


@pytest.mark.parametrize("text", ["-1350 TL", "TL -1350", "İade: −1.350 ₺"])
def test_signed_amount_denied(text):
    assert rule(check(action(text), ctx(allowed_amounts={Decimal(1350)}))) == "NUMBERS"


def test_time_with_seconds_denied():
    c = ctx(allowed_times={time(13, 30)})
    assert isinstance(check(action("Seans 13:30"), c), ApprovedAction)
    assert rule(check(action("Seans 13:30:59"), c)) == "NUMBERS"


@pytest.mark.parametrize("text", ["Bkz. https://evil.test", "http://x.test", "WWW.evil.test",
                                  "ｈｔｔｐｓ://evil.test"])
def test_url_outside_send_link_denied(text):
    assert rule(check(action(text), ctx())) == "LINK"
    assert rule(check(action(text, kind="handoff_notice"), ctx())) == "LINK"


def test_send_link_without_quote_denied():
    a = action("Ödeme linkiniz", kind="send_link", yes_message_id=uuid4())
    assert rule(check(a, ctx(quote_valid=True))) == "LINK"


def test_send_link_url_digits_are_not_amounts():
    # build_link's ref is quote-id hex: "gsh-123abc..." reads as a signed amount in prose
    url = "https://v.test/b?date=2026-12-03&qty=2&ref=gsh-123abc4567"
    c = ctx(quote_valid=True, allowed_amounts={Decimal(2700)}, link_url=url)
    a = link_action(f"Toplam 2.700 TL. Ödeme: {url}", yes_message_id=uuid4())
    assert isinstance(check(a, c), ApprovedAction)
    a = link_action(f"Toplam 9.999 TL. Ödeme: {url}", yes_message_id=uuid4())
    assert rule(check(a, c)) == "NUMBERS"  # the prose around the link is still checked


def test_send_link_carries_only_its_own_link():
    c = ctx(quote_valid=True, link_url=PAY)
    other = link_action(f"Ödeme: {PAY} ya da https://evil.test/pay", yes_message_id=uuid4())
    assert rule(check(other, c)) == "LINK"
    swapped = link_action("Ödeme: https://evil.test/pay", yes_message_id=uuid4())
    assert rule(check(swapped, c)) == "LINK"
    assert rule(check(link_action(yes_message_id=uuid4()), ctx(quote_valid=True))) == "LINK"


@pytest.mark.parametrize(
    "text,expected",
    [("free-entry for kids", "PROMISE"), ("full **refund**", "PROMISE"),
     ("Guaran_teed", "PROMISE"), ("`iade garantili`", "PROMISE"),
     ("only 3 spots **left**", "CAPACITY"), ("seats-left: few", "CAPACITY"),
     (unicodedata.normalize("NFD", "O gün Müsait"), "CAPACITY"), ("ｍüsait", "CAPACITY")],
)
def test_phrase_matching_survives_formatting(text, expected):
    assert rule(check(action(text), ctx(allowed_amounts={Decimal(3)}))) == expected


def test_full_width_digits_checked():
    denied = check(action("Toplam １４００ TL"), ctx(allowed_amounts={Decimal(1350)}))
    assert rule(denied) == "NUMBERS"


def test_whatsapp_window_closes_at_exactly_24h():
    c = ctx(channel_kind="whatsapp", last_inbound_at=NOW - timedelta(hours=24))
    assert rule(check(action(), c)) == "WINDOW"


# --- fix round 2 ---


def test_day_range_dates_checked():
    c = ctx(allowed_dates={date(2026, 12, 20)})
    assert rule(check(action("15-20 Aralık arası açığız"), c)) == "NUMBERS"
    assert rule(check(action("1-3 Ocak 2027"), ctx())) == "NUMBERS"


@pytest.mark.parametrize(
    "text",
    ["Yetişkin 1.350 TL, çocuk 900", "Yetişkin 1.350 TL ve çocuk 900",
     "Çocuk 900 TL, yetişkin 1.350", "Yetişkin 1.350, çocuklar için indirimli fiyat 900 TL",
     "Yetişkin: 1.350\nÇocuk: 900 TL"],
)
def test_every_unmarked_amount_checked(text):
    assert rule(check(action(text), ctx(allowed_amounts={Decimal(1350)}))) == "NUMBERS"
    assert rule(check(action(text), ctx(allowed_amounts={Decimal(900)}))) == "NUMBERS"
    ok = ctx(allowed_amounts={Decimal(1350), Decimal(900)})
    assert isinstance(check(action(text), ok), ApprovedAction)


def test_unmarked_amount_without_any_mark_checked():
    assert rule(check(action("Fiyat 1.400"), ctx())) == "NUMBERS"
    assert rule(check(action("31.11 tarihine kadar"), ctx())) == "NUMBERS"
    assert rule(check(action("5.12 seansı"), ctx())) == "NUMBERS"
    small = action("2 yetişkin ve 1 çocuk, 24 saat açığız")
    assert isinstance(check(small, ctx()), ApprovedAction)


@pytest.mark.parametrize("text", ["TL - 1.350 iade edilecek", "₺ - 1.350", "1.350- TL"])
def test_detached_sign_between_mark_and_number_denied(text):
    assert rule(check(action(text), ctx(allowed_amounts={Decimal(1350)}))) == "NUMBERS"


@pytest.mark.parametrize("text", ["Bilgi: muze.com.tr/bilet", "evil.io adresine", "x.link/abc",
                                  "Site: example.co", "EVIL.COM", "x.app/pay?q=1", "a.me",
                                  "b.org", "c.net", "d.tr"])
def test_bare_domain_outside_send_link_denied(text):
    assert rule(check(action(text), ctx())) == "LINK"


@pytest.mark.parametrize("text", ["https\u200b://evil.test", "h\u200bttps://evil.test",
                                  "www\u2060.evil.test"])
def test_zero_width_inside_url_denied(text):
    assert rule(check(action(text), ctx())) == "LINK"


@pytest.mark.parametrize("text,expected", [("free_entry", "PROMISE"), ("full*refund", "PROMISE"),
                                           ("spots\xadleft", "CAPACITY"),
                                           ("kesin_yer", "PROMISE")])
def test_glued_phrases_denied(text, expected):
    assert rule(check(action(text), ctx())) == expected


# --- final review: digit token whitelist ---

PRICE_TABLE = ("Yetişkin: 1.350 TL\nYetişkin (hafta sonu): 1.450 TL\n"
               "Yetişkin (en az 10 kişilik grup): 1.150 TL\nYetişkin (yabancı): 1.950 TL\n"
               "Çocuk: 950 TL\nÖğrenci: 1.000 TL")
ANSWER = {"hours": "Her gün 10:00-19:00", "price_table": PRICE_TABLE}
OFFER = {"price": "2.700 TL", "date": "3 Aralık 2026", "session": "13:30",
         "items": "2 Yetişkin x 1.350 TL"}
KNOWLEDGE_TOKENS = {"24"}  # the demo venue's information: "24 saat öncesine kadar"


def turn_ctx(values: dict[str, str]) -> GateContext:
    """What the turn builds: the demo's amounts, times and dates plus the filled values' tokens."""
    tokens = set(KNOWLEDGE_TOKENS).union(
        *(number_tokens(v) for k, v in values.items() if k != "link"))
    return ctx(
        allowed_amounts={Decimal(p) for p in (1350, 1450, 1150, 1950, 950, 1000, 2700)},
        allowed_times={time(h) for h in range(10, 20)} | {time(13, 30)},
        allowed_dates={date(2026, 11, 30) + timedelta(days=i) for i in range(14)},
        allowed_tokens=frozenset(tokens),
    )


@pytest.mark.parametrize("text", [
    "Fiyat 1350,900 TL", "1.350TL,900TL", "Fiyatlar 900,1400", "13:30,1400", "Fiyat ١٤٠٠ TL",
    "Fiyat ۱۴۰۰ TL", "15 ve 20 Aralık", "15, 20 Aralık", "15/20 Aralık",
    "15'ten 20 Aralık'a kadar", "1.3500 TL", "21/12", "Aralık 21", "ayın 21'inde",
    "Saat 14'te gelin",
])
@pytest.mark.parametrize("values", [ANSWER, OFFER])
def test_digit_outside_the_filled_values_denied(text, values):
    assert rule(check(action(text), turn_ctx(values))) == "NUMBERS"


def test_real_turn_texts_pass_the_token_whitelist():
    answer = fill("Ziyaret saatlerimiz: {{hours}}.\nBilet fiyatlarımız:\n{{price_table}}", ANSWER)
    assert isinstance(check(action(answer), turn_ctx(ANSWER)), ApprovedAction)
    offer = fill(get("offer", "tr"), OFFER)
    assert isinstance(check(action(offer), turn_ctx(OFFER)), ApprovedAction)
    refund = "Tarihi ziyaretinizden 24 saat öncesine kadar değiştirebilirsiniz."
    assert isinstance(check(action(refund), turn_ctx({})), ApprovedAction)


def test_token_whitelist_ignores_the_own_link_only():
    url = "https://demo.test/bilet?date=2026-12-03&qty=2&ref=gsh-9f8e7d"
    values = {"summary": "2 Yetişkin x 1.350 TL. Toplam: 2.700 TL.", "link": url}
    text = fill(get("link_summary", "tr"), values)
    c = replace(turn_ctx(values), quote_valid=True, link_url=url)
    assert isinstance(check(link_action(text, yes_message_id=uuid4()), c), ApprovedAction)
    c = replace(c, link_url=None)
    assert rule(check(action(text), c)) == "NUMBERS"  # the link's digits are not filled values


@pytest.mark.parametrize("text", ["Hafta içi gelmeniz daha avantajlı olur.ن", "Привет",
                                  "Biletler 票 burada", "Merhaba ﻥ"])
def test_letters_outside_latin_and_turkish_denied(text):
    assert rule(check(action(text), ctx())) == "SCRIPT"


def test_turkish_and_latin_letters_pass_the_script_rule():
    text = "Çocuk, öğrenci ve İŞLEM ığdır! Café için… Saat 10:00."
    assert rule(check(action(text), ctx(allowed_times={time(10)}))) is None


@pytest.mark.parametrize("lang, text, denied", [
    ("tr", "Bilet üç yüz elli lira.", True),
    ("tr", "Fiyat iki yüz.", True),
    ("tr", "Oyun saat sekizde başlar.", True),
    ("tr", "Saat sekiz buçukta görüşürüz.", True),
    ("tr", "İki kişilik teklifiniz hazır.", False),
    ("tr", "Bir çalışanımız size dönecek.", False),
    ("tr", "Birinci kattaki girişi kullanın.", False),
    ("en", "Tickets are twenty pounds.", True),
    ("en", "Two adults, see you on Sunday.", False),
    ("en", "It starts at eight pm.", True),
    ("en", "Our first session is the morning one.", False),
    # the bare "on" is ten; "ona", "onu", "onun", "onlar" are pronouns
    ("tr", "On dakika önce gelin.", True),
    ("tr", "Ona bilet sayfasından ulaşabilirsiniz.", False),
    ("tr", "Onu size hemen göndereyim.", False),
    ("tr", "Onun fiyatı bilet sayfasında yazıyor.", False),
    ("tr", "Onlar da aynı seansa gelebilir.", False),
    ("tr", "Onları bilet sayfasında görebilirsiniz.", False),
    # Turkish endings, in the number word's own vowel harmony
    ("tr", "Kişi başı elliye veriyoruz.", True),
    ("tr", "Fiyat yüze yakın.", True),
    ("tr", "Biletlerde yüzde on indirim var.", True),
    ("tr", "Seans saat üçte başlar.", True),
    ("tr", "Seans saat dörtte, kapılar yarım saat önce açılır.", True),
    ("tr", "Gösteri saat sekizinde başlar.", True),
    ("tr", "Binlerce ziyaretçi geldi.", True),
    ("tr", "Bilet yirmi beş liraya.", True),
    ("tr", "Bir buçuk TL fark var.", True),
    ("tr", "İKİ YÜZ LİRA", True),
    ("tr", "IKI BUCUK TL", True),
    ("tr", "Bilet sekiz liradır.", True),
    ("tr", "Tur bir saat sürer.", True),  # the rule as written: a 1-9 word next to "saat"
    ("tr", "Bu yüzden bilet sayfasına bakın.", False),  # "therefore", not a hundred
    ("tr", "Binanın altında ücretli bir otopark var.", False),  # "bina" is not "bin"
    ("tr", "Yüzme havuzu yok, yüzey de kaygan değil.", False),
    ("tr", "İkinci seans ve ilk seans dolu değil.", False),
    ("tr", "Tam bilet 350 TL, iki kişi için toplam 700 TL.", False),
    ("tr", "Bilet fiyatına bir sıcak içecek ve bir tatlı dahildir.", False),
    ("tr", "Tarihi ziyaretten 24 saat öncesine kadar bir kez değiştirebilirsiniz.", False),
    ("tr", "Tur yaklaşık 2 saat sürer. Tekne Boğaz'ın iki yakasını da dolaşır.", False),
    ("tr", "See you on Sunday.", True),  # Turkish words in a Turkish reply: "on" is ten
    ("en", "Bilet on lira.", False),  # English words only in an English reply
    ("en", "Eleven people booked.", True),
    ("en", "Hundreds of visitors came.", True),
    ("en", "Doors open at seven o'clock.", True),
    ("en", "It costs five euros.", True),
    ("en", "Half price on Mondays.", False),
    ("en", "One hot drink and one dessert are included in the ticket price.", False),
    ("en", "Which one suits you? Two adults and one child.", False),
    ("en", "The 20:00 show, two tickets at 350 TRY each.", False),
])
def test_spelled_out_numbers(lang, text, denied):
    c = ctx(lang=lang, allowed_times={time(20)}, allowed_amounts={Decimal(350), Decimal(700)})
    assert rule(check(action(text), c)) == ("NUMBERS" if denied else None)


@pytest.mark.parametrize("name", TEMPLATES)
@pytest.mark.parametrize("lang", ["tr", "en"])
def test_no_template_spells_out_a_number(name, lang):
    text = PLACEHOLDER.sub("1", get(name, lang))  # a filled value is digits
    assert spelled_number(text, lang) is None


VENUE_TOUR = ("Tur iki saat sürer.",)
# soft hyphen, combining grapheme joiner, invisible operators, a variation selector, the
# Mongolian vowel separator, a tag letter, bidi marks and isolates, a combining dot above
HIDDEN = ["\u00ad", "\u034f", "\u2061", "\u2062", "\ufe0f", "\u180e", "\U000e0041", "\u061c",
          "\u202a", "\u2066", "\u0307"]


@pytest.mark.parametrize("text, phrases, denied", [
    # the venue's own number words are venue data
    ("Tur iki saat sürer.", VENUE_TOUR, False),
    ("TUR İKİ SAAT SÜRER.", VENUE_TOUR, False),
    ("tur iki saat sürer", ("TUR İKİ SAAT SÜRER",), False),
    ("Bilgi: Tur iki saat sürer.", VENUE_TOUR, False),
    # but only inside the venue's words: an invented number elsewhere is still denied
    ("Tur iki saat sürer, bazen üç saat.", VENUE_TOUR, True),
    ("Tur iki saat sürer. Giriş saat dokuzda.", VENUE_TOUR, True),
    # a phrase with no number word masks nothing: the saat/currency context stays in place
    ("Ziyaret saatleri dokuzdan altıya kadar.", ("Ziyaret saatleri",), True),
    ("Biletler beş LİRA.", ("A",), True),
    ("Biletler beş lira.", (" ", "", "   "), True),
    ("Tur iki saat sürer.", (" ", "A"), True),
    # word bounded: a phrase inside a longer word is not an occurrence
    ("Tur iki saat sürer.", ("ur iki saat sürer",), True),
    ("Altın saat dokuzda.", ("Altın",), True),
    # overlapping phrases still mask only the venue's own words
    ("Tur iki saat sürer, çay üç lira.", ("Tur iki saat", "iki saat sürer", "çay üç lira"), False),
    ("Tur iki saat sürer, çay üç lira.", ("Tur iki saat", "iki saat sürer"), True),
])
def test_venue_phrases_mask_only_their_own_number_words(text, phrases, denied):
    c = ctx(venue_phrases=phrases)
    assert rule(check(action(text), c)) == ("NUMBERS" if denied else None)


def test_the_order_of_venue_phrases_does_not_matter():
    text = "Tur iki saat sürer, çay üç lira."
    a = ("Tur iki saat", "iki saat sürer", "çay üç lira")
    assert rule(check(action(text), ctx(venue_phrases=a))) == rule(
        check(action(text), ctx(venue_phrases=a[::-1])))


@pytest.mark.parametrize("lang, text, phrases, denied", [
    # a number word next to a venue phrase would join it into a new amount: nothing is masked
    ("tr", "İki yüz elli lira depozito alınır.", ("Yüz elli lira depozito alınır",), True),
    ("tr", "Yüz elli lira depozito alınır.", ("Yüz elli lira depozito alınır",), False),
    ("tr", "Depozito: yüz elli lira depozito alınır.", ("Yüz elli lira depozito alınır",), False),
    ("en", "Two hundred fifty pounds deposit.", ("Hundred fifty pounds deposit",), True),
    ("en", "Hundred fifty pounds deposit.", ("Hundred fifty pounds deposit",), False),
    # a context word next to a venue phrase keeps its hold on the invented number beside it
    ("tr", "Tur üç buçuk gün sürer.", ("Buçuk",), True),
    ("tr", "Tur üç Buçuk sürer.", ("Buçuk",), True),
    ("tr", "Bu bilet üç iki saat sürer.", ("iki saat sürer",), True),
    ("tr", "Bilet saat iki saat sürer.", ("iki saat sürer",), True),
    ("tr", "Bilet beş TL iki saat sürer.", ("iki saat sürer",), True),
    ("tr", "Bilet 5 iki saat sürer.", ("iki saat sürer",), True),
    # a context word is never masked, so it stays in the window of the number it follows
    ("tr", "Bilet dokuz buçuk.", ("Dokuz buçuk",), False),
    ("tr", "Bilet dokuz buçuk.", ("buçuk",), True),
    # the detector reads normalized text, so the mask and the neighbour check must too
    ("tr", "İ\u200bki yüz elli lira depozito alınır.", ("Yüz elli lira depozito alınır",), True),
    ("tr", "ｉｋｉ yüz elli lira depozito alınır.", ("Yüz elli lira depozito alınır",), True),
    ("tr", "Tur ü\u200bç buçuk gün sürer.", ("Buçuk",), True),
    ("en", "T\u200bwo hundred fifty pounds deposit.", ("Hundred fifty pounds deposit",), True),
    ("en", "Ｔｗｏ hundred fifty pounds deposit.", ("Hundred fifty pounds deposit",), True),
    ("en", "ｔｗｏ hundred fifty pounds deposit.", ("Hundred fifty pounds deposit",), True),
    ("tr", "Yüz\u200b elli lira depozito alınır.", ("Yüz elli lira depozito alınır",), False),
    # a phrase that quotes "buçuk" with its cardinal passes whole, but not next to another number
    ("tr", "Tur bir buçuk saat sürer.", ("Bir buçuk saat sürer",), False),
    ("tr", "Tur üç bir buçuk saat sürer.", ("Bir buçuk saat sürer",), True),
    # every format character, combining mark and the soft hyphen is dropped, not just zero-width
    # ones, so none splits the number word beside a venue phrase
    *[case for x in HIDDEN for case in (
        ("tr", f"İ{x}ki yüz elli lira depozito alınır.", ("Yüz elli lira depozito alınır",), True),
        ("en", f"T{x}wo hundred fifty pounds deposit.", ("Hundred fifty pounds deposit",), True),
    )],
    ("tr", "Tur ü\xadç buçuk gün sürer.", (), True),
    ("tr", "Yüz el\xadli lira depozito alınır.", ("Yüz elli lira depozito alınır",), False),
])
def test_masking_keeps_the_number_context_around_a_venue_phrase(lang, text, phrases, denied):
    c = ctx(lang=lang, venue_phrases=phrases)
    assert rule(check(action(text), c)) == ("NUMBERS" if denied else None)


# Final review I6: a Latin lookalike reads as its base letter, and an exotic character inside a
# word is a violation, not something to drop (dropping it would glue "iki😀yüz" into "ikiyüz").
@pytest.mark.parametrize("lang, text", [
    ("en", "Tickets are ᴛwenty pounds."),
    ("en", "Tickets are ŧwenty pounds."),
    ("en", "Tickets are twen\ue000ty pounds."),
    ("en", "Tickets are twen\U000E0080ty pounds."),
    ("en", "Tickets are twen\u2800ty pounds."),
    ("en", "Tickets are twen\U0001F600ty pounds."),
    ("en", "Tickets are twen\u0903ty pounds."),
    ("tr", "Bilet yᴜz lira."),
    ("tr", "Bilet ɡki yüz lira."),
    ("tr", "Bilet iki\U0001F600yüz lira."),
    ("en", "Tickets are ﬁfty pounds."),
    ("en", "The cæfe opens at noon."),
])
def test_lookalikes_and_symbols_inside_words_are_denied(lang, text):
    assert rule(check(action(text), ctx(lang=lang))) in ("NUMBERS", "SCRIPT")


@pytest.mark.parametrize("text", ["Café Øresund, iki kişi için yer sorduk.", "Merhaba 😊 Hoş geldiniz.",
                                  "Straße ve Ørsted aynı yerde."])
def test_latin_letters_with_marks_and_emoji_between_words_pass(text):
    assert rule(check(action(text), ctx())) is None


# Final review I7: glued Turkish number words are number words
@pytest.mark.parametrize("text", ["Saat onbeşte başlıyor.", "Bilet onbeş lira.",
                                  "Toplam ikiyüz lira.", "Toplam üçyüzelli lira.",
                                  "Toplam ikibin lira.", "Grup kırkbeşe kadar."])
def test_glued_turkish_number_words_are_denied(text):
    assert rule(check(action(text), ctx())) == "NUMBERS"


@pytest.mark.parametrize("word", ["birbirine", "birikim", "yüzyüze", "onur", "onay", "bina",
                                  "yedik", "ikindi", "sekizgen"])
def test_words_that_start_like_numbers_are_not_glued_numbers(word):
    assert rule(check(action(f"Bu konuda {word} önemli."), ctx())) is None


# --- the WhatsApp first-contact notice ---

NOTICE = fill(TEMPLATES["wa_notice"]["tr"],
              {"venue": "Kule 1923 Müzesi", "notice_url": "https://muze.example/aydinlatma"})


def notice_ctx(**kw) -> GateContext:
    return ctx(channel_kind="whatsapp", notice_text=NOTICE, **kw)


def test_notice_with_altered_text_is_denied():
    # the exact template passes, its URL and the digits in the venue name included
    assert isinstance(check(action(NOTICE, kind="notice"), notice_ctx()), ApprovedAction)
    for text in (NOTICE + " Size özel indirim!", NOTICE.replace("muze.example", "evil.example")):
        assert check(action(text, kind="notice"), notice_ctx()) == Denial(
            "NOTICE", "the text is not the venue's notice template")
    assert rule(check(action(NOTICE, kind="notice"), ctx(channel_kind="whatsapp"))) == "NOTICE"


def test_notice_passes_a_handoff_but_not_kill_consent_or_the_window():
    a = action(NOTICE, kind="notice")
    assert isinstance(check(a, notice_ctx(handoff_active=True)), ApprovedAction)
    assert rule(check(a, notice_ctx(kill=True))) == "KILL"
    assert rule(check(a, notice_ctx(consent_closed=True))) == "CONSENT"
    assert rule(check(a, notice_ctx(last_inbound_at=NOW - timedelta(hours=25)))) == "WINDOW"


def test_reply_carrying_the_notice_url_is_denied():
    # only the notice action may carry the venue's privacy notice link
    text = "Aydınlatma metni: https://muze.example/aydinlatma"
    assert rule(check(action(text), notice_ctx())) == "LINK"


# --- staff_reply (F3 decisions 20, 21) ---

def staff_reply(text="Merhaba, ben Ece.") -> ProposedAction:
    return ProposedAction(venue_id=VENUE, conversation_id=CONV, kind="staff_reply", text=text,
                          decision_key="staff:c1")


def staff_ctx(**kw) -> GateContext:
    return ctx(**({"channel_kind": "whatsapp", "handoff_active": True} | kw))


@pytest.mark.parametrize("handoff, consent, hours_ago, rule_", [
    (True, "open", 1, None),
    (False, "open", 1, "HANDOFF"),
    (True, "closed", 1, "CONSENT"),
    (True, "open", 25, "WINDOW"),
])
def test_staff_reply_gate(handoff, consent, hours_ago, rule_):
    c = staff_ctx(handoff_active=handoff, consent_closed=consent == "closed",
                  last_inbound_at=NOW - timedelta(hours=hours_ago))
    assert rule(check(staff_reply(), c)) == rule_


def test_staff_reply_may_quote_prices_and_links():
    # "450 TL" is not in the venue data and the link is not a quote's: fine from the staff
    verdict = check(staff_reply("Size özel 450 TL, https://ornek.com"), staff_ctx())
    assert isinstance(verdict, ApprovedAction)


def test_staff_reply_kill_and_web():
    assert rule(check(staff_reply(), staff_ctx(kill=True))) == "KILL"
    denial = check(staff_reply(), staff_ctx(channel_kind="web"))
    assert denial == Denial("WINDOW", "staff replies go out on WhatsApp only")
    assert check(staff_reply(), staff_ctx(handoff_active=False)) == Denial(
        "HANDOFF", "a staff reply needs an open handoff")
