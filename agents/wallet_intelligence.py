"""Budgeted, read-only Helius wallet intelligence. Disabled by default."""
import json
import math
import os
import tempfile
import threading
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

import requests
from solders.pubkey import Pubkey

from config import settings

WSOL_MINT = "So11111111111111111111111111111111111111112"
TRANSACTION_CREDITS_ESTIMATE = 100
TRANSFER_CREDITS_ESTIMATE = 10
FUNDING_LOOKBACK_SECONDS = 86400
_RUN_LOCK = threading.Lock()


class WalletIntelligenceError(RuntimeError):
    """Sanitized wallet-intelligence failure."""


class WalletBudgetExhausted(WalletIntelligenceError):
    """Configured request or credit budget exhausted."""


def _pubkey(value):
    if not isinstance(value, str) or not value.strip():
        return None
    value = value.strip()
    try:
        parsed = Pubkey.from_string(value)
    except (TypeError, ValueError):
        return None
    return value if str(parsed) == value else None


def _time(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and math.isfinite(value) and value > 0:
        try:
            return datetime.fromtimestamp(value, timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone(timezone.utc) if parsed.tzinfo else None


def _atomic_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    except Exception:
        temp.unlink(missing_ok=True)
        raise
    return path


def _read_object(path, default):
    try:
        with Path(path).open("r", encoding="utf-8") as stream:
            value = json.load(stream)
    except FileNotFoundError:
        return default
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise WalletIntelligenceError("PERSISTED_STATE_INVALID") from None
    if not isinstance(value, dict):
        raise WalletIntelligenceError("PERSISTED_STATE_INVALID")
    return value


def _helius_url_allowed(url):
    if not isinstance(url, str) or not url.strip():
        return False
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and (
        host == "helius-rpc.com" or host.endswith(".helius-rpc.com")
        or host == "helius.xyz" or host.endswith(".helius.xyz")
    )


def extract_early_wallet_candidates(transactions, mint, max_wallets=5):
    """Find first positive token-balance deltas, not proven DEX purchases."""
    mint = _pubkey(mint)
    if mint is None or not isinstance(transactions, list):
        raise ValueError("invalid mint or transactions")
    if (
        isinstance(max_wallets, bool) or not isinstance(max_wallets, int)
        or not 1 <= max_wallets <= 5
    ):
        raise ValueError("max_wallets must be between 1 and 5")

    first = {}
    for tx in transactions:
        if not isinstance(tx, dict):
            continue
        meta = tx.get("meta")
        observed = _time(tx.get("blockTime"))
        if not isinstance(meta, dict) or meta.get("err") is not None or observed is None:
            continue

        def balances(items):
            totals, decimal_map = defaultdict(int), {}
            for item in (items if isinstance(items, list) else []):
                if not isinstance(item, dict) or item.get("mint") != mint:
                    continue
                owner = _pubkey(item.get("owner"))
                amount = item.get("uiTokenAmount")
                if owner is None or not isinstance(amount, dict):
                    continue
                try:
                    raw = int(amount.get("amount"))
                    decimals = amount.get("decimals")
                except (TypeError, ValueError, OverflowError):
                    continue
                if isinstance(decimals, bool) or not isinstance(decimals, int):
                    continue
                if not 0 <= decimals <= 18:
                    continue
                totals[owner] += raw
                decimal_map[owner] = decimals
            return totals, decimal_map

        before, before_decimals = balances(meta.get("preTokenBalances"))
        after, after_decimals = balances(meta.get("postTokenBalances"))
        for owner, balance_after in after.items():
            delta = balance_after - before.get(owner, 0)
            if delta <= 0:
                continue
            decimals = after_decimals.get(owner, before_decimals.get(owner, 0))
            signature = tx.get("signature")
            if not isinstance(signature, str):
                nested = tx.get("transaction")
                signatures = nested.get("signatures") if isinstance(nested, dict) else None
                signature = (
                    signatures[0] if isinstance(signatures, list) and signatures
                    and isinstance(signatures[0], str) else None
                )
            record = {
                "wallet": owner,
                "first_observed_at": observed.isoformat(),
                "token_amount_delta": round(delta / (10 ** decimals), 12),
                "signature": signature[:120] if isinstance(signature, str) else None,
                "slot": tx.get("slot") if isinstance(tx.get("slot"), int) else None,
            }
            previous = first.get(owner)
            if previous is None or observed < _time(previous["first_observed_at"]):
                first[owner] = record

    return sorted(
        first.values(), key=lambda row: (row["first_observed_at"], row["wallet"])
    )[:max_wallets]


def extract_incoming_funders(transfers, wallet, acquired_at):
    wallet = _pubkey(wallet)
    acquired = _time(acquired_at)
    if wallet is None or acquired is None:
        return []
    start = acquired - timedelta(seconds=FUNDING_LOOKBACK_SECONDS)
    found = set()
    for transfer in (transfers if isinstance(transfers, list) else []):
        if not isinstance(transfer, dict) or transfer.get("toUserAccount") != wallet:
            continue
        funder = _pubkey(transfer.get("fromUserAccount"))
        observed = _time(transfer.get("blockTime"))
        if funder and funder != wallet and observed and start <= observed <= acquired:
            found.add(funder)
    return sorted(found)


def build_shared_funder_signals(wallet_funding):
    links = defaultdict(set)
    for item in (wallet_funding if isinstance(wallet_funding, list) else []):
        if not isinstance(item, dict):
            continue
        owner = _pubkey(item.get("wallet"))
        if owner is None or not isinstance(item.get("funders"), list):
            continue
        for source in item["funders"]:
            source = _pubkey(source)
            if source and source != owner:
                links[source].add(owner)
    return [
        {
            "funder": source, "wallets": sorted(owners),
            "wallet_count": len(owners),
            "signal": "SHARED_INCOMING_SOL_FUNDER",
            "interpretation": (
                "Observed common funding source; not proof of shared ownership."
            ),
        }
        for source, owners in sorted(links.items()) if len(owners) >= 2
    ][:10]


def _records(value):
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        for key in ("data", "transactions", "items", "transfers"):
            if isinstance(value.get(key), list):
                return value[key]
    return None


def _has_more(value):
    return (
        isinstance(value, dict)
        and bool(value.get("paginationToken") or value.get("pagination_token"))
    )


def _reserve(path, now, credits, cycle):
    if cycle["requests_used"] >= settings.WALLET_INTELLIGENCE_MAX_REQUESTS_PER_CYCLE:
        raise WalletBudgetExhausted("CYCLE_REQUEST_BUDGET_EXHAUSTED")
    default = {
        "schema_version": 1, "utc_date": now.date().isoformat(),
        "credits_used": 0, "requests_used": 0,
    }
    budget = _read_object(path, default)
    if budget.get("schema_version") != 1:
        raise WalletIntelligenceError("BUDGET_SCHEMA_INVALID")
    date, used, calls = (
        budget.get("utc_date"), budget.get("credits_used"),
        budget.get("requests_used"),
    )
    if (
        not isinstance(date, str)
        or isinstance(used, bool) or not isinstance(used, int) or used < 0
        or isinstance(calls, bool) or not isinstance(calls, int) or calls < 0
    ):
        raise WalletIntelligenceError("BUDGET_SCHEMA_INVALID")
    if date != now.date().isoformat():
        budget = dict(default)
    if budget["credits_used"] + credits > settings.WALLET_INTELLIGENCE_MAX_CREDITS_PER_DAY:
        raise WalletBudgetExhausted("DAILY_CREDIT_BUDGET_EXHAUSTED")
    budget["credits_used"] += credits
    budget["requests_used"] += 1
    budget["last_reserved_at"] = now.isoformat()
    _atomic_json(path, budget)
    cycle["requests_used"] += 1
    cycle["credits_estimated"] += credits


def _request(method, address, options, *, now, budget_path, cycle, credits,
             request_callable=None):
    _reserve(budget_path, now, credits, cycle)
    body = {
        "jsonrpc": "2.0", "id": cycle["requests_used"],
        "method": method, "params": [address, options],
    }
    try:
        from agents.solana_rpc import request_with_shared_limit
        response = request_with_shared_limit(
            request_callable or requests.post,
            settings.WALLET_INTELLIGENCE_RPC_URL,
            json=body,
            headers={"Accept": "application/json", "Content-Type": "application/json"},
            timeout=settings.WALLET_INTELLIGENCE_TIMEOUT_SECONDS,
            module="wallet_intelligence",
            min_interval_seconds=settings.RPC_MIN_INTERVAL_SECONDS,
        )
    except Exception:
        raise WalletIntelligenceError("PROVIDER_REQUEST_FAILED") from None
    status = getattr(response, "status_code", None)
    if status == 429:
        raise WalletIntelligenceError("PROVIDER_RATE_LIMITED")
    if not isinstance(status, int) or not 200 <= status < 300:
        raise WalletIntelligenceError("PROVIDER_HTTP_ERROR")
    try:
        payload = response.json()
    except Exception:
        raise WalletIntelligenceError("PROVIDER_INVALID_JSON") from None
    if not isinstance(payload, dict):
        raise WalletIntelligenceError("PROVIDER_INVALID_RESPONSE")
    if isinstance(payload.get("error"), dict):
        code = payload["error"].get("code")
        if type(code) is int and code in {-32601, -32602, -32000, -32004}:
            raise WalletIntelligenceError("PROVIDER_METHOD_UNAVAILABLE")
        raise WalletIntelligenceError("PROVIDER_RPC_ERROR")
    if "result" not in payload:
        raise WalletIntelligenceError("PROVIDER_RESULT_MISSING")
    return payload["result"]


def _read_report(path):
    report = _read_object(path, {
        "schema_version": 1, "provider": "HELIUS", "generated_at": None,
        "requests_used": 0, "credits_estimated": 0, "tokens": [],
    })
    if report.get("schema_version") != 1 or not isinstance(report.get("tokens"), list):
        raise WalletIntelligenceError("REPORT_SCHEMA_INVALID")
    return report


def _is_cached(report, mint, now):
    for item in report["tokens"]:
        if not isinstance(item, dict) or item.get("mint") != mint:
            continue
        at = _time(item.get("observed_at"))
        if at and 0 <= (now - at).total_seconds() < settings.WALLET_INTELLIGENCE_CACHE_SECONDS:
            return True
    return False


def _select_candidate(path):
    try:
        with Path(path).open("r", encoding="utf-8") as stream:
            records = json.load(stream)
    except FileNotFoundError:
        return None, "RANKING_FILE_MISSING"
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None, "RANKING_FILE_INVALID"
    if not isinstance(records, list):
        return None, "RANKING_FILE_INVALID"
    eligible = []
    for row in records:
        if not isinstance(row, dict) or row.get("decision") not in {"TRADE_CANDIDATE", "WATCH"}:
            continue
        mint = _pubkey(row.get("mint"))
        if not mint:
            continue
        rank = row.get("rank")
        if isinstance(rank, bool) or not isinstance(rank, int):
            rank = 10**9
        eligible.append((
            0 if row["decision"] == "TRADE_CANDIDATE" else 1,
            rank, mint, row,
        ))
    if not eligible:
        return None, "NO_ELIGIBLE_CANDIDATE"
    eligible.sort(key=lambda item: item[:3])
    return eligible[0][3], "SELECTED"


def collect_pending_wallet_intelligence(
    *, rankings_path=None, report_path=None, budget_path=None,
    request_callable=None, now=None,
):
    """Analyze one candidate off the main pipeline; decision files are read-only."""
    if not settings.GAT_WALLET_INTELLIGENCE_ENABLED:
        return {
            "status": "DISABLED", "tokens_checked": 0,
            "requests_used": 0, "credits_estimated": 0,
        }
    with _RUN_LOCK:
        if not _helius_url_allowed(settings.WALLET_INTELLIGENCE_RPC_URL):
            return {
                "status": "UNSUPPORTED_PROVIDER_URL", "tokens_checked": 0,
                "requests_used": 0, "credits_estimated": 0,
            }
        now = now or datetime.now(timezone.utc)
        if not isinstance(now, datetime) or now.tzinfo is None:
            raise WalletIntelligenceError("INVALID_NOW")
        now = now.astimezone(timezone.utc)
        rankings_path = rankings_path or settings.OPPORTUNITY_RANKER_OUTPUT
        report_path = report_path or settings.WALLET_INTELLIGENCE_OUTPUT
        budget_path = budget_path or settings.WALLET_INTELLIGENCE_BUDGET_FILE
        candidate, selection = _select_candidate(rankings_path)
        if candidate is None:
            return {
                "status": selection, "tokens_checked": 0,
                "requests_used": 0, "credits_estimated": 0,
            }
        mint = candidate["mint"]
        report = _read_report(report_path)
        if _is_cached(report, mint, now):
            return {
                "status": "CACHED", "mint": mint, "tokens_checked": 0,
                "requests_used": 0, "credits_estimated": 0,
            }

        cycle = {"requests_used": 0, "credits_estimated": 0}
        token = {
            "mint": mint, "symbol": candidate.get("symbol"),
            "decision_at_analysis": candidate.get("decision"),
            "observed_at": now.isoformat(), "provider": "HELIUS",
            "status": "STARTED", "transactions_scanned": 0,
            "early_wallets": [], "wallet_funding": [], "shared_funders": [],
            "coverage": {
                "transaction_history": "NOT_CHECKED",
                "funding_history": "NOT_CHECKED",
                "wallets_checked": 0,
                "history_limit_reached": False,
                "funding_sample_limit_reached": False,
            },
            "signals": [],
            "limitations": [
                "Positive token balance delta is an early recipient candidate, not proof of a DEX purchase.",
                "Shared funding does not prove shared ownership or coordinated intent.",
                "Only the first five observed early recipient candidates are checked for SOL/WSOL funding.",
                "Funding checks inspect at most 50 inbound SOL/WSOL transfers per wallet; no transfer-history pagination is performed.",
                "Creator launch history and KOL timing are not included in this phase.",
                "Wallet evidence is informational and cannot change FILTER, RISK, ranking, or execution decisions.",
            ],
        }
        early = []
        try:
            result = _request(
                "getTransactionsForAddress", mint,
                {
                    "transactionDetails": "full", "sortOrder": "asc",
                    "limit": settings.WALLET_INTELLIGENCE_MAX_TRANSACTIONS,
                    "filters": {"status": "succeeded"},
                },
                now=now, budget_path=budget_path, cycle=cycle,
                credits=TRANSACTION_CREDITS_ESTIMATE,
                request_callable=request_callable,
            )
            transactions = _records(result)
            if transactions is None:
                raise WalletIntelligenceError("TRANSACTION_RESPONSE_INVALID")
            token["transactions_scanned"] = len(transactions)
            limited = (
                len(transactions) >= settings.WALLET_INTELLIGENCE_MAX_TRANSACTIONS
                or _has_more(result)
            )
            token["coverage"]["transaction_history"] = "LIMIT_REACHED" if limited else "RETURNED"
            token["coverage"]["history_limit_reached"] = limited
            early = extract_early_wallet_candidates(
                transactions, mint,
                max_wallets=settings.WALLET_INTELLIGENCE_MAX_EARLY_WALLETS,
            )
            token["early_wallets"] = early
            if early:
                token["signals"].append({
                    "type": "EARLY_TOKEN_BALANCE_INCREASE",
                    "wallet_count": len(early),
                    "interpretation": "Earliest positive balance deltas; may be transfers rather than purchases.",
                })
        except WalletBudgetExhausted as exc:
            token["status"] = "BUDGET_EXHAUSTED"
            token["limitations"].append(str(exc))
        except WalletIntelligenceError as exc:
            token["status"] = "PROVIDER_ERROR"
            token["limitations"].append(str(exc))

        if token["coverage"]["transaction_history"] in {"RETURNED", "LIMIT_REACHED"}:
            funding_complete = True
            for entry in early:
                owner = entry["wallet"]
                try:
                    result = _request(
                        "getTransfersByAddress", owner,
                        {
                            "mint": WSOL_MINT, "direction": "in",
                            "limit": 50, "sortOrder": "desc",
                            "solMode": "merged",
                        },
                        now=now, budget_path=budget_path, cycle=cycle,
                        credits=TRANSFER_CREDITS_ESTIMATE,
                        request_callable=request_callable,
                    )
                    transfers = _records(result)
                    if transfers is None:
                        raise WalletIntelligenceError("FUNDING_RESPONSE_INVALID")
                    if len(transfers) >= 50 or _has_more(result):
                        token["coverage"]["funding_sample_limit_reached"] = True
                    funders = extract_incoming_funders(
                        transfers, owner, entry["first_observed_at"]
                    )
                    token["wallet_funding"].append({
                        "wallet": owner,
                        "status": "OBSERVED" if funders else "NONE_IN_LOOKBACK_WINDOW",
                        "funders": funders,
                    })
                    token["coverage"]["wallets_checked"] += 1
                except WalletBudgetExhausted as exc:
                    funding_complete = False
                    token["limitations"].append(str(exc))
                    break
                except WalletIntelligenceError as exc:
                    funding_complete = False
                    token["wallet_funding"].append({
                        "wallet": owner, "status": "UNKNOWN",
                        "funders": [], "error": str(exc),
                    })
            if not early:
                funding_status = "NO_EARLY_WALLETS"
            elif token["coverage"]["funding_sample_limit_reached"]:
                funding_status = "SAMPLE_LIMIT_REACHED"
            elif funding_complete and token["coverage"]["wallets_checked"] == len(early):
                funding_status = "CHECKED_UP_TO_50_PER_WALLET"
            else:
                funding_status = "PARTIAL_OR_UNAVAILABLE"
            token["coverage"]["funding_history"] = funding_status
            token["shared_funders"] = build_shared_funder_signals(token["wallet_funding"])
            for relation in token["shared_funders"]:
                token["signals"].append({
                    "type": "SHARED_INCOMING_SOL_FUNDER",
                    "funder": relation["funder"],
                    "wallet_count": relation["wallet_count"],
                    "interpretation": relation["interpretation"],
                })
            token["status"] = "COMPLETED" if funding_complete else "PARTIAL"
            if (
                token["coverage"]["history_limit_reached"]
                or token["coverage"]["funding_sample_limit_reached"]
            ):
                token["status"] = "PARTIAL"

        token["requests_used"] = cycle["requests_used"]
        token["credits_estimated"] = cycle["credits_estimated"]
        report.update({
            "schema_version": 1, "provider": "HELIUS",
            "generated_at": now.isoformat(),
            "requests_used": cycle["requests_used"],
            "credits_estimated": cycle["credits_estimated"],
        })
        report["tokens"] = [
            token,
            *[
                old for old in report["tokens"]
                if isinstance(old, dict) and old.get("mint") != mint
            ][:29],
        ]
        _atomic_json(report_path, report)
        return {
            "status": token["status"], "mint": mint, "tokens_checked": 1,
            "wallets_identified": len(token["early_wallets"]),
            "shared_funder_signals": len(token["shared_funders"]),
            "requests_used": cycle["requests_used"],
            "credits_estimated": cycle["credits_estimated"],
        }
