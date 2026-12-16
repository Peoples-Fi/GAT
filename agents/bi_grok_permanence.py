"""Monthly counterfactual value report for Grok's operational vetoes.

Only validated Grok cycles and RISK-prefilter survivors are assessed. Market
outcomes are reconstructed from the same mint's pool at the time Grok decided,
then measured over the following 24 hours. This is offline BI, not an execution
or authorization path.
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

from agents import bi_outcome_labels
from config import settings

SHADOW_FILE = Path(settings.GAT_GROK_AB_SHADOW_FILE)
OBSERVATIONS_FILE = Path(settings.DATA_DIR) / "market_observations.jsonl"
USAGE_FILE = Path(settings.GAT_GROK_DIRECTOR_USAGE_FILE)
OUTPUT_FILE = Path(settings.BI_GROK_PERMANENCE_FILE)
USD_TICKS_PER_DOLLAR = 10_000_000_000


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


def _read_jsonl(path):
    source = Path(path)
    if not source.exists():
        return []
    rows = []
    with source.open("r", encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(item, dict):
                rows.append(item)
    return rows


def _read_json(path):
    source = Path(path)
    if not source.exists():
        return None
    try:
        with source.open("r", encoding="utf-8") as handle:
            value = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def _usage_ledger_month(usage_report, month_start, next_month):
    """Validate and total exact UTC-day costs from Grok's locked usage ledger."""
    if (
        not isinstance(usage_report, dict)
        or usage_report.get("schema_version") != 1
        or not isinstance(usage_report.get("days"), dict)
    ):
        return {
            "available": False,
            "valid": False,
            "requests": 0,
            "cost_ticks": 0,
            "reserved_ticks": 0,
            "unpriced_requests": 0,
            "budget_overrun": False,
            "invalid_days": [],
        }
    totals = {
        "available": True,
        "valid": True,
        "requests": 0,
        "cost_ticks": 0,
        "reserved_ticks": 0,
        "unpriced_requests": 0,
        "budget_overrun": False,
        "invalid_days": [],
    }
    for day, record in usage_report["days"].items():
        try:
            day_at = datetime.strptime(day, "%Y-%m-%d").replace(
                tzinfo=timezone.utc
            )
        except (TypeError, ValueError):
            totals["valid"] = False
            totals["invalid_days"].append(str(day))
            continue
        if not (month_start <= day_at < next_month):
            continue
        if not isinstance(record, dict):
            totals["valid"] = False
            totals["invalid_days"].append(day)
            continue
        fields = (
            ("requests", "requests"),
            ("total_cost_in_usd_ticks", "cost_ticks"),
            ("reserved_cost_in_usd_ticks", "reserved_ticks"),
            ("unpriced_requests", "unpriced_requests"),
        )
        day_valid = True
        for source_field, target_field in fields:
            value = record.get(source_field, 0)
            if (
                isinstance(value, bool)
                or not isinstance(value, int)
                or value < 0
            ):
                day_valid = False
                break
            totals[target_field] += value
        if not day_valid:
            totals["valid"] = False
            totals["invalid_days"].append(day)
            continue
        totals["budget_overrun"] = (
            totals["budget_overrun"] or record.get("budget_overrun") is True
        )
    if totals["unpriced_requests"] > 0 or totals["reserved_ticks"] > 0:
        totals["valid"] = False
    return totals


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
    if not values:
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


def _observations_by_mint(rows, *, now):
    result = defaultdict(list)
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        mint = row.get("mint")
        observed_at = _timestamp(row.get("observed_at"))
        if (
            not isinstance(mint, str) or not mint.strip()
            or observed_at is None or observed_at > now
        ):
            continue
        item = dict(row)
        item["_observed_at"] = observed_at
        result[mint].append(item)
    for values in result.values():
        values.sort(key=lambda item: item["_observed_at"])
    return result


def _counterfactual_outcome(
    mint, decision_at, observations, *, now, discovery_sources=None
):
    rows = observations.get(mint, [])
    available = [
        row for row in rows if row["_observed_at"] <= decision_at
    ]
    if not available:
        return {"status": "NO_MARKET_ANCHOR", "pnl_usd": None}
    anchor = available[-1]
    staleness = (decision_at - anchor["_observed_at"]).total_seconds()
    maximum_staleness = settings.GAT_GROK_PREFILTER_MAX_PRICE_AGE_SECONDS
    pair = anchor.get("pair_address")
    price = _finite(anchor.get("price_usd"))
    liquidity = _finite(anchor.get("liquidity_usd"))
    if staleness < 0 or staleness > maximum_staleness:
        return {
            "status": "STALE_MARKET_ANCHOR",
            "entry_staleness_seconds": staleness,
            "pnl_usd": None,
        }
    if (
        not isinstance(pair, str) or not pair.strip()
        or price is None or price <= 0
        or liquidity is None or liquidity <= 0
    ):
        return {"status": "INVALID_MARKET_ANCHOR", "pnl_usd": None}

    baseline = {
        "observed_at": decision_at,
        "source": str(anchor.get("source") or "GROK_DECISION_ANCHOR"),
        "price_usd": price,
        "liquidity_usd": liquidity,
        "market_cap_usd": _finite(anchor.get("market_cap_usd")),
        "volume_1h_usd": _finite(anchor.get("volume_1h_usd")),
        "age_hours": _finite(anchor.get("age_hours")),
        "buys_1h": _finite(anchor.get("buys_1h")),
        "sells_1h": _finite(anchor.get("sells_1h")),
    }
    path = [baseline]
    cutoff = decision_at + timedelta(hours=settings.BI_RUG_HORIZON_HOURS)
    for row in rows:
        observed_at = row["_observed_at"]
        if observed_at <= decision_at or observed_at > min(cutoff, now):
            continue
        if row.get("pair_address") != pair:
            continue
        path.append({
            "observed_at": observed_at,
            "source": str(row.get("source") or "dexscreener"),
            "price_usd": _finite(row.get("price_usd")),
            "liquidity_usd": _finite(row.get("liquidity_usd")),
            "market_cap_usd": _finite(row.get("market_cap_usd")),
            "volume_1h_usd": _finite(row.get("volume_1h_usd")),
            "age_hours": _finite(row.get("age_hours")),
            "buys_1h": _finite(row.get("buys_1h")),
            "sells_1h": _finite(row.get("sells_1h")),
        })
    path.sort(key=lambda item: item["observed_at"])
    if len(path) < 4:
        return {
            "status": "INSUFFICIENT_24H_OBSERVATIONS",
            "entry_staleness_seconds": staleness,
            "pnl_usd": None,
        }

    outcome = bi_outcome_labels._label_mint(
        mint,
        path,
        set(discovery_sources or []),
        now=now,
        horizon_hours=float(settings.BI_RUG_HORIZON_HOURS),
        price_drop_pct=float(settings.BI_RUG_PRICE_DROP_PCT),
        liquidity_drop_pct=float(settings.BI_RUG_LIQUIDITY_DROP_PCT),
        max_gap_seconds=float(settings.BI_RUG_MAX_OBSERVATION_GAP_SECONDS),
    )
    net_return = _finite(outcome.get("pessimistic_net_return_pct"))
    if (
        outcome.get("label_status") != "LABELED"
        or not outcome.get("temporal_coverage_complete")
        or net_return is None
    ):
        return {
            "status": outcome.get("label_status", "UNRESOLVED"),
            "label": outcome.get("label"),
            "temporal_coverage_complete": outcome.get(
                "temporal_coverage_complete", False
            ),
            "entry_staleness_seconds": staleness,
            "pnl_usd": None,
        }

    notional = float(settings.BI_REFERENCE_NOTIONAL_USD)
    pnl = notional * net_return / 100.0
    return {
        "status": "COMPLETED",
        "label": outcome.get("label"),
        "rug_reasons": outcome.get("rug_reasons", []),
        "pessimistic_net_return_pct": net_return,
        "pnl_usd": pnl,
        "reference_notional_usd": notional,
        "entry_staleness_seconds": staleness,
        "pair_address": pair,
        "outcome_observed_at": outcome.get("return_observed_at"),
    }


def build_report(
    shadow_rows, market_observations, *, now=None, month=None,
    usage_report=None,
):
    current = now or datetime.now(timezone.utc)
    if not isinstance(current, datetime) or current.tzinfo is None:
        raise ValueError("now debe tener una zona horaria.")
    current = current.astimezone(timezone.utc)
    iterations = int(settings.BI_GROK_BOOTSTRAP_ITERATIONS)
    minimum = max(30, int(settings.BI_GROK_MIN_INDEPENDENT_MINTS))
    month_key = month or current.strftime("%Y-%m")
    try:
        month_start = datetime.strptime(month_key, "%Y-%m").replace(
            tzinfo=timezone.utc
        )
    except ValueError:
        raise ValueError("month debe usar YYYY-MM.") from None
    if month_start.year != current.year or month_start.month != current.month:
        if month_start > current:
            raise ValueError("month no puede estar en el futuro.")
    next_month = (
        month_start.replace(year=month_start.year + 1, month=1)
        if month_start.month == 12
        else month_start.replace(month=month_start.month + 1)
    )
    month_end = min(current, next_month - timedelta(microseconds=1))
    ledger = _usage_ledger_month(usage_report, month_start, next_month)

    cycles = {}
    comparisons = []
    for row in shadow_rows if isinstance(shadow_rows, list) else []:
        if row.get("event_type") == "GROK_AB_SHADOW_CYCLE":
            cycle_id = row.get("cycle_id")
            observed_at = _timestamp(row.get("observed_at"))
            if (
                isinstance(cycle_id, str) and cycle_id.strip()
                and observed_at is not None
                and month_start <= observed_at < next_month
            ):
                cycles[cycle_id] = {**row, "_observed_at": observed_at}
        elif row.get("event_type") == "GROK_AB_SHADOW_COMPARISON":
            comparisons.append(row)

    observations = _observations_by_mint(market_observations, now=current)
    api_cost_ticks = 0
    cost_complete = True
    cost_incomplete_cycles = []
    request_count = 0
    cycle_costs = {}
    mint_costs = defaultdict(float)
    cycle_candidate_counts = {}
    monthly_cycles_with_usage = []

    comparisons_by_cycle = defaultdict(list)
    for item in comparisons:
        cycle_id = item.get("cycle_id")
        if isinstance(cycle_id, str):
            comparisons_by_cycle[cycle_id].append(item)

    eligible_comparisons = {}
    for cycle_id, cycle in cycles.items():
        requests = _finite(cycle.get("requests_made"))
        requests = int(requests) if requests is not None and requests >= 0 else 0
        request_count += requests
        ticks = cycle.get("cost_in_usd_ticks")
        cost = _finite(cycle.get("cycle_cost_usd"))
        cost_status = cycle.get("cost_reporting_status")
        if isinstance(ticks, int) and not isinstance(ticks, bool) and ticks >= 0:
            cost = ticks / USD_TICKS_PER_DOLLAR
        elif cost is None:
            cost = None
        if requests > 0 and (
            cost is None or cost_status in {"UNAVAILABLE", "UNAVAILABLE_RESERVE_RETAINED"}
        ):
            cost_complete = False
            cost_incomplete_cycles.append(cycle_id)
        if cost is not None:
            cycle_costs[cycle_id] = cost
            api_cost_ticks += (
                ticks if isinstance(ticks, int) and not isinstance(ticks, bool)
                and ticks >= 0 else int(round(cost * USD_TICKS_PER_DOLLAR))
            )
        else:
            cycle_costs[cycle_id] = None

        candidate_count = cycle.get("candidate_count")
        if (
            isinstance(candidate_count, bool)
            or not isinstance(candidate_count, int)
            or candidate_count < 0
        ):
            candidate_count = None
        cycle_candidate_counts[cycle_id] = candidate_count

        cycle_rows = [
            item for item in comparisons_by_cycle.get(cycle_id, [])
            if item.get("grok_cycle_id_valid") is True
            and item.get("grok_status") == "COMPLETED"
            and item.get("grok_prefilter_status") == "ELIGIBLE_FOR_GROK"
        ]
        eligible_comparisons[cycle_id] = cycle_rows
        if requests > 0:
            monthly_cycles_with_usage.append({
                "cycle_id": cycle_id,
                "requests_made": requests,
                "candidate_count": candidate_count,
                "eligible_comparison_rows": len(cycle_rows),
                "cycle_cost_usd": cost,
                "allocation_complete": (
                    candidate_count is not None
                    and candidate_count == len(cycle_rows)
                ),
            })
        if cost is not None and candidate_count:
            share = cost / candidate_count
            for item in cycle_rows:
                mint = item.get("mint")
                if isinstance(mint, str) and mint.strip():
                    mint_costs[mint] += share

    # The benefit is counted once per unique mint, at its first valid veto in
    # the month. All its Grok assessment costs remain attributed to that mint.
    first_veto_by_mint = {}
    reviewed_mints = set()
    veto_events = 0
    for cycle_id, cycle in cycles.items():
        for item in eligible_comparisons.get(cycle_id, []):
            mint = item.get("mint")
            if not isinstance(mint, str) or not mint.strip():
                continue
            reviewed_mints.add(mint)
            if (
                item.get("comparison") != "GROK_VETOED_BASELINE_CANDIDATE"
                or item.get("grok_decision") not in {"WATCH", "REJECT"}
            ):
                continue
            decision_at = _timestamp(
                item.get("grok_assessed_at") or item.get("observed_at")
            )
            if decision_at is None or not (month_start <= decision_at < next_month):
                continue
            veto_events += 1
            current_veto = first_veto_by_mint.get(mint)
            if current_veto is None or decision_at < current_veto["decision_at"]:
                first_veto_by_mint[mint] = {
                    "mint": mint,
                    "decision_at": decision_at,
                    "decision": item.get("grok_decision"),
                    "cycle_id": cycle_id,
                    "discovery_sources": item.get("discovery_sources", []),
                }

    sample_rows = []
    unresolved_vetoes = 0
    losses_avoided = 0.0
    gains_vetoed = 0.0
    for mint in sorted(reviewed_mints):
        veto = first_veto_by_mint.get(mint)
        benefit = 0.0
        outcome_status = "NOT_VETOED"
        outcome_label = None
        counterfactual_pnl = None
        decision_at = None
        if veto is not None:
            decision_at = veto["decision_at"]
            outcome = _counterfactual_outcome(
                mint,
                decision_at,
                observations,
                now=current,
                discovery_sources=veto.get("discovery_sources"),
            )
            outcome_status = outcome["status"]
            outcome_label = outcome.get("label")
            counterfactual_pnl = _finite(outcome.get("pnl_usd"))
            if outcome_status == "COMPLETED" and counterfactual_pnl is not None:
                # Positive value = loss avoided; negative value = gain vetoed.
                benefit = -counterfactual_pnl
                if benefit > 0:
                    losses_avoided += benefit
                elif benefit < 0:
                    gains_vetoed += abs(benefit)
            else:
                unresolved_vetoes += 1

        cost_share = mint_costs.get(mint, 0.0)
        net_value = benefit - cost_share
        sample_rows.append({
            "mint": mint,
            "grok_reviewed": True,
            "first_veto_at": decision_at.isoformat() if decision_at else None,
            "grok_decision": veto.get("decision") if veto else None,
            "counterfactual_status": outcome_status,
            "counterfactual_label": outcome_label,
            "counterfactual_pessimistic_pnl_usd": counterfactual_pnl,
            "loss_avoided_minus_gain_vetoed_usd": benefit,
            "allocated_api_cost_usd": cost_share,
            "net_value_after_allocated_cost_usd": net_value,
        })

    sample_values = [
        item["net_value_after_allocated_cost_usd"] for item in sample_rows
    ]
    ci = _bootstrap_mean_ci(
        sample_values,
        iterations=iterations,
        seed_material=f"grok-permanence|{month_key}",
    ) if sample_values else None
    independent_mints = len(sample_rows)
    shadow_costs_reconciled = (
        ledger["available"]
        and ledger["valid"]
        and ledger["cost_ticks"] == api_cost_ticks
        and ledger["requests"] == request_count
    )
    if ledger["available"]:
        cost_complete = (
            ledger["valid"]
            and not cost_incomplete_cycles
        )
        total_api_cost_ticks = ledger["cost_ticks"]
        request_count = ledger["requests"]
    else:
        # The A/B journal is not the authoritative request ledger. Without
        # the daily ledger we cannot assert that all paid/error requests were
        # represented in cycle-level shadow records.
        cost_complete = False
        total_api_cost_ticks = 0
    total_api_cost = (
        total_api_cost_ticks / USD_TICKS_PER_DOLLAR
        if cost_complete else None
    )
    net_month_value = (
        losses_avoided - gains_vetoed - total_api_cost
        if total_api_cost is not None else None
    )
    allocations_complete = (
        shadow_costs_reconciled
        and all(
            item["allocation_complete"] for item in monthly_cycles_with_usage
        )
    )
    if not cost_complete:
        recommendation = "HOLD_COST_DATA_INCOMPLETE"
    elif not allocations_complete:
        recommendation = "HOLD_COST_ALLOCATION_INCOMPLETE"
    elif independent_mints < minimum or ci is None:
        recommendation = "COLLECT_MORE_INDEPENDENT_MINTS"
    elif ci["lower"] > 0:
        recommendation = "KEEP_GROK_OPERATIONAL_REVIEW"
    elif ci["upper"] <= 0:
        recommendation = "REMOVE_GROK_OPERATIONAL_CYCLE_RECOMMENDED"
    else:
        recommendation = "NO_CLEAR_NET_VALUE_MANUAL_REVIEW"

    return {
        "schema_version": 1,
        "generated_at": current.isoformat(),
        "month": month_key,
        "mode": "MONTHLY_GROK_COUNTERFACTUAL_PERMANENCE_REVIEW",
        "status": "COMPLETED",
        "period_start": month_start.isoformat(),
        "period_end": month_end.isoformat(),
        "summary": {
            "cycles_with_usage": len(monthly_cycles_with_usage),
            "requests_made": request_count,
            "independent_mints_reviewed": independent_mints,
            "veto_events": veto_events,
            "unique_vetoed_mints": len(first_veto_by_mint),
            "unresolved_counterfactual_vetoes": unresolved_vetoes,
            "gross_losses_avoided_usd": losses_avoided,
            "gains_vetoed_usd": gains_vetoed,
            "api_cost_usd": total_api_cost,
            "net_month_value_usd": net_month_value,
            "mean_net_value_per_mint_usd": (
                statistics.fmean(sample_values) if sample_values else None
            ),
            "net_value_per_mint_ci95": ci,
            "minimum_independent_mints": minimum,
            "cost_complete": cost_complete,
            "cost_allocations_complete": allocations_complete,
            "usage_ledger_available": ledger["available"],
            "usage_ledger_valid": ledger["valid"],
            "usage_ledger_invalid_days": ledger["invalid_days"],
            "usage_ledger_cost_usd": (
                ledger["cost_ticks"] / USD_TICKS_PER_DOLLAR
                if ledger["available"] else None
            ),
            "usage_ledger_reserved_usd": (
                ledger["reserved_ticks"] / USD_TICKS_PER_DOLLAR
                if ledger["available"] else None
            ),
            "usage_ledger_unpriced_requests": ledger["unpriced_requests"],
            "usage_ledger_budget_overrun": ledger["budget_overrun"],
            "shadow_costs_reconciled_to_usage_ledger": shadow_costs_reconciled,
            "cost_incomplete_cycle_ids": cost_incomplete_cycles,
            "recommendation": recommendation,
            "recommendation_is_automatic": False,
            "operational_setting_changed": False,
        },
        "cycle_costs": monthly_cycles_with_usage,
        "mints": sample_rows,
        "limitations": [
            "Una muestra independiente por mint y mes; el veto más antiguo mide el beneficio y los costes de todas sus revisiones se acumulan.",
            "Solo se valora un veto cuando existe precio y liquidez válidos del mismo pool en el instante de Grok y cobertura completa de las 24 horas posteriores.",
            "Un counterfactual no es una ejecución real; la rentabilidad usa comisión y slippage pesimista configurados y el notional BI de referencia.",
            "Los ciclos sin coste exacto reportado bloquean un veredicto de permanencia; las reservas sin precio no se consideran gratuitas.",
            "Los intervalos bootstrap no eliminan sesgo de selección, solapamiento entre tokens ni cambios de régimen.",
            "La recomendación no modifica Grok, FILTER, RISK, capital, PAPER ni LIVE; requiere revisión manual.",
        ],
        "execution_authorized": False,
        "automatically_disabled": False,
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


def main(
    *, shadow_path=None, observations_path=None, usage_path=None,
    output_path=None, now=None, month=None,
):
    if not settings.GAT_GROK_POSTMORTEM_ENABLED:
        return {"status": "DISABLED", "independent_mints": 0}
    shadow = _read_jsonl(shadow_path or SHADOW_FILE)
    observations = _read_jsonl(observations_path or OBSERVATIONS_FILE)
    usage = _read_json(usage_path or USAGE_FILE)
    report = build_report(
        shadow, observations, now=now, month=month, usage_report=usage
    )
    _atomic_json(output_path or OUTPUT_FILE, report)
    return {
        "status": report["status"],
        "month": report["month"],
        "independent_mints": report["summary"]["independent_mints_reviewed"],
        "api_cost_usd": report["summary"]["api_cost_usd"],
        "recommendation": report["summary"]["recommendation"],
        "output": str(output_path or OUTPUT_FILE),
    }
