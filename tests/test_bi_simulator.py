import json
from datetime import datetime, timedelta, timezone

import pytest

from agents import bi_simulator
from agents import paper_trader


MINT = "So11111111111111111111111111111111111111112"
START = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


def history_record(price=0.001, at=None):
    at = at or START
    return {
        "first_seen_at": (at - timedelta(minutes=1)).isoformat(),
        "first_market_observation_at": at.isoformat(),
        "first_market_price_usd": price,
        "first_market_price_timestamp_quality": "PROVIDER",
        "first_market_liquidity_usd": 50_000,
        "first_market_pair_address": "TEST_PAIR",
        "first_market_source": "dexscreener",
        "first_market_price_context": "FIRST_CYCLE_AFTER_DISCOVERY",
        "bi_tracking_origin": "DISCOVERED_AFTER_BI_ENABLEMENT",
        "symbol": "TEST",
    }


def snapshot(price, at, mint=MINT):
    return {
        "mint": mint,
        "price_usd": price,
        "observed_at": at.isoformat(),
        "price_timestamp_quality": "PROVIDER",
        "pair_address": "TEST_PAIR",
        "source": "dexscreener",
        "liquidity_usd": 50_000,
        "market_cap_usd": 150_000,
    }


def ohlcv_candle(close, opened_at=START, mint=MINT, pool="TEST_PAIR"):
    close_at = opened_at + timedelta(minutes=5)
    return {
        "schema_version": 1,
        "source": "geckoterminal",
        "chain": "solana",
        "mint": mint,
        "pool_address": pool,
        "timeframe": "minute",
        "aggregate": 5,
        "timestamp": int(opened_at.timestamp()),
        "candle_open_at": opened_at.isoformat(),
        "open": 1.0,
        "high": max(1.0, close),
        "low": min(1.0, close),
        "close": close,
        "volume_usd": 1000.0,
        "volume_token": None,
        "source_observed_at": close_at.isoformat(),
    }


def test_buy_and_hold_includes_both_side_costs():
    result = bi_simulator.simulate_buy_and_hold(
        1.0, 1.5, initial_capital=40.0
    )

    assert result["status"] == "SIMULATED"
    assert result["entry_fee_usd"] > 0
    assert result["exit_fee_usd"] > 0
    assert result["total_fees_usd"] == pytest.approx(
        result["entry_fee_usd"] + result["exit_fee_usd"]
    )
    assert result["realized_pnl_usd"] > 0
    assert result["return_pct"] > 0
    assert result["live_execution"] is False
    assert result["orders_submitted"] == 0


def test_simulate_token_uses_first_observed_price_and_cycle_end():
    record = history_record(0.001)
    observations = [
        snapshot(0.001, START),
        snapshot(0.0015, START + timedelta(minutes=5)),
        snapshot(0.002, START + timedelta(minutes=10)),
    ]

    result = bi_simulator.simulate_token(MINT, record, observations)

    assert result["status"] == "SIMULATED"
    assert result["entry"]["price_usd"] == 0.001
    assert result["period_end"]["price_usd"] == 0.002
    assert result["observation_count"] == 3
    assert result["buy_and_hold"]["return_pct"] > 0
    assert result["data_quality"]["intrabar_sequence_known"] is False


def test_paper_simulation_uses_existing_engine_and_closes_cycle_end():
    record = history_record(1.0)
    observations = [
        snapshot(1.0, START),
        snapshot(1.01, START + timedelta(minutes=5)),
    ]

    result = bi_simulator.simulate_token(MINT, record, observations)
    paper = result["paper_rules"]

    assert paper["status"] == "SIMULATED"
    assert paper["engine"] == "agents.paper_trader.process_cycle"
    assert paper["exit_reason"] == "CYCLE_END"
    assert paper["notional_usd"] < (
        paper_trader.INITIAL_CAPITAL
        * paper_trader.MAX_TOTAL_EXPOSURE_PCT / 100
    )
    assert paper["entry_fee_usd"] > 0
    assert paper["exit_fee_usd"] > 0
    assert paper["final_equity_usd"] == pytest.approx(
        paper_trader.INITIAL_CAPITAL + paper["realized_pnl_usd"]
    )
    assert paper["live_execution"] is False


def test_paper_simulation_detects_stop_loss():
    record = history_record(1.0)
    state = paper_trader.create_initial_state(now=START)

    # Reproduce the PAPER engine's exact stop reference after entry sizing.
    candidate = {
        "mint": MINT,
        "symbol": "TEST",
        "strategy": "TEST",
        "execution_status": "SIMULATION_APPROVED",
        "simulation_approved": True,
        "live_execution": False,
        "order_submitted": False,
        "market_data": {},
    }
    state, summary = paper_trader.process_cycle(
        [candidate],
        state=state,
        quotes={
            MINT: {
                "price_usd": 1.0,
                "price_observed_at": START.isoformat(),
                "price_timestamp_quality": "PROVIDER",
                "liquidity_usd": 50_000,
            }
        },
        now=START,
        require_grok=False,
    )
    assert summary["entries_opened"]

    stop_price = state["positions"][MINT]["stop_loss_price"]
    observations = [
        snapshot(1.0, START),
        snapshot(
            stop_price * 0.99,
            START + timedelta(minutes=1),
        ),
    ]

    result = bi_simulator.simulate_token(MINT, record, observations)

    assert result["paper_rules"]["exit_reason"] == "STOP_LOSS"
    assert result["paper_rules"]["realized_pnl_usd"] < 0


def test_paper_simulation_detects_take_profit():
    record = history_record(1.0)
    state = paper_trader.create_initial_state(now=START)
    candidate = {
        "mint": MINT,
        "symbol": "TEST",
        "strategy": "TEST",
        "execution_status": "SIMULATION_APPROVED",
        "simulation_approved": True,
        "live_execution": False,
        "order_submitted": False,
        "market_data": {},
    }
    state, summary = paper_trader.process_cycle(
        [candidate],
        state=state,
        quotes={
            MINT: {
                "price_usd": 1.0,
                "price_observed_at": START.isoformat(),
                "price_timestamp_quality": "PROVIDER",
                "liquidity_usd": 50_000,
            }
        },
        now=START,
        require_grok=False,
    )
    assert summary["entries_opened"]

    target = state["positions"][MINT]["take_profit_price"]
    observations = [
        snapshot(1.0, START),
        snapshot(
            target * 1.01,
            START + timedelta(minutes=1),
        ),
    ]

    result = bi_simulator.simulate_token(MINT, record, observations)

    assert result["paper_rules"]["exit_reason"] == "TAKE_PROFIT"
    assert result["paper_rules"]["realized_pnl_usd"] > 0


def test_paper_simulation_detects_maximum_hold_time():
    record = history_record(1.0)
    observations = [
        snapshot(1.0, START),
        snapshot(1.0, START + timedelta(hours=25)),
    ]

    result = bi_simulator.simulate_token(MINT, record, observations)

    assert result["paper_rules"]["exit_reason"] == "MAX_HOLD_TIME"


def test_missing_first_price_does_not_invent_entry():
    record = {
        "first_seen_at": START.isoformat(),
        "symbol": "NO_PRICE",
    }

    result = bi_simulator.simulate_token(
        MINT,
        record,
        [snapshot(0.001, START + timedelta(minutes=1))],
    )

    assert result["status"] == "MISSING_FIRST_MARKET_PRICE"
    assert result["buy_and_hold"]["status"] == "MISSING_FIRST_MARKET_PRICE"


def test_single_observation_does_not_fabricate_exit():
    record = history_record(0.001)
    result = bi_simulator.simulate_token(
        MINT,
        record,
        [snapshot(0.001, START)],
    )

    assert result["status"] == "INSUFFICIENT_FOLLOWUP_DATA"
    assert (
        result["paper_rules"]["status"]
        == "INSUFFICIENT_FOLLOWUP_DATA"
    )


def test_generate_report_preserves_all_tokens_and_marks_missing_data(
    tmp_path,
):
    history_path = tmp_path / "scout_history.json"
    observations_path = tmp_path / "market_observations.jsonl"
    output_path = tmp_path / "bi_report.json"

    history_path.write_text(
        json.dumps({
            MINT: history_record(0.001),
            "NoPriceMint": {
                "first_seen_at": START.isoformat(),
            },
        }),
        encoding="utf-8",
    )
    observations_path.write_text(
        json.dumps(snapshot(0.001, START))
        + "\n"
        + json.dumps(snapshot(0.0011, START + timedelta(minutes=1)))
        + "\n",
        encoding="utf-8",
    )

    report = bi_simulator.generate_bi_report(
        history_path=history_path,
        observations_path=observations_path,
        output_path=output_path,
    )

    saved = json.loads(output_path.read_text(encoding="utf-8"))

    assert report["summary"]["tokens_total"] == 2
    assert saved["summary"]["tokens_total"] == 2
    assert saved["tokens"][0]["status"] == "SIMULATED"
    assert saved["tokens"][1]["status"] == "MISSING_FIRST_MARKET_PRICE"
    assert saved["live_execution"] is False
    assert saved["orders_submitted"] == 0


def test_observation_loader_ignores_invalid_and_malformed_rows(tmp_path):
    path = tmp_path / "observations.jsonl"
    rows = [
        json.dumps(snapshot(0.001, START)),
        '{"invalid-json"',
        json.dumps(snapshot(float("nan"), START)),
        json.dumps(snapshot(0, START)),
    ]
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")

    observations = bi_simulator.load_market_observations(path)

    assert len(observations) == 1
    assert observations[0]["price_usd"] == 0.001

def test_ohlcv_loader_uses_completed_candle_close_and_rejects_bad_rows(
    tmp_path,
):
    path = tmp_path / "market_ohlcv.jsonl"
    valid = ohlcv_candle(1.25)

    incomplete = ohlcv_candle(1.30)
    incomplete["source_observed_at"] = (
        START + timedelta(minutes=4)
    ).isoformat()

    invalid_ohlc = ohlcv_candle(1.40)
    invalid_ohlc["high"] = 0.9

    path.write_text(
        "\n".join(
            json.dumps(item)
            for item in (
                valid,
                valid,
                incomplete,
                invalid_ohlc,
                {"not": "a candle"},
            )
        ) + "\n",
        encoding="utf-8",
    )

    observations = bi_simulator.load_ohlcv_observations(path)

    assert len(observations) == 1
    item = observations[0]
    assert item["price_usd"] == 1.25
    assert item["observation_type"] == "OHLCV_CLOSE"
    assert item["observed_at"] == (
        START + timedelta(minutes=5)
    ).isoformat()
    assert item["source_observed_at"] == item["observed_at"]
    assert item["candle_open_at"] == START.isoformat()


def test_ohlcv_loader_prefers_latest_final_duplicate_version(tmp_path):
    path = tmp_path / "market_ohlcv.jsonl"
    close_at = START + timedelta(minutes=5)

    older = ohlcv_candle(1.25)
    older["source_observed_at"] = (
        close_at + timedelta(minutes=2)
    ).isoformat()

    newer = ohlcv_candle(1.35)
    newer["source_observed_at"] = (
        close_at + timedelta(minutes=10)
    ).isoformat()

    same_observation_time = ohlcv_candle(1.40)
    same_observation_time["source_observed_at"] = (
        newer["source_observed_at"]
    )

    provisional = ohlcv_candle(1.50)
    provisional["source_observed_at"] = (
        close_at - timedelta(seconds=1)
    ).isoformat()

    path.write_text(
        "\n".join(
            json.dumps(item)
            for item in (
                newer,
                older,
                same_observation_time,
                provisional,
            )
        ) + "\n",
        encoding="utf-8",
    )

    observations = bi_simulator.load_ohlcv_observations(path)

    assert len(observations) == 1
    assert observations[0]["price_usd"] == 1.40
    assert observations[0]["source_observed_at"] == (
        newer["source_observed_at"]
    )
    assert observations[0]["_source_line"] == 3


def test_price_path_uses_matching_pool_and_snapshot_wins_timestamp_tie(
    tmp_path,
):
    record = history_record(1.0)
    candle_path = tmp_path / "market_ohlcv.jsonl"
    snapshot_path = tmp_path / "market_observations.jsonl"

    candles = [
        ohlcv_candle(1.10),
        ohlcv_candle(
            1.20,
            opened_at=START + timedelta(minutes=5),
        ),
        ohlcv_candle(
            9.00,
            opened_at=START + timedelta(minutes=10),
            pool="DIFFERENT_POOL",
        ),
    ]
    candle_path.write_text(
        "\n".join(json.dumps(item) for item in candles) + "\n",
        encoding="utf-8",
    )
    snapshot_path.write_text(
        json.dumps(
            snapshot(
                1.15,
                START + timedelta(minutes=5),
            )
        ) + "\n",
        encoding="utf-8",
    )

    observations = bi_simulator.load_combined_market_observations(
        snapshot_path,
        candle_path,
    )
    path, error = bi_simulator._build_price_path(
        MINT,
        record,
        observations,
    )

    assert error is None
    assert len(path) == 3
    assert path[1]["price_usd"] == 1.15
    assert path[1]["source"] == "dexscreener"
    assert path[2]["price_usd"] == 1.20
    assert path[2]["observation_type"] == "OHLCV_CLOSE"


def test_simulation_reports_ohlcv_resolution_and_intrabar_limit(
    tmp_path,
):
    record = history_record(1.0)
    candle_path = tmp_path / "market_ohlcv.jsonl"
    candle_path.write_text(
        json.dumps(ohlcv_candle(1.01)) + "\n",
        encoding="utf-8",
    )

    observations = bi_simulator.load_ohlcv_observations(candle_path)
    result = bi_simulator.simulate_token(
        MINT,
        record,
        observations,
    )

    assert result["status"] == "SIMULATED"
    quality = result["data_quality"]
    assert quality["resolution"] == "OHLCV_CANDLE_CLOSES"
    assert quality["ohlcv_candle_count"] == 1
    assert quality["ohlcv_timeframes"] == ["minute-5"]
    assert quality["ohlcv_price_field"] == "CLOSE"
    assert quality["intrabar_sequence_known"] is False
    assert quality["intrabar_sl_tp_detection"] == (
        "NOT_MODELED_CLOSE_ONLY"
    )
    assert quality["ohlcv_high_low_used_for_execution"] is False

def test_price_path_ignores_snapshots_from_different_pools():
    record = history_record()

    matching = snapshot(
        1.10,
        START + timedelta(minutes=5),
    )
    different = snapshot(
        9.90,
        START + timedelta(minutes=10),
    )
    different["pair_address"] = "DIFFERENT_POOL"

    path, error = bi_simulator._build_price_path(
        MINT,
        record,
        [matching, different],
    )

    assert error is None
    assert len(path) == 2
    assert path[-1]["price_usd"] == 1.10
    assert path[-1]["pair_address"] == "TEST_PAIR"


def test_price_path_does_not_use_last_pool_as_first_pool_fallback():
    record = history_record()
    record.pop("first_market_pair_address")
    record["last_pair_address"] = "TEST_PAIR"

    path, error = bi_simulator._build_price_path(
        MINT,
        record,
        [
            snapshot(
                1.10,
                START + timedelta(minutes=5),
            )
        ],
    )

    assert path is None
    assert error == "MISSING_FIRST_MARKET_POOL"


def test_price_path_ignores_snapshots_without_pool_identity():
    record = history_record()
    item = snapshot(
        1.10,
        START + timedelta(minutes=5),
    )
    item.pop("pair_address")

    path, error = bi_simulator._build_price_path(
        MINT,
        record,
        [item],
    )

    assert error is None
    assert len(path) == 1




def test_temporal_coverage_accepts_five_minute_intervals():
    path = [
        {"_observed_datetime": START + timedelta(minutes=5 * index)}
        for index in range(289)
    ]

    quality = bi_simulator._measure_temporal_coverage(path)

    assert quality["observation_count"] == 289
    assert quality["interval_count"] == 288
    assert quality["max_gap_seconds"] == 300.0
    assert quality["gaps_over_reference_interval"] == 0
    assert quality["interval_coverage_ratio"] == 1.0
    assert quality["interval_coverage_complete"] is True


def test_temporal_coverage_flags_sparse_twenty_four_hour_interval():
    path = [
        {"_observed_datetime": START},
        {"_observed_datetime": START + timedelta(hours=24)},
    ]

    quality = bi_simulator._measure_temporal_coverage(path)

    assert quality["max_gap_seconds"] == 86400.0
    assert quality["gaps_over_reference_interval"] == 1
    assert quality["interval_coverage_ratio"] == pytest.approx(
        300 / 86400
    )
    assert quality["interval_coverage_complete"] is False


def test_path_through_horizon_stops_at_first_observation_after_target():
    path = [
        {
            "_observed_datetime": START + timedelta(minutes=5 * index),
            "price_usd": 1.0,
        }
        for index in range(300)
    ]

    window, reached, target = bi_simulator._path_through_horizon(
        path,
        24,
    )

    assert reached is True
    assert target == START + timedelta(hours=24)
    assert window[-1]["_observed_datetime"] == target
    assert len(window) == 289

def test_ohlcv_loader_classifies_zero_volume_as_empty_interval(
    tmp_path,
):
    path = tmp_path / "market_ohlcv.jsonl"

    empty = ohlcv_candle(1.25)
    empty["volume_usd"] = 0.0

    path.write_text(
        json.dumps(empty) + chr(10),
        encoding="utf-8",
    )

    observations = bi_simulator.load_ohlcv_observations(path)

    assert len(observations) == 1
    item = observations[0]

    assert item["volume_usd"] == 0.0
    assert item["observation_type"] == "OHLCV_EMPTY_INTERVAL"
    assert item["has_market_activity"] is False
    assert item["is_empty_interval"] is True


def test_empty_intervals_contribute_to_coverage_but_not_simulation(
    tmp_path,
):
    record = history_record(1.0)
    path = tmp_path / "market_ohlcv.jsonl"

    active = ohlcv_candle(1.02)

    empty = ohlcv_candle(
        1.02,
        opened_at=START + timedelta(minutes=5),
    )
    empty["volume_usd"] = 0.0

    path.write_text(
        chr(10).join(
            json.dumps(item)
            for item in (active, empty)
        ) + chr(10),
        encoding="utf-8",
    )

    observations = bi_simulator.load_ohlcv_observations(path)

    result = bi_simulator.simulate_token(
        MINT,
        record,
        observations,
    )

    assert result["status"] == "SIMULATED"

    assert result["observation_count"] == 2
    assert result["period_end"]["observed_at"] == (
        START + timedelta(minutes=5)
    ).isoformat()

    assert result["period_end"]["matches_cycle_end"] is False
    assert result["period_end"]["staleness_seconds_at_cycle_end"] == 300

    quality = result["data_quality"]

    assert quality["ohlcv_candle_count"] == 1
    assert quality["ohlcv_empty_interval_count"] == 1
    assert quality["empty_intervals_used_for_execution"] == 0
    assert quality["cycle_end"] == (
        START + timedelta(minutes=10)
    ).isoformat()

    assert quality["temporal_coverage"]["observation_count"] == 3
    assert quality["temporal_coverage"][
        "interval_coverage_complete"
    ] is True

    assert result["paper_rules"]["closed_at"] == (
        START + timedelta(minutes=5)
    ).isoformat()
    assert result["paper_rules"][
        "simulation_end_matches_cycle_end"
    ] is False
    assert result["buy_and_hold"]["exit_reference_at"] == (
        START + timedelta(minutes=5)
    ).isoformat()


def test_empty_only_ohlcv_followup_does_not_fabricate_exit(
    tmp_path,
):
    record = history_record(1.0)
    path = tmp_path / "market_ohlcv.jsonl"

    empty = ohlcv_candle(1.0)
    empty["volume_usd"] = 0.0

    path.write_text(
        json.dumps(empty) + chr(10),
        encoding="utf-8",
    )

    observations = bi_simulator.load_ohlcv_observations(path)

    result = bi_simulator.simulate_token(
        MINT,
        record,
        observations,
    )

    assert result["status"] == "INSUFFICIENT_FOLLOWUP_DATA"
    assert result["buy_and_hold"]["status"] == (
        "INSUFFICIENT_FOLLOWUP_DATA"
    )
    assert result["paper_rules"]["status"] == (
        "INSUFFICIENT_FOLLOWUP_DATA"
    )
