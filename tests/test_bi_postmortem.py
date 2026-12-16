from datetime import datetime, timedelta, timezone

from agents import bi_postmortem


NOW = datetime(2026, 12, 16, 12, tzinfo=timezone.utc)


def trade(index, *, closed_hours=2):
    pessimistic = 1.5 if index % 2 == 0 else -0.5
    return {
        "trade_id": f"TRADE_{index}",
        "mint": f"MINT_{index}",
        "strategy": "EARLY-STAGE" if index % 2 == 0 else "ESTABLISHED",
        "opened_at": (NOW - timedelta(hours=closed_hours + 1)).isoformat(),
        "closed_at": (NOW - timedelta(hours=closed_hours)).isoformat(),
        "realized_pnl_usd": pessimistic + 0.1,
        "pessimistic_realized_pnl_usd": pessimistic,
        "return_pct": pessimistic * 2,
        "estimated_stop_loss_usd": 0.5,
        "risk_budget_usd": 0.4,
        "grok_decision": "APPROVE",
        "grok_cycle_id": f"CYCLE_{index}",
        "filter_status": "PASSED",
        "risk_status": "ELIGIBLE_FOR_SIMULATION",
    }


def test_postmortem_uses_closed_paper_trades_and_reports_daily_weekly_metrics():
    rows = [trade(index) for index in range(30)]
    rows.append(dict(rows[0]))  # Duplicate trade_id must be removed.
    repeated_mint_trade = trade(0, closed_hours=3)
    repeated_mint_trade["trade_id"] = "TRADE_0_SECOND"
    rows.append(repeated_mint_trade)
    rows.append(trade(99, closed_hours=48))

    report = bi_postmortem.build_report(
        rows, now=NOW, bootstrap_iterations=100
    )

    assert report["mode"] == "READ_ONLY_CLOSED_PAPER_TRADE_POSTMORTEM"
    assert report["daily_24h"]["closed_trades"] == 31
    assert report["daily_24h"]["independent_mints"] == 30
    assert report["daily_24h"]["sample_status"] == "ELIGIBLE_FOR_MANUAL_REVIEW"
    assert report["daily_24h"]["independent_mint_R_samples"] == 30
    assert report["daily_24h"]["mean_pessimistic_R"] == 1.0
    assert report["daily_24h"]["mean_pessimistic_R_ci95"] is not None
    assert report["weekly_7d"]["closed_trades"] == 32
    assert report["weekly_7d"]["independent_mints"] == 31
    assert report["policy_changes_applied"] is False
    assert all(
        item["automatically_applied"] is False
        for item in report["policy_review"]
    )


def test_postmortem_does_not_make_policy_recommendations_from_small_samples():
    report = bi_postmortem.build_report(
        [trade(index) for index in range(5)],
        now=NOW,
        bootstrap_iterations=100,
    )
    assert report["daily_24h"]["sample_status"] == "INSUFFICIENT_SAMPLE"
    assert report["daily_24h"]["mean_pessimistic_R_ci95"] is None
    assert report["policy_changes_applied"] is False


def test_postmortem_excludes_open_and_future_closed_trades():
    open_trade = trade(1)
    open_trade.pop("closed_at")
    future_trade = trade(2)
    future_trade["closed_at"] = (NOW + timedelta(minutes=1)).isoformat()

    report = bi_postmortem.build_report(
        [open_trade, future_trade],
        now=NOW,
        bootstrap_iterations=100,
    )
    assert report["daily_24h"]["closed_trades"] == 0
    assert report["weekly_7d"]["closed_trades"] == 0


def test_postmortem_requires_unique_mints_not_just_repeated_trade_count():
    rows = []
    for index in range(20):
        first = trade(index)
        second = trade(index, closed_hours=3)
        second["trade_id"] = f"TRADE_{index}_SECOND"
        rows.extend([first, second])

    report = bi_postmortem.build_report(
        rows, now=NOW, bootstrap_iterations=100
    )
    daily = report["daily_24h"]

    assert daily["closed_trades"] == 40
    assert daily["independent_mints"] == 20
    assert daily["independent_mint_R_samples"] == 20
    assert daily["sample_status"] == "INSUFFICIENT_SAMPLE"
    assert daily["mean_pessimistic_R_ci95"] is None


def test_adaptive_strategy_pause_proposal_requires_negative_daily_and_weekly_ci():
    rows = []
    for index in range(30):
        item = trade(index)
        item["strategy"] = "CONSISTENTLY_NEGATIVE"
        item["pessimistic_realized_pnl_usd"] = -0.5
        item["realized_pnl_usd"] = -0.4
        rows.append(item)

    report = bi_postmortem.build_report(
        rows, now=NOW, bootstrap_iterations=100
    )
    proposal = next(
        item for item in report["adaptive_policy_proposals"]
        if item["strategy"] == "CONSISTENTLY_NEGATIVE"
    )

    assert proposal["proposal"] == "MANUAL_REVIEW_TEMPORARY_STRATEGY_PAUSE"
    assert proposal["evidence_status"] == "ROBUST_NEGATIVE_DAILY_AND_WEEKLY"
    assert proposal["requires_manual_approval"] is True
    assert proposal["automatically_applied"] is False
    assert report["adaptive_policy_changes_applied"] is False


