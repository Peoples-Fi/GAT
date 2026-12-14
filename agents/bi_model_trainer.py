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

from agents import bi_outcome_labels
from config import settings

LABELS_FILE = Path(settings.BI_OUTCOME_LABELS_FILE)
SHADOW_FILE = Path(settings.GAT_GROK_AB_SHADOW_FILE)
OBSERVATIONS_FILE = Path(settings.DATA_DIR) / "market_observations.jsonl"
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
    """Return valid, explicit Grok decisions in chronological order per mint."""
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
        result.setdefault(mint, []).append({
            "observed_at": observed_at,
            "grok_decision": grok_decision,
            "grok_approved": 1.0 if grok_decision == "APPROVE" else 0.0,
        })
    for rows in result.values():
        rows.sort(key=lambda item: item["observed_at"])
    return result


def _market_observations_by_mint(observations, *, now):
    result = {}
    for row in observations if isinstance(observations, list) else []:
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
        item["observed_at"] = observed_at
        result.setdefault(mint, []).append(item)
    for rows in result.values():
        rows.sort(key=lambda item: item["observed_at"])
    return result


def _log_feature(value):
    number = _finite(value)
    if number is None or number < 0:
        return None
    return math.log1p(number)


def _make_sample(label, grok_candidates, market_by_mint, *, now):
    """Build both features and outcomes from the information time of Grok's verdict."""
    mint = label.get("mint")
    original_baseline = label.get("baseline")
    if (
        not isinstance(mint, str) or not mint.strip()
        or not isinstance(original_baseline, dict)
    ):
        return None
    first_observation_at = _timestamp(original_baseline.get("observed_at"))
    if first_observation_at is None:
        return None

    sources = label.get("discovery_sources", [])
    if not isinstance(sources, list):
        sources = []
    observations = market_by_mint.get(mint, [])
    if not observations:
        return None

    prior_rug_at = _timestamp(label.get("rug_event_at"))
    for grok in grok_candidates:
        decision_at = grok["observed_at"]
        if decision_at < first_observation_at or (
            prior_rug_at is not None and prior_rug_at <= decision_at
        ):
            continue

        available = [
            row for row in observations
            if row["observed_at"] <= decision_at
        ]
        if not available:
            continue
        market_anchor = available[-1]
        staleness = (
            decision_at - market_anchor["observed_at"]
        ).total_seconds()
        if staleness < 0 or staleness > settings.BI_MODEL_MAX_ANCHOR_STALENESS_SECONDS:
            continue

        pair_address = market_anchor.get("pair_address")
        if not isinstance(pair_address, str) or not pair_address.strip():
            continue
        anchor_price = _finite(market_anchor.get("price_usd"))
        anchor_liquidity = _finite(market_anchor.get("liquidity_usd"))
        if (
            anchor_price is None or anchor_price <= 0
            or anchor_liquidity is None or anchor_liquidity <= 0
        ):
            continue

        baseline = {
            "observed_at": decision_at,
            "source": "GROK_DECISION_MARKET_ANCHOR",
            "price_usd": anchor_price,
            "liquidity_usd": anchor_liquidity,
            "market_cap_usd": _finite(market_anchor.get("market_cap_usd")),
            "volume_1h_usd": _finite(market_anchor.get("volume_1h_usd")),
            "age_hours": _finite(market_anchor.get("age_hours")),
            "buys_1h": _finite(market_anchor.get("buys_1h")),
            "sells_1h": _finite(market_anchor.get("sells_1h")),
        }
        path = [baseline]
        for row in observations:
            if row["observed_at"] <= decision_at:
                continue
            if row.get("pair_address") != pair_address:
                continue
            path.append({
                "observed_at": row["observed_at"],
                "source": row.get("source", "dexscreener"),
                "price_usd": _finite(row.get("price_usd")),
                "liquidity_usd": _finite(row.get("liquidity_usd")),
                "market_cap_usd": _finite(row.get("market_cap_usd")),
                "volume_1h_usd": _finite(row.get("volume_1h_usd")),
                "age_hours": _finite(row.get("age_hours")),
                "buys_1h": _finite(row.get("buys_1h")),
                "sells_1h": _finite(row.get("sells_1h")),
            })

        outcome = bi_outcome_labels._label_mint(
            mint,
            path,
            set(source for source in sources if isinstance(source, str)),
            now=now,
            horizon_hours=settings.BI_RUG_HORIZON_HOURS,
            price_drop_pct=settings.BI_RUG_PRICE_DROP_PCT,
            liquidity_drop_pct=settings.BI_RUG_LIQUIDITY_DROP_PCT,
            max_gap_seconds=settings.BI_RUG_MAX_OBSERVATION_GAP_SECONDS,
        )
        label_value = outcome.get("label")
        if outcome.get("label_status") != "LABELED" or label_value not in {
            "RUG", "NOT_RUG_BY_24H"
        }:
            continue

        buys = baseline["buys_1h"]
        sells = baseline["sells_1h"]
        ratio = None
        if buys is not None and sells is not None and buys >= 0 and sells >= 0:
            ratio = (buys + 1.0) / (sells + 1.0)
        return {
            "mint": mint,
            "observed_at": decision_at,
            "features": {
                "log_liquidity_usd": _log_feature(baseline["liquidity_usd"]),
                "log_market_cap_usd": _log_feature(baseline["market_cap_usd"]),
                "log_volume_1h_usd": _log_feature(baseline["volume_1h_usd"]),
                "log_age_hours": _log_feature(baseline["age_hours"]),
                "buy_sell_ratio": ratio,
                "grok_approved": grok["grok_approved"],
                "grok_signal_available": 1.0,
            },
            "rug_target": 1.0 if label_value == "RUG" else 0.0,
            "net_return_target": (
                max(-100.0, min(300.0, _finite(
                    outcome.get("pessimistic_net_return_pct")
                )))
                if _finite(outcome.get("pessimistic_net_return_pct")) is not None
                else None
            ),
            "market_anchor_staleness_seconds": staleness,
            "market_pair_address": pair_address,
        }
    return None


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


def build_report(
    labels_report, shadow_rows, market_observations=None, *, now=None
):
    if not isinstance(labels_report, dict):
        labels_report = {}
    minimum = max(30, int(settings.BI_MODEL_MIN_TRAIN_MINTS))
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        raise ValueError("now debe incluir zona horaria.")
    current = current.astimezone(timezone.utc)

    grok_by_mint = _grok_features(
        shadow_rows if isinstance(shadow_rows, list) else []
    )
    market_by_mint = _market_observations_by_mint(
        market_observations if isinstance(market_observations, list) else [],
        now=current,
    )
    samples_by_mint = {}
    for label in labels_report.get("labels", []):
        if not isinstance(label, dict):
            continue
        mint = label.get("mint")
        candidates = grok_by_mint.get(mint, [])
        sample = _make_sample(
            label, candidates, market_by_mint, now=current
        )
        if sample is not None:
            previous = samples_by_mint.get(sample["mint"])
            if previous is None or sample["observed_at"] < previous["observed_at"]:
                samples_by_mint[sample["mint"]] = sample
    samples = sorted(
        samples_by_mint.values(),
        key=lambda item: (item["observed_at"], item["mint"]),
    )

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
            "market_observations_aligned_to_grok_time": True,
            "maximum_market_anchor_staleness_seconds": (
                settings.BI_MODEL_MAX_ANCHOR_STALENESS_SECONDS
            ),
            "outcome_horizon_hours_from_grok_decision": (
                settings.BI_RUG_HORIZON_HOURS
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
            "One sample per mint is anchored at the explicit Grok decision timestamp; market features use only the latest same-pool observation already received at that time.",
            "The market anchor must be no older than the configured staleness limit; the 24-hour rug and net-return outcomes are recomputed from the Grok decision time.",
            "Mints whose Phase 1 rug event occurred before the Grok decision are excluded to prevent post-outcome approval leakage.",
            "The model is observational and cannot override FILTER, RISK, Grok, ranking, or execution.",
            "Small samples, changing market regimes, label definitions, and selection bias can invalidate apparent performance.",
        ],
    }


def main(*, labels_path=None, shadow_path=None, output_path=None, now=None):
    if not settings.BI_MODEL_TRAINING_ENABLED:
        return {"status": "DISABLED", "independent_labeled_mints": 0}
    labels = _read_json(labels_path or LABELS_FILE)
    shadow = _read_jsonl(shadow_path or SHADOW_FILE)
    observations = _read_jsonl(OBSERVATIONS_FILE)
    report = build_report(
        labels, shadow, observations, now=now
    )
    _atomic_json(output_path or OUTPUT_FILE, report)
    return {
        "status": report["status"],
        "independent_labeled_mints": report["training_data"]["independent_labeled_mints"],
        "required_total_mints": report.get("required_total_mints"),
        "output": str(output_path or OUTPUT_FILE),
    }
