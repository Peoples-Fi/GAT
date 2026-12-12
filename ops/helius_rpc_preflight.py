"""Local Helius RPC configuration and monthly-budget preflight.

Default mode is read-only and makes no provider request.
Use --check-network to send exactly one getHealth request (1 estimated credit).
"""
from __future__ import annotations

import argparse
import json
from urllib.parse import urlsplit

import requests

from agents.solana_rpc import (
    HeliusMonthlyBudgetError,
    _is_helius_rpc_url,
    get_helius_monthly_budget,
    request_with_shared_limit,
)
from config import settings


def build_preflight_report(now=None) -> dict:
    """Return local configuration and budget information without exposing secrets."""
    endpoint = settings.SOLANA_RPC_URL
    try:
        host = urlsplit(endpoint).hostname if isinstance(endpoint, str) else None
    except ValueError:
        host = None

    try:
        budget = get_helius_monthly_budget(now=now)
        budget_status = "OK"
    except Exception:
        budget = None
        budget_status = "INVALID_OR_UNAVAILABLE"

    return {
        "api_key_configured": bool(settings.HELIUS_API_KEY),
        "endpoint_is_helius": _is_helius_rpc_url(endpoint),
        "endpoint_host": host,
        "billing_cycle_start_day": settings.HELIUS_RPC_CREDIT_CYCLE_START_DAY,
        "monthly_credit_limit": settings.HELIUS_RPC_MONTHLY_CREDIT_LIMIT,
        "budget_status": budget_status,
        "monthly_budget": budget,
        "network_requests_made": 0,
        "credentials_printed": False,
        "note": (
            "Local budget is an estimate of GAT HTTP RPC reservations; "
            "it does not query Helius account usage or include external clients."
        ),
    }


def check_network() -> dict:
    """Send one read-only getHealth RPC request and return a sanitized result."""
    endpoint = settings.SOLANA_RPC_URL
    if not settings.HELIUS_API_KEY or not _is_helius_rpc_url(endpoint):
        return {
            "status": "BLOCKED_CONFIGURATION",
            "method": "getHealth",
            "network_requests_made": 0,
        }

    try:
        response = request_with_shared_limit(
            requests.post,
            endpoint,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "getHealth",
                "params": [],
            },
            headers={"Accept": "application/json", "Content-Type": "application/json"},
            timeout=10,
            module="helius_preflight",
            min_interval_seconds=settings.RPC_MIN_INTERVAL_SECONDS,
        )
    except HeliusMonthlyBudgetError:
        return {
            "status": "BLOCKED_MONTHLY_BUDGET",
            "method": "getHealth",
            "network_requests_made": 0,
        }
    except Exception:
        return {
            "status": "REQUEST_FAILED",
            "method": "getHealth",
            "network_requests_made": 1,
        }

    status = getattr(response, "status_code", None)
    if not isinstance(status, int) or isinstance(status, bool) or not 200 <= status < 300:
        return {
            "status": "HTTP_ERROR",
            "http_status": status if type(status) is int else None,
            "method": "getHealth",
            "network_requests_made": 1,
        }

    try:
        payload = response.json()
    except Exception:
        return {
            "status": "INVALID_JSON",
            "method": "getHealth",
            "network_requests_made": 1,
        }

    if not isinstance(payload, dict):
        result_status = "INVALID_RESPONSE"
    elif isinstance(payload.get("error"), dict):
        result_status = "RPC_ERROR"
    elif payload.get("result") == "ok":
        result_status = "OK"
    else:
        result_status = "UNEXPECTED_RESULT"

    return {
        "status": result_status,
        "method": "getHealth",
        "network_requests_made": 1,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check-network",
        action="store_true",
        help="send exactly one read-only getHealth request (estimated cost: 1 credit)",
    )
    args = parser.parse_args()

    report = build_preflight_report()
    if args.check_network:
        report["network_check"] = check_network()
        report["network_requests_made"] = report["network_check"]["network_requests_made"]

    print(json.dumps(report, ensure_ascii=False, indent=2))

    config_ok = (
        report["api_key_configured"]
        and report["endpoint_is_helius"]
        and report["budget_status"] == "OK"
    )
    if not config_ok:
        return 2
    if args.check_network and report["network_check"]["status"] != "OK":
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
