"""Transporte RPC compartido y seguro para concurrencia."""

import json
import math
import re
import threading
import time
from datetime import timezone
from email.utils import parsedate_to_datetime

from config import settings


DEFAULT_RATE_LIMIT_COOLDOWN_SECONDS = 2.0
MAX_RETRY_AFTER_SECONDS = 60.0

_RATE_LIMIT_HEADERS = {
    "retry-after", "ratelimit-limit", "ratelimit-remaining",
    "ratelimit-reset", "ratelimit-policy",
    "x-ratelimit-limit", "x-ratelimit-remaining",
    "x-ratelimit-reset", "x-ratelimit-policy",
    "x-rate-limit-limit", "x-rate-limit-remaining",
    "x-rate-limit-reset",
}
_SAFE_HEADER_VALUE = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9 .,:/;_+%-]{0,79}$"
)
_SAFE_METHOD = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")

_lock = threading.Lock()
_last_request_at = None
_paused_until = 0.0
_total_requests = 0
_requests_by_module = {}
_status_counts_by_module = {}
_wait_seconds_by_module = {}
_last_rate_limit_event = None


def _retry_after_seconds(response):
    headers = getattr(response, "headers", None)
    if not hasattr(headers, "get"):
        return None

    raw = headers.get("Retry-After")
    if raw is None:
        for key, value in headers.items():
            if str(key).lower() == "retry-after":
                raw = value
                break

    if raw is None:
        return None

    try:
        seconds = float(raw)
        if math.isfinite(seconds):
            return max(0.0, min(seconds, MAX_RETRY_AFTER_SECONDS))
    except (TypeError, ValueError):
        pass

    try:
        retry_at = parsedate_to_datetime(str(raw))
        if retry_at.tzinfo is None:
            retry_at = retry_at.replace(tzinfo=timezone.utc)
        seconds = retry_at.timestamp() - time.time()
        return max(0.0, min(seconds, MAX_RETRY_AFTER_SECONDS))
    except (TypeError, ValueError, OverflowError):
        return None


def get_retry_after_seconds(response):
    """Parse Retry-After as seconds or HTTP date."""
    return _retry_after_seconds(response)


def _safe_rate_limit_headers(response):
    headers = getattr(response, "headers", None)
    if not hasattr(headers, "items"):
        return {}

    safe = {}
    for key, value in headers.items():
        name = str(key).strip().lower()
        if name not in _RATE_LIMIT_HEADERS:
            continue

        value = str(value).strip()
        if _SAFE_HEADER_VALUE.fullmatch(value):
            safe[name] = value[:80]

    return safe


def _jsonrpc_error_summary(response):
    try:
        body = response.json()
    except Exception:
        return None, "unavailable"

    if not isinstance(body, dict):
        return None, "unavailable"

    error = body.get("error")
    if not isinstance(error, dict):
        return None, "not_provided"

    code = error.get("code")
    if type(code) is not int:
        code = None

    message = error.get("message")
    message = message.lower() if isinstance(message, str) else ""

    if "too many requests" in message or "rate limit" in message:
        classification = "rate_limit"
    elif "credit" in message or "quota" in message:
        classification = "credit_or_quota"
    else:
        classification = "unclassified"

    return code, classification


def _rpc_method_from_kwargs(kwargs):
    payload = kwargs.get("json")
    method = payload.get("method") if isinstance(payload, dict) else None
    if isinstance(method, str) and _SAFE_METHOD.fullmatch(method):
        return method
    return "unknown"


def request_with_shared_limit(
    request_callable,
    *args,
    module="unknown",
    min_interval_seconds=None,
    **kwargs,
):
    """Serializa llamadas RPC y comparte el intervalo y la pausa por HTTP 429.

    El contador de este módulo es observacional. El presupuesto de FILTER
    continúa siendo independiente y se aplica en agents.filter.
    """
    if not callable(request_callable):
        raise TypeError("request_callable must be callable")

    if not isinstance(module, str) or not module.strip():
        raise ValueError("module must be a non-empty string")

    if min_interval_seconds is None:
        min_interval_seconds = settings.RPC_MIN_INTERVAL_SECONDS

    if (
        not isinstance(min_interval_seconds, (int, float))
        or isinstance(min_interval_seconds, bool)
        or not math.isfinite(float(min_interval_seconds))
        or min_interval_seconds < 0
    ):
        raise ValueError("min_interval_seconds must be non-negative")

    global _last_request_at
    global _paused_until
    global _total_requests
    global _last_rate_limit_event

    module = module.strip()

    # El lock se conserva durante la solicitud HTTP: nunca habrá dos
    # solicitudes Solana simultáneas desde estos módulos.
    with _lock:
        now = time.monotonic()
        next_allowed_at = _paused_until

        if _last_request_at is not None:
            next_allowed_at = max(
                next_allowed_at,
                _last_request_at + float(min_interval_seconds),
            )

        wait_seconds = max(0.0, next_allowed_at - now)
        _wait_seconds_by_module[module] = wait_seconds
        if wait_seconds > 0:
            time.sleep(wait_seconds)

        _last_request_at = time.monotonic()
        _total_requests += 1
        _requests_by_module[module] = (
            _requests_by_module.get(module, 0) + 1
        )

        response = request_callable(*args, **kwargs)
        status = getattr(response, "status_code", None)

        if isinstance(status, int) and not isinstance(status, bool):
            counts = _status_counts_by_module.setdefault(module, {})
            key = str(status)
            counts[key] = counts.get(key, 0) + 1

        if status == 429:
            provider_wait = _retry_after_seconds(response)
            cooldown = provider_wait
            if cooldown is None:
                cooldown = DEFAULT_RATE_LIMIT_COOLDOWN_SECONDS

            error_code, error_class = _jsonrpc_error_summary(response)
            safe_headers = _safe_rate_limit_headers(response)

            event = {
                "module": module,
                "method": _rpc_method_from_kwargs(kwargs),
                "http_status": 429,
                "retry_after_seconds": provider_wait,
                "retry_after_source": (
                    "provider_header" if provider_wait is not None
                    else "local_default"
                ),
                "effective_cooldown_seconds": cooldown,
                "rate_limit_headers": safe_headers,
                "jsonrpc_error_code": error_code,
                "jsonrpc_error_class": error_class,
            }

            _last_rate_limit_event = event
            _paused_until = max(
                _paused_until,
                time.monotonic() + cooldown,
            )

            print(
                "[RPC RATE LIMIT] "
                + json.dumps(event, sort_keys=True, ensure_ascii=True)
            )

        return response


def get_shared_stats():
    """Devuelve métricas sin credenciales ni URL del proveedor."""
    with _lock:
        return {
            "total_requests": _total_requests,
            "requests_by_module": dict(_requests_by_module),
            "status_counts_by_module": {
                module: dict(counts)
                for module, counts in _status_counts_by_module.items()
            },
            "wait_seconds_by_module": dict(_wait_seconds_by_module),
            "last_rate_limit_event": (
                {
                    **_last_rate_limit_event,
                    "rate_limit_headers": dict(
                        _last_rate_limit_event["rate_limit_headers"]
                    ),
                }
                if _last_rate_limit_event is not None
                else None
            ),
            "rate_limited_until": _paused_until,
        }


def reset_shared_state():
    """Reinicia estado en pruebas. No debe llamarse desde ciclos productivos."""
    global _last_request_at
    global _paused_until
    global _total_requests
    global _last_rate_limit_event

    with _lock:
        _last_request_at = None
        _paused_until = 0.0
        _total_requests = 0
        _last_rate_limit_event = None
        _requests_by_module.clear()
        _status_counts_by_module.clear()
        _wait_seconds_by_module.clear()
