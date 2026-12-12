import json
import os
import stat

import pytest

from agents import executor, listener, paper_trader
from config import settings
from ops import paper_preflight, paper_session


@pytest.fixture
def valid_environment(tmp_path, monkeypatch):
    root = tmp_path / "gat"
    data_dir = root / "data"
    data_dir.mkdir(parents=True)

    env_file = root / ".env"
    env_file.write_text("TEST_PLACEHOLDER=1\n", encoding="utf-8")
    env_file.chmod(0o600)

    expected = {
        "PAPER_INITIAL_CAPITAL": 40.0,
        "PAPER_COMMISSION_RATE": 0.003,
        "PAPER_SLIPPAGE_BPS": 100.0,
        "PAPER_STOP_LOSS_PCT": 15.0,
        "PAPER_TAKE_PROFIT_PCT": 30.0,
        "PAPER_MAX_HOLD_HOURS": 24.0,
        "PAPER_MAX_PRICE_AGE_SECONDS": 60.0,
        "PAPER_REENTRY_COOLDOWN_SECONDS": 3600,
        "PAPER_MIN_POSITION_USD": 1.0,
        "MAX_RISK_PER_TRADE_PCT": 1.0,
        "MAX_DAILY_LOSS_PCT": 3.0,
        "MAX_TOTAL_EXPOSURE_PCT": 20.0,
        "MAX_OPEN_POSITIONS": 3,
    }

    for name, value in expected.items():
        monkeypatch.setattr(settings, name, value, raising=False)

    monkeypatch.setattr(
        settings, "PAPER_TRADING_ENABLED", True, raising=False
    )
    monkeypatch.setattr(
        settings, "LIVE_TRADING_ENABLED", False, raising=False
    )
    monkeypatch.setattr(
        settings, "SOLANA_RPC_URL", "https://rpc.example", raising=False
    )
    monkeypatch.setattr(
        settings, "SOLANA_WS_URL", "wss://rpc.example", raising=False
    )
    monkeypatch.setattr(settings, "DATA_DIR", data_dir, raising=False)
    monkeypatch.setattr(
        settings, "ADAPTIVE_POLICY_FILE", data_dir / "adaptive_strategy_policy.json",
        raising=False,
    )

    monkeypatch.setattr(executor, "LIVE_TRADING_ENABLED", False)
    monkeypatch.setattr(
        listener,
        "resolve_websocket_endpoint",
        lambda **kwargs: "wss://rpc.example",
    )

    paper_constants = {
        "INITIAL_CAPITAL": 40.0,
        "RISK_PER_TRADE_PCT": 1.0,
        "DAILY_LOSS_LIMIT_PCT": 3.0,
        "MAX_TOTAL_EXPOSURE_PCT": 20.0,
        "MAX_OPEN_POSITIONS": 3,
        "COMMISSION_RATE": 0.003,
        "SLIPPAGE_BPS": 100.0,
        "STOP_LOSS_PCT": 15.0,
        "TAKE_PROFIT_PCT": 30.0,
        "MAX_HOLD_HOURS": 24.0,
        "MAX_PRICE_AGE_SECONDS": 60.0,
        "REENTRY_COOLDOWN_SECONDS": 3600,
        "MIN_POSITION_USD": 1.0,
    }

    for name, value in paper_constants.items():
        monkeypatch.setattr(paper_trader, name, value)

    state_file = data_dir / "paper_trading_state.json"
    output_file = data_dir / "paper_trading_results.json"
    progress_file = data_dir / "paper_session_progress.json"

    monkeypatch.setattr(paper_trader, "STATE_FILE", state_file)
    monkeypatch.setattr(paper_trader, "OUTPUT_FILE", output_file)
    monkeypatch.setattr(paper_session, "PROGRESS_FILE", progress_file)

    state = paper_trader.create_initial_state()
    state["cycle_count"] = 94
    paper_trader.save_state(state, state_file)
    state_file.chmod(0o600)

    output = {
        "cash_balance": 40.0,
        "cycle_count": 94,
        "open_positions": 0,
        "live_execution": False,
        "orders_submitted": 0,
    }
    output_file.write_text(json.dumps(output), encoding="utf-8")
    output_file.chmod(0o600)

    progress = paper_session.create_progress(
        completed_seconds=4222.315,
    )
    paper_session.save_progress(progress, progress_file)

    monkeypatch.setattr(paper_preflight, "ROOT", root)

    return {
        "root": root,
        "data": data_dir,
        "state": state_file,
        "output": output_file,
        "progress": progress_file,
    }


def run_valid_preflight():
    return paper_preflight.run_preflight(check_cwd=False)


def test_preflight_accepts_existing_paper_account(valid_environment):
    assert run_valid_preflight() is True


def test_preflight_does_not_modify_existing_paper_files(valid_environment):
    paths = [
        valid_environment["state"],
        valid_environment["output"],
        valid_environment["progress"],
    ]
    before = {path: path.read_bytes() for path in paths}

    assert run_valid_preflight() is True

    after = {path: path.read_bytes() for path in paths}
    assert after == before


def test_preflight_rejects_live_trading_in_executor(
    valid_environment,
    monkeypatch,
):
    monkeypatch.setattr(executor, "LIVE_TRADING_ENABLED", True)

    with pytest.raises(
        paper_preflight.PreflightError,
        match="Trading real desactivado en EXECUTOR",
    ):
        run_valid_preflight()


def test_preflight_rejects_live_trading_in_settings(
    valid_environment,
    monkeypatch,
):
    monkeypatch.setattr(settings, "LIVE_TRADING_ENABLED", True)

    with pytest.raises(
        paper_preflight.PreflightError,
        match="Trading real desactivado en settings",
    ):
        run_valid_preflight()


def test_preflight_rejects_missing_existing_state(valid_environment):
    valid_environment["state"].unlink()

    with pytest.raises(
        paper_preflight.PreflightError,
        match="Cuenta PAPER existente",
    ):
        run_valid_preflight()


def test_preflight_rejects_missing_duration_progress(valid_environment):
    valid_environment["progress"].unlink()

    with pytest.raises(
        paper_preflight.PreflightError,
        match="Registro de duración PAPER",
    ):
        run_valid_preflight()


def test_preflight_accepts_recoverable_active_checkpoint(
    valid_environment,
):
    progress = paper_session.load_progress(
        valid_environment["progress"]
    )
    progress = paper_session.begin_run(progress)
    progress = paper_session.checkpoint_run(
        progress,
        15,
    )
    paper_session.save_progress(
        progress,
        valid_environment["progress"],
    )

    assert run_valid_preflight() is True


def test_preflight_rejects_inconsistent_result_cycle_count(
    valid_environment,
):
    path = valid_environment["output"]
    output = json.loads(path.read_text(encoding="utf-8"))
    output["cycle_count"] = 93
    path.write_text(json.dumps(output), encoding="utf-8")
    path.chmod(0o600)

    with pytest.raises(
        paper_preflight.PreflightError,
        match="Contador de resultados coincide",
    ):
        run_valid_preflight()


def test_preflight_rejects_historical_live_execution(
    valid_environment,
):
    path = valid_environment["output"]
    output = json.loads(path.read_text(encoding="utf-8"))
    output["live_execution"] = True
    path.write_text(json.dumps(output), encoding="utf-8")
    path.chmod(0o600)

    with pytest.raises(
        paper_preflight.PreflightError,
        match="Resultados históricos confirman LIVE desactivado",
    ):
        run_valid_preflight()


def test_preflight_rejects_insecure_state_permissions(
    valid_environment,
):
    valid_environment["state"].chmod(0o644)

    with pytest.raises(
        paper_preflight.PreflightError,
        match="Cuenta PAPER existente tiene permisos 600",
    ):
        run_valid_preflight()


def test_preflight_rejects_corrupt_adaptive_policy(valid_environment):
    policy_path = valid_environment["data"] / "adaptive_strategy_policy.json"
    policy_path.write_text("{invalid", encoding="utf-8")

    with pytest.raises(
        paper_preflight.PreflightError,
        match="política adaptativa RISK/FILTER no es válida",
    ):
        run_valid_preflight()
