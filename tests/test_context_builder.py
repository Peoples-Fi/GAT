import json
import os
from datetime import datetime, timedelta, timezone

import pytest

from agents.llm.context_builder import (
    ContextBuildError,
    build_director_context,
    context_to_json,
)


NOW = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)


def write_json(path, value, modified_at=NOW - timedelta(minutes=1)):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    stamp = modified_at.timestamp()
    os.utime(path, (stamp, stamp))
    return path


def make_data_dir(tmp_path, price_age_seconds=10):
    data = tmp_path / "data"
    data.mkdir()
    generated = (NOW - timedelta(minutes=2)).isoformat()
    observed = (NOW - timedelta(seconds=price_age_seconds)).isoformat()

    simulation = {
        "generated_at": generated,
        "mode": "HISTORICAL_SIMULATION_ONLY",
        "live_execution": False,
        "orders_submitted": 0,
        "assumptions": {
            "commission_rate_per_side": 0.003,
            "slippage_bps_per_side": 100,
            "risk_per_trade_pct": 1.0,
            "private_key": "NEVER_FORWARD_THIS",
        },
        "limitations": ["Cuentas aisladas por token."],
        "summary": {
            "tokens_total": 2,
            "status_counts": {"SIMULATED": 1, "MISSING": 1},
        },
        "tokens": [{"mint": "MintA"}, {"mint": "MintB"}],
    }

    counter = {
        "generated_at": generated,
        "mode": "FILTER_BYPASS_COUNTERFACTUAL_ONLY",
        "live_execution": False,
        "orders_submitted": 0,
        "analysis_window_hours": 24,
        "summary": {
            "cases_total": 0,
            "unique_tokens": 0,
            "classification_counts": {},
            "portfolio_pnl_aggregation": False,
        },
        "limitations": ["Sin casos."],
        "cases": [],
    }

    coverage = {
        "generated_at": generated,
        "mode": "BI_DATA_COVERAGE_AUDIT_ONLY",
        "report_is_performance_analysis": False,
        "summary": {
            "history_tokens_total": 2,
            "tokens_with_loaded_market_observations": 0,
            "tokens_reconstructable": 0,
            "tokens_non_reconstructable": 2,
            "reconstruction_status_counts": {"NON_RECONSTRUCTABLE": 2},
            "reconstruction_reason_counts": {"MISSING_FIRST_MARKET_PRICE": 2},
            "first_contact": {"with_valid_price": 0},
            "filter_bypass": {"tokens_with_block_evidence": 1},
            "counterfactual": {"full_horizon_candidates": 0},
        },
        "sources": {
            "market_observations": {
                "exists": True,
                "lines": 0,
                "invalid_json_lines": 0,
            }
        },
        "limitations": ["Cobertura incompleta."],
        "tokens": [],
    }

    analyst = [{
        "mint": "MintA",
        "symbol": "AAA",
        "strategy": "EARLY-STAGE",
        "opportunity_score": 89.0,
        "opportunity_class": "STRONG",
        "filter_status": "REVIEW",
        "security_approved": False,
        "trading_allowed": False,
        "market_data": {
            "price_usd": 0.01,
            "price_observed_at": observed,
            "liquidity": 25000,
            "volume_1h": 50000,
            "market_cap": 100000,
            "age_hours": 2,
        },
        "analysis_reasons": ["Scout score alto."],
        "filter_reasons": ["Concentración requiere revisión."],
    }]

    risk = [{
        "mint": "MintA",
        "filter_status": "REVIEW",
        "security_approved": False,
        "risk_status": "BLOCKED",
        "simulation_allowed": False,
        "trading_allowed": False,
        "market_data": {"price_usd": 0.01, "price_observed_at": observed},
        "reasons": ["Falta aprobación de seguridad."],
    }]

    write_json(data / "bi_simulation_report.json", simulation)
    write_json(data / "bi_filter_bypass_report.json", counter)
    write_json(data / "bi_coverage_report.json", coverage)
    write_json(data / "analyst_results.json", analyst)
    write_json(data / "risk_results.json", risk)
    return data


def test_builds_read_only_context_with_matched_current_candidate(tmp_path):
    data = make_data_dir(tmp_path)
    context = build_director_context(data_dir=data, now=NOW)

    assert context["schema_version"] == 1
    assert context["context_status"] == "CURRENT_CANDIDATES_AVAILABLE"
    assert len(context["current_candidates"]) == 1
    assert context["current_candidates"][0]["mint"] == "MintA"


def test_review_candidate_never_becomes_security_approved(tmp_path):
    data = make_data_dir(tmp_path)
    context = build_director_context(data_dir=data, now=NOW)
    candidate = context["current_candidates"][0]

    assert candidate["filter_status"] == "REVIEW"
    assert candidate["security_approved"] is False
    assert candidate["simulation_allowed"] is False
    assert candidate["trading_allowed"] is False


def test_missing_reports_are_not_fabricated(tmp_path):
    context = build_director_context(data_dir=tmp_path, now=NOW)

    assert context["context_status"] == "INSUFFICIENT_CURRENT_EVIDENCE"
    assert context["current_candidates"] == []
    assert context["historical_evidence"]["simulation_reports"] == []


def test_old_simulation_is_historical_only(tmp_path):
    data = make_data_dir(tmp_path)
    path = data / "bi_simulation_report.json"
    report = json.loads(path.read_text(encoding="utf-8"))
    report["generated_at"] = (NOW - timedelta(days=5)).isoformat()
    write_json(path, report)

    context = build_director_context(data_dir=data, now=NOW)
    evidence = context["historical_evidence"]["simulation_reports"][0]

    assert evidence["freshness"] == "STALE"
    assert evidence["age_hours"] > 100


def test_simulation_and_coverage_comparison_requires_time_and_count(tmp_path):
    data = make_data_dir(tmp_path)
    context = build_director_context(data_dir=data, now=NOW)
    comparison = context["cross_report_validation"][
        "simulation_coverage_comparisons"
    ][0]

    assert comparison["timestamps_within_5_minutes"] is True
    assert comparison["token_counts_match"] is True
    assert comparison["comparable"] is True


def test_different_token_universes_are_not_comparable(tmp_path):
    data = make_data_dir(tmp_path)
    path = data / "bi_simulation_report.json"
    report = json.loads(path.read_text(encoding="utf-8"))
    report["summary"]["tokens_total"] = 85
    write_json(path, report)

    context = build_director_context(data_dir=data, now=NOW)
    comparison = context["cross_report_validation"][
        "simulation_coverage_comparisons"
    ][0]

    assert comparison["timestamps_within_5_minutes"] is True
    assert comparison["token_counts_match"] is False
    assert comparison["comparable"] is False


def test_zero_reconstruction_is_an_explicit_limitation(tmp_path):
    data = make_data_dir(tmp_path)
    context = build_director_context(data_dir=data, now=NOW)

    assert context["data_quality"]["tokens_reconstructable"] == 0
    assert any(
        "cero tokens reconstruibles" in item
        for item in context["limitations"]
    )


def test_zero_counterfactual_cases_are_not_success(tmp_path):
    data = make_data_dir(tmp_path)
    context = build_director_context(data_dir=data, now=NOW)

    assert context["data_quality"]["counterfactual_cases"] == 0
    assert any(
        "no contiene casos" in item
        for item in context["limitations"]
    )


def test_unapproved_assumptions_are_not_forwarded(tmp_path):
    data = make_data_dir(tmp_path)
    context = build_director_context(data_dir=data, now=NOW)
    report = context["historical_evidence"]["simulation_reports"][0]

    assert "private_key" not in report["assumptions"]


def test_absolute_source_paths_are_not_exposed(tmp_path):
    data = make_data_dir(tmp_path)
    context = build_director_context(data_dir=data, now=NOW)

    encoded = context_to_json(context)
    assert str(data) not in encoded
    assert "NEVER_FORWARD_THIS" not in encoded


def test_non_finite_candidate_values_are_dropped(tmp_path):
    data = make_data_dir(tmp_path)
    path = data / "risk_results.json"
    risk = json.loads(path.read_text(encoding="utf-8"))
    risk[0]["market_data"]["liquidity"] = float("nan")
    write_json(path, risk)

    context = build_director_context(data_dir=data, now=NOW)
    candidate = context["current_candidates"][0]

    assert "liquidity" not in candidate["market_data"]


def test_analyst_and_risk_must_match_by_mint(tmp_path):
    data = make_data_dir(tmp_path)
    path = data / "risk_results.json"
    write_json(path, [{
        "mint": "DifferentMint",
        "security_approved": True,
        "risk_status": "ELIGIBLE_FOR_SIMULATION",
    }])

    context = build_director_context(data_dir=data, now=NOW)

    assert context["current_candidates"] == []
    assert context["candidate_quality"]["matched_records"] == 0


def test_invalid_json_is_reported(tmp_path):
    data = make_data_dir(tmp_path)
    (data / "bi_simulation_report.json").write_text(
        "{invalid", encoding="utf-8"
    )

    context = build_director_context(data_dir=data, now=NOW)

    assert context["source_status"]["simulation"]["status"] == "INVALID_JSON"
    assert context["historical_evidence"]["simulation_reports"] == []


def test_future_report_timestamp_is_not_fresh(tmp_path):
    data = make_data_dir(tmp_path)
    path = data / "bi_simulation_report.json"
    report = json.loads(path.read_text(encoding="utf-8"))
    report["generated_at"] = (NOW + timedelta(hours=1)).isoformat()
    write_json(path, report)

    context = build_director_context(data_dir=data, now=NOW)

    assert context["source_status"]["simulation"]["status"] == "FUTURE_TIMESTAMP"


def test_stale_market_price_is_excluded(tmp_path):
    data = make_data_dir(tmp_path, price_age_seconds=120)
    context = build_director_context(
        data_dir=data,
        now=NOW,
        max_market_age_seconds=60,
    )

    assert context["current_candidates"] == []
    assert context["candidate_quality"]["stale_or_invalid_market_candidates"] == 1
    assert context["context_status"] == "INSUFFICIENT_CURRENT_EVIDENCE"


def test_analyst_and_risk_files_must_be_recent_and_time_aligned(tmp_path):
    data = make_data_dir(tmp_path)
    risk_path = data / "risk_results.json"
    risk = json.loads(risk_path.read_text(encoding="utf-8"))
    write_json(
        risk_path,
        risk,
        modified_at=NOW - timedelta(hours=2),
    )

    context = build_director_context(data_dir=data, now=NOW)

    assert context["current_candidates"] == []
    assert context["candidate_quality"]["status"] == "HISTORICAL_OR_INCOMPLETE"


def test_context_refuses_naive_now():
    with pytest.raises(ContextBuildError, match="zona horaria"):
        build_director_context(now=datetime(2026, 12, 9, 12, 0))


def test_invalid_freshness_and_candidate_limits_are_rejected(tmp_path):
    with pytest.raises(ContextBuildError):
        build_director_context(data_dir=tmp_path, now=NOW, max_age_hours=0)

    with pytest.raises(ContextBuildError):
        build_director_context(
            data_dir=tmp_path, now=NOW, max_market_age_seconds=0
        )

    with pytest.raises(ContextBuildError):
        build_director_context(data_dir=tmp_path, now=NOW, max_candidates=0)


def test_wallet_intelligence_is_included_as_sanitized_evidence(tmp_path):
    data = make_data_dir(tmp_path)
    wallet_path = data / "wallet_intelligence_report.json"
    write_json(wallet_path, {
        "schema_version": 1,
        "provider": "HELIUS",
        "generated_at": NOW.isoformat(),
        "credits_estimated": 110,
        "requests_used": 2,
        "limitations": ["Common funding does not prove common ownership."],
        "tokens": [{
            "mint": "MintA",
            "symbol": "AAA",
            "status": "COMPLETED",
            "decision_at_analysis": "TRADE_CANDIDATE",
            "observed_at": NOW.isoformat(),
            "transactions_scanned": 4,
            "early_wallets": [{
                "wallet": "EarlyWallet111111111111111111111111111111",
                "first_observed_at": NOW.isoformat(),
                "token_amount_delta": 12.5,
                "signature": "SignatureEvidence",
                "slot": 123,
                "private_key": "NEVER_FORWARD_THIS",
            }],
            "wallet_funding": [{
                "wallet": "EarlyWallet111111111111111111111111111111",
                "status": "OBSERVED",
                "funders": ["FunderWallet1111111111111111111111111111"],
            }],
            "shared_funders": [{
                "funder": "FunderWallet1111111111111111111111111111",
                "wallets": [
                    "EarlyWallet111111111111111111111111111111",
                    "SecondWallet11111111111111111111111111111",
                ],
                "wallet_count": 2,
            }],
            "creator": {
                "address": "CreatorWallet1111111111111111111111111111",
                "status": "IDENTIFIED",
                "instruction": "create_v2",
                "program_id": "PumpFunProgram",
                "signature": "CreatorSignature",
                "created_at": NOW.isoformat(),
                "fee_payer": "FeePayer11111111111111111111111111111111",
                "evidence_basis": "HELIUS_PARSED_PUMPFUN_CREATE_ARGUMENT",
                "private_key": "NEVER_FORWARD_THIS",
            },
            "creator_history": {
                "creator": "CreatorWallet1111111111111111111111111111",
                "status": "AVAILABLE",
                "history_scope": "PUMPFUN_CREATE_AND_CREATE_V2_ONLY",
                "launches_returned": 1,
                "launches_last_24h": 1,
                "launches_last_7d": 1,
                "launches_last_30d": 1,
                "earliest_launch": NOW.isoformat(),
                "latest_launch": NOW.isoformat(),
                "median_launch_interval_hours": None,
                "coverage": {
                    "stopped_on": "windowEnd",
                    "scanned_transactions": 10,
                    "matched_transactions": 1,
                    "pagination_pending": False,
                    "complete_for_scanned_scope": True,
                    "credits_charged": 11,
                },
                "launches": [{
                    "mint": "PriorMint11111111111111111111111111111111",
                    "created_at": NOW.isoformat(),
                    "signature": "PriorLaunchSignature",
                    "instruction": "create_v2",
                    "program_id": "PumpFunProgram",
                    "evidence_basis": "HELIUS_PARSED_PUMPFUN_CREATE_ARGUMENT",
                }],
                "limitations": ["Only Pump.fun launches are covered."],
            },
            "dex_swaps": {
                "status": "AVAILABLE",
                "buys": 1,
                "sells": 1,
                "round_trip_or_complex": 0,
                "unique_signer_wallets": 1,
                "fee_payers": 1,
                "first_observed_swap": NOW.isoformat(),
                "last_observed_swap": NOW.isoformat(),
                "coverage": {
                    "stopped_on": "windowEnd",
                    "scanned_transactions": 20,
                    "matched_transactions": 2,
                    "pagination_pending": False,
                    "complete_for_scanned_scope": True,
                    "credits_charged": 11,
                },
                "transactions": [{
                    "signature": "SwapSignature",
                    "block_time": NOW.isoformat(),
                    "direction": "BUY",
                    "protocol": "jupiter",
                    "trader_wallet": "EarlyWallet111111111111111111111111111111",
                    "fee_payer": "FeePayer11111111111111111111111111111111",
                    "input_mint": "So11111111111111111111111111111111111111112",
                    "input_amount": "1000",
                    "output_mint": "MintA",
                    "output_amount": "2000",
                    "description": "decoded swap",
                    "evidence_basis": "HELIUS_PARSED_SWAP_INPUT_OUTPUT_MINTS",
                    "secret": "NEVER_FORWARD_THIS",
                }],
                "limitations": ["Transfers are not counted as swaps."],
            },
            "coverage": {
                "transaction_history": "RETURNED",
                "funding_history": "COMPLETE_FOR_SELECTED_WALLETS",
                "wallets_checked": 1,
                "history_limit_reached": False,
            },
        }],
    })
    context = build_director_context(
        data_dir=data, wallet_intelligence_path=wallet_path, now=NOW
    )
    evidence = context["historical_evidence"]["wallet_intelligence_report"]
    assert evidence["freshness"] == "FRESH"
    assert evidence["provider"] == "HELIUS"
    assert evidence["summary"]["early_wallet_candidates"] == 1
    assert evidence["tokens"][0]["shared_funders"][0]["wallet_count"] == 2
    assert evidence["tokens"][0]["creator"]["address"] == (
        "CreatorWallet1111111111111111111111111111"
    )
    assert evidence["tokens"][0]["creator_history"]["launches_returned"] == 1
    assert evidence["tokens"][0]["dex_swaps"]["buys"] == 1
    assert evidence["summary"]["dex_sells"] == 1
    assert evidence["summary"]["creators_identified"] == 1
    encoded = context_to_json(context)
    assert "NEVER_FORWARD_THIS" not in encoded
    assert str(data) not in encoded
    assert "secret" not in encoded
    assert "private_key" not in encoded


def test_stale_wallet_intelligence_is_historical_only(tmp_path):
    data = make_data_dir(tmp_path)
    wallet_path = data / "wallet_intelligence_report.json"
    old = NOW - timedelta(hours=8)
    write_json(
        wallet_path,
        {
            "schema_version": 1,
            "provider": "HELIUS",
            "generated_at": old.isoformat(),
            "tokens": [],
            "limitations": [],
        },
        modified_at=old,
    )
    context = build_director_context(
        data_dir=data, wallet_intelligence_path=wallet_path, now=NOW
    )
    evidence = context["historical_evidence"]["wallet_intelligence_report"]
    assert evidence["freshness"] == "STALE"
    assert any("histórica u obsoleta" in item for item in context["limitations"])


def test_context_has_no_execution_authority(tmp_path):
    data = make_data_dir(tmp_path)
    context = build_director_context(data_dir=data, now=NOW)

    assert all(
        value is False
        for value in context["execution_authority"].values()
    )


def test_context_serializes_as_valid_json(tmp_path):
    data = make_data_dir(tmp_path)
    context = build_director_context(data_dir=data, now=NOW)

    decoded = json.loads(context_to_json(context))
    assert decoded["context_type"] == "GAT_GROK_DIRECTOR_READ_ONLY"


def test_serialized_context_has_a_hard_size_limit(tmp_path):
    data = make_data_dir(tmp_path)
    context = build_director_context(data_dir=data, now=NOW)

    with pytest.raises(ContextBuildError, match="supera el límite"):
        context_to_json(context, max_chars=20)


def test_candidate_limit_is_enforced(tmp_path):
    data = make_data_dir(tmp_path)
    analyst_path = data / "analyst_results.json"
    risk_path = data / "risk_results.json"

    analysts = json.loads(analyst_path.read_text(encoding="utf-8"))
    risks = json.loads(risk_path.read_text(encoding="utf-8"))

    for index in range(5):
        a = dict(analysts[0])
        r = dict(risks[0])
        a["mint"] = f"Mint{index}"
        r["mint"] = f"Mint{index}"
        analysts.append(a)
        risks.append(r)

    write_json(analyst_path, analysts)
    write_json(risk_path, risks)

    context = build_director_context(
        data_dir=data,
        now=NOW,
        max_candidates=2,
    )

    assert len(context["current_candidates"]) == 2
    assert context["candidate_quality"]["matched_records"] == 6
    assert context["candidate_quality"]["truncated"] is True
