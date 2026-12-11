"""Durable accounting of cumulative active time for GAT PAPER sessions."""

from __future__ import annotations

import copy
import json
import math
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path


PROGRESS_SCHEMA_VERSION = 1
DURATION_SECONDS = 7 * 24 * 60 * 60

PROGRESS_FILE = (
    Path(__file__).resolve().parents[1]
    / "data"
    / "paper_session_progress.json"
)

ALLOWED_STATUSES = {
    "PAUSED",
    "RUNNING",
    "COMPLETED",
    "FAILED",
}


class ProgressError(ValueError):
    """Invalid or incompatible PAPER session progress."""


def utc_timestamp(value=None):
    if value is None:
        value = datetime.now(timezone.utc)

    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ProgressError("La fecha debe incluir zona horaria.")

    return value.astimezone(timezone.utc).isoformat()


def _parse_timestamp(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ProgressError(f"{field} debe ser una fecha ISO válida.")

    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ProgressError(f"{field} contiene una fecha inválida.") from None

    if parsed.tzinfo is None:
        raise ProgressError(f"{field} debe incluir zona horaria.")

    return parsed.astimezone(timezone.utc)


def _finite_number(value, field):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ProgressError(f"{field} debe ser un número.")

    number = float(value)

    if not math.isfinite(number):
        raise ProgressError(f"{field} debe ser finito.")

    return number


def _validate_history_entry(entry, index):
    prefix = f"run_history[{index}]"

    if not isinstance(entry, dict):
        raise ProgressError(f"{prefix} debe ser un objeto.")

    started = _parse_timestamp(
        entry.get("started_at"),
        f"{prefix}.started_at",
    )
    ended = _parse_timestamp(
        entry.get("ended_at"),
        f"{prefix}.ended_at",
    )

    if ended < started:
        raise ProgressError(f"{prefix}: finalización anterior al inicio.")

    elapsed = _finite_number(
        entry.get("elapsed_seconds"),
        f"{prefix}.elapsed_seconds",
    )

    if elapsed < 0:
        raise ProgressError(f"{prefix}.elapsed_seconds no puede ser negativo.")

    for field in ("result", "source"):
        if not isinstance(entry.get(field), str) or not entry[field].strip():
            raise ProgressError(f"{prefix}.{field} es obligatorio.")


def validate_progress(progress):
    if not isinstance(progress, dict):
        raise ProgressError("El registro de duración debe ser un objeto.")

    if (
        isinstance(progress.get("schema_version"), bool)
        or progress.get("schema_version") != PROGRESS_SCHEMA_VERSION
    ):
        raise ProgressError("Versión de registro de duración incompatible.")

    target = _finite_number(
        progress.get("target_seconds"),
        "target_seconds",
    )
    if not math.isclose(target, DURATION_SECONDS, rel_tol=0, abs_tol=1e-9):
        raise ProgressError("La duración objetivo no coincide con 7 días.")

    completed = _finite_number(
        progress.get("completed_seconds"),
        "completed_seconds",
    )
    if not 0 <= completed <= DURATION_SECONDS:
        raise ProgressError("El tiempo acumulado está fuera de rango.")

    status = progress.get("status")
    if status not in ALLOWED_STATUSES:
        raise ProgressError("Estado de sesión desconocido.")

    _parse_timestamp(progress.get("updated_at"), "updated_at")

    history = progress.get("run_history")
    if not isinstance(history, list):
        raise ProgressError("run_history debe ser una lista.")

    for index, entry in enumerate(history):
        _validate_history_entry(entry, index)

    active = progress.get("active_run")

    if active is None:
        if status == "RUNNING":
            raise ProgressError("RUNNING requiere active_run.")
    else:
        if not isinstance(active, dict):
            raise ProgressError("active_run debe ser un objeto o null.")

        if status != "RUNNING":
            raise ProgressError("active_run requiere estado RUNNING.")

        _parse_timestamp(active.get("started_at"), "active_run.started_at")
        _parse_timestamp(active.get("checkpoint_at"), "active_run.checkpoint_at")

        base = _finite_number(
            active.get("base_completed_seconds"),
            "active_run.base_completed_seconds",
        )
        elapsed = _finite_number(
            active.get("elapsed_seconds"),
            "active_run.elapsed_seconds",
        )

        if base < 0 or elapsed < 0 or base > DURATION_SECONDS:
            raise ProgressError("Base o duración activa fuera de rango.")

        expected = min(DURATION_SECONDS, base + elapsed)

        if not math.isclose(
            completed,
            expected,
            rel_tol=0,
            abs_tol=1e-6,
        ):
            raise ProgressError(
                "El checkpoint no coincide con el tiempo acumulado."
            )

    if completed >= DURATION_SECONDS and status not in {
        "COMPLETED",
        "FAILED",
    }:
        # El último checkpoint puede alcanzar exactamente el objetivo
        # antes de que finish_run cierre formalmente la ejecución.
        if not (status == "RUNNING" and active is not None):
            raise ProgressError("La duración terminó; estado incompatible.")

    return progress


def create_progress(
    completed_seconds=0.0,
    run_history=None,
    updated_at=None,
):
    completed = _finite_number(
        completed_seconds,
        "completed_seconds",
    )

    progress = {
        "schema_version": PROGRESS_SCHEMA_VERSION,
        "target_seconds": float(DURATION_SECONDS),
        "completed_seconds": completed,
        "status": (
            "COMPLETED"
            if completed == DURATION_SECONDS
            else "PAUSED"
        ),
        "run_history": copy.deepcopy(
            [] if run_history is None else run_history
        ),
        "active_run": None,
        "updated_at": utc_timestamp(updated_at),
    }

    return validate_progress(progress)


def begin_run(progress, started_at=None):
    """Begin a run, recovering any previously checkpointed active run."""
    validate_progress(progress)
    updated = copy.deepcopy(progress)
    timestamp = utc_timestamp(started_at)

    if updated["status"] in {"COMPLETED", "FAILED"}:
        raise ProgressError("La sesión ya está cerrada.")

    previous = updated.get("active_run")

    if previous is not None:
        recovered_end = previous["checkpoint_at"]

        updated["run_history"].append({
            "started_at": previous["started_at"],
            "ended_at": recovered_end,
            "elapsed_seconds": previous["elapsed_seconds"],
            "result": "RECOVERED_AFTER_UNCLEAN_EXIT",
            "source": "paper_service_checkpoint",
        })

    completed = float(updated["completed_seconds"])

    if completed >= DURATION_SECONDS:
        # Si el último checkpoint alcanzó las 168 horas antes de una
        # interrupción, la duración ya está cumplida y no debe reiniciarse.
        updated["active_run"] = None
        updated["status"] = "COMPLETED"
        updated["updated_at"] = timestamp
        return validate_progress(updated)

    updated["active_run"] = {
        "started_at": timestamp,
        "base_completed_seconds": completed,
        "elapsed_seconds": 0.0,
        "checkpoint_at": timestamp,
    }
    updated["status"] = "RUNNING"
    updated["updated_at"] = timestamp

    return validate_progress(updated)


def checkpoint_run(progress, elapsed_seconds, checkpoint_at=None):
    """Persist monotonically increasing elapsed time for the active run."""
    validate_progress(progress)

    if progress.get("active_run") is None:
        raise ProgressError("No existe una ejecución PAPER activa.")

    updated = copy.deepcopy(progress)
    active = updated["active_run"]

    elapsed = _finite_number(elapsed_seconds, "elapsed_seconds")
    if elapsed < 0:
        raise ProgressError("elapsed_seconds no puede ser negativo.")

    base = float(active["base_completed_seconds"])
    elapsed = min(elapsed, DURATION_SECONDS - base)
    completed = base + elapsed

    if completed + 1e-6 < float(updated["completed_seconds"]):
        raise ProgressError("El checkpoint no puede retroceder.")

    updated["completed_seconds"] = completed
    active["elapsed_seconds"] = elapsed
    active["checkpoint_at"] = utc_timestamp(checkpoint_at)
    updated["updated_at"] = active["checkpoint_at"]
    updated["status"] = "RUNNING"

    return validate_progress(updated)


def finish_run(
    progress,
    elapsed_seconds,
    result,
    ended_at=None,
):
    """Checkpoint and close the active run without discarding its history."""
    if not isinstance(result, str) or not result.strip():
        raise ProgressError("El resultado de la ejecución es obligatorio.")

    updated = checkpoint_run(
        progress,
        elapsed_seconds,
        checkpoint_at=ended_at,
    )

    active = updated["active_run"]

    updated["run_history"].append({
        "started_at": active["started_at"],
        "ended_at": active["checkpoint_at"],
        "elapsed_seconds": active["elapsed_seconds"],
        "result": result,
        "source": "paper_service",
    })

    updated["active_run"] = None

    if result == "COMPLETED_7_DAYS_GRACEFUL":
        if updated["completed_seconds"] < DURATION_SECONDS:
            raise ProgressError(
                "No se puede marcar COMPLETED antes de las 168 horas."
            )
        updated["status"] = "COMPLETED"
    elif result in {"FAILED", "UNEXPECTED_EARLY_STOP"}:
        updated["status"] = "FAILED"
    else:
        updated["status"] = "PAUSED"

    return validate_progress(updated)


def load_progress(path=None):
    destination = Path(PROGRESS_FILE if path is None else path)

    try:
        raw = destination.read_text(encoding="utf-8")
        progress = json.loads(raw)
    except FileNotFoundError:
        raise FileNotFoundError(
            f"No existe el registro de duración PAPER: {destination}"
        ) from None
    except (OSError, json.JSONDecodeError) as exc:
        raise ProgressError(
            f"No se puede leer el registro PAPER: {type(exc).__name__}"
        ) from None

    return validate_progress(progress)


def save_progress(progress, path=None):
    """Atomically persist progress with restrictive file permissions."""
    validate_progress(progress)

    destination = Path(PROGRESS_FILE if path is None else path)
    destination.parent.mkdir(parents=True, exist_ok=True)

    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.name}.",
        suffix=".tmp",
        dir=str(destination.parent),
    )
    temporary = Path(temporary_name)

    try:
        os.fchmod(fd, 0o600)

        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(progress, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())

        os.replace(temporary, destination)

        directory_fd = os.open(
            destination.parent,
            os.O_RDONLY | getattr(os, "O_DIRECTORY", 0),
        )
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)

    except Exception:
        temporary.unlink(missing_ok=True)
        raise
