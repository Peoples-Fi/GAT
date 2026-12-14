from datetime import datetime, timedelta, timezone

import pytest

from agents.smart_money_performance import (
    SmartMoneyDataError,
    build_wallet_performance_report,
)


WALLET = "11111111111111111111111111111111"
MINT = "So11111111111111111111111111111111111111112"
START = datetime(2026, 11, 1, 12, 0, tzinfo=timezone.utc)


def stamp(value):
    return value.isoformat().replace("+00:00", "Z")


def event(signature, side, timestamp, quantity, notional, fee=0.1):
    return {
        "wallet": WALLET,
        "mint": MINT,
        "side": side,
        "timestamp": stamp(timestamp),
        "signature": signature,
        "token_amount": quantity,
        "notional_usd": notional,
        "fee_usd": fee,
        "valuation_observed_at": stamp(timestamp),
        "valuation_source": "TEST_HISTORICAL_PRICE",
        "fee_source": "TEST_DECODED_NETWORK_AND_SWAP_FEES",
    }


def coverage(start=START, days=30, status="COMPLETE"):
    return {
        WALLET: {
            "status": status,
            "provider": "TEST_FIXTURE",
            "history_start": stamp(start),
            "history_end": stamp(start + timedelta(days=days)),
        }
    }


def report(events, **kwargs):
    return build_wallet_performance_report(
        events,
        coverage=kwargs.pop("coverage", coverage()),
        generated_at=stamp(START + timedelta(days=31)),
        **kwargs,
    )


def test_fifo_realized_pnl_includes_buy_and_sell_fees():
    events = [
        event("buy-1", "BUY", START, 10, 100, 1),
        event("sell-1", "SELL", START + timedelta(hours=1), 4, 60, 0.6),
        event("sell-2", "SELL", START + timedelta(hours=2), 6, 90, 0.9),
    ]

    wallet = report(events, min_closed_trades=2)["wallets"][0]
    metrics = wallet["metrics"]

    assert metrics["closed_trade_fragments"] == 2
    assert metrics["realized_pnl_usd"] == pytest.approx(47.5)
    assert metrics["matched_cost_basis_usd"] == pytest.approx(101.0)
    assert metrics["realized_roi_pct"] == pytest.approx(47.0297)
    assert metrics["win_rate_pct"] == 100.0
    assert metrics["open_lots"] == 0
    assert wallet["classification"] == "PROMISING_UNCONFIRMED"
    assert wallet["eligible_for_smart_money"] is False


def test_fifo_cost_basis_spans_multiple_buy_lots():
    events = [
        event("buy-1", "BUY", START, 2, 20, 0),
        event("buy-2", "BUY", START + timedelta(hours=1), 2, 40, 0),
        event("sell-1", "SELL", START + timedelta(hours=2), 3, 90, 0),
    ]

    wallet = report(events, min_closed_trades=1)["wallets"][0]
    close = wallet["closed_trade_fragments"][0]

    assert close["matched_cost_usd"] == pytest.approx(50.0)
    assert close["net_proceeds_usd"] == pytest.approx(90.0)
    assert close["realized_pnl_usd"] == pytest.approx(40.0)
    assert wallet["metrics"]["open_lots"] == 1


def test_unmatched_sell_marks_wallet_history_incomplete():
    events = [
        event("buy-1", "BUY", START, 2, 20, 0),
        event("sell-1", "SELL", START + timedelta(hours=1), 3, 45, 0),
    ]

    wallet = report(events, min_closed_trades=1)["wallets"][0]

    assert wallet["metrics"]["unmatched_sell_events"] == 1
    assert wallet["metrics"]["unmatched_sell_quantity"] == pytest.approx(1)
    assert wallet["classification"] == "INCOMPLETE_DATA"
    assert wallet["eligible_for_smart_money"] is False


def test_stale_historical_valuation_is_excluded_and_counted():
    buy = event("buy-1", "BUY", START, 1, 10, 0)
    buy["valuation_observed_at"] = stamp(START - timedelta(minutes=5))

    wallet = report([buy], min_closed_trades=1)["wallets"][0]

    assert wallet["metrics"]["invalid_events"] == 1
    assert wallet["metrics"]["closed_trade_fragments"] == 0
    assert wallet["classification"] == "INSUFFICIENT_SAMPLE"


def test_event_outside_declared_provider_coverage_invalidates_coverage():
    opened = START - timedelta(days=1)
    events = [
        event("buy-1", "BUY", opened, 1, 10, 0),
        event("sell-1", "SELL", opened + timedelta(hours=1), 1, 15, 0),
    ]

    wallet = report(
        events,
        min_closed_trades=1,
        coverage=coverage(start=START, days=30),
    )["wallets"][0]

    assert wallet["coverage"]["status"] == "UNKNOWN_OR_PARTIAL"
    assert wallet["classification"] == "INSUFFICIENT_SAMPLE"
    assert wallet["eligible_for_smart_money"] is False


def test_missing_fee_evidence_is_not_silently_assumed_zero():
    buy = event("buy-1", "BUY", START, 1, 10, 0)
    buy.pop("fee_source")

    wallet = report([buy], min_closed_trades=1)["wallets"][0]

    assert wallet["metrics"]["invalid_events"] == 1
    assert wallet["metrics"]["open_lots"] == 0


def test_duplicate_swap_signature_is_not_double_counted():
    buy = event("buy-1", "BUY", START, 1, 10, 0)
    sell = event("sell-1", "SELL", START + timedelta(hours=1), 1, 15, 0)

    wallet = report([buy, dict(buy), sell], min_closed_trades=1)["wallets"][0]

    assert wallet["metrics"]["closed_trade_fragments"] == 1
    assert wallet["metrics"]["realized_pnl_usd"] == pytest.approx(5)


def test_incomplete_provider_coverage_never_qualifies():
    events = [
        event("buy-1", "BUY", START, 1, 10, 0),
        event("sell-1", "SELL", START + timedelta(hours=1), 1, 20, 0),
    ]

    wallet = report(
        events,
        min_closed_trades=1,
        coverage=coverage(status="PARTIAL"),
    )["wallets"][0]

    assert wallet["classification"] == "INSUFFICIENT_SAMPLE"
    assert wallet["eligible_for_smart_money"] is False


def test_consistent_candidate_requires_100_closes_and_30_day_coverage():
    events = []
    for index in range(100):
        opened = START + timedelta(hours=index * 6)
        closed = opened + timedelta(minutes=5)
        events.append(event(f"buy-{index}", "BUY", opened, 1, 10, 0.1))
        sell_notional = 8.9 if index == 99 else 12.0
        events.append(event(
            f"sell-{index}", "SELL", closed, 1, sell_notional, 0.1
        ))

    wallet = report(events)["wallets"][0]

    assert wallet["metrics"]["closed_trade_fragments"] == 100
    assert wallet["metrics"]["coverage_days"] == 30
    assert wallet["classification"] == "CONSISTENT_CANDIDATE"
    assert wallet["eligible_for_smart_money"] is True


def test_invalid_report_arguments_fail_closed():
    with pytest.raises(SmartMoneyDataError):
        build_wallet_performance_report({}, generated_at=stamp(START))
    with pytest.raises(SmartMoneyDataError):
        build_wallet_performance_report([], min_closed_trades=0)
    with pytest.raises(SmartMoneyDataError):
        build_wallet_performance_report([], generated_at="2026-11-01T12:00:00")
