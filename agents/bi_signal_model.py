"""Offline BI models for rug probability and pessimistic net return.

This module never changes ANALYST, Opportunity Ranker, RISK, PAPER or policy.
Training requires independent mints and a deterministic out-of-sample split.
"""
import hashlib
import json
import math
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from config import settings


LABELS_FILE = settings.BI_OUTCOME_LABELS_FILE
FILTER_FILE = settings.FILTER_OUTPUT
SHADOW_FILE = settings.GAT_GROK_AB_SHADOW_FILE
OUTPUT_FILE = settings.BI_SIGNAL_MODEL_FILE

FEATURE_NAMES = (
    "log_price",
    "log_liquidity",
    "log_market_cap",
    "log_volume_1h",
    "age_hours",
    "buys_1h",
    "sells_1h",
    "filter_severity",
    "grok_approved",
    "grok_feature_available",
)


def _number(value):
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _positive_log(value):
    number = _number(value)
    if number is None or number <= 0:
        return None
    return math.log(number)


def _read_json(path, default):
    source = Path(path)
    if not source.exists():
        return default
    try:
        value = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default
    return value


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


def _severity_value(value):
    return {
        "CLEAR": 0.0,
        "ELEVATED": 1.0,
        "UNVERIFIED": 2.0,
        "ELEVATED_AND_UNVERIFIED": 2.5,
        "CRITICAL": 3.0,
    }.get(str(value or "").upper(), 1.5)


def _joined_features(labels, filter_results, shadow_rows):
    filter_by_mint = {}
    for record in filter_results if isinstance(filter_results, list) else []:
        if isinstance(record, dict) and isinstance(record.get("mint"), str):
            filter_by_mint[record["mint"]] = record

    shadow_by_mint = {}
    for record in shadow_rows:
        mint = record.get("mint")
        if not isinstance(mint, str) or not mint:
            continue
        timestamp = record.get("observed_at")
        existing = shadow_by_mint.get(mint)
        if existing is None or (
            isinstance(timestamp, str)
            and timestamp < str(existing.get("observed_at") or "")
        ):
            shadow_by_mint[mint] = record

    rows = []
    seen = set()
    for label in labels if isinstance(labels, list) else []:
        if not isinstance(label, dict):
            continue
        mint = label.get("mint")
        if not isinstance(mint, str) or not mint or mint in seen:
            continue
        if label.get("label_status") != "LABELED":
            continue
        rug_label = label.get("label")
        if rug_label not in {"RUG", "NOT_RUG_BY_24H"}:
            continue
        baseline = label.get("baseline")
        if not isinstance(baseline, dict):
            continue

        filter_record = filter_by_mint.get(mint, {})
        assessment = filter_record.get("security_assessment")
        severity = (
            assessment.get("severity")
            if isinstance(assessment, dict)
            else None
        )
        shadow = shadow_by_mint.get(mint)
        grok_known = shadow is not None
        grok_approved = (
            1.0
            if shadow and (
                shadow.get("grok_decision") == "APPROVE"
                or shadow.get("actual_with_grok") == "TRADE_CANDIDATE"
            )
            else 0.0
        )

        features = {
            "log_price": _positive_log(baseline.get("price_usd")),
            "log_liquidity": _positive_log(baseline.get("liquidity_usd")),
            "log_market_cap": _positive_log(baseline.get("market_cap_usd")),
            "log_volume_1h": _positive_log(baseline.get("volume_1h_usd")),
            "age_hours": _number(baseline.get("age_hours")),
            "buys_1h": _number(baseline.get("buys_1h")),
            "sells_1h": _number(baseline.get("sells_1h")),
            "filter_severity": _severity_value(severity),
            "grok_approved": grok_approved,
            "grok_feature_available": 1.0 if grok_known else 0.0,
        }
        if any(value is not None and not math.isfinite(value) for value in features.values()):
            continue
        pessimistic_return = _number(label.get("pessimistic_net_return_pct"))
        seen.add(mint)
        rows.append({
            "mint": mint,
            "features": features,
            "rug_target": 1.0 if rug_label == "RUG" else 0.0,
            "return_target": pessimistic_return,
            "rug_label": rug_label,
            "return_horizon_hours": _number(label.get("return_horizon_hours")),
        })
    return rows


def build_dataset(labels_report, filter_results, shadow_rows):
    if not isinstance(labels_report, dict):
        raise ValueError("El informe BI de outcomes debe ser un objeto.")
    return _joined_features(
        labels_report.get("labels", []),
        filter_results,
        shadow_rows,
    )


def _split(rows):
    train = []
    test = []
    for row in rows:
        digest = hashlib.sha256(row["mint"].encode("utf-8")).digest()
        (test if digest[0] % 5 == 0 else train).append(row)
    if len(test) < 2 and len(rows) >= 5:
        ordered = sorted(rows, key=lambda item: item["mint"])
        test_count = max(2, len(ordered) // 5)
        test = ordered[:test_count]
        test_mints = {item["mint"] for item in test}
        train = [item for item in ordered if item["mint"] not in test_mints]
    return train, test


def _fit_scaler(rows):
    means = []
    scales = []
    medians = []
    for name in FEATURE_NAMES:
        values = [
            _number(row["features"].get(name))
            for row in rows
        ]
        values = [value for value in values if value is not None]
        if not values:
            values = [0.0]
        mean = sum(values) / len(values)
        variance = sum((value - mean) ** 2 for value in values) / len(values)
        scale = math.sqrt(variance) or 1.0
        means.append(mean)
        scales.append(scale)
        medians.append(mean)
    return means, scales, medians


def _vector(features, means, scales, medians):
    values = []
    for index, name in enumerate(FEATURE_NAMES):
        value = _number(features.get(name))
        if value is None:
            value = medians[index]
        values.append((value - means[index]) / scales[index])
    return [1.0] + values


def _dot(left, right):
    return sum(a * b for a, b in zip(left, right))


def _sigmoid(value):
    if value >= 35:
        return 1.0
    if value <= -35:
        return 0.0
    return 1.0 / (1.0 + math.exp(-value))


def _fit_logistic(train, test):
    labels = [row["rug_target"] for row in train]
    if len(set(labels)) < 2:
        return {
            "status": "INSUFFICIENT_CLASS_BALANCE",
            "training_mints": len(train),
            "test_mints": len(test),
        }

    means, scales, medians = _fit_scaler(train)
    x_train = [
        _vector(row["features"], means, scales, medians)
        for row in train
    ]
    y_train = labels
    weights = [0.0] * len(x_train[0])
    learning_rate = 0.08
    regularization = 0.02

    for _ in range(1200):
        gradients = [0.0] * len(weights)
        for vector, target in zip(x_train, y_train):
            error = _sigmoid(_dot(weights, vector)) - target
            for index, value in enumerate(vector):
                gradients[index] += error * value
        count = len(x_train)
        for index in range(len(weights)):
            gradient = gradients[index] / count
            if index:
                gradient += regularization * weights[index]
            weights[index] -= learning_rate * gradient

    probabilities = [
        _sigmoid(_dot(weights, _vector(row["features"], means, scales, medians)))
        for row in test
    ]
    targets = [row["rug_target"] for row in test]
    if not targets:
        return {
            "status": "INSUFFICIENT_OOS_SAMPLE",
            "training_mints": len(train),
            "test_mints": 0,
        }
    accuracy = sum(
        (probability >= 0.5) == bool(target)
        for probability, target in zip(probabilities, targets)
    ) / len(targets)
    brier = sum(
        (probability - target) ** 2
        for probability, target in zip(probabilities, targets)
    ) / len(targets)
    baseline_probability = sum(y_train) / len(y_train)
    baseline_brier = sum(
        (baseline_probability - target) ** 2 for target in targets
    ) / len(targets)

    positives = [p for p, y in zip(probabilities, targets) if y == 1.0]
    negatives = [p for p, y in zip(probabilities, targets) if y == 0.0]
    auc = None
    if positives and negatives:
        wins = sum(
            1.0 if pos > neg else 0.5 if pos == neg else 0.0
            for pos in positives for neg in negatives
        )
        auc = wins / (len(positives) * len(negatives))

    return {
        "status": "TRAINED_OFFLINE_NOT_PROMOTED",
        "algorithm": "L2_REGULARIZED_LOGISTIC_REGRESSION",
        "training_mints": len(train),
        "out_of_sample_mints": len(test),
        "out_of_sample_rug_rate": sum(targets) / len(targets),
        "accuracy": accuracy,
        "brier_score": brier,
        "baseline_brier_score": baseline_brier,
        "auc": auc,
        "out_of_sample_validation_passed": (
            len(test) >= 6
            and brier < baseline_brier
            and (auc is None or auc > 0.5)
        ),
        "feature_names": list(FEATURE_NAMES),
        "feature_means": means,
        "feature_scales": scales,
        "feature_medians": medians,
        "coefficients": weights,
        "promotion_eligible": False,
    }


def _fit_linear_return(rows):
    eligible = [row for row in rows if row["return_target"] is not None]
    train, test = _split(eligible)
    if len(eligible) < settings.BI_SIGNAL_MODEL_MIN_MINTS:
        return {
            "status": "INSUFFICIENT_SAMPLE",
            "independent_mints": len(eligible),
            "required_mints": settings.BI_SIGNAL_MODEL_MIN_MINTS,
        }
    if not test:
        return {
            "status": "INSUFFICIENT_OOS_SAMPLE",
            "training_mints": len(train),
            "test_mints": 0,
        }

    means, scales, medians = _fit_scaler(train)
    y_train = [row["return_target"] for row in train]
    y_mean = sum(y_train) / len(y_train)
    y_scale = math.sqrt(
        sum((value - y_mean) ** 2 for value in y_train) / len(y_train)
    ) or 1.0
    x_train = [
        _vector(row["features"], means, scales, medians)
        for row in train
    ]
    y_scaled = [(value - y_mean) / y_scale for value in y_train]
    weights = [0.0] * len(x_train[0])
    learning_rate = 0.035
    regularization = 0.05

    for _ in range(1600):
        gradients = [0.0] * len(weights)
        for vector, target in zip(x_train, y_scaled):
            error = _dot(weights, vector) - target
            for index, value in enumerate(vector):
                gradients[index] += error * value
        count = len(x_train)
        for index in range(len(weights)):
            gradient = gradients[index] / count
            if index:
                gradient += regularization * weights[index]
            weights[index] -= learning_rate * gradient

    predictions_scaled = [
        _dot(weights, _vector(row["features"], means, scales, medians))
        for row in test
    ]
    predictions = [
        y_mean + value * y_scale for value in predictions_scaled
    ]
    targets = [row["return_target"] for row in test]
    mae = sum(abs(a - b) for a, b in zip(predictions, targets)) / len(targets)
    baseline_mae = sum(
        abs(y_mean - target) for target in targets
    ) / len(targets)
    target_mean = sum(targets) / len(targets)
    total_variance = sum((value - target_mean) ** 2 for value in targets)
    residual = sum((actual - predicted) ** 2 for actual, predicted in zip(targets, predictions))
    r2 = (
        1.0 - residual / total_variance
        if total_variance > 0 else None
    )

    return {
        "status": "TRAINED_OFFLINE_NOT_PROMOTED",
        "algorithm": "L2_REGULARIZED_LINEAR_REGRESSION",
        "training_mints": len(train),
        "out_of_sample_mints": len(test),
        "out_of_sample_mae_return_pct": mae,
        "baseline_mae_return_pct": baseline_mae,
        "out_of_sample_r2": r2,
        "out_of_sample_validation_passed": (
            len(test) >= 6 and mae < baseline_mae
        ),
        "target_mean_return_pct": y_mean,
        "target_scale_return_pct": y_scale,
        "feature_names": list(FEATURE_NAMES),
        "feature_means": means,
        "feature_scales": scales,
        "feature_medians": medians,
        "coefficients_scaled": weights,
        "promotion_eligible": False,
    }


def train_models(rows):
    unique_mints = {row["mint"] for row in rows}
    if len(unique_mints) < settings.BI_SIGNAL_MODEL_MIN_MINTS:
        return {
            "status": "INSUFFICIENT_SAMPLE",
            "independent_mints": len(unique_mints),
            "required_mints": settings.BI_SIGNAL_MODEL_MIN_MINTS,
            "rug_model": {
                "status": "INSUFFICIENT_SAMPLE",
                "independent_mints": len(unique_mints),
            },
            "net_return_model": {
                "status": "INSUFFICIENT_SAMPLE",
                "independent_mints": sum(
                    row["return_target"] is not None for row in rows
                ),
            },
            "promotion_eligible": False,
        }

    train, test = _split(rows)
    rug_model = _fit_logistic(train, test)
    return_model = _fit_linear_return(rows)
    return {
        "status": "TRAINED_OFFLINE_NOT_PROMOTED",
        "independent_mints": len(unique_mints),
        "required_mints": settings.BI_SIGNAL_MODEL_MIN_MINTS,
        "rug_model": rug_model,
        "net_return_model": return_model,
        "out_of_sample_validation_passed": (
            rug_model.get("out_of_sample_validation_passed") is True
            or return_model.get("out_of_sample_validation_passed") is True
        ),
        "includes_grok_approval_feature": True,
        "hard_vetoes_remain_code": True,
        "activation": "NOT_CONNECTED_TO_OPERATIONAL_PIPELINE",
        "promotion_eligible": False,
        "trained_at": datetime.now(timezone.utc).isoformat(),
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


def main(*, labels_path=None, filter_path=None, shadow_path=None, output_path=None):
    if not settings.BI_SIGNAL_MODEL_ENABLED:
        return {"status": "DISABLED"}
    labels_report = _read_json(labels_path or LABELS_FILE, {})
    filter_results = _read_json(filter_path or FILTER_FILE, [])
    shadow_rows = _read_jsonl(shadow_path or SHADOW_FILE)
    rows = build_dataset(labels_report, filter_results, shadow_rows)
    result = train_models(rows)
    target = output_path or OUTPUT_FILE
    _atomic_write(target, result)
    return {
        "status": result["status"],
        "independent_mints": result.get("independent_mints", 0),
        "output": str(target),
        "promotion_eligible": False,
    }
