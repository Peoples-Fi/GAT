"""Versioned adaptive strategy policy; never executes trades."""

import copy
import fcntl
import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from agents.risk_guard import validate_policy
from config import settings


SCHEMA_VERSION = 1

BASELINE_POLICY = {
    "risk_per_trade_pct": settings.MAX_RISK_PER_TRADE_PCT,
    "daily_loss_limit_pct": settings.MAX_DAILY_LOSS_PCT,
    "max_total_exposure_pct": settings.MAX_TOTAL_EXPOSURE_PCT,
    "max_open_positions": settings.MAX_OPEN_POSITIONS,
    "max_top_holder_pct": settings.MAX_TOP_HOLDER_PCT,
    "max_top10_holders_pct": settings.MAX_TOP10_HOLDERS_PCT,
    "critical_top10_pct": settings.CRITICAL_TOP10_PCT,
    "min_lp_locked_pct": settings.MIN_LP_LOCKED_PCT,
    "min_meaningful_pool_usd": settings.MIN_MEANINGFUL_POOL_USD,
}


def _now():
    return datetime.now(timezone.utc).isoformat()


def default_document():
    policy = validate_policy(BASELINE_POLICY)
    return {
        "schema_version": SCHEMA_VERSION,
        "active_version": 0,
        "active_policy": copy.deepcopy(policy),
        "pending": None,
        "history": [{
            "version": 0,
            "policy": copy.deepcopy(policy),
            "source": "baseline",
            "reason": "Configuración inicial conservadora",
            "created_at": _now(),
        }],
    }


def _validate_document(document):
    if not isinstance(document, dict):
        raise ValueError("Documento de política inválido.")

    required = {
        "schema_version", "active_version", "active_policy",
        "pending", "history",
    }
    if set(document) != required:
        raise ValueError("Estructura del documento de política inválida.")

    # Backward-compatible expansion of v1 documents created before FILTER
    # thresholds joined the policy. Only the exact legacy four-key shape is
    # migrated; partial or unknown policy shapes remain invalid.
    legacy_keys = {
        "risk_per_trade_pct", "daily_loss_limit_pct",
        "max_total_exposure_pct", "max_open_positions",
    }
    filter_defaults = {
        key: BASELINE_POLICY[key]
        for key in (
            "max_top_holder_pct", "max_top10_holders_pct",
            "critical_top10_pct", "min_lp_locked_pct",
            "min_meaningful_pool_usd",
        )
    }

    def expand_legacy(policy):
        if isinstance(policy, dict) and set(policy) == legacy_keys:
            policy.update(copy.deepcopy(filter_defaults))
        return policy

    expand_legacy(document.get("active_policy"))
    for record in document.get("history", []):
        if isinstance(record, dict):
            expand_legacy(record.get("policy"))
    pending_record = document.get("pending")
    if isinstance(pending_record, dict):
        expand_legacy(pending_record.get("policy"))

    schema = document["schema_version"]
    if isinstance(schema, bool) or schema != SCHEMA_VERSION:
        raise ValueError("Versión de política no compatible.")

    active_version = document["active_version"]
    if (
        isinstance(active_version, bool)
        or not isinstance(active_version, int)
        or active_version < 0
    ):
        raise ValueError("Versión activa inválida.")

    active_policy = validate_policy(document["active_policy"])
    history = document["history"]

    if not isinstance(history, list) or not history:
        raise ValueError("El historial de política es inválido o está vacío.")

    for expected, item in enumerate(history):
        if not isinstance(item, dict):
            raise ValueError("Registro histórico inválido.")

        version = item.get("version")
        if (
            isinstance(version, bool)
            or not isinstance(version, int)
            or version != expected
        ):
            raise ValueError("Secuencia de versiones del historial inválida.")

        validate_policy(item.get("policy"))

        for field in ("source", "reason", "created_at"):
            value = item.get(field)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"Registro histórico sin {field} válido.")

    latest = history[-1]
    if active_version != latest["version"]:
        raise ValueError("La versión activa no coincide con el historial.")
    if active_policy != latest["policy"]:
        raise ValueError("La política activa no coincide con el historial.")

    pending = document["pending"]
    if pending is not None:
        if not isinstance(pending, dict):
            raise ValueError("Propuesta pendiente inválida.")

        pending_required = {
            "proposal_id", "base_version", "policy",
            "source", "reason", "created_at",
        }
        if set(pending) != pending_required:
            raise ValueError("Estructura de propuesta pendiente inválida.")

        proposal_id = pending["proposal_id"]
        if not isinstance(proposal_id, str) or not proposal_id.strip():
            raise ValueError("Identificador de propuesta inválido.")

        base_version = pending["base_version"]
        if (
            isinstance(base_version, bool)
            or not isinstance(base_version, int)
            or base_version != active_version
        ):
            raise ValueError("La propuesta pendiente usa una versión obsoleta.")

        validate_policy(pending["policy"])

        for field in ("source", "reason", "created_at"):
            value = pending[field]
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"Propuesta pendiente sin {field} válido.")

    return document

def load_policy(path):
    path = Path(path)

    if not path.exists():
        return default_document()

    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(
            f"No se puede cargar la política: {type(exc).__name__}"
        ) from None

    return _validate_document(document)


def save_policy(document, path):
    document = _validate_document(copy.deepcopy(document))
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=str(path.parent),
    )
    temporary = Path(temporary_name)

    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(document, handle, indent=2, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())

        os.replace(temporary, path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise

    return document


def _validate_offline_proposal_evidence():
    """Require >=30 independent mints and a passing out-of-sample model."""
    model_path = Path(settings.BI_SIGNAL_MODEL_FILE)
    if model_path.is_symlink() or not model_path.is_file():
        raise ValueError("No existe evidencia BI del modelo offline.")
    try:
        report = json.loads(model_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise ValueError("El informe BI del modelo offline no es válido.") from None

    count = report.get("independent_mints") if isinstance(report, dict) else None
    if (
        isinstance(count, bool)
        or not isinstance(count, int)
        or count < settings.BI_SIGNAL_MODEL_MIN_MINTS
        or report.get("out_of_sample_validation_passed") is not True
        or report.get("status") != "TRAINED_OFFLINE_NOT_PROMOTED"
    ):
        raise ValueError(
            "La propuesta requiere al menos 30 mints independientes "
            "y validación fuera de muestra aprobada."
        )
    return {
        "independent_mints": count,
        "out_of_sample_validation_passed": True,
        "trained_at": report.get("trained_at"),
    }


def propose_policy(path, changes, reason, source="grok"):
    if not isinstance(changes, dict) or len(changes) != 1:
        raise ValueError("Cada propuesta debe cambiar exactamente un parámetro.")

    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("La propuesta requiere una justificación.")

    if not isinstance(source, str) or not source.strip():
        raise ValueError("La propuesta requiere identificar su origen.")

    evidence = _validate_offline_proposal_evidence()
    path = Path(path)
    lock_path = path.with_name(path.name + ".proposal.lock")
    log_path = path.with_name(path.name + ".proposals.jsonl")
    path.parent.mkdir(parents=True, exist_ok=True)

    lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        os.fchmod(lock_fd, 0o600)
        fcntl.flock(lock_fd, fcntl.LOCK_EX)

        document = load_policy(path)
        if document["pending"] is not None:
            raise ValueError("Ya existe una propuesta pendiente.")

        proposed = dict(document["active_policy"])
        parameter, proposed_value = next(iter(changes.items()))
        if parameter not in proposed:
            raise ValueError("Parámetro no autorizado: " + str(parameter))
        if proposed[parameter] == proposed_value:
            raise ValueError("La propuesta no cambia el valor activo.")

        proposed[parameter] = proposed_value
        proposed = validate_policy(proposed)

        now = datetime.now(timezone.utc)
        iso_year, iso_week, _ = now.isocalendar()
        week_key = f"{iso_year}-W{iso_week:02d}"
        prior_this_week = 0
        if log_path.exists():
            with log_path.open("r", encoding="utf-8") as handle:
                for line in handle:
                    try:
                        item = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(item, dict) and item.get("week") == week_key:
                        prior_this_week += 1

        if prior_this_week >= settings.GAT_ADAPTIVE_MAX_PROPOSALS_PER_UTC_WEEK:
            raise ValueError("Se alcanzó el máximo semanal de propuestas adaptativas.")

        proposal = {
            "proposal_id": str(uuid4()),
            "base_version": document["active_version"],
            "policy": proposed,
            "source": source.strip(),
            "reason": reason.strip(),
            "created_at": now.isoformat(),
        }
        document["pending"] = proposal

        log_entry = {
            "proposal_id": proposal["proposal_id"],
            "week": week_key,
            "parameter": parameter,
            "base_version": proposal["base_version"],
            "source": proposal["source"],
            "created_at": proposal["created_at"],
            "offline_validation": evidence,
            "status": "PENDING",
        }
        fd = os.open(log_path, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as handle:
                fd = -1
                handle.write(json.dumps(
                    log_entry,
                    ensure_ascii=False,
                    separators=(",", ":"),
                    allow_nan=False,
                ) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
        finally:
            if fd >= 0:
                os.close(fd)

        save_policy(document, path)
        return copy.deepcopy(document["pending"])
    finally:
        fcntl.flock(lock_fd, fcntl.LOCK_UN)
        os.close(lock_fd)


def activate_policy(path, proposal_id, validation):
    document = load_policy(path)
    pending = document["pending"]

    if pending is None or pending["proposal_id"] != proposal_id:
        raise ValueError("Propuesta pendiente inexistente o diferente.")

    if pending["base_version"] != document["active_version"]:
        raise ValueError("La propuesta se basa en una versión obsoleta.")

    if not isinstance(validation, dict):
        raise ValueError("Falta evidencia de validación.")

    if validation.get("passed") is not True:
        raise ValueError("La validación no fue aprobada.")

    comparison_id = validation.get("comparison_id")
    if not isinstance(comparison_id, str) or not comparison_id.strip():
        raise ValueError("Falta identificador de comparación.")

    # Activation requires three independently generated, hash-verified
    # validation artifacts. A model assertion or bare passed=True is not proof.
    required_gates = {"BACKTEST", "SHADOW", "PAPER_COMPARISON"}
    artifacts = validation.get("artifacts")
    if not isinstance(artifacts, list):
        raise ValueError("Faltan artefactos verificables de validación.")

    verified_gates = set()
    root = Path(path).resolve().parent
    for artifact in artifacts:
        if not isinstance(artifact, dict):
            raise ValueError("Referencia de artefacto inválida.")
        gate = artifact.get("gate")
        filename = artifact.get("file")
        expected_hash = artifact.get("sha256")
        if gate not in required_gates or gate in verified_gates:
            raise ValueError("Gate de validación ausente, duplicado o no permitido.")
        if (
            not isinstance(filename, str)
            or not filename
            or Path(filename).name != filename
        ):
            raise ValueError("Nombre de artefacto inválido.")
        if (
            not isinstance(expected_hash, str)
            or len(expected_hash) != 64
            or any(char not in "0123456789abcdef" for char in expected_hash)
        ):
            raise ValueError("SHA-256 de artefacto inválido.")

        artifact_path = root / filename
        if artifact_path.is_symlink() or not artifact_path.is_file():
            raise ValueError("Artefacto de validación inexistente o no seguro.")
        if artifact_path.stat().st_size > 5 * 1024 * 1024:
            raise ValueError("Artefacto de validación supera 5 MiB.")
        raw = artifact_path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != expected_hash:
            raise ValueError("El hash del artefacto de validación no coincide.")
        try:
            report = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ValueError("Artefacto de validación no es JSON válido.") from None
        if (
            not isinstance(report, dict)
            or report.get("gate") != gate
            or report.get("comparison_id") != comparison_id.strip()
            or report.get("passed") is not True
        ):
            raise ValueError("El contenido del artefacto no acredita el gate.")
        verified_gates.add(gate)

    if verified_gates != required_gates:
        raise ValueError("Se requieren BACKTEST, SHADOW y PAPER_COMPARISON verificados.")

    new_version = document["active_version"] + 1
    document["active_version"] = new_version
    document["active_policy"] = dict(pending["policy"])
    document["history"].append({
        "version": new_version,
        "policy": dict(pending["policy"]),
        "source": pending["source"],
        "reason": pending["reason"],
        "created_at": _now(),
        "comparison_id": comparison_id.strip(),
        "validation_artifacts": copy.deepcopy(artifacts),
        "action": "activate",
    })
    document["pending"] = None

    save_policy(document, path)
    return copy.deepcopy(document)


def rollback_policy(path, reason):
    document = load_policy(path)

    if len(document["history"]) < 2:
        raise ValueError("No existe una versión anterior para rollback.")

    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("El rollback requiere una justificación.")

    previous = document["history"][-2]
    new_version = document["active_version"] + 1

    document["active_version"] = new_version
    document["active_policy"] = dict(previous["policy"])
    document["pending"] = None
    document["history"].append({
        "version": new_version,
        "policy": dict(previous["policy"]),
        "source": "rollback",
        "reason": reason.strip(),
        "created_at": _now(),
        "restored_from_version": previous["version"],
        "action": "rollback",
    })

    save_policy(document, path)
    return copy.deepcopy(document)
