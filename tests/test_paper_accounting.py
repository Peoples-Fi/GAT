
from datetime import datetime, timedelta, timezone

import pytest

from agents import paper_trader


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
    monkeypatch.setattr(
        paper_trader, "POLICY_FILE", tmp_path / "adaptive_policy.json"
    )


def make_candidate(now):
    return {
        "mint": "AccountingTestMint",
        "symbol": "ACCOUNT",
        "strategy": "EARLY-STAGE",
        "execution_status": "SIMULATION_APPROVED",
        "simulation_approved": True,
        "live_execution": False,
        "order_submitted": False,
        "grok_status": "COMPLETED",
        "grok_decision": "APPROVE",
        "grok_capital_posture": "BALANCED",
        "grok_risk_budget_multiplier": 1.0,
        "grok_risk_multiplier": 1.0,
        "grok_max_open_positions": 3,
        "grok_max_total_exposure_pct": 20.0,
        "grok_max_daily_loss_pct": 3.0,
        "market_data": {
            "price_usd": 1.0,
            "price_observed_at": now.isoformat(),
            "price_timestamp_quality": "PROVIDER",
            "liquidity": 50_000.0,
        },
    }


def make_quote(price, now):
    return {
        "price_usd": price,
        "price_observed_at": now.isoformat(),
        "price_timestamp_quality": "PROVIDER",
    }


def assert_equity_reconciles(state, summary, tolerance=1e-9):
    expected = (
        state["initial_capital"]
        + summary["realized_pnl"]
        + summary["unrealized_pnl"]
    )

    assert abs(summary["equity"] - expected) <= tolerance


def test_ledger_reconciles_across_restart_and_stop_loss(tmp_path):
    state_file = tmp_path / "paper_state.json"

    # 1. Capital inicial y apertura.
    state, opening_summary = paper_trader.process_cycle(
        [make_candidate(NOW)],
        now=NOW,
    )

    assert state["initial_capital"] == 40.0
    assert len(state["positions"]) == 1
    assert opening_summary["entries_opened"][0]["entry_fee_usd"] > 0

    assert_equity_reconciles(state, opening_summary)

    # 2. Persistir y simular un reinicio del proceso.
    paper_trader.save_state(state, state_file)
    state = paper_trader.load_state(state_file, now=NOW)

    assert len(state["positions"]) == 1
    assert state["cash_balance"] < 40.0

    # 3. Actualizar precio sin cerrar la posición.
    mark_time = NOW + timedelta(minutes=1)

    state, mark_summary = paper_trader.process_cycle(
        [],
        state=state,
        quotes={
            "AccountingTestMint": make_quote(0.95, mark_time)
        },
        now=mark_time,
    )

    assert len(state["positions"]) == 1
    assert_equity_reconciles(state, mark_summary)

    paper_trader.save_state(state, state_file)
    state = paper_trader.load_state(state_file, now=mark_time)

    # 4. Ejecutar un stop-loss y registrar todos los costes.
    close_time = mark_time + timedelta(minutes=1)
    position = state["positions"]["AccountingTestMint"]

    stop_fill_reference = (
        position["stop_loss_price"] * 0.99
    )

    closed_state, close_summary = paper_trader.process_cycle(
        [],
        state=state,
        quotes={
            "AccountingTestMint": make_quote(
                stop_fill_reference,
                close_time,
            )
        },
        now=close_time,
    )

    assert closed_state["positions"] == {}
    assert len(closed_state["trade_history"]) == 1

    trade = closed_state["trade_history"][0]

    assert trade["exit_reason"] == "STOP_LOSS"
    assert trade["entry_fee_usd"] > 0
    assert trade["exit_fee_usd"] > 0
    assert trade["total_fees_usd"] == pytest.approx(
        trade["entry_fee_usd"] + trade["exit_fee_usd"]
    )

    assert trade["realized_pnl_usd"] == pytest.approx(
        trade["gross_pnl_usd"] - trade["total_fees_usd"]
    )

    assert closed_state["realized_pnl"] == pytest.approx(
        trade["realized_pnl_usd"]
    )

    # 5. Con la posición cerrada, equity debe coincidir con efectivo.
    assert close_summary["open_positions"] == 0
    assert close_summary["equity"] == pytest.approx(
        close_summary["cash_balance"]
    )

    assert close_summary["equity"] == pytest.approx(
        closed_state["initial_capital"]
        + closed_state["realized_pnl"]
    )

    assert_equity_reconciles(closed_state, close_summary)

    # 6. Persistir el cierre y verificar la recuperación final.
    paper_trader.save_state(closed_state, state_file)

    recovered = paper_trader.load_state(
        state_file,
        now=close_time,
    )

    assert recovered["positions"] == {}
    assert len(recovered["trade_history"]) == 1

    recovered_trade = recovered["trade_history"][0]

    assert recovered_trade["trade_id"] == trade["trade_id"]
    assert recovered_trade["realized_pnl_usd"] == pytest.approx(
        trade["realized_pnl_usd"]
    )

    assert recovered["cash_balance"] == pytest.approx(
        close_summary["cash_balance"]
    )
    assert recovered["realized_pnl"] == pytest.approx(
        close_summary["realized_pnl"]
    )

    assert not state_file.with_name(
        state_file.name + ".tmp"
    ).exists()


def test_multiple_cycles_and_restarts_preserve_account_history(tmp_path):
    state_file = tmp_path / "paper_state.json"
    mint = "AccountingTestMint"

    # CICLO 1: abrir posición.
    state, opening = paper_trader.process_cycle(
        [make_candidate(NOW)],
        now=NOW,
    )

    assert len(state["positions"]) == 1
    trade_id = state["positions"][mint]["trade_id"]
    paper_trader.save_state(state, state_file)

    # REINICIO 1: recuperar la posición.
    state = paper_trader.load_state(state_file, now=NOW)

    assert state["positions"][mint]["trade_id"] == trade_id

    # CICLO 2: el mismo candidato no debe generar otra compra.
    duplicate_time = NOW + timedelta(seconds=30)

    state, duplicate = paper_trader.process_cycle(
        [make_candidate(duplicate_time)],
        state=state,
        now=duplicate_time,
    )

    assert len(state["positions"]) == 1
    assert duplicate["entries_opened"] == []
    assert duplicate["decisions"][0]["reason"] == "POSITION_ALREADY_OPEN"
    assert len(state["trade_history"]) == 0

    paper_trader.save_state(state, state_file)

    # REINICIO 2: conservar ciclo y posición.
    state = paper_trader.load_state(state_file, now=duplicate_time)

    assert state["cycle_count"] == 2
    assert len(state["positions"]) == 1

    # CICLO 3: actualizar valoración sin cerrar.
    mark_time = duplicate_time + timedelta(seconds=30)

    state, marked = paper_trader.process_cycle(
        [],
        state=state,
        quotes={
            mint: make_quote(1.05, mark_time),
        },
        now=mark_time,
    )

    assert len(state["positions"]) == 1
    assert_equity_reconciles(state, marked)

    paper_trader.save_state(state, state_file)

    # REINICIO 3: recuperar precio actualizado.
    state = paper_trader.load_state(state_file, now=mark_time)

    assert state["positions"][mint]["last_price"] == 1.05

    # CICLO 4: cerrar por take-profit.
    position = state["positions"][mint]
    close_time = mark_time + timedelta(minutes=1)
    target_price = position["take_profit_price"] * 1.02

    state, closed = paper_trader.process_cycle(
        [],
        state=state,
        quotes={
            mint: make_quote(target_price, close_time),
        },
        now=close_time,
    )

    assert state["positions"] == {}
    assert len(state["trade_history"]) == 1
    assert closed["exits_closed"][0]["exit_reason"] == "TAKE_PROFIT"

    trade = state["trade_history"][0]

    assert trade["trade_id"] == trade_id
    assert trade["realized_pnl_usd"] > 0
    assert state["realized_pnl"] == pytest.approx(
        trade["realized_pnl_usd"]
    )

    assert closed["equity"] == pytest.approx(
        state["initial_capital"] + state["realized_pnl"]
    )
    assert closed["cash_balance"] == pytest.approx(closed["equity"])
    assert_equity_reconciles(state, closed)

    paper_trader.save_state(state, state_file)

    # REINICIO 4: recuperar el cierre sin duplicar PnL.
    state = paper_trader.load_state(state_file, now=close_time)

    assert state["positions"] == {}
    assert len(state["trade_history"]) == 1
    assert state["realized_pnl"] == pytest.approx(
        trade["realized_pnl_usd"]
    )

    # CICLO 5: impedir reentrada durante el cooldown.
    retry_time = close_time + timedelta(minutes=5)
    retry_candidate = make_candidate(retry_time)
    retry_candidate["market_data"]["price_usd"] = target_price

    state, retry = paper_trader.process_cycle(
        [retry_candidate],
        state=state,
        now=retry_time,
    )

    assert state["positions"] == {}
    assert retry["entries_opened"] == []
    assert retry["decisions"][0]["reason"] == "REENTRY_COOLDOWN"

    assert state["cycle_count"] == 5
    assert len(state["trade_history"]) == 1
    assert len(state["equity_history"]) == 5

    assert state["cash_balance"] == pytest.approx(
        state["initial_capital"] + state["realized_pnl"]
    )

    paper_trader.save_state(state, state_file)

    # REINICIO FINAL: comprobar persistencia completa.
    recovered = paper_trader.load_state(
        state_file,
        now=retry_time,
    )

    assert recovered == state
    assert recovered["positions"] == {}
    assert len(recovered["trade_history"]) == 1
    assert recovered["equity_history"][-1]["equity"] == pytest.approx(
        retry["equity"]
    )
