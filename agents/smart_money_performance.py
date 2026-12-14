"""Deterministic, read-only wallet performance accounting.

This module consumes normalized, independently sourced swap fills. It does not
fetch data, infer missing prices/fees, or authorize trading. Incomplete history
is never promoted to a profitable-wallet signal.
"""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import datetime, timezone

from solders.pubkey import Pubkey


SCHEMA_VERSION = 1
DEFAULT_MIN_CLOSED_TRADES = 30
DEFAULT_MIN_COVERAGE_DAYS = 7
CONSISTENCY_MIN_CLOSED_TRADES = 100
CONSISTENCY_MIN_COVERAGE_DAYS = 30
MAX_VALUATION_AGE_SECONDS = 120


class SmartMoneyDataError(ValueError):
    """Raised when the normalized performance input is structurally invalid."""


def _pubkey(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = Pubkey.from_string(value.strip())
    except (TypeError, ValueError):
        return None
    return value.strip() if str(parsed) == value.strip() else None


def _timestamp(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def _finite(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except (OverflowError, TypeError, ValueError):
        return False


def _validate_event(event):
    if not isinstance(event, dict):
        return None, "EVENT_NOT_OBJECT"
    wallet = _pubkey(event.get("wallet"))
    mint = _pubkey(event.get("mint"))
    if wallet is None or mint is None:
        return None, "INVALID_WALLET_OR_MINT"
    side = event.get("side")
    if not isinstance(side, str) or side not in {"BUY", "SELL"}:
        return None, "INVALID_SIDE"
    timestamp = _timestamp(event.get("timestamp"))
    if timestamp is None:
        return None, "INVALID_TIMESTAMP"
    signature = event.get("signature")
    if not isinstance(signature, str) or not signature.strip() or len(signature) > 128:
        return None, "INVALID_SIGNATURE"
    amount = event.get("token_amount")
    notional = event.get("notional_usd")
    fee = event.get("fee_usd")
    if not _finite(amount) or amount <= 0:
        return None, "INVALID_TOKEN_AMOUNT"
    if not _finite(notional) or notional <= 0:
        return None, "INVALID_USD_NOTIONAL"
    if not _finite(fee) or fee < 0:
        return None, "INVALID_FEE"
    valuation_at = _timestamp(event.get("valuation_observed_at"))
    valuation_source = event.get("valuation_source")
    fee_source = event.get("fee_source")
    if valuation_at is None or not isinstance(valuation_source, str) or not valuation_source.strip():
        return None, "MISSING_HISTORICAL_VALUATION_EVIDENCE"
    if abs((timestamp - valuation_at).total_seconds()) > MAX_VALUATION_AGE_SECONDS:
        return None, "STALE_HISTORICAL_VALUATION"
    if not isinstance(fee_source, str) or not fee_source.strip():
        return None, "MISSING_FEE_EVIDENCE"
    normalized = {
        "wallet": wallet,
        "mint": mint,
        "side": side,
        "timestamp": timestamp,
        "signature": signature.strip(),
        "token_amount": float(amount),
        "notional_usd": float(notional),
        "fee_usd": float(fee),
        "valuation_source": valuation_source.strip()[:100],
        "fee_source": fee_source.strip()[:100],
    }
    return normalized, None


def _coverage_for_wallet(wallet, coverage):
    item = coverage.get(wallet) if isinstance(coverage, dict) else None
    if not isinstance(item, dict) or item.get("status") != "COMPLETE":
        return None
    start = _timestamp(item.get("history_start"))
    end = _timestamp(item.get("history_end"))
    provider = item.get("provider")
    if start is None or end is None or end < start:
        return None
    if not isinstance(provider, str) or not provider.strip():
        return None
    return {
        "status": "COMPLETE",
        "history_start": start,
        "history_end": end,
        "provider": provider.strip()[:80],
    }


def _drawdown(closed_trades):
    equity = 0.0
    peak = 0.0
    maximum = 0.0
    for trade in closed_trades:
        equity += trade["realized_pnl_usd"]
        peak = max(peak, equity)
        maximum = max(maximum, peak - equity)
    return round(maximum, 8)


def _wallet_metrics(wallet, events, coverage, invalid_count, unmatched_count,
                    min_closed_trades, min_coverage_days):
    inventory = defaultdict(list)
    closed = []
    matched_cost_total = 0.0
    unmatched_sell_quantity = 0.0
    seen = {}

    for event in events:
        identity = (event["signature"], event["mint"], event["side"])
        previous = seen.get(identity)
        if previous is not None:
            if previous != event:
                invalid_count += 1
            continue
        seen[identity] = event

        mint_lots = inventory[event["mint"]]
        quantity = event["token_amount"]
        if event["side"] == "BUY":
            inventory[event["mint"]].append({
                "quantity": quantity,
                "cost_usd": event["notional_usd"] + event["fee_usd"],
                "timestamp": event["timestamp"],
            })
            continue

        remaining = quantity
        matched_quantity = 0.0
        matched_cost = 0.0
        weighted_hold_seconds = 0.0
        while remaining > 1e-12 and mint_lots:
            lot = mint_lots[0]
            take = min(remaining, lot["quantity"])
            fraction = take / lot["quantity"]
            allocated_cost = lot["cost_usd"] * fraction
            held = max(0.0, (event["timestamp"] - lot["timestamp"]).total_seconds())
            matched_cost += allocated_cost
            weighted_hold_seconds += held * take
            matched_quantity += take
            remaining -= take
            lot["quantity"] -= take
            lot["cost_usd"] -= allocated_cost
            if lot["quantity"] <= 1e-12:
                mint_lots.pop(0)

        if remaining > 1e-9:
            unmatched_sell_quantity += remaining
            unmatched_count += 1
        if matched_quantity <= 0:
            continue

        matched_fraction = matched_quantity / quantity
        proceeds = (
            event["notional_usd"] * matched_fraction
            - event["fee_usd"] * matched_fraction
        )
        pnl = proceeds - matched_cost
        matched_cost_total += matched_cost
        closed.append({
            "mint": event["mint"],
            "signature": event["signature"],
            "closed_at": event["timestamp"].isoformat(),
            "matched_quantity": round(matched_quantity, 12),
            "matched_cost_usd": round(matched_cost, 8),
            "net_proceeds_usd": round(proceeds, 8),
            "realized_pnl_usd": round(pnl, 8),
            "holding_seconds_weighted": round(
                weighted_hold_seconds / matched_quantity, 3
            ),
        })

    closed.sort(key=lambda item: (item["closed_at"], item["signature"]))
    profits = [max(0.0, item["realized_pnl_usd"]) for item in closed]
    losses = [abs(min(0.0, item["realized_pnl_usd"])) for item in closed]
    gross_profit = sum(profits)
    gross_loss = sum(losses)
    realized = sum(item["realized_pnl_usd"] for item in closed)
    count = len(closed)
    win_count = sum(item["realized_pnl_usd"] > 0 for item in closed)
    coverage_record = _coverage_for_wallet(wallet, coverage)
    event_times = [event["timestamp"] for event in events]
    coverage_contains_events = (
        coverage_record is not None
        and (
            not event_times
            or (
                min(event_times) >= coverage_record["history_start"]
                and max(event_times) <= coverage_record["history_end"]
            )
        )
    )
    if not coverage_contains_events:
        coverage_record = None
    coverage_days = (
        (coverage_record["history_end"] - coverage_record["history_start"]).total_seconds() / 86400
        if coverage_record else 0.0
    )
    observed_span_days = (
        (max(event_times) - min(event_times)).total_seconds() / 86400
        if len(event_times) > 1 else 0.0
    )
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else None
    drawdown = _drawdown(closed)
    drawdown_to_profit = drawdown / gross_profit if gross_profit > 0 else None

    if count < min_closed_trades or coverage_days < min_coverage_days:
        classification = "INSUFFICIENT_SAMPLE"
    elif coverage_record is None or invalid_count or unmatched_count:
        classification = "INCOMPLETE_DATA"
    elif realized <= 0 or (profit_factor is not None and profit_factor <= 1.0):
        classification = "NOT_PROFITABLE"
    elif (
        count >= CONSISTENCY_MIN_CLOSED_TRADES
        and coverage_days >= CONSISTENCY_MIN_COVERAGE_DAYS
        and profit_factor is not None
        and profit_factor >= 1.2
        and drawdown_to_profit is not None
        and drawdown_to_profit <= 0.35
    ):
        classification = "CONSISTENT_CANDIDATE"
    else:
        classification = "PROMISING_UNCONFIRMED"

    return {
        "wallet": wallet,
        "classification": classification,
        "eligible_for_smart_money": classification == "CONSISTENT_CANDIDATE",
        "metrics": {
            "closed_trade_fragments": count,
            "wins": win_count,
            "losses": count - win_count,
            "win_rate_pct": round(win_count / count * 100, 4) if count else None,
            "realized_pnl_usd": round(realized, 8),
            "matched_cost_basis_usd": round(matched_cost_total, 8),
            "realized_roi_pct": (
                round(realized / matched_cost_total * 100, 4)
                if matched_cost_total > 0 else None
            ),
            "gross_profit_usd": round(gross_profit, 8),
            "gross_loss_usd": round(gross_loss, 8),
            "profit_factor": round(profit_factor, 6) if profit_factor is not None else None,
            "expectancy_usd_per_close": round(realized / count, 8) if count else None,
            "max_realized_drawdown_usd": drawdown,
            "drawdown_to_gross_profit": (
                round(drawdown_to_profit, 6) if drawdown_to_profit is not None else None
            ),
            "mean_holding_seconds": round(
                sum(item["holding_seconds_weighted"] for item in closed) / count, 3
            ) if count else None,
            "unmatched_sell_quantity": round(unmatched_sell_quantity, 12),
            "unmatched_sell_events": unmatched_count,
            "invalid_events": invalid_count,
            "coverage_days": round(coverage_days, 3),
            "observed_event_span_days": round(observed_span_days, 3),
            "open_lots": sum(len(lots) for lots in inventory.values()),
        },
        "coverage": {
            "status": coverage_record["status"] if coverage_record else "UNKNOWN_OR_PARTIAL",
            "provider": coverage_record["provider"] if coverage_record else None,
            "history_start": coverage_record["history_start"].isoformat() if coverage_record else None,
            "history_end": coverage_record["history_end"].isoformat() if coverage_record else None,
        },
        "closed_trade_fragments": closed[-500:],
        "limitations": [
            "Metrics are computed only from normalized, fully priced swap fills supplied to this engine.",
            "The caller must establish complete wallet history and trustworthy historical USD valuation.",
            "Transfers, deposits, withdrawals, unpriced swaps and unobserved venue activity can make wallet PnL incomplete.",
            "A profitable sample is observational and does not predict future returns.",
            "This report is advisory only; it cannot approve FILTER, RISK or execution.",
        ],
    }


def build_wallet_performance_report(
    events,
    *,
    coverage=None,
    generated_at=None,
    min_closed_trades=DEFAULT_MIN_CLOSED_TRADES,
    min_coverage_days=DEFAULT_MIN_COVERAGE_DAYS,
):
    """Build per-wallet FIFO realized-performance metrics from normalized fills."""
    if not isinstance(events, list):
        raise SmartMoneyDataError("events debe ser una lista.")
    if (
        isinstance(min_closed_trades, bool)
        or not isinstance(min_closed_trades, int)
        or min_closed_trades < 1
    ):
        raise SmartMoneyDataError("min_closed_trades inválido.")
    if (
        not _finite(min_coverage_days)
        or min_coverage_days <= 0
    ):
        raise SmartMoneyDataError("min_coverage_days inválido.")
    generated = _timestamp(generated_at) if generated_at is not None else datetime.now(timezone.utc)
    if generated is None:
        raise SmartMoneyDataError("generated_at debe incluir zona horaria.")

    grouped = defaultdict(list)
    invalid_by_wallet = defaultdict(int)
    global_invalid = 0
    for raw in events:
        normalized, error = _validate_event(raw)
        if error:
            wallet = _pubkey(raw.get("wallet")) if isinstance(raw, dict) else None
            if wallet:
                invalid_by_wallet[wallet] += 1
            global_invalid += 1
            continue
        grouped[normalized["wallet"]].append(normalized)

    reports = []
    for wallet in sorted(set(grouped) | set(invalid_by_wallet)):
        wallet_events = grouped.get(wallet, [])
        wallet_events.sort(key=lambda item: (item["timestamp"], item["signature"], item["mint"]))
        report = _wallet_metrics(
            wallet,
            wallet_events,
            coverage or {},
            invalid_by_wallet[wallet],
            0,
            min_closed_trades,
            float(min_coverage_days),
        )
        reports.append(report)

    class_order = {
        "CONSISTENT_CANDIDATE": 0,
        "PROMISING_UNCONFIRMED": 1,
        "NOT_PROFITABLE": 2,
        "INCOMPLETE_DATA": 3,
        "INSUFFICIENT_SAMPLE": 4,
    }
    reports.sort(key=lambda item: (
        class_order[item["classification"]],
        -item["metrics"]["realized_pnl_usd"],
        -(item["metrics"]["profit_factor"] or 0.0),
        -(item["metrics"]["win_rate_pct"] or 0.0),
        item["wallet"],
    ))
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": generated.isoformat(),
        "mode": "READ_ONLY_HISTORICAL_ACCOUNTING",
        "ranking_is_prediction": False,
        "wallets_analyzed": len(reports),
        "invalid_events_global": global_invalid,
        "thresholds": {
            "minimum_closed_trade_fragments": min_closed_trades,
            "minimum_coverage_days": float(min_coverage_days),
            "consistent_candidate_minimum_closed_trade_fragments": CONSISTENCY_MIN_CLOSED_TRADES,
            "consistent_candidate_minimum_coverage_days": CONSISTENCY_MIN_COVERAGE_DAYS,
            "consistent_candidate_minimum_profit_factor": 1.2,
            "consistent_candidate_max_drawdown_to_gross_profit": 0.35,
            "valuation_max_age_seconds": MAX_VALUATION_AGE_SECONDS,
        },
        "wallets": reports,
        "limitations": [
            "No network requests or external account access are performed.",
            "No missing price, fee, transfer or transaction is estimated.",
            "Only wallets with complete coverage and a sufficient independent sample can become CONSISTENT_CANDIDATE.",
            "A consistent-candidate label is a historical screening result, not a guarantee or an instruction to copy trades.",
        ],
    }
