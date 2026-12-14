import copy

import pytest
from pydantic import ValidationError

from agents.adaptive_policy import BASELINE_POLICY
from agents.llm.director_contract import (
    DIRECTOR_JSON_SCHEMA,
    DirectorDecision,
    director_response_format,
    validate_director_decision,
)


def evidence():
    return [{
        "source_type": "BACKTEST",
        "source_id": "backtest-2026-001",
        "observed_at": "2026-12-08T15:00:00Z",
        "claim": "La política challenger mejoró la expectancy neta.",
    }]


def base_decision(**changes):
    payload = {
        "schema_version": "1.0",
        "action": "NO_CHANGE",
        "summary": "Mantener la política actual.",
        "rationale": "No existe evidencia suficiente para modificarla.",
        "confidence": 0.85,
        "evidence": [],
        "policy_changes": [],
        "strategy_changes": [],
        "required_validation": [],
    }
    payload.update(changes)
    return payload


def test_no_change_decision_is_valid():
    result = validate_director_decision(
        base_decision(),
        BASELINE_POLICY,
    )

    assert result["decision"].action == "NO_CHANGE"
    assert result["proposed_policy"] is None
    assert result["activation_allowed"] is False


def test_policy_proposal_is_validated_without_activation():
    payload = base_decision(
        action="PROPOSE_POLICY",
        summary="Reducir moderadamente el presupuesto de riesgo.",
        rationale="La evidencia histórica apoya una prueba controlada.",
        evidence=evidence(),
        policy_changes=[{
            "parameter": "risk_per_trade_pct",
            "proposed_value": 0.75,
        }],
        required_validation=[
            "BACKTEST",
            "SHADOW",
            "PAPER_COMPARISON",
        ],
    )

    original = copy.deepcopy(BASELINE_POLICY)
    result = validate_director_decision(payload, original)

    assert result["proposed_policy"]["risk_per_trade_pct"] == 0.75
    assert result["active_policy"] == original
    assert original["risk_per_trade_pct"] == 1.0
    assert result["activation_allowed"] is False


def test_proposal_rejects_risk_above_hard_limit():
    payload = base_decision(
        action="PROPOSE_POLICY",
        evidence=evidence(),
        policy_changes=[{
            "parameter": "risk_per_trade_pct",
            "proposed_value": 2.1,
        }],
        required_validation=["BACKTEST", "SHADOW", "PAPER_COMPARISON"],
    )

    with pytest.raises(ValueError):
        validate_director_decision(payload, BASELINE_POLICY)


def test_proposal_rejects_exposure_above_hard_limit():
    payload = base_decision(
        action="PROPOSE_POLICY",
        evidence=evidence(),
        policy_changes=[{
            "parameter": "max_total_exposure_pct",
            "proposed_value": 36.0,
        }],
        required_validation=["BACKTEST", "SHADOW", "PAPER_COMPARISON"],
    )

    with pytest.raises(ValueError):
        validate_director_decision(payload, BASELINE_POLICY)


def test_proposal_rejects_unsupported_parameter():
    payload = base_decision(
        action="PROPOSE_POLICY",
        evidence=evidence(),
        policy_changes=[{
            "parameter": "stop_loss_pct",
            "proposed_value": 25.0,
        }],
        required_validation=["BACKTEST", "SHADOW", "PAPER_COMPARISON"],
    )

    with pytest.raises(ValidationError):
        DirectorDecision.model_validate(payload)


def test_proposal_requires_evidence():
    payload = base_decision(
        action="PROPOSE_POLICY",
        policy_changes=[{
            "parameter": "risk_per_trade_pct",
            "proposed_value": 0.75,
        }],
        required_validation=["BACKTEST", "SHADOW", "PAPER_COMPARISON"],
    )

    with pytest.raises(ValidationError, match="evidencia"):
        DirectorDecision.model_validate(payload)


def test_proposal_requires_all_validation_gates():
    payload = base_decision(
        action="PROPOSE_POLICY",
        evidence=evidence(),
        policy_changes=[{
            "parameter": "risk_per_trade_pct",
            "proposed_value": 0.75,
        }],
        required_validation=["BACKTEST"],
    )

    with pytest.raises(ValidationError, match="BACKTEST, SHADOW"):
        DirectorDecision.model_validate(payload)


def test_no_change_cannot_include_policy_changes():
    payload = base_decision(
        policy_changes=[{
            "parameter": "risk_per_trade_pct",
            "proposed_value": 0.75,
        }],
    )

    with pytest.raises(ValidationError):
        DirectorDecision.model_validate(payload)


def test_duplicate_policy_parameters_are_rejected():
    payload = base_decision(
        action="PROPOSE_POLICY",
        evidence=evidence(),
        policy_changes=[
            {"parameter": "risk_per_trade_pct", "proposed_value": 0.9},
            {"parameter": "risk_per_trade_pct", "proposed_value": 0.8},
        ],
        required_validation=["BACKTEST", "SHADOW", "PAPER_COMPARISON"],
    )

    with pytest.raises(ValidationError, match="repetir"):
        DirectorDecision.model_validate(payload)


def test_boolean_and_non_finite_values_are_rejected():
    for value in (True, float("nan"), float("inf")):
        payload = base_decision(
            action="PROPOSE_POLICY",
            evidence=evidence(),
            policy_changes=[{
                "parameter": "risk_per_trade_pct",
                "proposed_value": value,
            }],
            required_validation=["BACKTEST", "SHADOW", "PAPER_COMPARISON"],
        )

        with pytest.raises(ValidationError):
            DirectorDecision.model_validate(payload)


def test_max_open_positions_requires_integer():
    payload = base_decision(
        action="PROPOSE_POLICY",
        evidence=evidence(),
        policy_changes=[{
            "parameter": "max_open_positions",
            "proposed_value": 4.0,
        }],
        required_validation=["BACKTEST", "SHADOW", "PAPER_COMPARISON"],
    )

    with pytest.raises(ValueError):
        validate_director_decision(payload, BASELINE_POLICY)


def test_evidence_timestamp_requires_timezone():
    payload = base_decision(
        action="PROPOSE_POLICY",
        evidence=[{
            "source_type": "BACKTEST",
            "source_id": "backtest-001",
            "observed_at": "2026-12-08T15:00:00",
            "claim": "Sin zona horaria.",
        }],
        policy_changes=[{
            "parameter": "risk_per_trade_pct",
            "proposed_value": 0.75,
        }],
        required_validation=["BACKTEST", "SHADOW", "PAPER_COMPARISON"],
    )

    with pytest.raises(ValidationError, match="zona horaria"):
        DirectorDecision.model_validate(payload)


def test_unexpected_fields_are_rejected():
    payload = base_decision()
    payload["execute_trade"] = True

    with pytest.raises(ValidationError):
        DirectorDecision.model_validate(payload)


def test_confidence_must_be_between_zero_and_one():
    for confidence in (-0.1, 1.1):
        payload = base_decision(confidence=confidence)

        with pytest.raises(ValidationError):
            DirectorDecision.model_validate(payload)


def test_response_format_uses_strict_json_schema():
    response_format = director_response_format()

    assert response_format["type"] == "json_schema"
    assert response_format["name"] == "gat_director_decision"
    assert response_format["strict"] is True
    assert response_format["schema"] == DIRECTOR_JSON_SCHEMA
    assert "additionalProperties" in response_format["schema"]
    assert (
        "PROPOSE_STRATEGY"
        in response_format["schema"]["properties"]["action"]["enum"]
    )
    assert "strategy_changes" in response_format["schema"]["required"]


def test_strategy_proposal_validates_against_strategy_catalog():
    from agents import strategy_lab

    payload = base_decision(
        action="PROPOSE_STRATEGY",
        evidence=evidence(),
        strategy_changes=[
            {
                "path": "analyst.weights.scout_score",
                "proposed_value": 35.0,
            },
            {
                "path": "analyst.weights.liquidity",
                "proposed_value": 20.0,
            },
        ],
        required_validation=[
            "BACKTEST",
            "SHADOW",
            "PAPER_COMPARISON",
            "ROBUSTNESS",
        ],
    )

    result = validate_director_decision(
        payload,
        BASELINE_POLICY,
        active_strategy_profile=strategy_lab.BASELINE_PROFILE,
    )

    assert result["activation_allowed"] is False
    assert result["proposed_policy"] is None
    assert (
        result["proposed_strategy_profile"]["analyst"]["weights"]["scout_score"]
        == 35.0
    )


def test_strategy_proposal_rejects_unregistered_path():
    payload = base_decision(
        action="PROPOSE_STRATEGY",
        evidence=evidence(),
        strategy_changes=[{
            "path": "risk_per_trade_pct",
            "proposed_value": 0.75,
        }],
        required_validation=[
            "BACKTEST",
            "SHADOW",
            "PAPER_COMPARISON",
            "ROBUSTNESS",
        ],
    )

    with pytest.raises(ValidationError, match="no autorizada"):
        DirectorDecision.model_validate(payload)


def test_strategy_proposal_requires_robustness_gate():
    payload = base_decision(
        action="PROPOSE_STRATEGY",
        evidence=evidence(),
        strategy_changes=[{
            "path": "analyst.weights.scout_score",
            "proposed_value": 35.0,
        }],
        required_validation=[
            "BACKTEST",
            "SHADOW",
            "PAPER_COMPARISON",
        ],
    )

    with pytest.raises(ValidationError, match="ROBUSTNESS"):
        DirectorDecision.model_validate(payload)


def test_policy_proposal_cannot_mix_strategy_changes():
    payload = base_decision(
        action="PROPOSE_POLICY",
        evidence=evidence(),
        policy_changes=[{
            "parameter": "risk_per_trade_pct",
            "proposed_value": 1.2,
        }],
        strategy_changes=[{
            "path": "analyst.weights.scout_score",
            "proposed_value": 35.0,
        }],
        required_validation=[
            "BACKTEST",
            "SHADOW",
            "PAPER_COMPARISON",
        ],
    )

    with pytest.raises(ValidationError):
        DirectorDecision.model_validate(payload)


def test_filter_threshold_proposal_is_validated_inside_hard_envelope():
    payload = base_decision(
        action="PROPOSE_POLICY",
        evidence=evidence(),
        policy_changes=[
            {"parameter": "max_top_holder_pct", "proposed_value": 18.0},
            {"parameter": "max_top10_holders_pct", "proposed_value": 45.0},
            {"parameter": "critical_top10_pct", "proposed_value": 68.0},
            {"parameter": "min_lp_locked_pct", "proposed_value": 55.0},
            {"parameter": "min_meaningful_pool_usd", "proposed_value": 1500.0},
        ],
        required_validation=["BACKTEST", "SHADOW", "PAPER_COMPARISON"],
    )

    result = validate_director_decision(payload, BASELINE_POLICY)

    assert result["activation_allowed"] is False
    assert result["proposed_policy"]["max_top_holder_pct"] == 18.0
    assert result["proposed_policy"]["critical_top10_pct"] == 68.0


def test_filter_threshold_proposal_outside_hard_envelope_is_rejected():
    payload = base_decision(
        action="PROPOSE_POLICY",
        evidence=evidence(),
        policy_changes=[{
            "parameter": "max_top_holder_pct",
            "proposed_value": 35.0,
        }],
        required_validation=["BACKTEST", "SHADOW", "PAPER_COMPARISON"],
    )

    with pytest.raises(ValueError):
        validate_director_decision(payload, BASELINE_POLICY)
