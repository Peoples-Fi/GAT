"""Aggregate FILTER outcomes against BI rug labels by severity and code."""
import json
import math
import os
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

from config import settings


FILTER_RESULTS = settings.FILTER_OUTPUT
OUTCOME_LABELS = settings.BI_OUTCOME_LABELS_FILE
OUTPUT_FILE = settings.BI_FILTER_METRICS_FILE


def _read_json(path, default):
    path = Path(path)
    if not path.exists():
        return default
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _wilson_interval(successes, total, z=1.959963984540054):
    if total <= 0:
        return None, None
    rate = successes / total
    denominator = 1 + z * z / total
    center = (rate + z * z / (2 * total)) / denominator
    margin = (
        z
        * math.sqrt(
            rate * (1 - rate) / total
            + z * z / (4 * total * total)
        )
        / denominator
    )
    return max(0.0, center - margin), min(1.0, center + margin)


def build_report(filter_results, outcome_report, *, generated_at=None):
    if not isinstance(filter_results, list):
        raise ValueError("FILTER results must be a list.")
    if not isinstance(outcome_report, dict):
        raise ValueError("BI outcome report must be an object.")

    labels = outcome_report.get("labels")
    if not isinstance(labels, list):
        labels = []
    label_by_mint = {
        item["mint"]: item
        for item in labels
        if isinstance(item, dict)
        and isinstance(item.get("mint"), str)
        and item.get("label_status") == "LABELED"
        and item.get("label") in {"RUG", "NOT_RUG_BY_24H"}
    }

    status_counts = Counter()
    severity_counts = Counter()
    reason_code_counts = Counter()
    by_severity = defaultdict(lambda: {
        "mints_seen": 0,
        "mints_labeled": 0,
        "rug_mints": 0,
        "not_rug_mints": 0,
    })
    seen_mints = set()

    for record in filter_results:
        if not isinstance(record, dict):
            continue
        mint = record.get("mint")
        if not isinstance(mint, str) or not mint.strip():
            continue
        mint = mint.strip()
        if mint in seen_mints:
            continue
        seen_mints.add(mint)

        status = str(record.get("status") or "UNKNOWN").upper()
        assessment = record.get("security_assessment")
        if not isinstance(assessment, dict):
            assessment = {}
        severity = str(assessment.get("severity") or "UNKNOWN").upper()

        status_counts[status] += 1
        severity_counts[severity] += 1
        codes = record.get("reason_codes")
        if not isinstance(codes, list):
            codes = assessment.get("reason_codes", [])
        if isinstance(codes, list):
            for code in codes:
                if isinstance(code, str) and code.strip():
                    reason_code_counts[code] += 1

        stats = by_severity[severity]
        stats["mints_seen"] += 1
        label = label_by_mint.get(mint)
        if label is None:
            continue
        stats["mints_labeled"] += 1
        if label["label"] == "RUG":
            stats["rug_mints"] += 1
        else:
            stats["not_rug_mints"] += 1

    for stats in by_severity.values():
        labeled = stats["mints_labeled"]
        rugs = stats["rug_mints"]
        lower, upper = _wilson_interval(rugs, labeled)
        stats["rug_rate"] = rugs / labeled if labeled else None
        stats["rug_rate_ci95"] = (
            [lower, upper] if lower is not None else None
        )
        stats["sample_status"] = (
            "INSUFFICIENT_SAMPLE"
            if labeled < settings.BI_MIN_INDEPENDENT_MINTS
            else "EXPLORATORY"
            if labeled < 100
            else "ELIGIBLE_FOR_MANUAL_REVIEW"
        )

    return {
        "schema_version": 1,
        "generated_at": generated_at,
        "source_label_report_generated_at": outcome_report.get("generated_at"),
        "rug_definition": outcome_report.get("rug_definition"),
        "sample_thresholds": {
            "independent_mints_minimum": settings.BI_MIN_INDEPENDENT_MINTS,
            "manual_review_minimum": 100,
        },
        "summary": {
            "unique_mints": len(seen_mints),
            "labeled_mints": sum(
                item["mints_labeled"] for item in by_severity.values()
            ),
            "status_counts": dict(status_counts),
            "severity_counts": dict(severity_counts),
            "reason_code_counts": dict(reason_code_counts),
        },
        "rug_outcomes_by_filter_severity": {
            severity: by_severity[severity]
            for severity in sorted(by_severity)
        },
        "interpretation": (
            "Severity cohorts are descriptive, observational and non-causal. "
            "Only independently labeled 24-hour outcomes are counted; "
            "unlabeled and insufficient-coverage mints are excluded."
        ),
    }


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


def main(*, filter_path=None, labels_path=None, output_path=None):
    if not settings.BI_FILTER_METRICS_ENABLED:
        return {"status": "DISABLED"}
    filter_results = _read_json(filter_path or FILTER_RESULTS, [])
    outcome_report = _read_json(labels_path or OUTCOME_LABELS, {})
    from datetime import datetime, timezone

    report = build_report(
        filter_results,
        outcome_report,
        generated_at=datetime.now(timezone.utc).isoformat(),
    )
    target = output_path or OUTPUT_FILE
    _atomic_write(target, report)
    return {
        "status": "COMPLETED",
        "unique_mints": report["summary"]["unique_mints"],
        "labeled_mints": report["summary"]["labeled_mints"],
        "output": str(target),
    }
