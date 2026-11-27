from agents import risk


def make_candidate(**overrides):
    candidate = {
        "mint": "MINT_A",
        "symbol": "TEST",
        "opportunity_score": 85,
        "filter_status": "PASSED",
        "security_approved": True,
        "trading_allowed": False,
    }
    candidate.update(overrides)
    return candidate


def test_passed_candidate_is_eligible_for_simulation():
    result = risk.evaluate_candidate(make_candidate())

    assert result["risk_status"] == "ELIGIBLE_FOR_SIMULATION"
    assert result["simulation_allowed"] is True
    assert result["trading_allowed"] is False
    assert result["position_size_usd"] == 0.0


def test_review_candidate_is_blocked():
    result = risk.evaluate_candidate(
        make_candidate(filter_status="REVIEW", security_approved=False)
    )

    assert result["risk_status"] == "BLOCKED"
    assert result["simulation_allowed"] is False


def test_rejected_candidate_is_blocked():
    result = risk.evaluate_candidate(
        make_candidate(filter_status="REJECTED", security_approved=False)
    )

    assert result["simulation_allowed"] is False


def test_security_approval_cannot_override_review_status():
    result = risk.evaluate_candidate(
        make_candidate(filter_status="REVIEW", security_approved=True)
    )

    assert result["risk_status"] == "BLOCKED"


def test_low_opportunity_score_is_blocked():
    result = risk.evaluate_candidate(
        make_candidate(opportunity_score=59)
    )

    assert result["simulation_allowed"] is False


def test_missing_opportunity_score_is_blocked():
    result = risk.evaluate_candidate(
        make_candidate(opportunity_score=None)
    )

    assert result["simulation_allowed"] is False


def test_invalid_opportunity_score_is_blocked():
    result = risk.evaluate_candidate(
        make_candidate(opportunity_score="invalid")
    )

    assert result["simulation_allowed"] is False


def test_out_of_range_opportunity_score_is_blocked():
    result = risk.evaluate_candidate(
        make_candidate(opportunity_score=150)
    )

    assert result["simulation_allowed"] is False


def test_trading_enabled_candidate_is_blocked():
    result = risk.evaluate_candidate(
        make_candidate(trading_allowed=True)
    )

    assert result["simulation_allowed"] is False
    assert result["trading_allowed"] is False


def test_empty_candidate_list_returns_empty_results():
    assert risk.evaluate_candidates([]) == []
