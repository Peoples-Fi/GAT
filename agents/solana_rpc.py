"""Transporte RPC compartido y seguro para concurrencia."""

import json
import math
import os
import re
import tempfile
import threading
import time
from contextlib import contextmanager
from calendar import monthrange
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlsplit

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


HELIUS_MONTHLY_BUDGET_SCHEMA_VERSION = 1
HELIUS_FREE_MONTHLY_CREDITS = 1_000_000

_STANDARD_ONE_CREDIT_METHODS = {
    "getAccountInfo", "getBalance", "getBlock", "getBlockHeight",
    "getBlockTime", "getClusterNodes", "getEpochInfo", "getEpochSchedule",
    "getFeeForMessage", "getFirstAvailableBlock", "getGenesisHash",
    "getHealth", "getIdentity", "getInflationGovernor", "getInflationRate",
    "getLargestAccounts", "getLatestBlockhash", "getLeaderSchedule",
    "getMinimumBalanceForRentExemption", "getMultipleAccounts",
    "getRecentBlockhash", "getRecentPerformanceSamples", "getSignatureStatuses",
    "getSignaturesForAddress", "getSlot", "getSlotLeader", "getSlotLeaders",
    "getStakeActivation", "getStakeMinimumDelegation", "getSupply",
    "getTokenLargestAccounts", "getTokenSupply", "getTransaction",
    "getTransactionCount", "getVersion", "isBlockhashValid",
    "requestAirdrop", "sendTransaction", "simulateTransaction",
}
class HeliusMonthlyBudgetError(RuntimeError):
    """Helius RPC request blocked by the local monthly credit guard."""


_TEN_CREDIT_METHODS = {
    "getProgramAccounts", "getTransfersByAddress",
    "getAsset", "getAssetBatch", "getAssetsByOwner", "getAssetsByGroup",
    "searchAssets",
}


@contextmanager
def _monthly_budget_file_lock(path):
    """Serialize Helius monthly-budget updates across OS processes."""
    lock_path = Path(path).with_name(f"{Path(path).name}.lock")
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
    except OSError:
        raise HeliusMonthlyBudgetError("HELIUS_MONTHLY_BUDGET_LOCK_FAILED") from None

    backend = None
    try:
        if os.name == "nt":
            import msvcrt

            if os.fstat(fd).st_size == 0:
                os.lseek(fd, 0, os.SEEK_SET)
                os.write(fd, b"\\0")
                os.fsync(fd)
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
            backend = ("windows", msvcrt)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_EX)
            backend = ("posix", fcntl)
    except (ImportError, OSError):
        try:
            os.close(fd)
        except OSError:
            pass
        raise HeliusMonthlyBudgetError("HELIUS_MONTHLY_BUDGET_LOCK_FAILED") from None

    try:
        yield
    finally:
        try:
            if backend and backend[0] == "windows":
                backend[1].locking(fd, backend[1].LK_UNLCK, 1)
            elif backend:
                backend[1].flock(fd, backend[1].LOCK_UN)
        except OSError:
            pass
        finally:
            try:
                os.close(fd)
            except OSError:
                pass


def _atomic_write_json(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    except Exception:
        temp.unlink(missing_ok=True)
        raise
    return path


def _read_monthly_budget(path):
    try:
        with Path(path).open("r", encoding="utf-8") as stream:
            value = json.load(stream)
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise HeliusMonthlyBudgetError("HELIUS_MONTHLY_BUDGET_INVALID") from None

    if not isinstance(value, dict):
        raise HeliusMonthlyBudgetError("HELIUS_MONTHLY_BUDGET_INVALID")
    if (
        type(value.get("schema_version")) is not int
        or value["schema_version"] != HELIUS_MONTHLY_BUDGET_SCHEMA_VERSION
    ):
        raise HeliusMonthlyBudgetError("HELIUS_MONTHLY_BUDGET_INVALID")

    raw_period_start = value.get("period_start")
    try:
        parsed_period_start = (
            date.fromisoformat(raw_period_start)
            if isinstance(raw_period_start, str)
            else None
        )
    except ValueError:
        parsed_period_start = None
    if (
        parsed_period_start is None
        or parsed_period_start.isoformat() != raw_period_start
    ):
        raise HeliusMonthlyBudgetError("HELIUS_MONTHLY_BUDGET_INVALID")

    for field in ("credits_reserved", "requests_reserved"):
        number = value.get(field)
        if type(number) is not int or number < 0:
            raise HeliusMonthlyBudgetError("HELIUS_MONTHLY_BUDGET_INVALID")

    for field in ("credits_by_method", "requests_by_module"):
        counts = value.get(field)
        if not isinstance(counts, dict) or any(
            not isinstance(key, str) or type(number) is not int or number < 0
            for key, number in counts.items()
        ):
            raise HeliusMonthlyBudgetError("HELIUS_MONTHLY_BUDGET_INVALID")

    if value["credits_reserved"] > HELIUS_FREE_MONTHLY_CREDITS:
        raise HeliusMonthlyBudgetError("HELIUS_MONTHLY_BUDGET_INVALID")
    return value


def _current_helius_period_start(now):
    start_day = settings.HELIUS_RPC_CREDIT_CYCLE_START_DAY
    if type(start_day) is not int or not 1 <= start_day <= 31:
        raise HeliusMonthlyBudgetError("HELIUS_CREDIT_CYCLE_START_DAY_INVALID")

    current_day = min(start_day, monthrange(now.year, now.month)[1])
    candidate = date(now.year, now.month, current_day)
    if now.date() >= candidate:
        return candidate

    if now.month == 1:
        year, month = now.year - 1, 12
    else:
        year, month = now.year, now.month - 1
    prior_day = min(start_day, monthrange(year, month)[1])
    return date(year, month, prior_day)


def _month_budget_default(now):
    return {
        "schema_version": HELIUS_MONTHLY_BUDGET_SCHEMA_VERSION,
        "period_start": _current_helius_period_start(now).isoformat(),
        "credits_reserved": 0,
        "requests_reserved": 0,
        "credits_by_method": {},
        "requests_by_module": {},
        "updated_at": now.isoformat(),
    }


def _helius_url_from_call(args):
    if not args:
        return None
    first = args[0]
    if isinstance(first, str) and first.upper() in {
        "GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"
    }:
        return args[1] if len(args) > 1 else None
    return first


def _is_helius_rpc_url(url):
    if not isinstance(url, str) or not url:
        return False
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and (
        host == "helius-rpc.com"
        or host.endswith(".helius-rpc.com")
        or host == "helius.xyz"
        or host.endswith(".helius.xyz")
    )


def _estimate_helius_credits(method, kwargs):
    """Conservative published-cost estimate for RPC methods used by GAT."""
    if method in _TEN_CREDIT_METHODS:
        return 10
    if method == "getTransactionsForAddress":
        payload = kwargs.get("json")
        params = payload.get("params") if isinstance(payload, dict) else None
        options = params[1] if isinstance(params, list) and len(params) > 1 else {}
        options = options if isinstance(options, dict) else {}
        if options.get("transactionDetails", "full") == "signatures":
            return 10
        limit = options.get("limit", 1000)
        if type(limit) is not int or limit < 1:
            limit = 1000
        return max(10, ((limit + 99) // 100) * 10)
    # Unknown methods can belong to higher-priced APIs (up to 100 credits).
    return 1 if method in _STANDARD_ONE_CREDIT_METHODS else 100


def _reserve_helius_credits(
    method, module, credits, *, now=None, budget_path=None
):
    """Reserve credits before a Helius RPC request; never release on errors."""
    now = now or datetime.now(timezone.utc)
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    now = now.astimezone(timezone.utc)

    if type(credits) is not int or credits <= 0:
        raise HeliusMonthlyBudgetError("HELIUS_MONTHLY_CREDIT_RESERVATION_INVALID")

    limit = settings.HELIUS_RPC_MONTHLY_CREDIT_LIMIT
    if type(limit) is not int or not 1 <= limit <= HELIUS_FREE_MONTHLY_CREDITS:
        raise HeliusMonthlyBudgetError("HELIUS_MONTHLY_CREDIT_LIMIT_INVALID")

    path = Path(budget_path or settings.HELIUS_RPC_MONTHLY_BUDGET_FILE)
    with _monthly_budget_file_lock(path):
        budget = _read_monthly_budget(path)
        current_period_start = _current_helius_period_start(now).isoformat()
        if budget is None:
            budget = _month_budget_default(now)
        elif budget["period_start"] > current_period_start:
            raise HeliusMonthlyBudgetError("HELIUS_MONTHLY_BUDGET_FROM_FUTURE")
        elif budget["period_start"] < current_period_start:
            budget = _month_budget_default(now)

        if budget["credits_reserved"] + credits > limit:
            raise HeliusMonthlyBudgetError("HELIUS_MONTHLY_CREDIT_BUDGET_EXHAUSTED")

        budget["credits_reserved"] += credits
        budget["requests_reserved"] += 1
        budget["credits_by_method"][method] = (
            budget["credits_by_method"].get(method, 0) + credits
        )
        budget["requests_by_module"][module] = (
            budget["requests_by_module"].get(module, 0) + 1
        )
        budget["updated_at"] = now.isoformat()
        try:
            _atomic_write_json(path, budget)
        except OSError:
            raise HeliusMonthlyBudgetError(
                "HELIUS_MONTHLY_BUDGET_WRITE_FAILED"
            ) from None

    return {
        "period_start": budget["period_start"],
        "credits_reserved": budget["credits_reserved"],
        "credits_remaining": limit - budget["credits_reserved"],
        "requests_reserved": budget["requests_reserved"],
        "monthly_credit_limit": limit,
    }


def get_helius_monthly_budget(*, now=None, budget_path=None):
    """Read sanitized monthly credit usage without making a network request."""
    now = now or datetime.now(timezone.utc)
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    now = now.astimezone(timezone.utc)
    limit = settings.HELIUS_RPC_MONTHLY_CREDIT_LIMIT
    path = Path(budget_path or settings.HELIUS_RPC_MONTHLY_BUDGET_FILE)

    with _monthly_budget_file_lock(path):
        budget = _read_monthly_budget(path)
        current_period_start = _current_helius_period_start(now).isoformat()
        if budget is None or budget["period_start"] < current_period_start:
            return {
                "status": "INITIAL" if budget is None else "NEW_BILLING_PERIOD",
                "period_start": current_period_start,
                "credits_reserved": 0,
                "credits_remaining": limit,
                "requests_reserved": 0,
                "monthly_credit_limit": limit,
                "credits_by_method": {},
                "requests_by_module": {},
            }
        if budget["period_start"] > current_period_start:
            raise HeliusMonthlyBudgetError("HELIUS_MONTHLY_BUDGET_FROM_FUTURE")
        return {
            "status": "CURRENT_BILLING_PERIOD",
            "period_start": current_period_start,
            "credits_reserved": budget["credits_reserved"],
            "credits_remaining": max(0, limit - budget["credits_reserved"]),
            "requests_reserved": budget["requests_reserved"],
            "monthly_credit_limit": limit,
            "credits_by_method": dict(budget["credits_by_method"]),
            "requests_by_module": dict(budget["requests_by_module"]),
        }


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

        helius_url = _helius_url_from_call(args)
        if module != "wallet_intelligence" and _is_helius_rpc_url(helius_url):
            rpc_method = _rpc_method_from_kwargs(kwargs)
            estimated_credits = _estimate_helius_credits(rpc_method, kwargs)
            _reserve_helius_credits(
                rpc_method, module, estimated_credits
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
