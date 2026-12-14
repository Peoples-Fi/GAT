"""Deterministic, read-only-to-network burst trading accounting engine.

The engine accepts Grok directives and independent RISK approvals, but never
submits transactions. BUY sizes are SOL spent; SELL sizes are net SOL proceeds.
Quotes must provide token_price_sol and a timezone-aware observed_at timestamp.
"""
from __future__ import annotations

import copy
import math
from datetime import datetime, timezone


SCHEMA_VERSION = 1
_EPSILON = 1e-12
_ACTIONS = {"BUY", "SELL", "HOLD", "CLOSE"}


class BurstTradingError(ValueError):
    """Raised when a burst directive or account state is invalid."""


def _number(value, field):
    if isinstance(value, bool):
        raise BurstTradingError(f"{field} must be a finite number.")
    try:
        result = float(value)
    except (TypeError, ValueError):
        raise BurstTradingError(f"{field} must be a finite number.") from None
    if not math.isfinite(result):
        raise BurstTradingError(f"{field} must be a finite number.")
    return result


def _timestamp(value):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def _now(value=None):
    if value is None:
        return datetime.now(timezone.utc)
    parsed = _timestamp(value)
    if parsed is None:
        raise BurstTradingError("now must be timezone-aware.")
    return parsed


def validate_limits(limits):
    """Validate immutable engine ceilings; Grok cannot supply or raise them."""
    if not isinstance(limits, dict):
        raise BurstTradingError("Hard limits are required.")
    capital = _number(limits.get("capital_sol"), "capital_sol")
    max_capital = _number(
        limits.get("max_capital_sol", capital), "max_capital_sol"
    )
    max_trade = _number(limits.get("max_trade_sol"), "max_trade_sol")
    max_loss = _number(limits.get("max_loss_sol"), "max_loss_sol")
    exposure_pct = _number(
        limits.get("max_exposure_pct"), "max_exposure_pct"
    )
    fee_rate = _number(limits.get("fee_rate"), "fee_rate")
    slippage_bps = _number(
        limits.get("slippage_bps"), "slippage_bps"
    )
    quote_age = _number(
        limits.get("max_quote_age_seconds"), "max_quote_age_seconds"
    )
    operations = limits.get("max_operations")

    if capital <= 0 or max_capital <= 0 or max_capital > capital:
        raise BurstTradingError("Capital ceiling is invalid.")
    if max_trade <= 0 or max_trade > max_capital:
        raise BurstTradingError("Per-operation SOL ceiling is invalid.")
    if max_loss <= 0 or max_loss > capital:
        raise BurstTradingError("Loss ceiling is invalid.")
    if not 0 < exposure_pct <= 100:
        raise BurstTradingError("Exposure ceiling must be in (0, 100].")
    if not 0 <= fee_rate < 0.05:
        raise BurstTradingError("Fee rate is outside the supported range.")
    if not 0 <= slippage_bps <= 5000:
        raise BurstTradingError("Slippage ceiling is outside the supported range.")
    if quote_age <= 0:
        raise BurstTradingError("Quote age limit must be positive.")
    if (
        isinstance(operations, bool)
        or not isinstance(operations, int)
        or not 1 <= operations <= 100
    ):
        raise BurstTradingError("max_operations must be an integer in [1, 100].")

    return {
        "capital_sol": capital,
        "max_capital_sol": max_capital,
        "max_trade_sol": max_trade,
        "max_loss_sol": max_loss,
        "max_exposure_pct": exposure_pct,
        "fee_rate": fee_rate,
        "slippage_bps": slippage_bps,
        "max_quote_age_seconds": quote_age,
        "max_operations": operations,
    }


def create_state(mint, limits, *, now=None):
    """Create an isolated burst ledger without touching persistent PAPER data."""
    if not isinstance(mint, str) or not mint.strip():
        raise BurstTradingError("A token mint is required.")
    hard = validate_limits(limits)
    timestamp = _now(now).isoformat()
    return {
        "schema_version": SCHEMA_VERSION,
        "mint": mint,
        "hard_limits": hard,
        "initial_capital_sol": hard["capital_sol"],
        "cash_sol": hard["capital_sol"],
        "token_quantity": 0.0,
        "lots": [],
        "sol_spent": 0.0,
        "sol_received": 0.0,
        "fees_sol": 0.0,
        "realized_pnl_sol": 0.0,
        "operation_count": 0,
        "operation_ids": [],
        "events": [],
        "closed": False,
        "created_at": timestamp,
        "updated_at": timestamp,
    }


def validate_state(state):
    if not isinstance(state, dict) or state.get("schema_version") != SCHEMA_VERSION:
        raise BurstTradingError("Unsupported burst state.")
    if not isinstance(state.get("mint"), str) or not state["mint"]:
        raise BurstTradingError("Burst state mint is invalid.")
    hard = validate_limits(state.get("hard_limits"))
    if state.get("hard_limits") != hard:
        raise BurstTradingError("Burst hard limits changed after initialization.")
    for field in (
        "initial_capital_sol", "cash_sol", "token_quantity", "sol_spent",
        "sol_received", "fees_sol",
    ):
        if _number(state.get(field), field) < -_EPSILON:
            raise BurstTradingError(f"{field} cannot be negative.")
    _number(state.get("realized_pnl_sol"), "realized_pnl_sol")
    if abs(state["initial_capital_sol"] - hard["capital_sol"]) > _EPSILON:
        raise BurstTradingError("Initial capital does not match hard limits.")
    if not isinstance(state.get("lots"), list):
        raise BurstTradingError("FIFO lots must be a list.")
    lot_quantity = 0.0
    for lot in state["lots"]:
        if not isinstance(lot, dict):
            raise BurstTradingError("Invalid FIFO lot.")
        quantity = _number(lot.get("quantity"), "lot.quantity")
        cost = _number(lot.get("cost_sol"), "lot.cost_sol")
        if quantity <= 0 or cost < 0:
            raise BurstTradingError("FIFO lot values are invalid.")
        lot_quantity += quantity
    if abs(lot_quantity - state["token_quantity"]) > max(_EPSILON, lot_quantity * 1e-9):
        raise BurstTradingError("FIFO lots do not reconcile with token inventory.")
    if not isinstance(state.get("operation_ids"), list) or not isinstance(state.get("events"), list):
        raise BurstTradingError("Burst history is invalid.")
    count = state.get("operation_count")
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        raise BurstTradingError("operation_count is invalid.")
    if count != len(state["operation_ids"]) or count != len(state["events"]):
        raise BurstTradingError("Burst operation history does not reconcile.")
    if count > hard["max_operations"]:
        raise BurstTradingError("Burst operation count exceeds its hard ceiling.")
    if len(set(state["operation_ids"])) != len(state["operation_ids"]):
        raise BurstTradingError("Duplicate operation IDs in burst state.")
    if not isinstance(state.get("closed"), bool):
        raise BurstTradingError("closed flag is invalid.")
    return state


def _fresh_quote(quote, now, max_age):
    if not isinstance(quote, dict):
        raise BurstTradingError("A fresh market quote is required.")
    price = _number(quote.get("token_price_sol"), "token_price_sol")
    observed = _timestamp(quote.get("observed_at"))
    if price <= 0 or observed is None:
        raise BurstTradingError("Quote price or timestamp is invalid.")
    age = (now - observed).total_seconds()
    if age < -5 or age > max_age:
        raise BurstTradingError("Quote is stale or from the future.")
    return price


def _risk_approval(approval, *, action, mint, directive_id, amount):
    if not isinstance(approval, dict) or approval.get("approved") is not True:
        raise BurstTradingError("Independent RISK approval is required.")
    if (
        approval.get("action") != action
        or approval.get("mint") != mint
        or approval.get("directive_id") != directive_id
    ):
        raise BurstTradingError("RISK approval does not match the Grok directive.")
    approved_amount = _number(
        approval.get("max_amount_sol"), "risk.max_amount_sol"
    )
    if approved_amount <= 0 or amount > approved_amount + _EPSILON:
        raise BurstTradingError("Directive exceeds the amount approved by RISK.")


def _equity(state, token_price_sol):
    hard = state["hard_limits"]
    conservative_exit_price = (
        token_price_sol
        * (1.0 - hard["slippage_bps"] / 10000.0)
        * (1.0 - hard["fee_rate"])
    )
    return state["cash_sol"] + (
        state["token_quantity"] * conservative_exit_price
    )


def _loss_guard(state, token_price_sol):
    equity = _equity(state, token_price_sol)
    loss = max(0.0, state["initial_capital_sol"] - equity)
    if loss >= state["hard_limits"]["max_loss_sol"] - _EPSILON:
        raise BurstTradingError("Hard burst loss limit reached.")
    return equity


def _consume_fifo(state, quantity):
    remaining = quantity
    cost = 0.0
    while remaining > _EPSILON and state["lots"]:
        lot = state["lots"][0]
        lot_quantity = lot["quantity"]
        consumed = min(remaining, lot_quantity)
        lot_cost = lot["cost_sol"] * (consumed / lot_quantity)
        cost += lot_cost
        lot["quantity"] -= consumed
        lot["cost_sol"] -= lot_cost
        remaining -= consumed
        if lot["quantity"] <= _EPSILON:
            state["lots"].pop(0)
    if remaining > max(_EPSILON, quantity * 1e-9):
        raise BurstTradingError("Sell quantity exceeds verified FIFO inventory.")
    state["token_quantity"] = max(0.0, state["token_quantity"] - quantity)
    return cost


def apply_grok_directive(state, directive, quote, risk_approval, *, now=None):
    """Apply one Grok action after a matching independent RISK authorization.

    BUY target_sol means SOL to spend before fees. SELL target_sol means net SOL
    proceeds desired; actual sale is capped at the token inventory held.
    CLOSE liquidates only the tokens actually held. HOLD performs no trade.
    """
    validate_state(state)
    updated = copy.deepcopy(state)
    timestamp = _now(now)
    if not isinstance(directive, dict):
        raise BurstTradingError("A structured Grok directive is required.")

    action = directive.get("action")
    directive_id = directive.get("directive_id")
    mint = directive.get("mint")
    if action not in _ACTIONS:
        raise BurstTradingError("Unsupported Grok burst action.")
    if not isinstance(directive_id, str) or not directive_id.strip():
        raise BurstTradingError("A unique Grok directive_id is required.")
    if mint != updated["mint"]:
        raise BurstTradingError("Grok directive mint does not match this burst.")
    if updated["closed"]:
        raise BurstTradingError("Burst is closed; no further operations are allowed.")

    if action == "HOLD":
        return updated, {
            "status": "HELD", "action": action, "directive_id": directive_id,
            "reason": "GROK_HOLD", "live_execution": False,
        }

    if directive_id in updated["operation_ids"]:
        raise BurstTradingError("Duplicate Grok directive_id.")

    hard = updated["hard_limits"]
    if updated["operation_count"] >= hard["max_operations"]:
        raise BurstTradingError("Maximum burst operation count reached.")
    price = _fresh_quote(quote, timestamp, hard["max_quote_age_seconds"])
    current_equity = _equity(updated, price)
    current_loss = max(0.0, updated["initial_capital_sol"] - current_equity)
    if action == "BUY" and current_loss >= hard["max_loss_sol"] - _EPSILON:
        raise BurstTradingError("Hard burst loss limit reached.")

    fee_rate = hard["fee_rate"]
    slippage = hard["slippage_bps"] / 10000.0
    if action == "BUY":
        target = _number(directive.get("target_sol"), "target_sol")
        if target <= 0 or target > hard["max_trade_sol"] + _EPSILON:
            raise BurstTradingError("BUY target exceeds the per-operation SOL ceiling.")
        _risk_approval(
            risk_approval, action="BUY", mint=mint,
            directive_id=directive_id, amount=target,
        )
        if target * (1.0 + fee_rate) > updated["cash_sol"] + _EPSILON:
            raise BurstTradingError("Insufficient SOL cash for BUY and fees.")
        current_exposure = updated["token_quantity"] * price
        exposure_ceiling = (
            updated["initial_capital_sol"] * hard["max_exposure_pct"] / 100.0
        )
        token_value = target / (1.0 + slippage)
        if current_exposure + token_value > exposure_ceiling + _EPSILON:
            raise BurstTradingError("BUY exceeds the hard token exposure ceiling.")
        fill_price = price * (1.0 + slippage)
        quantity = target / fill_price
        fee = target * fee_rate
        cost = target + fee
        updated["cash_sol"] -= cost
        updated["token_quantity"] += quantity
        updated["lots"].append({"quantity": quantity, "cost_sol": cost})
        updated["sol_spent"] += target
        updated["fees_sol"] += fee
        event = {
            "action": "BUY", "target_sol": target, "sol_spent": target,
            "token_quantity": quantity, "reference_price_sol": price,
            "fill_price_sol": fill_price, "fee_sol": fee,
            "directive_id": directive_id,
        }
    else:
        if updated["token_quantity"] <= _EPSILON:
            raise BurstTradingError("No token inventory is available to SELL.")
        fill_price = price * (1.0 - slippage)
        if action == "CLOSE":
            target = updated["token_quantity"] * fill_price * (1.0 - fee_rate)
        else:
            target = _number(directive.get("target_sol"), "target_sol")
            if target <= 0 or target > hard["max_trade_sol"] + _EPSILON:
                raise BurstTradingError("SELL target exceeds the per-operation SOL ceiling.")
        _risk_approval(
            risk_approval, action=action, mint=mint,
            directive_id=directive_id, amount=target,
        )
        desired_quantity = target / (fill_price * (1.0 - fee_rate))
        quantity = min(updated["token_quantity"], desired_quantity)
        gross = quantity * fill_price
        fee = gross * fee_rate
        proceeds = gross - fee
        cost_basis = _consume_fifo(updated, quantity)
        realized = proceeds - cost_basis
        updated["cash_sol"] += proceeds
        updated["sol_received"] += proceeds
        updated["fees_sol"] += fee
        updated["realized_pnl_sol"] += realized
        event = {
            "action": "SELL", "target_sol": target,
            "sol_received": proceeds, "token_quantity": quantity,
            "reference_price_sol": price, "fill_price_sol": fill_price,
            "fee_sol": fee, "cost_basis_sol": cost_basis,
            "realized_pnl_sol": realized, "directive_id": directive_id,
            "partial": proceeds + _EPSILON < target,
        }
        if action == "CLOSE":
            updated["closed"] = True

    updated["operation_count"] += 1
    updated["operation_ids"].append(directive_id)
    event["operation_number"] = updated["operation_count"]
    event["timestamp"] = timestamp.isoformat()
    event["cash_after_sol"] = updated["cash_sol"]
    event["inventory_after_tokens"] = updated["token_quantity"]
    event["equity_after_sol"] = _equity(updated, price)
    updated["events"].append(event)
    updated["updated_at"] = timestamp.isoformat()
    validate_state(updated)
    return updated, {
        "status": "EXECUTED_IN_SIMULATION",
        "action": event["action"],
        "directive_id": directive_id,
        "operation_number": updated["operation_count"],
        "event": event,
        "realized_pnl_sol": updated["realized_pnl_sol"],
        "cash_sol": updated["cash_sol"],
        "token_quantity": updated["token_quantity"],
        "live_execution": False,
        "order_submitted": False,
    }
