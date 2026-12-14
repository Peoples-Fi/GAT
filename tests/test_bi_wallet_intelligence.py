import json
from datetime import datetime, timedelta, timezone

import pytest

from agents import bi_wallet_intelligence


MINT = "So11111111111111111111111111111111111111112"
WALLET_A = "11111111111111111111111111111111"
WALLET_B = "Vote111111111111111111111111111111111111111"
FUNDER = "SysvarRent111111111111111111111111111111111"
START = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
PAIR = "TEST_PAIR"


def _stamp(minutes):
    return (START + timedelta(minutes=minutes)).isoformat()


def _snapshot(price, minutes, pair=PAIR):
    return {
        "mint": MINT,
        "pair_address": pair,
        "price_usd": price,
        "observed_at": _stamp(minutes),
        "source": "test",
    }


def _write_inputs(tmp_path, *, completed_minutes=5, prices=None, wallet=None):
    wallet_path = tmp_path / "wallet_intelligence_report.json"
    history_path = tmp_path / "scout_history.json"
    observations_path = tmp_path / "market_observations.jsonl"
    output_path = tmp_path / "bi_wallet_signal_report.json"

    completed_at = _stamp(completed_minutes)
    wallet_token = wallet or {
        "mint": MINT,
        "symbol": "TEST",
        "status": "COMPLETED",
        "observed_at": _stamp(0),
        "completed_at": completed_at,
        "coverage": {
            "transaction_history": "RETURNED",
            "dex_swaps": "AVAILABLE",
            "creator_history": "AVAILABLE",
        },
        "early_wallets": [
            {
                "wallet": WALLET_A,
                "first_observed_at": _stamp(1),
                "signature": "early-a",
            },
            {
                "wallet": WALLET_B,
                "first_observed_at": _stamp(2),
                "signature": "early-b",
            },
        ],
        "dex_swaps": {
            "status": "AVAILABLE",
            "transactions": [
                {
                    "signature": "buy-before",
                    "block_time": _stamp(3),
                    "direction": "BUY",
                    "trader_wallet": WALLET_A,
                },
                {
                    "signature": "sell-after",
                    "block_time": _stamp(6),
                    "direction": "SELL",
                    "trader_wallet": WALLET_B,
                },
            ],
        },
        "creator": {
            "address": "Creator11111111111111111111111111111111111",
            "status": "IDENTIFIED",
            "created_at": _stamp(1),
        },
        "creator_history": {
            "creator": "Creator11111111111111111111111111111111111",
            "status": "AVAILABLE",
            "launches": [
                {
                    "mint": WALLET_A,
                    "created_at": (START - timedelta(days=1)).isoformat(),
                },
                {
                    "mint": MINT,
                    "created_at": _stamp(1),
                },
                {
                    "mint": WALLET_B,
                    "created_at": _stamp(2),
                },
            ],
        },
        "shared_funders": [
            {
                "funder": FUNDER,
                "wallets": [WALLET_A, WALLET_B],
                "wallet_count": 2,
            },
        ],
    }
    wallet_path.write_text(
        json.dumps({
            "schema_version": 1,
            "generated_at": completed_at,
            "completed_at": completed_at,
            "tokens": [wallet_token],
        }),
        encoding="utf-8",
    )
    history_path.write_text(
        json.dumps({
            MINT: {
                "first_market_price_usd": 1.0,
                "first_market_observation_at": _stamp(0),
                "first_market_pair_address": PAIR,
                "first_market_source": "dexscreener",
                "symbol": "TEST",
            },
        }),
        encoding="utf-8",
    )

    observations = []
    for item in (prices or [(5, 1.0), (10, 0.95), (20, 1.10)]):
        minutes, price = item[:2]
        pair = item[2] if len(item) > 2 else PAIR
        observations.append(_snapshot(price, minutes, pair))
    observations_path.write_text(
        "".join(json.dumps(item) + "\n" for item in observations),
        encoding="utf-8",
    )
    return wallet_path, history_path, observations_path, output_path


def _generate(paths):
    return bi_wallet_intelligence.generate_wallet_signal_report(
        wallet_report_path=paths[0],
        history_path=paths[1],
        observations_path=paths[2],
        ohlcv_path=paths[2].parent / "missing_ohlcv.jsonl",
        output_path=paths[3],
        signal_history_path=paths[3].parent / "signal_history.jsonl",
    )


def test_wallet_signal_bi_uses_collection_time_and_net_costs(tmp_path):
    paths = _write_inputs(tmp_path)
    report = _generate(paths)

    token = report["tokens"][0]
    assert token["market_anchor"]["status"] == "AVAILABLE"
    assert token["market_anchor"]["observed_at"] == _stamp(5)
    assert token["market_anchor"]["price_usd"] == 1.0

    signal_types = {item["type"] for item in token["signals"]}
    assert signal_types == {
        "EARLY_TOKEN_BALANCE_INCREASE",
        "PARSED_DEX_NET_BUY_PRESSURE",
        "CREATOR_PRIOR_PUMPFUN_LAUNCHES",
        "SHARED_INCOMING_SOL_FUNDER",
    }

    dex_signal = next(
        item for item in token["signals"]
        if item["type"] == "PARSED_DEX_NET_BUY_PRESSURE"
    )
    assert dex_signal["buy_count"] == 1
    assert dex_signal["sell_count"] == 0

    five_minute = token["outcomes"]["5m"]
    assert five_minute["status"] == "SIMULATED"
    assert five_minute["exit_observed_at"] == _stamp(10)
    assert five_minute["gross_price_change_pct"] < 0
    assert five_minute["net_return_pct"] < five_minute["gross_price_change_pct"]
    assert five_minute["total_fees_usd"] > 0
    assert five_minute["live_execution"] is False
    assert five_minute["orders_submitted"] == 0

    fifteen_minute = token["outcomes"]["15m"]
    assert fifteen_minute["status"] == "SIMULATED"
    assert fifteen_minute["exit_observed_at"] == _stamp(20)
    assert fifteen_minute["net_return_pct"] > 0

    early_summary = report["by_signal"]["EARLY_TOKEN_BALANCE_INCREASE"]
    assert early_summary["direction"] == "BULLISH_CANDIDATE"
    assert early_summary["horizons"]["5m"]["false_positives"] == 1
    assert early_summary["horizons"]["15m"]["false_positives"] == 0

    creator_summary = report["by_signal"]["CREATOR_PRIOR_PUMPFUN_LAUNCHES"]
    assert creator_summary["horizons"]["5m"]["false_positives"] is None
    creator_signal = next(
        item for item in token["signals"]
        if item["type"] == "CREATOR_PRIOR_PUMPFUN_LAUNCHES"
    )
    assert creator_signal["prior_launches_observed"] == 1

    assert report["assumptions"]["signal_availability_timestamp"].startswith(
        "wallet_intelligence token completed_at"
    )
    assert report["assumptions"]["commission_rate_per_side"] > 0
    assert report["assumptions"]["slippage_bps_per_side"] > 0
    assert report["live_execution"] is False
    assert report["orders_submitted"] == 0

    saved = json.loads(paths[3].read_text(encoding="utf-8"))
    assert saved["summary"]["tokens_total"] == 1


def test_wallet_signal_bi_marks_stale_market_anchor_without_fabricating_returns(
    tmp_path,
):
    paths = _write_inputs(
        tmp_path,
        completed_minutes=20,
        prices=[(5, 1.0)],
    )
    report = _generate(paths)
    token = report["tokens"][0]

    assert token["market_anchor"]["status"] == (
        "STALE_MARKET_PRICE_AT_SIGNAL_TIME"
    )
    assert token["outcomes"]["5m"]["status"] == (
        "STALE_MARKET_PRICE_AT_SIGNAL_TIME"
    )
    assert token["outcomes"]["24h"]["status"] == (
        "STALE_MARKET_PRICE_AT_SIGNAL_TIME"
    )


def test_wallet_signal_bi_ignores_other_pool_prices(tmp_path):
    paths = _write_inputs(
        tmp_path,
        prices=[
            (5, 1.0, PAIR),
            (10, 9.0, "OTHER_POOL"),
            (20, 10.0, "OTHER_POOL"),
        ],
    )
    report = _generate(paths)
    token = report["tokens"][0]

    assert token["market_anchor"]["status"] == "AVAILABLE"
    assert token["outcomes"]["5m"]["status"] == (
        "INSUFFICIENT_FOLLOWUP_DATA"
    )


def test_wallet_signal_bi_does_not_treat_old_chain_events_as_available_early(
    tmp_path,
):
    paths = _write_inputs(tmp_path)
    wallet_data = json.loads(paths[0].read_text(encoding="utf-8"))
    wallet_data["tokens"][0]["early_wallets"].append({
        "wallet": "Stake11111111111111111111111111111111111111",
        "first_observed_at": _stamp(99),
    })
    wallet_data["tokens"][0]["dex_swaps"]["transactions"].append({
        "signature": "future-buy",
        "block_time": _stamp(99),
        "direction": "BUY",
        "trader_wallet": WALLET_B,
    })
    paths[0].write_text(json.dumps(wallet_data), encoding="utf-8")

    report = _generate(paths)
    token = report["tokens"][0]
    early = next(
        item for item in token["signals"]
        if item["type"] == "EARLY_TOKEN_BALANCE_INCREASE"
    )
    dex = next(
        item for item in token["signals"]
        if item["type"] == "PARSED_DEX_NET_BUY_PRESSURE"
    )
    assert early["wallet_count"] == 2
    assert dex["buy_count"] == 1


def test_wallet_signal_bi_reports_missing_market_anchor(tmp_path):
    paths = _write_inputs(tmp_path)
    history = json.loads(paths[1].read_text(encoding="utf-8"))
    history[MINT]["first_market_price_usd"] = None
    paths[1].write_text(json.dumps(history), encoding="utf-8")

    report = _generate(paths)
    token = report["tokens"][0]
    assert token["market_anchor"]["status"] == "MISSING_FIRST_MARKET_PRICE"
    assert all(
        outcome["status"] == "MISSING_FIRST_MARKET_PRICE"
        for outcome in token["outcomes"].values()
    )


def test_wallet_signal_bi_handles_missing_wallet_report(tmp_path):
    report = bi_wallet_intelligence.generate_wallet_signal_report(
        wallet_report_path=tmp_path / "absent.json",
        history_path=tmp_path / "history.json",
        observations_path=tmp_path / "observations.jsonl",
        ohlcv_path=tmp_path / "ohlcv.jsonl",
        output_path=tmp_path / "report.json",
    )
    assert report["status"] == "MISSING_WALLET_REPORT"
    assert report["tokens"] == []


def test_wallet_signal_bi_handles_missing_collection_timestamp_in_summary(
    tmp_path,
):
    paths = _write_inputs(tmp_path)
    wallet_data = json.loads(paths[0].read_text(encoding="utf-8"))
    wallet_data["generated_at"] = None
    wallet_data["completed_at"] = None
    wallet_data["tokens"][0]["observed_at"] = None
    wallet_data["tokens"][0]["completed_at"] = None
    paths[0].write_text(json.dumps(wallet_data), encoding="utf-8")

    report = _generate(paths)
    assert report["tokens"][0]["status"] == (
        "MISSING_WALLET_COLLECTION_TIMESTAMP"
    )
    assert report["summary"]["tokens_with_market_anchor"] == 0


def test_wallet_signal_bi_does_not_use_after_collection_ohlcv_as_entry(
    tmp_path,
):
    collected_at = START + timedelta(minutes=5)
    history_record = {
        "first_market_price_usd": 1.0,
        "first_market_observation_at": _stamp(0),
        "first_market_pair_address": PAIR,
    }
    observations = [
        {
            "mint": MINT,
            "pool_address": PAIR,
            "observation_type": "OHLCV_CLOSE",
            "price_usd": 1.5,
            "observed_at": _stamp(5),
            "source_observed_at": _stamp(6),
        },
    ]

    anchor, status = bi_wallet_intelligence._market_anchor(
        MINT, history_record, observations, collected_at
    )

    assert status["status"] == "AVAILABLE"
    assert anchor["entry"]["price_usd"] == 1.0
    assert anchor["entry_staleness_seconds"] == 300.0


def test_wallet_signal_bi_persists_and_updates_repeated_mint_samples(
    tmp_path,
):
    paths = _write_inputs(tmp_path)
    first_report = _generate(paths)
    assert first_report["summary"]["tokens_total"] == 1

    wallet_data = json.loads(paths[0].read_text(encoding="utf-8"))
    wallet_data["completed_at"] = _stamp(20)
    wallet_data["tokens"][0]["completed_at"] = _stamp(20)
    paths[0].write_text(json.dumps(wallet_data), encoding="utf-8")

    observations = [
        _snapshot(1.0, 5),
        _snapshot(0.95, 10),
        _snapshot(1.10, 20),
        _snapshot(1.15, 25),
        _snapshot(1.20, 35),
    ]
    paths[2].write_text(
        "".join(json.dumps(item) + "\n" for item in observations),
        encoding="utf-8",
    )

    second_report = _generate(paths)
    assert second_report["summary"]["tokens_total"] == 2
    assert second_report["summary"]["unique_mints"] == 1
    assert {
        row["wallet_collection_at"] for row in second_report["tokens"]
    } == {_stamp(5), _stamp(20)}
    latest = next(
        row for row in second_report["tokens"]
        if row["wallet_collection_at"] == _stamp(20)
    )
    assert latest["outcomes"]["5m"]["status"] == "SIMULATED"

    repeated_report = _generate(paths)
    assert repeated_report["summary"]["tokens_total"] == 2
    stored = (paths[3].parent / "signal_history.jsonl").read_text(
        encoding="utf-8"
    ).splitlines()
    assert len(stored) == 2


def test_wallet_signal_bi_rejects_invalid_wallet_report_schema(tmp_path):
    paths = _write_inputs(tmp_path)
    paths[0].write_text(json.dumps({"schema_version": 2, "tokens": []}))
    with pytest.raises(ValueError, match="schema is invalid"):
        _generate(paths)


def _sample(mint, collected_at, return_pct, signal=True):
    return {
        "mint": mint,
        "wallet_collection_at": collected_at,
        "signals": (
            [{"type": "EARLY_TOKEN_BALANCE_INCREASE"}]
            if signal else []
        ),
        "outcomes": {
            "5m": {
                "status": "SIMULATED",
                "net_return_pct": return_pct,
            },
        },
    }


def test_first_sample_per_mint_excludes_correlated_repeated_collections():
    rows = [
        _sample("MINT_A", _stamp(20), -2.0),
        _sample("MINT_B", _stamp(5), 1.0, signal=False),
        _sample("MINT_A", _stamp(5), 3.0),
    ]

    selected = bi_wallet_intelligence._first_sample_per_mint(rows)

    assert len(selected) == 2
    assert {
        item["mint"]: item["outcomes"]["5m"]["net_return_pct"]
        for item in selected
    } == {
        "MINT_A": 3.0,
        "MINT_B": 1.0,
    }


def test_wilson_interval_and_independent_sample_thresholds():
    interval = bi_wallet_intelligence._wilson_interval_pct(50, 100)
    assert interval[0] == pytest.approx(40.4, abs=0.1)
    assert interval[1] == pytest.approx(59.6, abs=0.1)

    for count, expected in (
        (29, "INSUFFICIENT_INDEPENDENT_MINTS"),
        (30, "EXPLORATORY_ONLY"),
        (100, "MINIMUM_COUNT_FOR_MANUAL_REVIEW_REACHED"),
    ):
        rows = [
            _sample(f"MINT_{index}", _stamp(index), 1.0)
            for index in range(count)
        ]
        summary = bi_wallet_intelligence._performance_summary(
            rows, "5m", direction="BULLISH_CANDIDATE"
        )
        assert summary["evaluated"] == count
        assert summary["unique_mints_evaluated"] == count
        assert summary["sample_status"] == expected
        assert summary["favorable_rate_wilson_95_ci_pct"] is not None
        assert summary["false_positive_wilson_95_ci_pct"] is not None


def test_signal_metrics_use_first_mint_sample_and_compare_no_signal_baseline():
    rows = [
        _sample("MINT_A", _stamp(5), 2.0),
        _sample("MINT_A", _stamp(20), -3.0),
        _sample("MINT_B", _stamp(5), -1.0, signal=False),
    ]
    first_samples = bi_wallet_intelligence._first_sample_per_mint(rows)
    no_signal = [
        item for item in first_samples if not item["signals"]
    ]

    result = bi_wallet_intelligence._signal_aggregates(
        rows,
        first_samples,
        no_signal,
    )
    signal = result["EARLY_TOKEN_BALANCE_INCREASE"]

    assert signal["evaluation_samples_with_signal"] == 2
    assert signal["unique_mints_with_signal"] == 1
    assert signal["independent_first_sample_mints_with_signal"] == 1

    independent = signal["horizons"]["5m"]
    assert independent["evaluated"] == 1
    assert independent["favorable_after_costs"] == 1
    assert independent["false_positives"] == 0
    assert independent["comparison_vs_no_signal_first_sample"][
        "baseline_evaluated"
    ] == 1
    assert independent["comparison_vs_no_signal_first_sample"][
        "favorable_rate_delta_percentage_points"
    ] == 100.0

    repeated = signal["descriptive_repeated_sample_horizons"]["5m"]
    assert repeated["evaluated"] == 2
    assert repeated["unique_mints_evaluated"] == 1
    assert repeated["sample_status"] == (
        "DESCRIPTIVE_ONLY_NOT_INDEPENDENT"
    )
    assert "favorable_rate_wilson_95_ci_pct" not in repeated


def test_report_exposes_independent_cohort_and_repeated_sample_counts(tmp_path):
    paths = _write_inputs(tmp_path)
    report = _generate(paths)

    summary = report["summary"]
    assert summary["evaluation_samples_total"] == 1
    assert summary["independent_first_sample_mints"] == 1
    assert summary["first_sample_mints_with_signals"] == 1
    assert summary["baseline_all_tokens"]["5m"]["sample_unit"] == (
        "UNIQUE_MINT_FIRST_WALLET_COLLECTION"
    )
    assert summary["descriptive_repeated_sample_outcomes"]["5m"][
        "sample_unit"
    ] == "REPEATED_COLLECTION_SAMPLES_CORRELATED"

    signal = report["by_signal"]["EARLY_TOKEN_BALANCE_INCREASE"]
    assert signal["independent_first_sample_mints_with_signal"] == 1
    assert signal["horizons"]["5m"]["sample_status"] == (
        "INSUFFICIENT_INDEPENDENT_MINTS"
    )
