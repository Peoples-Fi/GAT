from agents import filter as filter_agent
from agents import risk_guard
from config import settings


def test_filter_operational_thresholds_match_the_single_settings_source():
    mapping = {
        "MAX_TOP_HOLDER_PCT": "MAX_TOP_HOLDER_PCT",
        "MAX_TOP10_HOLDERS_PCT": "MAX_TOP10_HOLDERS_PCT",
        "CRITICAL_TOP10_PCT": "CRITICAL_TOP10_PCT",
        "MIN_LP_LOCKED_PCT": "MIN_LP_LOCKED_PCT",
        "MIN_MEANINGFUL_POOL_USD": "MIN_MEANINGFUL_POOL_USD",
}
    for filter_name, settings_name in mapping.items():
        assert getattr(filter_agent, filter_name) == getattr(settings, settings_name)


def test_risk_guard_filter_ranges_are_derived_from_the_same_baseline():
    expected = {
        "max_top_holder_pct": (5.0, settings.MAX_TOP_HOLDER_PCT),
        "max_top10_holders_pct": (30.0, settings.MAX_TOP10_HOLDERS_PCT),
        "critical_top10_pct": (60.0, settings.CRITICAL_TOP10_PCT),
        "min_lp_locked_pct": (settings.MIN_LP_LOCKED_PCT, 90.0),
        "min_meaningful_pool_usd": (settings.MIN_MEANINGFUL_POOL_USD, 5000.0),
}
    assert risk_guard.FILTER_RANGES == expected
    assert settings.CRITICAL_TOP10_PCT > settings.MAX_TOP10_HOLDERS_PCT
