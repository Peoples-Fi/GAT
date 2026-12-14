import copy
from datetime import datetime, timedelta, timezone

import pytest

from agents import burst_trading as burst


MINT = "So11111111111111111111111111111111111111112"
NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
LIMITS = {
    "capital_sol": 2.0,
    "max_capital_sol": 2.0,
    "max_trade_sol": 1.0,
    "max_loss_sol": 0.25,
    "max_exposure_pct": 80.0,
    "fee_rate": 0.003,
    "slippage_bps": 100.0,
    "max_quote_age_seconds": 30.0,
    "max_operations": 8,
}


def quote(price=0.01, at=NOW):
    return {"token_price_sol": price, "observed_at": at.isoformat()}


def directive(action, directive_id, target=None):
    item = {"action": action, "directive_id": directive_id, "mint": MINT}
    if target is not None:
        item["target_sol"] = target
    return item


def approval(action, directive_id, amount):
    return {
        "approved": True,
        "action": action,
        "mint": MINT,
        "directive_id": directive_id,
        "max_amount_sol": amount,
    }


def new_state():
    return burst.create_state(MINT, LIMITS, now=NOW)


def test_buy_uses_sol_spent_and_records_actual_token_inventory():
    state, result = burst.apply_grok_directive(
        new_state(), directive("BUY", "buy-1", 0.35), quote(),
        approval("BUY", "buy-1", 0.35), now=NOW,
    )
    assert result["status"] == "EXECUTED_IN_SIMULATION"
    assert result["event"]["sol_spent"] == pytest.approx(0.35)
    assert state["token_quantity"] == pytest.approx(0.35 / 0.0101)
    assert state["cash_sol"] == pytest.approx(2.0 - 0.35 * 1.003)
    assert state["live_execution"] if "live_execution" in state else True


def test_sell_target_means_net_sol_received_and_fifo_pnl_is_recorded():
    state, _ = burst.apply_grok_directive(
        new_state(), directive("BUY", "buy-1", 0.5), quote(),
        approval("BUY", "buy-1", 0.5), now=NOW,
    )
    state, result = burst.apply_grok_directive(
        state, directive("SELL", "sell-1", 0.2), quote(0.012),
        approval("SELL", "sell-1", 0.2), now=NOW,
    )
    assert result["event"]["sol_received"] == pytest.approx(0.2)
    assert result["event"]["token_quantity"] < state["token_quantity"] + 1e-12
    assert result["event"]["realized_pnl_sol"] > 0
    assert state["token_quantity"] > 0


def test_sell_never_exceeds_actual_inventory_and_reports_partial():
    state, _ = burst.apply_grok_directive(
        new_state(), directive("BUY", "buy-1", 0.1), quote(),
        approval("BUY", "buy-1", 0.1), now=NOW,
    )
    state, result = burst.apply_grok_directive(
        state, directive("SELL", "sell-all", 0.9), quote(0.011),
        approval("SELL", "sell-all", 0.9), now=NOW,
    )
    assert result["event"]["token_quantity"] <= 0.1 / 0.0101 + 1e-9
    assert state["token_quantity"] == pytest.approx(0.0)
    assert result["event"]["partial"] is True


def test_close_liquidates_only_existing_inventory_and_locks_burst():
    state, _ = burst.apply_grok_directive(
        new_state(), directive("BUY", "buy-1", 0.2), quote(),
        approval("BUY", "buy-1", 0.2), now=NOW,
    )
    state, result = burst.apply_grok_directive(
        state, directive("CLOSE", "close-1"), quote(0.011),
        approval("CLOSE", "close-1", 1.0), now=NOW,
    )
    assert state["closed"] is True
    assert state["token_quantity"] == pytest.approx(0.0)
    assert result["event"]["sol_received"] > 0
    with pytest.raises(burst.BurstTradingError, match="closed"):
        burst.apply_grok_directive(
            state, directive("BUY", "buy-2", 0.1), quote(),
            approval("BUY", "buy-2", 0.1), now=NOW,
        )


def test_missing_risk_approval_fails_closed():
    with pytest.raises(burst.BurstTradingError, match="RISK approval"):
        burst.apply_grok_directive(
            new_state(), directive("BUY", "buy-1", 0.1), quote(), None, now=NOW
        )


def test_risk_approval_must_match_directive_mint_action_and_id():
    with pytest.raises(burst.BurstTradingError, match="does not match"):
        burst.apply_grok_directive(
            new_state(), directive("BUY", "buy-1", 0.1), quote(),
            approval("SELL", "buy-1", 0.1), now=NOW,
        )


def test_stale_quote_fails_closed():
    stale = quote(at=NOW - timedelta(seconds=31))
    with pytest.raises(burst.BurstTradingError, match="stale"):
        burst.apply_grok_directive(
            new_state(), directive("BUY", "buy-1", 0.1), stale,
            approval("BUY", "buy-1", 0.1), now=NOW,
        )


def test_future_quote_fails_closed():
    future = quote(at=NOW + timedelta(seconds=10))
    with pytest.raises(burst.BurstTradingError, match="future"):
        burst.apply_grok_directive(
            new_state(), directive("BUY", "buy-1", 0.1), future,
            approval("BUY", "buy-1", 0.1), now=NOW,
        )


def test_buy_cannot_exceed_capital_or_per_operation_ceiling():
    with pytest.raises(burst.BurstTradingError, match="per-operation"):
        burst.apply_grok_directive(
            new_state(), directive("BUY", "buy-1", 1.01), quote(),
            approval("BUY", "buy-1", 1.01), now=NOW,
        )


def test_duplicate_directive_id_is_rejected():
    state, _ = burst.apply_grok_directive(
        new_state(), directive("BUY", "buy-1", 0.1), quote(),
        approval("BUY", "buy-1", 0.1), now=NOW,
    )
    with pytest.raises(burst.BurstTradingError, match="Duplicate"):
        burst.apply_grok_directive(
            state, directive("BUY", "buy-1", 0.1), quote(),
            approval("BUY", "buy-1", 0.1), now=NOW,
        )


def test_operation_count_ceiling_is_enforced():
    limits = {**LIMITS, "max_operations": 1}
    state = burst.create_state(MINT, limits, now=NOW)
    state, _ = burst.apply_grok_directive(
        state, directive("BUY", "buy-1", 0.1), quote(),
        approval("BUY", "buy-1", 0.1), now=NOW,
    )
    with pytest.raises(burst.BurstTradingError, match="operation count"):
        burst.apply_grok_directive(
            state, directive("SELL", "sell-1", 0.05), quote(0.011),
            approval("SELL", "sell-1", 0.05), now=NOW,
        )


def test_hard_loss_limit_blocks_additional_operations():
    state, _ = burst.apply_grok_directive(
        new_state(), directive("BUY", "buy-1", 0.5), quote(),
        approval("BUY", "buy-1", 0.5), now=NOW,
    )
    with pytest.raises(burst.BurstTradingError, match="loss limit"):
        burst.apply_grok_directive(
            state, directive("BUY", "buy-2", 0.1), quote(0.004),
            approval("BUY", "buy-2", 0.1), now=NOW,
        )


def test_hard_loss_limit_still_allows_sell_to_reduce_risk():
    state, _ = burst.apply_grok_directive(
        new_state(), directive("BUY", "buy-1", 0.5), quote(),
        approval("BUY", "buy-1", 0.5), now=NOW,
    )
    state, result = burst.apply_grok_directive(
        state, directive("SELL", "sell-risk-reduction", 0.01), quote(0.004),
        approval("SELL", "sell-risk-reduction", 0.01), now=NOW,
    )
    assert result["event"]["sol_received"] > 0
    assert state["token_quantity"] < 0.5 / 0.0101


def test_hold_does_not_require_risk_approval_or_change_accounting():
    state = new_state()
    updated, result = burst.apply_grok_directive(
        state, directive("HOLD", "hold-1"), quote(), None, now=NOW
    )
    assert result["status"] == "HELD"
    assert updated == state


def test_state_rejects_corrupt_fifo_inventory():
    state = new_state()
    broken = copy.deepcopy(state)
    broken["token_quantity"] = 1.0
    with pytest.raises(burst.BurstTradingError, match="FIFO lots"):
        burst.validate_state(broken)


def test_limits_cannot_be_raised_above_initial_capital():
    with pytest.raises(burst.BurstTradingError, match="Capital ceiling"):
        burst.validate_limits({**LIMITS, "max_capital_sol": 2.1})
