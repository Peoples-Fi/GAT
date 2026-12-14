from pathlib import Path
from agents import executor


def valid_candidate():
    return {
        "mint": "TestMint123",
        "symbol": "TEST",
        "risk_status": "ELIGIBLE_FOR_SIMULATION",
        "simulation_allowed": True,
        "trading_allowed": False,
        "risk_multiplier": 1.0,
        "grok_status": "COMPLETED",
        "grok_decision": "APPROVE",
        "grok_security_assessment": "CLEAR",
        "grok_required_checks": [],
        "grok_risk_multiplier": 1.0,
        "grok_risk_budget_multiplier": 1.0,
        "grok_capital_posture": "BALANCED",
        "grok_max_open_positions": 3,
        "grok_max_total_exposure_pct": 20.0,
        "grok_max_daily_loss_pct": 3.0,
    }


def test_approved_candidate_allows_simulation():
    result = executor.evaluate_execution(valid_candidate())
    assert result["execution_status"] == "SIMULATION_APPROVED"
    assert result["simulation_approved"] is True
    assert result["live_execution"] is False
    assert result["order_submitted"] is False
    assert result["position_size_usd"] == 0.0


def test_blocked_risk_candidate_is_rejected():
    candidate = valid_candidate()
    candidate["risk_status"] = "BLOCKED"
    result = executor.evaluate_execution(candidate)
    assert result["execution_status"] == "BLOCKED"
    assert result["simulation_approved"] is False


def test_simulation_not_allowed_is_rejected():
    candidate = valid_candidate()
    candidate["simulation_allowed"] = False
    result = executor.evaluate_execution(candidate)
    assert result["simulation_approved"] is False


def test_live_trading_true_is_rejected():
    candidate = valid_candidate()
    candidate["trading_allowed"] = True
    result = executor.evaluate_execution(candidate)
    assert result["simulation_approved"] is False
    assert result["live_execution"] is False


def test_missing_risk_status_is_rejected():
    candidate = valid_candidate()
    del candidate["risk_status"]
    result = executor.evaluate_execution(candidate)
    assert result["simulation_approved"] is False


def test_empty_candidates():
    assert executor.evaluate_candidates([]) == []


def test_live_execution_is_always_false():
    result = executor.evaluate_execution(valid_candidate())
    assert result["live_execution"] is False
    assert result["order_submitted"] is False


def test_main_removes_stale_output_when_input_is_missing(
    tmp_path, monkeypatch
):
    output = tmp_path / "execution_results.json"
    missing_input = tmp_path / "missing_risk_results.json"
    output.write_text('[{"simulation_approved": true}]', encoding="utf-8")

    monkeypatch.setattr(executor, "INPUT", missing_input)
    monkeypatch.setattr(executor, "OUTPUT", output)

    try:
        executor.main()
    except FileNotFoundError:
        pass
    else:
        raise AssertionError("Expected missing input failure")

    assert not output.exists()
    assert not output.with_name(output.name + ".tmp").exists()


def test_main_removes_stale_output_when_input_is_invalid(
    tmp_path, monkeypatch
):
    output = tmp_path / "execution_results.json"
    input_file = tmp_path / "risk_results.json"
    output.write_text('[{"simulation_approved": true}]', encoding="utf-8")
    input_file.write_text('{"invalid": true}', encoding="utf-8")

    monkeypatch.setattr(executor, "INPUT", input_file)
    monkeypatch.setattr(executor, "OUTPUT", output)

    try:
        executor.main()
    except ValueError:
        pass
    else:
        raise AssertionError("Expected invalid input failure")

    assert not output.exists()
    assert not output.with_name(output.name + ".tmp").exists()


def test_main_removes_output_and_temp_when_atomic_replace_fails(
    tmp_path, monkeypatch
):
    output = tmp_path / "execution_results.json"
    input_file = tmp_path / "risk_results.json"

    output.write_text('[{"simulation_approved": true}]', encoding="utf-8")
    input_file.write_text("[]", encoding="utf-8")

    monkeypatch.setattr(executor, "INPUT", input_file)
    monkeypatch.setattr(executor, "OUTPUT", output)

    def fail_replace(self, target):
        raise OSError("Simulated replace failure")

    monkeypatch.setattr(Path, "replace", fail_replace)

    try:
        executor.main()
    except OSError:
        pass
    else:
        raise AssertionError("Expected replace failure")

    assert not output.exists()
    assert not output.with_name(output.name + ".tmp").exists()


def test_load_risk_results_rejects_non_object_entries(
    tmp_path, monkeypatch
):
    input_file = tmp_path / "risk_results.json"
    input_file.write_text('[{"valid": true}, null]', encoding="utf-8")
    monkeypatch.setattr(executor, "INPUT", input_file)

    try:
        executor.load_risk_results()
    except ValueError:
        pass
    else:
        raise AssertionError("Expected invalid candidate failure")


def test_evaluate_execution_rejects_non_object_candidate():
    try:
        executor.evaluate_execution(None)
    except ValueError:
        pass
    else:
        raise AssertionError("Expected invalid candidate failure")



def test_executor_preserves_conditional_risk_multiplier():
    candidate = {
        "mint": "So11111111111111111111111111111111111111112",
        "symbol": "TEST",
        "strategy": "EARLY-STAGE",
        "strategy_version": 0,
        "strategies": ["EARLY-STAGE"],
        "market_data": {
            "price_usd": 0.001,
            "price_observed_at": "2026-12-11T12:00:00+00:00",
        },
        "opportunity_score": 80.0,
        "filter_status": "REVIEW",
        "security_approved": False,
        "security_conditional": True,
        "risk_status": "ELIGIBLE_FOR_SIMULATION",
        "simulation_allowed": True,
        "trading_allowed": False,
        "position_size_usd": 0.0,
        "risk_budget_usd": 0.20,
        "risk_multiplier": 0.5,
        "grok_status": "COMPLETED",
        "grok_decision": "APPROVE",
        "grok_security_assessment": "ELEVATED",
        "grok_required_checks": [],
        "grok_risk_multiplier": 0.5,
        "grok_risk_budget_multiplier": 1.0,
        "grok_capital_posture": "DEFENSIVE",
        "grok_max_open_positions": 2,
        "grok_max_total_exposure_pct": 10.0,
        "grok_max_daily_loss_pct": 1.0,
        "effective_risk_per_trade_pct": 0.5,
    }

    result = executor.evaluate_execution(candidate)

    assert result["simulation_approved"] is True
    assert result["risk_multiplier"] == 0.5
    assert result["effective_risk_per_trade_pct"] == 0.5
    assert result["security_conditional"] is True
    assert result["live_execution"] is False
