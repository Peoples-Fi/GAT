"""Versioned adaptive strategy laboratory.

Manages strategy profiles and challenger experiments.
It does not execute trades, approve tokens, or modify risk guardrails.
"""

import copy
import fcntl
import json
import math
import os
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from config import settings


SCHEMA_VERSION = 1
DEFAULT_STRATEGY_LAB_FILE = settings.DATA_DIR / "strategy_lab.json"

REQUIRED_GATES = (
    "BACKTEST",
    "SHADOW",
    "PAPER_COMPARISON",
    "ROBUSTNESS",
)

METRIC_FIELDS = {
    "net_pnl_usd",
    "max_drawdown_pct",
    "expectancy_usd",
    "win_rate_pct",
    "trade_count",
    "fees_usd",
    "slippage_usd",
}

BASELINE_PROFILE = {
    "scout": {
        "strategies": {
            "EARLY-STAGE": {
                "min_age_hours": 0.25,
                "max_age_hours": 24.0,
                "min_liquidity_usd": 15000.0,
                "min_volume_1h_usd": 25000.0,
                "min_market_cap_usd": 25000.0,
                "max_market_cap_usd": 300000.0,
                "min_price_change_1h": -60.0,
                "max_price_change_1h": 250.0,
            },
            "ESTABLISHED": {
                "min_age_hours": 6.0,
                "max_age_hours": 720.0,
                "min_liquidity_usd": 40000.0,
                "min_volume_1h_usd": 50000.0,
                "min_market_cap_usd": 300000.0,
                "max_market_cap_usd": 20000000.0,
                "min_price_change_1h": -35.0,
                "max_price_change_1h": 80.0,
            },
        },
        "score_weights": {
            "liquidity": 30.0,
            "volume": 25.0,
            "age": 15.0,
            "stability": 15.0,
            "balance": 15.0,
        },
        "score_scales": {
            "liquidity_target_usd": 100000.0,
            "volume_target_usd": 250000.0,
            "age_target_hours": 24.0,
            "stability_change_pct": 20.0,
        },
        "watchlist": {
            "near_min_ratio": 0.70,
            "market_cap_min_ratio": 0.70,
            "market_cap_max_multiplier": 1.30,
            "price_change_margin_pct": 20.0,
        },
    },
    "analyst": {
        "weights": {
            "scout_score": 30.0,
            "liquidity": 25.0,
            "volume": 25.0,
            "market_cap": 10.0,
            "age": 10.0,
        },
        "classification": {
            "strong_min_score": 80.0,
            "moderate_min_score": 60.0,
        },
    },
}

PROFILE_PARAMETER_RANGES = {
    "age": (0.0, 8760.0),
    "usd": (0.0, 1_000_000_000_000_000.0),
    "price_change": (-100.0, 100_000.0),
    "weight": (0.0, 100.0),
    "scale": (0.000001, 1_000_000_000_000_000.0),
    "ratio": (0.000001, 1.0),
    "multiplier": (1.0, 100.0),
    "margin": (0.0, 100_000.0),
    "score": (0.0, 100.0),
}

HISTORY_FIELDS = {
    "version",
    "profile",
    "source",
    "reason",
    "created_at",
    "action",
    "challenger_id",
    "comparison_id",
}

CHALLENGER_FIELDS = {
    "challenger_id",
    "base_version",
    "profile",
    "changes",
    "source",
    "reason",
    "created_at",
    "status",
    "status_updated_at",
    "status_reason",
    "evaluation",
}

EVALUATION_FIELDS = {
    "comparison_id",
    "evaluated_at",
    "baseline_version",
    "sample_count",
    "costs_included",
    "gates",
    "baseline_metrics",
    "challenger_metrics",
    "passed",
}


class StrategyLabError(ValueError):
    """Invalid strategy profile, challenger, or comparison."""


def _now():
    return datetime.now(timezone.utc).isoformat()


def _timestamp(value, field):
    if not isinstance(value, str) or not value.strip():
        raise StrategyLabError(f"{field} debe ser una fecha ISO 8601.")

    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise StrategyLabError(f"{field} no es una fecha ISO 8601.") from None

    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise StrategyLabError(f"{field} requiere zona horaria.")

    return value


def _text(value, field, maximum=2000):
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > maximum
    ):
        raise StrategyLabError(f"{field} no es válido.")
    return value.strip()


def _number(value, field, low, high):
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
    ):
        raise StrategyLabError(f"{field} debe ser un número finito.")

    if value < low or value > high:
        raise StrategyLabError(
            f"{field} debe estar entre {low} y {high}."
        )

    return value


def _exact_keys(document, expected, field):
    if not isinstance(document, dict) or set(document) != set(expected):
        raise StrategyLabError(f"Estructura inválida: {field}.")


def _validate_weights(weights, expected, field):
    _exact_keys(weights, expected, field)

    values = [
        _number(weights[key], f"{field}.{key}", 0.0, 100.0)
        for key in expected
    ]

    if not math.isclose(sum(values), 100.0, rel_tol=0, abs_tol=0.000001):
        raise StrategyLabError(
            f"Los pesos de {field} deben sumar exactamente 100."
        )


def validate_profile(profile):
    """Validate all strategy parameters without including risk controls."""
    _exact_keys(profile, {"scout", "analyst"}, "profile")

    scout = profile["scout"]
    analyst = profile["analyst"]

    _exact_keys(
        scout,
        {"strategies", "score_weights", "score_scales", "watchlist"},
        "scout",
    )
    _exact_keys(
        scout["strategies"],
        {"EARLY-STAGE", "ESTABLISHED"},
        "scout.strategies",
    )

    strategy_fields = {
        "min_age_hours",
        "max_age_hours",
        "min_liquidity_usd",
        "min_volume_1h_usd",
        "min_market_cap_usd",
        "max_market_cap_usd",
        "min_price_change_1h",
        "max_price_change_1h",
    }

    for strategy_name, rules in scout["strategies"].items():
        prefix = f"scout.strategies.{strategy_name}"
        _exact_keys(rules, strategy_fields, prefix)

        _number(
            rules["min_age_hours"],
            f"{prefix}.min_age_hours",
            *PROFILE_PARAMETER_RANGES["age"],
        )
        _number(
            rules["max_age_hours"],
            f"{prefix}.max_age_hours",
            *PROFILE_PARAMETER_RANGES["age"],
        )
        _number(
            rules["min_liquidity_usd"],
            f"{prefix}.min_liquidity_usd",
            *PROFILE_PARAMETER_RANGES["usd"],
        )
        _number(
            rules["min_volume_1h_usd"],
            f"{prefix}.min_volume_1h_usd",
            *PROFILE_PARAMETER_RANGES["usd"],
        )
        _number(
            rules["min_market_cap_usd"],
            f"{prefix}.min_market_cap_usd",
            *PROFILE_PARAMETER_RANGES["usd"],
        )
        _number(
            rules["max_market_cap_usd"],
            f"{prefix}.max_market_cap_usd",
            *PROFILE_PARAMETER_RANGES["usd"],
        )
        _number(
            rules["min_price_change_1h"],
            f"{prefix}.min_price_change_1h",
            *PROFILE_PARAMETER_RANGES["price_change"],
        )
        _number(
            rules["max_price_change_1h"],
            f"{prefix}.max_price_change_1h",
            *PROFILE_PARAMETER_RANGES["price_change"],
        )

        if rules["min_age_hours"] >= rules["max_age_hours"]:
            raise StrategyLabError(
                f"{prefix}: min_age_hours debe ser menor que max_age_hours."
            )

        if rules["min_market_cap_usd"] >= rules["max_market_cap_usd"]:
            raise StrategyLabError(
                f"{prefix}: rango de market cap inválido."
            )

        if (
            rules["min_price_change_1h"]
            >= rules["max_price_change_1h"]
        ):
            raise StrategyLabError(
                f"{prefix}: rango de variación de precio inválido."
            )

    _validate_weights(
        scout["score_weights"],
        {"liquidity", "volume", "age", "stability", "balance"},
        "scout.score_weights",
    )

    _exact_keys(
        scout["score_scales"],
        {
            "liquidity_target_usd",
            "volume_target_usd",
            "age_target_hours",
            "stability_change_pct",
        },
        "scout.score_scales",
    )

    for key in ("liquidity_target_usd", "volume_target_usd"):
        _number(
            scout["score_scales"][key],
            f"scout.score_scales.{key}",
            *PROFILE_PARAMETER_RANGES["scale"],
        )

    _number(
        scout["score_scales"]["age_target_hours"],
        "scout.score_scales.age_target_hours",
        0.000001,
        8760.0,
    )
    _number(
        scout["score_scales"]["stability_change_pct"],
        "scout.score_scales.stability_change_pct",
        *PROFILE_PARAMETER_RANGES["scale"],
    )

    _exact_keys(
        scout["watchlist"],
        {
            "near_min_ratio",
            "market_cap_min_ratio",
            "market_cap_max_multiplier",
            "price_change_margin_pct",
        },
        "scout.watchlist",
    )

    _number(
        scout["watchlist"]["near_min_ratio"],
        "scout.watchlist.near_min_ratio",
        *PROFILE_PARAMETER_RANGES["ratio"],
    )
    _number(
        scout["watchlist"]["market_cap_min_ratio"],
        "scout.watchlist.market_cap_min_ratio",
        *PROFILE_PARAMETER_RANGES["ratio"],
    )
    _number(
        scout["watchlist"]["market_cap_max_multiplier"],
        "scout.watchlist.market_cap_max_multiplier",
        *PROFILE_PARAMETER_RANGES["multiplier"],
    )
    _number(
        scout["watchlist"]["price_change_margin_pct"],
        "scout.watchlist.price_change_margin_pct",
        *PROFILE_PARAMETER_RANGES["margin"],
    )

    _exact_keys(analyst, {"weights", "classification"}, "analyst")
    _validate_weights(
        analyst["weights"],
        {"scout_score", "liquidity", "volume", "market_cap", "age"},
        "analyst.weights",
    )

    _exact_keys(
        analyst["classification"],
        {"strong_min_score", "moderate_min_score"},
        "analyst.classification",
    )

    strong = _number(
        analyst["classification"]["strong_min_score"],
        "analyst.classification.strong_min_score",
        *PROFILE_PARAMETER_RANGES["score"],
    )
    moderate = _number(
        analyst["classification"]["moderate_min_score"],
        "analyst.classification.moderate_min_score",
        *PROFILE_PARAMETER_RANGES["score"],
    )

    if strong <= moderate:
        raise StrategyLabError(
            "strong_min_score debe superar moderate_min_score."
        )

    return copy.deepcopy(profile)


def _flatten(value, prefix=""):
    result = {}

    for key, item in value.items():
        path = f"{prefix}.{key}" if prefix else key

        if isinstance(item, dict):
            result.update(_flatten(item, path))
        else:
            result[path] = item

    return result


def _set_path(profile, dotted_path, value):
    parts = dotted_path.split(".")

    if len(parts) < 2 or any(not part for part in parts):
        raise StrategyLabError(
            f"Ruta de parámetro no válida: {dotted_path}"
        )

    current = profile

    for part in parts[:-1]:
        if not isinstance(current, dict) or part not in current:
            raise StrategyLabError(
                f"Parámetro no autorizado: {dotted_path}"
            )
        current = current[part]

    leaf = parts[-1]

    if not isinstance(current, dict) or leaf not in current:
        raise StrategyLabError(
            f"Parámetro no autorizado: {dotted_path}"
        )

    current[leaf] = value


def _apply_changes(profile, changes):
    if not isinstance(changes, dict) or not changes:
        raise StrategyLabError("El challenger debe incluir cambios.")

    if len(changes) > 40:
        raise StrategyLabError("Demasiados cambios en un challenger.")

    updated = copy.deepcopy(profile)
    available = _flatten(updated)

    for path, value in changes.items():
        if not isinstance(path, str) or path not in available:
            raise StrategyLabError(
                f"Parámetro no autorizado: {path}"
            )

        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
        ):
            raise StrategyLabError(
                f"El nuevo valor de {path} debe ser numérico y finito."
            )

        _set_path(updated, path, value)

    return validate_profile(updated)


# Catálogo estable de rutas modificables por Grok.
SUPPORTED_STRATEGY_PARAMETER_PATHS = tuple(
    sorted(_flatten(BASELINE_PROFILE))
)


def apply_strategy_changes(profile, changes):
    """Devuelve un perfil challenger validado sin guardarlo ni activarlo."""
    return _apply_changes(profile, changes)


def parameter_catalog(profile=None):
    """Return the currently supported, modifiable strategy parameters."""
    current = validate_profile(
        copy.deepcopy(BASELINE_PROFILE if profile is None else profile)
    )
    flattened = _flatten(current)
    catalog = []

    for path, value in sorted(flattened.items()):
        if path.startswith("scout.strategies."):
            owner = "SCOUT / ANALYST"
            category = "market_qualification"
        elif path.startswith("scout.score_weights."):
            owner = "SCOUT"
            category = "scout_scoring"
        elif path.startswith("scout.score_scales."):
            owner = "SCOUT"
            category = "scout_scoring"
        elif path.startswith("scout.watchlist."):
            owner = "SCOUT"
            category = "watchlist"
        elif path.startswith("analyst.weights."):
            owner = "ANALYST"
            category = "opportunity_scoring"
        else:
            owner = "ANALYST"
            category = "opportunity_classification"

        if path.endswith("_usd"):
            unit = "USD"
        elif path.endswith("_hours"):
            unit = "hours"
        elif "price_change" in path or path.endswith("_pct"):
            unit = "percent"
        elif "multiplier" in path or "ratio" in path:
            unit = "ratio"
        else:
            unit = "points"

        catalog.append({
            "path": path,
            "value": value,
            "owner": owner,
            "category": category,
            "unit": unit,
            "modifiable": True,
        })

    return catalog


def default_document():
    profile = validate_profile(BASELINE_PROFILE)
    timestamp = _now()

    return {
        "schema_version": SCHEMA_VERSION,
        "active_version": 0,
        "active_profile": copy.deepcopy(profile),
        "challengers": [],
        "history": [{
            "version": 0,
            "profile": copy.deepcopy(profile),
            "source": "baseline",
            "reason": "Perfil estratégico inicial",
            "created_at": timestamp,
            "action": "baseline",
            "challenger_id": None,
            "comparison_id": None,
        }],
    }


def _validate_metrics(metrics, field):
    _exact_keys(metrics, METRIC_FIELDS, field)

    for key in (
        "net_pnl_usd",
        "expectancy_usd",
        "fees_usd",
        "slippage_usd",
    ):
        _number(metrics[key], f"{field}.{key}", -1e15, 1e15)

    _number(
        metrics["max_drawdown_pct"],
        f"{field}.max_drawdown_pct",
        0.0,
        1000.0,
    )
    _number(
        metrics["win_rate_pct"],
        f"{field}.win_rate_pct",
        0.0,
        100.0,
    )

    count = metrics["trade_count"]
    if (
        isinstance(count, bool)
        or not isinstance(count, int)
        or count < 0
    ):
        raise StrategyLabError(
            f"{field}.trade_count debe ser un entero no negativo."
        )


def _validate_evaluation(evaluation, base_version):
    _exact_keys(evaluation, EVALUATION_FIELDS, "evaluation")

    _text(evaluation["comparison_id"], "comparison_id", 200)
    _timestamp(evaluation["evaluated_at"], "evaluated_at")

    version = evaluation["baseline_version"]
    if (
        isinstance(version, bool)
        or not isinstance(version, int)
        or version != base_version
    ):
        raise StrategyLabError(
            "La evaluación no corresponde a la versión base del challenger."
        )

    sample_count = evaluation["sample_count"]
    if (
        isinstance(sample_count, bool)
        or not isinstance(sample_count, int)
        or sample_count < 1
    ):
        raise StrategyLabError("sample_count debe ser un entero positivo.")

    if not isinstance(evaluation["costs_included"], bool):
        raise StrategyLabError("costs_included debe ser booleano.")

    if not isinstance(evaluation["passed"], bool):
        raise StrategyLabError("passed debe ser booleano.")

    _exact_keys(
        evaluation["gates"],
        set(REQUIRED_GATES),
        "evaluation.gates",
    )

    for gate, result in evaluation["gates"].items():
        if not isinstance(result, bool):
            raise StrategyLabError(
                f"El resultado de {gate} debe ser booleano."
            )

    _validate_metrics(evaluation["baseline_metrics"], "baseline_metrics")
    _validate_metrics(
        evaluation["challenger_metrics"],
        "challenger_metrics",
    )

    if evaluation["passed"]:
        if not evaluation["costs_included"]:
            raise StrategyLabError(
                "Una evaluación aprobada debe incluir los costes de comisiones y slippage."
            )

        if not all(evaluation["gates"].values()):
            raise StrategyLabError(
                "Una evaluación aprobada requiere todos los gates."
            )

    return copy.deepcopy(evaluation)


def _validate_document(document):
    _exact_keys(
        document,
        {
            "schema_version",
            "active_version",
            "active_profile",
            "challengers",
            "history",
        },
        "strategy_lab_document",
    )

    if document["schema_version"] != SCHEMA_VERSION:
        raise StrategyLabError("Versión de Strategy Lab no compatible.")

    active_version = document["active_version"]

    if (
        isinstance(active_version, bool)
        or not isinstance(active_version, int)
        or active_version < 0
    ):
        raise StrategyLabError("active_version no es válido.")

    active_profile = validate_profile(document["active_profile"])
    history = document["history"]

    if not isinstance(history, list) or not history:
        raise StrategyLabError("El historial estratégico está vacío.")

    for expected_version, entry in enumerate(history):
        _exact_keys(entry, HISTORY_FIELDS, "history_entry")

        if entry["version"] != expected_version:
            raise StrategyLabError(
                "La secuencia de versiones estratégicas es inválida."
            )

        validate_profile(entry["profile"])
        _text(entry["source"], "history.source", 200)
        _text(entry["reason"], "history.reason")
        _timestamp(entry["created_at"], "history.created_at")
        _text(entry["action"], "history.action", 50)

        if entry["challenger_id"] is not None:
            _text(entry["challenger_id"], "history.challenger_id", 100)

        if entry["comparison_id"] is not None:
            _text(entry["comparison_id"], "history.comparison_id", 200)

    if active_version != history[-1]["version"]:
        raise StrategyLabError(
            "active_version no coincide con la última versión histórica."
        )

    if active_profile != history[-1]["profile"]:
        raise StrategyLabError(
            "active_profile no coincide con el historial."
        )

    challengers = document["challengers"]

    if not isinstance(challengers, list) or len(challengers) > 200:
        raise StrategyLabError("Lista de challengers no válida.")

    known_ids = set()
    allowed_statuses = {
        "PENDING", "EVALUATED", "PROMOTED", "RETIRED", "STALE",
    }

    for challenger in challengers:
        _exact_keys(challenger, CHALLENGER_FIELDS, "challenger")

        challenger_id = _text(
            challenger["challenger_id"],
            "challenger_id",
            100,
        )

        if challenger_id in known_ids:
            raise StrategyLabError("challenger_id duplicado.")
        known_ids.add(challenger_id)

        base_version = challenger["base_version"]

        if (
            isinstance(base_version, bool)
            or not isinstance(base_version, int)
            or not 0 <= base_version <= active_version
        ):
            raise StrategyLabError("base_version de challenger inválida.")

        if base_version >= len(history):
            raise StrategyLabError("Versión base inexistente.")

        source = _text(challenger["source"], "challenger.source", 200)
        reason = _text(challenger["reason"], "challenger.reason")
        _timestamp(challenger["created_at"], "challenger.created_at")
        _timestamp(
            challenger["status_updated_at"],
            "challenger.status_updated_at",
        )

        if not isinstance(challenger["status_reason"], str):
            raise StrategyLabError("status_reason no válido.")

        status = challenger["status"]
        if status not in allowed_statuses:
            raise StrategyLabError("Estado de challenger desconocido.")

        changes = challenger["changes"]
        rebuilt = _apply_changes(history[base_version]["profile"], changes)

        profile = validate_profile(challenger["profile"])
        if rebuilt != profile:
            raise StrategyLabError(
                "El perfil challenger no coincide con sus cambios declarados."
            )

        evaluation = challenger["evaluation"]

        if status in {"EVALUATED", "PROMOTED"} and evaluation is None:
            raise StrategyLabError(
                "El estado del challenger requiere evaluación."
            )

        if evaluation is not None:
            _validate_evaluation(evaluation, base_version)

        if status in {"PENDING", "EVALUATED"} and base_version != active_version:
            raise StrategyLabError(
                "Un challenger pendiente usa un baseline obsoleto."
            )

        if source != challenger["source"] or reason != challenger["reason"]:
            raise StrategyLabError("Metadatos de challenger inválidos.")

    return document


def _path(path=None):
    return Path(DEFAULT_STRATEGY_LAB_FILE if path is None else path)


@contextmanager
def _exclusive_lock(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(path.name + ".lock")
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)

    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def _read_document(path):
    if path.is_symlink():
        raise StrategyLabError("No se admiten enlaces simbólicos.")

    if not path.exists():
        return default_document()

    if path.stat().st_size > 10 * 1024 * 1024:
        raise StrategyLabError("El documento supera el tamaño permitido.")

    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise StrategyLabError(
            f"No se puede cargar Strategy Lab: {type(exc).__name__}"
        ) from None

    return _validate_document(document)


def _write_document(path, document):
    document = _validate_document(copy.deepcopy(document))
    path.parent.mkdir(parents=True, exist_ok=True)

    if path.is_symlink():
        raise StrategyLabError("No se admiten enlaces simbólicos.")

    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=str(path.parent),
    )
    temporary = Path(temporary_name)

    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(
                document,
                handle,
                indent=2,
                ensure_ascii=False,
                allow_nan=False,
            )
            handle.flush()
            os.fsync(handle.fileno())

        os.replace(temporary, path)

        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)

    except Exception:
        temporary.unlink(missing_ok=True)
        raise

    return document


def load_strategy_lab(path=None):
    return _read_document(_path(path))


def load_active_profile(path=None):
    """Return a detached copy of the currently active strategy profile."""
    document = load_strategy_lab(path)
    return {
        "active_version": document["active_version"],
        "profile": copy.deepcopy(document["active_profile"]),
    }


def save_strategy_lab(document, path=None):
    target = _path(path)

    with _exclusive_lock(target):
        return _write_document(target, document)


def initialize_strategy_lab(path=None):
    """Persist the baseline once without replacing an existing Strategy Lab."""
    target = _path(path)
    target.parent.mkdir(parents=True, exist_ok=True)

    with _exclusive_lock(target):
        if target.exists():
            return _read_document(target)

        document = default_document()
        return _write_document(target, document)


def _mutate(path, operation):
    target = _path(path)

    with _exclusive_lock(target):
        document = _read_document(target)
        result = operation(document)
        _write_document(target, document)

    return copy.deepcopy(result)


def propose_challenger(
    path,
    changes,
    reason,
    source="grok",
    base_version=None,
):
    """Create a versioned challenger without changing the active profile."""
    reason = _text(reason, "reason")
    source = _text(source, "source", 200)

    def operation(document):
        current_version = document["active_version"]

        if base_version is not None and base_version != current_version:
            raise StrategyLabError("La propuesta utiliza un baseline obsoleto.")

        profile = _apply_changes(document["active_profile"], changes)
        timestamp = _now()

        challenger = {
            "challenger_id": str(uuid4()),
            "base_version": current_version,
            "profile": profile,
            "changes": copy.deepcopy(changes),
            "source": source,
            "reason": reason,
            "created_at": timestamp,
            "status": "PENDING",
            "status_updated_at": timestamp,
            "status_reason": "Esperando evaluación independiente.",
            "evaluation": None,
        }

        document["challengers"].append(challenger)
        return challenger

    return _mutate(path, operation)


def record_evaluation(path, challenger_id, evaluation):
    """Record a structured comparison; recording does not promote a profile."""
    challenger_id = _text(challenger_id, "challenger_id", 100)

    def operation(document):
        challenger = next(
            (
                item for item in document["challengers"]
                if item["challenger_id"] == challenger_id
            ),
            None,
        )

        if challenger is None or challenger["status"] != "PENDING":
            raise StrategyLabError(
                "Challenger inexistente o no disponible para evaluación."
            )

        if challenger["base_version"] != document["active_version"]:
            raise StrategyLabError("El baseline del challenger quedó obsoleto.")

        validated = _validate_evaluation(
            evaluation,
            challenger["base_version"],
        )

        challenger["evaluation"] = validated
        challenger["status"] = "EVALUATED"
        challenger["status_updated_at"] = _now()
        challenger["status_reason"] = (
            "Comparación aprobada."
            if validated["passed"]
            else "Comparación registrada sin aprobación."
        )

        return challenger

    return _mutate(path, operation)


def retire_challenger(path, challenger_id, reason):
    challenger_id = _text(challenger_id, "challenger_id", 100)
    reason = _text(reason, "reason")

    def operation(document):
        challenger = next(
            (
                item for item in document["challengers"]
                if item["challenger_id"] == challenger_id
            ),
            None,
        )

        if challenger is None:
            raise StrategyLabError("Challenger inexistente.")

        if challenger["status"] not in {"PENDING", "EVALUATED"}:
            raise StrategyLabError("El challenger no puede retirarse.")

        challenger["status"] = "RETIRED"
        challenger["status_updated_at"] = _now()
        challenger["status_reason"] = reason
        return challenger

    return _mutate(path, operation)


def _mark_old_challengers_stale(document, except_id=None):
    for challenger in document["challengers"]:
        if (
            challenger["challenger_id"] != except_id
            and challenger["status"] in {"PENDING", "EVALUATED"}
        ):
            challenger["status"] = "STALE"
            challenger["status_updated_at"] = _now()
            challenger["status_reason"] = (
                "El baseline activo cambió."
            )


def promote_challenger(
    path,
    challenger_id,
    *,
    operator_approval=False,
    reason,
):
    """Promote an evaluated challenger only after explicit approval."""
    challenger_id = _text(challenger_id, "challenger_id", 100)
    reason = _text(reason, "reason")

    if operator_approval is not True:
        raise StrategyLabError(
            "La promoción requiere aprobación explícita del operador."
        )

    def operation(document):
        challenger = next(
            (
                item for item in document["challengers"]
                if item["challenger_id"] == challenger_id
            ),
            None,
        )

        if challenger is None or challenger["status"] != "EVALUATED":
            raise StrategyLabError(
                "Se requiere un challenger evaluado."
            )

        if challenger["base_version"] != document["active_version"]:
            raise StrategyLabError("El challenger se basa en una versión obsoleta.")

        evaluation = challenger["evaluation"]

        if (
            evaluation is None
            or evaluation["passed"] is not True
            or evaluation["costs_included"] is not True
            or not all(evaluation["gates"].values())
        ):
            raise StrategyLabError(
                "El challenger no superó todos los requisitos de validación."
            )

        new_version = document["active_version"] + 1
        timestamp = _now()

        document["active_version"] = new_version
        document["active_profile"] = copy.deepcopy(challenger["profile"])

        document["history"].append({
            "version": new_version,
            "profile": copy.deepcopy(challenger["profile"]),
            "source": challenger["source"],
            "reason": reason,
            "created_at": timestamp,
            "action": "promote",
            "challenger_id": challenger_id,
            "comparison_id": evaluation["comparison_id"],
        })

        challenger["status"] = "PROMOTED"
        challenger["status_updated_at"] = timestamp
        challenger["status_reason"] = reason

        _mark_old_challengers_stale(document, except_id=challenger_id)
        return challenger

    return _mutate(path, operation)


def rollback_strategy(
    path,
    reason,
    *,
    operator_approval=False,
):
    """Restore the previous profile as a new version; never erase history."""
    reason = _text(reason, "reason")

    if operator_approval is not True:
        raise StrategyLabError(
            "El rollback requiere aprobación explícita del operador."
        )

    def operation(document):
        history = document["history"]

        if len(history) < 2:
            raise StrategyLabError(
                "No existe una versión anterior para rollback."
            )

        previous = history[-2]
        new_version = document["active_version"] + 1
        timestamp = _now()

        document["active_version"] = new_version
        document["active_profile"] = copy.deepcopy(previous["profile"])

        document["history"].append({
            "version": new_version,
            "profile": copy.deepcopy(previous["profile"]),
            "source": "operator",
            "reason": reason,
            "created_at": timestamp,
            "action": "rollback",
            "challenger_id": None,
            "comparison_id": None,
        })

        _mark_old_challengers_stale(document)
        return document

    return _mutate(path, operation)
