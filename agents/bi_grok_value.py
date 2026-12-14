"""Monthly counterfactual value of Grok, net of xAI request cost.

This is an offline attribution report, not a control loop. It never toggles the
Grok setting or modifies policy. A mint contributes once per UTC month.
"""
import json
import math
import os
import tempfile
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from config import settings


SHADOW_FILE = settings.GAT_GROK_AB_SHADOW_FILE
OUTCOME_FILE = settings.BI_OUTCOME_LABELS_FILE
OUTPUT_FILE = settings.BI_GROK_VALUE_FILE


def _timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def _number(value):
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _wilson_like_mean_interval(values):
    count = len(values)
    if not count:
        return None
    mean = sum(values) / count
    variance = (
        sum((value - mean) ** 2 for value in values) / (count - 1)
        if count > 1 else 0.0
    )
    standard_error = math.sqrt(variance / count)
    return {
        "mean_usd_per_independent_mint": mean,
        "lower_95_usd_per_independent_mint": mean - 1.96 * standard_error,
        "upper_95_usd_per_independent_mint": mean + 1.96 * standard_error,
        "standard_error_usd": standard_error,
        "independent_mints": count,
        "method": "NORMAL_APPROXIMATION_TO_MINT_LEVEL_MEAN",
    }


def build_report(
    shadow_rows,
    outcome_report,
    *,
    now=None,
    minimum_mints=None,
    reference_notional_usd=None,
):
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        raise ValueError("now debe incluir zona horaria.")
    current = current.astimezone(timezone.utc)
    minimum = (
        settings.BI_MIN_INDEPENDENT_MINTS
        if minimum_mints is None else minimum_mints
    )
    notional = (
        settings.BI_REFERENCE_NOTIONAL_USD
        if reference_notional_usd is None else reference_notional_usd
    )
    if (
        isinstance(minimum, bool)
        or not isinstance(minimum, int)
        or minimum < 1
        or _number(notional) is None
        or notional <= 0
    ):
        raise ValueError("Configuración de revisión Grok inválida.")

    labels = outcome_report.get("labels", []) if isinstance(outcome_report, dict) else []
    outcome_by_mint = {
        item["mint"]: item
        for item in labels
        if isinstance(item, dict)
        and isinstance(item.get("mint"), str)
        and item.get("label_status") == "LABELED"
        and _number(item.get("pessimistic_net_return_pct")) is not None
    }

    month_start = current.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    eligible_rows = []
    for row in shadow_rows if isinstance(shadow_rows, list) else []:
        if not isinstance(row, dict):
            continue
        timestamp = _timestamp(row.get("observed_at"))
        if timestamp is None or timestamp < month_start or timestamp > current:
            continue
        if not isinstance(row.get("mint"), str) or not row["mint"].strip():
            continue
        eligible_rows.append((timestamp, row))

    # Use the earliest audited decision for each mint to avoid counting the
    # same mint repeatedly across cycles in the independent sample.
    first_by_mint = {}
    for timestamp, row in sorted(eligible_rows, key=lambda item: item[0]):
        first_by_mint.setdefault(row["mint"], (timestamp, row))

    gross_value_by_mint = {}
    classifications = defaultdict(int)
    cycles = {}
    excluded_without_outcome = 0

    for mint, (timestamp, row) in first_by_mint.items():
        cycle_id = row.get("cycle_id")
        if isinstance(cycle_id, str) and cycle_id:
            cycle_cost = _number(row.get("cycle_cost_usd"))
            if cycle_cost is not None:
                cycles[cycle_id] = max(cycles.get(cycle_id, 0.0), cycle_cost)

        outcome = outcome_by_mint.get(mint)
        if outcome is None:
            excluded_without_outcome += 1
            continue

        return_pct = _number(outcome.get("pessimistic_net_return_pct"))
        if return_pct is None:
            excluded_without_outcome += 1
            continue
        return_usd = return_pct / 100.0 * notional
        comparison = row.get("comparison")
        gross_value = 0.0

        if comparison == "GROK_VETOED_BASELINE_CANDIDATE":
            if return_usd < 0:
                gross_value = -return_usd
                classification = "LOSS_AVOIDED"
            elif return_usd > 0:
                gross_value = -return_usd
                classification = "GAIN_VETOED"
            else:
                classification = "NO_OUTCOME_VALUE"
        elif comparison == "GROK_APPROVED_BASELINE_WATCH":
            gross_value = return_usd
            classification = (
                "GAIN_CAPTURED" if return_usd > 0
                else "LOSS_ADDED" if return_usd < 0
                else "NO_OUTCOME_VALUE"
            )
        else:
            classification = "NO_COUNTERFACTUAL_CHANGE"

        gross_value_by_mint[mint] = {
            "gross_value_usd": gross_value,
            "classification": classification,
            "comparison": comparison,
            "pessimistic_net_return_pct": return_pct,
            "grok_decision": row.get("grok_decision"),
            "cycle_id": cycle_id,
            "observed_at": timestamp.isoformat(),
        }
        classifications[classification] += 1

    independent_count = len(gross_value_by_mint)
    api_cost_usd = sum(cycles.values())
    gross_value_usd = sum(item["gross_value_usd"] for item in gross_value_by_mint.values())
    net_value_usd = gross_value_usd - api_cost_usd

    # Attribute each cycle's fixed Grok cost once across the unique decision
    # mints in that cycle. This gives a mint-level sample for the CI.
    decision_mints_by_cycle = defaultdict(list)
    for mint, item in gross_value_by_mint.items():
        if item["cycle_id"]:
            decision_mints_by_cycle[item["cycle_id"]].append(mint)
    allocated_cost = defaultdict(float)
    for cycle_id, cost in cycles.items():
        mints = decision_mints_by_cycle.get(cycle_id, [])
        if mints:
            share = cost / len(mints)
            for mint in mints:
                allocated_cost[mint] += share

    mint_net_values = [
        item["gross_value_usd"] - allocated_cost[mint]
        for mint, item in gross_value_by_mint.items()
    ]
    interval = _wilson_like_mean_interval(mint_net_values)
    if independent_count < minimum or interval is None:
        recommendation = "OFFLINE_ONLY_INSUFFICIENT_DATA"
        status = "INSUFFICIENT_SAMPLE"
    elif interval["lower_95_usd_per_independent_mint"] > 0:
        recommendation = "POSITIVE_NET_VALUE_REVIEW_REQUIRED"
        status = "POSITIVE_WITH_95_PERCENT_CI"
    else:
        recommendation = "RECOMMEND_OFFLINE_ONLY"
        status = "NOT_POSITIVE_WITH_95_PERCENT_CI"

    return {
        "schema_version": 1,
        "period_utc": {
            "start": month_start.isoformat(),
            "end": current.isoformat(),
            "month": current.strftime("%Y-%m"),
        },
        "status": status,
        "independent_mints": independent_count,
        "minimum_independent_mints": minimum,
        "reference_notional_usd": notional,
        "gross_counterfactual_value_usd": gross_value_usd,
        "xai_api_cost_usd": api_cost_usd,
        "net_grok_value_usd": net_value_usd,
        "net_value_ci95": interval,
        "classification_counts": dict(classifications),
        "unique_cycles_charged": len(cycles),
        "mints_without_labeled_outcome": excluded_without_outcome,
        "recommendation": recommendation,
        "automatic_grok_disable": False,
        "interpretation": (
            "A mint contributes once per UTC month. Loss avoidance and foregone "
            "gains use pessimistic net 24h return. API cost is charged once per "
            "cycle and allocated across evaluated mints for the confidence "
            "interval. This is observational counterfactual attribution, not "
            "a causal estimate."
        ),
        "mints": gross_value_by_mint,
    }


def _read_json(path, default):
    source = Path(path)
    if not source.exists():
        return default
    try:
        return json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def _read_jsonl(path):
    source = Path(path)
    if not source.exists():
        return []
    result = []
    if source.exists():
        with source.open("r", encoding="utf-8") as handle:
            for line in handle:
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(item, dict):
                    result.append(item)
    return result


def _atomic_write(path, payload):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=str(target.parent),
    )
    temporary = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(
                payload,
                handle,
                indent=2,
                ensure_ascii=False,
                allow_nan=False,
            )
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def main(*, shadow_path=None, outcome_path=None, output_path=None, now=None):
    if not settings.BI_GROK_VALUE_ENABLED:
        return {"status": "DISABLED", "recommendation": "UNCHANGED"}
    report = build_report(
        _read_jsonl(shadow_path or SHADOW_FILE),
        _read_json(outcome_path or OUTCOME_FILE, {}),
        now=now,
    )
    target = output_path or OUTPUT_FILE
    _atomic_write(target, report)
    return {
        "status": report["status"],
        "independent_mints": report["independent_mints"],
        "net_grok_value_usd": report["net_grok_value_usd"],
        "recommendation": report["recommendation"],
        "output": str(target),
    }
