
import json
from datetime import datetime, timezone

from agents import scout, analyst, risk, executor


def approve_with_grok(candidate):
    candidate.update({
        "decision": "TRADE_CANDIDATE",
        "grok_status": "COMPLETED",
        "grok_decision": "APPROVE",
        "grok_security_assessment": "CLEAR",
        "grok_risk_multiplier": 1.0,
        "grok_risk_budget_multiplier": 1.0,
        "grok_required_checks": [],
        "grok_portfolio_directive": {
            "capital_posture": "BALANCED",
            "risk_budget_multiplier": 1.0,
            "max_open_positions": 3,
            "max_total_exposure_pct": 20.0,
            "max_daily_loss_pct": 3.0,
        },
    })
    return candidate


def test_market_price_survives_scout_analyst_risk_executor(
    tmp_path, monkeypatch
):
    mint = "So11111111111111111111111111111111111111112"
    price = 0.00125
    observed_at = "2026-12-02T12:00:00+00:00"

    output_file = tmp_path / "scout_candidates.json"

    monkeypatch.setattr(
        scout,
        "SCOUT_OUTPUT_FILE",
        output_file,
    )

    metrics = {
        "address": mint,
        "name": "Price Pipeline Test",
        "symbol": "PRICE",
        "pair_address": "TEST_PAIR",
        "liquidity": 50000.0,
        "market_cap": 150000.0,
        "volume_1h": 60000.0,
        "age_hours": 5.0,
        "price_usd": price,
        "price_observed_at": observed_at,
        "sources": ["ONCHAIN_LISTENER"],
    }

    scout.save_candidates({
        "EARLY-STAGE": [{
            "status": "QUALIFIED",
            "score": 85.0,
            "metrics": metrics,
        }]
    })

    scout_candidates = json.loads(
        output_file.read_text(encoding="utf-8")
    )

    assert len(scout_candidates) == 1
    assert scout_candidates[0]["price_usd"] == price
    assert scout_candidates[0]["price_observed_at"] == observed_at

    analyst_results = analyst.analyze_candidates(
        scout_candidates,
        [{"mint": mint, "status": "PASSED", "reasons": []}],
    )

    assert len(analyst_results) == 1

    analyst_market = analyst_results[0]["market_data"]

    assert analyst_market["price_usd"] == price
    assert analyst_market["price_observed_at"] == observed_at

    datetime.fromisoformat(analyst_market["price_observed_at"])

    risk_result = risk.evaluate_candidate(
        approve_with_grok(analyst_results[0])
    )

    assert risk_result["risk_status"] == "ELIGIBLE_FOR_SIMULATION"
    assert risk_result["market_data"]["price_usd"] == price
    assert risk_result["market_data"]["price_observed_at"] == observed_at

    execution_result = executor.evaluate_execution(risk_result)

    assert execution_result["simulation_approved"] is True
    assert execution_result["market_data"]["price_usd"] == price
    assert execution_result["market_data"]["price_observed_at"] == observed_at

    assert execution_result["live_execution"] is False
    assert execution_result["order_submitted"] is False


def test_missing_price_is_not_replaced_with_a_fictitious_price():
    mint = "So11111111111111111111111111111111111111112"

    candidate = {
        "mint": mint,
        "symbol": "NO_PRICE",
        "strategy": "EARLY-STAGE",
        "score": 85.0,
        "price_usd": None,
        "price_observed_at": None,
        "liquidity": 50000.0,
        "volume_1h": 60000.0,
        "market_cap": 150000.0,
        "age_hours": 5.0,
    }

    analyzed = analyst.analyze_candidates(
        [candidate],
        [{"mint": mint, "status": "PASSED"}],
    )[0]

    risk_result = risk.evaluate_candidate(approve_with_grok(analyzed))
    execution_result = executor.evaluate_execution(risk_result)

    assert execution_result["simulation_approved"] is True
    assert execution_result["market_data"]["price_usd"] is None
    assert execution_result["market_data"]["price_observed_at"] is None
    assert execution_result["live_execution"] is False
