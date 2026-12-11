import json
from datetime import datetime, timezone

from agents import scout


def test_first_market_price_is_captured_only_once():
    record = {"first_seen_at": "2026-12-04T01:00:00+00:00"}

    first = {
        "price_usd": 0.001,
        "price_observed_at": "2026-12-04T01:01:00+00:00",
        "pair_address": "PairOne",
        "dex": "raydium",
    }
    second = {
        "price_usd": 0.002,
        "price_observed_at": "2026-12-04T01:05:00+00:00",
        "pair_address": "PairTwo",
        "dex": "orca",
    }

    assert scout.capture_first_market_observation(record, first)
    assert not scout.capture_first_market_observation(record, second)

    assert record["first_market_price_usd"] == 0.001
    assert record["first_market_observation_at"] == first["price_observed_at"]
    assert record["first_market_pair_address"] == "PairOne"


def test_first_market_price_rejects_invalid_or_missing_price():
    record = {}
    metrics = {
        "price_usd": 0,
        "price_observed_at": "2026-12-04T01:00:00+00:00",
        "pair_address": "PairOne",
    }

    assert not scout.capture_first_market_observation(record, metrics)
    assert "first_market_price_usd" not in record


def test_main_records_first_price_and_rejected_strategy(
    tmp_path, monkeypatch
):
    now = datetime.now(timezone.utc)
    mint = "BICaptureRejectedMint123"

    history_file = tmp_path / "scout_history.json"
    candidates_file = tmp_path / "scout_candidates.json"
    observations_file = tmp_path / "market_observations.jsonl"
    evaluations_file = tmp_path / "scout_evaluations.jsonl"

    monkeypatch.setattr(scout, "SCOUT_DATA_DIR", tmp_path)
    monkeypatch.setattr(scout, "SCOUT_HISTORY_FILE", history_file)
    monkeypatch.setattr(scout, "SCOUT_OUTPUT_FILE", candidates_file)
    monkeypatch.setattr(
        scout, "SCOUT_MARKET_OBSERVATIONS_FILE", observations_file
    )
    monkeypatch.setattr(
        scout, "SCOUT_EVALUATIONS_FILE", evaluations_file
    )

    monkeypatch.setattr(
        scout, "STRATEGIES", {
            "TEST": {
                "min_age_hours": 0.25,
                "max_age_hours": 24,
                "min_liquidity_usd": 100_000,
                "min_volume_1h_usd": 100_000,
                "min_market_cap_usd": 100_000,
                "max_market_cap_usd": 500_000,
                "min_price_change_1h": -10,
                "max_price_change_1h": 10,
            }
        }
    )
    monkeypatch.setattr(
        scout,
        "discover_tokens",
        lambda: {mint: {"LATEST PROFILES"}},
    )

    pair = {
        "chainId": "solana",
        "baseToken": {
            "address": mint,
            "name": "BI Capture Rejected",
            "symbol": "BICR",
        },
        "pairAddress": "BICapturePair123",
        "pairCreatedAt": (now.timestamp() - 5 * 3600) * 1000,
        "marketCap": 10_000,
        "priceUsd": "0.0005",
        "liquidity": {"usd": 1_000},
        "volume": {"h1": 5_000},
        "priceChange": {"h1": 1},
        "txns": {"h1": {"buys": 10, "sells": 10}},
        "dexId": "test-dex",
        "url": "https://example.invalid",
    }

    monkeypatch.setattr(
        scout, "fetch_pairs", lambda addresses: [pair]
    )

    scout.main()

    history = json.loads(history_file.read_text(encoding="utf-8"))
    record = history[mint]

    assert record["first_seen_at"]
    assert record["first_market_price_usd"] == 0.0005
    assert record["first_market_pair_address"] == "BICapturePair123"
    assert record["first_market_source"] == "dexscreener"
    assert record["first_market_price_context"] == (
        "FIRST_CYCLE_AFTER_DISCOVERY"
    )
    assert record["bi_tracking_origin"] == (
        "DISCOVERED_AFTER_BI_ENABLEMENT"
    )
    assert record["last_pair_status"] == "FOUND"

    events = [
        json.loads(line)
        for line in evaluations_file.read_text(encoding="utf-8").splitlines()
    ]
    evaluations = [
        event for event in events
        if event["event_type"] == "SCOUT_STRATEGY_EVALUATION"
    ]

    assert len(evaluations) == 1
    assert evaluations[0]["mint"] == mint
    assert evaluations[0]["status"] == "REJECTED"
    assert evaluations[0]["price_usd"] == 0.0005
    assert evaluations[0]["first_market_price_usd"] == 0.0005
    assert evaluations[0]["first_market_pair_address"] == "BICapturePair123"
    assert evaluations[0]["first_market_price_context"] == (
        "FIRST_CYCLE_AFTER_DISCOVERY"
    )
    assert evaluations[0]["bi_tracking_origin"] == (
        "DISCOVERED_AFTER_BI_ENABLEMENT"
    )
    assert any("liquidity" in reason for reason in evaluations[0]["reasons"])


def test_main_archives_token_when_no_pair_is_available(
    tmp_path, monkeypatch
):
    mint = "BICaptureNoPairMint123"
    history_file = tmp_path / "scout_history.json"
    candidates_file = tmp_path / "scout_candidates.json"
    evaluations_file = tmp_path / "scout_evaluations.jsonl"

    monkeypatch.setattr(scout, "SCOUT_DATA_DIR", tmp_path)
    monkeypatch.setattr(scout, "SCOUT_HISTORY_FILE", history_file)
    monkeypatch.setattr(scout, "SCOUT_OUTPUT_FILE", candidates_file)
    monkeypatch.setattr(
        scout, "SCOUT_MARKET_OBSERVATIONS_FILE",
        tmp_path / "market_observations.jsonl",
    )
    monkeypatch.setattr(
        scout, "SCOUT_EVALUATIONS_FILE", evaluations_file
    )
    monkeypatch.setattr(
        scout, "discover_tokens",
        lambda: {mint: {"ONCHAIN_LISTENER"}},
    )
    monkeypatch.setattr(scout, "fetch_pairs", lambda addresses: [])

    scout.main()

    history = json.loads(history_file.read_text(encoding="utf-8"))
    record = history[mint]

    assert record["first_seen_at"]
    assert record["last_pair_status"] == "NOT_FOUND"
    assert "first_market_price_usd" not in record

    events = [
        json.loads(line)
        for line in evaluations_file.read_text(encoding="utf-8").splitlines()
    ]
    assert len(events) == 1
    assert events[0]["event_type"] == "SCOUT_PAIR_NOT_FOUND"
    assert events[0]["status"] == "NOT_EVALUABLE"
    assert events[0]["mint"] == mint


def test_capture_first_market_observation_labels_legacy_baseline():
    record = {
        "first_seen_at": "2026-12-03T10:00:00+00:00",
        "bi_tracking_origin": "PREEXISTING_AT_BI_ENABLEMENT",
    }
    metrics = {
        "price_usd": 0.0042,
        "price_observed_at": "2026-12-04T08:30:00+00:00",
        "pair_address": "LegacyBaselinePair",
        "dex": "raydium",
    }

    assert scout.capture_first_market_observation(record, metrics)
    assert record["first_market_price_usd"] == 0.0042
    assert record["first_market_price_context"] == (
        "BASELINE_AFTER_BI_ENABLEMENT"
    )
    assert record["first_market_observation_at"] > record["first_seen_at"]


def test_main_marks_preexisting_token_as_baseline(
    tmp_path, monkeypatch
):
    now = datetime.now(timezone.utc)
    mint = "PreexistingBIMint123"

    history_file = tmp_path / "scout_history.json"
    history_file.write_text(
        json.dumps({
            mint: {
                "first_seen_at": "2026-12-03T10:00:00+00:00",
                "last_analyzed_at": None,
                "last_analyzed_metrics": None,
            }
        }),
        encoding="utf-8",
    )

    monkeypatch.setattr(scout, "SCOUT_DATA_DIR", tmp_path)
    monkeypatch.setattr(scout, "SCOUT_HISTORY_FILE", history_file)
    monkeypatch.setattr(
        scout, "SCOUT_OUTPUT_FILE", tmp_path / "scout_candidates.json"
    )
    monkeypatch.setattr(
        scout, "SCOUT_MARKET_OBSERVATIONS_FILE",
        tmp_path / "market_observations.jsonl",
    )
    monkeypatch.setattr(
        scout, "SCOUT_EVALUATIONS_FILE",
        tmp_path / "scout_evaluations.jsonl",
    )
    monkeypatch.setattr(
        scout, "discover_tokens",
        lambda: {mint: {"LATEST PROFILES"}},
    )
    monkeypatch.setattr(scout, "STRATEGIES", {})

    pair = {
        "chainId": "solana",
        "baseToken": {
            "address": mint,
            "name": "Preexisting BI Token",
            "symbol": "PREBI",
        },
        "pairAddress": "PreexistingBIPair",
        "pairCreatedAt": (now.timestamp() - 5 * 3600) * 1000,
        "marketCap": 100_000,
        "priceUsd": "0.0042",
        "liquidity": {"usd": 25_000},
        "volume": {"h1": 20_000},
        "priceChange": {"h1": 2},
        "txns": {"h1": {"buys": 10, "sells": 8}},
        "dexId": "test-dex",
        "url": "https://example.invalid",
    }
    monkeypatch.setattr(
        scout, "fetch_pairs", lambda addresses: [pair]
    )

    scout.main()

    saved = json.loads(history_file.read_text(encoding="utf-8"))
    record = saved[mint]

    assert record["first_seen_at"] == "2026-12-03T10:00:00+00:00"
    assert record["bi_tracking_origin"] == (
        "PREEXISTING_AT_BI_ENABLEMENT"
    )
    assert record["first_market_price_usd"] == 0.0042
    assert record["first_market_price_context"] == (
        "BASELINE_AFTER_BI_ENABLEMENT"
    )
    assert record["first_market_observation_at"] > record["first_seen_at"]
