from decimal import Decimal

from helpers import sample_mandate

from vekalet.mandate import MandateChange, apply_change, find_item, load_shop, readback

M = sample_mandate()


def test_apply_change_bumps_version_and_keeps_input():
    new = apply_change(M, [MandateChange(op="set_stock", item="tavuk döner dürüm", stock="bitti")])
    assert new.version == M.version + 1 and find_item(M, "tavuk döner dürüm").stock == "var"
    assert find_item(new, "tavuk döner dürüm").stock == "bitti"


def test_readback_is_turkish_and_exact():
    ch = [MandateChange(op="set_stock", item="kuru fasulye", stock="bitti"),
          MandateChange(op="add_discount", min_qty=10, max_pct=Decimal(10))]
    assert readback(ch) == ("Anladığım: kuru fasulye bitti. 10 porsiyon ve üstüne en fazla "
                            "yüzde 10 indirim. Onaylıyor musun?")


def test_load_shop_reads_sample_file():
    info, m = load_shop("data/shop.json")
    assert m.version == 1 and m.items and info.slug
