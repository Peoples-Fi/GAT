import json
from datetime import datetime, timedelta, timezone

from agents import bi_coverage


MINT = "CoverageTestMint"
START = datetime(2026, 12, 1, tzinfo=timezone.utc)


def write_jsonl(path, rows):
    path.write_text(
        "".join(json.dumps(row) + "\n" for row in rows),
        encoding="utf-8",
    )


def snapshot(mint, price, at):
    return {
        "source": "dexscreener",
        "chain": "solana",
        "mint": mint,
        "pair_address": "COVERAGE_POOL",
        "price_usd": price,
        "observed_at": at.isoformat(),
        "price_observed_at": at.isoformat(),
    }


def decision(cycle, mint, agent, status):
    return {
        "event_type": "PIPELINE_DECISION",
        "cycle_id": cycle,
        "mint": mint,
        "agent": agent,
        "decision_status": status,
    }


def run_report(tmp_path, history, observations=None, decisions=None):
    history_path = tmp_path / "scout_history.json"
    observations_path = tmp_path / "market_observations.jsonl"
    ohlcv_path = tmp_path / "market_ohlcv.jsonl"
    decisions_path = tmp_path / "pipeline_decisions.jsonl"
    output_path = tmp_path / "bi_coverage_report.json"

    history_path.write_text(
        json.dumps(history),
        encoding="utf-8",
    )
    write_jsonl(observations_path, observations or [])

    if decisions is not None:
        write_jsonl(decisions_path, decisions)

    return bi_coverage.generate_bi_coverage_report(
        history_path=history_path,
        observations_path=observations_path,
        ohlcv_path=ohlcv_path,
        decisions_path=decisions_path,
        output_path=output_path,
    ), output_path


def test_coverage_preserves_tokens_without_market_or_decision_data(
    tmp_path,
):
    report, output = run_report(
        tmp_path,
        {
            "MissingPriceA": {
                "first_seen_at": START.isoformat(),
            },
            "MissingPriceB": {},
        },
    )

    assert report["summary"]["history_tokens_total"] == 2
    assert report["summary"]["tokens_non_reconstructable"] == 2
    assert report["summary"]["tokens_reconstructable"] == 0
    assert report["summary"]["first_contact"]["with_valid_price"] == 0
    assert report["summary"]["filter_bypass"]["tokens_with_block_evidence"] == 0
    assert report["summary"]["counterfactual"]["results_generated"] is False

    assert all(
        item["reconstruction_status"] == "NON_RECONSTRUCTABLE"
        for item in report["tokens"]
    )
    assert all(
        item["reconstruction_reason"] == "MISSING_FIRST_MARKET_PRICE"
        for item in report["tokens"]
    )
    assert all(
        item["counterfactual_data_status"]
        == "NOT_EVALUABLE_MISSING_DECISION_HISTORY"
        for item in report["tokens"]
    )

    saved = json.loads(output.read_text(encoding="utf-8"))
    assert saved["summary"]["history_tokens_total"] == 2
    assert saved["live_execution"] is False
    assert saved["orders_submitted"] == 0


def test_coverage_identifies_full_horizon_and_same_cycle_filter_evidence(
    tmp_path,
):
    record = {
        "symbol": "COV",
        "strategy": "TEST",
        "first_seen_at": START.isoformat(),
        "first_market_price_usd": 1.25,
        "first_market_observation_at": START.isoformat(),
        "first_market_pair_address": "COVERAGE_POOL",
    }

    decisions = [
        decision("cycle-1", MINT, "SCOUT", "QUALIFIED"),
        decision("cycle-1", MINT, "FILTER", "REJECTED"),
        decision("cycle-2", MINT, "SCOUT", "QUALIFIED"),
        decision("cycle-2", MINT, "FILTER", "PASSED"),
    ]

    report, _ = run_report(
        tmp_path,
        {MINT: record},
        observations=[
            snapshot(
                MINT,
                1.30,
                START + timedelta(minutes=5 * index),
            )
            for index in range(1, 289)
        ],
        decisions=decisions,
    )

    token = report["tokens"][0]

    assert token["reconstruction_status"] == "RECONSTRUCTABLE"
    assert token["first_contact"]["price_usd"] == 1.25
    assert token["first_contact"]["observed_at"] == START.isoformat()
    assert token["market_data"]["followup_observations"] == 288
    assert token["market_data"]["full_analysis_window_observed"] is True
    assert (
        token["market_data"]["full_analysis_window_coverage_complete"]
        is True
    )
    assert (
        token["market_data"]["temporal_coverage"][
            "interval_coverage_complete"
        ]
        is True
    )

    assert token["filter_bypass_evidence"]["status"] == (
        "FILTER_BLOCK_EVIDENCE_FOUND"
    )
    assert token["filter_bypass_evidence"]["qualifying_cycles"] == [
        {
            "cycle_id": "cycle-1",
            "filter_statuses": ["REJECTED"],
        }
    ]
    assert token["counterfactual_data_status"] == (
        "ELIGIBLE_FOR_FULL_HORIZON_COUNTERFACTUAL"
    )
    assert report["summary"]["counterfactual"]["full_horizon_candidates"] == 1
    assert report["summary"]["counterfactual"]["results_generated"] is False


def test_coverage_marks_short_filter_case_as_provisional(tmp_path):
    record = {
        "first_seen_at": START.isoformat(),
        "first_market_price_usd": 1.0,
        "first_market_observation_at": START.isoformat(),
        "first_market_pair_address": "COVERAGE_POOL",
    }

    decisions = [
        decision("cycle-1", MINT, "SCOUT", "QUALIFIED"),
        decision("cycle-1", MINT, "FILTER", "REVIEW"),
    ]

    report, _ = run_report(
        tmp_path,
        {MINT: record},
        observations=[
            snapshot(MINT, 1.1, START + timedelta(hours=1)),
        ],
        decisions=decisions,
    )

    token = report["tokens"][0]

    assert token["reconstruction_status"] == "RECONSTRUCTABLE"
    assert token["market_data"]["full_analysis_window_observed"] is False
    assert token["counterfactual_data_status"] == (
        "PROVISIONAL_MARKET_WINDOW"
    )
    assert report["summary"]["counterfactual"]["provisional_candidates"] == 1


def test_coverage_rejects_filter_events_from_different_cycles(tmp_path):
    record = {
        "first_seen_at": START.isoformat(),
        "first_market_price_usd": 1.0,
        "first_market_observation_at": START.isoformat(),
    }

    decisions = [
        decision("cycle-scout", MINT, "SCOUT", "QUALIFIED"),
        decision("cycle-filter", MINT, "FILTER", "REJECTED"),
    ]

    report, _ = run_report(
        tmp_path,
        {MINT: record},
        decisions=decisions,
    )

    token = report["tokens"][0]

    assert token["filter_bypass_evidence"]["status"] == (
        "NO_QUALIFIED_FILTER_BLOCK_EVIDENCE"
    )
    assert token["filter_bypass_evidence"]["qualifying_cycles"] == []
    assert token["counterfactual_data_status"] == (
        "NOT_EVALUABLE_NO_FILTER_BLOCK_EVIDENCE"
    )


def test_coverage_distinguishes_missing_first_contact_timestamp(tmp_path):
    record = {
        "first_seen_at": START.isoformat(),
        "first_market_price_usd": 1.5,
    }

    report, _ = run_report(tmp_path, {MINT: record})

    token = report["tokens"][0]
    assert token["reconstruction_status"] == "NON_RECONSTRUCTABLE"
    assert token["reconstruction_reason"] == (
        "MISSING_FIRST_MARKET_TIMESTAMP"
    )
    assert token["first_contact"]["has_valid_price"] is True
    assert token["first_contact"]["has_valid_timestamp"] is False


def test_coverage_reports_invalid_decision_lines(tmp_path):
    report, _ = run_report(
        tmp_path,
        {"NoPrice": {}},
    )

    decisions_path = tmp_path / "pipeline_decisions.jsonl"
    decisions_path.write_text(
        "{bad json\n"
        + json.dumps(decision("c1", MINT, "SCOUT", "QUALIFIED"))
        + "\n",
        encoding="utf-8",
    )

    report = bi_coverage.generate_bi_coverage_report(
        history_path=tmp_path / "scout_history.json",
        observations_path=tmp_path / "market_observations.jsonl",
        ohlcv_path=tmp_path / "market_ohlcv.jsonl",
        decisions_path=decisions_path,
        output_path=tmp_path / "report_again.json",
    )

    assert report["sources"]["pipeline_decisions"]["invalid_json_lines"] == 1
    assert report["sources"]["pipeline_decisions"]["valid_pipeline_decisions"] == 1
    assert report["summary"]["filter_bypass"]["tokens_with_block_evidence"] == 0



def test_coverage_rejects_sparse_twenty_four_hour_horizon(tmp_path):
    record = {
        "first_seen_at": START.isoformat(),
        "first_market_price_usd": 1.0,
        "first_market_observation_at": START.isoformat(),
        "first_market_pair_address": "COVERAGE_POOL",
    }
    decisions = [
        decision("cycle-1", MINT, "SCOUT", "QUALIFIED"),
        decision("cycle-1", MINT, "FILTER", "REVIEW"),
    ]

    report, _ = run_report(
        tmp_path,
        {MINT: record},
        observations=[
            snapshot(
                MINT,
                1.01,
                START + timedelta(hours=24),
            ),
        ],
        decisions=decisions,
    )

    token = report["tokens"][0]

    assert token["market_data"]["full_analysis_window_observed"] is True
    assert (
        token["market_data"]["full_analysis_window_coverage_complete"]
        is False
    )
    assert (
        token["market_data"]["temporal_coverage"]["max_gap_seconds"]
        == 86400.0
    )
    assert token["counterfactual_data_status"] == (
        "PROVISIONAL_INSUFFICIENT_TEMPORAL_COVERAGE"
    )
    assert report["summary"]["counterfactual"]["full_horizon_candidates"] == 0
    assert (
        report["summary"]["counterfactual"][
            "insufficient_temporal_coverage_candidates"
        ]
        == 1
    )


def test_coverage_keeps_last_pool_separate_from_first_contact_pool(
    tmp_path,
):
    record = {
        "first_seen_at": START.isoformat(),
        "first_market_price_usd": 1.0,
        "first_market_observation_at": START.isoformat(),
        "last_pair_address": "LAST_KNOWN_POOL",
    }

    report, _ = run_report(
        tmp_path,
        {MINT: record},
        observations=[
            {
                **snapshot(
                    MINT,
                    1.10,
                    START + timedelta(minutes=5),
                ),
                "pair_address": "LAST_KNOWN_POOL",
            }
        ],
    )

    token = report["tokens"][0]

    assert token["reconstruction_status"] == "NON_RECONSTRUCTABLE"
    assert token["reconstruction_reason"] == "MISSING_FIRST_MARKET_POOL"
    assert token["first_contact"]["pool_address"] is None
    assert token["first_contact"]["pool_source"] is None
    assert token["first_contact"]["has_pool_address"] is False
    assert token["first_contact"]["last_known_pool_address"] == (
        "LAST_KNOWN_POOL"
    )
    assert token["first_contact"]["has_last_known_pool_address"] is True
