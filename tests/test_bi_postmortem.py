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
    rows.append(dict(rows[0]))
    rows.append(trade(99, closed_hours=48))

    report = bi_postmortem.build_report(
        rows, now=NOW, bootstrap_iterations=100
    )

    assert report["mode"] == "READ_ONLY_CLOSED_PAPER_TRADE_POSTMORTEM"
    assert report["daily_24h"]["closed_trades"] == 30
    assert report["daily_24h"]["independent_mints"] == 30
    assert report["daily_24h"]["sample_status"] == "ELIGIBLE_FOR_MANUAL_REVIEW"
    assert report["daily_24h"]["mean_pessimistic_R"] == 1.0
    assert report["daily_24h"]["mean_pessimistic_R_ci95"] is not None
    assert report["weekly_7d"]["closed_trades"] == 31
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
