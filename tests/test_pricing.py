from walletguard.pricing import price_for


def test_haiku_55_list_price_short_prompt():
    p = price_for("claude-haiku-5-5")
    assert abs(p.cost(50_000, 0) - 0.005) < 1e-12
    assert abs(p.cost(0, 1_000_000) - 0.50) < 1e-12


def test_haiku_55_long_context_tier_bills_the_whole_call_at_long_rates():
    p = price_for("claude-haiku-5-5")
    assert abs(p.cost(100_000, 0) - 0.010) < 1e-12          # at the threshold: short rate
    assert abs(p.cost(100_001, 1000) - (100_001 * 0.50 + 1000 * 2.50) / 1e6) < 1e-12


def test_cache_read_and_write():
    p = price_for("claude-haiku-5-5")
    # 10k prompt: 8k read from cache, 0 written, 2k fresh
    assert abs(p.cost(10_000, 0, cached_input_tokens=8_000) - (2_000 * 0.10 + 8_000 * 0.01) / 1e6) < 1e-15
    # 10k prompt: 8k written to cache (1.25x), 2k fresh
    assert abs(p.cost(10_000, 0, cache_write_tokens=8_000) - (2_000 * 0.10 + 8_000 * 0.125) / 1e6) < 1e-15


def test_unknown_model_is_never_free():
    assert price_for("some-new-model").cost(1_000_000, 0) > 0
