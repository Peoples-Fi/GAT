import json

from agents import opportunity_ranker as ranker


def _analyst_candidate(mint, **overrides):
    item = {
        "mint": mint,
        "symbol": "TEST",
        "name": "Test Token",
        "strategy": "EARLY-STAGE",
        "strategies": ["EARLY-STAGE"],
        "strategy_version": 1,
        "opportunity_score": 82.0,
        "filter_status": "PASSED",
        "security_approved": True,
        "security_assessment": {
            "severity": "CLEAR",
            "verification_complete": True,
        },
        "market_data": {
            "scout_score": 80.0,
            "price_usd": 0.001,
            "price_observed_at": "2026-12-11T12:00:00+00:00",
            "price_timestamp_quality": "PROVIDER",
            "liquidity": 50000,
            "volume_1h": 60000,
            "market_cap": 150000,
            "age_hours": 5.0,
        },
        "analysis_reasons": [],
        "filter_reasons": [],
        "trading_allowed": False,
        "discovery_sources": ["LATEST PROFILES"],
    }
    item.update(overrides)
    return item


def _watch_candidate(mint, score=98.0):
    return {
        "status": "WATCHLIST",
        "mint": mint,
        "symbol": "WATCH",
        "name": "Watch Token",
        "strategy": "EARLY-STAGE",
        "strategies": ["EARLY-STAGE"],
        "strategy_version": 1,
        "score": score,
        "liquidity": 12000,
        "volume_1h": 20000,
        "market_cap": 100000,
        "age_hours": 2.5,
        "price_usd": 0.001,
        "price_observed_at": "2026-12-11T12:00:00+00:00",
        "price_timestamp_quality": "PROVIDER",
        "reasons": ["Near threshold"],
        "sources": ["LATEST PROFILES"],
    }

_AUTO_GROK = object()


def _default_grok_result(analyst_results, watchlist_candidates):
    candidates = {}
    for item in list(analyst_results) + list(watchlist_candidates):
        if isinstance(item, dict) and isinstance(item.get("mint"), str):
            candidates[item["mint"]] = {
                "mint": item["mint"],
                "decision": "APPROVE",
                "score": 90,
                "confidence": "high",
                "security_assessment": "CLEAR",
                "risk_multiplier": 1.0,
                "rationale": "Evidence supports continued evaluation.",
                "narrative": "No additional narrative signal.",
                "catalysts": [],
                "security_concerns": [],
                "required_checks": [],
                "risks": [],
                "evidence_urls": [],
            }
    return {
        "status": "COMPLETED",
        "candidate_count": len(candidates),
        "candidates": list(candidates.values()),
        "portfolio_directive": {
            "capital_posture": "BALANCED",
            "risk_budget_multiplier": 1.0,
            "max_open_positions": 3,
            "max_total_exposure_pct": 20.0,
            "max_daily_loss_pct": 3.0,
            "rationale": "Test portfolio policy.",
            "security_alerts": [],
        },
    }


def _rank(
    analyst_results,
    watchlist_candidates,
    *,
    grok_result=_AUTO_GROK,
):
    if grok_result is _AUTO_GROK:
        grok_result = _default_grok_result(
            analyst_results,
            watchlist_candidates,
        )
    return ranker.rank_candidates(
        analyst_results,
        watchlist_candidates,
        grok_result=grok_result,
    )


def test_ranker_marks_filter_passed_high_score_as_candidate():
    results = _rank(
        [_analyst_candidate("ApprovedMint123")],
        [],
    )

    assert len(results) == 1
    assert results[0]["decision"] == "TRADE_CANDIDATE"
    assert results[0]["security_approved"] is True
    assert results[0]["simulation_allowed"] is False
    assert results[0]["trading_allowed"] is False
    assert results[0]["execution_authorized"] is False


def test_grok_can_reject_watchlist_tokens():
    item = _watch_candidate("WatchRejectedMint123")
    grok_result = {
        "status": "COMPLETED",
        "candidate_count": 1,
        "portfolio_directive": {
            "capital_posture": "DEFENSIVE",
            "risk_budget_multiplier": 0.25,
            "max_open_positions": 1,
            "max_total_exposure_pct": 5.0,
            "max_daily_loss_pct": 1.0,
            "rationale": "Preserve capital.",
            "security_alerts": ["Critical token concern."],
        },
        "candidates": [{
            "mint": "WatchRejectedMint123",
            "decision": "REJECT",
            "score": 5,
            "confidence": "high",
            "security_assessment": "CRITICAL",
            "risk_multiplier": 0.0,
            "rationale": "Critical risk.",
            "narrative": "",
            "catalysts": [],
            "security_concerns": ["Critical token concern."],
            "required_checks": [],
            "risks": ["Critical risk."],
            "evidence_urls": [],
        }],
    }

    result = ranker.rank_candidates(
        [],
        [item],
        grok_result=grok_result,
    )[0]

    assert result["decision"] == "REJECT"
    assert result["grok_decision"] == "REJECT"
    assert result["security_approved"] is False
    assert result["execution_authorized"] is False


def test_watchlist_is_retained_but_never_security_approved():
    results = _rank(
        [],
        [_watch_candidate("WatchMint123")],
    )

    assert results[0]["decision"] == "WATCH"
    assert results[0]["filter_status"] == "NOT_EVALUATED"
    assert results[0]["security_approved"] is False
    assert results[0]["score_basis"] == "SCOUT_SCORE_PROXY"
    assert results[0]["trading_allowed"] is False
    assert results[0]["simulation_allowed"] is False


def test_rejected_candidate_cannot_become_candidate_from_high_score():
    item = _analyst_candidate(
        "RejectedMint123",
        filter_status="REJECTED",
        security_approved=False,
        security_assessment={"severity": "CRITICAL"},
    )

    result = _rank([item], [])[0]
    assert result["decision"] == "REJECT"
    assert result["security_classification"] == "CRITICAL_OR_POLICY_REJECT"


def test_review_candidate_stays_watch_even_with_high_score():
    item = _analyst_candidate(
        "ReviewMint123",
        filter_status="REVIEW",
        security_approved=False,
        security_assessment={"severity": "UNVERIFIED"},
        filter_reasons=["RPC holder information unavailable"],
    )

    result = _rank([item], [])[0]
    assert result["decision"] == "WATCH"
    assert result["security_classification"] == "UNVERIFIED"
    assert result["security_approved"] is False


def test_watchlist_duplicate_is_overridden_by_analyst_record():
    results = _rank(
        [_analyst_candidate("SharedMint123")],
        [_watch_candidate("SharedMint123")],
    )

    assert len(results) == 1
    assert results[0]["decision"] == "TRADE_CANDIDATE"


def test_invalid_opportunity_score_cannot_enter_trade_candidate():
    item = _analyst_candidate("BadScoreMint123", opportunity_score=float("nan"))
    result = _rank([item], [])[0]

    assert result["decision"] == "WATCH"
    assert result["rank_score"] is None
    assert result["trading_allowed"] is False


def test_data_quality_score_tracks_missing_market_fields():
    complete = _analyst_candidate("CompleteMint123")
    incomplete = _analyst_candidate(
        "IncompleteMint123",
        market_data={"liquidity": 1000, "volume_1h": 5000},
    )

    complete_score, complete_missing = ranker.calculate_data_quality(complete)
    incomplete_score, incomplete_missing = ranker.calculate_data_quality(incomplete)

    assert complete_score == 100.0
    assert complete_missing == []
    assert incomplete_score < complete_score
    assert set(incomplete_missing) == {
        "price",
        "price_timestamp",
        "market_cap",
        "age_hours",
    }


def test_ranker_main_writes_atomic_json_output(tmp_path, monkeypatch):
    analyst_input = tmp_path / "analyst.json"
    watchlist_input = tmp_path / "watchlist.json"
    output = tmp_path / "rankings.json"
    grok_input = tmp_path / "grok_director_results.json"
    analyst_input.write_text(
        json.dumps([_analyst_candidate("ApprovedMint123")]),
        encoding="utf-8",
    )
    watchlist_input.write_text(
        json.dumps([_watch_candidate("WatchMint123")]),
        encoding="utf-8",
    )

    monkeypatch.setattr(ranker, "ANALYST_INPUT", analyst_input)
    monkeypatch.setattr(ranker, "WATCHLIST_INPUT", watchlist_input)
    monkeypatch.setattr(ranker, "OUTPUT", output)

    grok_decisions = [
        {
            "mint": mint,
            "decision": "APPROVE",
            "score": 90,
            "confidence": "high",
            "security_assessment": "CLEAR",
            "risk_multiplier": 1.0,
            "rationale": "Approved for continued evaluation.",
            "narrative": "",
            "catalysts": [],
            "security_concerns": [],
            "required_checks": [],
            "risks": [],
            "evidence_urls": [],
        }
        for mint in ("ApprovedMint123", "WatchMint123")
    ]
    grok_input.write_text(
        json.dumps({
            "status": "COMPLETED",
            "candidate_count": 2,
            "candidates": grok_decisions,
            "portfolio_directive": {
                "capital_posture": "BALANCED",
                "risk_budget_multiplier": 1.0,
                "max_open_positions": 3,
                "max_total_exposure_pct": 20.0,
                "max_daily_loss_pct": 3.0,
                "rationale": "Test policy.",
                "security_alerts": [],
            },
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(ranker, "GROK_DIRECTOR_INPUT", grok_input)
    summary = ranker.main()
    saved = json.loads(output.read_text(encoding="utf-8"))

    assert summary["status"] == "COMPLETED"
    assert summary["candidate_count"] == 2
    assert summary["trade_candidate_count"] == 1
    assert [item["mint"] for item in saved] == [
        "ApprovedMint123",
        "WatchMint123",
    ]




def test_missing_grok_director_cannot_create_trade_candidate():
    result = ranker.rank_candidates(
        [_analyst_candidate("NoGrokMint123")],
        [],
        grok_result=None,
    )[0]

    assert result["decision"] == "WATCH"
    assert result["grok_status"] == "MISSING_OR_INCOMPLETE"
    assert result["execution_authorized"] is False


def test_passed_filter_with_incomplete_security_assessment_stays_watch():
    item = _analyst_candidate(
        "UnverifiedMint123",
        security_assessment={
            "severity": "UNVERIFIED",
            "verification_complete": False,
            "verification_gaps": ["RPC holder information unavailable"],
        },
    )

    result = _rank([item], [])[0]
    assert result["decision"] == "WATCH"
    assert result["security_approved"] is False
    assert result["security_classification"] == "UNVERIFIED"


def test_passed_filter_with_critical_assessment_is_rejected():
    item = _analyst_candidate(
        "CriticalMint123",
        security_assessment={
            "severity": "CRITICAL",
            "verification_complete": True,
            "critical_findings": ["Active mint authority"],
        },
    )

    result = _rank([item], [])[0]
    assert result["decision"] == "REJECT"
    assert result["security_approved"] is False


def test_missing_or_untimestamped_price_stays_watch():
    item = _analyst_candidate(
        "StaleQuoteMint123",
        market_data={
            "price_usd": None,
            "price_observed_at": None,
            "liquidity": 50000,
            "volume_1h": 60000,
            "market_cap": 150000,
            "age_hours": 5.0,
        },
    )

    result = _rank([item], [])[0]
    assert result["decision"] == "WATCH"
    assert result["security_approved"] is True
    assert result["trading_allowed"] is False



def test_allowlisted_review_ranks_as_conditional_paper_candidate():
    item = _analyst_candidate(
        "ConditionalMint123",
        filter_status="REVIEW",
        security_approved=False,
        security_conditional=True,
        security_assessment={
            "severity": "ELEVATED",
            "verification_complete": True,
            "conditional_eligible": True,
            "critical_findings": [],
            "elevated_findings": ["RugCheck moderate risk score: 25"],
            "verification_gaps": [],
        },
    )

    result = _rank([item], [])[0]
    assert result["decision"] == "TRADE_CANDIDATE"
    assert result["security_approved"] is False
    assert result["security_conditional"] is True
    assert result["security_classification"] == "ELEVATED"
    assert result["trading_allowed"] is False
    assert result["simulation_allowed"] is False
    assert result["rank_score"] < 85.6


def test_unrecognized_elevated_warning_stays_watch():
    item = _analyst_candidate(
        "UnlistedWarningMint123",
        filter_status="REVIEW",
        security_approved=False,
        security_conditional=False,
        security_assessment={
            "severity": "ELEVATED",
            "verification_complete": True,
            "conditional_eligible": False,
            "critical_findings": [],
            "elevated_findings": ["Creator history: suspicious prior launches"],
            "verification_gaps": [],
        },
    )

    result = _rank([item], [])[0]
    assert result["decision"] == "WATCH"
    assert result["security_conditional"] is False



def test_filter_rejected_is_hard_veto_even_when_grok_says_watch():
    item = _analyst_candidate(
        "FilterVetoMint123",
        filter_status="REJECTED",
        security_approved=False,
        security_assessment={
            "severity": "CRITICAL",
            "verification_complete": True,
            "critical_findings": ["Critical authority risk"],
        },
        filter_reasons=["FILTER_REJECTED"],
    )
    grok = {
        "status": "COMPLETED",
        "cycle_id": "cycle-hard-veto",
        "candidate_count": 1,
        "portfolio_directive": {
            "capital_posture": "BALANCED",
            "risk_budget_multiplier": 1.0,
            "max_open_positions": 3,
            "max_total_exposure_pct": 20.0,
            "max_daily_loss_pct": 3.0,
        },
        "candidates": [{
            "mint": item["mint"],
            "decision": "WATCH",
            "security_assessment": "CLEAR",
            "risk_multiplier": 1.0,
            "score": 90,
        }],
    }

    result = ranker.rank_candidates(
        [item], [], grok_result=grok, cycle_id="cycle-hard-veto"
    )[0]

    assert result["decision"] == "REJECT"
    assert result["filter_status"] == "REJECTED"
    assert result["execution_authorized"] is False


def test_ranker_rejects_grok_result_from_another_cycle():
    item = _analyst_candidate("CycleMismatchMint123")
    grok = _default_grok_result([item], [])
    grok["cycle_id"] = "different-cycle"

    result = ranker.rank_candidates(
        [item], [], grok_result=grok, cycle_id="current-cycle"
    )[0]

    assert result["decision"] == "WATCH"
    assert result["execution_authorized"] is False


def test_missing_market_data_is_handled_before_grok_approval():
    item = _analyst_candidate(
        "MissingDataBeforeGrok123",
        market_data={
            "price_usd": None,
            "price_observed_at": None,
            "liquidity": 50000,
            "volume_1h": 60000,
            "market_cap": 150000,
            "age_hours": 5,
        },
    )
    grok = _default_grok_result([item], [])
    result = ranker.rank_candidates([item], [], grok_result=grok)[0]

    assert result["decision"] == "WATCH"
    assert "Required market data is missing or invalid." in result["reasons"]
    assert result["execution_authorized"] is False



def test_provider_quote_timestamp_unknown_blocks_trade_candidate():
    item = _analyst_candidate(
        "UnknownTimestampMint123",
        market_data={
            "price_usd": 0.01,
            "price_observed_at": None,
            "price_timestamp_quality": "UNKNOWN",
            "liquidity": 50000,
            "volume_1h": 60000,
            "market_cap": 150000,
            "age_hours": 5,
        },
    )
    grok = _default_grok_result([item], [])

    result = ranker.rank_candidates(
        [item], [], grok_result=grok
    )[0]

    assert result["decision"] == "WATCH"
    assert "price_timestamp" in result["missing_data"]
    assert result["execution_authorized"] is False


def test_ranker_main_records_grok_ab_shadow_without_changing_operational_result(
    tmp_path, monkeypatch
):
    candidate = _analyst_candidate("ShadowCandidateMint123")
    grok = _default_grok_result([candidate], [])
    grok["cycle_id"] = "cycle-shadow-test"
    grok["usage"] = {"total_tokens": 900}
    grok["requests_made"] = 1
    grok["candidates"][0]["decision"] = "REJECT"

    analyst_path = tmp_path / "analyst_results.json"
    watchlist_path = tmp_path / "scout_watchlist.json"
    grok_path = tmp_path / "grok_director_results.json"
    output_path = tmp_path / "opportunity_rankings.json"
    shadow_path = tmp_path / "grok_ab_shadow.jsonl"

    analyst_path.write_text(json.dumps([candidate]), encoding="utf-8")
    watchlist_path.write_text("[]", encoding="utf-8")
    grok_path.write_text(json.dumps(grok), encoding="utf-8")

    monkeypatch.setattr(ranker, "ANALYST_INPUT", analyst_path)
    monkeypatch.setattr(ranker, "WATCHLIST_INPUT", watchlist_path)
    monkeypatch.setattr(ranker, "GROK_DIRECTOR_INPUT", grok_path)
    monkeypatch.setattr(ranker, "OUTPUT", output_path)
    monkeypatch.setattr(ranker.settings, "GAT_GROK_AB_SHADOW_FILE", shadow_path)

    summary = ranker.main(cycle_id="cycle-shadow-test")
    operational = json.loads(output_path.read_text(encoding="utf-8"))
    events = [
        json.loads(line)
        for line in shadow_path.read_text(encoding="utf-8").splitlines()
    ]

    comparison = next(
        item for item in events
        if item.get("event_type") == "GROK_AB_SHADOW_COMPARISON"
    )
    cycle_record = next(
        item for item in events
        if item.get("event_type") == "GROK_AB_SHADOW_CYCLE"
    )

    assert operational[0]["decision"] == "REJECT"
    assert comparison["baseline_without_grok"] == "TRADE_CANDIDATE"
    assert comparison["actual_with_grok"] == "REJECT"
    assert comparison["comparison"] == "GROK_VETOED_BASELINE_CANDIDATE"
    assert comparison["execution_authorized"] is False
    assert cycle_record["cycle_id"] == "cycle-shadow-test"
    assert cycle_record["requests_made"] == 1
    assert cycle_record["cycle_cost_usd"] is None
    assert cycle_record["baseline_trade_candidate_count"] == 1
    assert cycle_record["actual_trade_candidate_count"] == 0
    assert cycle_record["comparison_counts"] == {
        "GROK_VETOED_BASELINE_CANDIDATE": 1
    }
    assert summary["ab_shadow"]["status"] == "COMPLETED"
