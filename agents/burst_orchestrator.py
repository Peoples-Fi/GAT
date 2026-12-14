"""Sequential Grok -> RISK -> PAPER burst orchestration.

This module is dependency-injected and does not submit transactions. The caller
must provide portfolio-aware quote/account providers and an atomic persistence
callback before wiring it into the operational PAPER pipeline.
"""
from __future__ import annotations

from datetime import datetime, timezone

from agents import burst_trading
from agents.risk import approve_burst_operation


class BurstOrchestrationError(RuntimeError):
    """Raised when a burst cannot proceed safely."""


def run_burst_cycle(
    candidate,
    state,
    *,
    cycle_id,
    grok_director,
    quote_provider,
    account_context_provider,
    persist_state,
    risk_approver=approve_burst_operation,
    max_decisions=None,
    now_provider=None,
):
    """Run one Grok decision at a time, with independent RISK before each fill."""
    burst_trading.validate_state(state)
    if (
        not isinstance(candidate, dict)
        or candidate.get("mint") != state["mint"]
        or candidate.get("execution_status") != "SIMULATION_APPROVED"
        or candidate.get("simulation_approved") is not True
        or candidate.get("live_execution") is not False
        or candidate.get("order_submitted") is not False
    ):
        raise BurstOrchestrationError(
            "Candidate lacks matching current-cycle PAPER approval."
        )
    if not isinstance(cycle_id, str) or not cycle_id.strip():
        raise BurstOrchestrationError("A cycle ID is required.")
    if now_provider is None:
        now_provider = lambda: datetime.now(timezone.utc)
    if not callable(now_provider):
        raise BurstOrchestrationError("now_provider must be callable.")
    for name, callback in (
        ("quote_provider", quote_provider),
        ("account_context_provider", account_context_provider),
        ("persist_state", persist_state),
        ("risk_approver", risk_approver),
    ):
        if not callable(callback):
            raise BurstOrchestrationError(f"{name} must be callable.")
    if not callable(getattr(grok_director, "decide_burst_operation", None)):
        raise BurstOrchestrationError("Grok Director burst decision method is required.")

    hard_max = state["hard_limits"]["max_operations"]
    remaining = hard_max - state["operation_count"]
    if remaining <= 0:
        return {
            "status": "MAX_OPERATIONS_REACHED",
            "mint": state["mint"],
            "operations": [],
            "risk_checks": 0,
            "state": state,
            "live_execution": False,
            "orders_submitted": 0,
        }
    decisions_limit = remaining if max_decisions is None else max_decisions
    if (
        isinstance(decisions_limit, bool)
        or not isinstance(decisions_limit, int)
        or decisions_limit < 1
    ):
        raise BurstOrchestrationError("max_decisions must be a positive integer.")
    decisions_limit = min(decisions_limit, remaining)
    operations = []
    risk_checks = 0

    for _ in range(decisions_limit):
        if state["closed"]:
            break
        quote = quote_provider(state)
        if not isinstance(quote, dict):
            raise BurstOrchestrationError("Quote provider returned invalid data.")
        account_context = account_context_provider(state, quote)
        if not isinstance(account_context, dict):
            raise BurstOrchestrationError("Account context provider returned invalid data.")

        burst_context = {
            "candidate": {
                "mint": candidate.get("mint"),
                "symbol": candidate.get("symbol"),
                "execution_status": candidate.get("execution_status"),
                "simulation_approved": candidate.get("simulation_approved"),
                "opportunity_score": candidate.get("opportunity_score"),
                "market_data": candidate.get("market_data", {}),
            },
            "quote": quote,
            "account": account_context,
            "burst_state": {
                "cash_sol": state["cash_sol"],
                "token_quantity": state["token_quantity"],
                "sol_spent": state["sol_spent"],
                "sol_received": state["sol_received"],
                "fees_sol": state["fees_sol"],
                "realized_pnl_sol": state["realized_pnl_sol"],
                "operation_count": state["operation_count"],
                "operations_remaining": hard_max - state["operation_count"],
                "recent_events": state["events"][-5:],
                "closed": state["closed"],
            },
            "hard_limits": state["hard_limits"],
        }
        decision = grok_director.decide_burst_operation(
            cycle_id, state["mint"], burst_context
        )
        if not isinstance(decision, dict) or decision.get("status") != "COMPLETED":
            raise BurstOrchestrationError("Grok did not complete a burst decision.")
        action = decision.get("action")
        if action == "HOLD":
            return {
                "status": "HELD",
                "mint": state["mint"],
                "operations": operations,
                "risk_checks": risk_checks,
                "state": state,
                "reason": decision.get("rationale"),
                "live_execution": False,
                "orders_submitted": 0,
            }

        directive = {
            "action": action,
            "directive_id": decision.get("response_id"),
            "mint": state["mint"],
        }
        if action in {"BUY", "SELL"}:
            directive["target_sol"] = decision.get("target_sol")

        operations_remaining = hard_max - state["operation_count"]
        if operations_remaining <= 1 and action in {"BUY", "SELL"}:
            return {
                "status": "BLOCKED_CLOSE_SLOT_RESERVED",
                "mint": state["mint"],
                "operations": operations,
                "risk_checks": risk_checks,
                "state": state,
                "reason": "Final operation is reserved for CLOSE; Grok must not open or partially exit.",
                "live_execution": False,
                "orders_submitted": 0,
            }

        approval = risk_approver(
            candidate, directive, state, quote, account_context
        )
        risk_checks += 1
        if not isinstance(approval, dict) or approval.get("approved") is not True:
            return {
                "status": "BLOCKED_BY_RISK",
                "mint": state["mint"],
                "operations": operations,
                "risk_checks": risk_checks,
                "state": state,
                "risk_reasons": (
                    approval.get("reasons", [])
                    if isinstance(approval, dict) else ["Invalid RISK response"]
                ),
                "live_execution": False,
                "orders_submitted": 0,
            }

        updated, result = burst_trading.apply_grok_directive(
            state, directive, quote, approval, now=now_provider()
        )
        persist_state(updated)
        state = updated
        operations.append(result)

        if state["closed"]:
            break

    status = (
        "CLOSED" if state["closed"]
        else "MAX_DECISIONS_REACHED"
        if len(operations) >= decisions_limit
        else "STOPPED"
    )
    return {
        "status": status,
        "mint": state["mint"],
        "operations": operations,
        "risk_checks": risk_checks,
        "state": state,
        "live_execution": False,
        "orders_submitted": 0,
    }
