from pathlib import Path
import json

from agents import logger


def test_inspect_valid_agent_file(tmp_path):
    path = tmp_path / "results.json"
    path.write_text('[{"mint": "TEST"}]', encoding="utf-8")

    result = logger.inspect_agent_file("SCOUT", path)

    assert result["status"] == "OK"
    assert result["record_count"] == 1
    assert result["modified_at"] is not None


def test_inspect_missing_file(tmp_path):
    path = tmp_path / "missing.json"

    result = logger.inspect_agent_file("SCOUT", path)

    assert result["status"] == "MISSING"
    assert result["record_count"] is None


def test_inspect_invalid_json(tmp_path):
    path = tmp_path / "invalid.json"
    path.write_text("{invalid", encoding="utf-8")

    result = logger.inspect_agent_file("SCOUT", path)

    assert result["status"] == "INVALID"


def test_inspect_non_list_json(tmp_path):
    path = tmp_path / "invalid.json"
    path.write_text('{"mint": "TEST"}', encoding="utf-8")

    result = logger.inspect_agent_file("SCOUT", path)

    assert result["status"] == "INVALID"


def test_create_log_entry_has_seven_agents_including_paper(monkeypatch):
    # This test verifies the disabled-PAPER case regardless of the
    # environment used by the Oracle smoke test.
    monkeypatch.setattr(logger.settings, "PAPER_TRADING_ENABLED", False)
    result = logger.create_log_entry()

    assert result["paper_trading_enabled"] is False
    assert len(result["agents"]) == 7
    assert [
        item["agent"] for item in result["agents"]
    ] == [
        "SCOUT", "FILTER", "ANALYST", "OPPORTUNITY_RANKER",
        "RISK", "EXECUTOR", "PAPER_TRADER",
    ]
    assert result["agents"][-1]["status"] == "DISABLED"


def test_log_entry_has_timestamp():
    result = logger.create_log_entry()

    assert result["timestamp"]


def test_live_trading_is_disabled():
    result = logger.create_log_entry()

    assert result["live_trading_enabled"] is False
    assert result["orders_submitted"] == 0


def test_main_appends_history(tmp_path, monkeypatch):
    output = tmp_path / "gat_history.jsonl"

    monkeypatch.setattr(logger, "OUTPUT", output)
    monkeypatch.setattr(logger, "DATA_DIR", tmp_path)

    logger.main()

    assert output.exists()

    entries = output.read_text(encoding="utf-8").splitlines()
    assert len(entries) == 1

    result = json.loads(entries[0])
    assert result["live_trading_enabled"] is False
    assert len(result["agents"]) == 7


def test_create_log_entry_includes_cycle_context():
    cycle = {
        "cycle_id": "test-cycle-001",
        "pipeline_status": "FAILED",
        "failed_agent": "SCOUT",
        "error": "Simulated failure",
    }

    result = logger.create_log_entry(cycle)

    assert result["cycle_id"] == "test-cycle-001"
    assert result["pipeline_status"] == "FAILED"
    assert result["failed_agent"] == "SCOUT"
    assert result["error"] == "Simulated failure"


def test_create_log_entry_defaults_to_completed():
    result = logger.create_log_entry()

    assert result["cycle_id"] is None
    assert result["pipeline_status"] == "COMPLETED"
    assert result["failed_agent"] is None
    assert result["error"] is None


def test_inspect_unreadable_file_returns_error(tmp_path, monkeypatch):
    path = tmp_path / "results.json"
    path.write_text("[]", encoding="utf-8")

    original_open = Path.open

    def failing_open(self, *args, **kwargs):
        if self == path:
            raise PermissionError("Access denied")
        return original_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", failing_open)

    result = logger.inspect_agent_file("SCOUT", path)

    assert result["status"] == "ERROR"
    assert result["record_count"] is None


def test_main_persists_cycle_context(tmp_path, monkeypatch):
    output = tmp_path / "gat_history.jsonl"

    monkeypatch.setattr(logger, "OUTPUT", output)
    monkeypatch.setattr(logger, "DATA_DIR", tmp_path)

    cycle = {
        "cycle_id": "cycle-persistence-001",
        "pipeline_status": "FAILED",
        "failed_agent": "FILTER",
        "error": "Simulated FILTER failure",
        "agents": [
            {"agent": "SCOUT", "status": "COMPLETED"},
            {"agent": "FILTER", "status": "FAILED"},
            {"agent": "ANALYST", "status": "PENDING"},
            {"agent": "RISK", "status": "PENDING"},
            {"agent": "EXECUTOR", "status": "PENDING"},
        ],
    }

    logger.main(cycle)

    entries = output.read_text(encoding="utf-8").splitlines()
    assert len(entries) == 1

    saved = json.loads(entries[0])

    assert saved["cycle_id"] == "cycle-persistence-001"
    assert saved["pipeline_status"] == "FAILED"
    assert saved["failed_agent"] == "FILTER"
    assert saved["error"] == "Simulated FILTER failure"
    assert saved["agent_runs"][1]["status"] == "FAILED"
    assert saved["live_trading_enabled"] is False
    assert saved["orders_submitted"] == 0


def test_main_persists_cycle_context(tmp_path, monkeypatch):
    output = tmp_path / "gat_history.jsonl"

    monkeypatch.setattr(logger, "OUTPUT", output)
    monkeypatch.setattr(logger, "DATA_DIR", tmp_path)

    cycle = {
        "cycle_id": "cycle-persistence-001",
        "pipeline_status": "FAILED",
        "failed_agent": "FILTER",
        "error": "Simulated FILTER failure",
        "agents": [
            {"agent": "SCOUT", "status": "COMPLETED"},
            {"agent": "FILTER", "status": "FAILED"},
            {"agent": "ANALYST", "status": "PENDING"},
            {"agent": "RISK", "status": "PENDING"},
            {"agent": "EXECUTOR", "status": "PENDING"},
        ],
    }

    logger.main(cycle)

    entries = output.read_text(encoding="utf-8").splitlines()
    assert len(entries) == 1

    saved = json.loads(entries[0])

    assert saved["cycle_id"] == "cycle-persistence-001"
    assert saved["pipeline_status"] == "FAILED"
    assert saved["failed_agent"] == "FILTER"
    assert saved["error"] == "Simulated FILTER failure"
    assert saved["agent_runs"][1]["status"] == "FAILED"
    assert saved["live_trading_enabled"] is False
    assert saved["orders_submitted"] == 0



def test_inspect_paper_file_disabled_ignores_previous_summary(tmp_path):
    path = tmp_path / "paper_trading_results.json"
    path.write_text(
        '{"status": "ACTIVE", "equity": 42}',
        encoding="utf-8",
    )

    result = logger.inspect_paper_file(path, enabled=False)

    assert result["agent"] == "PAPER_TRADER"
    assert result["status"] == "DISABLED"


def test_inspect_paper_file_reads_active_summary(tmp_path):
    path = tmp_path / "paper_trading_results.json"

    summary = {
        "status": "ACTIVE",
        "cash_balance": 35.0,
        "equity": 40.0,
        "realized_pnl": 0.0,
        "unrealized_pnl": 0.0,
        "open_positions": 1,
        "entries_opened": [{"mint": "TEST"}],
        "exits_closed": [],
    }

    path.write_text(json.dumps(summary), encoding="utf-8")

    result = logger.inspect_paper_file(path, enabled=True)

    assert result["agent"] == "PAPER_TRADER"
    assert result["status"] == "OK"
    assert result["record_count"] == 1
    assert result["equity"] == 40.0
    assert result["open_positions"] == 1


def test_append_pipeline_decisions_links_current_scout_and_filter(
    tmp_path, monkeypatch
):
    scout_events = tmp_path / "scout_evaluations.jsonl"
    decisions_output = tmp_path / "pipeline_decisions.jsonl"
    filter_output = tmp_path / "filter_results.json"

    scout_events.write_text(
        json.dumps({
            "event_type": "SCOUT_STRATEGY_EVALUATION",
            "mint": "OldMint",
            "observed_at": "2026-12-03T10:00:00+00:00",
            "status": "REJECTED",
        }) + "\n",
        encoding="utf-8",
    )
    offset = scout_events.stat().st_size

    with scout_events.open("a", encoding="utf-8") as file:
        file.write(json.dumps({
            "event_type": "SCOUT_STRATEGY_EVALUATION",
            "mint": "CurrentMint",
            "symbol": "CURRENT",
            "strategy": "EARLY-STAGE",
            "observed_at": "2026-12-04T08:30:00+00:00",
            "status": "REJECTED",
            "reasons": ["Failed: liquidity"],
            "price_usd": 0.0005,
            "first_market_price_usd": 0.0005,
            "first_market_pair_address": "InitialPool123",
            "pair_address": "CurrentPool456",
            "first_market_observation_at": "2026-12-04T08:30:00+00:00",
            "first_market_price_context": "FIRST_CYCLE_AFTER_DISCOVERY",
        }) + "\n")

    filter_output.write_text(
        json.dumps([{
            "mint": "CurrentMint",
            "symbol": "CURRENT",
            "status": "REVIEW",
            "reasons": ["LP lock unverified"],
            "checks": {"lp_lock": "REVIEW"},
        }]),
        encoding="utf-8",
    )

    monkeypatch.setattr(logger, "SCOUT_EVALUATIONS_FILE", scout_events)
    monkeypatch.setattr(logger, "DECISIONS_OUTPUT", decisions_output)
    monkeypatch.setattr(
        logger, "AGENT_FILES", {"FILTER": filter_output}
    )

    cycle = {
        "cycle_id": "bi-cycle-001",
        "started_at": "2026-12-04T08:29:00+00:00",
        "scout_evaluations_offset": offset,
        "agents": [
            {"agent": "SCOUT", "status": "COMPLETED"},
            {"agent": "FILTER", "status": "COMPLETED"},
            {"agent": "ANALYST", "status": "PENDING"},
            {"agent": "RISK", "status": "PENDING"},
            {"agent": "EXECUTOR", "status": "PENDING"},
        ],
    }

    count = logger.append_pipeline_decisions(cycle)
    saved = [
        json.loads(line)
        for line in decisions_output.read_text(encoding="utf-8").splitlines()
    ]

    assert count == 2
    assert len(saved) == 2
    assert {item["mint"] for item in saved} == {"CurrentMint"}
    assert {item["cycle_id"] for item in saved} == {"bi-cycle-001"}
    assert {item["agent"] for item in saved} == {"SCOUT", "FILTER"}

    scout_record = next(x for x in saved if x["agent"] == "SCOUT")
    filter_record = next(x for x in saved if x["agent"] == "FILTER")

    assert scout_record["decision_status"] == "REJECTED"
    assert scout_record["market_data"]["price_usd"] == 0.0005
    assert scout_record["first_market_pair_address"] == "InitialPool123"
    assert filter_record["first_market_pair_address"] == "InitialPool123"
    assert filter_record["decision_status"] == "REVIEW"
    assert filter_record["checks"]["lp_lock"] == "REVIEW"
    assert filter_record["market_data"]["price_usd"] == 0.0005
    assert filter_record["upstream_statuses"]["SCOUT"] == "REJECTED"


def test_append_pipeline_decisions_enriches_risk_and_executor_price(
    tmp_path, monkeypatch
):
    output = tmp_path / "pipeline_decisions.jsonl"
    scout_events = tmp_path / "scout_evaluations.jsonl"

    scout_events.write_text(json.dumps({
        "event_type": "SCOUT_STRATEGY_EVALUATION",
        "mint": "SharedMint",
        "observed_at": "2026-12-04T08:30:00+00:00",
        "status": "QUALIFIED",
        "price_usd": 0.001,
        "price_change_1h": 5,
        "liquidity": 30_000,
        "volume_1h": 40_000,
        "market_cap": 100_000,
        "age_hours": 2,
    }) + "\n", encoding="utf-8")

    stage_files = {}
    for agent, item in {
        "FILTER": {"mint": "SharedMint", "status": "PASSED"},
        "ANALYST": {
            "mint": "SharedMint",
            "security_approved": True,
            "filter_status": "PASSED",
            "market_data": {
                "price_usd": 0.001,
                "price_observed_at": "2026-12-04T08:30:00+00:00",
            },
        },
        "OPPORTUNITY_RANKER": {
            "mint": "SharedMint",
            "decision": "TRADE_CANDIDATE",
            "rank": 1,
            "rank_score": 92.0,
            "data_quality_score": 100.0,
            "filter_status": "PASSED",
            "security_approved": True,
            "market_data": {
                "price_usd": 0.001,
                "price_observed_at": "2026-12-04T08:30:00+00:00",
            },
        },
        "RISK": {
            "mint": "SharedMint",
            "risk_status": "ELIGIBLE_FOR_SIMULATION",
            "security_conditional": True,
            "risk_multiplier": 0.5,
            "effective_risk_per_trade_pct": 0.5,
        },
        "EXECUTOR": {
            "mint": "SharedMint",
            "execution_status": "SIMULATION_APPROVED",
        },
    }.items():
        path = tmp_path / f"{agent.lower()}.json"
        path.write_text(json.dumps([item]), encoding="utf-8")
        stage_files[agent] = path

    monkeypatch.setattr(logger, "SCOUT_EVALUATIONS_FILE", scout_events)
    monkeypatch.setattr(logger, "DECISIONS_OUTPUT", output)
    monkeypatch.setattr(logger, "AGENT_FILES", stage_files)

    cycle = {
        "cycle_id": "price-enrichment-cycle",
        "started_at": "2026-12-04T08:29:00+00:00",
        "scout_evaluations_offset": 0,
        "agents": [
            {"agent": name, "status": "COMPLETED"}
            for name in (
                "SCOUT", "FILTER", "ANALYST",
                "OPPORTUNITY_RANKER", "RISK", "EXECUTOR",
            )
        ],
    }

    assert logger.append_pipeline_decisions(cycle) == 6

    saved = [
        json.loads(line)
        for line in output.read_text(encoding="utf-8").splitlines()
    ]
    rank_record = next(
        x for x in saved if x["agent"] == "OPPORTUNITY_RANKER"
    )
    risk_record = next(x for x in saved if x["agent"] == "RISK")
    executor_record = next(x for x in saved if x["agent"] == "EXECUTOR")

    assert rank_record["decision_status"] == "TRADE_CANDIDATE"
    assert rank_record["opportunity_rank"] == 1
    assert rank_record["rank_score"] == 92.0
    assert rank_record["upstream_statuses"]["ANALYST"] == "SECURITY_APPROVED"
    assert risk_record["security_conditional"] is True
    assert risk_record["risk_multiplier"] == 0.5
    assert risk_record["effective_risk_per_trade_pct"] == 0.5
    assert risk_record["market_data"]["price_usd"] == 0.001
    assert executor_record["market_data"]["price_usd"] == 0.001
    assert executor_record["upstream_statuses"]["RISK"] == (
        "ELIGIBLE_FOR_SIMULATION"
    )


def test_append_pipeline_decisions_skips_failed_agents(
    tmp_path, monkeypatch
):
    output = tmp_path / "pipeline_decisions.jsonl"
    filter_output = tmp_path / "filter_results.json"
    filter_output.write_text(
        json.dumps([{"mint": "StaleMint", "status": "PASSED"}]),
        encoding="utf-8",
    )

    monkeypatch.setattr(logger, "DECISIONS_OUTPUT", output)
    monkeypatch.setattr(
        logger,
        "SCOUT_EVALUATIONS_FILE",
        tmp_path / "missing_scout_events.jsonl",
    )
    monkeypatch.setattr(logger, "AGENT_FILES", {"FILTER": filter_output})

    cycle = {
        "cycle_id": "failed-cycle",
        "started_at": "2026-12-04T08:00:00+00:00",
        "agents": [
            {"agent": "SCOUT", "status": "COMPLETED"},
            {"agent": "FILTER", "status": "FAILED"},
        ],
    }

    assert logger.append_pipeline_decisions(cycle) == 0
    assert not output.exists()


def test_append_pipeline_decisions_requires_cycle_context(
    tmp_path, monkeypatch
):
    output = tmp_path / "pipeline_decisions.jsonl"
    monkeypatch.setattr(logger, "DECISIONS_OUTPUT", output)

    assert logger.append_pipeline_decisions(None) == 0
    assert logger.append_pipeline_decisions({"cycle_id": "missing-start"}) == 0
    assert not output.exists()
