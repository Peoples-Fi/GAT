
import hashlib
import json
from pathlib import Path
from datetime import datetime, timedelta, timezone

import pytest

from agents import adaptive_policy, paper_trader


NOW = datetime(2026, 12, 2, 18, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def configure_engine(monkeypatch, tmp_path):
    monkeypatch.setattr(paper_trader, "INITIAL_CAPITAL", 40.0)
    monkeypatch.setattr(paper_trader, "RISK_PER_TRADE_PCT", 1.0)
    monkeypatch.setattr(paper_trader, "DAILY_LOSS_LIMIT_PCT", 3.0)
    monkeypatch.setattr(paper_trader, "MAX_TOTAL_EXPOSURE_PCT", 20.0)
    monkeypatch.setattr(paper_trader, "MAX_OPEN_POSITIONS", 3)
    monkeypatch.setattr(paper_trader, "COMMISSION_RATE", 0.003)
    monkeypatch.setattr(paper_trader, "SLIPPAGE_BPS", 100.0)
    monkeypatch.setattr(paper_trader, "STOP_LOSS_PCT", 15.0)
    monkeypatch.setattr(paper_trader, "TAKE_PROFIT_PCT", 30.0)
    monkeypatch.setattr(paper_trader, "MAX_HOLD_HOURS", 24.0)
    monkeypatch.setattr(paper_trader, "MAX_PRICE_AGE_SECONDS", 60.0)
    monkeypatch.setattr(paper_trader, "REENTRY_COOLDOWN_SECONDS", 3600)
    monkeypatch.setattr(paper_trader, "MIN_POSITION_USD", 1.0)
    monkeypatch.setattr(paper_trader, "INVALID_QUOTE_WRITE_OFF_CYCLES", 3)
    monkeypatch.setattr(paper_trader, "LIQUIDITY_COLLAPSE_RATIO", 0.10)
    monkeypatch.setattr(paper_trader, "LIQUIDITY_IMPACT_BPS", 2500.0)
    monkeypatch.setattr(paper_trader, "PESSIMISTIC_EXTRA_SLIPPAGE_BPS", 300.0)
    monkeypatch.setattr(paper_trader, "PESSIMISTIC_MAX_SLIPPAGE_BPS", 5000.0)
    monkeypatch.setattr(paper_trader, "POLICY_FILE", tmp_path / "adaptive_policy.json")


def _policy_validation_artifacts(comparison_id):
    artifacts = []
    root = paper_trader.POLICY_FILE.parent
    for gate in ("BACKTEST", "SHADOW", "PAPER_COMPARISON"):
        filename = f"{gate.lower()}-report.json"
        raw = json.dumps({
            "gate": gate, "comparison_id": comparison_id, "passed": True,
        }, sort_keys=True).encode("utf-8")
        (root / filename).write_bytes(raw)
        artifacts.append({
            "gate": gate,
            "file": filename,
            "sha256": hashlib.sha256(raw).hexdigest(),
        })
    return {"passed": True, "comparison_id": comparison_id, "artifacts": artifacts}


def candidate(mint="MintA", price=1.0, now=NOW, approved=True):
    return {
        "mint": mint,
        "symbol": mint,
        "strategy": "EARLY-STAGE",
        "execution_status": (
            "SIMULATION_APPROVED" if approved else "BLOCKED"
        ),
        "simulation_approved": approved,
        "live_execution": False,
        "order_submitted": False,
        "grok_status": "COMPLETED",
        "grok_decision": "APPROVE",
        "grok_capital_posture": "BALANCED",
        "grok_risk_budget_multiplier": 1.0,
        "grok_max_open_positions": 3,
        "grok_max_total_exposure_pct": 20.0,
        "grok_max_daily_loss_pct": 3.0,
        "market_data": {
            "price_usd": price,
            "price_observed_at": now.isoformat(),
            "price_timestamp_quality": "PROVIDER",
            "market_cap": 150000,
            "liquidity": 50000,
        },
    }


def quote(price, now):
    return {
        "price_usd": price,
        "price_observed_at": now.isoformat(),
        "price_timestamp_quality": "PROVIDER",
    }


def test_initial_state_uses_configured_capital():
    state = paper_trader.create_initial_state(NOW)

    assert state["initial_capital"] == 40.0
    assert state["cash_balance"] == 40.0
    assert state["positions"] == {}
    assert state["trade_history"] == []
    assert state["daily_loss_locked"] is False


def test_fresh_approved_candidate_opens_position_with_risk_limit():
    state, summary = paper_trader.process_cycle(
        [candidate()],
        now=NOW,
    )

    position = state["positions"]["MintA"]

    assert summary["open_positions"] == 1
    assert len(summary["entries_opened"]) == 1
    assert position["entry_fee_usd"] > 0
    assert position["quantity"] > 0
    assert position["estimated_stop_loss_usd"] <= position["risk_budget_usd"] + 1e-9
    assert position["estimated_stop_loss_usd"] <= 0.40 + 1e-9
    assert summary["live_execution"] is False
    assert summary["orders_submitted"] == 0


def test_stale_price_does_not_open_position():
    stale_time = NOW - timedelta(seconds=61)

    state, summary = paper_trader.process_cycle(
        [candidate(now=stale_time)],
        now=NOW,
    )

    assert state["positions"] == {}
    assert summary["decisions"][0]["reason"] == (
        "PRICE_MISSING_INVALID_OR_STALE"
    )


@pytest.mark.parametrize("bad_price", [None, 0, -1, float("nan"), float("inf")])
def test_invalid_price_does_not_open_position(bad_price):
    item = candidate()
    item["market_data"]["price_usd"] = bad_price

    state, summary = paper_trader.process_cycle(
        [item],
        now=NOW,
    )

    assert state["positions"] == {}
    assert summary["entries_opened"] == []


def test_price_without_timezone_is_rejected():
    item = candidate()
    item["market_data"]["price_observed_at"] = "2026-12-02T18:00:00"

    state, summary = paper_trader.process_cycle(
        [item],
        now=NOW,
    )

    assert state["positions"] == {}
    assert summary["decisions"][0]["reason"] == (
        "PRICE_MISSING_INVALID_OR_STALE"
    )


def test_unapproved_executor_candidate_is_blocked():
    state, summary = paper_trader.process_cycle(
        [candidate(approved=False)],
        now=NOW,
    )

    assert state["positions"] == {}
    assert summary["decisions"][0]["reason"] == (
        "EXECUTOR_APPROVAL_REQUIRED"
    )


def test_grok_global_directive_applies_when_all_tokens_are_blocked():
    blocked = candidate(approved=False)
    blocked["grok_decision"] = "WATCH"
    directive = {
        "capital_posture": "CAPITAL_PRESERVATION",
        "risk_budget_multiplier": 0.0,
        "max_open_positions": 0,
        "max_total_exposure_pct": 0.0,
        "max_daily_loss_pct": 0.0,
    }

    state, summary = paper_trader.process_cycle(
        [blocked],
        portfolio_directive=directive,
        now=NOW,
    )

    assert state["positions"] == {}
    assert summary["entries_opened"] == []
    assert summary["active_policy"]["max_open_positions"] == 0
    assert summary["active_policy"]["max_total_exposure_pct"] == 0.0
    assert summary["active_policy"]["daily_loss_limit_pct"] == 0.0
    assert summary["daily_loss_locked"] is True
    assert summary["grok_portfolio_controls_applied"] is True
    assert summary["grok_portfolio_directive"] == directive


def test_grok_global_directive_applies_when_cycle_has_no_tokens():
    directive = {
        "capital_posture": "DEFENSIVE",
        "risk_budget_multiplier": 0.25,
        "max_open_positions": 1,
        "max_total_exposure_pct": 5.0,
        "max_daily_loss_pct": 0.5,
    }

    state, summary = paper_trader.process_cycle(
        [],
        portfolio_directive=directive,
        now=NOW,
    )

    assert state["positions"] == {}
    assert summary["active_policy"]["max_open_positions"] == 1
    assert summary["active_policy"]["max_total_exposure_pct"] == 5.0
    assert summary["active_policy"]["daily_loss_limit_pct"] == 0.5
    assert summary["grok_portfolio_controls_applied"] is True
    assert summary["grok_portfolio_directive"] == directive


def test_duplicate_candidate_cannot_open_two_positions():
    state, summary = paper_trader.process_cycle(
        [candidate(), candidate()],
        now=NOW,
    )

    assert len(state["positions"]) == 1
    assert len(summary["entries_opened"]) == 1
    assert summary["decisions"][1]["reason"] == "DUPLICATE_CANDIDATE"


def test_maximum_three_positions_and_exposure_limit():
    items = [
        candidate("MintA"),
        candidate("MintB"),
        candidate("MintC"),
        candidate("MintD"),
    ]

    state, summary = paper_trader.process_cycle(
        items,
        now=NOW,
    )

    assert len(state["positions"]) == 3
    assert len(summary["entries_opened"]) == 3
    assert summary["market_exposure_usd"] <= 8.0 + 1e-8
    assert summary["decisions"][3]["reason"] == "MAX_OPEN_POSITIONS"


def test_stop_loss_closes_position_and_records_net_pnl():
    state, _ = paper_trader.process_cycle(
        [candidate()],
        now=NOW,
    )

    position = state["positions"]["MintA"]
    next_time = NOW + timedelta(minutes=1)
    stop_trigger = position["stop_loss_price"] * 0.99

    state, summary = paper_trader.process_cycle(
        [],
        state=state,
        quotes={"MintA": quote(stop_trigger, next_time)},
        now=next_time,
    )

    assert state["positions"] == {}
    assert len(summary["exits_closed"]) == 1
    trade = summary["exits_closed"][0]
    assert trade["exit_reason"] == "STOP_LOSS"
    assert trade["realized_pnl_usd"] < 0
    assert trade["total_fees_usd"] > 0
    assert trade["order_submitted"] is False


def test_take_profit_closes_position_and_records_positive_pnl():
    state, _ = paper_trader.process_cycle(
        [candidate()],
        now=NOW,
    )

    position = state["positions"]["MintA"]
    next_time = NOW + timedelta(minutes=1)
    target = position["take_profit_price"] * 1.01

    state, summary = paper_trader.process_cycle(
        [],
        state=state,
        quotes={"MintA": quote(target, next_time)},
        now=next_time,
    )

    assert state["positions"] == {}
    assert len(summary["exits_closed"]) == 1
    assert summary["exits_closed"][0]["exit_reason"] == "TAKE_PROFIT"
    assert summary["exits_closed"][0]["realized_pnl_usd"] > 0


def test_max_hold_time_closes_position():
    state, _ = paper_trader.process_cycle(
        [candidate()],
        now=NOW,
    )

    next_time = NOW + timedelta(hours=25)

    state, summary = paper_trader.process_cycle(
        [],
        state=state,
        quotes={"MintA": quote(1.0, next_time)},
        now=next_time,
    )

    assert state["positions"] == {}
    assert summary["exits_closed"][0]["exit_reason"] == "MAX_HOLD_TIME"


def test_reentry_is_blocked_during_cooldown():
    state, _ = paper_trader.process_cycle(
        [candidate()],
        now=NOW,
    )

    position = state["positions"]["MintA"]
    close_time = NOW + timedelta(minutes=1)

    state, _ = paper_trader.process_cycle(
        [],
        state=state,
        quotes={
            "MintA": quote(
                position["stop_loss_price"] * 0.99,
                close_time,
            )
        },
        now=close_time,
    )

    retry_time = close_time + timedelta(minutes=10)

    state, summary = paper_trader.process_cycle(
        [candidate(price=1.1, now=retry_time)],
        state=state,
        now=retry_time,
    )

    assert "MintA" not in state["positions"]
    assert summary["decisions"][0]["reason"] == "REENTRY_COOLDOWN"


def test_daily_loss_lock_blocks_new_entries(monkeypatch, tmp_path):
    monkeypatch.setattr(
        paper_trader, "POLICY_FILE", tmp_path / "daily_policy.json"
    )
    document = adaptive_policy.default_document()
    document["active_policy"]["daily_loss_limit_pct"] = 0.5
    document["history"][0]["policy"]["daily_loss_limit_pct"] = 0.5
    adaptive_policy.save_policy(document, paper_trader.POLICY_FILE)

    initial = [
        candidate("MintA"),
        candidate("MintB"),
        candidate("MintC"),
    ]

    state, _ = paper_trader.process_cycle(initial, now=NOW)
    assert len(state["positions"]) == 3

    next_time = NOW + timedelta(minutes=1)

    next_candidates = [
        candidate("MintA", price=0.95, now=next_time),
        candidate("MintB", price=0.95, now=next_time),
        candidate("MintC", price=0.95, now=next_time),
        candidate("MintD", price=1.0, now=next_time),
    ]

    state, summary = paper_trader.process_cycle(
        next_candidates,
        state=state,
        now=next_time,
    )

    assert state["daily_loss_locked"] is True
    assert "MintD" not in state["positions"]
    assert summary["decisions"][-1]["reason"] == "DAILY_LOSS_LIMIT"


def test_state_persistence_round_trip(tmp_path):
    state, _ = paper_trader.process_cycle(
        [candidate()],
        now=NOW,
    )

    path = tmp_path / "paper_state.json"
    paper_trader.save_state(state, path)

    loaded = paper_trader.load_state(path, now=NOW)

    assert loaded == state
    assert path.exists()
    assert not path.with_name(path.name + ".tmp").exists()


def test_corrupted_state_is_not_silently_reset(tmp_path):
    path = tmp_path / "paper_state.json"
    path.write_text("{invalid", encoding="utf-8")

    with pytest.raises(ValueError):
        paper_trader.load_state(path, now=NOW)


def test_active_paper_rejects_grok_result_from_another_cycle(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(
        paper_trader.settings,
        "PAPER_TRADING_ENABLED",
        True,
    )
    execution_file = tmp_path / "execution_results.json"
    execution_file.write_text("[]", encoding="utf-8")
    monkeypatch.setattr(paper_trader, "INPUT", execution_file)

    directive = {
        "capital_posture": "DEFENSIVE",
        "risk_budget_multiplier": 0.5,
        "max_open_positions": 1,
        "max_total_exposure_pct": 10.0,
        "max_daily_loss_pct": 1.0,
    }
    stale_result = {
        "status": "COMPLETED",
        "cycle_id": "previous-cycle",
        "portfolio_directive": directive,
    }

    with pytest.raises(RuntimeError, match="mismo ciclo"):
        paper_trader.main(
            cycle_id="current-cycle",
            grok_result=stale_result,
        )


def test_disabled_main_never_touches_execution_input(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(paper_trader.settings, "PAPER_TRADING_ENABLED", False)
    monkeypatch.setattr(
        paper_trader,
        "INPUT",
        tmp_path / "missing_execution_results.json",
    )

    result = paper_trader.main()

    assert result["status"] == "DISABLED"
    assert result["live_execution"] is False
    assert result["orders_submitted"] == 0


def test_stale_open_position_blocks_new_entries():
    state, first_summary = paper_trader.process_cycle(
        [candidate("MintA")],
        now=NOW,
    )

    assert len(state["positions"]) == 1

    next_time = NOW + timedelta(seconds=61)

    state, summary = paper_trader.process_cycle(
        [candidate("MintB", now=next_time)],
        state=state,
        now=next_time,
    )

    assert "MintA" in state["positions"]
    assert "MintB" not in state["positions"]

    assert summary["entries_opened"] == []
    assert summary["decisions"][0]["reason"] == (
        "OPEN_POSITION_PRICE_STALE"
    )
    assert "MintA" in summary["stale_positions"]


def test_account_configuration_is_frozen_across_restart(
    tmp_path, monkeypatch
):
    state, _ = paper_trader.process_cycle(
        [candidate()],
        now=NOW,
    )

    path = tmp_path / "paper_state.json"
    paper_trader.save_state(state, path)

    recovered = paper_trader.load_state(path, now=NOW)
    assert recovered["configuration"] == state["configuration"]

    # Un cambio de slippage invalida la continuidad de la cuenta.
    monkeypatch.setattr(
        paper_trader,
        "SLIPPAGE_BPS",
        paper_trader.SLIPPAGE_BPS + 1,
    )

    with pytest.raises(ValueError, match="configuración PAPER cambió"):
        paper_trader.load_state(path, now=NOW)


def test_equity_history_survives_restart_and_records_closure(tmp_path):
    state, opening = paper_trader.process_cycle(
        [candidate()],
        now=NOW,
    )

    assert len(state["equity_history"]) == 1
    assert state["equity_history"][0]["open_positions"] == 1

    path = tmp_path / "paper_state.json"
    paper_trader.save_state(state, path)

    state = paper_trader.load_state(path, now=NOW)

    mark_time = NOW + timedelta(minutes=1)

    state, marked = paper_trader.process_cycle(
        [],
        state=state,
        quotes={
            "MintA": quote(1.01, mark_time),
        },
        now=mark_time,
    )

    assert len(state["equity_history"]) == 2
    assert state["equity_history"][-1]["equity"] == pytest.approx(
        marked["equity"]
    )

    position = state["positions"]["MintA"]
    close_time = mark_time + timedelta(minutes=1)

    state, closed = paper_trader.process_cycle(
        [],
        state=state,
        quotes={
            "MintA": quote(
                position["stop_loss_price"] * 0.99,
                close_time,
            ),
        },
        now=close_time,
    )

    assert len(state["equity_history"]) == 3
    assert state["equity_history"][-1]["open_positions"] == 0
    assert state["equity_history"][-1]["equity"] == pytest.approx(
        closed["equity"]
    )

    paper_trader.save_state(state, path)

    recovered = paper_trader.load_state(
        path,
        now=close_time,
    )

    assert recovered["equity_history"] == state["equity_history"]
    assert len(recovered["equity_history"]) == 3


def test_equity_history_is_bounded(monkeypatch):
    monkeypatch.setattr(
        paper_trader,
        "MAX_EQUITY_HISTORY_RECORDS",
        2,
    )

    state, _ = paper_trader.process_cycle(
        [candidate()],
        now=NOW,
    )

    for index in range(1, 4):
        current_time = NOW + timedelta(minutes=index)
        state, _ = paper_trader.process_cycle(
            [],
            state=state,
            quotes={
                "MintA": quote(1.0, current_time),
            },
            now=current_time,
        )

    assert len(state["equity_history"]) == 2
    assert state["equity_history"][0]["timestamp"] == (
        NOW + timedelta(minutes=2)
    ).isoformat()

def _legacy_v2_state_for_migration():
    state = paper_trader.create_initial_state(NOW)
    state["schema_version"] = 2
    state.pop("last_policy_version")
    state["configuration"] = paper_trader._legacy_v2_configuration_snapshot()
    state["cash_balance"] = 37.5
    state["realized_pnl"] = -2.5
    state["cycle_count"] = 7
    state["equity_history"] = [{"timestamp": NOW.isoformat(), "equity": 38.0}]
    state["trade_history"] = [{"trade_id": "historical-trade"}]
    state["last_closed_at"] = {"OldMint": NOW.isoformat()}
    return state


def test_v2_migration_requires_explicit_call(tmp_path):
    path = tmp_path / "paper_state.json"
    legacy = _legacy_v2_state_for_migration()
    original = json.dumps(legacy, ensure_ascii=False)
    path.write_text(original, encoding="utf-8")

    with pytest.raises(ValueError, match="migración explícita"):
        paper_trader.load_state(path, now=NOW)

    assert path.read_text(encoding="utf-8") == original


def test_v2_migration_preserves_account_history_without_positions():
    legacy = _legacy_v2_state_for_migration()

    migrated = paper_trader.migrate_state_v2_to_v3(legacy)

    assert migrated["schema_version"] == 3
    assert migrated["configuration"] == paper_trader._configuration_snapshot()
    assert migrated["cash_balance"] == 37.5
    assert migrated["realized_pnl"] == -2.5
    assert migrated["cycle_count"] == 7
    assert migrated["equity_history"] == legacy["equity_history"]
    assert migrated["trade_history"] == legacy["trade_history"]
    assert migrated["last_closed_at"] == legacy["last_closed_at"]
    assert migrated["positions"] == {}
    assert migrated["last_policy_version"] == 0


def test_v2_migration_refuses_open_positions():
    legacy = _legacy_v2_state_for_migration()
    legacy["positions"] = {"MintA": {"trade_id": "legacy-open"}}

    with pytest.raises(ValueError, match="posiciones abiertas"):
        paper_trader.migrate_state_v2_to_v3(legacy)


def test_v2_file_migration_creates_exclusive_backup(tmp_path):
    path = tmp_path / "paper_state.json"
    legacy = _legacy_v2_state_for_migration()
    original_bytes = json.dumps(legacy, ensure_ascii=False).encode("utf-8")
    path.write_bytes(original_bytes)

    result = paper_trader.migrate_state_file_v2_to_v3(path)

    backup = Path(result["backup_path"])
    assert backup.exists()
    assert backup.read_bytes() == original_bytes
    assert paper_trader.load_state(path, now=NOW)["schema_version"] == 3

    with pytest.raises(FileExistsError, match="Respaldo ya existente"):
        paper_trader.migrate_state_file_v2_to_v3(path, backup)


def test_active_policy_controls_risk_and_is_snapshotted():
    proposal = adaptive_policy.propose_policy(
        paper_trader.POLICY_FILE,
        {"risk_per_trade_pct": 0.75},
        "Prueba controlada de riesgo PAPER",
    )
    adaptive_policy.activate_policy(
        paper_trader.POLICY_FILE,
        proposal["proposal_id"],
        _policy_validation_artifacts("paper-policy-test-001"),
    )

    state, summary = paper_trader.process_cycle([candidate()], now=NOW)
    position = state["positions"]["MintA"]

    assert summary["policy_version"] == 1
    assert position["policy_version"] == 1
    assert position["risk_budget_usd"] == pytest.approx(0.30)
    assert position["policy_snapshot"]["risk_per_trade_pct"] == 0.75


def test_existing_position_keeps_original_policy_snapshot_after_change():
    state, _ = paper_trader.process_cycle([candidate("MintA")], now=NOW)
    original_snapshot = dict(state["positions"]["MintA"]["policy_snapshot"])

    proposal = adaptive_policy.propose_policy(
        paper_trader.POLICY_FILE,
        {"risk_per_trade_pct": 0.75},
        "Nueva versión para entradas futuras",
    )
    adaptive_policy.activate_policy(
        paper_trader.POLICY_FILE,
        proposal["proposal_id"],
        _policy_validation_artifacts("paper-policy-test-002"),
    )

    next_time = NOW + timedelta(minutes=1)
    state, summary = paper_trader.process_cycle(
        [candidate("MintB", now=next_time)],
        state=state,
        quotes={"MintA": quote(1.0, next_time)},
        now=next_time,
    )

    assert summary["policy_version"] == 1
    assert state["positions"]["MintA"]["policy_version"] == 0
    assert state["positions"]["MintA"]["policy_snapshot"] == original_snapshot
    assert state["positions"]["MintB"]["policy_version"] == 1
    assert state["positions"]["MintB"]["policy_snapshot"]["risk_per_trade_pct"] == 0.75


def test_policy_controls_exposure_and_position_count():
    proposal = adaptive_policy.propose_policy(
        paper_trader.POLICY_FILE,
        {
            "risk_per_trade_pct": 0.5,
            "max_total_exposure_pct": 20.0,
            "max_open_positions": 3,
        },
        "Prueba de capacidad adaptativa dentro de límites",
    )
    adaptive_policy.activate_policy(
        paper_trader.POLICY_FILE,
        proposal["proposal_id"],
        _policy_validation_artifacts("paper-policy-test-003"),
    )

    candidates = [candidate(f"Mint{i}") for i in range(5)]
    state, summary = paper_trader.process_cycle(candidates, now=NOW)

    assert len(state["positions"]) == 3
    assert summary["open_positions"] == 3
    assert summary["market_exposure_usd"] <= 40.0 * 0.20
    assert summary["policy_version"] == 1



def test_conditional_risk_multiplier_halves_paper_risk_budget():
    conditional = candidate()
    conditional["risk_multiplier"] = 0.5

    state, summary = paper_trader.process_cycle(
        [conditional],
        now=NOW,
    )

    position = state["positions"]["MintA"]
    assert summary["open_positions"] == 1
    assert position["risk_multiplier"] == 0.5
    assert position["effective_risk_per_trade_pct"] == 0.5
    assert position["risk_budget_usd"] == pytest.approx(0.20)
    assert position["estimated_stop_loss_usd"] <= 0.20 + 1e-9
    assert summary["entries_opened"][0]["risk_multiplier"] == 0.5


@pytest.mark.parametrize("multiplier", [0, -0.1, 1.01, float("nan"), True])
def test_invalid_risk_multiplier_blocks_paper_entry(multiplier):
    item = candidate()
    item["risk_multiplier"] = multiplier

    state, summary = paper_trader.process_cycle([item], now=NOW)

    assert state["positions"] == {}
    assert summary["decisions"][0]["reason"] == "INVALID_RISK_MULTIPLIER"




def test_grok_capital_directive_can_reduce_max_positions():
    items = [
        candidate("MintA"),
        candidate("MintB"),
        candidate("MintC"),
    ]
    for item in items:
        item["grok_max_open_positions"] = 1

    state, summary = paper_trader.process_cycle(
        items,
        now=NOW,
    )

    assert summary["open_positions"] == 1
    assert len(state["positions"]) == 1
    assert sum(
        item["reason"] == "MAX_OPEN_POSITIONS"
        for item in summary["decisions"]
    ) == 2


def test_missing_grok_capital_directive_blocks_paper_entry():
    item = candidate()
    item.pop("grok_max_daily_loss_pct")

    state, summary = paper_trader.process_cycle(
        [item],
        now=NOW,
    )

    assert state["positions"] == {}
    assert summary["decisions"][0]["status"] == "BLOCKED"
    assert summary["decisions"][0]["reason"] == "GROK_CAPITAL_DIRECTIVE_REQUIRED"


def test_grok_can_only_reduce_exposure_and_daily_loss_limits():
    item = candidate()
    item["grok_max_total_exposure_pct"] = 5.0
    item["grok_max_daily_loss_pct"] = 1.0
    state, summary = paper_trader.process_cycle([item], now=NOW)

    opened = summary["entries_opened"][0]
    assert opened["risk_budget_usd"] > 0
    assert len(state["positions"]) == 1

    # The approved position snapshot records the reduced global limits.
    position = next(iter(state["positions"].values()))
    assert position["policy_snapshot"]["max_total_exposure_pct"] <= 5.0
    assert position["policy_snapshot"]["daily_loss_limit_pct"] <= 1.0


def test_legacy_position_snapshot_migrates_with_full_risk_multiplier(tmp_path):
    state, _ = paper_trader.process_cycle([candidate()], now=NOW)
    position = state["positions"]["MintA"]
    position["policy_snapshot"].pop("risk_multiplier")
    position["policy_snapshot"].pop("effective_risk_per_trade_pct")
    position.pop("risk_multiplier", None)

    state_file = tmp_path / "legacy_paper_state.json"
    state_file.write_text(json.dumps(state), encoding="utf-8")

    loaded = paper_trader.load_state(state_file)

    migrated = loaded["positions"]["MintA"]
    assert migrated["risk_multiplier"] == 1.0
    assert migrated["policy_snapshot"]["risk_multiplier"] == 1.0
    assert migrated["policy_snapshot"]["effective_risk_per_trade_pct"] == 1.0



def test_conditional_paper_entry_rejects_full_risk_multiplier():
    item = candidate()
    item["security_conditional"] = True
    item["risk_multiplier"] = 1.0

    state, summary = paper_trader.process_cycle([item], now=NOW)

    assert state["positions"] == {}
    assert summary["decisions"][0]["reason"] == (
        "CONDITIONAL_RISK_MULTIPLIER_REQUIRED"
    )



def test_unquoted_position_is_written_off_after_configured_missing_cycles():
    state, _ = paper_trader.process_cycle([candidate()], now=NOW)
    for minute in (1, 2, 3):
        state, summary = paper_trader.process_cycle(
            [],
            state=state,
            quotes={},
            now=NOW + timedelta(minutes=minute),
        )

    assert state["positions"] == {}
    assert len(summary["exits_closed"]) == 1
    trade = summary["exits_closed"][0]
    assert trade["exit_reason"] == "RUG_WRITE_OFF_NO_VALID_QUOTE"
    assert trade["realized_pnl_usd"] < 0
    assert trade["pessimistic_realized_pnl_usd"] == trade["realized_pnl_usd"]


def test_liquidity_collapse_writes_off_position():
    state, _ = paper_trader.process_cycle([candidate()], now=NOW)
    state, summary = paper_trader.process_cycle(
        [],
        state=state,
        quotes={
            "MintA": {
                **quote(0.95, NOW + timedelta(minutes=1)),
                "liquidity_usd": 4_000.0,
            }
        },
        now=NOW + timedelta(minutes=1),
    )

    assert state["positions"] == {}
    assert summary["exits_closed"][0]["exit_reason"] == (
        "RUG_WRITE_OFF_LIQUIDITY_COLLAPSE"
    )
    assert summary["exits_closed"][0]["realized_pnl_usd"] < 0


def test_slippage_increases_with_order_size_relative_to_liquidity():
    small = paper_trader._effective_slippage_bps(100.0, 10_000.0)
    large = paper_trader._effective_slippage_bps(5_000.0, 10_000.0)

    assert large > small


def test_closed_trade_reports_pessimistic_pnl_below_nominal():
    state, _ = paper_trader.process_cycle([candidate()], now=NOW)
    position = state["positions"]["MintA"]
    close_time = NOW + timedelta(minutes=1)
    state, summary = paper_trader.process_cycle(
        [],
        state=state,
        quotes={
            "MintA": quote(position["stop_loss_price"] * 0.99, close_time)
        },
        now=close_time,
    )

    trade = summary["exits_closed"][0]
    assert trade["pessimistic_realized_pnl_usd"] <= trade["realized_pnl_usd"]
    assert "pessimistic_unrealized_pnl" in summary
    assert "pessimistic_equity" in summary


def test_exits_only_main_manages_existing_position_without_grok(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(paper_trader.settings, "PAPER_TRADING_ENABLED", True)
    monkeypatch.setattr(paper_trader, "STATE_FILE", tmp_path / "state.json")
    monkeypatch.setattr(paper_trader, "OUTPUT_FILE", tmp_path / "paper.json")

    state, _ = paper_trader.process_cycle([candidate()], now=NOW)
    paper_trader.save_state(state)
    position = state["positions"]["MintA"]
    close_time = datetime.now(timezone.utc)

    monkeypatch.setattr(
        paper_trader,
        "_collect_quotes",
        lambda candidates, state, now: {
            "MintA": quote(position["stop_loss_price"] * 0.99, now)
        },
    )

    result = paper_trader.main(
        cycle_id="grok-unavailable",
        grok_result=None,
        manage_exits_only=True,
    )

    persisted = paper_trader.load_state()
    assert result["entry_mode"] == "EXITS_ONLY"
    assert result["new_entries_allowed"] is False
    assert len(result["exits_closed"]) == 1
    assert result["exits_closed"][0]["exit_reason"] == "STOP_LOSS"
    assert persisted["positions"] == {}



def test_collect_quotes_refreshes_each_open_position_without_current_cycle_quote(
    monkeypatch,
):
    from agents import scout

    state, _ = paper_trader.process_cycle([candidate()], now=NOW)
    refresh_time = NOW + timedelta(seconds=10)
    calls = []

    pair = {
        "baseToken": {"address": "MintA"},
        "pairAddress": "PoolA",
        "priceUsd": "1.2",
        "priceUpdatedAt": refresh_time.isoformat(),
        "liquidity": {"usd": 40000},
    }
    monkeypatch.setattr(
        scout, "fetch_pairs",
        lambda mints: calls.append(list(mints)) or [pair],
    )
    monkeypatch.setattr(
        scout, "select_best_pair",
        lambda mint, pairs: pairs[0] if mint == "MintA" else None,
    )
    monkeypatch.setattr(
        scout, "extract_metrics",
        lambda selected: {
            "price_usd": 1.2,
            "price_observed_at": refresh_time.isoformat(),
            "price_timestamp_quality": "PROVIDER",
            "liquidity": 40000.0,
        },
    )

    quotes = paper_trader._collect_quotes([], state, refresh_time)

    assert calls == [["MintA"]]
    assert quotes["MintA"]["price_usd"] == 1.2
    assert quotes["MintA"]["liquidity_usd"] == 40000.0


def test_collect_quotes_prefers_current_cycle_quote_over_stored_position_mark(
    monkeypatch,
):
    state, _ = paper_trader.process_cycle([candidate()], now=NOW)
    current_time = NOW + timedelta(seconds=10)
    item = candidate(price=1.15, now=current_time)
    item["market_data"]["liquidity"] = 45000.0

    quotes = paper_trader._collect_quotes([item], state, current_time)

    assert quotes["MintA"]["price_usd"] == 1.15
    assert quotes["MintA"]["liquidity_usd"] == 45000.0


def test_closed_trade_updates_aggregate_pessimistic_realized_pnl():
    state, _ = paper_trader.process_cycle([candidate()], now=NOW)
    position = state["positions"]["MintA"]
    close_time = NOW + timedelta(minutes=1)
    state, summary = paper_trader.process_cycle(
        [],
        state=state,
        quotes={
            "MintA": quote(position["stop_loss_price"] * 0.99, close_time)
        },
        now=close_time,
    )

    trade = summary["exits_closed"][0]
    assert trade["pessimistic_realized_pnl_usd"] <= trade["realized_pnl_usd"]
    assert summary["pessimistic_realized_pnl"] == (
        trade["pessimistic_realized_pnl_usd"]
    )
    assert summary["pessimistic_total_pnl"] == (
        trade["pessimistic_realized_pnl_usd"]
    )



def test_closed_trade_preserves_grok_filter_risk_and_capital_attribution():
    item = candidate()
    item.update({
        "grok_score": 91,
        "grok_security_assessment": "CLEAR",
        "opportunity_score": 84.5,
        "filter_status": "PASSED",
        "risk_status": "ELIGIBLE_FOR_SIMULATION",
    })
    cycle_id = "phase3-attribution-cycle"
    grok_result = {
        "cycle_id": cycle_id,
        "assessed_at": NOW.isoformat(),
        "status": "COMPLETED",
        "model": "test-model",
    }
    state, _ = paper_trader.process_cycle(
        [item],
        now=NOW,
        cycle_id=cycle_id,
        grok_context=grok_result,
    )
    position = state["positions"]["MintA"]
    assert position["grok_cycle_id"] == cycle_id
    assert position["grok_assessed_at"] == NOW.isoformat()
    assert position["grok_decision"] == "APPROVE"
    assert position["grok_score"] == 91
    assert position["filter_status"] == "PASSED"
    assert position["risk_status"] == "ELIGIBLE_FOR_SIMULATION"
    assert position["risk_budget_usd"] > 0
    assert position["estimated_stop_loss_usd"] > 0

    close_time = NOW + timedelta(minutes=1)
    state, summary = paper_trader.process_cycle(
        [],
        state=state,
        quotes={
            "MintA": quote(position["stop_loss_price"] * 0.99, close_time)
        },
        now=close_time,
    )
    trade = summary["exits_closed"][0]
    assert state["trade_history"][-1]["trade_id"] == trade["trade_id"]
    assert trade["grok_cycle_id"] == cycle_id
    assert trade["grok_assessed_at"] == NOW.isoformat()
    assert trade["grok_decision"] == "APPROVE"
    assert trade["grok_score"] == 91
    assert trade["opportunity_score"] == 84.5
    assert trade["filter_status"] == "PASSED"
    assert trade["risk_status"] == "ELIGIBLE_FOR_SIMULATION"
    assert trade["risk_budget_usd"] > 0
    assert trade["estimated_stop_loss_usd"] > 0



def test_closed_trade_preserves_grok_filter_risk_and_capital_attribution():
    item = candidate()
    item.update({
        "grok_score": 91,
        "grok_security_assessment": "CLEAR",
        "opportunity_score": 84.5,
        "filter_status": "PASSED",
        "risk_status": "ELIGIBLE_FOR_SIMULATION",
    })
    cycle_id = "phase3-attribution-cycle"
    grok_result = {
        "cycle_id": cycle_id,
        "assessed_at": NOW.isoformat(),
        "status": "COMPLETED",
        "model": "test-model",
    }
    state, _ = paper_trader.process_cycle(
        [item],
        now=NOW,
        cycle_id=cycle_id,
        grok_context=grok_result,
    )
    position = state["positions"]["MintA"]
    assert position["grok_cycle_id"] == cycle_id
    assert position["grok_assessed_at"] == NOW.isoformat()
    assert position["grok_decision"] == "APPROVE"
    assert position["grok_score"] == 91
    assert position["filter_status"] == "PASSED"
    assert position["risk_status"] == "ELIGIBLE_FOR_SIMULATION"
    assert position["risk_budget_usd"] > 0
    assert position["estimated_stop_loss_usd"] > 0

    close_time = NOW + timedelta(minutes=1)
    state, summary = paper_trader.process_cycle(
        [],
        state=state,
        quotes={
            "MintA": quote(position["stop_loss_price"] * 0.99, close_time)
        },
        now=close_time,
    )
    trade = summary["exits_closed"][0]
    assert state["trade_history"][-1]["trade_id"] == trade["trade_id"]
    assert trade["grok_cycle_id"] == cycle_id
    assert trade["grok_assessed_at"] == NOW.isoformat()
    assert trade["grok_decision"] == "APPROVE"
    assert trade["grok_score"] == 91
    assert trade["opportunity_score"] == 84.5
    assert trade["filter_status"] == "PASSED"
    assert trade["risk_status"] == "ELIGIBLE_FOR_SIMULATION"
    assert trade["risk_budget_usd"] > 0
    assert trade["estimated_stop_loss_usd"] > 0
