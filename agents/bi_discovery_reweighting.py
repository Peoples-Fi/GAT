"""Evidence-only review of discovery-source performance.

This module never changes SCOUT weights, source queries, or trading decisions.
"""
import json
import math
import os
import statistics
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from config import settings

INPUT_FILE = Path(settings.BI_OUTCOME_LABELS_FILE)
OUTPUT_FILE = Path(settings.BI_DISCOVERY_REWEIGHTING_FILE)


def _finite(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _wilson(successes, total, z=1.959963984540054):
    if total <= 0:
        return None
    rate = successes / total
    denominator = 1.0 + z * z / total
    center = (rate + z * z / (2.0 * total)) / denominator
    margin = z * math.sqrt(
        rate * (1.0 - rate) / total + z * z / (4.0 * total * total)
    ) / denominator
    return [max(0.0, center - margin), min(1.0, center + margin)]


def _source_class(source):
    normalized = source.upper()
    if "BOOST" in normalized:
        return "BOOST_SIGNAL_NOT_PROOF_OF_PAID_PROMOTION"
    if "SEARCH" in normalized or "SOCIAL" in normalized or "GROK" in normalized:
        return "SEARCH_OR_SOCIAL_SIGNAL"
    if "LISTENER" in normalized or "ONCHAIN" in normalized:
        return "ONCHAIN_DISCOVERY"
    return "DISCOVERY_FEED_OR_OTHER"


def build_report(labels_report, *, now=None):
    if not isinstance(labels_report, dict):
        labels_report = {}
    labels = labels_report.get("labels", [])
    labels = labels if isinstance(labels, list) else []
    by_mint = {}
    for item in labels:
        if not isinstance(item, dict):
            continue
        mint = item.get("mint")
        if not isinstance(mint, str) or not mint.strip():
            continue
        if item.get("label_status") != "LABELED" or item.get("label") not in {
            "RUG", "NOT_RUG_BY_24H"
        }:
            continue
        by_mint.setdefault(mint, item)

    pooled_rows = list(by_mint.values())
    pooled_rugs = sum(row.get("label") == "RUG" for row in pooled_rows)
    pooled_count = len(pooled_rows)
    pooled_ci = _wilson(pooled_rugs, pooled_count)
    pooled_returns = [
        _finite(row.get("pessimistic_net_return_pct")) for row in pooled_rows
    ]
    pooled_returns = [value for value in pooled_returns if value is not None]
    pooled_mean = statistics.fmean(pooled_returns) if pooled_returns else None
    pooled_median = statistics.median(pooled_returns) if pooled_returns else None

    source_mints = {}
    for mint, item in by_mint.items():
        sources = item.get("discovery_sources", [])
        if not isinstance(sources, list):
            continue
        for source in sources:
            if isinstance(source, str) and source.strip():
                source_mints.setdefault(source.strip(), set()).add(mint)

    minimum = max(30, int(settings.BI_MIN_INDEPENDENT_MINTS))
    source_results = {}
    for source, mints in sorted(source_mints.items()):
        rows = [by_mint[mint] for mint in sorted(mints)]
        rugs = sum(row.get("label") == "RUG" for row in rows)
        count = len(rows)
        ci = _wilson(rugs, count)
        returns = [
            value for value in (
                _finite(row.get("pessimistic_net_return_pct")) for row in rows
            ) if value is not None
        ]
        mean_return = statistics.fmean(returns) if returns else None
        median_return = statistics.median(returns) if returns else None
        recommendation = "HOLD_INSUFFICIENT_DATA"
        rationale = "Fewer than the required independent labeled mints."
        if count >= minimum and pooled_ci is not None and ci is not None:
            worse = ci[0] > pooled_ci[1]
            better = ci[1] < pooled_ci[0]
            return_worse = (
                mean_return is not None and pooled_mean is not None
                and mean_return < pooled_mean
            )
            return_better = (
                mean_return is not None and pooled_mean is not None
                and mean_return > pooled_mean
            )
            if worse and (return_worse or mean_return is None):
                recommendation = "REDUCE_WEIGHT_REVIEW"
                rationale = "Source rug-rate CI is above pooled CI; returns do not contradict reduction."
            elif better and return_better:
                recommendation = "INCREASE_WEIGHT_REVIEW"
                rationale = "Source rug-rate CI is below pooled CI and mean net return is higher."
            else:
                recommendation = "NO_AUTOMATIC_CONCLUSION"
                rationale = "Intervals overlap or risk/return evidence is mixed."
        source_results[source] = {
            "source_class": _source_class(source),
            "independent_labeled_mints": count,
            "rug_mints": rugs,
            "rug_rate": rugs / count if count else None,
            "rug_rate_ci95": ci,
            "net_return_sample_mints": len(returns),
            "mean_pessimistic_net_return_pct": mean_return,
            "median_pessimistic_net_return_pct": median_return,
            "sample_status": (
                "ELIGIBLE_FOR_MANUAL_REVIEW" if count >= minimum
                else "INSUFFICIENT_SAMPLE"
            ),
            "recommendation": recommendation,
            "rationale": rationale,
            "proposed_weight_change": None,
            "automatically_applied": False,
        }

    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        raise ValueError("now debe incluir zona horaria.")
    current = current.astimezone(timezone.utc)
    return {
        "schema_version": 1,
        "generated_at": current.isoformat(),
        "status": "COMPLETED",
        "pooled_baseline": {
            "independent_labeled_mints": pooled_count,
            "rug_mints": pooled_rugs,
            "rug_rate": pooled_rugs / pooled_count if pooled_count else None,
            "rug_rate_ci95": pooled_ci,
            "net_return_sample_mints": len(pooled_returns),
            "mean_pessimistic_net_return_pct": pooled_mean,
            "median_pessimistic_net_return_pct": pooled_median,
        },
        "minimum_independent_mints_per_source": minimum,
        "sources": source_results,
        "policy": {
            "automatic_reweighting": False,
            "source_weights_modified": False,
            "paid_promotion_claims": False,
            "boost_feed_interpretation": (
                "A boost feed is a promotional signal, not proof that a "
                "particular mint was paid-promoted."
            ),
            "cohorts_may_overlap": True,
            "review_requires_regime_and_selection_bias_check": True,
        },
        "interpretation": (
            "Observational comparisons only; correlation does not establish "
            "that a discovery source causes better or worse outcomes."
        ),
    }


def _atomic_json(path, payload):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent)
    )
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(
                payload, handle, indent=2, ensure_ascii=False, allow_nan=False
            )
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def main(*, labels_path=None, output_path=None, now=None):
    if not settings.BI_DISCOVERY_REWEIGHTING_ENABLED:
        return {"status": "DISABLED", "sources": 0}
    with Path(labels_path or INPUT_FILE).open("r", encoding="utf-8") as handle:
        labels_report = json.load(handle)
    report = build_report(labels_report, now=now)
    _atomic_json(output_path or OUTPUT_FILE, report)
    return {
        "status": report["status"],
        "sources": len(report["sources"]),
        "output": str(output_path or OUTPUT_FILE),
    }
