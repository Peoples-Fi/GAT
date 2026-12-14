import json

from agents import grok_ab_shadow


def test_build_comparisons_measures_vetoes_and_keeps_cycle_cost_once():
    baseline = [
        {"mint": "MintA", "decision": "TRADE_CANDIDATE", "rank_score": 85},
        {"mint": "MintB", "decision": "WATCH", "rank_score": 55},
    ]
    actual = [
        {
            "mint": "MintA",
            "decision": "REJECT",
            "grok_decision": "REJECT",
            "grok_score": 20,
            "filter_status": "PASSED",
            "rank_score": 85,
        },
        {
            "mint": "MintB",
            "decision": "WATCH",
            "grok_decision": "WATCH",
            "grok_score": 50,
            "filter_status": "REVIEW",
            "rank_score": 55,
        },
    ]

    rows = grok_ab_shadow.build_comparisons(
        "cycle-ab-1",
        baseline,
        actual,
        grok_result={
            "status": "COMPLETED",
            "cycle_id": "cycle-ab-1",
            "usage_cost_usd": 0.003,
            "requests_made": 2,
            "usage": {"total_tokens": 1200},
        },
        observed_at="2026-12-14T12:00:00+00:00",
    )

    by_mint = {item["mint"]: item for item in rows}
    assert by_mint["MintA"]["comparison"] == "GROK_VETOED_BASELINE_CANDIDATE"
    assert by_mint["MintB"]["comparison"] == "UNCHANGED"
    assert by_mint["MintA"]["cycle_cost_usd"] is None
    assert by_mint["MintB"]["cycle_cost_usd"] is None
    assert by_mint["MintA"]["grok_requests_made"] is None
    assert by_mint["MintA"]["execution_authorized"] is False

    cycle = grok_ab_shadow.build_cycle_record(
        "cycle-ab-1",
        {
            "status": "COMPLETED",
            "cycle_id": "cycle-ab-1",
            "usage_cost_usd": 0.003,
            "requests_made": 2,
            "usage": {"total_tokens": 1200},
        },
    )
    assert cycle["cycle_cost_usd"] == 0.003
    assert cycle["requests_made"] == 2
    assert cycle["event_type"] == "GROK_AB_SHADOW_CYCLE"
    assert cycle["comparison_scope"].startswith("OPPORTUNITY_RANKER_ONLY")


def test_append_comparisons_is_idempotent_and_append_only(tmp_path):
    path = tmp_path / "grok_ab_shadow.jsonl"
    rows = grok_ab_shadow.build_comparisons(
        "cycle-ab-2",
        [{"mint": "MintA", "decision": "TRADE_CANDIDATE"}],
        [{"mint": "MintA", "decision": "WATCH", "grok_decision": "WATCH"}],
        grok_result={
            "status": "COMPLETED",
            "cycle_id": "cycle-ab-2",
            "usage_cost_usd": 0.001,
        },
    )

    first = grok_ab_shadow.append_comparisons(path, rows)
    second = grok_ab_shadow.append_comparisons(path, rows)

    stored = [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
    ]
    assert first["written"] == 1
    assert second["written"] == 0
    assert second["duplicates"] == 1
    assert len(stored) == 1
    assert stored[0]["comparison"] == "GROK_VETOED_BASELINE_CANDIDATE"


def test_unavailable_or_mismatched_grok_is_not_classified_as_a_veto():
    rows = grok_ab_shadow.build_comparisons(
        "cycle-ab-mismatch",
        [{"mint": "MintA", "decision": "TRADE_CANDIDATE"}],
        [{"mint": "MintA", "decision": "WATCH"}],
        grok_result={
            "status": "COMPLETED",
            "cycle_id": "older-cycle",
        },
    )
    assert rows[0]["comparison"] == "GROK_UNAVAILABLE"
    assert rows[0]["grok_cycle_id_valid"] is False
    assert rows[0]["cycle_cost_usd"] is None
    assert rows[0]["cost_reporting_status"] == "UNAVAILABLE"


def test_empty_candidate_cycle_still_records_grok_usage_once(tmp_path):
    path = tmp_path / "grok_ab_shadow.jsonl"
    cycle = grok_ab_shadow.build_cycle_record(
        "cycle-empty",
        {
            "status": "COMPLETED",
            "cycle_id": "cycle-empty",
            "usage_cost_usd": 0.004,
            "requests_made": 1,
            "usage": {"total_tokens": 600},
        },
    )

    first = grok_ab_shadow.append_comparisons(path, [cycle])
    second = grok_ab_shadow.append_comparisons(path, [cycle])
    stored = [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
    ]

    assert first["written"] == 1
    assert second["written"] == 0
    assert second["duplicates"] == 1
    assert len(stored) == 1
    assert stored[0]["cycle_cost_usd"] == 0.004
    assert "mint" not in stored[0]


def test_shadow_comparisons_require_cycle_id():
    import pytest

    with pytest.raises(ValueError, match="cycle_id"):
        grok_ab_shadow.build_comparisons(
            "",
            [],
            [],
        )
