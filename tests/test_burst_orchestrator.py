from datetime import datetime, timezone

import pytest

from agents import burst_trading
from agents.burst_orchestrator import (
    BurstOrchestrationError,
    run_burst_cycle,
)


MINT = "So11111111111111111111111111111111111111112"
NOW = "2026-12-14T12:00:00+00:00"
LIMITS = {
    "capital_sol": 1.0,
    "max_capital_sol": 1.0,
    "max_trade_sol": 0.5,
    "max_loss_sol": 0.5,
    "max_exposure_pct": 90.0,
    "fee_rate": 0.003,
    "slippage_bps": 100.0,
    "max_quote_age_seconds": 60.0,
    "max_operations": 4,
}


class FakeGrok:
    def __init__(self, actions):
        self.actions = list(actions)
        self.contexts = []

    def decide_burst_operation(self, cycle_id, mint, context):
        self.contexts.append(context)
        action, target = self.actions.pop(0)
        return {
            "status": "COMPLETED",
            "response_id": f"decision-{len(self.contexts)}",
            "action": action,
            "target_sol": target,
            "rationale": "Test decision",
        }


def state(max_operations=4):
    return burst_trading.create_state(
        MINT,
        {**LIMITS, "max_operations": max_operations},
        now=NOW,
    )


def candidate():
    return {
        "mint": MINT,
        "symbol": "TEST",
        "execution_status": "SIMULATION_APPROVED",
        "simulation_approved": True,
        "live_execution": False,
        "order_submitted": False,
        "opportunity_score": 80,
        "market_data": {},
    }


def quote_provider(_state):
    return {
        "token_price_sol": 0.01,
        "observed_at": NOW,
    }


def account_provider(_state, _quote):
    return {"cash_sol": _state["cash_sol"], "daily_loss_locked": False}


def approve(_candidate, directive, _state, _quote, _account):
    return {
        "approved": True,
        "action": directive["action"],
        "mint": MINT,
        "directive_id": directive["directive_id"],
        "max_amount_sol": 1.0,
    }


def test_grok_is_consulted_again_after_each_fill_and_risk_approves_each():
    grok = FakeGrok([
        ("BUY", 0.2),
        ("SELL", 0.1),
        ("CLOSE", None),
    ])
    persisted = []
    approvals = []

    def risk_gate(*args):
        approvals.append(args[1]["action"])
        return approve(*args)

    result = run_burst_cycle(
        candidate(), state(), cycle_id="cycle-1", grok_director=grok,
        quote_provider=quote_provider,
        account_context_provider=account_provider,
        persist_state=lambda value: persisted.append(value),
        risk_approver=risk_gate,
        now_provider=lambda: NOW,
    )

    assert result["status"] == "CLOSED"
    assert [item["action"] for item in result["operations"]] == ["BUY", "SELL", "SELL"]
    assert len(grok.contexts) == 3
    assert approvals == ["BUY", "SELL", "CLOSE"]
    assert len(persisted) == 3
    assert result["risk_checks"] == 3
    assert result["state"]["token_quantity"] == pytest.approx(0.0)


def test_hold_stops_without_risk_or_state_mutation():
    grok = FakeGrok([("HOLD", None)])
    persisted = []
    result = run_burst_cycle(
        candidate(), state(), cycle_id="cycle-1", grok_director=grok,
        quote_provider=quote_provider,
        account_context_provider=account_provider,
        persist_state=lambda value: persisted.append(value),
        risk_approver=approve,
    )
    assert result["status"] == "HELD"
    assert result["risk_checks"] == 0
    assert persisted == []


def test_risk_denial_stops_before_fill_or_persistence():
    grok = FakeGrok([("BUY", 0.1)])
    persisted = []
    result = run_burst_cycle(
        candidate(), state(), cycle_id="cycle-1", grok_director=grok,
        quote_provider=quote_provider,
        account_context_provider=account_provider,
        persist_state=lambda value: persisted.append(value),
        risk_approver=lambda *_: {"approved": False, "reasons": ["blocked"]},
    )
    assert result["status"] == "BLOCKED_BY_RISK"
    assert result["state"]["operation_count"] == 0
    assert persisted == []


def test_final_operation_slot_is_reserved_for_close():
    grok = FakeGrok([("BUY", 0.1), ("SELL", 0.01)])
    result = run_burst_cycle(
        candidate(), state(max_operations=2), cycle_id="cycle-1",
        grok_director=grok, quote_provider=quote_provider,
        account_context_provider=account_provider,
        persist_state=lambda _value: None, risk_approver=approve,
        now_provider=lambda: NOW,
    )
    assert result["status"] == "BLOCKED_CLOSE_SLOT_RESERVED"
    assert result["state"]["operation_count"] == 1
    assert result["state"]["token_quantity"] > 0


def test_missing_grok_decision_fails_closed_without_persistence():
    class BrokenGrok:
        def decide_burst_operation(self, *_args):
            raise RuntimeError("transport unavailable")

    persisted = []
    with pytest.raises(RuntimeError, match="transport unavailable"):
        run_burst_cycle(
            candidate(), state(), cycle_id="cycle-1", grok_director=BrokenGrok(),
            quote_provider=quote_provider,
            account_context_provider=account_provider,
            persist_state=lambda value: persisted.append(value),
            risk_approver=approve,
            now_provider=lambda: NOW,
        )
    assert persisted == []


def test_invalid_callbacks_are_rejected():
    with pytest.raises(BurstOrchestrationError, match="quote_provider"):
        run_burst_cycle(
            candidate(), state(), cycle_id="cycle-1", grok_director=FakeGrok([]),
            quote_provider=None, account_context_provider=account_provider,
            persist_state=lambda _value: None,
        )
