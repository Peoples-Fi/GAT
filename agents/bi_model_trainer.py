"""Offline BI model training; artifacts are never consumed by trading agents.

The trainer uses a small, deterministic logistic model implemented with the
Python standard library. It is intentionally independent of FILTER, RISK,
Grok, ranking, and execution.
"""
import json
import math
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from config import settings

LABELS_FILE = Path(settings.BI_OUTCOME_LABELS_FILE)
SHADOW_FILE = Path(settings.GAT_GROK_AB_SHADOW_FILE)
OUTPUT_FILE = Path(settings.BI_MODEL_OUTPUT_FILE)
FEATURE_NAMES = (
    "log_liquidity_usd",
    "log_market_cap_usd",
    "log_volume_1h_usd",
    "log_age_hours",
    "buy_sell_ratio",
    "grok_approved",
    "grok_signal_available",
)
MIN_VALIDATION_MINTS = 5
MAX_GROK_FEATURE_AGE_SECONDS = 3600.0


def _finite(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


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


def _read_json(path):
    source = Path(path)
    if not source.exists():
        return {}
    with source.open("r", encoding="utf-8") as handle:
        value = json.load(handle)
    return value if isinstance(value, dict) else {}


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


def _grok_features(shadow_rows):
    """First valid Grok decision after first market observation per mint."""
    result = {}
    for row in shadow_rows:
        if (
            row.get("event_type") != "GROK_AB_SHADOW_COMPARISON"
            or row.get("grok_cycle_id_valid") is not True
            or row.get("grok_status") != "COMPLETED"
        ):
            continue
        mint = row.get("mint")
        observed_at = _timestamp(row.get("observed_at"))
        grok_decision = row.get("grok_decision")
        if (
            not isinstance(mint, str) or not mint.strip()
            or observed_at is None
            or grok_decision not in {"APPROVE", "WATCH", "REJECT"}
        ):
            continue
        candidate = {
            "observed_at": observed_at,
            "grok_approved": 1.0 if grok_decision == "APPROVE" else 0.0,
        }
        previous = result.get(mint)
        if previous is None or observed_at < previous["observed_at"]:
            result[mint] = candidate
    return result


def _log_feature(value):
    number = _finite(value)
    if number is None or number < 0:
        return None
    return math.log1p(number)


def _make_sample(label, grok_by_mint):
    mint = label.get("mint")
    baseline = label.get("baseline")
    if not isinstance(mint, str) or not mint.strip() or not isinstance(baseline, dict):
        return None
    observed_at = _timestamp(baseline.get("observed_at"))
    if observed_at is None:
        return None

    grok = grok_by_mint.get(mint)
    grok_available = False
    grok_approved = 0.0
    if grok is not None:
        delta = (grok["observed_at"] - observed_at).total_seconds()
        if -60.0 <= delta <= MAX_GROK_FEATURE_AGE_SECONDS:
            grok_available = True
            grok_approved = grok["grok_approved"]

    buys = _finite(baseline.get("buys_1h"))
    sells = _finite(baseline.get("sells_1h"))
    ratio = None
    if buys is not None and sells is not None and buys >= 0 and sells >= 0:
        ratio = (buys + 1.0) / (sells + 1.0)

    features = {
        "log_liquidity_usd": _log_feature(baseline.get("liquidity_usd")),
        "log_market_cap_usd": _log_feature(baseline.get("market_cap_usd")),
        "log_volume_1h_usd": _log_feature(baseline.get("volume_1h_usd")),
        "log_age_hours": _log_feature(baseline.get("age_hours")),
        "buy_sell_ratio": ratio,
        "grok_approved": grok_approved,
        "grok_signal_available": 1.0 if grok_available else 0.0,
    }
    label_value = label.get("label")
    if label.get("label_status") != "LABELED" or label_value not in {
        "RUG", "NOT_RUG_BY_24H"
    }:
        return None
    net_return = _finite(label.get("pessimistic_net_return_pct"))
    return {
        "mint": mint,
        "observed_at": observed_at,
        "features": features,
        "rug_target": 1.0 if label_value == "RUG" else 0.0,
        "net_return_target": (
            max(-100.0, min(300.0, net_return))
            if net_return is not None else None
        ),
    }


def _fit_scaler(rows):
    medians = {}
    means = {}
    scales = {}
    for name in FEATURE_NAMES:
        values = sorted(
            row["features"][name]
            for row in rows
            if row["features"].get(name) is not None
            and math.isfinite(row["features"][name])
        )
        if not values:
            medians[name] = 0.0
        elif len(values) % 2:
            medians[name] = values[len(values) // 2]
        else:
            medians[name] = (
                values[len(values) // 2 - 1] + values[len(values) // 2]
            ) / 2.0
        imputed = [
            row["features"].get(name)
            if row["features"].get(name) is not None
            else medians[name]
            for row in rows
        ]
        mean = sum(imputed) / len(imputed)
        variance = sum((value - mean) ** 2 for value in imputed) / len(imputed)
        means[name] = mean
        scales[name] = math.sqrt(variance) or 1.0
    return {"medians": medians, "means": means, "scales": scales}


def _vector(row, scaler):
    values = []
    for name in FEATURE_NAMES:
        value = row["features"].get(name)
        if value is None or not math.isfinite(value):
            value = scaler["medians"][name]
        values.append(
            (value - scaler["means"][name]) / scaler["scales"][name]
        )
    return values


def _sigmoid(value):
    value = max(-35.0, min(35.0, value))
    return 1.0 / (1.0 + math.exp(-value))


def _fit_logistic(train_rows, scaler, *, epochs=1800, learning_rate=0.035, l2=0.02):
    weights = [0.0] * len(FEATURE_NAMES)
    intercept = 0.0
    vectors = [(_vector(row, scaler), row["rug_target"]) for row in train_rows]
    count = float(len(vectors))
    for _ in range(epochs):
        grad_w = [0.0] * len(weights)
        grad_b = 0.0
        for vector, target in vectors:
            prediction = _sigmoid(
                intercept + sum(w * x for w, x in zip(weights, vector))
            )
            error = prediction - target
            grad_b += error
            for index, value in enumerate(vector):
                grad_w[index] += error * value
        intercept -= learning_rate * grad_b / count
        for index in range(len(weights)):
            gradient = grad_w[index] / count + l2 * weights[index]
            weights[index] -= learning_rate * gradient
    return {"weights": weights, "intercept": intercept}


def _predict_probability(row, scaler, model):
    vector = _vector(row, scaler)
    return _sigmoid(
        model["intercept"]
        + sum(weight * value for weight, value in zip(model["weights"], vector))
    )


def _fit_return_model(
    train_rows, scaler, *, epochs=1800, learning_rate=0.015, l2=0.05
):
    rows = [
        row for row in train_rows if row["net_return_target"] is not None
    ]
    if len(rows) < settings.BI_MODEL_MIN_TRAIN_MINTS:
        return None
    targets = [row["net_return_target"] for row in rows]
    target_mean = sum(targets) / len(targets)
    target_variance = sum(
        (value - target_mean) ** 2 for value in targets
    ) / len(targets)
    target_scale = math.sqrt(target_variance) or 1.0
    weights = [0.0] * len(FEATURE_NAMES)
    intercept = 0.0
    vectors = [
        (
            _vector(row, scaler),
            (row["net_return_target"] - target_mean) / target_scale,
        )
        for row in rows
    ]
    count = float(len(vectors))
    for _ in range(epochs):
        grad_w = [0.0] * len(weights)
        grad_b = 0.0
        for vector, target in vectors:
            prediction = intercept + sum(
                w * x for w, x in zip(weights, vector)
            )
            error = prediction - target
            grad_b += error
            for index, value in enumerate(vector):
                grad_w[index] += error * value
        intercept -= learning_rate * grad_b / count
        for index in range(len(weights)):
            weights[index] -= learning_rate * (
                grad_w[index] / count + l2 * weights[index]
            )
    return {
        "weights": weights,
        "intercept": intercept,
        "target_mean": target_mean,
        "target_scale": target_scale,
        "training_mints": len(rows),
    }


def _predict_return(row, scaler, model):
    normalized = model["intercept"] + sum(
        weight * value
        for weight, value in zip(model["weights"], _vector(row, scaler))
    )
    return max(
        -100.0,
        min(300.0, model["target_mean"] + normalized * model["target_scale"]),
    )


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


def build_report(labels_report, shadow_rows, *, now=None):
    if not isinstance(labels_report, dict):
        labels_report = {}
    grok_by_mint = _grok_features(
        shadow_rows if isinstance(shadow_rows, list) else []
    )
    samples_by_mint = {}
    for label in labels_report.get("labels", []):
        if not isinstance(label, dict):
            continue
        sample = _make_sample(label, grok_by_mint)
        if sample is not None:
            previous = samples_by_mint.get(sample["mint"])
            if previous is None or sample["observed_at"] < previous["observed_at"]:
                samples_by_mint[sample["mint"]] = sample
    samples = sorted(
        samples_by_mint.values(),
        key=lambda item: (item["observed_at"], item["mint"]),
    )
    minimum = max(30, int(settings.BI_MODEL_MIN_TRAIN_MINTS))
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        raise ValueError("now debe incluir zona horaria.")
    current = current.astimezone(timezone.utc)

    base = {
        "schema_version": 1,
        "generated_at": current.isoformat(),
        "mode": "OFFLINE_SHADOW_ONLY",
        "training_data": {
            "independent_labeled_mints": len(samples),
            "rug_mints": sum(row["rug_target"] == 1.0 for row in samples),
            "not_rug_mints": sum(row["rug_target"] == 0.0 for row in samples),
            "grok_feature_available_mints": sum(
                row["features"]["grok_signal_available"] == 1.0
                for row in samples
            ),
            "minimum_training_mints": minimum,
            "chronological_holdout_fraction": 0.20,
        },
        "features": list(FEATURE_NAMES),
        "operationally_enabled": False,
        "execution_authorized": False,
        "filter_or_risk_overrides": False,
    }
    if len(samples) < minimum + MIN_VALIDATION_MINTS:
        return {
            **base,
            "status": "WAITING_FOR_INDEPENDENT_SAMPLE",
            "required_total_mints": minimum + MIN_VALIDATION_MINTS,
            "additional_mints_required": max(
                0, minimum + MIN_VALIDATION_MINTS - len(samples)
            ),
            "model": None,
            "validation": None,
        }

    split = max(minimum, int(math.floor(len(samples) * 0.8)))
    if len(samples) - split < MIN_VALIDATION_MINTS:
        split = len(samples) - MIN_VALIDATION_MINTS
    train_rows, validation_rows = samples[:split], samples[split:]
    class_counts = {
        "RUG": sum(row["rug_target"] == 1.0 for row in train_rows),
        "NOT_RUG_BY_24H": sum(row["rug_target"] == 0.0 for row in train_rows),
    }
    if not all(class_counts.values()):
        return {
            **base,
            "status": "WAITING_FOR_BOTH_CLASSES",
            "training_class_counts": class_counts,
            "model": None,
            "validation": None,
        }
    validation_counts = {
        "RUG": sum(row["rug_target"] == 1.0 for row in validation_rows),
        "NOT_RUG_BY_24H": sum(
            row["rug_target"] == 0.0 for row in validation_rows
        ),
    }
    scaler = _fit_scaler(train_rows)
    classifier = _fit_logistic(train_rows, scaler)
    predictions = [
        {
            "mint": row["mint"],
            "observed_at": row["observed_at"].isoformat(),
            "actual_rug": bool(row["rug_target"]),
            "predicted_rug_probability": _predict_probability(
                row, scaler, classifier
            ),
        }
        for row in validation_rows
    ]
    brier = sum(
        (
            item["predicted_rug_probability"]
            - float(item["actual_rug"])
        ) ** 2
        for item in predictions
    ) / len(predictions)
    prevalence = sum(row["rug_target"] for row in train_rows) / len(train_rows)
    baseline_brier = sum(
        (prevalence - row["rug_target"]) ** 2 for row in validation_rows
    ) / len(validation_rows)

    return_model = _fit_return_model(train_rows, scaler)
    return_predictions = []
    return_mae = None
    if return_model is not None:
        eligible = [
            row for row in validation_rows
            if row["net_return_target"] is not None
        ]
        return_predictions = [
            {
                "mint": row["mint"],
                "actual_pessimistic_net_return_pct": row["net_return_target"],
                "predicted_pessimistic_net_return_pct": _predict_return(
                    row, scaler, return_model
                ),
            }
            for row in eligible
        ]
        if len(return_predictions) >= MIN_VALIDATION_MINTS:
            return_mae = sum(
                abs(
                    item["predicted_pessimistic_net_return_pct"]
                    - item["actual_pessimistic_net_return_pct"]
                )
                for item in return_predictions
            ) / len(return_predictions)

    return {
        **base,
        "status": "TRAINED_SHADOW_ONLY",
        "split": {
            "training_mints": len(train_rows),
            "validation_mints": len(validation_rows),
            "training_class_counts": class_counts,
            "validation_class_counts": validation_counts,
            "cutoff_at": validation_rows[0]["observed_at"].isoformat(),
            "temporal_order": "TRAINING_BEFORE_VALIDATION",
        },
        "model": {
            "algorithm": "STANDARD_LIBRARY_LOGISTIC_REGRESSION_L2",
            "feature_names": list(FEATURE_NAMES),
            "scaler": scaler,
            "rug_classifier": classifier,
            "net_return_regressor": return_model,
            "model_scope": "RESEARCH_ONLY_NOT_LOADED_BY_PIPELINE",
        },
        "validation": {
            "rug_probability_brier_score": brier,
            "training_prevalence_baseline_brier_score": baseline_brier,
            "rug_probability_predictions": predictions,
            "net_return_prediction_mae_pct": return_mae,
            "net_return_predictions": return_predictions,
            "metrics_are_descriptive_not_proof_of_predictive_edge": True,
        },
        "limitations": [
            "One row per independent mint; source cohorts are not duplicated.",
            "Chronological holdout; no random split or future observations in training.",
            "Grok approval is included only when the A/B journal has a valid completed cycle near first market observation.",
            "Missing Grok decisions are represented by an availability indicator, not treated as approval.",
            "The model is observational and cannot override FILTER, RISK, Grok, ranking, or execution.",
            "Small samples, changing market regimes, label definitions, and selection bias can invalidate apparent performance.",
        ],
    }


def main(*, labels_path=None, shadow_path=None, output_path=None, now=None):
    if not settings.BI_MODEL_TRAINING_ENABLED:
        return {"status": "DISABLED", "independent_labeled_mints": 0}
    labels = _read_json(labels_path or LABELS_FILE)
    shadow = _read_jsonl(shadow_path or SHADOW_FILE)
    report = build_report(labels, shadow, now=now)
    _atomic_json(output_path or OUTPUT_FILE, report)
    return {
        "status": report["status"],
        "independent_labeled_mints": report["training_data"]["independent_labeled_mints"],
        "required_total_mints": report.get("required_total_mints"),
        "output": str(output_path or OUTPUT_FILE),
    }
