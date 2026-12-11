from datetime import date, time
from decimal import Decimal

import pytest

from gishem.safety.gate import spelled_number
from gishem.safety.numbers import (
    extract_amounts,
    extract_dates,
    extract_money,
    extract_times,
    extract_unmarked_amounts,
    format_amount,
    format_date,
    format_time,
    number_problems,
)


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Toplam 1.350 TL", [Decimal(1350)]),
        ("₺1.350 ödersiniz", [Decimal(1350)]),
        ("1350,00 TL", [Decimal("1350.00")]),
        ("1.350,50 ₺", [Decimal("1350.50")]),
        ("TRY 1,350", [Decimal(1350)]),
        ("2 yetişkin, 13:30 seansı", []),
        ("1,350.00 TRY", [Decimal("1350.00")]),
        ("Yetişkin 950 tl, çocuk 1.350TL", [Decimal(950), Decimal(1350)]),
        ("€50 ya da 60 EUR, $5 ya da 7 USD", [Decimal(50), Decimal(60), Decimal(5), Decimal(7)]),
        ("1.350.000 TL", [Decimal(1350000)]),
        ("Try 2 tickets", [Decimal(2)]),  # lower-case codes are marks (R12): fail closed
    ],
)
def test_extract_amounts_turkish_formats(text, expected):
    assert extract_amounts(text) == expected


def test_extract_times():
    assert extract_times("Seans 13:30, kapanış 9.15") == [time(13, 30), time(9, 15)]
    assert extract_times("13.30 seansı") == [time(13, 30)]
    assert extract_times("Toplam 1.350 TL") == []
    assert extract_times("Tarih 30.11.2026") == []
    assert extract_times("24:00 ya da 12:60 ya da 1.350 kişi") == []


def test_extract_dates_turkish_month():
    today = date(2026, 11, 1)
    assert extract_dates("30 Kasım", today) == [date(2026, 11, 30)]
    assert extract_dates("30 KASIM 2027 günü", today) == [date(2027, 11, 30)]
    assert extract_dates("1 Kasımda", today) == [date(2026, 11, 1)]
    # yearless dates take the first year that is not in the past
    assert extract_dates("15 Ekim", today) == [date(2027, 10, 15)]


def test_extract_dates_numeric_and_english():
    today = date(2026, 11, 1)
    assert extract_dates("30.11.2026 ve 3/12/2026", today) == [date(2026, 11, 30), date(2026, 12, 3)]
    assert extract_dates("Nov 30 or 30 November", today) == [date(2026, 11, 30)] * 2
    assert extract_dates("December 3, 2026", today) == [date(2026, 12, 3)]
    assert extract_dates("31 Şubat", today) == []


def test_year_is_not_swallowed_from_a_following_amount():
    assert extract_dates("30 Kasım 2026 TL", date(2026, 11, 1)) == [date(2026, 11, 30)]
    assert extract_amounts("30 Kasım 2026 TL") == [Decimal(2026)]
    assert extract_amounts("30 Kasım 2000 TL") == [Decimal(2000)]


def test_formatters():
    assert format_amount(Decimal(1350), "TRY", "tr") == "1.350 TL"
    assert format_amount(Decimal("1350.50"), "TRY", "tr") == "1.350,50 TL"
    assert format_amount(Decimal("1350.00"), "TRY", "en") == "TRY 1,350"
    assert format_amount(Decimal(50), "EUR", "tr") == "50 EUR"
    assert format_date(date(2026, 12, 3), "tr") == "3 Aralık 2026"
    assert format_date(date(2026, 12, 3), "en") == "3 December 2026"
    assert format_time(time(9, 5)) == "09:05"


@pytest.mark.parametrize("lang", ["tr", "en"])
def test_formatters_roundtrip_through_extract(lang):
    today = date(2026, 11, 1)
    for value in (Decimal(1350), Decimal("1350.50"), Decimal("12.5"), Decimal(1350000)):
        for cur in ("TRY", "EUR", "USD"):
            assert extract_amounts(format_amount(value, cur, lang)) == [value]
    for d in (date(2026, 12, 3), date(2027, 2, 28), date(2026, 8, 31)):
        assert extract_dates(format_date(d, lang), today) == [d]
    for t in (time(13, 30), time(9, 0), time(0, 5)):
        assert extract_times(format_time(t)) == [t]


# --- fix round 1 ---


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Yetişkin 1.350, çocuk 900 TL", [(Decimal(1350), "TRY"), (Decimal(900), "TRY")]),
        ("900-1.400 TL arası", [(Decimal(900), "TRY"), (Decimal(1400), "TRY")]),
        ("900 TL ile 1.400 arası", [(Decimal(900), "TRY"), (Decimal(1400), "TRY")]),
        ("2 x 1.400 = 2.800 TL",
         [(Decimal(2), "TRY"), (Decimal(1400), "TRY"), (Decimal(2800), "TRY")]),
        ("1.400 lira", [(Decimal(1400), "TRY")]),
        ("1.400 Türk lirası", [(Decimal(1400), "TRY")]),
        ("1.400 LİRA", [(Decimal(1400), "TRY")]),
        ("50 euro", [(Decimal(50), "EUR")]),
        ("40 dolar", [(Decimal(40), "USD")]),
        ("Bilet 1.350 USD", [(Decimal(1350), "USD")]),
        ("Fiyat $1,350", [(Decimal(1350), "USD")]),
        ("€50", [(Decimal(50), "EUR")]),
        ("１．３５０ ＴＬ", [(Decimal(1350), "TRY")]),  # full-width
        ("2 yetişkin, 1 çocuk: 2.700 TL", [(Decimal(2700), "TRY")]),  # counts stay counts
        ("Toplam 2.700 TL, 2 yetişkin", [(Decimal(2700), "TRY")]),
    ],
)
def test_extract_money_marks_and_inherited_currency(text, expected):
    assert extract_money(text) == expected
    assert extract_amounts(text) == [v for v, _ in expected]


@pytest.mark.parametrize(
    "text",
    ["31.11.2026", "31.02.2026", "31 Kasım", "2026-02-30", "-1350 TL", "TL -1400",
     "−1.350 ₺", "Seans 13:30:59"],
)
def test_number_problems_fail_closed(text):
    assert number_problems(text)


@pytest.mark.parametrize("text", ["900-1.400 TL", "900 - 1.400 TL", "30.11.2026 13:30 1.350 TL",
                                  "29 Şubat"])
def test_ranges_and_valid_values_are_not_problems(text):
    assert number_problems(text) == []


def test_iso_and_dashed_dates_and_any_year():
    today = date(2026, 11, 1)
    assert extract_dates("2026-12-05 ve 30-11-2026", today) == [date(2026, 12, 5),
                                                               date(2026, 11, 30)]
    assert extract_dates("30 November 2100, 30 Kasım 2100", today) == [date(2100, 11, 30)] * 2
    assert extract_amounts("2026-12-05") == [] and extract_times("2026-12-05") == []


@pytest.mark.parametrize("text", ["3 kişi - 4.050 TL", "Fiyatlar:\n- 1.350 TL\n- 900 TL",
                                  "12,5 TL - 15 TL"])
def test_detached_dash_is_not_a_sign(text):
    assert number_problems(text) == []


# --- fix round 2 ---


def test_day_ranges_before_a_month_give_both_dates():
    today = date(2026, 11, 1)
    assert extract_dates("15-20 Aralık arası açığız", today) == [date(2026, 12, 15),
                                                                date(2026, 12, 20)]
    assert extract_dates("1-3 Ocak 2027", today) == [date(2027, 1, 1), date(2027, 1, 3)]
    assert extract_dates("15 – 20 December", today) == [date(2026, 12, 15), date(2026, 12, 20)]


@pytest.mark.parametrize("text", ["TL - 1.350", "₺ - 1.350", "1.350- TL", "1.350 - TL"])
def test_dash_between_mark_and_number_is_a_sign(text):
    assert extract_amounts(text) == [Decimal(1350)]
    assert number_problems(text)


@pytest.mark.parametrize(
    "text,expected",
    [("50 eur", [(Decimal(50), "EUR")]), ("usd 40", [(Decimal(40), "USD")]),
     ("1.350 try", [(Decimal(1350), "TRY")])],
)
def test_lower_case_codes_are_marks(text, expected):
    assert extract_money(text) == expected


@pytest.mark.parametrize(
    "text,expected",
    [("Fiyat 1.400", [Decimal(1400)]), ("31.11 indirimli", [Decimal("31.11")]),
     ("Yetişkin 1.350 TL, çocuk 900", [Decimal(900)]), ("2 yetişkin, 24 saat, 99 kişi", []),
     ("5.12 seansı", []), ("Saat 13:30", [])],
)
def test_unmarked_amounts(text, expected):
    assert extract_unmarked_amounts(text) == expected


@pytest.mark.parametrize("lang, text, denied", [
    # F1: "a.m." and "p.m." read as "am" and "pm"
    ("en", "It starts at eight p.m.", True),
    ("en", "Doors open at nine a.m.", True),
    ("en", "Doors open at NINE A.M. sharp.", True),
    ("en", "It starts at eight pm.", True),
    # F2: "on" with endings next to a clock or currency word, "onda" is a time
    ("tr", "Saat onda başlar.", True),
    ("tr", "Saat ona kadar açığız.", True),
    ("tr", "Oyun onda başlıyor.", True),
    ("tr", "Oyun onbuçukta başlıyor.", True),
    ("tr", "Bilet ona lira fark eder.", True),
    ("tr", "Ona haber veririz.", False),
    ("tr", "Onu size hemen göndereyim.", False),
    ("tr", "Onlar da aynı seansa gelebilir.", False),
    ("tr", "Ondan haber gelince size yazarız.", False),
    # F3: "am"/"pm" only right after the number word, "o'clock" within two words
    ("en", "We have seats for five. I am happy to help.", False),
    ("en", "Two or three seats, am I right?", False),
    ("en", "Doors open at seven o'clock.", True),
    # F4: "bu yüzden" and "yüzünden" are connectives unless a currency follows
    ("tr", "Bu yüzden sizi personele aktarıyorum.", False),
    ("tr", "Yoğunluk yüzünden geç dönebiliriz.", False),
    ("tr", "Yüz lira.", True),
    ("tr", "Yüzden fazla lira tutar.", True),
    ("tr", "Fiyat yüze yakın.", True),
    # F5: a one-to-nine locative or a following "buçuk" is a time
    ("tr", "Seans dokuzda başlar.", True),
    ("tr", "Sekiz buçukta başlar.", True),
    ("tr", "İkideki seans dolu değil.", True),
    ("tr", "Bir dakikada hallederiz.", False),  # "bir" has no ending and no unit next to it
    ("tr", "Binanın altında ücretli bir otopark var.", False),  # "altında" is not "altıda"
    ("tr", "Bu beste ilk kez çalınacak.", False),  # "beste" is a composition, not "beşte"
    ("tr", "İki kişilik teklifiniz hazır.", False),
])
def test_spelled_number_fix_round_1(lang, text, denied):
    assert (spelled_number(text, lang) is not None) == denied


@pytest.mark.parametrize("lang, text, denied", [
    # F5: the folded "beşte" next to a start/end verb or "seans"/"oyun"/"tur" is a time
    ("tr", "Seans beşte başlar.", True),
    ("tr", "Seans beste başlar.", True),
    ("tr", "Müze beşte kapanır.", True),
    ("tr", "Tur beşte biter.", True),
    ("tr", "Bu beste ilk kez çalınacak.", False),
    ("tr", "Konserde yeni bir beste var.", False),
    # F6: "yüzden" is "therefore" only right after bu, şu, o, bunun, şunun, onun
    ("tr", "Bilet fiyatları yüzden başlıyor.", True),
    ("tr", "Bu yüzden sizi personele aktarıyorum.", False),
    ("tr", "O yüzden bilet sayfasına bakın.", False),
    ("tr", "Şu yüzden soruyorum: seans değişti mi?", False),
    ("tr", "Yoğunluk yüzünden geç dönebiliriz.", False),
    ("tr", "Bu yüzden lira ile ödeyebilirsiniz.", True),  # a currency follows: the safe side
    # F7: "am"/"pm" within two words, but not the "am" of "I am" or "am I"
    ("en", "Doors open at eight sharp pm.", True),
    ("en", "Doors open at eight sharp am.", True),
    ("en", "It starts at eight pm.", True),
    ("en", "We have seats for five. I am happy to help.", False),
    ("en", "Two or three seats, am I right?", False),
    ("en", "Yes, two. I am glad you asked.", False),
    # F8: "ikide bir" is "every so often"
    ("tr", "Bilet sayfasını ikide bir yenilemenize gerek yok.", False),
    ("tr", "Oyun ikide başlar.", True),
])
def test_spelled_number_fix_round_2(lang, text, denied):
    assert (spelled_number(text, lang) is not None) == denied


@pytest.mark.parametrize("lang, text, denied", [
    # F9: no window crosses a sentence boundary (. ! ? or a line break)
    ("en", "Doors open at eight am. I can help you book tickets.", True),
    ("en", "Doors open at eight a.m. I can help you book tickets.", True),
    ("en", "Doors open at eight AM! I can help you book tickets.", True),
    ("en", "Doors open at eight am\nI can help you book tickets.", True),
    ("en", "We have seats for five. I am happy to help.", False),
    ("en", "Two or three seats, am I right?", False),
    ("en", "Two seats? Pounds are not accepted, only TRY.", False),
    ("tr", "Tur saat 20.00'de, iki kişi için toplam 700 TL.", False),
    ("tr", "Tur bitti. Saat konusunda iki seçenek var.", True),  # "saat" before, same sentence
    ("tr", "Bilet iki tane. Lira ile ödeme mekanın sayfasında.", False),
])
def test_spelled_number_fix_round_3(lang, text, denied):
    assert (spelled_number(text, lang) is not None) == denied
