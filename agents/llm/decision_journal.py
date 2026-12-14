import datetime as dt
import fcntl
import hashlib
import json
import math
import os
import stat
from pathlib import Path

from agents import strategy_lab


JOURNAL_SCHEMA_VERSION = 1
GENESIS_HASH = "0" * 64
MAX_JOURNAL_BYTES = 100 * 1024 * 1024
MAX_RECORD_BYTES = 256 * 1024
MAX_RECORDS = 100000

DECISION_FIELDS = {
    "schema_version",
    "action",
    "summary",
    "rationale",
    "confidence",
    "evidence",
    "policy_changes",
    "strategy_changes",
    "required_validation",
}

# Los registros anteriores no tenían strategy_changes.
LEGACY_DECISION_FIELDS = DECISION_FIELDS - {"strategy_changes"}

RECORD_FIELDS = {
    "journal_schema_version",
    "sequence",
    "recorded_at",
    "previous_hash",
    "response_id",
    "model",
    "active_version",
    "active_strategy_version",
    "activation_allowed",
    "decision",
    "record_hash",
}

# Los hashes de registros anteriores deben conservarse sin alteración.
LEGACY_RECORD_FIELDS = RECORD_FIELDS - {"active_strategy_version"}


class DecisionJournalError(ValueError):
    """Raised when a journal entry is invalid or integrity fails."""


def _canonical_json(value):
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise DecisionJournalError(
            f"Contenido no serializable: {exc}"
        ) from None


def _validate_tree(value, depth=0):
    if depth > 12:
        raise DecisionJournalError("Estructura demasiado profunda.")

    if value is None or isinstance(value, bool):
        return

    if isinstance(value, int):
        return

    if isinstance(value, float):
        if not math.isfinite(value):
            raise DecisionJournalError("Valor numérico no finito.")
        return

    if isinstance(value, str):
        if len(value) > 8192:
            raise DecisionJournalError("Texto demasiado extenso.")
        return

    if isinstance(value, list):
        if len(value) > 100:
            raise DecisionJournalError("Lista demasiado extensa.")
        for item in value:
            _validate_tree(item, depth + 1)
        return

    if isinstance(value, dict):
        if len(value) > 128:
            raise DecisionJournalError("Objeto demasiado extenso.")

        forbidden = (
            "api_key",
            "apikey",
            "secret",
            "password",
            "authorization",
            "access_token",
            "refresh_token",
            "private_key",
            "bearer",
        )

        for key, item in value.items():
            if not isinstance(key, str) or len(key) > 128:
                raise DecisionJournalError("Clave JSON inválida.")

            normalized = key.lower().replace("-", "_")
            if any(part in normalized for part in forbidden):
                raise DecisionJournalError(
                    "El diario no admite campos de credenciales."
                )

            _validate_tree(item, depth + 1)
        return

    raise DecisionJournalError(
        f"Tipo de dato no permitido: {type(value).__name__}"
    )


def _validated_decision(raw):
    if not isinstance(raw, dict):
        raise DecisionJournalError("La decisión debe ser un objeto.")

    keys = set(raw)

    if keys not in (DECISION_FIELDS, LEGACY_DECISION_FIELDS):
        raise DecisionJournalError(
            "La decisión no cumple el esquema esperado."
        )

    normalized = dict(raw)
    normalized.setdefault("strategy_changes", [])
    _validate_tree(normalized)

    action = normalized.get("action")

    if action not in {
        "NO_CHANGE",
        "PROPOSE_POLICY",
        "PROPOSE_STRATEGY",
        "BLOCK",
    }:
        raise DecisionJournalError("Acción de Director no válida.")

    confidence = normalized.get("confidence")

    if (
        isinstance(confidence, bool)
        or not isinstance(confidence, (int, float))
        or not math.isfinite(confidence)
        or not 0 <= confidence <= 1
    ):
        raise DecisionJournalError("Confianza fuera de rango.")

    for field in ("summary", "rationale"):
        if (
            not isinstance(normalized.get(field), str)
            or not normalized[field].strip()
        ):
            raise DecisionJournalError(
                f"Falta el campo obligatorio {field}."
            )

    evidence = normalized.get("evidence")
    policy_changes = normalized.get("policy_changes")
    strategy_changes = normalized.get("strategy_changes")
    gates = normalized.get("required_validation")

    if not isinstance(evidence, list) or len(evidence) > 50:
        raise DecisionJournalError("Lista de evidencia no válida.")

    if not isinstance(policy_changes, list) or len(policy_changes) > 10:
        raise DecisionJournalError("Lista de cambios de riesgo no válida.")

    if not isinstance(strategy_changes, list) or len(strategy_changes) > 40:
        raise DecisionJournalError("Lista de cambios estratégicos no válida.")

    if not isinstance(gates, list) or len(gates) > 10:
        raise DecisionJournalError("Lista de validaciones no válida.")

    for item in evidence:
        if not isinstance(item, dict):
            raise DecisionJournalError("Elemento de evidencia no válido.")

        required = {"source_type", "source_id", "observed_at", "claim"}

        if not required.issubset(item):
            raise DecisionJournalError(
                "La evidencia no contiene todos sus campos."
            )

        if not all(isinstance(item[key], str) for key in required):
            raise DecisionJournalError(
                "Los campos de evidencia deben ser texto."
            )

    for gate in gates:
        if not isinstance(gate, str):
            raise DecisionJournalError("Validación con formato incorrecto.")

    if action == "PROPOSE_POLICY":
        mandatory = {"BACKTEST", "SHADOW", "PAPER_COMPARISON"}

        if (
            not policy_changes
            or strategy_changes
            or not evidence
            or not mandatory.issubset(set(gates))
        ):
            raise DecisionJournalError(
                "La propuesta de política no cumple sus requisitos."
            )

    elif action == "PROPOSE_STRATEGY":
        mandatory = {
            "BACKTEST",
            "SHADOW",
            "PAPER_COMPARISON",
            "ROBUSTNESS",
        }

        if policy_changes or not strategy_changes or not evidence:
            raise DecisionJournalError(
                "La propuesta estratégica no cumple sus requisitos."
            )

        if not mandatory.issubset(set(gates)):
            raise DecisionJournalError(
                "La propuesta estratégica requiere todos los gates."
            )

        paths = []

        for change in strategy_changes:
            if (
                not isinstance(change, dict)
                or set(change) != {"path", "proposed_value"}
            ):
                raise DecisionJournalError(
                    "Cambio estratégico con estructura inválida."
                )

            path = change["path"]
            value = change["proposed_value"]

            if (
                not isinstance(path, str)
                or path not in strategy_lab.SUPPORTED_STRATEGY_PARAMETER_PATHS
            ):
                raise DecisionJournalError(
                    "Ruta estratégica no autorizada."
                )

            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
            ):
                raise DecisionJournalError(
                    "Valor estratégico no finito o inválido."
                )

            paths.append(path)

        if len(paths) != len(set(paths)):
            raise DecisionJournalError(
                "Una propuesta estratégica no puede repetir rutas."
            )

    elif policy_changes or strategy_changes or gates:
        raise DecisionJournalError(
            "Una decisión sin propuesta no puede incluir cambios ni validaciones."
        )

    encoded = _canonical_json(normalized).encode("utf-8")

    if len(encoded) > 64 * 1024:
        raise DecisionJournalError("La decisión supera el límite de tamaño.")

    return json.loads(encoded)

def _normalize_timestamp(value):
    if value is None:
        value = dt.datetime.now(dt.timezone.utc)

    if isinstance(value, str):
        try:
            value = dt.datetime.fromisoformat(
                value.replace("Z", "+00:00")
            )
        except ValueError:
            raise DecisionJournalError("Fecha de registro inválida.") from None

    if not isinstance(value, dt.datetime):
        raise DecisionJournalError("Fecha de registro inválida.")

    if value.tzinfo is None or value.utcoffset() is None:
        raise DecisionJournalError(
            "La fecha de registro debe incluir zona horaria."
        )

    return (
        value.astimezone(dt.timezone.utc)
        .isoformat(timespec="microseconds")
        .replace("+00:00", "Z")
    )


def _metadata_value(result, field, allow_number=False):
    value = result.get(field)

    if value is None:
        return None

    valid = isinstance(value, str)
    if allow_number:
        valid = valid or (
            isinstance(value, int) and not isinstance(value, bool)
        )

    if not valid:
        raise DecisionJournalError(
            f"Metadato inválido: {field}."
        )

    if isinstance(value, str) and len(value) > 512:
        raise DecisionJournalError(
            f"Metadato demasiado extenso: {field}."
        )

    return value


def _read_records_fd(fd):
    size = os.fstat(fd).st_size

    if size > MAX_JOURNAL_BYTES:
        raise DecisionJournalError("El diario supera el tamaño permitido.")

    os.lseek(fd, 0, os.SEEK_SET)
    chunks = []

    while True:
        chunk = os.read(fd, 1024 * 1024)
        if not chunk:
            break
        chunks.append(chunk)

    content = b"".join(chunks)

    if not content:
        return []

    if not content.endswith(b"\n"):
        raise DecisionJournalError(
            "El diario termina con un registro incompleto."
        )

    lines = content.split(b"\n")[:-1]

    if len(lines) > MAX_RECORDS:
        raise DecisionJournalError("Demasiados registros en el diario.")

    records = []
    expected_previous = GENESIS_HASH

    for expected_sequence, line in enumerate(lines, start=1):
        if not line or len(line) > MAX_RECORD_BYTES:
            raise DecisionJournalError(
                f"Registro {expected_sequence} vacío o demasiado grande."
            )

        try:
            record = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise DecisionJournalError(
                f"JSON inválido en el registro {expected_sequence}."
            ) from None

        if (
            not isinstance(record, dict)
            or set(record) not in (RECORD_FIELDS, LEGACY_RECORD_FIELDS)
        ):
            raise DecisionJournalError(
                f"Esquema inválido en el registro {expected_sequence}."
            )

        claimed_hash = record.pop("record_hash")

        if record.get("journal_schema_version") != JOURNAL_SCHEMA_VERSION:
            raise DecisionJournalError("Versión de diario no compatible.")

        if record.get("sequence") != expected_sequence:
            raise DecisionJournalError("Secuencia del diario alterada.")

        if record.get("previous_hash") != expected_previous:
            raise DecisionJournalError("Cadena de hashes interrumpida.")

        calculated_hash = hashlib.sha256(
            _canonical_json(record).encode("utf-8")
        ).hexdigest()

        if not isinstance(claimed_hash, str) or claimed_hash != calculated_hash:
            raise DecisionJournalError(
                f"Integridad incorrecta en el registro {expected_sequence}."
            )

        record["record_hash"] = claimed_hash
        records.append(record)
        expected_previous = claimed_hash

    return records


def _open_existing(path):
    path = Path(path)

    if path.is_symlink():
        raise DecisionJournalError("No se admiten enlaces simbólicos.")

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)

    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise DecisionJournalError(
            f"No se pudo abrir el diario: {exc}"
        ) from None

    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise DecisionJournalError("El diario no es un archivo regular.")

    return fd


def verify_journal(journal_path):
    path = Path(journal_path)
    fd = _open_existing(path)

    if fd is None:
        return {
            "valid": True,
            "record_count": 0,
            "last_hash": GENESIS_HASH,
        }

    try:
        fcntl.flock(fd, fcntl.LOCK_SH)
        records = _read_records_fd(fd)
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)

    return {
        "valid": True,
        "record_count": len(records),
        "last_hash": (
            records[-1]["record_hash"] if records else GENESIS_HASH
        ),
    }


def read_journal(journal_path):
    path = Path(journal_path)
    fd = _open_existing(path)

    if fd is None:
        return []

    try:
        fcntl.flock(fd, fcntl.LOCK_SH)
        return _read_records_fd(fd)
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def append_decision(journal_path, result, recorded_at=None):
    if not isinstance(result, dict):
        raise DecisionJournalError("El resultado del Director debe ser objeto.")

    if result.get("activation_allowed", False) is not False:
        raise DecisionJournalError(
            "El diario solo admite decisiones sin autoridad de activación."
        )

    decision = _validated_decision(result.get("decision"))

    entry = {
        "journal_schema_version": JOURNAL_SCHEMA_VERSION,
        "recorded_at": _normalize_timestamp(recorded_at),
        "response_id": _metadata_value(result, "response_id"),
        "model": _metadata_value(result, "model"),
        "active_version": _metadata_value(
            result, "active_version", allow_number=True
        ),
        "active_strategy_version": _metadata_value(
            result, "active_strategy_version", allow_number=True
        ),
        "activation_allowed": False,
        "decision": decision,
    }

    path = Path(journal_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    if path.is_symlink():
        raise DecisionJournalError("No se admiten enlaces simbólicos.")

    flags = (
        os.O_RDWR
        | os.O_CREAT
        | os.O_APPEND
        | getattr(os, "O_NOFOLLOW", 0)
    )

    try:
        fd = os.open(path, flags, 0o600)
    except OSError as exc:
        raise DecisionJournalError(
            f"No se pudo abrir el diario para escritura: {exc}"
        ) from None

    try:
        fcntl.flock(fd, fcntl.LOCK_EX)

        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise DecisionJournalError(
                "El diario no es un archivo regular."
            )

        os.fchmod(fd, 0o600)

        records = _read_records_fd(fd)

        if len(records) >= MAX_RECORDS:
            raise DecisionJournalError("Se alcanzó el límite de registros.")

        entry["sequence"] = len(records) + 1
        entry["previous_hash"] = (
            records[-1]["record_hash"] if records else GENESIS_HASH
        )

        entry_hash = hashlib.sha256(
            _canonical_json(entry).encode("utf-8")
        ).hexdigest()

        record = dict(entry)
        record["record_hash"] = entry_hash

        line = (_canonical_json(record) + "\n").encode("utf-8")

        if len(line) > MAX_RECORD_BYTES:
            raise DecisionJournalError("El registro supera el tamaño permitido.")

        current_size = os.fstat(fd).st_size

        if current_size + len(line) > MAX_JOURNAL_BYTES:
            raise DecisionJournalError("El diario alcanzaría su tamaño máximo.")

        os.lseek(fd, 0, os.SEEK_END)
        written = os.write(fd, line)

        if written != len(line):
            os.ftruncate(fd, current_size)
            os.fsync(fd)
            raise DecisionJournalError("No se pudo escribir el registro completo.")

        os.fsync(fd)
        return record

    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)
