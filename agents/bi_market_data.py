"""Read-only historical market data adapters for GAT BI.

Primary: GeckoTerminal pool OHLCV.
Optional secondary source: official GMGN CLI market kline.

This module never submits transactions or invokes GMGN trading commands.
"""

import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

from config import settings


OUTPUT_FILE = Path(settings.BI_MARKET_DATA_FILE)
BACKFILL_STATE_FILE = Path(settings.DATA_DIR) / "bi_backfill_state.json"
BACKFILL_STATE_VERSION = 1
BACKFILL_STATUSES = {
    "PENDING",
    "IN_PROGRESS",
    "COMPLETED",
    "PROVIDER_ERROR",
    "PROVIDER_EXHAUSTED",
}

TRACKING_EXPIRATION_REASONS = (
    "WINDOW_ELAPSED_BEFORE_TRACKING",
    "WINDOW_ELAPSED",
    "WINDOW_COMPLETE",
)

GECKO_BASE_URL = settings.GECKOTERMINAL_BASE_URL.rstrip("/")
GECKO_NETWORK = settings.GECKOTERMINAL_NETWORK
GECKO_TIMEOUT = float(settings.GECKOTERMINAL_TIMEOUT)
GECKO_MIN_INTERVAL = float(
    settings.GECKOTERMINAL_MIN_INTERVAL_SECONDS
)
GECKO_MAX_RETRIES = int(settings.GECKOTERMINAL_MAX_RETRIES)
GECKO_MAX_PAGES = int(settings.GECKOTERMINAL_MAX_PAGES)

GMGN_API_KEY = settings.GMGN_API_KEY
GMGN_CLI_PATH = settings.GMGN_CLI_PATH or "gmgn-cli"
GMGN_TIMEOUT = float(settings.GMGN_TIMEOUT)
GMGN_ENABLED = bool(settings.BI_GMGN_ENABLED)

_last_gecko_request_at = None
_gecko_rate_lock = threading.Lock()


def _backfill_entry_key(mint, pool_address, timeframe, aggregate):
    """Identidad estable de una tarea de backfill."""
    return json.dumps(
        [mint, pool_address, timeframe, aggregate],
        ensure_ascii=False,
        separators=(",", ":"),
    )


def _new_backfill_state():
    return {
        "version": BACKFILL_STATE_VERSION,
        "entries": {},
    }


def _validate_backfill_state(state):
    """Valida el esquema sin reparar ni descartar datos silenciosamente."""
    if not isinstance(state, dict):
        raise ValueError("Estado BI backfill inválido: objeto esperado.")

    if state.get("version") != BACKFILL_STATE_VERSION:
        raise ValueError("Versión del estado BI backfill no compatible.")

    entries = state.get("entries")
    if not isinstance(entries, dict):
        raise ValueError("Estado BI backfill inválido: entries.")

    if "scheduler" in state:
        scheduler = state["scheduler"]
        if not isinstance(scheduler, dict):
            raise ValueError("Scheduler BI backfill inválido.")

        last_served_key = scheduler.get("last_served_key")
        if last_served_key is not None and (
            not isinstance(last_served_key, str)
            or not last_served_key.strip()
        ):
            raise ValueError("Cursor de rotación BI inválido.")

    tracking = state.get("tracking", {})
    if not isinstance(tracking, dict):
        raise ValueError("Estado BI tracking inválido.")

    for key, entry in tracking.items():
        if not isinstance(key, str) or not isinstance(entry, dict):
            raise ValueError("Entrada BI tracking inválida.")

        mint = entry.get("mint")
        pool = entry.get("pool_address")
        timeframe = entry.get("timeframe")
        aggregate = entry.get("aggregate")
        status = entry.get("status")

        if not isinstance(mint, str) or not mint.strip():
            raise ValueError("Tracking BI sin mint válido.")
        if not isinstance(pool, str) or not pool.strip():
            raise ValueError("Tracking BI sin pool válido.")
        if timeframe != "minute":
            raise ValueError("Timeframe BI tracking inválido.")
        if (
            isinstance(aggregate, bool)
            or not isinstance(aggregate, int)
            or aggregate != 5
        ):
            raise ValueError("Aggregate BI tracking inválido.")
        if status not in ("ACTIVE", "EXPIRED"):
            raise ValueError("Estado BI tracking inválido.")

        expiration_reason = entry.get("expiration_reason")
        if expiration_reason is not None and (
            status != "EXPIRED"
            or expiration_reason not in TRACKING_EXPIRATION_REASONS
        ):
            raise ValueError("Motivo de expiración BI inválido.")

        if key != _backfill_entry_key(
            mint, pool, timeframe, aggregate
        ):
            raise ValueError("Identidad BI tracking inconsistente.")

        for field in (
            "start_timestamp",
            "expires_at",
            "next_timestamp",
        ):
            value = entry.get(field)
            if (
                isinstance(value, bool)
                or not isinstance(value, int)
                or value <= 0
            ):
                raise ValueError(
                    f"Timestamp BI tracking inválido: {field}."
                )

        if entry["expires_at"] <= entry["start_timestamp"]:
            raise ValueError("Ventana BI tracking inválida.")

        for field in (
            "candles_received_total",
            "candles_added_total",
            "missing_intervals_total",
        ):
            value = entry.get(field, 0)
            if (
                isinstance(value, bool)
                or not isinstance(value, int)
                or value < 0
            ):
                raise ValueError(
                    f"Contador BI tracking inválido: {field}."
                )

        last_queried = entry.get("last_queried_at")
        if last_queried is not None and (
            isinstance(last_queried, bool)
            or not isinstance(last_queried, int)
            or last_queried <= 0
        ):
            raise ValueError("last_queried_at BI inválido.")

    if "tracking_scheduler" in state:
        tracking_scheduler = state["tracking_scheduler"]
        if not isinstance(tracking_scheduler, dict):
            raise ValueError("Scheduler BI tracking inválido.")

        last_key = tracking_scheduler.get("last_served_key")
        if last_key is not None and (
            not isinstance(last_key, str) or not last_key.strip()
        ):
            raise ValueError("Cursor scheduler BI tracking inválido.")

    for key, entry in entries.items():
        if not isinstance(key, str) or not isinstance(entry, dict):
            raise ValueError("Entrada BI backfill inválida.")

        mint = entry.get("mint")
        pool = entry.get("pool_address")
        timeframe = entry.get("timeframe")
        aggregate = entry.get("aggregate")
        status = entry.get("status")

        if not isinstance(mint, str) or not mint.strip():
            raise ValueError("Entrada BI backfill sin mint válido.")
        if not isinstance(pool, str) or not pool.strip():
            raise ValueError("Entrada BI backfill sin pool válido.")
        if timeframe not in ("minute", "hour", "day"):
            raise ValueError("Timeframe BI backfill inválido.")
        if (
            isinstance(aggregate, bool)
            or not isinstance(aggregate, int)
            or aggregate < 1
        ):
            raise ValueError("Aggregate BI backfill inválido.")
        if status not in BACKFILL_STATUSES:
            raise ValueError("Estado de tarea BI backfill inválido.")

        expected_key = _backfill_entry_key(
            mint, pool, timeframe, aggregate
        )
        if key != expected_key:
            raise ValueError("Identidad de entrada BI backfill inconsistente.")

        cursor = entry.get("next_cursor")
        if cursor is not None and (
            isinstance(cursor, bool)
            or not isinstance(cursor, int)
            or cursor <= 0
        ):
            raise ValueError("Cursor BI backfill inválido.")

    return state


def load_backfill_state(path=None):
    """Carga el estado; un archivo corrupto nunca se trata como vacío."""
    state_file = Path(path or BACKFILL_STATE_FILE)

    try:
        with state_file.open("r", encoding="utf-8") as file:
            state = json.load(file)
    except FileNotFoundError:
        return _new_backfill_state()
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(
            f"No se puede cargar el estado BI backfill: "
            f"{type(exc).__name__}"
        ) from None

    return _validate_backfill_state(state)


def save_backfill_state(state, path=None):
    """Guarda el estado BI con reemplazo atómico."""
    _validate_backfill_state(state)

    state_file = Path(path or BACKFILL_STATE_FILE)
    state_file.parent.mkdir(parents=True, exist_ok=True)

    fd, name = tempfile.mkstemp(
        prefix=f".{state_file.name}.",
        suffix=".tmp",
        dir=str(state_file.parent),
    )
    temporary = Path(name)

    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(
                state,
                file,
                indent=2,
                ensure_ascii=False,
                allow_nan=False,
            )
            file.flush()
            os.fsync(file.fileno())

        os.replace(temporary, state_file)

    except Exception:
        temporary.unlink(missing_ok=True)
        raise

    return state_file


class MarketDataProviderError(RuntimeError):
    """Provider request or payload failed."""


def _backfill_error_details(error):
    """Return bounded diagnostics without persisting credentials or URLs."""
    message = " ".join(str(error).split())
    message = re.sub(r"https?://\\S+", "[URL_REDACTED]", message)
    message = re.sub(
        r"(?i)\\b(api[_-]?key|token|secret|authorization)\\b"
        r"\\s*[:=]\\s*['\\\"]?[^,\\s'\\\"]+",
        r"\\1=[REDACTED]",
        message,
    )
    message = re.sub(
        r"(?i)\\bBearer\\s+\\S+", "Bearer [REDACTED]", message
    )
    message = message[:180]
    return {
        "last_error": f"{type(error).__name__}: {message}"[:240],
        "last_error_at": datetime.now(timezone.utc).isoformat(),
    }


def _finite_number(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _epoch_seconds(value):
    number = _finite_number(value)
    if number is None or number <= 0:
        return None

    # Defensive compatibility for millisecond timestamps.
    if number > 100_000_000_000:
        number /= 1000.0

    return int(number)


def _iso_timestamp(epoch_seconds):
    return datetime.fromtimestamp(
        epoch_seconds,
        timezone.utc,
    ).isoformat()


def _respect_gecko_rate_limit():
    """Serialize GeckoTerminal calls and keep a conservative interval."""
    global _last_gecko_request_at

    with _gecko_rate_lock:
        now = time.monotonic()

        if _last_gecko_request_at is not None:
            elapsed = now - _last_gecko_request_at
            remaining = GECKO_MIN_INTERVAL - elapsed

            if remaining > 0:
                time.sleep(remaining)

        _last_gecko_request_at = time.monotonic()


def _retry_after_seconds(response, attempt):
    headers = getattr(response, "headers", {}) or {}
    raw = headers.get("Retry-After")

    wait = _finite_number(raw)
    if wait is None:
        wait = min(2 ** attempt, 30.0)

    return max(0.0, min(wait, 60.0))


def _gecko_get_json(url, params, request_budget=None):
    """Realiza peticiones Gecko y contabiliza cada intento HTTP real."""
    last_status = None

    for attempt in range(GECKO_MAX_RETRIES + 1):
        if request_budget is not None:
            maximum = request_budget["max_requests"]
            used = request_budget["used"]

            if used >= maximum:
                raise MarketDataProviderError(
                    "BI_REQUEST_BUDGET_EXHAUSTED"
                )

        _respect_gecko_rate_limit()

        if request_budget is not None:
            request_budget["used"] += 1

        try:
            response = requests.get(
                url,
                params=params,
                headers={
                    "Accept": "application/json;version=20230203",
                    "User-Agent": "GAT-BI/1.0",
                },
                timeout=GECKO_TIMEOUT,
            )
        except requests.RequestException as exc:
            if attempt >= GECKO_MAX_RETRIES:
                raise MarketDataProviderError(
                    "GeckoTerminal transport failure"
                ) from exc

            time.sleep(min(2 ** attempt, 30))
            continue

        status = int(response.status_code)
        last_status = status

        if status == 429 or status in (408, 500, 502, 503, 504):
            if attempt >= GECKO_MAX_RETRIES:
                raise MarketDataProviderError(
                    f"GeckoTerminal HTTP {status}"
                )

            time.sleep(_retry_after_seconds(response, attempt))
            continue

        if status >= 400:
            raise MarketDataProviderError(
                f"GeckoTerminal HTTP {status}"
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise MarketDataProviderError(
                "GeckoTerminal returned invalid JSON"
            ) from exc

        if not isinstance(payload, dict):
            raise MarketDataProviderError(
                "GeckoTerminal JSON response is not an object"
            )

        return payload

    raise MarketDataProviderError(
        f"GeckoTerminal request failed; status={last_status}"
    )


def _normalize_gecko_rows(
    rows,
    mint,
    pool_address,
    timeframe,
    aggregate,
):
    if not isinstance(rows, list):
        return []

    received_at = datetime.now(timezone.utc).isoformat()
    candles = []
    seen = set()

    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) < 6:
            continue

        timestamp = _epoch_seconds(row[0])
        open_price = _finite_number(row[1])
        high_price = _finite_number(row[2])
        low_price = _finite_number(row[3])
        close_price = _finite_number(row[4])
        volume_usd = _finite_number(row[5])

        prices = (open_price, high_price, low_price, close_price)

        if (
            timestamp is None
            or any(value is None or value <= 0 for value in prices)
            or volume_usd is None
            or volume_usd < 0
        ):
            continue

        if high_price < max(open_price, close_price, low_price):
            continue
        if low_price > min(open_price, close_price, high_price):
            continue

        if timestamp in seen:
            continue
        seen.add(timestamp)

        candles.append({
            "schema_version": 1,
            "source": "geckoterminal",
            "chain": "solana",
            "mint": mint,
            "pool_address": pool_address,
            "timeframe": timeframe,
            "aggregate": aggregate,
            "timestamp": timestamp,
            "candle_open_at": _iso_timestamp(timestamp),
            "open": open_price,
            "high": high_price,
            "low": low_price,
            "close": close_price,
            "volume_usd": volume_usd,
            "volume_token": None,
            "has_market_activity": volume_usd > 0,
            "is_empty_interval": volume_usd == 0,
            "source_observed_at": received_at,
        })

    return sorted(candles, key=lambda item: item["timestamp"])


def fetch_gecko_ohlcv(
    mint,
    pool_address,
    from_timestamp=None,
    to_timestamp=None,
    timeframe="minute",
    aggregate=5,
    limit=1000,
    max_pages=None,
    request_budget=None,
    return_metadata=False,
    include_empty_intervals=False,
):
    """Fetch OHLCV candles, optionally returning pagination metadata.

    `token=mint` identifies the pool side to quote.
    OHLCV values are normalized to USD.

    When return_metadata=True, returns:
        {
            "candles": [...],
            "pagination": {
                "pages_fetched": int,
                "oldest_timestamp": int | None,
                "next_cursor": int | None,
                "reached_start": bool,
                "provider_exhausted": bool,
                "has_more": bool | None,
                "pagination_error": bool,
                "stop_reason": str,
            },
        }

    A None has_more means pagination could not be safely determined.
    """
    if not isinstance(mint, str) or not mint.strip():
        raise ValueError("mint requerido.")
    if not isinstance(pool_address, str) or not pool_address.strip():
        raise ValueError("pool_address requerido.")
    if timeframe not in ("minute", "hour", "day"):
        raise ValueError("timeframe debe ser minute, hour o day.")
    if not isinstance(aggregate, int) or isinstance(aggregate, bool):
        raise ValueError("aggregate debe ser entero.")
    if aggregate < 1:
        raise ValueError("aggregate debe ser positivo.")
    if not isinstance(return_metadata, bool):
        raise ValueError("return_metadata debe ser booleano.")
    if not isinstance(include_empty_intervals, bool):
        raise ValueError(
            "include_empty_intervals debe ser booleano."
        )

    limit = max(1, min(int(limit), 1000))
    pages = GECKO_MAX_PAGES if max_pages is None else max_pages
    pages = max(1, min(int(pages), 10))

    start = (
        _epoch_seconds(from_timestamp)
        if from_timestamp is not None
        else None
    )
    end = (
        _epoch_seconds(to_timestamp)
        if to_timestamp is not None
        else None
    )

    if start is not None and end is not None and start > end:
        raise ValueError("from_timestamp no puede superar to_timestamp.")

    url = (
        f"{GECKO_BASE_URL}/networks/{GECKO_NETWORK}"
        f"/pools/{pool_address.strip()}/ohlcv/{timeframe}"
    )

    cursor = end
    by_timestamp = {}

    pagination = {
        "pages_fetched": 0,
        "oldest_timestamp": None,
        "next_cursor": None,
        "reached_start": False,
        "provider_exhausted": False,
        "has_more": False,
        "pagination_error": False,
        "stop_reason": None,
    }

    for _ in range(pages):
        params = {
            "aggregate": aggregate,
            "limit": limit,
            "currency": "usd",
            "token": mint.strip(),
            "include_empty_intervals": include_empty_intervals,
        }
        if cursor is not None:
            params["before_timestamp"] = cursor

        if request_budget is None:
            payload = _gecko_get_json(url, params)
        else:
            payload = _gecko_get_json(
                url,
                params,
                request_budget=request_budget,
            )

        pagination["pages_fetched"] += 1

        data = payload.get("data")
        attributes = (
            data.get("attributes")
            if isinstance(data, dict)
            else None
        )
        rows = (
            attributes.get("ohlcv_list")
            if isinstance(attributes, dict)
            else None
        )

        if not isinstance(rows, list) or not rows:
            pagination["provider_exhausted"] = True
            pagination["stop_reason"] = "EMPTY_PAGE"
            break

        page = _normalize_gecko_rows(
            rows,
            mint.strip(),
            pool_address.strip(),
            timeframe,
            aggregate,
        )

        for candle in page:
            timestamp = candle["timestamp"]
            if start is not None and timestamp < start:
                continue
            if end is not None and timestamp > end:
                continue
            by_timestamp[timestamp] = candle

        raw_timestamps = [
            _epoch_seconds(row[0])
            for row in rows
            if isinstance(row, (list, tuple)) and row
        ]
        raw_timestamps = [
            value for value in raw_timestamps if value is not None
        ]

        if not raw_timestamps:
            pagination["pagination_error"] = True
            pagination["has_more"] = None
            pagination["stop_reason"] = "NO_VALID_TIMESTAMPS"
            break

        oldest = min(raw_timestamps)
        previous_oldest = pagination["oldest_timestamp"]
        pagination["oldest_timestamp"] = (
            oldest
            if previous_oldest is None
            else min(previous_oldest, oldest)
        )

        if start is not None and oldest <= start:
            pagination["reached_start"] = True
            pagination["stop_reason"] = "START_REACHED"
            break

        if len(rows) < limit:
            pagination["provider_exhausted"] = True
            pagination["stop_reason"] = "PROVIDER_EXHAUSTED"
            break

        next_cursor = oldest - 1
        if cursor is not None and next_cursor >= cursor:
            pagination["pagination_error"] = True
            pagination["has_more"] = None
            pagination["stop_reason"] = "CURSOR_NO_PROGRESS"
            break

        cursor = next_cursor
        pagination["next_cursor"] = cursor
        pagination["has_more"] = True
        pagination["stop_reason"] = "PAGE_LIMIT"

    candles = [
        by_timestamp[timestamp]
        for timestamp in sorted(by_timestamp)
    ]

    if return_metadata:
        return {
            "candles": candles,
            "pagination": pagination,
        }

    return candles

def _dedupe_key(item):
    return (
        item.get("source"),
        item.get("chain"),
        item.get("mint"),
        item.get("pool_address"),
        item.get("timeframe"),
        item.get("aggregate"),
        item.get("timestamp"),
    )


def _candle_is_final(candle):
    """Indica si el proveedor observó la vela después de su cierre."""
    if not isinstance(candle, dict):
        return False

    seconds_by_timeframe = {
        "minute": 60,
        "hour": 3600,
        "day": 86400,
    }

    timeframe = candle.get("timeframe")
    aggregate = candle.get("aggregate")
    timestamp = candle.get("timestamp")

    if (
        timeframe not in seconds_by_timeframe
        or isinstance(aggregate, bool)
        or not isinstance(aggregate, int)
        or aggregate < 1
        or isinstance(timestamp, bool)
        or not isinstance(timestamp, int)
        or timestamp <= 0
    ):
        return False

    observed_at = _parse_history_timestamp(
        candle.get("source_observed_at")
    )
    close_at = (
        timestamp
        + seconds_by_timeframe[timeframe] * aggregate
    )
    return observed_at is not None and observed_at >= close_at


def append_candles(candles, path=None):
    """Añade velas nuevas y permite una versión final tras una provisional."""
    if not isinstance(candles, list):
        raise ValueError("candles debe ser una lista.")

    if not candles:
        return 0

    output = Path(path or OUTPUT_FILE)

    # Cada identidad conserva si ya existe y si tiene versión definitiva.
    existing = {}

    if output.exists():
        with output.open("r", encoding="utf-8") as file:
            for line in file:
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue

                if not isinstance(row, dict):
                    continue

                key = _dedupe_key(row)
                state = existing.setdefault(
                    key,
                    {"exists": False, "final": False},
                )
                state["exists"] = True
                state["final"] = (
                    state["final"] or _candle_is_final(row)
                )

    pending = []

    for candle in candles:
        if not isinstance(candle, dict):
            continue

        identity_fields = (
            "source", "chain", "mint", "pool_address", "timeframe",
        )
        if any(
            not isinstance(candle.get(field), str)
            or not candle[field].strip()
            for field in identity_fields
        ):
            continue

        aggregate = candle.get("aggregate")
        timestamp = candle.get("timestamp")

        if (
            isinstance(aggregate, bool)
            or not isinstance(aggregate, int)
            or aggregate < 1
            or isinstance(timestamp, bool)
            or not isinstance(timestamp, int)
            or timestamp <= 0
        ):
            continue

        key = _dedupe_key(candle)
        is_final = _candle_is_final(candle)
        previous = existing.get(key)

        if previous is not None:
            # No repetir provisionales ni definitivas.
            # Sí aceptar la primera definitiva que sustituya una provisional.
            if previous["final"] or not is_final:
                continue

        try:
            encoded = json.dumps(
                candle,
                ensure_ascii=False,
                separators=(",", ":"),
                allow_nan=False,
            )
        except (TypeError, ValueError):
            continue

        pending.append(encoded)
        existing[key] = {
            "exists": True,
            "final": is_final or (
                previous["final"] if previous else False
            ),
        }

    if not pending:
        return 0

    output.parent.mkdir(parents=True, exist_ok=True)

    with output.open("a", encoding="utf-8") as file:
        for encoded in pending:
            file.write(encoded + "\n")
        file.flush()

    return len(pending)


def collect_gecko_ohlcv(
    mint,
    pool_address,
    from_timestamp=None,
    to_timestamp=None,
    timeframe="minute",
    aggregate=5,
    limit=1000,
    max_pages=None,
    output_path=None,
):
    try:
        candles = fetch_gecko_ohlcv(
            mint=mint,
            pool_address=pool_address,
            from_timestamp=from_timestamp,
            to_timestamp=to_timestamp,
            timeframe=timeframe,
            aggregate=aggregate,
            limit=limit,
            max_pages=max_pages,
            include_empty_intervals=True,
        )
        added = append_candles(candles, path=output_path)

        return {
            "status": "OK" if candles else "NO_DATA",
            "provider": "geckoterminal",
            "mint": mint,
            "candles_received": len(candles),
            "candles_added": added,
            "output": str(output_path or OUTPUT_FILE),
        }
    except (MarketDataProviderError, ValueError, OSError) as exc:
        return {
            "status": "ERROR",
            "provider": "geckoterminal",
            "mint": mint,
            "error": str(exc),
            "candles_received": 0,
            "candles_added": 0,
        }


def _parse_history_timestamp(value):
    """Convierte una fecha ISO del historial a Unix seconds."""
    if not isinstance(value, str) or not value.strip():
        return None

    try:
        parsed = datetime.fromisoformat(
            value.strip().replace("Z", "+00:00")
        )
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return int(parsed.timestamp())
    except (ValueError, OverflowError, OSError):
        return None



def _schedule_backfill_eligible(eligible, state):
    """Prioriza un token nuevo y rota justamente los demás pendientes.

    La prioridad se concede al token sin entrada de backfill cuya primera
    observación de mercado sea más reciente. Todos los demás trabajos activos,
    incluidos los tokens nuevos restantes, participan en una rotación estable.

    Las tareas terminales y las que carecen de timestamp se devuelven al final:
    no consumen solicitudes del proveedor.
    """
    scheduler = state.setdefault(
        "scheduler",
        {"last_served_key": None},
    )

    active = []
    inactive = []

    for item in eligible:
        mint, record, pool, pool_source = item

        key = _backfill_entry_key(
            mint, pool, "minute", 5
        )
        entry = state["entries"].get(key)

        start_timestamp = (
            _parse_history_timestamp(
                record.get("first_market_observation_at")
            )
            or _parse_history_timestamp(record.get("first_seen_at"))
        )

        if start_timestamp is None:
            inactive.append((item, key))
            continue

        if entry is not None and entry["status"] in (
            "COMPLETED",
            "PROVIDER_EXHAUSTED",
        ):
            inactive.append((item, key))
            continue

        observed_at = (
            _parse_history_timestamp(
                record.get("first_market_observation_at")
            )
            or start_timestamp
        )

        active.append({
            "item": item,
            "key": key,
            "mint": mint,
            "is_new": entry is None,
            "observed_at": observed_at,
        })

    new_tasks = [
        task for task in active
        if task["is_new"]
    ]

    priority = (
        max(
            new_tasks,
            key=lambda task: (
                task["observed_at"],
                task["mint"],
                task["key"],
            ),
        )
        if new_tasks
        else None
    )

    rotating = [
        task for task in active
        if task is not priority
    ]
    rotating.sort(
        key=lambda task: (
            task["observed_at"],
            task["mint"],
            task["key"],
        ),
        reverse=True,
    )

    last_served_key = scheduler.get("last_served_key")
    last_index = next(
        (
            index
            for index, task in enumerate(rotating)
            if task["key"] == last_served_key
        ),
        None,
    )

    if last_index is not None:
        next_index = last_index + 1
        rotating = (
            rotating[next_index:]
            + rotating[:next_index]
        )

    ordered = []

    if priority is not None:
        ordered.append(priority)

    ordered.extend(rotating)

    scheduled = [
        (task["item"], task["key"], task is priority)
        for task in ordered
    ]

    scheduled.extend(
        (item, key, False)
        for item, key in inactive
    )

    return scheduled



def _load_valid_ohlcv_timestamps(path):
    """Carga timestamps OHLCV utilizables por el simulador.

    Excluye velas que el proveedor observó antes de su cierre y valida
    identidad, OHLC, volumen y candle_open_at cuando está presente.
    """
    source = Path(path or OUTPUT_FILE)
    timestamps_by_key = {}
    interval = 300

    if not source.exists():
        return timestamps_by_key

    with source.open("r", encoding="utf-8") as file:
        for line in file:
            if not line.strip():
                continue

            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue

            if not isinstance(item, dict):
                continue

            mint = item.get("mint")
            pool = item.get("pool_address")
            timeframe = item.get("timeframe")
            aggregate = item.get("aggregate")
            timestamp = item.get("timestamp")

            if (
                not isinstance(mint, str)
                or not mint.strip()
                or not isinstance(pool, str)
                or not pool.strip()
                or timeframe != "minute"
                or isinstance(aggregate, bool)
                or aggregate != 5
                or isinstance(timestamp, bool)
                or not isinstance(timestamp, int)
                or timestamp <= 0
            ):
                continue

            # Una vela solo es utilizable cuando el proveedor la observó
            # en o después de su cierre real.
            observed_at = _parse_history_timestamp(
                item.get("source_observed_at")
            )
            candle_close_at = timestamp + interval

            if (
                observed_at is None
                or observed_at < candle_close_at
            ):
                continue

            supplied_open_at = item.get("candle_open_at")
            if supplied_open_at is not None:
                parsed_open_at = _parse_history_timestamp(
                    supplied_open_at
                )
                if parsed_open_at != timestamp:
                    continue

            open_price = _finite_number(item.get("open"))
            high_price = _finite_number(item.get("high"))
            low_price = _finite_number(item.get("low"))
            close_price = _finite_number(item.get("close"))
            volume_usd = _finite_number(item.get("volume_usd"))

            prices = (
                open_price,
                high_price,
                low_price,
                close_price,
            )

            if (
                any(value is None or value <= 0 for value in prices)
                or volume_usd is None
                or volume_usd < 0
                or high_price < max(
                    open_price, close_price, low_price
                )
                or low_price > min(
                    open_price, close_price, high_price
                )
            ):
                continue

            key = _backfill_entry_key(
                mint.strip(),
                pool.strip(),
                "minute",
                5,
            )
            timestamps_by_key.setdefault(key, set()).add(timestamp)

    return timestamps_by_key


def _load_latest_ohlcv_timestamps(path):
    """Devuelve la última vela válida por identidad de mercado."""
    valid_timestamps = _load_valid_ohlcv_timestamps(path)

    return {
        key: max(timestamps)
        for key, timestamps in valid_timestamps.items()
        if timestamps
    }



def _ensure_tracking_entries(
    eligible,
    state,
    output_path,
    current_epoch,
    state_path=None,
):
    """Crea y reconcilia tracking usando únicamente velas válidas."""
    interval = 300
    window_seconds = int(
        float(settings.PAPER_MAX_HOLD_HOURS) * 3600
    )

    tracking = state.setdefault("tracking", {})
    timestamps_by_key = _load_valid_ohlcv_timestamps(output_path)
    created = set()
    changed = False

    for mint, record, pool, pool_source in eligible:
        key = _backfill_entry_key(mint, pool, "minute", 5)
        backfill = state["entries"].get(key)

        if not isinstance(backfill, dict):
            continue

        if backfill.get("status") not in (
            "COMPLETED",
            "PROVIDER_EXHAUSTED",
        ):
            continue

        existing = tracking.get(key)
        is_new = not isinstance(existing, dict)

        first_timestamp = (
            _parse_history_timestamp(
                record.get("first_market_observation_at")
            )
            or _parse_history_timestamp(record.get("first_seen_at"))
        )

        if first_timestamp is None:
            continue

        if is_new:
            expires_at = first_timestamp + window_seconds
            expired_before_tracking = current_epoch >= expires_at

            start_timestamp = (
                (first_timestamp + interval - 1) // interval
            ) * interval
            entry = {
                "mint": mint,
                "pool_address": pool,
                "timeframe": "minute",
                "aggregate": 5,
                "status": (
                    "EXPIRED"
                    if expired_before_tracking
                    else "ACTIVE"
                ),
                "backfill_status": backfill.get("status"),
                "first_market_observation_at": (
                    record.get("first_market_observation_at")
                    or record.get("first_seen_at")
                ),
                "start_timestamp": start_timestamp,
                "expires_at": expires_at,
                "next_timestamp": start_timestamp,
                "last_observed_timestamp": None,
                "last_queried_at": None,
                "candles_received_total": 0,
                "candles_added_total": 0,
                "missing_intervals_total": 0,
            }

            if expired_before_tracking:
                entry["expiration_reason"] = (
                    "WINDOW_ELAPSED_BEFORE_TRACKING"
                )

            created.add(key)
        else:
            entry = dict(existing)

            # Un estado terminal nunca vuelve a ACTIVE.
            if entry.get("status") == "EXPIRED":
                continue

            start_timestamp = entry.get("start_timestamp")
            expires_at = entry.get("expires_at")

            if (
                isinstance(start_timestamp, bool)
                or not isinstance(start_timestamp, int)
                or isinstance(expires_at, bool)
                or not isinstance(expires_at, int)
                or start_timestamp <= 0
                or expires_at <= start_timestamp
            ):
                start_timestamp = (
                    (first_timestamp + interval - 1) // interval
                ) * interval
                expires_at = first_timestamp + window_seconds

            entry.update({
                "mint": mint,
                "pool_address": pool,
                "timeframe": "minute",
                "aggregate": 5,
                "backfill_status": backfill.get("status"),
                "start_timestamp": start_timestamp,
                "expires_at": expires_at,
            })

        last_allowed_open = (
            (expires_at - interval) // interval
        ) * interval

        valid_timestamps = sorted(
            timestamp
            for timestamp in timestamps_by_key.get(key, set())
            if start_timestamp <= timestamp <= last_allowed_open
        )

        latest_timestamp = (
            valid_timestamps[-1] if valid_timestamps else None
        )

        valid_set = set(valid_timestamps)
        missing = (
            [
                timestamp
                for timestamp in range(
                    start_timestamp,
                    latest_timestamp + interval,
                    interval,
                )
                if timestamp not in valid_set
            ]
            if latest_timestamp is not None
            else []
        )

        next_timestamp = (
            missing[0]
            if missing
            else (
                latest_timestamp + interval
                if latest_timestamp is not None
                else start_timestamp
            )
        )

        entry["next_timestamp"] = next_timestamp
        entry["last_observed_timestamp"] = latest_timestamp
        entry["missing_intervals_total"] = len(missing)

        # El vencimiento temporal es independiente del cursor.
        # Una entrada EXPIRED nunca se reactiva.
        if entry.get("status") != "EXPIRED":
            if current_epoch >= expires_at:
                entry["status"] = "EXPIRED"
                entry["expiration_reason"] = "WINDOW_ELAPSED"
            elif next_timestamp > last_allowed_open:
                entry["status"] = "EXPIRED"
                entry["expiration_reason"] = "WINDOW_COMPLETE"
            else:
                entry["status"] = "ACTIVE"
                entry.pop("expiration_reason", None)

        tracking[key] = entry
        if is_new or entry != existing:
            changed = True

    if changed:
        save_backfill_state(state, state_path)

    return created



def _schedule_tracking_entries(state):
    """Rota el seguimiento por antigüedad de consulta y cursor pendiente."""
    tracking = state.get("tracking", {})
    active = [
        (key, entry)
        for key, entry in tracking.items()
        if isinstance(entry, dict)
        and entry.get("status") == "ACTIVE"
    ]

    active.sort(
        key=lambda item: (
            item[1].get("last_queried_at") or 0,
            item[1]["next_timestamp"],
            item[1]["expires_at"],
            item[0],
        )
    )

    scheduler = state.setdefault(
        "tracking_scheduler",
        {"last_served_key": None},
    )

    last_key = scheduler.get("last_served_key")
    last_index = next(
        (
            index
            for index, (key, _) in enumerate(active)
            if key == last_key
        ),
        None,
    )

    if last_index is not None:
        offset = last_index + 1
        active = active[offset:] + active[:offset]

    return active


def _collect_tracking_market_data(
    state,
    budget,
    output_path,
    current_epoch,
    skip_keys=None,
    state_path=None,
):
    """Recoge velas cerradas posteriores al backfill, sin moverlo.

    El cursor avanza solo hasta la última vela válida persistida.
    Las ausencias entre velas observadas se contabilizan como huecos.
    """
    interval = 300
    skip_keys = set(skip_keys or ())
    results = []

    latest_closed_open = (
        (current_epoch // interval) * interval
    ) - interval

    for key, tracking in _schedule_tracking_entries(state):
        if key in skip_keys:
            continue

        mint = tracking["mint"]
        pool = tracking["pool_address"]
        expires_at = tracking["expires_at"]

        last_allowed_open = (
            (expires_at - interval) // interval
        ) * interval

        # No consultar al proveedor después del vencimiento,
        # aunque todavía existan huecos recuperables.
        expiration_reason = None

        if current_epoch >= expires_at:
            expiration_reason = "WINDOW_ELAPSED"
        elif tracking["next_timestamp"] > last_allowed_open:
            expiration_reason = "WINDOW_COMPLETE"

        if expiration_reason is not None:
            previous_tracking = dict(tracking)
            tracking["status"] = "EXPIRED"
            tracking["expiration_reason"] = expiration_reason

            try:
                save_backfill_state(state, state_path)
            except (OSError, ValueError) as exc:
                tracking.clear()
                tracking.update(previous_tracking)

                results.append({
                    "mint": mint,
                    "pool_address": pool,
                    "status": "TRACKING_ERROR",
                    "tracking_status": tracking["status"],
                    "error": type(exc).__name__,
                })
                continue

            results.append({
                "mint": mint,
                "pool_address": pool,
                "status": "TRACKING_EXPIRED",
                "tracking_status": "EXPIRED",
                "expiration_reason": expiration_reason,
                "candles_added": 0,
            })
            continue

        request_start = tracking["next_timestamp"]
        request_end = min(
            latest_closed_open,
            last_allowed_open,
        )

        if request_start > request_end:
            results.append({
                "mint": mint,
                "pool_address": pool,
                "status": "WAITING_FOR_CLOSED_CANDLE",
                "tracking_status": "ACTIVE",
                "candles_added": 0,
            })
            continue

        if budget["used"] >= budget["max_requests"]:
            results.append({
                "mint": mint,
                "pool_address": pool,
                "status": "BUDGET_EXHAUSTED",
                "tracking_status": "ACTIVE",
                "candles_added": 0,
            })
            continue

        scheduler = state.setdefault(
            "tracking_scheduler",
            {"last_served_key": None},
        )
        scheduler["last_served_key"] = key

        previous_tracking = dict(tracking)

        try:
            page_result = fetch_gecko_ohlcv(
                mint=mint,
                pool_address=pool,
                from_timestamp=request_start,
                to_timestamp=request_end,
                timeframe="minute",
                aggregate=5,
                limit=1000,
                max_pages=1,
                request_budget=budget,
                return_metadata=True,
                include_empty_intervals=True,
            )

            if not isinstance(page_result, dict):
                raise ValueError("Tracking: respuesta inválida.")

            candles = page_result.get("candles")
            pagination = page_result.get("pagination")

            if not isinstance(candles, list):
                raise ValueError("Tracking: candles inválidas.")
            if not isinstance(pagination, dict):
                raise ValueError("Tracking: pagination inválida.")

            if (
                pagination.get("pagination_error") is not False
                or pagination.get("has_more") is None
                or pagination.get("has_more") is True
            ):
                raise ValueError(
                    "Tracking: página incompleta o paginación insegura."
                )

            valid_candles = []
            timestamps = set()

            for candle in candles:
                if not isinstance(candle, dict):
                    continue

                timestamp = candle.get("timestamp")
                observed_at = _parse_history_timestamp(
                    candle.get("source_observed_at")
                )

                if (
                    candle.get("mint") != mint
                    or candle.get("pool_address") != pool
                    or candle.get("timeframe") != "minute"
                    or candle.get("aggregate") != 5
                    or isinstance(timestamp, bool)
                    or not isinstance(timestamp, int)
                    or timestamp % interval != 0
                    or timestamp < request_start
                    or timestamp > request_end
                    or timestamp + interval > current_epoch
                    or timestamp + interval > expires_at
                    or observed_at is None
                    or observed_at < timestamp + interval
                    or timestamp in timestamps
                ):
                    continue

                timestamps.add(timestamp)
                valid_candles.append(candle)

            added = append_candles(
                valid_candles,
                path=output_path,
            ) if valid_candles else 0

            tracking["last_queried_at"] = current_epoch
            tracking.pop("last_error", None)


            # Reconciliar el archivo completo: no acumular huecos por consulta.
            timestamps_by_key = _load_valid_ohlcv_timestamps(output_path)
            valid_timestamps = sorted(
                timestamp
                for timestamp in timestamps_by_key.get(key, set())
                if tracking["start_timestamp"] <= timestamp
                <= last_allowed_open
            )

            latest_timestamp = (
                valid_timestamps[-1] if valid_timestamps else None
            )
            valid_set = set(valid_timestamps)

            missing_timestamps = (
                [
                    timestamp
                    for timestamp in range(
                        tracking["start_timestamp"],
                        latest_timestamp + interval,
                        interval,
                    )
                    if timestamp not in valid_set
                ]
                if latest_timestamp is not None
                else []
            )

            missing_intervals = len(missing_timestamps)

            tracking["last_queried_at"] = current_epoch
            tracking.pop("last_error", None)
            tracking["last_observed_timestamp"] = latest_timestamp
            tracking["missing_intervals_total"] = missing_intervals

            if missing_timestamps:
                tracking["next_timestamp"] = missing_timestamps[0]
            elif latest_timestamp is not None:
                tracking["next_timestamp"] = latest_timestamp + interval
            else:
                tracking["next_timestamp"] = tracking["start_timestamp"]

            tracking["candles_received_total"] += len(timestamps)
            tracking["candles_added_total"] += added

            if current_epoch >= expires_at:
                tracking["status"] = "EXPIRED"
                tracking["expiration_reason"] = "WINDOW_ELAPSED"
            elif tracking["next_timestamp"] > last_allowed_open:
                tracking["status"] = "EXPIRED"
                tracking["expiration_reason"] = "WINDOW_COMPLETE"
            else:
                tracking["status"] = "ACTIVE"
                tracking.pop("expiration_reason", None)

            save_backfill_state(state, state_path)

            results.append({
                "mint": mint,
                "pool_address": pool,
                "status": "OK" if valid_candles else "NO_DATA",
                "tracking_status": tracking["status"],
                "candles_received": len(valid_candles),
                "candles_added": added,
                "missing_intervals": missing_intervals,
                "next_timestamp": tracking["next_timestamp"],
            })

        except MarketDataProviderError as exc:
            if "BI_REQUEST_BUDGET_EXHAUSTED" in str(exc):
                results.append({
                    "mint": mint,
                    "pool_address": pool,
                    "status": "BUDGET_EXHAUSTED",
                    "tracking_status": tracking["status"],
                    "candles_added": 0,
                })
                continue

            tracking["last_queried_at"] = current_epoch
            tracking["last_error"] = type(exc).__name__

            try:
                save_backfill_state(state, state_path)
            except (OSError, ValueError):
                tracking.clear()
                tracking.update(previous_tracking)

            results.append({
                "mint": mint,
                "pool_address": pool,
                "status": "TRACKING_ERROR",
                "tracking_status": tracking["status"],
                "error": type(exc).__name__,
                "candles_added": 0,
            })

        except (ValueError, OSError) as exc:
            tracking["last_queried_at"] = current_epoch
            tracking["last_error"] = type(exc).__name__

            try:
                save_backfill_state(state, state_path)
            except (OSError, ValueError):
                tracking.clear()
                tracking.update(previous_tracking)

            results.append({
                "mint": mint,
                "pool_address": pool,
                "status": "TRACKING_ERROR",
                "tracking_status": tracking["status"],
                "error": type(exc).__name__,
                "candles_added": 0,
            })

    return results


def collect_pending_market_data(
    history_path=None,
    output_path=None,
    max_requests=None,
    now=None,
    state_path=None,
):
    """Recolecta una página por token y reanuda el backfill desde su cursor."""
    if not settings.BI_MARKET_DATA_ENABLED:
        return {
            "status": "DISABLED",
            "tokens_checked": 0,
            "requests_used": 0,
            "tokens": [],
        }

    history_file = Path(
        history_path
        or Path(settings.DATA_DIR) / "scout_history.json"
    )

    if max_requests is None:
        max_requests = int(
            settings.BI_MARKET_DATA_MAX_REQUESTS_PER_CYCLE
        )

    if (
        isinstance(max_requests, bool)
        or not isinstance(max_requests, int)
        or max_requests < 1
    ):
        raise ValueError("max_requests debe ser entero positivo.")

    try:
        with history_file.open("r", encoding="utf-8") as file:
            history = json.load(file)
    except FileNotFoundError:
        return {
            "status": "HISTORY_NOT_FOUND",
            "tokens_checked": 0,
            "requests_used": 0,
            "tokens": [],
        }
    except (OSError, json.JSONDecodeError):
        return {
            "status": "HISTORY_READ_ERROR",
            "tokens_checked": 0,
            "requests_used": 0,
            "tokens": [],
        }

    if not isinstance(history, dict):
        return {
            "status": "INVALID_HISTORY",
            "tokens_checked": 0,
            "requests_used": 0,
            "tokens": [],
        }

    current_epoch = (
        int(now.timestamp())
        if isinstance(now, datetime)
        else int(datetime.now(timezone.utc).timestamp())
    )

    if state_path is not None:
        state_file = Path(state_path)
    elif output_path is not None:
        # Aislar las pruebas y los colectores con rutas de salida explícitas.
        state_file = Path(output_path).parent / "bi_backfill_state.json"
    else:
        state_file = Path(BACKFILL_STATE_FILE)

    try:
        state = load_backfill_state(state_file)
    except ValueError as exc:
        return {
            "status": "BACKFILL_STATE_ERROR",
            "tokens_checked": 0,
            "requests_used": 0,
            "tokens": [],
            "error": str(exc),
        }

    configured_max_requests = max_requests

    budget = {
        "max_requests": max_requests,
        "used": 0,
    }

    results = []
    eligible = []

    for mint, record in history.items():
        if not isinstance(record, dict):
            continue

        if not isinstance(mint, str) or not mint.strip():
            results.append({
                "mint": str(mint),
                "status": "INVALID_MINT",
            })
            continue

        first_pool = record.get("first_market_pair_address")
        last_pool = record.get("last_pair_address")

        if isinstance(first_pool, str) and first_pool.strip():
            pool = first_pool.strip()
            pool_source = "FIRST_MARKET_OBSERVATION"
        elif isinstance(last_pool, str) and last_pool.strip():
            pool = last_pool.strip()
            pool_source = "LAST_MARKET_OBSERVATION_FALLBACK"
        else:
            results.append({
                "mint": mint,
                "status": "MISSING_POOL_ADDRESS",
            })
            continue

        eligible.append((mint, record, pool, pool_source))

    tracking_created_before = _ensure_tracking_entries(
        eligible,
        state,
        output_path,
        current_epoch,
        state_path=state_file,
    )

    latest_closed_open = (
        (current_epoch // 300) * 300
    ) - 300

    active_tracking_due = any(
        entry.get("status") == "ACTIVE"
        and entry.get("next_timestamp") <= latest_closed_open
        for entry in state.get("tracking", {}).values()
        if isinstance(entry, dict)
    )

    pending_backfill = any(
        (
            state["entries"].get(
                _backfill_entry_key(mint, pool, "minute", 5)
            ) is None
            or state["entries"][
                _backfill_entry_key(mint, pool, "minute", 5)
            ].get("status") not in (
                "COMPLETED",
                "PROVIDER_EXHAUSTED",
            )
        )
        for mint, record, pool, pool_source in eligible
    )

    # Reservar una solicitud para seguimiento ya activo, si hay
    # backfills pendientes. La misma bolsa limita ambos procesos.
    if active_tracking_due and pending_backfill:
        budget["max_requests"] = max(
            0,
            configured_max_requests - 1,
        )

    scheduled_eligible = _schedule_backfill_eligible(
        eligible,
        state,
    )

    for item, key, is_priority in scheduled_eligible:
        mint, record, pool, pool_source = item

        from_timestamp = (
            _parse_history_timestamp(
                record.get("first_market_observation_at")
            )
            or _parse_history_timestamp(record.get("first_seen_at"))
        )

        if from_timestamp is None:
            results.append({
                "mint": mint,
                "pool_address": pool,
                "status": "MISSING_VALID_START_TIMESTAMP",
            })
            continue

        entry = state["entries"].get(key)

        if entry is not None and entry["status"] == "COMPLETED":
            results.append({
                "mint": mint,
                "pool_address": pool,
                "pool_source": pool_source,
                "status": "ALREADY_COMPLETED",
                "backfill_status": "COMPLETED",
                "candles_received": 0,
                "candles_added": 0,
            })
            continue

        if (
            entry is not None
            and entry["status"] == "PROVIDER_EXHAUSTED"
        ):
            results.append({
                "mint": mint,
                "pool_address": pool,
                "pool_source": pool_source,
                "status": "PROVIDER_EXHAUSTED",
                "backfill_status": "PROVIDER_EXHAUSTED",
                "candles_received": 0,
                "candles_added": 0,
            })
            continue

        if budget["used"] >= budget["max_requests"]:
            results.append({
                "mint": mint,
                "pool_address": pool,
                "pool_source": pool_source,
                "status": "BUDGET_EXHAUSTED",
                "backfill_status": (
                    entry["status"] if entry is not None else "PENDING"
                ),
            })
            continue

        if entry is None:
            entry = {
                "mint": mint,
                "pool_address": pool,
                "timeframe": "minute",
                "aggregate": 5,
                "status": "PENDING",
                "next_cursor": current_epoch,
            }
            state["entries"][key] = entry

            try:
                save_backfill_state(state, state_file)
            except (OSError, ValueError) as exc:
                results.append({
                    "mint": mint,
                    "pool_address": pool,
                    "status": "ERROR",
                    "error": (
                        "No se pudo inicializar el estado: "
                        f"{type(exc).__name__}"
                    ),
                })
                continue

        request_cursor = entry.get("next_cursor")

        if request_cursor is None:
            request_cursor = current_epoch
            entry["next_cursor"] = request_cursor

            try:
                save_backfill_state(state, state_file)
            except (OSError, ValueError) as exc:
                results.append({
                    "mint": mint,
                    "pool_address": pool,
                    "status": "ERROR",
                    "error": (
                        "No se pudo guardar el cursor inicial: "
                        f"{type(exc).__name__}"
                    ),
                })
                continue

        if not is_priority:
            state["scheduler"]["last_served_key"] = key

        try:
            page_result = fetch_gecko_ohlcv(
                mint=mint,
                pool_address=pool,
                from_timestamp=from_timestamp,
                to_timestamp=request_cursor,
                timeframe="minute",
                aggregate=5,
                limit=1000,
                max_pages=1,
                request_budget=budget,
                return_metadata=True,
                include_empty_intervals=True,
            )

            if not isinstance(page_result, dict):
                raise ValueError("Respuesta de paginación inválida.")

            candles = page_result.get("candles")
            pagination = page_result.get("pagination")

            if not isinstance(candles, list):
                raise ValueError("La respuesta no contiene candles válidas.")
            if not isinstance(pagination, dict):
                raise ValueError("La respuesta no contiene pagination válida.")

            # Primero persistir las velas. Solo después se avanza el cursor.
            added = append_candles(
                candles,
                path=output_path,
            )

        except MarketDataProviderError as exc:
            if "BI_REQUEST_BUDGET_EXHAUSTED" in str(exc):
                results.append({
                    "mint": mint,
                    "pool_address": pool,
                    "pool_source": pool_source,
                    "status": "BUDGET_EXHAUSTED",
                    "backfill_status": entry["status"],
                })
                continue

            entry["status"] = "PROVIDER_ERROR"
            entry["next_cursor"] = request_cursor
            entry.update(_backfill_error_details(exc))

            try:
                save_backfill_state(state, state_file)
            except (OSError, ValueError):
                pass

            results.append({
                "mint": mint,
                "pool_address": pool,
                "pool_source": pool_source,
                "status": "ERROR",
                "backfill_status": "PROVIDER_ERROR",
                "error": str(exc),
            })
            continue

        except (ValueError, OSError) as exc:
            entry["status"] = "PROVIDER_ERROR"
            entry["next_cursor"] = request_cursor
            entry.update(_backfill_error_details(exc))

            try:
                save_backfill_state(state, state_file)
            except (OSError, ValueError):
                pass

            results.append({
                "mint": mint,
                "pool_address": pool,
                "pool_source": pool_source,
                "status": "ERROR",
                "backfill_status": "PROVIDER_ERROR",
                "error": str(exc),
            })
            continue

        # Evaluar el resultado de paginación después de persistir las velas.
        reached_start = pagination.get("reached_start")
        provider_exhausted = pagination.get("provider_exhausted")
        has_more = pagination.get("has_more")
        pagination_error = pagination.get("pagination_error")

        flags_valid = all(
            isinstance(value, bool)
            for value in (
                reached_start,
                provider_exhausted,
                pagination_error,
            )
        )

        if not flags_valid or pagination_error or has_more is None:
            entry["status"] = "PROVIDER_ERROR"
            entry["next_cursor"] = request_cursor
            entry.update(_backfill_error_details(ValueError(
                "Invalid pagination metadata: "
                f"reached_start={reached_start!r}, "
                f"provider_exhausted={provider_exhausted!r}, "
                f"has_more={has_more!r}, "
                f"pagination_error={pagination_error!r}, "
                f"stop_reason={pagination.get('stop_reason')!r}"
            )))

        elif reached_start:
            entry["status"] = "COMPLETED"
            entry["next_cursor"] = None
            entry.pop("last_error", None)
            entry.pop("last_error_at", None)

        elif provider_exhausted:
            entry["status"] = "PROVIDER_EXHAUSTED"
            entry["next_cursor"] = None
            entry.pop("last_error", None)
            entry.pop("last_error_at", None)

        elif has_more is True:
            next_cursor = pagination.get("next_cursor")

            if (
                isinstance(next_cursor, bool)
                or not isinstance(next_cursor, int)
                or next_cursor <= 0
                or next_cursor >= request_cursor
            ):
                entry["status"] = "PROVIDER_ERROR"
                entry["next_cursor"] = request_cursor
                entry.update(_backfill_error_details(ValueError(
                    f"Invalid next_cursor: {next_cursor!r}; "
                    f"request_cursor={request_cursor!r}"
                )))
            else:
                entry["status"] = "IN_PROGRESS"
                entry["next_cursor"] = next_cursor
                entry.pop("last_error", None)
                entry.pop("last_error_at", None)

        else:
            # Un resultado sin condición terminal ni cursor nuevo no
            # demuestra que el intervalo histórico esté completo.
            entry["status"] = "PROVIDER_ERROR"
            entry["next_cursor"] = request_cursor
            entry.update(_backfill_error_details(ValueError(
                "Pagination returned no terminal condition or next cursor; "
                f"stop_reason={pagination.get('stop_reason')!r}"
            )))

        try:
            save_backfill_state(state, state_file)
        except (OSError, ValueError) as exc:
            # El archivo conserva el cursor anterior gracias al reemplazo
            # atómico; la próxima ejecución puede repetir la misma página.
            results.append({
                "mint": mint,
                "pool_address": pool,
                "pool_source": pool_source,
                "status": "ERROR",
                "backfill_status": "STATE_SAVE_ERROR",
                "candles_received": len(candles),
                "candles_added": added,
                "error": (
                    "No se pudo persistir el progreso: "
                    f"{type(exc).__name__}"
                ),
            })
            continue

        results.append({
            "mint": mint,
            "pool_address": pool,
            "pool_source": pool_source,
            "status": "OK" if candles else "NO_DATA",
            "backfill_status": entry["status"],
            "candles_received": len(candles),
            "candles_added": added,
            "pages_fetched": pagination.get("pages_fetched", 0),
            "next_cursor": entry["next_cursor"],
            "pagination_stop_reason": pagination.get("stop_reason"),
        })

    # Restaurar el límite completo para la segunda fase.
    # El contador de solicitudes se comparte entre ambas fases.
    budget["max_requests"] = configured_max_requests

    # Inicializar seguimiento de backfills que terminaron en este ciclo.
    # No consultarlos todavía: su primera consulta será en el siguiente ciclo.
    tracking_created_after = _ensure_tracking_entries(
        eligible,
        state,
        output_path,
        current_epoch,
        state_path=state_file,
    )

    tracking_results = _collect_tracking_market_data(
        state=state,
        budget=budget,
        output_path=output_path,
        current_epoch=current_epoch,
        skip_keys=tracking_created_after,
        state_path=state_file,
    )
    results.extend(tracking_results)

    partial_statuses = {
        "BUDGET_EXHAUSTED",
        "TRACKING_ERROR",
        "ERROR",
        "INVALID_MINT",
        "MISSING_POOL_ADDRESS",
        "MISSING_VALID_START_TIMESTAMP",
    }

    has_partial_results = any(
        item.get("status") in partial_statuses
        for item in results
    )

    overall_status = (
        "PARTIAL"
        if has_partial_results
        else ("OK" if results else "NO_TOKENS")
    )

    return {
        "status": overall_status,
        "tokens_checked": len(results),
        "tokens_with_pool": len(eligible),
        "requests_used": budget["used"],
        "requests_limit": configured_max_requests,
        "candles_added": sum(
            item.get("candles_added", 0)
            for item in results
        ),
        "tokens": results,
    }
def _normalize_gmgn_rows(rows, mint, resolution):
    if not isinstance(rows, list):
        return []

    received_at = datetime.now(timezone.utc).isoformat()
    candles = []
    seen = set()

    for row in rows:
        if not isinstance(row, dict):
            continue

        timestamp = _epoch_seconds(row.get("time"))
        open_price = _finite_number(row.get("open"))
        high_price = _finite_number(row.get("high"))
        low_price = _finite_number(row.get("low"))
        close_price = _finite_number(row.get("close"))
        volume_token = _finite_number(row.get("volume"))
        volume_usd = _finite_number(row.get("amount"))

        if (
            timestamp is None
            or any(
                value is None or value <= 0
                for value in (
                    open_price, high_price, low_price, close_price
                )
            )
        ):
            continue

        if timestamp in seen:
            continue
        seen.add(timestamp)

        candles.append({
            "schema_version": 1,
            "source": "gmgn",
            "chain": "solana",
            "mint": mint,
            "pool_address": None,
            "timeframe": resolution,
            "aggregate": 1,
            "timestamp": timestamp,
            "candle_open_at": _iso_timestamp(timestamp),
            "open": open_price,
            "high": high_price,
            "low": low_price,
            "close": close_price,
            "volume_usd": volume_usd,
            "volume_token": volume_token,
            "source_observed_at": received_at,
        })

    return sorted(candles, key=lambda item: item["timestamp"])


def fetch_gmgn_kline(
    mint,
    resolution="5m",
    from_timestamp=None,
    to_timestamp=None,
    cli_path=None,
):
    """Use the official GMGN CLI read-only market kline command."""
    if not GMGN_ENABLED:
        return {
            "status": "DISABLED",
            "provider": "gmgn",
            "reason": "GAT_BI_GMGN_ENABLED is false",
            "candles": [],
        }

    if not GMGN_API_KEY:
        return {
            "status": "NOT_CONFIGURED",
            "provider": "gmgn",
            "reason": "GMGN_API_KEY is not configured",
            "candles": [],
        }

    if not isinstance(mint, str) or not mint.strip():
        raise ValueError("mint requerido.")

    if resolution not in ("30s", "1m", "5m", "15m", "1h", "4h", "1d"):
        raise ValueError("Resolución GMGN no soportada.")

    executable = cli_path or GMGN_CLI_PATH
    resolved = shutil.which(executable)

    if resolved is None:
        return {
            "status": "CLI_MISSING",
            "provider": "gmgn",
            "reason": "gmgn-cli executable was not found",
            "candles": [],
        }

    command = [
        resolved,
        "market",
        "kline",
        "--chain", "sol",
        "--address", mint.strip(),
        "--resolution", resolution,
        "--raw",
    ]

    start = _epoch_seconds(from_timestamp) if from_timestamp is not None else None
    end = _epoch_seconds(to_timestamp) if to_timestamp is not None else None

    if start is not None:
        command.extend(["--from", str(start)])
    if end is not None:
        command.extend(["--to", str(end)])

    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=GMGN_TIMEOUT,
            check=False,
            env=os.environ.copy(),
        )
    except subprocess.TimeoutExpired:
        return {
            "status": "TIMEOUT",
            "provider": "gmgn",
            "reason": "GMGN CLI timed out",
            "candles": [],
        }
    except OSError:
        return {
            "status": "ERROR",
            "provider": "gmgn",
            "reason": "GMGN CLI could not be started",
            "candles": [],
        }

    if completed.returncode != 0:
        # Do not print stderr; it may include sensitive CLI diagnostics.
        return {
            "status": "ERROR",
            "provider": "gmgn",
            "reason": f"GMGN CLI exited with code {completed.returncode}",
            "candles": [],
        }

    try:
        payload = json.loads(completed.stdout)
    except (TypeError, json.JSONDecodeError):
        return {
            "status": "INVALID_RESPONSE",
            "provider": "gmgn",
            "reason": "GMGN CLI did not return valid JSON",
            "candles": [],
        }

    rows = payload.get("list") if isinstance(payload, dict) else None
    if rows is None and isinstance(payload, dict):
        data = payload.get("data")
        rows = data.get("list") if isinstance(data, dict) else None

    candles = _normalize_gmgn_rows(
        rows,
        mint.strip(),
        resolution,
    )

    if start is not None:
        candles = [
            item for item in candles if item["timestamp"] >= start
        ]
    if end is not None:
        candles = [
            item for item in candles if item["timestamp"] <= end
        ]

    return {
        "status": "OK" if candles else "NO_DATA",
        "provider": "gmgn",
        "candles": candles,
    }


def collect_gmgn_kline(
    mint,
    resolution="5m",
    from_timestamp=None,
    to_timestamp=None,
    output_path=None,
):
    result = fetch_gmgn_kline(
        mint=mint,
        resolution=resolution,
        from_timestamp=from_timestamp,
        to_timestamp=to_timestamp,
    )

    candles = result.get("candles", [])
    if candles:
        result["candles_added"] = append_candles(
            candles,
            path=output_path,
        )
    else:
        result["candles_added"] = 0

    result["candles_received"] = len(candles)
    result["output"] = str(output_path or OUTPUT_FILE)
    result.pop("candles", None)
    return result
