import json

from agents import (
    analyst,
    executor,
    filter as filter_agent,
    logger,
    risk,
    strategy_lab,
)


VALID_MINT = "So11111111111111111111111111111111111111112"


def test_filter_preserves_candidate_identity():
    candidate = {
        "strategy": "EARLY-STAGE",
        "strategy_version": 8,
        "strategies": ["EARLY-STAGE", "ESTABLISHED"],
    }
    result = {"mint": VALID_MINT, "status": "PASSED"}

    returned = filter_agent._preserve_candidate_strategy_identity(
        result,
        candidate,
    )

    assert returned is result
    assert returned["strategy"] == "EARLY-STAGE"
    assert returned["strategy_version"] == 8
    assert returned["strategies"] == [
        "EARLY-STAGE",
        "ESTABLISHED",
    ]


def test_analyst_preserves_strategy_version_and_strategies():
    candidate = {
        "mint": "TEST-MINT",
        "symbol": "TEST",
        "strategy": "EARLY-STAGE",
        "strategy_version": 9,
        "strategies": ["EARLY-STAGE"],
        "score": 80,
        "liquidity": 30000,
        "volume_1h": 40000,
        "market_cap": 100000,
        "age_hours": 2,
    }

    results = analyst.analyze_candidates(
        [candidate],
        [{"mint": "TEST-MINT", "status": "PASSED", "reasons": []}],
        profiles_by_version={9: strategy_lab.BASELINE_PROFILE},
    )

    assert len(results) == 1
    assert results[0]["strategy"] == "EARLY-STAGE"
    assert results[0]["strategy_version"] == 9
    assert results[0]["strategies"] == ["EARLY-STAGE"]


def test_risk_preserves_strategy_identity():
    candidate = {
        "mint": VALID_MINT,
        "symbol": "TEST",
        "strategy": "EARLY-STAGE",
        "strategy_version": 10,
        "strategies": ["EARLY-STAGE"],
        "filter_status": "PASSED",
        "security_approved": True,
        "opportunity_score": 85,
        "decision": "TRADE_CANDIDATE",
        "trading_allowed": False,
        "grok_status": "COMPLETED",
        "grok_decision": "APPROVE",
        "grok_security_assessment": "CLEAR",
        "grok_required_checks": [],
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
    }

    result = risk.evaluate_candidate(candidate)

    assert result["risk_status"] == "ELIGIBLE_FOR_SIMULATION"
    assert result["strategy"] == "EARLY-STAGE"
    assert result["strategy_version"] == 10
    assert result["strategies"] == ["EARLY-STAGE"]


def test_executor_preserves_strategy_identity():
    candidate = {
        "mint": VALID_MINT,
        "symbol": "TEST",
        "strategy": "ESTABLISHED",
        "strategy_version": 11,
        "strategies": ["ESTABLISHED"],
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

    result = executor.evaluate_execution(candidate)

    assert result["execution_status"] == "SIMULATION_APPROVED"
    assert result["strategy"] == "ESTABLISHED"
    assert result["strategy_version"] == 11
    assert result["strategies"] == ["ESTABLISHED"]
    assert result["live_execution"] is False
    assert result["order_submitted"] is False


def test_logger_does_not_mix_same_mint_across_strategies(
    tmp_path, monkeypatch
):
    scout_path = tmp_path / "scout_evaluations.jsonl"
    decisions_path = tmp_path / "pipeline_decisions.jsonl"

    scout_events = [
        {
            "event_type": "SCOUT_STRATEGY_EVALUATION",
            "mint": "SharedMint",
            "strategy": "EARLY-STAGE",
            "strategy_version": 12,
            "status": "QUALIFIED",
            "observed_at": "2026-12-09T10:00:00+00:00",
            "price_usd": 1.0,
            "first_market_price_usd": 1.0,
            "first_market_pair_address": "PoolA",
            "first_market_observation_at": "2026-12-09T10:00:00+00:00",
        },
        {
            "event_type": "SCOUT_STRATEGY_EVALUATION",
            "mint": "SharedMint",
            "strategy": "ESTABLISHED",
            "strategy_version": 12,
            "status": "REJECTED",
            "observed_at": "2026-12-09T10:00:01+00:00",
            "price_usd": 1.0,
            "first_market_price_usd": 1.0,
            "first_market_pair_address": "PoolA",
            "first_market_observation_at": "2026-12-09T10:00:00+00:00",
        },
    ]

    scout_path.write_text(
        "".join(json.dumps(item) + "\n" for item in scout_events),
        encoding="utf-8",
    )

    stage_data = {
        "FILTER": [{
            "mint": "SharedMint",
            "strategy": "EARLY-STAGE",
            "strategy_version": 12,
            "strategies": ["EARLY-STAGE", "ESTABLISHED"],
            "status": "PASSED",
            "reasons": [],
        }],
        "ANALYST": [{
            "mint": "SharedMint",
            "strategy": "EARLY-STAGE",
            "strategy_version": 12,
            "security_approved": True,
            "filter_status": "PASSED",
            "opportunity_score": 85,
            "analysis_reasons": [],
        }],
        "RISK": [{
            "mint": "SharedMint",
            "strategy": "EARLY-STAGE",
            "strategy_version": 12,
            "risk_status": "ELIGIBLE_FOR_SIMULATION",
            "reasons": [],
        }],
        "EXECUTOR": [{
            "mint": "SharedMint",
            "strategy": "EARLY-STAGE",
            "strategy_version": 12,
            "execution_status": "SIMULATION_APPROVED",
            "reasons": [],
        }],
    }

    stage_paths = {}
    for agent, records in stage_data.items():
        path = tmp_path / f"{agent.lower()}.json"
        path.write_text(json.dumps(records), encoding="utf-8")
        stage_paths[agent] = path

    monkeypatch.setattr(logger, "SCOUT_EVALUATIONS_FILE", scout_path)
    monkeypatch.setattr(logger, "DECISIONS_OUTPUT", decisions_path)
    monkeypatch.setattr(logger, "AGENT_FILES", stage_paths)

    cycle = {
        "cycle_id": "strategy-isolation-cycle",
        "started_at": "2026-12-09T09:59:00+00:00",
        "scout_evaluations_offset": 0,
        "agents": [
            {"agent": name, "status": "COMPLETED"}
            for name in ("SCOUT", "FILTER", "ANALYST", "RISK", "EXECUTOR")
        ],
    }

    count = logger.append_pipeline_decisions(cycle)
    saved = [
        json.loads(line)
        for line in decisions_path.read_text(encoding="utf-8").splitlines()
    ]

    assert count == 6

    early_scout = next(
        item for item in saved
        if item["agent"] == "SCOUT"
        and item["strategy"] == "EARLY-STAGE"
    )
    established_scout = next(
        item for item in saved
        if item["agent"] == "SCOUT"
        and item["strategy"] == "ESTABLISHED"
    )
    filter_record = next(
        item for item in saved if item["agent"] == "FILTER"
    )
    analyst_record = next(
        item for item in saved if item["agent"] == "ANALYST"
    )
    risk_record = next(
        item for item in saved if item["agent"] == "RISK"
    )
    executor_record = next(
        item for item in saved if item["agent"] == "EXECUTOR"
    )

    assert early_scout["strategy_version"] == 12
    assert established_scout["strategy_version"] == 12

    assert filter_record["strategy"] == "EARLY-STAGE"
    assert filter_record["strategy_version"] == 12
    assert filter_record["upstream_statuses"]["SCOUT"] == "QUALIFIED"

    assert analyst_record["strategy_version"] == 12
    assert analyst_record["upstream_statuses"]["FILTER"] == "PASSED"

    assert risk_record["strategy_version"] == 12
    assert risk_record["upstream_statuses"]["ANALYST"] == (
        "SECURITY_APPROVED"
    )

    assert executor_record["strategy_version"] == 12
    assert executor_record["upstream_statuses"]["RISK"] == (
        "ELIGIBLE_FOR_SIMULATION"
    )

    # La decisión de ESTABLISHED no hereda FILTER de EARLY-STAGE.
    assert established_scout["upstream_statuses"] == {}
