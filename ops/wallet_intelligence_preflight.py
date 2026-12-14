"""Read-only preflight for optional Helius wallet intelligence.

This module never makes network requests, writes files, or prints credentials.
Run with: python -m ops.wallet_intelligence_preflight
"""
from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from config import settings


MAX_DAILY_CREDITS = 150
MAX_REQUESTS_PER_CYCLE = 9
MAX_TRANSACTIONS = 100
MAX_EARLY_WALLETS = 5
MAX_PARSED_SCAN_TRANSACTIONS = 1000
EXPECTED_MAX_COLLECTION_CREDITS = 93
MIN_COLLECTION_INTERVAL_SECONDS = 86400


def _provider_details(value: str) -> dict:
    try:
        parsed = urlsplit(value or "")
        query_keys = {key.casefold() for key in parse_qs(parsed.query)}
    except ValueError:
        parsed = None
        query_keys = set()

    host = (parsed.hostname or "").lower() if parsed else ""
    provider_valid = bool(
        parsed
        and parsed.scheme == "https"
        and (
            host == "helius-rpc.com"
            or host.endswith(".helius-rpc.com")
            or host == "helius.xyz"
            or host.endswith(".helius.xyz")
        )
    )
    return {
        "provider_url_valid": provider_valid,
        "provider_host": host or None,
        "api_key_present_in_query": bool(
            query_keys.intersection({"api-key", "api_key", "apikey"})
        ),
    }


def _read_budget(path: Path, today: date, daily_cap: int) -> dict:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {
            "status": "MISSING_INITIAL_STATE",
            "credits_used_today": None,
            "credits_remaining": daily_cap,
        }
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {
            "status": "INVALID",
            "credits_used_today": None,
            "credits_remaining": None,
        }

    schema_version = raw.get("schema_version") if isinstance(raw, dict) else None
    if (
        not isinstance(raw, dict)
        or isinstance(schema_version, bool)
        or not isinstance(schema_version, int)
        or schema_version != 1
    ):
        return {
            "status": "INVALID",
            "credits_used_today": None,
            "credits_remaining": None,
        }

    raw_date = raw.get("utc_date")
    used = raw.get("credits_used")
    requests_used = raw.get("requests_used")
    try:
        budget_date = date.fromisoformat(raw_date) if isinstance(raw_date, str) else None
    except ValueError:
        budget_date = None

    if (
        budget_date is None
        or budget_date.isoformat() != raw_date
        or isinstance(used, bool)
        or not isinstance(used, int)
        or used < 0
        or isinstance(requests_used, bool)
        or not isinstance(requests_used, int)
        or requests_used < 0
    ):
        return {
            "status": "INVALID",
            "credits_used_today": None,
            "credits_remaining": None,
        }

    if budget_date > today or used > daily_cap:
        return {
            "status": "INVALID",
            "credits_used_today": None,
            "credits_remaining": None,
        }

    if budget_date < today:
        return {
            "status": "STALE_PREVIOUS_UTC_DAY",
            "credits_used_today": 0,
            "credits_remaining": daily_cap,
        }

    return {
        "status": "CURRENT_UTC_DAY",
        "credits_used_today": used,
        "credits_remaining": max(0, daily_cap - used),
    }


def build_preflight_report(now: datetime | None = None) -> dict:
    """Return sanitized configuration and daily-budget diagnostics."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    today = now.astimezone(timezone.utc).date()

    provider = _provider_details(settings.WALLET_INTELLIGENCE_RPC_URL)
    daily_cap = settings.WALLET_INTELLIGENCE_MAX_CREDITS_PER_DAY
    request_limit = settings.WALLET_INTELLIGENCE_MAX_REQUESTS_PER_CYCLE
    transaction_limit = settings.WALLET_INTELLIGENCE_MAX_TRANSACTIONS
    wallet_limit = settings.WALLET_INTELLIGENCE_MAX_EARLY_WALLETS
    scan_limit = settings.WALLET_INTELLIGENCE_PARSED_SCAN_MAX_TRANSACTIONS
    interval = settings.GAT_WALLET_INTELLIGENCE_INTERVAL_SECONDS

    limits_ok = (
        isinstance(daily_cap, int)
        and not isinstance(daily_cap, bool)
        and 1 <= daily_cap <= MAX_DAILY_CREDITS
        and isinstance(request_limit, int)
        and not isinstance(request_limit, bool)
        and 1 <= request_limit <= MAX_REQUESTS_PER_CYCLE
        and isinstance(transaction_limit, int)
        and not isinstance(transaction_limit, bool)
        and 1 <= transaction_limit <= MAX_TRANSACTIONS
        and isinstance(wallet_limit, int)
        and not isinstance(wallet_limit, bool)
        and 1 <= wallet_limit <= MAX_EARLY_WALLETS
        and isinstance(scan_limit, int)
        and not isinstance(scan_limit, bool)
        and 1 <= scan_limit <= MAX_PARSED_SCAN_TRANSACTIONS
        and isinstance(interval, (int, float))
        and not isinstance(interval, bool)
        and interval >= MIN_COLLECTION_INTERVAL_SECONDS
    )

    budget = _read_budget(
        Path(settings.WALLET_INTELLIGENCE_BUDGET_FILE),
        today,
        daily_cap if isinstance(daily_cap, int) and daily_cap > 0 else 0,
    )
    budget_ok = budget["status"] != "INVALID"
    full_collection_fits = (
        isinstance(budget["credits_remaining"], int)
        and budget["credits_remaining"] >= EXPECTED_MAX_COLLECTION_CREDITS
    )
    live_disabled = settings.LIVE_TRADING_ENABLED is False
    key_present = provider["api_key_present_in_query"]
    quota_confirmed = (
        settings.GAT_WALLET_INTELLIGENCE_QUOTA_CONFIRMED is True
    )
    wallet_enabled = settings.GAT_WALLET_INTELLIGENCE_ENABLED is True

    configuration_ok = all((
        provider["provider_url_valid"],
        key_present,
        limits_ok,
        budget_ok,
        full_collection_fits,
        live_disabled,
    ))

    activation_allowed = (
        configuration_ok and quota_confirmed and wallet_enabled
    )
    if not configuration_ok:
        activation_blocker = "CONFIGURATION_INVALID"
    elif not quota_confirmed:
        activation_blocker = "HELIUS_QUOTA_NOT_CONFIRMED"
    elif not wallet_enabled:
        activation_blocker = "WALLET_INTELLIGENCE_DISABLED"
    else:
        activation_blocker = None

    return {
        "configuration_ok": configuration_ok,
        "activation_allowed": activation_allowed,
        "activation_blocker": activation_blocker,
        "wallet_intelligence_enabled": wallet_enabled,
        "helius_quota_manually_confirmed": quota_confirmed,
        "live_trading_enabled": bool(settings.LIVE_TRADING_ENABLED),
        "paper_trading_enabled": bool(settings.PAPER_TRADING_ENABLED),
        **provider,
        "limits": {
            "max_credits_per_utc_day": daily_cap,
            "max_requests_per_collection": request_limit,
            "max_transactions": transaction_limit,
            "max_early_wallets": wallet_limit,
            "max_parsed_scan_transactions": scan_limit,
            "collection_interval_seconds": interval,
            "expected_worst_case_credits_per_collection": (
                EXPECTED_MAX_COLLECTION_CREDITS
            ),
        },
        "budget": budget,
        "helius_account_quota": (
            "MANUALLY_CONFIRMED_BY_OPERATOR"
            if quota_confirmed
            else "NOT_CONFIRMED_MANUAL_DASHBOARD_CHECK_REQUIRED"
        ),
        "network_requests_made": 0,
        "credentials_printed": False,
        "notes": [
            "This preflight is local and read-only; it does not contact Helius.",
            "Confirm at least 93 usable Helius credits in the Helius dashboard before enabling collection.",
            "Set GAT_WALLET_INTELLIGENCE_QUOTA_CONFIRMED=true only after that manual check; this is an operator attestation, not an automatic provider check.",
            "Both GAT_WALLET_INTELLIGENCE_ENABLED and GAT_WALLET_INTELLIGENCE_QUOTA_CONFIRMED must be true, and this preflight must approve activation.",
            "Keep data/wallet_intelligence_budget.json; never delete it to reset the cap.",
        ],
    }


def main() -> int:
    report = build_preflight_report()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["activation_allowed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
