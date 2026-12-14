from datetime import datetime, timedelta, timezone

from agents import bi_outcome_labels


BASE = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)


def observation(mint, hours, price, liquidity, source="dexscreener"):
    return {
        "mint": mint,
        "observed_at": (BASE + timedelta(hours=hours)).isoformat(),
        "price_usd": price,
        "liquidity_usd": liquidity,
        "source": source,
    }


def event(mint, *sources):
    return {
        "event_type": "SCOUT_STRATEGY_EVALUATION",
        "mint": mint,
        "discovery_sources": list(sources),
    }


def test_labels_rug_on_price_drawdown_threshold():
    report = bi_outcome_labels.build_report(
        [
            observation("MintA", 0, 1.0, 10000),
            observation("MintA", 1, 0.09, 9000),
        ],
        [event("MintA", "LATEST PROFILES")],
        now=BASE + timedelta(hours=25),
        horizon_hours=24,
        price_drop_pct=90,
        liquidity_drop_pct=80,
        max_gap_seconds=3600,
    )

    label = report["labels"][0]
    assert label["label_status"] == "LABELED"
    assert label["label"] == "RUG"
    assert "PRICE_DRAWDOWN_THRESHOLD" in label["rug_reasons"]
    assert report["summary"]["rug_mints"] == 1
    assert report["by_discovery_source"]["LATEST PROFILES"]["rug_mints"] == 1


def test_labels_rug_on_liquidity_collapse_even_without_price_crash():
    report = bi_outcome_labels.build_report(
        [
            observation("MintB", 0, 1.0, 10000),
            observation("MintB", 1, 0.95, 1900),
        ],
        [event("MintB", "LATEST BOOSTS", "SEARCH: meme")],
        now=BASE + timedelta(hours=25),
        horizon_hours=24,
        price_drop_pct=90,
        liquidity_drop_pct=80,
        max_gap_seconds=3600,
    )

    label = report["labels"][0]
    assert label["label"] == "RUG"
    assert "LIQUIDITY_DRAWDOWN_THRESHOLD" in label["rug_reasons"]
    assert report["by_discovery_source"]["LATEST BOOSTS"]["rug_mints"] == 1
    assert report["by_discovery_source"]["SEARCH: meme"]["rug_mints"] == 1


def test_negative_rug_label_requires_full_24h_temporal_coverage():
    points = [
        observation("MintC", 0, 1.0, 10000),
        observation("MintC", 6, 0.9, 9000),
        observation("MintC", 12, 0.95, 9500),
        observation("MintC", 18, 0.92, 9300),
        observation("MintC", 23.5, 0.94, 9400),
    ]
    report = bi_outcome_labels.build_report(
        points,
        [event("MintC", "COMMUNITY TAKEOVERS")],
        now=BASE + timedelta(hours=25),
        horizon_hours=24,
        price_drop_pct=90,
        liquidity_drop_pct=80,
        max_gap_seconds=7 * 3600,
    )

    label = report["labels"][0]
    assert label["label_status"] == "LABELED"
    assert label["label"] == "NOT_RUG_BY_24H"
    assert report["summary"]["mints_labeled"] == 1


def test_partial_or_sparse_24h_window_is_not_labeled_as_safe():
    points = [
        observation("MintD", 0, 1.0, 10000),
        observation("MintD", 5, 0.95, 9500),
        observation("MintD", 10, 0.97, 9700),
        observation("MintD", 15, 0.96, 9600),
        observation("MintD", 23.0, 0.98, 9800),
    ]
    report = bi_outcome_labels.build_report(
        points,
        [event("MintD", "TOP BOOSTS")],
        now=BASE + timedelta(hours=25),
        horizon_hours=24,
        price_drop_pct=90,
        liquidity_drop_pct=80,
        max_gap_seconds=6 * 3600,
    )

    label = report["labels"][0]
    assert label["label_status"] == "INSUFFICIENT_24H_COVERAGE"
    assert label["label"] is None
    assert report["summary"]["mints_labeled"] == 0
    assert report["by_discovery_source"]["TOP BOOSTS"]["rug_rate"] is None


def test_missing_price_or_liquidity_never_produces_a_negative_rug_label():
    incomplete_baseline = [
        observation("MintMissingBaseline", 0, 1.0, None),
        observation("MintMissingBaseline", 6, 0.98, 9800),
        observation("MintMissingBaseline", 12, 0.97, 9700),
        observation("MintMissingBaseline", 18, 0.96, 9600),
        observation("MintMissingBaseline", 24, 0.95, 9500),
    ]
    incomplete_window = [
        observation("MintMissingPoint", 0, 1.0, 10000),
        observation("MintMissingPoint", 6, None, 9800),
        observation("MintMissingPoint", 12, 0.97, 9700),
        observation("MintMissingPoint", 18, 0.96, 9600),
        observation("MintMissingPoint", 24, 0.95, 9500),
    ]

    report = bi_outcome_labels.build_report(
        incomplete_baseline + incomplete_window,
        [
            event("MintMissingBaseline", "LATEST PROFILES"),
            event("MintMissingPoint", "LATEST BOOSTS"),
        ],
        now=BASE + timedelta(hours=25),
        horizon_hours=24,
        price_drop_pct=90,
        liquidity_drop_pct=80,
        max_gap_seconds=6 * 3600,
    )
    by_mint = {item["mint"]: item for item in report["labels"]}

    assert by_mint["MintMissingBaseline"]["label_status"] == "INSUFFICIENT_BASELINE"
    assert by_mint["MintMissingBaseline"]["label"] is None
    assert by_mint["MintMissingPoint"]["label_status"] == "INSUFFICIENT_24H_COVERAGE"
    assert by_mint["MintMissingPoint"]["label"] is None


def test_every_discovered_launch_gets_a_label_record_even_without_market_data():
    events = [
        event("MintNoPair", "ONCHAIN_LISTENER"),
        {
            "event_type": "SCOUT_PAIR_NOT_FOUND",
            "mint": "MintNoPair",
            "discovery_sources": ["ONCHAIN_LISTENER"],
        },
        {
            "event_type": "SCOUT_PAIR_QUERY_FAILED",
            "mint": "MintQueryFailed",
            "discovery_sources": ["LATEST BOOSTS"],
        },
        event("MintWithData", "LATEST PROFILES"),
    ]
    report = bi_outcome_labels.build_report(
        [observation("MintWithData", 0, 1.0, 10000)],
        events,
        now=BASE + timedelta(hours=1),
    )

    by_mint = {item["mint"]: item for item in report["labels"]}
    assert set(by_mint) == {"MintNoPair", "MintQueryFailed", "MintWithData"}
    assert by_mint["MintNoPair"]["label_status"] == "NO_MARKET_OBSERVATIONS"
    assert by_mint["MintNoPair"]["label"] is None
    assert by_mint["MintNoPair"]["discovery_sources"] == ["ONCHAIN_LISTENER"]
    assert by_mint["MintQueryFailed"]["label_status"] == "NO_MARKET_OBSERVATIONS"
    assert by_mint["MintQueryFailed"]["label"] is None
    assert report["summary"]["launches_discovered"] == 3
    assert report["summary"]["mints_without_market_observations"] == 2
    assert report["by_discovery_source"]["ONCHAIN_LISTENER"]["mints_seen"] == 1
    assert report["by_discovery_source"]["LATEST BOOSTS"]["mints_seen"] == 1


def test_pending_window_is_not_mislabeled_as_non_rug():
    report = bi_outcome_labels.build_report(
        [
            observation("MintE", 0, 1.0, 10000),
            observation("MintE", 6, 0.95, 9500),
            observation("MintE", 12, 0.96, 9600),
        ],
        [event("MintE", "LATEST PROFILES")],
        now=BASE + timedelta(hours=13),
        horizon_hours=24,
        price_drop_pct=90,
        liquidity_drop_pct=80,
        max_gap_seconds=3600,
    )

    assert report["labels"][0]["label_status"] == "PENDING_24H_WINDOW"
    assert report["labels"][0]["label"] is None


def test_each_mint_is_labeled_once_and_sample_threshold_is_reported():
    report = bi_outcome_labels.build_report(
        [
            observation("MintF", 0, 1.0, 10000),
            observation("MintF", 1, 0.01, 1000),
            observation("MintF", 2, 0.02, 1200),
        ],
        [
            event("MintF", "LATEST PROFILES"),
            event("MintF", "LATEST BOOSTS"),
        ],
        now=BASE + timedelta(hours=3),
        horizon_hours=24,
    )

    assert len(report["labels"]) == 1
    assert set(report["labels"][0]["discovery_sources"]) == {
        "LATEST PROFILES", "LATEST BOOSTS"
    }
    assert report["by_discovery_source"]["LATEST PROFILES"]["sample_status"] == (
        "INSUFFICIENT_SAMPLE"
    )
