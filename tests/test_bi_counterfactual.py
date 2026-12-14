import json
from datetime import datetime, timedelta, timezone

from agents import bi_counterfactual


MINT = "So11111111111111111111111111111111111111112"
START = datetime(2026, 12, 4, 8, 0, tzinfo=timezone.utc)


def event(agent, **fields):
    base = {
        "event_type": "PIPELINE_DECISION",
        "cycle_id": "cycle-counterfactual-001",
        "agent": agent,
        "mint": MINT,
        "symbol": "TEST",
        "strategy": "EARLY-STAGE",
        "decision_status": "UNKNOWN",
        "reasons": [],
        "market_data": {},
    }
    base.update(fields)
    return base


def write_case_files(tmp_path, filter_status="REVIEW", mint=MINT):
    decisions = tmp_path / "pipeline_decisions.jsonl"
    history = tmp_path / "scout_history.json"
    observations = tmp_path / "market_observations.jsonl"
    output = tmp_path / "counterfactual.json"

    first = START
    later = START + timedelta(minutes=5)

    market = {
        "price_usd": 1.0,
        "price_observed_at": first.isoformat(),
        "price_timestamp_quality": "PROVIDER",
        "liquidity_usd": 50_000,
        "volume_1h_usd": 60_000,
        "market_cap_usd": 150_000,
        "age_hours": 5.0,
    }

    events = [
        event(
            "SCOUT",
            decision_status="QUALIFIED",
            score=85.0,
            market_data=market,
            first_market_price_usd=1.0,
            first_market_observation_at=first.isoformat(),
            first_market_price_context="FIRST_CYCLE_AFTER_DISCOVERY",
        ),
        event(
            "FILTER",
            decision_status=filter_status,
            reasons=["LP lock unverified"],
        ),
        event(
            "ANALYST",
            decision_status="SECURITY_BLOCKED",
            score=90.53,
            reasons=["Security approval from FILTER is required"],
        ),
        event(
            "OPPORTUNITY_RANKER",
            decision_status="WATCH",
            decision="WATCH",
            rank=1,
            rank_score=68.0,
            data_quality_score=100.0,
            reasons=["FILTER did not approve this candidate."],
        ),
        event(
            "RISK",
            decision_status="BLOCKED",
            reasons=["Security approval from FILTER is required"],
        ),
        event(
            "EXECUTOR",
            decision_status="BLOCKED",
            reasons=["Candidate is not eligible according to RISK"],
        ),
    ]

    if mint != MINT:
        for item in events:
            item["mint"] = mint

    decisions.write_text(
        "\n".join(json.dumps(item) for item in events) + "\n",
        encoding="utf-8",
    )

    history.write_text(
        json.dumps({
            mint: {
                "first_seen_at": first.isoformat(),
                "first_market_price_usd": 1.0,
                "first_market_observation_at": first.isoformat(),
                "first_market_pair_address": "TEST_PAIR",
                "first_market_price_context": "FIRST_CYCLE_AFTER_DISCOVERY",
                "bi_tracking_origin": "DISCOVERED_AFTER_BI_ENABLEMENT",
            }
        }),
        encoding="utf-8",
    )

    snapshots = [
        {
            "mint": mint,
            "price_usd": 1.0,
            "observed_at": first.isoformat(),
            "price_timestamp_quality": "PROVIDER",
            "liquidity_usd": 50_000,
            "pair_address": "TEST_PAIR",
        },
        {
            "mint": mint,
            "price_usd": 1.5,
            "observed_at": later.isoformat(),
            "price_timestamp_quality": "PROVIDER",
            "liquidity_usd": 50_000,
            "pair_address": "TEST_PAIR",
        },
    ]
    observations.write_text(
        "\n".join(json.dumps(item) for item in snapshots) + "\n",
        encoding="utf-8",
    )

    return decisions, history, observations, output


def test_filter_review_bypass_replays_real_downstream_gates_and_paper(
    tmp_path,
):
    paths = write_case_files(tmp_path, "REVIEW")

    report = bi_counterfactual.generate_filter_bypass_report(
        decisions_path=paths[0],
        history_path=paths[1],
        observations_path=paths[2],
        output_path=paths[3],
    )

    assert report["summary"]["cases_total"] == 1
    case = report["cases"][0]

    assert case["original_filter_decision"]["status"] == "REVIEW"
    assert case["counterfactual_filter"] == "BYPASSED_ANALYTIC_ONLY"
    assert case["counterfactual_analyst"]["security_approved"] is True
    assert case["actual_downstream_decisions"]["OPPORTUNITY_RANKER"]["decision_status"] == "WATCH"
    assert case["counterfactual_opportunity_ranker"]["decision"] == "TRADE_CANDIDATE"
    assert case["counterfactual_opportunity_ranker"]["rank"] == 1
    assert case["counterfactual_risk"]["status"] == "ELIGIBLE_FOR_SIMULATION"
    assert case["counterfactual_executor"]["approved"] is True
    assert case["market_buy_and_hold"]["realized_pnl_usd"] > 0
    assert case["paper_rules"]["status"] == "SIMULATED"
    assert case["paper_rules"]["exit_reason"] == "TAKE_PROFIT"
    assert case["classification"] == "FILTER_BYPASS_WOULD_HAVE_PROFITED"
    assert case["live_execution"] is False


def test_invalid_mint_remains_blocked_by_risk_after_filter_bypass(
    tmp_path,
):
    paths = write_case_files(tmp_path, "REJECTED", "NotAValidSolanaMint")

    report = bi_counterfactual.generate_filter_bypass_report(
        decisions_path=paths[0],
        history_path=paths[1],
        observations_path=paths[2],
        output_path=paths[3],
    )

    case = report["cases"][0]

    assert case["counterfactual_filter"] == "BYPASSED_ANALYTIC_ONLY"
    assert case["counterfactual_analyst"]["security_approved"] is True
    assert case["counterfactual_risk"]["status"] == "BLOCKED"
    assert case["counterfactual_executor"]["approved"] is False
    assert case["paper_rules"]["status"] == "NOT_RUN"
    assert case["classification"] == "BLOCKED_BY_REMAINING_RISK_CONTROLS"


def test_filter_passed_tokens_are_not_counted_as_bypass_cases(tmp_path):
    paths = write_case_files(tmp_path, "PASSED")

    report = bi_counterfactual.generate_filter_bypass_report(
        decisions_path=paths[0],
        history_path=paths[1],
        observations_path=paths[2],
        output_path=paths[3],
    )

    assert report["summary"]["cases_total"] == 0
    assert report["cases"] == []


def test_missing_first_price_is_not_replaced_with_current_price(tmp_path):
    paths = write_case_files(tmp_path, "REVIEW")

    history = json.loads(paths[1].read_text(encoding="utf-8"))
    history[MINT].pop("first_market_price_usd")
    history[MINT].pop("first_market_observation_at")
    paths[1].write_text(json.dumps(history), encoding="utf-8")

    events = [
        json.loads(line)
        for line in paths[0].read_text(encoding="utf-8").splitlines()
    ]
    for item in events:
        if item["agent"] == "SCOUT":
            item.pop("first_market_price_usd", None)
            item.pop("first_market_observation_at", None)

    paths[0].write_text(
        "\n".join(json.dumps(item) for item in events) + "\n",
        encoding="utf-8",
    )

    report = bi_counterfactual.generate_filter_bypass_report(
        decisions_path=paths[0],
        history_path=paths[1],
        observations_path=paths[2],
        output_path=paths[3],
    )

    case = report["cases"][0]
    assert case["entry"] is None
    assert case["paper_rules"]["status"] == "NOT_RUN"
    assert case["price_history_status"] == "MISSING_FIRST_MARKET_PRICE"


def test_malformed_decision_lines_are_ignored(tmp_path):
    path = tmp_path / "decisions.jsonl"
    path.write_text(
        '{"event_type":"PIPELINE_DECISION","cycle_id":"c","mint":"m","agent":"SCOUT"}\n'
        '{"malformed"\n',
        encoding="utf-8",
    )

    assert len(bi_counterfactual.load_decisions(path)) == 1


def test_counterfactual_consolidates_repeated_cycles_for_one_mint(
    tmp_path,
):
    paths = write_case_files(tmp_path, "REVIEW")

    existing = [
        json.loads(line)
        for line in paths[0].read_text(encoding="utf-8").splitlines()
    ]

    later_cycle = []
    for item in existing:
        clone = dict(item)
        clone["cycle_id"] = "cycle-counterfactual-002"
        clone["pipeline_started_at"] = "2026-12-04T09:00:00+00:00"

        if clone["agent"] == "FILTER":
            clone["decision_status"] = "PASSED"
            clone["reasons"] = []

        later_cycle.append(clone)

    paths[0].write_text(
        "\n".join(
            json.dumps(item)
            for item in existing + later_cycle
        ) + "\n",
        encoding="utf-8",
    )

    report = bi_counterfactual.generate_filter_bypass_report(
        decisions_path=paths[0],
        history_path=paths[1],
        observations_path=paths[2],
        output_path=paths[3],
    )

    assert report["summary"]["cases_total"] == 1
    assert report["summary"]["unique_tokens"] == 1

    case = report["cases"][0]
    assert case["cycle_id"] == "cycle-counterfactual-001"
    assert len(case["filter_decision_history"]) == 2
    assert case["filter_decision_history"][0]["status"] == "REVIEW"
    assert case["filter_decision_history"][1]["status"] == "PASSED"
    assert case["later_filter_pass_seen"] is True


def test_short_observation_window_is_marked_provisional(tmp_path):
    paths = write_case_files(tmp_path, "REVIEW")

    events = [
        json.loads(line)
        for line in paths[0].read_text(encoding="utf-8").splitlines()
    ]

    # Cambiar el precio final de 1.50 a 1.01 para que no se active TP.
    observations = [
        json.loads(line)
        for line in paths[2].read_text(encoding="utf-8").splitlines()
    ]
    observations[-1]["price_usd"] = 1.01
    paths[2].write_text(
        "\n".join(json.dumps(item) for item in observations) + "\n",
        encoding="utf-8",
    )

    report = bi_counterfactual.generate_filter_bypass_report(
        decisions_path=paths[0],
        history_path=paths[1],
        observations_path=paths[2],
        output_path=paths[3],
    )

    case = report["cases"][0]

    assert case["analysis_window"]["complete"] is False
    assert case["analysis_window"]["status"] == "PROVISIONAL_24H_WINDOW"
    assert case["market_buy_and_hold"]["status"] == (
        "PROVISIONAL_MARK_TO_MARKET"
    )
    assert case["paper_rules"]["status"] == (
        "PROVISIONAL_MARK_TO_MARKET"
    )
    assert case["classification"] == "IN_PROGRESS_DATA_CAPTURE"


def test_counterfactual_uses_completed_ohlcv_candle_close(tmp_path):
    paths = write_case_files(tmp_path, "REVIEW")

    # Evitar que el snapshot active el take profit antes del cierre OHLCV.
    snapshots = [
        json.loads(line)
        for line in paths[2].read_text(encoding="utf-8").splitlines()
    ]
    snapshots[-1]["price_usd"] = 1.01
    paths[2].write_text(
        "\n".join(json.dumps(item) for item in snapshots) + "\n",
        encoding="utf-8",
    )

    candle_open = START + timedelta(minutes=5)
    candle_close = candle_open + timedelta(minutes=5)
    ohlcv_path = tmp_path / "market_ohlcv.jsonl"

    candle = {
        "schema_version": 1,
        "source": "geckoterminal",
        "chain": "solana",
        "mint": MINT,
        "pool_address": "TEST_PAIR",
        "timeframe": "minute",
        "aggregate": 5,
        "timestamp": int(candle_open.timestamp()),
        "candle_open_at": candle_open.isoformat(),
        "open": 1.01,
        "high": 1.25,
        "low": 1.00,
        "close": 1.20,
        "volume_usd": 5000.0,
        "source_observed_at": (
            candle_close + timedelta(seconds=2)
        ).isoformat(),
    }
    ohlcv_path.write_text(
        json.dumps(candle) + "\n",
        encoding="utf-8",
    )

    report = bi_counterfactual.generate_filter_bypass_report(
        decisions_path=paths[0],
        history_path=paths[1],
        observations_path=paths[2],
        output_path=paths[3],
        ohlcv_path=ohlcv_path,
    )

    assert report["summary"]["cases_total"] == 1
    case = report["cases"][0]

    assert case["period_end"]["price_usd"] == 1.20
    assert case["period_end"]["observed_at"] == (
        candle_close.isoformat()
    )
    assert case["observation_count"] == 3
    assert case["live_execution"] is False
    assert case["orders_submitted"] == 0
    assert any(
        "cierres de velas completas" in item
        for item in report["limitations"]
    )
    assert any(
        "secuencia intravela" in item
        for item in report["limitations"]
    )



def test_sparse_twenty_four_hour_path_is_not_a_reliable_counterfactual(
    tmp_path,
):
    paths = write_case_files(tmp_path, "REVIEW")

    observations = [
        json.loads(line)
        for line in paths[2].read_text(encoding="utf-8").splitlines()
    ]
    observations[-1]["price_usd"] = 1.01
    observations[-1]["observed_at"] = (
        START + timedelta(hours=24)
    ).isoformat()
    paths[2].write_text(
        "\n".join(json.dumps(item) for item in observations) + "\n",
        encoding="utf-8",
    )

    report = bi_counterfactual.generate_filter_bypass_report(
        decisions_path=paths[0],
        history_path=paths[1],
        observations_path=paths[2],
        output_path=paths[3],
    )

    case = report["cases"][0]

    assert case["analysis_window"]["horizon_reached"] is True
    assert case["analysis_window"]["complete"] is False
    assert case["analysis_window"]["coverage_complete"] is False
    assert case["analysis_window"]["temporal_coverage"][
        "max_gap_seconds"
    ] == 86400.0
    assert case["paper_rules"]["simulation_status"] == "SIMULATED"
    assert case["paper_rules"]["status"] == (
        "PROVISIONAL_INSUFFICIENT_TEMPORAL_COVERAGE"
    )
    assert case["classification"] == "INCONCLUSIVE_TEMPORAL_COVERAGE"
    assert case["live_execution"] is False
    assert case["orders_submitted"] == 0



def test_conditionally_simulated_review_is_not_counted_as_filter_bypass(
    tmp_path,
):
    paths = write_case_files(tmp_path, "REVIEW")
    events = [
        json.loads(line)
        for line in paths[0].read_text(encoding="utf-8").splitlines()
    ]

    for item in events:
        if item["agent"] == "OPPORTUNITY_RANKER":
            item["decision_status"] = "TRADE_CANDIDATE"
            item["decision"] = "TRADE_CANDIDATE"
            item["rank"] = 1
        elif item["agent"] == "RISK":
            item["decision_status"] = "ELIGIBLE_FOR_SIMULATION"
        elif item["agent"] == "EXECUTOR":
            item["decision_status"] = "APPROVED"

    paths[0].write_text(
        "\n".join(json.dumps(item) for item in events) + "\n",
        encoding="utf-8",
    )

    report = bi_counterfactual.generate_filter_bypass_report(
        decisions_path=paths[0],
        history_path=paths[1],
        observations_path=paths[2],
        output_path=paths[3],
    )

    assert report["summary"]["cases_total"] == 0
    assert report["cases"] == []
