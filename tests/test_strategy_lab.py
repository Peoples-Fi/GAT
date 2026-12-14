import copy
import json

import pytest

from agents import strategy_lab


def make_changes():
    return {
        "scout.strategies.EARLY-STAGE.min_liquidity_usd": 10000.0,
        "analyst.weights.scout_score": 35.0,
        "analyst.weights.liquidity": 20.0,
    }


def make_metrics():
    return {
        "net_pnl_usd": 12.5,
        "max_drawdown_pct": 8.0,
        "expectancy_usd": 0.25,
        "win_rate_pct": 56.0,
        "trade_count": 50,
        "fees_usd": 2.0,
        "slippage_usd": 1.5,
    }


def make_evaluation(passed=True):
    return {
        "comparison_id": "comparison-001",
        "evaluated_at": "2026-12-09T10:00:00+00:00",
        "baseline_version": 0,
        "sample_count": 50,
        "costs_included": True,
        "gates": {
            "BACKTEST": True,
            "SHADOW": True,
            "PAPER_COMPARISON": True,
            "ROBUSTNESS": True,
        },
        "baseline_metrics": make_metrics(),
        "challenger_metrics": make_metrics(),
        "passed": passed,
    }


def test_baseline_profile_matches_existing_scout_and_analyst():
    profile = strategy_lab.validate_profile(
        strategy_lab.BASELINE_PROFILE
    )

    assert profile["scout"]["strategies"]["EARLY-STAGE"]["min_age_hours"] == 0.25
    assert profile["scout"]["score_weights"]["liquidity"] == 30.0
    assert profile["analyst"]["weights"]["scout_score"] == 30.0
    assert profile["analyst"]["classification"]["strong_min_score"] == 80.0


def test_parameter_catalog_contains_strategy_parameters_not_risk_limits():
    catalog = strategy_lab.parameter_catalog()
    paths = {item["path"] for item in catalog}

    assert "scout.strategies.EARLY-STAGE.min_liquidity_usd" in paths
    assert "analyst.weights.scout_score" in paths
    assert "scout.watchlist.price_change_margin_pct" in paths
    assert not any("risk_per_trade" in path for path in paths)
    assert not any("daily_loss" in path for path in paths)


def test_default_document_has_version_zero_and_no_challengers():
    document = strategy_lab.default_document()

    assert document["active_version"] == 0
    assert document["challengers"] == []
    assert document["history"][0]["action"] == "baseline"


def test_proposal_does_not_change_active_profile(tmp_path):
    path = tmp_path / "strategy_lab.json"
    proposal = strategy_lab.propose_challenger(
        path,
        make_changes(),
        "Explorar más candidatos early-stage.",
    )

    document = strategy_lab.load_strategy_lab(path)

    assert document["active_version"] == 0
    assert document["active_profile"] == strategy_lab.BASELINE_PROFILE
    assert proposal["status"] == "PENDING"
    assert proposal["profile"]["scout"]["strategies"]["EARLY-STAGE"]["min_liquidity_usd"] == 10000.0


def test_multiple_challengers_can_coexist_without_overwriting(tmp_path):
    path = tmp_path / "strategy_lab.json"

    first = strategy_lab.propose_challenger(
        path,
        {"analyst.classification.strong_min_score": 78.0},
        "Challenger A",
    )
    second = strategy_lab.propose_challenger(
        path,
        {"analyst.classification.strong_min_score": 82.0},
        "Challenger B",
    )

    document = strategy_lab.load_strategy_lab(path)

    assert first["challenger_id"] != second["challenger_id"]
    assert len(document["challengers"]) == 2
    assert all(item["status"] == "PENDING" for item in document["challengers"])


def test_proposal_rejects_unknown_parameter(tmp_path):
    with pytest.raises(strategy_lab.StrategyLabError, match="no autorizado"):
        strategy_lab.propose_challenger(
            tmp_path / "strategy_lab.json",
            {"risk_per_trade_pct": 1.5},
            "Intento de modificar riesgo.",
        )


def test_proposal_rejects_non_finite_value(tmp_path):
    with pytest.raises(strategy_lab.StrategyLabError):
        strategy_lab.propose_challenger(
            tmp_path / "strategy_lab.json",
            {"analyst.classification.strong_min_score": float("nan")},
            "Valor inválido.",
        )


def test_profile_rejects_weights_that_do_not_sum_to_100():
    profile = copy.deepcopy(strategy_lab.BASELINE_PROFILE)
    profile["analyst"]["weights"]["scout_score"] = 40.0

    with pytest.raises(strategy_lab.StrategyLabError, match="sumar"):
        strategy_lab.validate_profile(profile)


def test_profile_rejects_invalid_market_cap_range():
    profile = copy.deepcopy(strategy_lab.BASELINE_PROFILE)
    profile["scout"]["strategies"]["EARLY-STAGE"]["max_market_cap_usd"] = 1000

    with pytest.raises(strategy_lab.StrategyLabError, match="market cap"):
        strategy_lab.validate_profile(profile)


def test_profile_rejects_security_parameters():
    profile = copy.deepcopy(strategy_lab.BASELINE_PROFILE)
    profile["risk"] = {"risk_per_trade_pct": 2.0}

    with pytest.raises(strategy_lab.StrategyLabError):
        strategy_lab.validate_profile(profile)


def test_evaluation_is_recorded_without_automatic_promotion(tmp_path):
    path = tmp_path / "strategy_lab.json"
    proposal = strategy_lab.propose_challenger(
        path,
        make_changes(),
        "Prueba de challenger.",
    )

    result = strategy_lab.record_evaluation(
        path,
        proposal["challenger_id"],
        make_evaluation(),
    )
    document = strategy_lab.load_strategy_lab(path)

    assert result["status"] == "EVALUATED"
    assert document["active_version"] == 0
    assert document["challengers"][0]["status"] == "EVALUATED"


def test_evaluation_rejects_missing_transaction_costs_when_passed(tmp_path):
    path = tmp_path / "strategy_lab.json"
    proposal = strategy_lab.propose_challenger(
        path,
        make_changes(),
        "Prueba de evaluación.",
    )
    evaluation = make_evaluation()
    evaluation["costs_included"] = False

    with pytest.raises(strategy_lab.StrategyLabError, match="costes"):
        strategy_lab.record_evaluation(
            path,
            proposal["challenger_id"],
            evaluation,
        )


def test_evaluation_rejects_passed_result_with_failed_gate(tmp_path):
    path = tmp_path / "strategy_lab.json"
    proposal = strategy_lab.propose_challenger(
        path,
        make_changes(),
        "Prueba de evaluación.",
    )
    evaluation = make_evaluation()
    evaluation["gates"]["SHADOW"] = False

    with pytest.raises(strategy_lab.StrategyLabError, match="gates"):
        strategy_lab.record_evaluation(
            path,
            proposal["challenger_id"],
            evaluation,
        )


def test_promotion_requires_explicit_operator_approval(tmp_path):
    path = tmp_path / "strategy_lab.json"
    proposal = strategy_lab.propose_challenger(
        path,
        make_changes(),
        "Propuesta para promoción.",
    )
    strategy_lab.record_evaluation(
        path,
        proposal["challenger_id"],
        make_evaluation(),
    )

    with pytest.raises(strategy_lab.StrategyLabError, match="aprobación"):
        strategy_lab.promote_challenger(
            path,
            proposal["challenger_id"],
            reason="Promoción de prueba.",
        )

    assert strategy_lab.load_strategy_lab(path)["active_version"] == 0


def test_promotion_creates_new_version_and_stales_other_challengers(tmp_path):
    path = tmp_path / "strategy_lab.json"

    winner = strategy_lab.propose_challenger(
        path,
        make_changes(),
        "Challenger ganador.",
    )
    other = strategy_lab.propose_challenger(
        path,
        {"analyst.classification.strong_min_score": 82.0},
        "Otra variante.",
    )

    strategy_lab.record_evaluation(
        path,
        winner["challenger_id"],
        make_evaluation(),
    )

    promoted = strategy_lab.promote_challenger(
        path,
        winner["challenger_id"],
        operator_approval=True,
        reason="Promoción autorizada para validación PAPER.",
    )

    document = strategy_lab.load_strategy_lab(path)

    assert promoted["status"] == "PROMOTED"
    assert document["active_version"] == 1
    assert document["active_profile"]["analyst"]["weights"]["scout_score"] == 35.0
    assert document["history"][-1]["comparison_id"] == "comparison-001"

    other_record = next(
        item for item in document["challengers"]
        if item["challenger_id"] == other["challenger_id"]
    )
    assert other_record["status"] == "STALE"


def test_failed_evaluation_cannot_be_promoted(tmp_path):
    path = tmp_path / "strategy_lab.json"
    proposal = strategy_lab.propose_challenger(
        path,
        make_changes(),
        "Challenger sin aprobación.",
    )
    strategy_lab.record_evaluation(
        path,
        proposal["challenger_id"],
        make_evaluation(passed=False),
    )

    with pytest.raises(strategy_lab.StrategyLabError, match="requisitos"):
        strategy_lab.promote_challenger(
            path,
            proposal["challenger_id"],
            operator_approval=True,
            reason="No debe activarse.",
        )


def test_rollback_restores_previous_profile_as_new_version(tmp_path):
    path = tmp_path / "strategy_lab.json"
    proposal = strategy_lab.propose_challenger(
        path,
        make_changes(),
        "Challenger para rollback.",
    )
    strategy_lab.record_evaluation(
        path,
        proposal["challenger_id"],
        make_evaluation(),
    )
    strategy_lab.promote_challenger(
        path,
        proposal["challenger_id"],
        operator_approval=True,
        reason="Promoción temporal.",
    )

    rolled_back = strategy_lab.rollback_strategy(
        path,
        "La evaluación posterior detectó degradación.",
        operator_approval=True,
    )

    assert rolled_back["active_version"] == 2
    assert rolled_back["active_profile"] == strategy_lab.BASELINE_PROFILE
    assert rolled_back["history"][-1]["action"] == "rollback"


def test_challenger_can_be_retired_without_changing_baseline(tmp_path):
    path = tmp_path / "strategy_lab.json"
    proposal = strategy_lab.propose_challenger(
        path,
        make_changes(),
        "Variante experimental.",
    )

    retired = strategy_lab.retire_challenger(
        path,
        proposal["challenger_id"],
        "No merece continuar.",
    )

    document = strategy_lab.load_strategy_lab(path)

    assert retired["status"] == "RETIRED"
    assert document["active_version"] == 0
    assert document["active_profile"] == strategy_lab.BASELINE_PROFILE


def test_corrupted_strategy_document_is_not_reset(tmp_path):
    path = tmp_path / "strategy_lab.json"
    path.write_text("{invalid", encoding="utf-8")

    with pytest.raises(strategy_lab.StrategyLabError):
        strategy_lab.load_strategy_lab(path)

    assert path.read_text(encoding="utf-8") == "{invalid"


def test_active_profile_loader_returns_detached_copy(tmp_path):
    path = tmp_path / "strategy_lab.json"
    result = strategy_lab.load_active_profile(path)

    result["profile"]["analyst"]["weights"]["scout_score"] = 99.0

    fresh = strategy_lab.load_active_profile(path)
    assert fresh["profile"]["analyst"]["weights"]["scout_score"] == 30.0
    assert fresh["active_version"] == 0


def test_saved_document_survives_reload(tmp_path):
    path = tmp_path / "strategy_lab.json"
    document = strategy_lab.default_document()

    strategy_lab.save_strategy_lab(document, path)
    loaded = strategy_lab.load_strategy_lab(path)

    assert loaded["active_profile"] == document["active_profile"]
    assert loaded["active_version"] == 0


def test_rollback_requires_operator_approval(tmp_path):
    path = tmp_path / "strategy_lab.json"

    with pytest.raises(strategy_lab.StrategyLabError, match="aprobación"):
        strategy_lab.rollback_strategy(
            path,
            "Intento sin autorización.",
        )
