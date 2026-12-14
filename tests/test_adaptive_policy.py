import hashlib
import json

import pytest

from agents import adaptive_policy, risk_guard
from config import settings


@pytest.fixture(autouse=True)
def provide_offline_oos_evidence(monkeypatch, tmp_path):
    report = {
        "status": "TRAINED_OFFLINE_NOT_PROMOTED",
        "independent_mints": 30,
        "out_of_sample_validation_passed": True,
        "trained_at": "2026-12-14T12:00:00+00:00",
    }
    path = tmp_path / "offline_model.json"
    path.write_text(json.dumps(report), encoding="utf-8")
    monkeypatch.setattr(settings, "BI_SIGNAL_MODEL_FILE", path)



def make_validation_artifacts(tmp_path, comparison_id):
    artifacts = []
    for gate in ("BACKTEST", "SHADOW", "PAPER_COMPARISON"):
        filename = f"{gate.lower()}-report.json"
        payload = {
            "gate": gate,
            "comparison_id": comparison_id,
            "passed": True,
        }
        raw = json.dumps(payload, sort_keys=True).encode("utf-8")
        (tmp_path / filename).write_bytes(raw)
        artifacts.append({
            "gate": gate,
            "file": filename,
            "sha256": hashlib.sha256(raw).hexdigest(),
        })
    return {
        "passed": True,
        "comparison_id": comparison_id,
        "artifacts": artifacts,
    }


def test_baseline_preserves_current_configuration():
    document = adaptive_policy.default_document()

    assert document["active_policy"] == {
        "risk_per_trade_pct": 1.0,
        "daily_loss_limit_pct": 3.0,
        "max_total_exposure_pct": 20.0,
        "max_open_positions": 3,
        "max_top_holder_pct": 20.0,
        "max_top10_holders_pct": 50.0,
        "critical_top10_pct": 70.0,
        "min_lp_locked_pct": 50.0,
        "min_meaningful_pool_usd": 1000.0,
    }
    assert document["active_version"] == 0


@pytest.mark.parametrize("key,value", [
    ("risk_per_trade_pct", 1.01),
    ("daily_loss_limit_pct", 3.01),
    ("max_total_exposure_pct", 20.01),
    ("max_open_positions", 4),
    ("risk_per_trade_pct", float("nan")),
    ("risk_per_trade_pct", float("inf")),
    ("max_open_positions", 2.5),
    ("risk_per_trade_pct", True),
])
def test_guard_rejects_values_outside_hard_limits(key, value):
    policy = dict(adaptive_policy.BASELINE_POLICY)
    policy[key] = value

    with pytest.raises(ValueError):
        risk_guard.validate_policy(policy)


def test_proposal_does_not_change_active_policy(tmp_path):
    path = tmp_path / "strategy_policy.json"

    proposal = adaptive_policy.propose_policy(
        path,
        {"risk_per_trade_pct": 0.75},
        "Prueba de mayor tolerancia al riesgo",
    )

    document = adaptive_policy.load_policy(path)

    assert document["active_policy"]["risk_per_trade_pct"] == 1.0
    assert document["pending"]["proposal_id"] == proposal["proposal_id"]


def test_proposal_rejects_unauthorized_parameter(tmp_path):
    with pytest.raises(ValueError, match="no autorizados"):
        adaptive_policy.propose_policy(
            tmp_path / "strategy_policy.json",
            {"initial_capital": 1000},
            "Intento inválido",
        )


def test_activation_requires_successful_comparison(tmp_path):
    path = tmp_path / "strategy_policy.json"
    proposal = adaptive_policy.propose_policy(
        path,
        {"risk_per_trade_pct": 0.75},
        "Propuesta de prueba",
    )

    with pytest.raises(ValueError):
        adaptive_policy.activate_policy(
            path,
            proposal["proposal_id"],
            {"passed": False, "comparison_id": "test-001"},
        )

    with pytest.raises(ValueError):
        adaptive_policy.activate_policy(
            path,
            proposal["proposal_id"],
            {"passed": True},
        )

    activated = adaptive_policy.activate_policy(
        path,
        proposal["proposal_id"],
        make_validation_artifacts(tmp_path, "test-001"),
    )

    assert activated["active_version"] == 1
    assert activated["active_policy"]["risk_per_trade_pct"] == 0.75
    assert activated["history"][-1]["validation_artifacts"] == make_validation_artifacts(
        tmp_path, "test-001"
    )["artifacts"]
    assert activated["pending"] is None


def test_rollback_restores_previous_policy(tmp_path):
    path = tmp_path / "strategy_policy.json"
    proposal = adaptive_policy.propose_policy(
        path,
        {"risk_per_trade_pct": 0.75},
        "Propuesta",
    )
    adaptive_policy.activate_policy(
        path,
        proposal["proposal_id"],
        make_validation_artifacts(tmp_path, "test-002"),
    )

    rolled_back = adaptive_policy.rollback_policy(
        path,
        "La comparación posterior empeoró el drawdown",
    )

    assert rolled_back["active_version"] == 2
    assert rolled_back["active_policy"]["risk_per_trade_pct"] == 1.0
    assert rolled_back["history"][-1]["action"] == "rollback"


def test_corrupted_policy_is_not_reset(tmp_path):
    path = tmp_path / "strategy_policy.json"
    path.write_text("{invalid", encoding="utf-8")

    with pytest.raises(ValueError):
        adaptive_policy.load_policy(path)


def test_existing_pending_proposal_cannot_be_overwritten(tmp_path):
    path = tmp_path / "strategy_policy.json"
    adaptive_policy.propose_policy(
        path,
        {"risk_per_trade_pct": 0.9},
        "Primera propuesta",
    )

    with pytest.raises(ValueError, match="pendiente"):
        adaptive_policy.propose_policy(
            path,
            {"risk_per_trade_pct": 0.8},
            "Segunda propuesta",
        )


def test_saved_document_survives_reload(tmp_path):
    path = tmp_path / "strategy_policy.json"
    document = adaptive_policy.default_document()
    adaptive_policy.save_policy(document, path)

    loaded = adaptive_policy.load_policy(path)

    assert loaded["active_policy"] == document["active_policy"]
    assert not list(tmp_path.glob("*.tmp"))


@pytest.mark.parametrize("value", [3.0, 3.5, True, "3"])
def test_max_open_positions_requires_an_integer(value):
    policy = dict(adaptive_policy.BASELINE_POLICY)
    policy["max_open_positions"] = value
    with pytest.raises(ValueError):
        risk_guard.validate_policy(policy)


def test_document_rejects_active_version_mismatch():
    document = adaptive_policy.default_document()
    document["active_version"] = 1
    with pytest.raises(ValueError, match="no coincide"):
        adaptive_policy._validate_document(document)


def test_document_rejects_history_version_gap():
    document = adaptive_policy.default_document()
    document["history"][0]["version"] = 2
    with pytest.raises(ValueError, match="Secuencia"):
        adaptive_policy._validate_document(document)


def test_document_rejects_active_policy_not_matching_history():
    document = adaptive_policy.default_document()
    document["active_policy"]["risk_per_trade_pct"] = 0.9
    with pytest.raises(ValueError, match="no coincide"):
        adaptive_policy._validate_document(document)


def test_document_rejects_pending_proposal_from_old_version(tmp_path):
    path = tmp_path / "strategy_policy.json"
    adaptive_policy.propose_policy(
        path, {"risk_per_trade_pct": 0.75}, "Propuesta de prueba"
    )
    document = adaptive_policy.load_policy(path)
    document["pending"]["base_version"] = 9
    with pytest.raises(ValueError, match="obsoleta"):
        adaptive_policy._validate_document(document)


def test_document_rejects_non_integer_history_position_limit():
    document = adaptive_policy.default_document()
    document["history"][0]["policy"]["max_open_positions"] = 3.0
    with pytest.raises(ValueError):
        adaptive_policy._validate_document(document)



def test_hard_limits_match_gat_risk_configuration():
    from config import settings

    assert risk_guard.HARD_LIMITS == {
        "risk_per_trade_pct": settings.MAX_RISK_PER_TRADE_PCT,
        "daily_loss_limit_pct": settings.MAX_DAILY_LOSS_PCT,
        "max_total_exposure_pct": settings.MAX_TOTAL_EXPOSURE_PCT,
        "max_open_positions": settings.MAX_OPEN_POSITIONS,
        "max_top_holder_pct": 20.0,
        "max_top10_holders_pct": 50.0,
        "critical_top10_pct": 70.0,
        "min_lp_locked_pct": 90.0,
        "min_meaningful_pool_usd": 5000.0,
    }


def test_adaptive_policy_cannot_increase_baseline_risk_caps(tmp_path):
    with pytest.raises(ValueError):
        adaptive_policy.propose_policy(
            tmp_path / "strategy_policy.json",
            {"risk_per_trade_pct": 1.01},
            "Propuesta fuera del límite de GAT",
        )


@pytest.mark.parametrize("key,value", [
    ("max_top_holder_pct", 20.01),
    ("max_top_holder_pct", 4.99),
    ("max_top10_holders_pct", 50.01),
    ("max_top10_holders_pct", 29.99),
    ("critical_top10_pct", 70.01),
    ("critical_top10_pct", 59.99),
    ("min_lp_locked_pct", 49.99),
    ("min_lp_locked_pct", 90.01),
    ("min_meaningful_pool_usd", 499.99),
    ("min_meaningful_pool_usd", 5000.01),
])
def test_filter_policy_rejects_values_outside_bounded_ranges(key, value):
    policy = dict(adaptive_policy.BASELINE_POLICY)
    policy[key] = value
    with pytest.raises(ValueError):
        risk_guard.validate_policy(policy)


def test_filter_policy_critical_threshold_cannot_drop_below_minimum():
    policy = dict(adaptive_policy.BASELINE_POLICY)
    policy["max_top10_holders_pct"] = 50.0
    policy["critical_top10_pct"] = 59.99
    with pytest.raises(ValueError, match="FILTER no puede relajar"):
        risk_guard.validate_policy(policy)


def test_filter_policy_can_tune_one_threshold_inside_hard_envelope(tmp_path):
    path = tmp_path / "filter-policy.json"
    proposal = adaptive_policy.propose_policy(
        path,
        {"max_top_holder_pct": 18.0},
        "Ajuste respaldado por evidencia fuera de muestra.",
    )
    document = adaptive_policy.load_policy(path)
    assert proposal["policy"]["max_top_holder_pct"] == 18.0
    assert proposal["policy"]["max_top10_holders_pct"] == 50.0
    assert document["active_policy"] == adaptive_policy.BASELINE_POLICY
    assert document["pending"]["proposal_id"] == proposal["proposal_id"]


def test_activation_rejects_missing_or_tampered_validation_artifacts(tmp_path):
    path = tmp_path / "strategy_policy.json"
    proposal = adaptive_policy.propose_policy(
        path,
        {"risk_per_trade_pct": 0.75},
        "Propuesta para prueba de integridad.",
    )
    validation = make_validation_artifacts(tmp_path, "tamper-001")

    with pytest.raises(ValueError, match="Faltan artefactos"):
        adaptive_policy.activate_policy(
            path,
            proposal["proposal_id"],
            {"passed": True, "comparison_id": "tamper-001"},
        )

    (tmp_path / validation["artifacts"][0]["file"]).write_text(
        '{"gate":"BACKTEST","comparison_id":"tamper-001","passed":true}',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="hash"):
        adaptive_policy.activate_policy(
            path, proposal["proposal_id"], validation
        )


def test_legacy_four_parameter_policy_expands_with_safe_filter_baseline():
    document = adaptive_policy.default_document()
    legacy = {
        "risk_per_trade_pct": 1.0,
        "daily_loss_limit_pct": 3.0,
        "max_total_exposure_pct": 20.0,
        "max_open_positions": 3,
    }
    document["active_policy"] = dict(legacy)
    document["history"][0]["policy"] = dict(legacy)

    migrated = adaptive_policy._validate_document(document)

    assert migrated["active_policy"] == adaptive_policy.BASELINE_POLICY
    assert migrated["history"][0]["policy"] == adaptive_policy.BASELINE_POLICY


@pytest.mark.parametrize("key", [
    "risk_per_trade_pct",
    "daily_loss_limit_pct",
    "max_total_exposure_pct",
    "max_open_positions",
])
def test_risk_policy_rejects_zero_limits(key):
    policy = dict(adaptive_policy.BASELINE_POLICY)
    policy[key] = 0
    with pytest.raises(ValueError):
        risk_guard.validate_policy(policy)


@pytest.mark.parametrize("changes", [
    {"max_top_holder_pct": 20.01},
    {"max_top10_holders_pct": 50.01},
    {"critical_top10_pct": 70.01},
    {"min_lp_locked_pct": 49.99},
    {"min_meaningful_pool_usd": 999.99},
])
def test_adaptive_policy_cannot_weaken_filter_baseline(tmp_path, changes):
    with pytest.raises(ValueError):
        adaptive_policy.propose_policy(
            tmp_path / "strategy_policy.json",
            changes,
            "Intento de relajar el baseline anti-rug",
        )



def test_policy_proposal_rejects_multiple_parameters(tmp_path):
    with pytest.raises(ValueError, match="exactamente un parámetro"):
        adaptive_policy.propose_policy(
            tmp_path / "strategy_policy.json",
            {
                "max_top_holder_pct": 18.0,
                "max_top10_holders_pct": 45.0,
            },
            "No se permiten cambios agrupados.",
        )


def test_policy_proposal_requires_out_of_sample_evidence(
    monkeypatch, tmp_path
):
    path = tmp_path / "insufficient_model.json"
    path.write_text(
        json.dumps({
            "status": "INSUFFICIENT_SAMPLE",
            "independent_mints": 29,
            "out_of_sample_validation_passed": False,
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(settings, "BI_SIGNAL_MODEL_FILE", path)

    with pytest.raises(ValueError, match="al menos 30 mints"):
        adaptive_policy.propose_policy(
            tmp_path / "strategy_policy.json",
            {"risk_per_trade_pct": 0.75},
            "Propuesta sin muestra suficiente.",
        )


def test_policy_proposals_are_limited_to_one_per_utc_week(tmp_path):
    path = tmp_path / "strategy_policy.json"
    first = adaptive_policy.propose_policy(
        path,
        {"risk_per_trade_pct": 0.75},
        "Primera propuesta semanal.",
    )
    adaptive_policy.activate_policy(
        path,
        first["proposal_id"],
        make_validation_artifacts(tmp_path, "weekly-test"),
    )

    with pytest.raises(ValueError, match="máximo semanal"):
        adaptive_policy.propose_policy(
            path,
            {"risk_per_trade_pct": 0.5},
            "Segunda propuesta en la misma semana.",
        )
