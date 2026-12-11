import pytest

from gishem.llm.redact import redact


@pytest.mark.parametrize("raw,needle", [
    ("Numaram 0555 111 22 33", "0555"), ("+90 (555) 111-22-33 arayın", "111-22-33"),
    ("mail: ali.veli@ornek.com", "ali.veli"), ("TC 10000000146", "10000000146"),
    ("kart 4111 1111 1111 1111", "4111"),
])
def test_redact_removes_pii(raw, needle):
    assert needle not in redact(raw)


def test_redact_keeps_prices_times_and_counts():
    s = "2 yetişkin, 30.11.2026 13:30, toplam 1.350 TL"
    assert redact(s) == s


def test_redact_ignores_11_digits_failing_checksum():
    assert redact("sipariş 12345678901") == "sipariş 12345678901"


@pytest.mark.parametrize("raw", [
    "555 111 22 33", "5551112233", "(555) 111-22-33", "0 (555) 111 22 33",
    "05551112233", "+905551112233", "0090 555 111 22 33", "0212 555 12 34",
    "+90 (312) 444-55-66", "+90 532 123 45 67", "0532-123-4567", "0 (212) 555 12 34",
    "0532  123 45 67", "0532.123.45.67", "0532 123 45 67",
])
def test_redact_phone_forms(raw):
    assert redact(f"tel {raw} ara") == "tel [TELEFON] ara"


def test_redact_labels():
    assert redact("a@b.co TC 10000000146 kart 4111-1111-1111-1111") == (
        "[EPOSTA] TC [TCKN] kart [KART]"
    )


@pytest.mark.parametrize("raw,expected", [
    ("TC10000000146", "TC[TCKN]"), ("10000000146dir", "[TCKN]dir"),
    ("tel05321234567", "tel[TELEFON]"), ("kart4111111111111111", "kart[KART]"),
    ("4111  1111 1111 1111", "[KART]"), ("4111.1111.1111.1111", "[KART]"),
    ("4111 1111 1111 1111", "[KART]"),
])
def test_redact_pii_glued_to_letters_or_odd_separators(raw, expected):
    assert redact(raw) == expected


def test_redact_card_next_to_a_count():
    # the trailing "2" must not hide the card from the Luhn check
    assert redact("4111 1111 1111 1111 2 bilet") == "[KART] 2 bilet"


@pytest.mark.parametrize("s", [
    "2026 yılında 3 kişi", "saat 09:00-17:30", "1.350,50 TL", "4111 1111 1111 1112",
    "fiyat 250 TL, 12 bilet", "5 10 20 30 40 50 60", "saat 10.30 - 12.00",
    "30.11.2026 13:30", "2 yetişkin 3 çocuk, 1.400 TL", "2026-11-30", "30.11.2026 13.30",
    "12.500.000 TL",
])
def test_redact_leaves_non_pii(s):
    assert redact(s) == s


@pytest.mark.parametrize("raw", ["+44 7911 123456", "+49 151 23456789", "+1 (415) 555-0132",
                                 "0049 151 23456789", "+447911123456",
                                 "+1 (415) - 555 - 0132", "+44 7911 - 123 456",
                                 "+44/7911/123456", "+49 151 / 2345 6789"])
def test_redact_foreign_phones(raw):
    assert redact(f"call me on {raw}") == "call me on [TELEFON]"


@pytest.mark.parametrize("s", [
    "13.12.2026 saat 14:00, 1.350 TL", "1.350 TL + 200 TL servis", "2+1 oda, +5 kişi",
    "ref 2026-12-0013", "+3 bilet 1.200 TL", "kod A0012345678",
])
def test_redact_intl_pattern_leaves_dates_prices_and_refs(s):
    assert redact(s) == s


@pytest.mark.parametrize("raw", ["tel+447911123456", "tel+44 7911 123456",
                                 "phone-+447911123456"])
def test_redact_foreign_phone_glued_to_a_word(raw):
    assert redact(raw) == raw[:raw.index("+")] + "[TELEFON]"


@pytest.mark.parametrize("raw,expected", [
    ("+1 415 555 0132 2 bilet", "[TELEFON] 2 bilet"),
    ("call +44 7911 123456 2 tickets", "call [TELEFON] 2 tickets"),
])
def test_redact_foreign_phone_keeps_a_trailing_count(raw, expected):
    assert redact(raw) == expected


@pytest.mark.parametrize("raw,expected", [
    ("My name is Alice Smith. Are you open tomorrow?", "My name is [AD]. Are you open tomorrow?"),
    ("Hi, I'm called Zoë O'Neil", "Hi, I'm called [AD]"),
    ("i am called Bob, 2 adults", "i am called [AD], 2 adults"),
    ("This is John Smith speaking, any tickets?", "This is [AD] speaking, any tickets?"),
    ("Merhaba, adım Ayşe Yılmaz, yarın açık mısınız?", "Merhaba, adım [AD], yarın açık mısınız?"),
    ("Benim adım Çağrı.", "Benim adım [AD]."),
    ("İsmim Şule Nur Kaya, 2 yetişkin", "İsmim [AD], 2 yetişkin"),
    ("Adım soyadım Ali Veli", "Adım soyadım [AD]"),
    ("Adım Ayşe'yim", "Adım [AD]"),
    # after an explicit introduction the case does not matter, and a name has hyphens
    ("my name is alice smith. Are you open tomorrow?", "my name is [AD]. Are you open tomorrow?"),
    ("i am called bob", "i am called [AD]"),
    ("My name is Anne-Marie Smith", "My name is [AD]"),
    ("benim adım çağrı ve 2 bilet", "benim adım [AD] ve 2 bilet"),
    ("my name is alice and I want 2 tickets", "my name is [AD] and I want 2 tickets"),
    ("This is john smith speaking", "This is [AD] speaking"),
    # day, month and booking words end the name
    ("Adım Ayşe Cumartesi 2 yetişkin", "Adım [AD] Cumartesi 2 yetişkin"),
    ("Adım Ayşe Aralık 3 için 2 bilet", "Adım [AD] Aralık 3 için 2 bilet"),
    ("my name is Tom Saturday 2 adults", "my name is [AD] Saturday 2 adults"),
    # a lower-case name after a bare "adım"
    ("adım ayşe yılmaz, 2 bilet", "adım [AD], 2 bilet"),
    # a day with a suffix still ends the name
    ("Adım Ayşe Cumartesi'ye 2 bilet", "Adım [AD] Cumartesi'ye 2 bilet"),
    # a month may start a name after an explicit introduction
    ("My name is May Smith, 2 tickets", "My name is [AD], 2 tickets"),
    # an apostrophe joins a name even after a function word ("da")
    ("My name is Da'Quan, 2 tickets", "My name is [AD], 2 tickets"),
    # a date with a Turkish case suffix, with or without an apostrophe, ends the name
    ("adım ayşe cumartesiye iki bilet", "adım [AD] cumartesiye iki bilet"),
    ("Adım Ayşe Cumartesiye 2 bilet", "Adım [AD] Cumartesiye 2 bilet"),
    ("my name is ayşe yarına 2 bilet", "my name is [AD] yarına 2 bilet"),
    ("Adım Ayşe Aralık'ta 2 bilet", "Adım [AD] Aralık'ta 2 bilet"),
    # "Can" is a first name; booking words after the name stay
    ("My name is Can, 2 tickets", "My name is [AD], 2 tickets"),
    ("My name is Alice eleven tickets for Saturday",
     "My name is [AD] eleven tickets for Saturday"),
    ("adım Ayşe öbür gün iki bilet", "adım [AD] öbür gün iki bilet"),
    ("My name is Alice senior tickets for Saturday",
     "My name is [AD] senior tickets for Saturday"),
])
def test_redact_masks_self_introduced_names(raw, expected):
    assert redact(raw) == expected


@pytest.mark.parametrize("raw", [
    "Adım adım gezebilir miyiz?", "my name is on the list?", "This is Mavi Derin, right?",
    "Bu adım önemli mi?", "Bir adım daha", "ismim yazılı mı listede?", "benim adım ne olacak",
    "my name is wrong on the ticket", "my name is on the booking, right?", "This is great, thanks",
    "adım adım",
])
def test_redact_leaves_text_without_a_self_introduced_name(raw):
    assert redact(raw) == raw


@pytest.mark.parametrize("text, masked", [
    ("Ahmet Yılmaz adına 2 bilet", "[AD] adına 2 bilet"),
    ("ayşe ile geleceğiz", "[AD] ile geleceğiz"),
    ("Mehmet'le cumartesi geliyoruz", "[AD]'le cumartesi geliyoruz"),
    ("Ahmet Cumartesi gelecek", "[AD] Cumartesi gelecek"),
    ("Deniz Bey'e iletir misiniz", "[AD] Bey'e iletir misiniz"),
    ("Sayın Kaya, merhaba", "Sayın [AD], merhaba"),
    ("Deniz otobüsüyle gelinir mi?", "Deniz otobüsüyle gelinir mi?"),
    ("Bahar tatilinde açık mısınız?", "Bahar tatilinde açık mısınız?"),
    ("John Smith, two adults", "[AD], two adults"),
    ("Can we come at 11?", "Can we come at 11?"),
    # titles: any capitalised word after or before them, the title itself stays
    ("Sayın Ahmet Yılmaz, merhaba", "Sayın [AD], merhaba"),
    ("Zeynep Hanım ile geliyoruz", "[AD] Hanım ile geliyoruz"),
    ("Mrs Robinson and Mr Patel", "Mrs [AD] and Mr [AD]"),
    ("Ayşe Hn. adına", "[AD] Hn. adına"),
    # a title is never a surname
    ("mehmet bey için", "[AD] bey için"),
    # chained given names, one surname, and all-caps
    ("Mehmet Ali Yıldırım geliyor", "[AD] geliyor"),
    ("AHMET YILMAZ", "[AD]"),
    # no mask inside e-mail, and placeholders are not surnames
    ("ahmet@example.com", "[EPOSTA]"),
    ("Ayşe 05321234567", "[AD] [TELEFON]"),
    # ambiguous names only count after a title
    ("Umut Bey", "[AD] Bey"),
    ("Umut var mı?", "Umut var mı?"),
    ("Hope and Grace came", "Hope and Grace came"),
    ("Ben Ahmet", "Ben [AD]"),
])
def test_given_names_are_masked(text, masked):
    assert redact(text) == masked


def test_name_lists_are_folded_and_consistent():
    from gishem.llm.names import AMBIGUOUS_NAMES, GIVEN_NAMES, fold_name

    assert all(n == fold_name(n) for n in GIVEN_NAMES | AMBIGUOUS_NAMES)
    assert AMBIGUOUS_NAMES <= GIVEN_NAMES
    assert len(GIVEN_NAMES) >= 450
    for must in ("deniz", "bahar", "umut", "can", "su", "gul", "ay", "nur", "ekim", "eylul",
                 "aslan", "kaya", "yagmur", "gunes", "derya", "irmak", "baris", "umit", "sevgi",
                 "hope", "grace", "may", "june", "rose", "will", "mark", "bill", "joy", "summer",
                 "onur", "mutlu", "yildiz", "aydin", "ege", "ben"):
        assert must in AMBIGUOUS_NAMES, must
    assert not {"bey", "hanim", "bay", "bayan", "dr", "mr", "ms", "mrs"} & GIVEN_NAMES


def _strings(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for v in node.values():
            yield from _strings(v)
    elif isinstance(node, list):
        for v in node:
            yield from _strings(v)


def test_venue_words_are_not_names():
    import json
    from pathlib import Path

    import gishem

    files = sorted((Path(gishem.__file__).parent / "demo" / "venues").glob("*.json"))
    assert files
    for f in files:
        for s in _strings(json.loads(f.read_text(encoding="utf-8"))):
            assert redact(s) == s, (f.name, s)


@pytest.mark.parametrize("text, masked", [
    # 1. ordinary words that are also names stay, but still mask after a title
    ("İki adam ve bir çocuk", "İki adam ve bir çocuk"),
    ("Alan nerede park edebilirim", "Alan nerede park edebilirim"),
    ("Ramazan'da açık mısınız", "Ramazan'da açık mısınız"),
    ("Recep Bey ile geliyoruz", "[AD] Bey ile geliyoruz"),
    ("Mr Mason and Mrs Leo", "Mr [AD] and Mrs [AD]"),
    # 2. a capitalised booking or venue word is not a surname
    ("Ahmet Müze kaçta açılıyor", "[AD] Müze kaçta açılıyor"),
    ("Ali Tam", "[AD] Tam"),
    ("Ali Evet", "[AD] Evet"),
    ("Elif Rezervasyon", "[AD] Rezervasyon"),
    ("Ahmet Kule Saat Müzesi'ne", "[AD] Kule Saat Müzesi'ne"),
    ("Burak Kapalı mı", "[AD] Kapalı mı"),
    # 3. a titled date or ambiguous word is a name
    ("Sayın Ekim, merhaba", "Sayın [AD], merhaba"),
    ("Ms June", "Ms [AD]"),
    # 4. titles in any case
    ("deniz bey ile geleceğiz", "[AD] bey ile geleceğiz"),
    ("mr Patel", "mr [AD]"),
    ("Hi mr patel, hello", "Hi mr [AD], hello"),
    # 5. a titled name takes given names and the surname
    ("Sayın Mehmet Ali Yılmaz", "Sayın [AD]"),
    ("Sayın Mehmet Ali Yılmaz Cumartesi", "Sayın [AD] Cumartesi"),
    ("Merhaba, Ahmet Yılmaz Bey", "Merhaba, [AD] Bey"),
])
def test_given_names_fix_round_1(text, masked):
    assert redact(text) == masked


@pytest.mark.parametrize("text, masked", [
    # 1. a lower-case "miss" is a verb, not a title
    ("Do not miss Hamlet at 8pm", "Do not miss Hamlet at 8pm"),
    ("You will miss Cumartesi 14:00 show", "You will miss Cumartesi 14:00 show"),
    ("Dont miss Sunset Cruise", "Dont miss Sunset Cruise"),
    ("Don't miss early bird tickets", "Don't miss early bird tickets"),
    ("Do not miss June bookings", "Do not miss June bookings"),
    ("Miss Jones, two adults", "Miss [AD], two adults"),
    # 2. ambiguous names next to real names still mask
    ("Chris Smith, two adults", "[AD], two adults"),
    ("Tolga Yılmaz adına 2 bilet", "[AD] adına 2 bilet"),
    ("Ali Kerem Yılmaz", "[AD]"),
    ("Alan nerede park edebilirim", "Alan nerede park edebilirim"),
    ("Ramazan'da açık mısınız", "Ramazan'da açık mısınız"),
    ("İki adam ve bir çocuk", "İki adam ve bir çocuk"),
    ("Ahmet su istiyor", "[AD] su istiyor"),
    # 3. a venue stem needs an inflection, not any continuation
    ("Sayın Ahmet Girişgin", "Sayın [AD]"),
    ("Ahmet Girişgin", "[AD]"),
    ("Ahmet Kulaksız geliyor", "[AD] geliyor"),
    ("Ahmet Müzesi'ne gidelim", "[AD] Müzesi'ne gidelim"),
    ("Ali Biletler", "[AD] Biletler"),
    ("Ali Müzeye", "[AD] Müzeye"),
])
def test_given_names_fix_round_2(text, masked):
    assert redact(text) == masked


@pytest.mark.parametrize("text", [
    "Alan Park", "Ramazan Bayramı'nda açık mısınız", "Bahar Bayramı", "Bahar Festivali ne zaman",
    "Umut Tiyatrosu bilet", "Deniz Kız Kulesi", "Aslan Kral", "Hope Aquarium", "Rose Garden tour",
    "Grace Hall tickets", "Mark Twain Museum", "Summer Special tickets", "June Bookings",
    "Ahmet Ekim 14 tarihinde gelecek".replace("Ahmet ", ""),
])
def test_ambiguous_names_before_booking_words_stay(text):
    assert redact(text) == text


@pytest.mark.parametrize("text, masked", [
    ("Chris Smith, two adults", "[AD], two adults"),
    ("Tolga Yılmaz adına 2 bilet", "[AD] adına 2 bilet"),
    ("Deniz Kaya geliyor", "[AD] geliyor"),
    # 2. the continuation after a given name stops on dates and venue words
    ("Ahmet Ekim 14 tarihinde gelecek", "[AD] Ekim 14 tarihinde gelecek"),
    ("Ali Kerem Yılmaz", "[AD]"),
    # 3. possessive, plural and case endings of a venue stem
    ("Ahmet Rezervasyonunuz onaylandı", "[AD] Rezervasyonunuz onaylandı"),
    ("Ali Biletlerimiz hazır", "[AD] Biletlerimiz hazır"),
    ("Ali Müzesinde buluşalım", "[AD] Müzesinde buluşalım"),
    ("Ahmet Girişgin", "[AD]"),
    ("Ahmet Kulaksız", "[AD]"),
    # 4. all-caps MISS is a title; lower-case miss stays a verb
    ("MISS Qureshi, two adults", "MISS [AD], two adults"),
    ("Miss Qureshi, two adults", "Miss [AD], two adults"),
])
def test_given_names_fix_round_3(text, masked):
    assert redact(text) == masked


def test_surnames_exclude_booking_nouns():
    from gishem.llm.names import SURNAMES, fold_name

    assert all(s == fold_name(s) for s in SURNAMES)
    assert len(SURNAMES) >= 200
    assert {"yilmaz", "kaya", "smith", "johnson"} <= SURNAMES
    assert not {"park", "hall", "garden", "kule", "tur", "king", "green", "hill", "kral"} & SURNAMES


@pytest.mark.parametrize("text, masked", [
    # 1. dual-use surnames and a venue noun after the pair keep booking text
    ("Ay Yıldız Tiyatrosu bilet", "Ay Yıldız Tiyatrosu bilet"),
    ("Umut Bulut Tiyatrosu", "Umut Bulut Tiyatrosu"),
    ("Deniz Yıldız Kulesi", "Deniz Yıldız Kulesi"),
    ("Deniz Kaya Kulesi", "[AD] Kulesi"),  # round 5: privacy beats venue-name fidelity
    ("Summer Brown Sugar", "Summer Brown Sugar"),
    ("Rose Brown Cafe", "Rose Brown Cafe"),
    ("Hope Brown", "Hope Brown"),
    ("Chris Smith, two adults", "[AD], two adults"),
    ("Tolga Yılmaz adına 2 bilet", "[AD] adına 2 bilet"),
    ("Deniz Kaya geliyor", "[AD] geliyor"),
    # 2. possessive + n-buffered case endings are inflections
    ("Ahmet Müzesine gidelim", "[AD] Müzesine gidelim"),
    ("Ahmet Müzesini gezmek istiyor", "[AD] Müzesini gezmek istiyor"),
    ("Ali Kulesinde buluşalım", "[AD] Kulesinde buluşalım"),
    ("Ali Kulesinden", "[AD] Kulesinden"),
    ("Ali Müzesiyle", "[AD] Müzesiyle"),
    ("Ali Rezervasyonuyla", "[AD] Rezervasyonuyla"),
    ("Ali Biletine", "[AD] Biletine"),
    ("Ali Biletini", "[AD] Biletini"),
    ("Ali Biletinde", "[AD] Biletinde"),
    ("Ali Biletinden", "[AD] Biletinden"),
    ("Ali Biletleriyle", "[AD] Biletleriyle"),
    ("Ali Rezervasyonuna", "[AD] Rezervasyonuna"),
    ("Ahmet Rezervasyonunuz onaylandı", "[AD] Rezervasyonunuz onaylandı"),
    ("Ahmet Girişgin", "[AD]"),
    ("Ahmet Kulaksız", "[AD]"),
    ("Ahmet Tamer", "[AD]"),
    ("Ahmet Evrenseki", "[AD]"),
])
def test_given_names_fix_round_4(text, masked):
    assert redact(text) == masked


def test_surnames_exclude_dual_use_words():
    from gishem.llm.names import SURNAMES

    assert not {"yildiz", "aydin", "bulut", "brown", "konak", "karadeniz", "kartal"} & SURNAMES


@pytest.mark.parametrize("text, masked", [
    # an ambiguous name + known surname masks even before a venue or booking word
    ("Umut Kaya Salonda bekliyor", "[AD] Salonda bekliyor"),
    ("Chris Smith Opera", "[AD] Opera"),
    ("Chris Smith Cafe", "[AD] Cafe"),
    ("Chris Smith Salonu", "[AD] Salonu"),
    ("Chris Jenkins Kafe", "[AD] Kafe"),
    ("Deniz Kaya Operada", "[AD] Operada"),
    ("Mary Hayes Cafe", "[AD] Cafe"),
    ("Summer Foster Festival", "[AD] Festival"),
    ("Chris Smith Bilet almak istiyor", "[AD] Bilet almak istiyor"),
    ("Tolga Yılmaz Rezervasyonunuz onaylandı", "[AD] Rezervasyonunuz onaylandı"),
    ("Deniz Kaya Kulesi", "[AD] Kulesi"),
    # still kept
    ("Ay Yıldız Tiyatrosu bilet", "Ay Yıldız Tiyatrosu bilet"),
    ("Umut Bulut Tiyatrosu", "Umut Bulut Tiyatrosu"),
    ("Deniz Yıldız Kulesi", "Deniz Yıldız Kulesi"),
    ("Summer Brown Sugar", "Summer Brown Sugar"),
    ("Rose Brown Cafe", "Rose Brown Cafe"),
    ("Alan Park", "Alan Park"),
    ("Bahar Festivali ne zaman", "Bahar Festivali ne zaman"),
    ("Chris Smith, two adults", "[AD], two adults"),
])
def test_given_names_fix_round_5(text, masked):
    assert redact(text) == masked


@pytest.mark.parametrize("text, masked", [
    # 1. a lower-case known surname after a given name is still the surname
    ("ahmet yilmaz", "[AD]"),
    ("ahmet yılmaz adına 2 bilet", "[AD] adına 2 bilet"),
    ("Ahmet yılmaz", "[AD]"),
    ("ahmet kaya geliyor", "[AD] geliyor"),
    ("mehmet ali yıldırım", "[AD] yıldırım"),  # not a listed surname: still a known gap
    # ...but not when the word is an everyday verb or question word
    ("Ahmet kim?", "[AD] kim?"),
    ("ahmet bilir", "[AD] bilir"),
    ("ali can geliyor", "[AD] can geliyor"),
    # 2. lower-case "miss" before a capitalised known surname is a title
    ("miss Qureshi, two adults", "miss [AD], two adults"),
    ("I miss Qureshi", "I miss [AD]"),
    ("I miss the show", "I miss the show"),
    ("I miss Paris", "I miss Paris"),
    ("we will miss Sunday", "we will miss Sunday"),
    ("Do not miss June bookings", "Do not miss June bookings"),
    # 3. a venue word after a name stays the venue word, bare or inflected
    ("Ahmet Sinema'ya gidecek", "[AD] Sinema'ya gidecek"),
    ("Ahmet Sineması", "[AD] Sineması"),
    ("Ali Müzesinde buluşalım", "[AD] Müzesinde buluşalım"),
])
def test_known_gaps_closed_before_pilot(text, masked):
    assert redact(text) == masked
