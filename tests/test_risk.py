import hashlib
import json

import pytest

from agents import risk


def _policy_validation_artifacts(tmp_path, comparison_id):
    artifacts = []
    for gate in ("BACKTEST", "SHADOW", "PAPER_COMPARISON"):
        filename = f"{gate.lower()}-report.json"
        raw = json.dumps({
            "gate": gate, "comparison_id": comparison_id, "passed": True,
        }, sort_keys=True).encode("utf-8")
        (tmp_path / filename).write_bytes(raw)
        artifacts.append({
            "gate": gate,
            "file": filename,
            "sha256": hashlib.sha256(raw).hexdigest(),
        })
    return {"passed": True, "comparison_id": comparison_id, "artifacts": artifacts}


def make_candidate(**overrides):
    candidate = {
        "mint": "11111111111111111111111111111111",
        "symbol": "TEST",
        "opportunity_score": 85,
        "decision": "TRADE_CANDIDATE",
        "filter_status": "PASSED",
        "security_approved": True,
        "trading_allowed": False,
        "grok_status": "COMPLETED",
        "grok_decision": "APPROVE",
        "grok_security_assessment": "CLEAR",
        "grok_risk_multiplier": 1.0,
        "grok_portfolio_directive": {
            "capital_posture": "BALANCED",
            "risk_budget_multiplier": 1.0,
            "max_open_positions": 3,
            "max_total_exposure_pct": 20.0,
            "max_daily_loss_pct": 3.0,
        },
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




def test_grok_reject_blocks_even_when_filter_passed():
    result = risk.evaluate_candidate(
        make_candidate(grok_decision="REJECT")
    )
    assert result["risk_status"] == "BLOCKED"
    assert result["simulation_allowed"] is False


def test_missing_grok_approval_blocks_candidate():
    result = risk.evaluate_candidate(
        make_candidate(grok_status="DISABLED", grok_decision=None)
    )
    assert result["risk_status"] == "BLOCKED"
    assert any("GROK DIRECTOR approval" in reason for reason in result["reasons"])


def test_grok_insufficient_security_data_blocks_candidate():
    result = risk.evaluate_candidate(
        make_candidate(grok_security_assessment="INSUFFICIENT_DATA")
    )
    assert result["risk_status"] == "BLOCKED"


def test_grok_can_tighten_but_never_expand_hard_capital_limits():
    result = risk.evaluate_candidate(
        make_candidate(grok_portfolio_directive={
            "capital_posture": "AGGRESSIVE",
            "risk_budget_multiplier": 0.25,
            "max_open_positions": 99,
            "max_total_exposure_pct": 99.0,
            "max_daily_loss_pct": 99.0,
        })
    )
    assert result["risk_status"] == "ELIGIBLE_FOR_SIMULATION"
    assert result["risk_multiplier"] == 0.25
    assert result["grok_max_open_positions"] == risk.MAX_OPEN_POSITIONS
    assert result["grok_max_total_exposure_pct"] == risk.MAX_TOTAL_EXPOSURE_PCT
    assert result["grok_max_daily_loss_pct"] == risk.MAX_DAILY_LOSS_PCT


def test_empty_candidate_list_returns_empty_results():
    assert risk.evaluate_candidates([]) == []


def test_non_finite_opportunity_scores_are_blocked():
    for value in (float("nan"), float("inf"), float("-inf")):
        result = risk.evaluate_candidate(
            make_candidate(opportunity_score=value)
        )

        assert result["risk_status"] == "BLOCKED"
        assert result["simulation_allowed"] is False
        assert "Opportunity score must be finite" in result["reasons"]


def test_missing_or_empty_mint_is_blocked():
    for mint in (None, "", "   "):
        result = risk.evaluate_candidate(
            make_candidate(mint=mint)
        )

        assert result["risk_status"] == "BLOCKED"
        assert result["simulation_allowed"] is False
        assert "Valid token mint is required" in result["reasons"]


def test_invalid_solana_mints_are_blocked():
    invalid_mints = (
        "MINT_A",
        "0OIl",
        "111",
        "1111111111111111111111111111111",
        "111111111111111111111111111111111",
        " 11111111111111111111111111111111",
        "11111111111111111111111111111111 ",
    )

    for mint in invalid_mints:
        result = risk.evaluate_candidate(make_candidate(mint=mint))

        assert result["risk_status"] == "BLOCKED", mint
        assert result["simulation_allowed"] is False, mint
        assert "Valid token mint is required" in result["reasons"]


def test_valid_solana_mint_is_accepted():
    mint = "11111111111111111111111111111111"

    assert risk.is_valid_solana_mint(mint) is True

    result = risk.evaluate_candidate(make_candidate(mint=mint))

    assert result["risk_status"] == "ELIGIBLE_FOR_SIMULATION"
    assert result["simulation_allowed"] is True

def test_main_removes_stale_output_when_input_loading_fails(tmp_path, monkeypatch):
    output = tmp_path / "risk_results.json"
    output.write_text('[{"stale": true}]', encoding="utf-8")

    monkeypatch.setattr(risk, "OUTPUT", output)

    def fail_loading():
        raise FileNotFoundError("Simulated missing input")

    monkeypatch.setattr(risk, "load_analyst_results", fail_loading)

    with pytest.raises(FileNotFoundError):
        risk.main()

    assert not output.exists()


def test_main_removes_temporary_file_when_replace_fails(tmp_path, monkeypatch):
    output = tmp_path / "risk_results.json"
    monkeypatch.setattr(risk, "OUTPUT", output)
    monkeypatch.setattr(risk, "load_analyst_results", lambda: [])
    monkeypatch.setattr(risk, "evaluate_candidates", lambda candidates: [])

    def fail_replace(self, target):
        raise OSError("Simulated replace failure")

    monkeypatch.setattr(risk.Path, "replace", fail_replace)

    import pytest
    with pytest.raises(OSError, match="Simulated replace failure"):
        risk.main()

    assert not output.exists()
    assert not output.with_name(output.name + ".tmp").exists()



def test_ranker_watch_decision_blocks_even_if_filter_passed():
    result = risk.evaluate_candidate(make_candidate(decision="WATCH"))
    assert result["risk_status"] == "BLOCKED"
    assert result["simulation_allowed"] is False


def test_ranker_low_opportunity_decision_blocks():
    result = risk.evaluate_candidate(make_candidate(decision="LOW_OPPORTUNITY"))
    assert result["simulation_allowed"] is False


def test_critical_security_assessment_blocks_even_if_filter_passed():
    result = risk.evaluate_candidate(
        make_candidate(
            security_assessment={
                "severity": "CRITICAL",
                "critical_findings": ["Active mint authority"],
                "verification_complete": True,
            }
        )
    )
    assert result["simulation_allowed"] is False


def test_incomplete_security_assessment_blocks_even_if_filter_passed():
    result = risk.evaluate_candidate(
        make_candidate(
            security_assessment={
                "severity": "UNVERIFIED",
                "critical_findings": [],
                "verification_complete": False,
            }
        )
    )
    assert result["simulation_allowed"] is False



def test_allowlisted_review_is_simulation_eligible_at_half_risk():
    result = risk.evaluate_candidate(
        make_candidate(
            filter_status="REVIEW",
            security_approved=False,
            security_conditional=True,
            decision="TRADE_CANDIDATE",
            security_assessment={
                "severity": "ELEVATED",
                "verification_complete": True,
                "conditional_eligible": True,
                "critical_findings": [],
                "elevated_findings": ["RugCheck moderate risk score: 25"],
                "verification_gaps": [],
            },
        )
    )

    assert result["risk_status"] == "ELIGIBLE_FOR_SIMULATION"
    assert result["simulation_allowed"] is True
    assert result["security_approved"] is False
    assert result["security_conditional"] is True
    assert result["risk_multiplier"] == 0.5
    assert result["effective_risk_per_trade_pct"] == 0.5
    assert result["risk_budget_usd"] == 0.2
    assert result["trading_allowed"] is False


def test_conditional_flag_without_allowlisted_assessment_is_blocked():
    result = risk.evaluate_candidate(
        make_candidate(
            filter_status="REVIEW",
            security_approved=False,
            security_conditional=True,
            decision="TRADE_CANDIDATE",
            security_assessment={
                "severity": "ELEVATED",
                "verification_complete": False,
                "conditional_eligible": False,
                "critical_findings": [],
                "elevated_findings": ["RugCheck moderate risk score: 25"],
                "verification_gaps": ["RPC data unavailable"],
            },
        )
    )

    assert result["risk_status"] == "BLOCKED"
    assert result["simulation_allowed"] is False


def test_risk_uses_active_adaptive_policy_for_simulation_budget(tmp_path, monkeypatch):
    from agents import adaptive_policy

    policy_path = tmp_path / "adaptive_policy.json"
    proposal = adaptive_policy.propose_policy(
        policy_path,
        {"risk_per_trade_pct": 0.5},
        "Lower risk during a volatile regime.",
    )
    adaptive_policy.activate_policy(
        policy_path,
        proposal["proposal_id"],
        _policy_validation_artifacts(tmp_path, "risk-test-001"),
    )
    monkeypatch.setattr(
        risk.settings, "ADAPTIVE_POLICY_FILE", policy_path
    )

    result = risk.evaluate_candidate(make_candidate())

    assert result["simulation_allowed"] is True
    assert result["effective_risk_per_trade_pct"] == 0.5
    assert result["risk_budget_usd"] == 0.2
    assert result["active_policy_version"] == 1


def test_risk_blocks_when_adaptive_policy_is_corrupt(tmp_path, monkeypatch):
    policy_path = tmp_path / "adaptive_policy.json"
    policy_path.write_text("{invalid", encoding="utf-8")
    monkeypatch.setattr(
        risk.settings, "ADAPTIVE_POLICY_FILE", policy_path
    )

    result = risk.evaluate_candidate(make_candidate())

    assert result["risk_status"] == "BLOCKED"
    assert result["simulation_allowed"] is False
    assert "Active adaptive policy is unavailable or invalid" in result["reasons"]
    assert result["effective_risk_per_trade_pct"] == 0.0
