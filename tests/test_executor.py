from agents import executor


def valid_candidate():
    return {
        "mint": "TestMint123",
        "symbol": "TEST",
        "risk_status": "ELIGIBLE_FOR_SIMULATION",
        "simulation_allowed": True,
        "trading_allowed": False,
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
