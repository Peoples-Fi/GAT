from agents import burst_trading, risk


MINT = "So11111111111111111111111111111111111111112"
LIMITS = {
    "capital_sol": 0.2,
    "max_capital_sol": 0.2,
    "max_trade_sol": 0.1,
    "max_loss_sol": 0.01,
    "max_exposure_pct": 20.0,
    "fee_rate": 0.003,
    "slippage_bps": 100.0,
    "max_quote_age_seconds": 30.0,
    "max_operations": 6,
}


def candidate():
    return {
        "mint": MINT,
        "execution_status": "SIMULATION_APPROVED",
        "simulation_approved": True,
        "live_execution": False,
        "order_submitted": False,
        "effective_risk_per_trade_pct": 1.0,
    }


def account(**overrides):
    result = {
        "sol_usd": 150.0,
        "equity_usd": 40.0,
        "cash_usd": 40.0,
        "current_exposure_usd": 0.0,
        "daily_loss_remaining_usd": 1.2,
        "max_trade_sol": 0.1,
        "daily_loss_locked": False,
        "open_positions": 0,
        "grok_max_open_positions": 3,
        "grok_max_total_exposure_pct": 20.0,
    }
    result.update(overrides)
    return result


def directive(action, target=None):
    value = {"action": action, "directive_id": "d-1"}
    if target is not None:
        value["target_sol"] = target
    return value


def quote():
    return {"token_price_sol": 0.0001}


def state():
    return burst_trading.create_state(MINT, LIMITS)


def test_risk_approves_buy_only_within_per_trade_risk_budget():
    result = risk.approve_burst_operation(
        candidate(), directive("BUY", 0.01), state(), quote(), account()
    )
    assert result["approved"] is True
    assert result["action"] == "BUY"
    assert result["max_amount_sol"] >= 0.01
    assert result["risk_source"] == "INDEPENDENT_RISK_BURST_GATE"


def test_risk_blocks_buy_above_per_trade_risk_budget():
    result = risk.approve_burst_operation(
        candidate(), directive("BUY", 0.05), state(), quote(), account()
    )
    assert result["approved"] is False
    assert "RISK budget" in result["reasons"][0]


def test_risk_blocks_buy_when_daily_loss_lock_is_active():
    result = risk.approve_burst_operation(
        candidate(), directive("BUY", 0.001), state(), quote(),
        account(daily_loss_locked=True),
    )
    assert result["approved"] is False


def test_risk_allows_sell_of_existing_inventory_during_loss_lock():
    position = state()
    position, _ = burst_trading.apply_grok_directive(
        position,
        {"action": "BUY", "directive_id": "seed", "mint": MINT, "target_sol": 0.02},
        {"token_price_sol": 0.0001, "observed_at": "2026-12-14T12:00:00+00:00"},
        {"approved": True, "action": "BUY", "mint": MINT,
         "directive_id": "seed", "max_amount_sol": 0.02},
        now="2026-12-14T12:00:00+00:00",
    )
    result = risk.approve_burst_operation(
        candidate(), directive("SELL", 0.000001), position, quote(),
        account(daily_loss_locked=True),
    )
    assert result["approved"] is True


def test_risk_allows_exit_even_if_candidate_is_no_longer_eligible():
    position = state()
    position, _ = burst_trading.apply_grok_directive(
        position,
        {"action": "BUY", "directive_id": "seed", "mint": MINT, "target_sol": 0.02},
        {"token_price_sol": 0.0001, "observed_at": "2026-12-14T12:00:00+00:00"},
        {"approved": True, "action": "BUY", "mint": MINT,
         "directive_id": "seed", "max_amount_sol": 0.02},
        now="2026-12-14T12:00:00+00:00",
    )
    no_longer_eligible = candidate()
    no_longer_eligible["execution_status"] = "BLOCKED"
    no_longer_eligible["simulation_approved"] = False
    result = risk.approve_burst_operation(
        no_longer_eligible, directive("SELL", 0.000001), position, quote(),
        account(daily_loss_locked=True),
    )
    assert result["approved"] is True


def test_risk_blocks_candidate_without_executor_approval():
    bad = candidate()
    bad["simulation_approved"] = False
    result = risk.approve_burst_operation(
        bad, directive("BUY", 0.001), state(), quote(), account()
    )
    assert result["approved"] is False


def test_risk_blocks_missing_portfolio_context():
    result = risk.approve_burst_operation(
        candidate(), directive("BUY", 0.001), state(), quote(),
        account(sol_usd=None),
    )
    assert result["approved"] is False
