import json

from agents import scout


def _sample_inputs():
    metrics = {
        "address": "test-mint",
        "symbol": "TEST",
        "name": "Test Token",
        "pair_address": "test-pair",
        "dex": "test-dex",
        "price_observed_at": "2026-12-09T10:00:00+00:00",
        "sources": ["test"],
        "price_usd": 1.0,
        "liquidity": 10000.0,
        "market_cap": 50000.0,
        "volume_1h": 5000.0,
        "price_change_1h": 2.0,
        "age_hours": 1.0,
        "buys_1h": 10,
        "sells_1h": 5,
    }
    record = {
        "first_seen_at": "2026-12-09T09:00:00+00:00",
        "first_market_price_usd": 1.0,
        "first_market_observation_at": "2026-12-09T10:00:00+00:00",
        "first_market_pair_address": "test-pair",
        "bi_tracking_origin": "TEST",
    }
    return metrics, record


def test_scout_evaluation_persists_exact_strategy_version(
    tmp_path, monkeypatch
):
    output = tmp_path / "scout_evaluations.jsonl"
    monkeypatch.setattr(scout, "SCOUT_EVALUATIONS_FILE", output)
    metrics, record = _sample_inputs()

    result = scout.append_scout_evaluation(
        metrics,
        record,
        "EARLY_STAGE",
        "QUALIFIED",
        75.0,
        [],
        strategy_version=7,
    )

    assert result is True
    event = json.loads(output.read_text(encoding="utf-8").splitlines()[0])
    assert event["strategy_version"] == 7
    assert event["mint"] == "test-mint"
    assert event["event_type"] == "SCOUT_STRATEGY_EVALUATION"


def test_scout_evaluation_rejects_invalid_strategy_version(
    tmp_path, monkeypatch
):
    output = tmp_path / "scout_evaluations.jsonl"
    monkeypatch.setattr(scout, "SCOUT_EVALUATIONS_FILE", output)
    metrics, record = _sample_inputs()

    for invalid_version in (True, -1, 1.5, "2", None):
        result = scout.append_scout_evaluation(
            metrics,
            record,
            "EARLY_STAGE",
            "QUALIFIED",
            75.0,
            [],
            strategy_version=invalid_version,
        )
        assert result is False

    assert not output.exists()


def test_legacy_scout_evaluation_call_defaults_to_version_zero(
    tmp_path, monkeypatch
):
    output = tmp_path / "scout_evaluations.jsonl"
    monkeypatch.setattr(scout, "SCOUT_EVALUATIONS_FILE", output)
    metrics, record = _sample_inputs()

    # Compatibilidad con llamadas antiguas que no pasan strategy_version.
    result = scout.append_scout_evaluation(
        metrics,
        record,
        "EARLY_STAGE",
        "QUALIFIED",
        75.0,
        [],
    )

    assert result is True
    event = json.loads(output.read_text(encoding="utf-8").splitlines()[0])
    assert event["strategy_version"] == 0
