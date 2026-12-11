import json

import pytest

from agents import strategy_lab
from agents.strategy_replay import (
    StrategyReplayError,
    build_profile_replay,
    load_scout_snapshots,
    replay_challenger,
)


def make_event(
    *,
    strategy="EARLY-STAGE",
    liquidity=20000.0,
    observed_at="2026-12-09T10:00:00+00:00",
):
    return {
        "schema_version": 1,
        "event_type": "SCOUT_STRATEGY_EVALUATION",
        "source": "gat_scout",
        "chain": "solana",
        "mint": "TestMint",
        "symbol": "TEST",
        "pair_address": "TestPool",
        "observed_at": observed_at,
        "strategy": strategy,
        "status": "QUALIFIED",
        "age_hours": 2.0,
        "liquidity_usd": liquidity,
        "volume_1h_usd": 30000.0,
        "market_cap_usd": 100000.0,
        "price_change_1h_pct": 0.0,
        "buys_1h": 10.0,
        "sells_1h": 10.0,
    }


def write_events(path, events):
    path.write_text(
        "".join(json.dumps(item) + "\n" for item in events),
        encoding="utf-8",
    )


def test_load_scout_snapshots_deduplicates_identical_market_events(
    tmp_path,
):
    path = tmp_path / "scout_evaluations.jsonl"
    write_events(path, [
        make_event(strategy="EARLY-STAGE"),
        make_event(strategy="ESTABLISHED"),
    ])

    snapshots, metadata = load_scout_snapshots(path)

    assert len(snapshots) == 1
    assert metadata["source_event_count"] == 2
    assert metadata["duplicate_event_records"] == 1
    assert metadata["unique_snapshots"] == 1
    assert metadata["source_strategy_version_counts"] == {
        "UNVERSIONED": 2
    }


def test_load_scout_snapshots_excludes_conflicting_duplicates(tmp_path):
    path = tmp_path / "scout_evaluations.jsonl"
    write_events(path, [
        make_event(strategy="EARLY-STAGE", liquidity=20000.0),
        make_event(strategy="ESTABLISHED", liquidity=22000.0),
    ])

    with pytest.raises(StrategyReplayError, match="No hay snapshots"):
        load_scout_snapshots(path)


def test_load_scout_snapshots_rejects_incomplete_metrics(tmp_path):
    path = tmp_path / "scout_evaluations.jsonl"
    event = make_event()
    event.pop("volume_1h_usd")
    write_events(path, [event])

    with pytest.raises(StrategyReplayError, match="No hay snapshots"):
        load_scout_snapshots(path)


def test_replay_compares_both_profiles_on_identical_snapshots(tmp_path):
    path = tmp_path / "scout_evaluations.jsonl"

    write_events(path, [
        make_event(strategy="EARLY-STAGE"),
        make_event(strategy="ESTABLISHED"),
    ])

    snapshots, metadata = load_scout_snapshots(path)

    challenger_profile = strategy_lab.apply_strategy_changes(
        strategy_lab.BASELINE_PROFILE,
        {
            "scout.strategies.EARLY-STAGE.min_liquidity_usd": 25000.0
        },
    )

    report = build_profile_replay(
        snapshots,
        strategy_lab.BASELINE_PROFILE,
        challenger_profile,
        baseline_version=0,
        challenger_id="challenger-test",
        source_metadata=metadata,
    )

    assert report["mode"] == "STRATEGY_DECISION_REPLAY_ONLY"
    assert report["sample"]["unique_snapshot_count"] == 1
    assert report["sample"]["candidate_evaluations_per_profile"] == 2

    early = next(
        item for item in report["paired_comparison"]
        if item["strategy"] == "EARLY-STAGE"
    )
    established = next(
        item for item in report["paired_comparison"]
        if item["strategy"] == "ESTABLISHED"
    )

    assert early["paired_snapshot_count"] == 1
    assert early["scout_status_transitions"] == {
        "QUALIFIED->WATCHLIST": 1
    }
    assert early["analyst_class_transitions"] == {
        "STRONG->MODERATE": 1
    }

    assert established["paired_snapshot_count"] == 1
    assert established["scout_status_transitions"] == {
        "REJECTED->REJECTED": 1
    }

    assert report["performance_backtest"] is False
    assert report["financial_results_available"] is False
    assert report["promotion_eligible"] is False
    assert report["live_execution"] is False
    assert report["orders_submitted"] == 0

    # No se generan los campos que Strategy Lab usa para una aprobación.
    assert "passed" not in report
    assert "gates" not in report
    assert "baseline_metrics" not in report
    assert "challenger_metrics" not in report


def test_replay_challenger_does_not_modify_strategy_lab(tmp_path):
    lab_path = tmp_path / "strategy_lab.json"
    events_path = tmp_path / "scout_evaluations.jsonl"
    output_path = tmp_path / "strategy_replay_report.json"

    proposal = strategy_lab.propose_challenger(
        lab_path,
        {
            "scout.strategies.EARLY-STAGE.min_liquidity_usd": 25000.0
        },
        "Prueba de replay.",
    )

    write_events(events_path, [
        make_event(strategy="EARLY-STAGE"),
        make_event(strategy="ESTABLISHED"),
    ])

    report = replay_challenger(
        proposal["challenger_id"],
        scout_events_path=events_path,
        strategy_lab_path=lab_path,
        output_path=output_path,
    )

    document = strategy_lab.load_strategy_lab(lab_path)
    saved = json.loads(output_path.read_text(encoding="utf-8"))

    assert output_path.is_file()
    assert saved["replay_id"] == report["replay_id"]
    assert saved["sample"]["unique_snapshot_count"] == 1
    assert report["promotion_eligible"] is False
    assert document["active_version"] == 0
    assert document["challengers"][0]["status"] == "PENDING"


def test_replay_refuses_non_pending_challenger(tmp_path):
    lab_path = tmp_path / "strategy_lab.json"
    events_path = tmp_path / "scout_evaluations.jsonl"

    proposal = strategy_lab.propose_challenger(
        lab_path,
        {
            "scout.strategies.EARLY-STAGE.min_liquidity_usd": 25000.0
        },
        "Prueba de estado.",
    )

    # Crear una transición EVALUATED válida mediante la API oficial.
    # No modificar directamente el estado persistido del challenger.
    strategy_lab.record_evaluation(
        lab_path,
        proposal["challenger_id"],
        {
            "comparison_id": "replay-test-comparison",
            "evaluated_at": "2026-12-10T00:00:00+00:00",
            "baseline_version": 0,
            "sample_count": 1,
            "costs_included": True,
            "gates": {
                "BACKTEST": False,
                "SHADOW": False,
                "PAPER_COMPARISON": False,
                "ROBUSTNESS": False,
            },
            "baseline_metrics": {
                "net_pnl_usd": 0.0,
                "max_drawdown_pct": 0.0,
                "expectancy_usd": 0.0,
                "win_rate_pct": 0.0,
                "trade_count": 0,
                "fees_usd": 0.0,
                "slippage_usd": 0.0,
            },
            "challenger_metrics": {
                "net_pnl_usd": 0.0,
                "max_drawdown_pct": 0.0,
                "expectancy_usd": 0.0,
                "win_rate_pct": 0.0,
                "trade_count": 0,
                "fees_usd": 0.0,
                "slippage_usd": 0.0,
            },
            "passed": False,
        },
    )

    write_events(events_path, [make_event()])

    with pytest.raises(StrategyReplayError, match="PENDING"):
        replay_challenger(
            proposal["challenger_id"],
            scout_events_path=events_path,
            strategy_lab_path=lab_path,
            output_path=tmp_path / "report.json",
        )
