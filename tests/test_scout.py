import json
from datetime import datetime, timedelta, timezone

import agents.scout as scout


def sample_metrics():
    return {
        "age_hours": 5,
        "liquidity": 50_000,
        "volume_1h": 60_000,
        "market_cap": 150_000,
        "price_change_1h": 10,
        "buys_1h": 60,
        "sells_1h": 40,
    }


def sample_rules():
    return {
        "min_age_hours": 0.25,
        "max_age_hours": 24,
        "min_liquidity_usd": 15_000,
        "min_volume_1h_usd": 25_000,
        "min_market_cap_usd": 25_000,
        "max_market_cap_usd": 300_000,
        "min_price_change_1h": -60,
        "max_price_change_1h": 250,
    }


def test_load_history_returns_empty_when_file_missing(tmp_path, monkeypatch):
    history_file = tmp_path / "scout_history.json"
    monkeypatch.setattr(scout, "SCOUT_HISTORY_FILE", history_file)

    assert scout.load_scout_history() == {}


def test_save_and_load_history(tmp_path, monkeypatch):
    history_file = tmp_path / "scout_history.json"
    monkeypatch.setattr(scout, "SCOUT_HISTORY_FILE", history_file)
    monkeypatch.setattr(scout, "SCOUT_DATA_DIR", tmp_path)

    history = {
        "mint123": {
            "first_seen_at": "2026-11-27T10:00:00+00:00",
            "last_qualified": True,
        }
    }

    scout.save_scout_history(history)

    assert json.loads(history_file.read_text()) == history
    assert scout.load_scout_history() == history


def test_significant_liquidity_change():
    current = {"liquidity": 130_000}
    previous = {"liquidity": 100_000}

    assert scout.has_significant_market_change(current, previous)


def test_significant_volume_change():
    current = {"volume_1h": 130_000}
    previous = {"volume_1h": 100_000}

    assert scout.has_significant_market_change(current, previous)


def test_significant_market_cap_change():
    current = {"market_cap": 130_000}
    previous = {"market_cap": 100_000}

    assert scout.has_significant_market_change(current, previous)


def test_significant_price_change_delta():
    current = {"price_change_1h": 30}
    previous = {"price_change_1h": 5}

    assert scout.has_significant_market_change(current, previous)


def test_no_significant_change():
    current = {
        "liquidity": 101_000,
        "volume_1h": 102_000,
        "market_cap": 99_000,
        "price_change_1h": 10,
    }
    previous = {
        "liquidity": 100_000,
        "volume_1h": 100_000,
        "market_cap": 100_000,
        "price_change_1h": 5,
    }

    assert not scout.has_significant_market_change(current, previous)


def test_missing_previous_metrics_requires_analysis():
    assert scout.has_significant_market_change(
        {"liquidity": 50_000},
        None,
    )


def test_new_token_requires_analysis():
    assert scout.should_analyze_token({}, sample_metrics())


def test_invalid_timestamp_requires_analysis():
    record = {
        "last_analyzed_at": "invalid-date",
        "last_analyzed_metrics": sample_metrics(),
    }

    assert scout.should_analyze_token(record, sample_metrics())


def test_expired_interval_requires_analysis(monkeypatch):
    monkeypatch.setattr(scout, "REEVALUATION_INTERVAL_SECONDS", 1800)

    old_time = (
        datetime.now(timezone.utc) - timedelta(seconds=1801)
    ).isoformat()

    record = {
        "last_analyzed_at": old_time,
        "last_analyzed_metrics": sample_metrics(),
    }

    assert scout.should_analyze_token(record, sample_metrics())


def test_recent_unchanged_token_is_skipped():
    now = datetime.now(timezone.utc).isoformat()

    record = {
        "last_analyzed_at": now,
        "last_analyzed_metrics": {
            "liquidity": 50_000,
            "volume_1h": 60_000,
            "market_cap": 150_000,
            "price_change_1h": 10,
        },
    }

    assert not scout.should_analyze_token(record, sample_metrics())


def test_recent_token_with_significant_change_requires_analysis():
    now = datetime.now(timezone.utc).isoformat()

    record = {
        "last_analyzed_at": now,
        "last_analyzed_metrics": {
            "liquidity": 50_000,
            "volume_1h": 60_000,
            "market_cap": 150_000,
            "price_change_1h": 10,
        },
    }

    current = sample_metrics()
    current["volume_1h"] = 100_000

    assert scout.should_analyze_token(record, current)


def test_evaluate_qualified_token():
    status, reasons = scout.evaluate(sample_metrics(), sample_rules())

    assert status == "QUALIFIED"
    assert reasons == []


def test_evaluate_rejects_token_outside_age_range():
    metrics = sample_metrics()
    metrics["age_hours"] = 30

    status, reasons = scout.evaluate(metrics, sample_rules())

    assert status == "REJECTED"
    assert reasons


def test_evaluate_rejects_missing_essential_data():
    metrics = sample_metrics()
    metrics["market_cap"] = None

    status, reasons = scout.evaluate(metrics, sample_rules())

    assert status == "REJECTED"
    assert reasons == ["Missing essential market data"]


def test_evaluate_watchlist_near_threshold():
    metrics = sample_metrics()
    metrics["liquidity"] = 11_000

    status, reasons = scout.evaluate(metrics, sample_rules())

    assert status == "WATCHLIST"
    assert reasons


def test_score_is_bounded():
    score = scout.calculate_score(sample_metrics())

    assert 0 <= score <= 100


def test_score_is_numeric():
    assert isinstance(scout.calculate_score(sample_metrics()), float)


def test_main_keeps_unchanged_qualified_token_in_current_candidates(
    tmp_path, monkeypatch
):
    now = datetime.now(timezone.utc)
    mint = "TestMint123"

    history_file = tmp_path / "scout_history.json"
    output_file = tmp_path / "scout_candidates.json"

    previous_metrics = {
        "liquidity": 50_000,
        "volume_1h": 60_000,
        "market_cap": 150_000,
        "price_change_1h": 10,
    }

    history = {
        mint: {
            "first_seen_at": now.isoformat(),
            "last_seen_at": now.isoformat(),
            "last_analyzed_at": now.isoformat(),
            "last_analyzed_metrics": previous_metrics,
            "last_qualified": True,
        }
    }

    history_file.write_text(json.dumps(history), encoding="utf-8")

    monkeypatch.setattr(scout, "SCOUT_DATA_DIR", tmp_path)
    monkeypatch.setattr(scout, "SCOUT_HISTORY_FILE", history_file)
    monkeypatch.setattr(scout, "SCOUT_OUTPUT_FILE", output_file)
    monkeypatch.setattr(
        scout,
        "SCOUT_MARKET_OBSERVATIONS_FILE",
        tmp_path / "market_observations.jsonl",
    )
    monkeypatch.setattr(
        scout,
        "SCOUT_EVALUATIONS_FILE",
        tmp_path / "scout_evaluations.jsonl",
    )
    monkeypatch.setattr(scout, "STRATEGIES", {"TEST": sample_rules()})

    monkeypatch.setattr(
        scout,
        "discover_tokens",
        lambda: {mint: {"TEST SOURCE"}},
    )

    pair = {
        "chainId": "solana",
        "baseToken": {
            "address": mint,
            "name": "Test Token",
            "symbol": "TEST",
        },
        "pairAddress": "TestPair123",
        "pairCreatedAt": (
            now.timestamp() - 5 * 3600
        ) * 1000,
        "marketCap": 150_000,
        "priceUsd": "0.001",
        "liquidity": {"usd": 50_000},
        "volume": {"h1": 60_000},
        "priceChange": {"h1": 10},
        "txns": {"h1": {"buys": 60, "sells": 40}},
        "dexId": "test-dex",
        "url": "https://example.com",
    }

    monkeypatch.setattr(
        scout,
        "fetch_pairs",
        lambda addresses: [pair],
    )

    captured_results = {}

    monkeypatch.setattr(
        scout,
        "save_candidates",
        lambda results: captured_results.update(results),
    )

    scout.main()

    assert captured_results["TEST"]
    assert captured_results["TEST"][0]["metrics"]["address"] == mint
    assert captured_results["TEST"][0]["status"] == "QUALIFIED"

def test_main_merges_listener_mints_as_additional_discovery_source():
    discovered = {
        "ExistingMint123": {"LATEST PROFILES"},
    }

    listener_events = [
        {"mint": "ListenerMint456"},
        {"mint": " ExistingMint123 "},
        {"mint": ""},
        {"mint": None},
        None,
        {"signature": "missing-mint"},
    ]

    merged = scout.merge_listener_tokens(
        discovered,
        listener_events,
    )

    assert merged["ExistingMint123"] == {
        "LATEST PROFILES",
        "ONCHAIN_LISTENER",
    }
    assert merged["ListenerMint456"] == {"ONCHAIN_LISTENER"}

    # La estructura original no debe modificarse.
    assert discovered == {
        "ExistingMint123": {"LATEST PROFILES"},
    }


def test_merge_listener_tokens_without_events_preserves_discovery():
    discovered = {
        "ExistingMint123": {"LATEST PROFILES"},
    }

    merged = scout.merge_listener_tokens(discovered)

    assert merged == discovered
    assert merged is not discovered


def test_save_candidates_uses_configured_output_file(tmp_path, monkeypatch):
    output_file = tmp_path / "configured" / "scout_candidates.json"
    monkeypatch.setattr(scout, "SCOUT_OUTPUT_FILE", output_file)

    results = {
        "EARLY-STAGE": [{
            "status": "QUALIFIED",
            "score": 85.0,
            "metrics": {
                "address": "ConfiguredOutputMint123",
                "symbol": "TEST",
                "name": "Configured Output Test",
                "pair_address": "ConfiguredPair123",
                "liquidity": 50000,
                "market_cap": 150000,
                "volume_1h": 60000,
                "age_hours": 5.0,
                "sources": ["ONCHAIN_LISTENER"],
            },
        }]
    }

    scout.save_candidates(results)

    saved = json.loads(output_file.read_text(encoding="utf-8"))
    assert len(saved) == 1
    assert saved[0]["mint"] == "ConfiguredOutputMint123"
    assert saved[0]["sources"] == ["ONCHAIN_LISTENER"]


def test_append_market_observation_persists_price_snapshot(
    tmp_path, monkeypatch
):
    output = tmp_path / "market_observations.jsonl"
    monkeypatch.setattr(
        scout, "SCOUT_MARKET_OBSERVATIONS_FILE", output
    )

    metrics = {
        "address": "TestMint123",
        "symbol": "TEST",
        "name": "Test Token",
        "pair_address": "TestPool123",
        "dex": "raydium",
        "price_usd": 0.00125,
        "price_observed_at": "2026-12-04T01:00:00+00:00",
        "liquidity": 25000,
        "market_cap": 150000,
        "volume_1h": 60000,
        "price_change_1h": 12.5,
        "buys_1h": 60,
        "sells_1h": 40,
    }

    assert scout.append_market_observation(metrics)

    rows = [
        json.loads(line)
        for line in output.read_text(encoding="utf-8").splitlines()
    ]

    assert len(rows) == 1
    assert rows[0]["mint"] == "TestMint123"
    assert rows[0]["pair_address"] == "TestPool123"
    assert rows[0]["price_usd"] == 0.00125
    assert rows[0]["observed_at"] == metrics["price_observed_at"]
    assert rows[0]["liquidity_usd"] == 25000
    assert rows[0]["source"] == "dexscreener"


def test_append_market_observation_preserves_multiple_snapshots(
    tmp_path, monkeypatch
):
    output = tmp_path / "market_observations.jsonl"
    monkeypatch.setattr(
        scout, "SCOUT_MARKET_OBSERVATIONS_FILE", output
    )

    base = {
        "address": "TestMint123",
        "pair_address": "TestPool123",
        "price_observed_at": "2026-12-04T01:00:00+00:00",
        "price_usd": 0.001,
    }

    assert scout.append_market_observation(base)

    second = dict(base)
    second["price_observed_at"] = "2026-12-04T01:05:00+00:00"
    second["price_usd"] = 0.0015

    assert scout.append_market_observation(second)

    rows = [
        json.loads(line)
        for line in output.read_text(encoding="utf-8").splitlines()
    ]

    assert len(rows) == 2
    assert rows[0]["price_usd"] == 0.001
    assert rows[1]["price_usd"] == 0.0015


def test_append_market_observation_rejects_missing_pool(
    tmp_path, monkeypatch
):
    output = tmp_path / "market_observations.jsonl"
    monkeypatch.setattr(
        scout, "SCOUT_MARKET_OBSERVATIONS_FILE", output
    )

    assert not scout.append_market_observation({
        "address": "TestMint123",
        "price_observed_at": "2026-12-04T01:00:00+00:00",
        "price_usd": 0.001,
    })

    assert not output.exists()


def test_append_market_observation_sanitizes_non_finite_prices(
    tmp_path, monkeypatch
):
    output = tmp_path / "market_observations.jsonl"
    monkeypatch.setattr(
        scout, "SCOUT_MARKET_OBSERVATIONS_FILE", output
    )

    assert scout.append_market_observation({
        "address": "TestMint123",
        "pair_address": "TestPool123",
        "price_observed_at": "2026-12-04T01:00:00+00:00",
        "price_usd": float("nan"),
    })

    row = json.loads(output.read_text(encoding="utf-8"))
    assert row["price_usd"] is None




# SCOUT PROVIDER RELIABILITY TESTS


def test_get_json_result_accepts_valid_empty_list(monkeypatch):
    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return []

    monkeypatch.setattr(
        scout.requests, "get",
        lambda *args, **kwargs: FakeResponse(),
    )

    result = scout.get_json_result("https://example.invalid/test")

    assert result == {"ok": True, "data": [], "error": None}


def test_get_json_result_reports_request_failure_without_payload(monkeypatch):
    def fail_request(*args, **kwargs):
        raise scout.requests.ConnectionError("simulated failure")

    monkeypatch.setattr(scout.requests, "get", fail_request)

    result = scout.get_json_result("https://example.invalid/test")

    assert result["ok"] is False
    assert result["data"] is None
    assert result["error"] == "REQUEST_ERROR_ConnectionError"


def test_discover_tokens_preserves_successes_when_one_source_fails(monkeypatch):
    calls = iter([
        {"ok": True, "data": [
            {"chainId": "solana", "tokenAddress": "SuccessfulMint123"}
        ], "error": None},
        {"ok": False, "data": None, "error": "HTTP_ERROR_503"},
        {"ok": True, "data": [], "error": None},
        {"ok": True, "data": [], "error": None},
    ])

    monkeypatch.setattr(scout, "SEARCH_QUERIES", [])
    monkeypatch.setattr(
        scout, "get_json_result", lambda *a, **k: next(calls)
    )
    monkeypatch.setattr(scout.time, "sleep", lambda *_: None)

    result = scout.discover_tokens()

    assert result["SuccessfulMint123"] == {"LATEST PROFILES"}
    assert len(result.query_status["successful_sources"]) == 3
    assert result.query_status["failed_sources"] == [{
        "source": "LATEST BOOSTS",
        "error": "HTTP_ERROR_503",
    }]


def test_fetch_pairs_tracks_successful_empty_and_failed_batches(monkeypatch):
    responses = iter([
        {"ok": True, "data": [], "error": None},
        {"ok": False, "data": None, "error": "HTTP_ERROR_502"},
    ])

    monkeypatch.setattr(scout, "BATCH_SIZE", 1)
    monkeypatch.setattr(
        scout, "get_json_result", lambda *a, **k: next(responses)
    )
    monkeypatch.setattr(scout.time, "sleep", lambda *_: None)

    result = scout.fetch_pairs(["MintOne123", "MintTwo456"])

    assert isinstance(result, list)
    assert result == []
    assert result.query_status["successful_batches"] == [["MintOne123"]]
    assert result.query_status["failed_batches"] == [{
        "addresses": ["MintTwo456"],
        "error": "HTTP_ERROR_502",
    }]


def test_main_preserves_candidates_when_discovery_fails_without_tokens(
    tmp_path, monkeypatch,
):
    output_file = tmp_path / "scout_candidates.json"
    original = '[{"mint":"KeepExistingCandidate"}]\n'
    output_file.write_text(original, encoding="utf-8")

    discovered = scout.DiscoveryResults()
    discovered.query_status["failed_sources"].append({
        "source": "LATEST PROFILES",
        "error": "HTTP_ERROR_503",
    })

    monkeypatch.setattr(scout, "SCOUT_DATA_DIR", tmp_path)
    monkeypatch.setattr(scout, "SCOUT_HISTORY_FILE", tmp_path / "history.json")
    monkeypatch.setattr(scout, "SCOUT_OUTPUT_FILE", output_file)
    monkeypatch.setattr(scout, "discover_tokens", lambda: discovered)

    scout.main()

    assert output_file.read_text(encoding="utf-8") == original


def test_main_does_not_mark_pair_query_failure_as_not_found(
    tmp_path, monkeypatch,
):
    mint = "PairQueryFailureMint123"
    output_file = tmp_path / "scout_candidates.json"
    original = '[{"mint":"KeepExistingCandidate"}]\n'
    output_file.write_text(original, encoding="utf-8")

    discovered = scout.DiscoveryResults()
    discovered[mint] = {"LATEST PROFILES"}
    discovered.query_status["successful_sources"].append("LATEST PROFILES")

    pairs = scout.PairResults()
    pairs.query_status["failed_batches"].append({
        "addresses": [mint],
        "error": "HTTP_ERROR_503",
    })

    monkeypatch.setattr(scout, "SCOUT_DATA_DIR", tmp_path)
    monkeypatch.setattr(scout, "SCOUT_HISTORY_FILE", tmp_path / "history.json")
    monkeypatch.setattr(scout, "SCOUT_OUTPUT_FILE", output_file)
    monkeypatch.setattr(
        scout, "SCOUT_MARKET_OBSERVATIONS_FILE",
        tmp_path / "market_observations.jsonl",
    )
    monkeypatch.setattr(
        scout, "SCOUT_EVALUATIONS_FILE",
        tmp_path / "scout_evaluations.jsonl",
    )
    monkeypatch.setattr(scout, "STRATEGIES", {})
    monkeypatch.setattr(scout, "discover_tokens", lambda: discovered)
    monkeypatch.setattr(scout, "fetch_pairs", lambda _addresses: pairs)

    scout.main()

    history = json.loads(
        (tmp_path / "history.json").read_text(encoding="utf-8")
    )

    assert history[mint]["last_pair_status"] == "QUERY_FAILED"
    assert history[mint]["last_pair_query_error"] == "HTTP_ERROR_503"
    assert output_file.read_text(encoding="utf-8") == original
    events_path = tmp_path / "scout_evaluations.jsonl"
    events = [
        json.loads(line)
        for line in events_path.read_text(encoding="utf-8").splitlines()
    ]
    assert len(events) == 1
    assert events[0]["event_type"] == "SCOUT_PAIR_QUERY_FAILED"
    assert events[0]["mint"] == mint
    assert events[0]["status"] == "NOT_EVALUABLE"


def test_calculate_score_uses_adaptive_profile_weights():
    import copy
    from agents import strategy_lab

    metrics = {
        "liquidity": 50000.0,
        "volume_1h": 60000.0,
        "age_hours": 5.0,
        "price_change_1h": 10.0,
        "buys_1h": 60,
        "sells_1h": 40,
    }

    baseline = scout.calculate_score(metrics)
    profile = copy.deepcopy(strategy_lab.BASELINE_PROFILE["scout"])

    profile["score_weights"] = {
        "liquidity": 10.0,
        "volume": 45.0,
        "age": 15.0,
        "stability": 15.0,
        "balance": 15.0,
    }

    adaptive = scout.calculate_score(metrics, profile)

    assert adaptive != baseline
    assert 0 <= adaptive <= 100


def test_evaluate_uses_adaptive_watchlist_threshold():
    from agents import strategy_lab

    metrics = {
        "age_hours": 5.0,
        "liquidity": 11000.0,
        "volume_1h": 60000.0,
        "market_cap": 150000.0,
        "price_change_1h": 10.0,
    }

    rules = {
        "min_age_hours": 0.25,
        "max_age_hours": 24,
        "min_liquidity_usd": 15000,
        "min_volume_1h_usd": 25000,
        "min_market_cap_usd": 25000,
        "max_market_cap_usd": 300000,
        "min_price_change_1h": -60,
        "max_price_change_1h": 250,
    }

    default_watchlist = strategy_lab.BASELINE_PROFILE["scout"]["watchlist"]
    strict_watchlist = dict(default_watchlist)
    strict_watchlist["near_min_ratio"] = 0.95

    baseline_status, _ = scout.evaluate(
        metrics, rules, default_watchlist
    )
    strict_status, _ = scout.evaluate(
        metrics, rules, strict_watchlist
    )

    assert baseline_status == "WATCHLIST"
    assert strict_status == "REJECTED"


def test_save_candidates_persists_strategy_version(tmp_path, monkeypatch):
    output_file = tmp_path / "scout_candidates.json"
    monkeypatch.setattr(scout, "SCOUT_OUTPUT_FILE", output_file)

    scout.save_candidates({
        "EARLY-STAGE": [{
            "status": "QUALIFIED",
            "score": 85.0,
            "strategy_version": 7,
            "metrics": {
                "address": "VersionedMint123",
                "symbol": "VER",
                "name": "Versioned Candidate",
                "pair_address": "VersionedPair123",
                "liquidity": 50000,
                "market_cap": 150000,
                "volume_1h": 60000,
                "age_hours": 5.0,
                "sources": ["TEST"],
            },
        }]
    })

    saved = json.loads(output_file.read_text(encoding="utf-8"))

    assert len(saved) == 1
    assert saved[0]["strategy_version"] == 7



def test_extract_metrics_does_not_fabricate_provider_quote_time():
    from datetime import datetime

    pair = {
        "baseToken": {"address": "TimestampMint123"},
        "pairAddress": "TimestampPool123",
        "priceUsd": "0.01",
        "pairCreatedAt": 1790000000000,
        "liquidity": {"usd": 25000},
    }

    metrics = scout.extract_metrics(pair)

    assert metrics["price_observed_at"] is None
    assert metrics["price_timestamp_quality"] == "UNKNOWN"
    assert metrics["price_timestamp_field"] is None
    assert isinstance(metrics["market_observed_at"], str)
    datetime.fromisoformat(metrics["market_observed_at"])


def test_extract_metrics_uses_only_explicit_provider_timestamp():
    pair = {
        "baseToken": {"address": "TimestampMint456"},
        "pairAddress": "TimestampPool456",
        "priceUsd": "0.01",
        "priceUpdatedAt": "2026-12-14T08:00:00Z",
        "liquidity": {"usd": 25000},
    }

    metrics = scout.extract_metrics(pair)

    assert metrics["price_observed_at"] == "2026-12-14T08:00:00+00:00"
    assert metrics["price_timestamp_quality"] == "PROVIDER"
    assert metrics["price_timestamp_field"] == "priceUpdatedAt"
