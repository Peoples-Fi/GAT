"""Read-only daily/weekly postmortem of closed PAPER trades.

This module produces evidence and manual-review proposals only. It never
changes adaptive policy, RISK limits, Grok activation, or execution settings.
"""
import hashlib
import json
import math
import os
import random
import statistics
import tempfile
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from config import settings

STATE_FILE = Path(settings.PAPER_STATE_FILE)
OUTPUT_FILE = Path(settings.BI_GROK_POSTMORTEM_FILE)


def _timestamp(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def _finite(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _percentile(values, probability):
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * probability
    lower = int(math.floor(position))
    upper = int(math.ceil(position))
    if lower == upper:
        return ordered[lower]
    fraction = position - lower
    return ordered[lower] * (1.0 - fraction) + ordered[upper] * fraction


def _bootstrap_mean_ci(values, *, iterations, seed_material):
    if not values or len(values) < settings.BI_GROK_MIN_INDEPENDENT_MINTS:
        return None
    seed = int.from_bytes(
        hashlib.sha256(seed_material.encode("utf-8")).digest()[:8],
        "big",
    )
    generator = random.Random(seed)
    count = len(values)
    means = []
    for _ in range(iterations):
        sample = [values[generator.randrange(count)] for _ in range(count)]
        means.append(statistics.fmean(sample))
    return {
        "confidence": 0.95,
        "lower": _percentile(means, 0.025),
        "upper": _percentile(means, 0.975),
        "iterations": iterations,
        "method": "DETERMINISTIC_NONPARAMETRIC_BOOTSTRAP",
    }


def _deduplicate_trades(trades):
    rows = {}
    for item in trades if isinstance(trades, list) else []:
        if not isinstance(item, dict):
            continue
        mint = item.get("mint")
        closed_at = _timestamp(item.get("closed_at"))
        trade_id = item.get("trade_id")
        if (
            not isinstance(mint, str) or not mint.strip()
            or closed_at is None
        ):
            continue
        identity = (
            trade_id.strip()
            if isinstance(trade_id, str) and trade_id.strip()
            else f"{mint}|{item.get('opened_at')}|{item.get('closed_at')}"
        )
        rows.setdefault(identity, {**item, "_closed_at": closed_at})
    return sorted(
        rows.values(),
        key=lambda item: (item["_closed_at"], item["mint"]),
    )


def _aggregate_mint_r(rows):
    """Collapse repeated trades into one independent risk-multiple observation per mint."""
    grouped = defaultdict(lambda: {"pnl_usd": 0.0, "risk_usd": 0.0, "trades": 0})
    for trade in rows:
        mint = trade.get("mint")
        pnl = _finite(trade.get("pessimistic_realized_pnl_usd"))
        risk = _finite(trade.get("estimated_stop_loss_usd"))
        if (
            not isinstance(mint, str) or not mint.strip()
            or pnl is None
            or risk is None or risk <= 0
        ):
            continue
        grouped[mint]["pnl_usd"] += pnl
        grouped[mint]["risk_usd"] += risk
        grouped[mint]["trades"] += 1
    return {
        mint: values["pnl_usd"] / values["risk_usd"]
        for mint, values in grouped.items()
        if values["risk_usd"] > 0
    }


def _trade_metrics(rows, *, window_hours, now, bootstrap_iterations):
    start = now - timedelta(hours=window_hours)
    selected = [
        item for item in rows
        if start < item["_closed_at"] <= now
    ]
    pnl_rows = []
    nominal_returns = []
    pessimistic_returns = []
    by_strategy = defaultdict(list)
    by_grok_decision = defaultdict(list)

    for trade in selected:
        nominal_pnl = _finite(trade.get("realized_pnl_usd"))
        pessimistic_pnl = _finite(trade.get("pessimistic_realized_pnl_usd"))
        if nominal_pnl is not None or pessimistic_pnl is not None:
            pnl_rows.append(trade)
        return_pct = _finite(trade.get("return_pct"))
        if return_pct is not None:
            nominal_returns.append(return_pct)
        if pessimistic_pnl is not None:
            notional = _finite(trade.get("notional_usd"))
            if notional and notional > 0:
                pessimistic_returns.append(pessimistic_pnl / notional * 100.0)
        strategy = trade.get("strategy")
        strategy = strategy if isinstance(strategy, str) and strategy else "UNKNOWN"
        grok_decision = trade.get("grok_decision")
        grok_decision = (
            grok_decision
            if grok_decision in {"APPROVE", "WATCH", "REJECT"}
            else "UNKNOWN"
        )
        by_strategy[strategy].append(trade)
        by_grok_decision[grok_decision].append(trade)

    nominal_values = [
        _finite(row.get("realized_pnl_usd")) for row in pnl_rows
    ]
    nominal_values = [value for value in nominal_values if value is not None]
    pessimistic_values = [
        _finite(row.get("pessimistic_realized_pnl_usd")) for row in pnl_rows
    ]
    pessimistic_values = [
        value for value in pessimistic_values if value is not None
    ]
    wins = sum(value > 0 for value in pessimistic_values)
    losses = sum(value < 0 for value in pessimistic_values)
    gross_wins = sum(value for value in pessimistic_values if value > 0)
    gross_losses = abs(sum(value for value in pessimistic_values if value < 0))
    unique_mints = len({
        row["mint"] for row in pnl_rows
        if isinstance(row.get("mint"), str)
    })
    complete_n = len(pessimistic_values)
    r_by_mint = _aggregate_mint_r(pnl_rows)
    r_values = [r_by_mint[mint] for mint in sorted(r_by_mint)]
    ci = _bootstrap_mean_ci(
        r_values,
        iterations=bootstrap_iterations,
        seed_material=f"postmortem|{window_hours}|{now.isoformat()}",
    )
    sample_ok = (
        len(pnl_rows) >= settings.BI_GROK_MIN_INDEPENDENT_MINTS
        and unique_mints >= settings.BI_GROK_MIN_INDEPENDENT_MINTS
        and len(r_values) >= settings.BI_GROK_MIN_INDEPENDENT_MINTS
    )

    def group_summary(groups, group_type):
        result = {}
        for name, group in sorted(groups.items()):
            values = [
                _finite(item.get("pessimistic_realized_pnl_usd"))
                for item in group
            ]
            values = [value for value in values if value is not None]
            group_r_by_mint = _aggregate_mint_r(group)
            group_r = [
                group_r_by_mint[mint]
                for mint in sorted(group_r_by_mint)
            ]
            group_ci = _bootstrap_mean_ci(
                group_r,
                iterations=bootstrap_iterations,
                seed_material=(
                    f"postmortem|{window_hours}|{group_type}|{name}|"
                    f"{now.isoformat()}"
                ),
            )
            group_unique_mints = len({
                item.get("mint") for item in group
                if isinstance(item.get("mint"), str)
            })
            group_sample_ok = (
                len(group) >= settings.BI_GROK_MIN_INDEPENDENT_MINTS
                and group_unique_mints >= settings.BI_GROK_MIN_INDEPENDENT_MINTS
                and len(group_r) >= settings.BI_GROK_MIN_INDEPENDENT_MINTS
            )
            recommendation = "NO_POLICY_CHANGE"
            if (
                group_type == "strategy"
                and group_sample_ok
                and group_ci is not None
                and group_ci["upper"] < 0
            ):
                recommendation = "MANUAL_REVIEW_TEMPORARY_STRATEGY_PAUSE"
            result[name] = {
                "closed_trades": len(group),
                "unique_mints": group_unique_mints,
                "pessimistic_realized_pnl_usd": sum(values),
                "wins": sum(value > 0 for value in values),
                "losses": sum(value < 0 for value in values),
                "independent_mint_R_samples": len(group_r),
                "mean_pessimistic_R_per_mint": (
                    statistics.fmean(group_r) if group_r else None
                ),
                "mean_pessimistic_R_ci95": group_ci,
                "sample_status": (
                    "ELIGIBLE_FOR_MANUAL_REVIEW"
                    if group_sample_ok else "INSUFFICIENT_SAMPLE"
                ),
                "adaptive_policy_recommendation": recommendation,
                "automatically_applied": False,
            }
        return result

    return {
        "window_hours": window_hours,
        "window_start": start.isoformat(),
        "window_end": now.isoformat(),
        "closed_trades": len(pnl_rows),
        "independent_mints": unique_mints,
        "trades_with_pessimistic_pnl": complete_n,
        "wins": wins,
        "losses": losses,
        "win_rate": wins / complete_n if complete_n else None,
        "nominal_realized_pnl_usd": sum(nominal_values),
        "pessimistic_realized_pnl_usd": sum(pessimistic_values),
        "gross_pessimistic_wins_usd": gross_wins,
        "gross_pessimistic_losses_usd": gross_losses,
        "profit_factor": (
            gross_wins / gross_losses if gross_losses > 0
            else None
        ),
        "mean_nominal_return_pct": (
            statistics.fmean(nominal_returns) if nominal_returns else None
        ),
        "median_nominal_return_pct": (
            statistics.median(nominal_returns) if nominal_returns else None
        ),
        "mean_pessimistic_return_pct": (
            statistics.fmean(pessimistic_returns) if pessimistic_returns else None
        ),
        "independent_mint_R_samples": len(r_values),
        "mean_pessimistic_R": statistics.fmean(r_values) if r_values else None,
        "median_pessimistic_R": statistics.median(r_values) if r_values else None,
        "mean_pessimistic_R_ci95": ci,
        "sample_status": (
            "ELIGIBLE_FOR_MANUAL_REVIEW" if sample_ok
            else "INSUFFICIENT_SAMPLE"
        ),
        "by_strategy": group_summary(by_strategy, "strategy"),
        "by_grok_decision": group_summary(by_grok_decision, "grok_decision"),
    }


def build_report(trades, *, now=None, bootstrap_iterations=None):
    current = now or datetime.now(timezone.utc)
    if not isinstance(current, datetime) or current.tzinfo is None:
        raise ValueError("now debe tener una zona horaria.")
    current = current.astimezone(timezone.utc)
    iterations = (
        settings.BI_GROK_BOOTSTRAP_ITERATIONS
        if bootstrap_iterations is None else bootstrap_iterations
    )
    if (
        isinstance(iterations, bool)
        or not isinstance(iterations, int)
        or not 100 <= iterations <= 10000
    ):
        raise ValueError("bootstrap_iterations debe estar entre 100 y 10000.")
    rows = _deduplicate_trades(trades)
    daily = _trade_metrics(
        rows, window_hours=24, now=current, bootstrap_iterations=iterations
    )
    weekly = _trade_metrics(
        rows, window_hours=168, now=current, bootstrap_iterations=iterations
    )
    recommendations = []
    for name, metrics in (("DAILY", daily), ("WEEKLY", weekly)):
        ci = metrics.get("mean_pessimistic_R_ci95")
        if (
            metrics["sample_status"] == "ELIGIBLE_FOR_MANUAL_REVIEW"
            and ci is not None
            and ci["upper"] < 0
        ):
            recommendation = "MANUAL_REVIEW_OF_STRATEGY_AND_ENTRY_POLICY"
        else:
            recommendation = "NO_POLICY_CHANGE"
        recommendations.append({
            "window": name,
            "recommendation": recommendation,
            "automatically_applied": False,
            "basis": "Pessimistic realized R distribution and bootstrap 95% CI",
        })
    adaptive_policy_proposals = []
    strategy_names = sorted(
        set(daily["by_strategy"]) | set(weekly["by_strategy"])
    )
    for strategy in strategy_names:
        daily_group = daily["by_strategy"].get(strategy, {})
        weekly_group = weekly["by_strategy"].get(strategy, {})
        daily_ci = daily_group.get("mean_pessimistic_R_ci95")
        weekly_ci = weekly_group.get("mean_pessimistic_R_ci95")
        evidence_ready = (
            daily_group.get("sample_status") == "ELIGIBLE_FOR_MANUAL_REVIEW"
            and weekly_group.get("sample_status") == "ELIGIBLE_FOR_MANUAL_REVIEW"
            and daily_ci is not None
            and weekly_ci is not None
        )
        robust_negative = (
            evidence_ready
            and daily_ci["upper"] < 0
            and weekly_ci["upper"] < 0
        )
        adaptive_policy_proposals.append({
            "strategy": strategy,
            "proposal": (
                "MANUAL_REVIEW_TEMPORARY_STRATEGY_PAUSE"
                if robust_negative else "NO_POLICY_CHANGE"
            ),
            "evidence_status": (
                "ROBUST_NEGATIVE_DAILY_AND_WEEKLY"
                if robust_negative
                else "INSUFFICIENT_OR_MIXED_EVIDENCE"
            ),
            "daily_independent_mints": daily_group.get("unique_mints", 0),
            "weekly_independent_mints": weekly_group.get("unique_mints", 0),
            "daily_mean_pessimistic_R_ci95": daily_ci,
            "weekly_mean_pessimistic_R_ci95": weekly_ci,
            "requires_manual_approval": True,
            "automatically_applied": False,
        })

    return {
        "schema_version": 1,
        "generated_at": current.isoformat(),
        "mode": "READ_ONLY_CLOSED_PAPER_TRADE_POSTMORTEM",
        "execution_authorized": False,
        "policy_changes_applied": False,
        "assumptions": {
            "closed_trade_source": "PAPER_STATE.trade_history",
            "risk_multiple_denominator": "estimated_stop_loss_usd_at_entry",
            "net_pnl_basis": "pessimistic_realized_pnl_usd_after_fees_and_slippage",
            "independent_sample_unit": (
                "one aggregate risk-multiple observation per unique mint; "
                "trade_id is used only to deduplicate source records"
            ),
            "minimum_independent_mints": settings.BI_GROK_MIN_INDEPENDENT_MINTS,
            "bootstrap_iterations": iterations,
            "recommendations_are_manual_review_only": True,
        },
        "daily_24h": daily,
        "weekly_7d": weekly,
        "policy_review": recommendations,
        "adaptive_policy_proposals": adaptive_policy_proposals,
        "adaptive_policy_changes_applied": False,
        "anti_overfit_controls": {
            "independent_sample_unit": "aggregate all closed PAPER trades into one risk-multiple observation per unique mint",
            "minimum_independent_mints_per_window_and_strategy": (
                settings.BI_GROK_MIN_INDEPENDENT_MINTS
            ),
            "bootstrap_confidence": 0.95,
            "strategy_pause_review_requires_both_daily_and_weekly_ci_upper_below_zero": True,
            "automatic_policy_mutation": False,
        },
        "limitations": [
            "Solo se usan operaciones PAPER cerradas; posiciones abiertas quedan excluidas.",
            "Un mint repetido puede generar varias operaciones, pero el mínimo de muestra también exige mints únicos.",
            "Los R se calculan con el stop de entrada registrado y PnL pesimista; no son una garantía de pérdida máxima ejecutable.",
            "Las conclusiones son observacionales y pueden cambiar entre regímenes de mercado.",
            "Ninguna recomendación altera la política adaptativa ni los límites hard de RISK.",
        ],
    }


def _atomic_json(path, payload):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent)
    )
    temporary = Path(name)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(
                payload, handle, indent=2, ensure_ascii=False, allow_nan=False
            )
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def main(*, state_path=None, output_path=None, now=None):
    if not settings.GAT_GROK_POSTMORTEM_ENABLED:
        return {"status": "DISABLED", "closed_trades": 0}
    source = Path(state_path or STATE_FILE)
    state = {}
    if source.exists():
        with source.open("r", encoding="utf-8") as handle:
            state = json.load(handle)
    trades = state.get("trade_history", []) if isinstance(state, dict) else []
    report = build_report(trades, now=now)
    report["source_status"] = "AVAILABLE" if source.exists() else "NO_PAPER_STATE"
    _atomic_json(output_path or OUTPUT_FILE, report)
    return {
        "status": "COMPLETED" if source.exists() else "NO_PAPER_STATE",
        "closed_trades_24h": report["daily_24h"]["closed_trades"],
        "closed_trades_7d": report["weekly_7d"]["closed_trades"],
        "output": str(output_path or OUTPUT_FILE),
    }
