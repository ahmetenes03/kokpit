import pytest

from kokpit import pricing as pr

MILYON = 1_000_000


def test_table_covers_every_class_with_positive_prices():
    assert set(pr.TOKEN_CLASSES) == {"input", "output", "cache_read", "cache_write"}
    assert pr.PRICES_USD_PER_MTOK  # tablo bos birakilmis olmamali
    for key, fiyatlar in pr.PRICES_USD_PER_MTOK.items():
        assert key == key.lower()  # eslesme kucuk harf uzerinden, anahtarlar da oyle
        assert tuple(fiyatlar) == pr.TOKEN_CLASSES
        assert all(isinstance(v, float) and v > 0 for v in fiyatlar.values())


def test_cache_prices_follow_the_documented_ratios():
    for fiyatlar in pr.PRICES_USD_PER_MTOK.values():
        assert fiyatlar["cache_read"] == pytest.approx(0.1 * fiyatlar["input"])
        assert fiyatlar["cache_write"] == pytest.approx(1.25 * fiyatlar["input"])
        assert fiyatlar["output"] > fiyatlar["input"]


def test_documented_family_headline_prices():
    assert (pr.PRICES_USD_PER_MTOK["opus"]["input"],
            pr.PRICES_USD_PER_MTOK["opus"]["output"]) == (5.0, 25.0)
    assert (pr.PRICES_USD_PER_MTOK["sonnet"]["input"],
            pr.PRICES_USD_PER_MTOK["sonnet"]["output"]) == (2.0, 10.0)
    assert (pr.PRICES_USD_PER_MTOK["haiku"]["input"],
            pr.PRICES_USD_PER_MTOK["haiku"]["output"]) == (1.0, 5.0)


# --- price_for_model ---------------------------------------------------------

def test_family_matched_by_substring_and_case_insensitively():
    opus = pr.PRICES_USD_PER_MTOK["opus"]
    assert pr.price_for_model("claude-opus-5") is opus
    assert pr.price_for_model("CLAUDE-OPUS-5-20260401") is opus
    assert pr.price_for_model("  anthropic/claude-opus-5  ") is opus
    assert pr.price_for_model("claude-haiku-4-5") is pr.PRICES_USD_PER_MTOK["haiku"]
    assert pr.price_for_model("claude-sonnet-4-5") is pr.PRICES_USD_PER_MTOK["sonnet"]


def test_longest_matching_key_wins():
    ozel = pr.PRICES_USD_PER_MTOK["claude-3-haiku"]
    assert pr.price_for_model("claude-3-haiku-20240307") is ozel  # "haiku" da eslesirdi
    assert ozel != pr.PRICES_USD_PER_MTOK["haiku"]                # ayirim gercekten onemli
    assert pr.price_for_model("claude-haiku-4-5") is pr.PRICES_USD_PER_MTOK["haiku"]


def test_unknown_model_has_no_price():
    for model in ("", "   ", "gpt-9", "gemini-3-pro", "unknown-model", 42, None):
        assert pr.price_for_model(model) is None


# --- estimate_cost -----------------------------------------------------------

def test_estimate_is_price_per_million_tokens():
    assert pr.estimate_cost({"input_tokens": MILYON}, "claude-opus-5") == pytest.approx(5.0)
    assert pr.estimate_cost({"output_tokens": MILYON}, "claude-opus-5") == pytest.approx(25.0)
    assert pr.estimate_cost({"cache_read_tokens": MILYON}, "claude-opus-5") == pytest.approx(0.5)
    assert pr.estimate_cost({"cache_write_tokens": MILYON}, "claude-opus-5") == pytest.approx(6.25)


def test_estimate_sums_all_four_classes():
    satir = {"input_tokens": 12, "output_tokens": 340,
             "cache_read_tokens": 18000, "cache_write_tokens": 250}
    f = pr.PRICES_USD_PER_MTOK["opus"]
    beklenen = (12 * f["input"] + 340 * f["output"]
                + 18000 * f["cache_read"] + 250 * f["cache_write"]) / MILYON
    assert pr.estimate_cost(satir, "claude-opus-5") == pytest.approx(beklenen)


def test_estimate_accepts_runlog_key_names():
    runlog_satiri = {"tokens_in": MILYON, "tokens_out": 0, "cache_read": MILYON, "cache_write": 0}
    assert pr.estimate_cost(runlog_satiri, "claude-opus-5") == pytest.approx(5.5)


def test_estimate_prefers_the_warehouse_key_when_both_present():
    karisik = {"input_tokens": MILYON, "tokens_in": 999}
    assert pr.estimate_cost(karisik, "claude-opus-5") == pytest.approx(5.0)


def test_estimate_treats_missing_and_unusable_counts_as_zero():
    assert pr.estimate_cost({}, "claude-opus-5") == 0.0
    assert pr.estimate_cost({"input_tokens": None, "output_tokens": "340"},
                            "claude-opus-5") == 0.0
    assert pr.estimate_cost({"input_tokens": True}, "claude-opus-5") == 0.0  # bool sayi degil
    assert pr.estimate_cost({"bilinmeyen_alan": MILYON}, "claude-opus-5") == 0.0
    assert pr.estimate_cost(None, "claude-opus-5") == 0.0  # dict bile degil → cokmez


def test_estimate_treats_non_finite_counts_as_zero():
    """Regresyon: int(nan) firlatiyor, int(inf) tasiyordu; sonsuz token bir sayim degildir."""
    for bozuk in (float("nan"), float("inf"), float("-inf")):
        assert pr.estimate_cost({"input_tokens": bozuk}, "claude-opus-5") == 0.0
    karisik = pr.estimate_cost({"input_tokens": float("nan"), "output_tokens": MILYON},
                               "claude-opus-5")
    assert karisik == pytest.approx(pr.PRICES_USD_PER_MTOK["opus"]["output"])  # saglam kisim durur


def test_estimate_is_none_when_the_model_is_unknown():
    dolu = {"input_tokens": MILYON, "output_tokens": MILYON}
    assert pr.estimate_cost(dolu, "gpt-9") is None
    assert pr.estimate_cost(dolu, "") is None  # sifir degil: bilmiyoruz, bedava demiyoruz
    assert pr.estimate_cost({}, "gpt-9") is None


def test_table_edits_take_effect_immediately(monkeypatch):
    """Tablo elle duzenlenebilir olmali: fiyat degisince tahmin de degisir."""
    monkeypatch.setitem(pr.PRICES_USD_PER_MTOK, "opus",
                        {"input": 10.0, "output": 50.0, "cache_read": 1.0, "cache_write": 12.5})
    assert pr.estimate_cost({"input_tokens": MILYON}, "claude-opus-5") == pytest.approx(10.0)
