"""Budgeted, read-only Helius wallet intelligence. Disabled by default."""
import json
import math
import os
import tempfile
import threading
from contextlib import contextmanager
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse, urlsplit, urlunsplit

import requests
from solders.pubkey import Pubkey

from config import settings

WSOL_MINT = "So11111111111111111111111111111111111111112"
PUMPFUN_PROGRAM = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"
PUMPFUN_CREATE_INSTRUCTIONS = ("create", "create_v2")
TRANSACTION_CREDITS_ESTIMATE = 10
TRANSFER_CREDITS_ESTIMATE = 10
PARSED_SCAN_BASE_CREDITS = 10
PARSED_SCAN_CREDITS_PER_HISTORY_PAGE = 1
PARSED_SCAN_MAX_TRANSACTIONS = 1000
PARSED_SCAN_RESULT_LIMIT = 50
CREATOR_HISTORY_RESULT_LIMIT = 20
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


def _parsed_payload(item):
    if not isinstance(item, dict):
        return None
    parser_status = item.get("parserStatus")
    if parser_status is not None and parser_status != "OK":
        return None
    parsed = item.get("parsed")
    return parsed if isinstance(parsed, dict) else item


def _parsed_instruction_accounts(instruction):
    decoded = instruction.get("decoded")
    if not isinstance(decoded, dict):
        return []
    accounts = decoded.get("accounts")
    if isinstance(accounts, list):
        return accounts
    if isinstance(accounts, dict):
        return [
            {"name": name, "pubkey": value}
            for name, value in accounts.items()
        ]
    return []


def _pumpfun_create_details(item, *, expected_mint=None, expected_creator=None):
    parsed = _parsed_payload(item)
    if not isinstance(parsed, dict):
        return None
    instructions = parsed.get("instructions")
    if not isinstance(instructions, list):
        return None

    for instruction in instructions:
        if not isinstance(instruction, dict):
            continue
        name = instruction.get("instructionName", instruction.get("name"))
        if not isinstance(name, str) or name.lower() not in PUMPFUN_CREATE_INSTRUCTIONS:
            continue
        program_id = instruction.get("programId")
        if isinstance(program_id, str) and program_id != PUMPFUN_PROGRAM:
            continue
        decoded = instruction.get("decoded")
        if not isinstance(decoded, dict):
            continue
        args = decoded.get("args")
        if not isinstance(args, dict):
            continue
        creator = _pubkey(args.get("creator"))
        if creator is None:
            continue
        if expected_creator is not None and creator != expected_creator:
            continue

        mint = None
        for account in _parsed_instruction_accounts(instruction):
            if not isinstance(account, dict):
                continue
            role = account.get("name", account.get("role"))
            address = _pubkey(account.get("pubkey", account.get("address")))
            if isinstance(role, str) and role.lower() == "mint" and address:
                mint = address
                break
        if expected_mint is not None and mint != expected_mint:
            continue
        if mint is None:
            continue

        signature = item.get("signature") if isinstance(item, dict) else None
        block_time = item.get("blockTime") if isinstance(item, dict) else None
        if block_time is None:
            block_time = parsed.get("blockTime", parsed.get("timestamp"))
        fee_payer = _pubkey(parsed.get("feePayer") or item.get("feePayer"))
        return {
            "creator": creator,
            "mint": mint,
            "instruction": name.lower(),
            "program_id": PUMPFUN_PROGRAM,
            "signature": (
                signature[:120] if isinstance(signature, str) else None
            ),
            "created_at": (
                _time(block_time).isoformat() if _time(block_time) else None
            ),
            "fee_payer": fee_payer,
            "evidence_basis": "HELIUS_PARSED_PUMPFUN_CREATE_ARGUMENT",
        }
    return None


def extract_pumpfun_creator(parsed_transactions, mint):
    """Identify creator only from a decoded Pump.fun create instruction."""
    mint = _pubkey(mint)
    if mint is None or not isinstance(parsed_transactions, list):
        return None
    evidence = []
    for item in parsed_transactions:
        record = _pumpfun_create_details(item, expected_mint=mint)
        if record is not None:
            evidence.append(record)
    if not evidence:
        return None
    evidence.sort(
        key=lambda item: (
            item["created_at"] is None,
            item["created_at"] or "",
            item["signature"] or "",
        )
    )
    creators = {item["creator"] for item in evidence}
    if len(creators) != 1:
        return {
            "address": None,
            "status": "AMBIGUOUS",
            "evidence_records": len(evidence),
            "evidence_basis": "HELIUS_PARSED_PUMPFUN_CREATE_ARGUMENT",
        }
    first = evidence[0]
    return {
        "address": first["creator"],
        "status": "IDENTIFIED",
        "instruction": first["instruction"],
        "program_id": first["program_id"],
        "signature": first["signature"],
        "created_at": first["created_at"],
        "fee_payer": first["fee_payer"],
        "evidence_basis": first["evidence_basis"],
        "evidence_records": len(evidence),
    }


def extract_pumpfun_creator_launches(
    parsed_transactions, creator, *, exclude_mint=None, max_records=20
):
    """Return only decoded create instructions whose creator arg matches."""
    creator = _pubkey(creator)
    if creator is None or not isinstance(parsed_transactions, list):
        return []
    if (
        isinstance(max_records, bool) or not isinstance(max_records, int)
        or not 1 <= max_records <= 20
    ):
        raise ValueError("max_records must be between 1 and 20")
    exclude_mint = _pubkey(exclude_mint) if exclude_mint else None

    by_mint = {}
    for item in parsed_transactions:
        record = _pumpfun_create_details(
            item, expected_creator=creator
        )
        if record is None or record["mint"] == exclude_mint:
            continue
        if record["created_at"] is None:
            continue
        by_mint[record["mint"]] = {
            "mint": record["mint"],
            "created_at": record["created_at"],
            "signature": record["signature"],
            "instruction": record["instruction"],
            "program_id": record["program_id"],
            "evidence_basis": record["evidence_basis"],
        }
    records = sorted(
        by_mint.values(),
        key=lambda item: (item["created_at"], item["mint"]),
    )
    return records[-max_records:]


def _parsed_endpoint(rpc_url):
    parts = urlsplit(rpc_url)
    return urlunsplit((
        parts.scheme,
        parts.netloc,
        "/v1/parsed-events/scan",
        parts.query,
        "",
    ))


def _parsed_scan_request(
    address, match, *, now, budget_path, cycle, request_callable=None,
    sort_order="desc", result_limit=None,
):
    address = _pubkey(address)
    if address is None or not isinstance(match, dict):
        raise WalletIntelligenceError("PARSED_SCAN_INVALID_REQUEST")
    result_limit = (
        PARSED_SCAN_RESULT_LIMIT if result_limit is None else result_limit
    )
    if (
        isinstance(result_limit, bool) or not isinstance(result_limit, int)
        or not 1 <= result_limit <= 100
    ):
        raise WalletIntelligenceError("PARSED_SCAN_INVALID_LIMIT")
    if sort_order not in {"asc", "desc"}:
        raise WalletIntelligenceError("PARSED_SCAN_INVALID_ORDER")

    scanned_budget = min(
        PARSED_SCAN_MAX_TRANSACTIONS,
        settings.WALLET_INTELLIGENCE_PARSED_SCAN_MAX_TRANSACTIONS,
    )
    credits_reserve = (
        PARSED_SCAN_BASE_CREDITS
        + (
            scanned_budget + 999
        ) // 1000 * PARSED_SCAN_CREDITS_PER_HISTORY_PAGE
    )
    _reserve(budget_path, now, credits_reserve, cycle)

    body = {
        "address": address,
        "match": match,
        "limit": result_limit,
        "sortOrder": sort_order,
        "budget": {"maxScannedTransactions": scanned_budget},
    }
    url = _parsed_endpoint(settings.WALLET_INTELLIGENCE_RPC_URL)
    try:
        from agents.solana_rpc import request_with_shared_limit
        response = request_with_shared_limit(
            request_callable or requests.post,
            url,
            json=body,
            headers={"Accept": "application/json", "Content-Type": "application/json"},
            timeout=settings.WALLET_INTELLIGENCE_TIMEOUT_SECONDS,
            module="wallet_intelligence",
            min_interval_seconds=settings.RPC_MIN_INTERVAL_SECONDS,
        )
    except Exception:
        raise WalletIntelligenceError("PARSED_SCAN_REQUEST_FAILED") from None

    status = getattr(response, "status_code", None)
    if status == 429:
        raise WalletIntelligenceError("PROVIDER_RATE_LIMITED")
    if not isinstance(status, int) or not 200 <= status < 300:
        raise WalletIntelligenceError("PARSED_SCAN_HTTP_ERROR")
    try:
        payload = response.json()
    except Exception:
        raise WalletIntelligenceError("PARSED_SCAN_INVALID_JSON") from None
    if not isinstance(payload, dict):
        raise WalletIntelligenceError("PARSED_SCAN_INVALID_RESPONSE")
    if isinstance(payload.get("error"), dict):
        code = payload["error"].get("code")
        if type(code) is int and code in {-32601, -32602, -32000, -32004}:
            raise WalletIntelligenceError("PARSED_SCAN_METHOD_UNAVAILABLE")
        raise WalletIntelligenceError("PARSED_SCAN_RPC_ERROR")
    data = payload.get("data")
    scan = payload.get("scan")
    if not isinstance(data, list) or not isinstance(scan, dict):
        raise WalletIntelligenceError("PARSED_SCAN_RESULT_INVALID")
    return payload


def _scan_coverage(result):
    scan = result.get("scan") if isinstance(result, dict) else {}
    scan = scan if isinstance(scan, dict) else {}
    stopped = scan.get("stoppedOn")
    pagination_pending = _has_more(result)
    complete = stopped == "windowEnd" and not pagination_pending
    return {
        "stopped_on": (
            stopped[:40] if isinstance(stopped, str) else "UNKNOWN"
        ),
        "scanned_transactions": (
            scan.get("scannedTransactions")
            if isinstance(scan.get("scannedTransactions"), int) else None
        ),
        "matched_transactions": (
            scan.get("matchedTransactions")
            if isinstance(scan.get("matchedTransactions"), int) else None
        ),
        "scanned_through": scan.get("scannedThrough")
        if isinstance(scan.get("scannedThrough"), dict) else None,
        "pagination_pending": pagination_pending,
        "credits_charged": (
            scan.get("creditsCharged")
            if isinstance(scan.get("creditsCharged"), (int, float))
            and not isinstance(scan.get("creditsCharged"), bool)
            else None
        ),
        "complete_for_scanned_scope": complete,
    }


def _signer_wallet(instructions):
    accepted_roles = {
        "user", "trader", "user_transfer_authority", "authority", "owner"
    }
    for instruction in instructions if isinstance(instructions, list) else []:
        if not isinstance(instruction, dict):
            continue
        for account in _parsed_instruction_accounts(instruction):
            if not isinstance(account, dict) or account.get("isSigner") is not True:
                continue
            role = account.get("name", account.get("role"))
            address = _pubkey(account.get("pubkey", account.get("address")))
            if (
                isinstance(role, str)
                and role.lower().replace(" ", "_") in accepted_roles
                and address
            ):
                return address
    return None


def classify_parsed_swap(item, mint):
    """Classify only a decoded swap whose parsed input/output mint proves direction."""
    mint = _pubkey(mint)
    parsed = _parsed_payload(item)
    if mint is None or not isinstance(parsed, dict):
        return None
    summary = parsed.get("summary")
    if not isinstance(summary, dict) or str(summary.get("type", "")).lower() != "swap":
        return None
    parsed_data = summary.get("parsedData", summary.get("parsed_data"))
    if not isinstance(parsed_data, dict):
        return None

    input_mint = _pubkey(
        parsed_data.get("input_mint", parsed_data.get("inputMint"))
    )
    output_mint = _pubkey(
        parsed_data.get("output_mint", parsed_data.get("outputMint"))
    )
    if input_mint is None or output_mint is None:
        return None
    if output_mint == mint and input_mint != mint:
        direction = "BUY"
    elif input_mint == mint and output_mint != mint:
        direction = "SELL"
    elif input_mint == mint and output_mint == mint:
        direction = "ROUND_TRIP_OR_COMPLEX"
    else:
        return None

    instructions = parsed.get("instructions")
    return {
        "signature": (
            item.get("signature")[:120]
            if isinstance(item, dict) and isinstance(item.get("signature"), str)
            else None
        ),
        "block_time": (
            _time(
                (item.get("blockTime") if isinstance(item, dict) else None)
                or parsed.get("blockTime")
                or parsed.get("timestamp")
            ).isoformat()
            if _time(
                (item.get("blockTime") if isinstance(item, dict) else None)
                or parsed.get("blockTime")
                or parsed.get("timestamp")
            ) else None
        ),
        "direction": direction,
        "protocol": (
            parsed_data.get("protocol")
            if isinstance(parsed_data.get("protocol"), str) else None
        ),
        "trader_wallet": _signer_wallet(instructions),
        "fee_payer": _pubkey(parsed.get("feePayer")),
        "input_mint": input_mint,
        "input_amount": parsed_data.get(
            "in_amount", parsed_data.get("inputAmount")
        ),
        "output_mint": output_mint,
        "output_amount": parsed_data.get(
            "actual_out_amount",
            parsed_data.get("out_amount", parsed_data.get("outputAmount")),
        ),
        "description": (
            summary.get("description")[:240]
            if isinstance(summary.get("description"), str) else None
        ),
        "evidence_basis": "HELIUS_PARSED_SWAP_INPUT_OUTPUT_MINTS",
    }


def summarize_parsed_swaps(items, mint):
    events = []
    seen = set()
    for item in items if isinstance(items, list) else []:
        event = classify_parsed_swap(item, mint)
        if event is None:
            continue
        signature = event.get("signature")
        if signature and signature in seen:
            continue
        if signature:
            seen.add(signature)
        events.append(event)
    events.sort(key=lambda item: (item.get("block_time") or "", item.get("signature") or ""))
    return {
        "buys": sum(1 for item in events if item["direction"] == "BUY"),
        "sells": sum(1 for item in events if item["direction"] == "SELL"),
        "round_trip_or_complex": sum(
            1 for item in events if item["direction"] == "ROUND_TRIP_OR_COMPLEX"
        ),
        "unique_signer_wallets": len({
            item["trader_wallet"] for item in events if item["trader_wallet"]
        }),
        "fee_payers": len({
            item["fee_payer"] for item in events if item["fee_payer"]
        }),
        "first_observed_swap": events[0]["block_time"] if events else None,
        "last_observed_swap": events[-1]["block_time"] if events else None,
        "transactions": events[:50],
        "limitations": [
            "Only parsed transactions with summary.type=swap and explicit input/output mints are classified.",
            "Transfers, deposits, withdrawals, liquidity events and unknown parser results are not counted as buys or sells.",
            "Fee payer is not assumed to be the trader; trader_wallet is populated only from a named signer role.",
        ],
    }


def summarize_creator_history(creator, launches, scan_result, now):
    coverage = _scan_coverage(scan_result) if scan_result else {
        "stopped_on": "NOT_CHECKED",
        "scanned_transactions": None,
        "matched_transactions": None,
        "scanned_through": None,
        "pagination_pending": False,
        "credits_charged": None,
        "complete_for_scanned_scope": False,
    }
    dates = sorted(
        [
            _time(item.get("created_at"))
            for item in launches if isinstance(item, dict)
            and _time(item.get("created_at")) is not None
        ]
    )
    intervals = [
        (dates[index] - dates[index - 1]).total_seconds() / 3600
        for index in range(1, len(dates))
        if (dates[index] - dates[index - 1]).total_seconds() > 0
    ]
    status = (
        "AVAILABLE"
        if launches and coverage["complete_for_scanned_scope"]
        else "EMPTY_IN_SCANNED_SCOPE"
        if not launches and coverage["complete_for_scanned_scope"]
        else "PARTIAL"
        if scan_result is not None
        else "UNAVAILABLE"
    )
    return {
        "creator": creator,
        "status": status,
        "history_scope": "PUMPFUN_PROGRAM_CREATE_INSTRUCTIONS_FILTERED_BY_CREATOR_ARGUMENT",
        "launches_returned": len(launches),
        "launches_last_24h": sum(
            0 <= (now - date).total_seconds() <= 86400 for date in dates
        ),
        "launches_last_7d": sum(
            0 <= (now - date).total_seconds() <= 604800 for date in dates
        ),
        "launches_last_30d": sum(
            0 <= (now - date).total_seconds() <= 2592000 for date in dates
        ),
        "earliest_launch": dates[0].isoformat() if dates else None,
        "latest_launch": dates[-1].isoformat() if dates else None,
        "median_launch_interval_hours": (
            round(sorted(intervals)[len(intervals) // 2], 3)
            if intervals else None
        ),
        "coverage": coverage,
        "launches": launches,
        "limitations": [
            "This history covers only decoded Pump.fun create/create_v2 instructions.",
            "Other launchpads, unparsed transactions and launches before provider index coverage are not represented.",
            "Launch counts do not establish token quality, profitability or creator intent.",
            "No market-cap or realized-PnL outcome is inferred from launch timestamps.",
        ],
    }


@contextmanager
def _budget_file_lock(path):
    """Serialize budget read/modify/write operations across OS processes."""
    path = Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = path.with_name(f"{path.name}.lock")
        fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
    except OSError:
        raise WalletIntelligenceError("BUDGET_LOCK_FAILED") from None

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
        raise WalletIntelligenceError("BUDGET_LOCK_FAILED") from None

    try:
        yield
    finally:
        try:
            if backend and backend[0] == "windows":
                backend[1].locking(fd, backend[1].LK_UNLCK, 1)
            elif backend:
                backend[1].flock(fd, backend[1].LOCK_UN)
        except OSError:
            # Closing the descriptor also releases the OS-level lock.
            pass
        finally:
            try:
                os.close(fd)
            except OSError:
                pass


def _reserve(path, now, credits, cycle):
    if isinstance(credits, bool) or not isinstance(credits, int) or credits <= 0:
        raise WalletIntelligenceError("BUDGET_RESERVATION_INVALID")
    if cycle["requests_used"] >= settings.WALLET_INTELLIGENCE_MAX_REQUESTS_PER_CYCLE:
        raise WalletBudgetExhausted("CYCLE_REQUEST_BUDGET_EXHAUSTED")

    # The in-process _RUN_LOCK is not sufficient when multiple GAT processes
    # share the same budget file. Keep the complete read/validate/update/write
    # transaction under an OS-level lock.
    with _budget_file_lock(path):
        default = {
            "schema_version": 1, "utc_date": now.date().isoformat(),
            "credits_used": 0, "requests_used": 0,
        }
        budget = _read_object(path, default)
        schema_version = budget.get("schema_version")
        if (
            isinstance(schema_version, bool)
            or not isinstance(schema_version, int)
            or schema_version != 1
        ):
            raise WalletIntelligenceError("BUDGET_SCHEMA_INVALID")

        raw_date = budget.get("utc_date")
        try:
            budget_date = (
                date.fromisoformat(raw_date)
                if isinstance(raw_date, str)
                else None
            )
        except ValueError:
            budget_date = None

        used = budget.get("credits_used")
        calls = budget.get("requests_used")
        if (
            budget_date is None
            or budget_date.isoformat() != raw_date
            or isinstance(used, bool) or not isinstance(used, int) or used < 0
            or used > settings.WALLET_INTELLIGENCE_MAX_CREDITS_PER_DAY
            or isinstance(calls, bool) or not isinstance(calls, int) or calls < 0
        ):
            raise WalletIntelligenceError("BUDGET_SCHEMA_INVALID")

        today = now.date()
        if budget_date > today:
            raise WalletIntelligenceError("BUDGET_DATE_IN_FUTURE")
        if budget_date < today:
            # Only a valid, strictly earlier UTC date may roll the daily budget.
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
    if not settings.GAT_WALLET_INTELLIGENCE_QUOTA_CONFIRMED:
        return {
            "status": "BLOCKED_QUOTA_NOT_CONFIRMED", "tokens_checked": 0,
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
            "creator": {
                "address": None,
                "status": "NOT_CHECKED",
                "evidence_basis": None,
            },
            "creator_history": {
                "status": "NOT_CHECKED",
                "history_scope": "PUMPFUN_PROGRAM_CREATE_INSTRUCTIONS_FILTERED_BY_CREATOR_ARGUMENT",
                "launches": [],
            },
            "dex_swaps": {
                "status": "NOT_CHECKED",
                "buys": 0,
                "sells": 0,
                "round_trip_or_complex": 0,
                "transactions": [],
            },
            "coverage": {
                "transaction_history": "NOT_CHECKED",
                "funding_history": "NOT_CHECKED",
                "wallets_checked": 0,
                "history_limit_reached": False,
                "funding_sample_limit_reached": False,
                "dex_swaps": "NOT_CHECKED",
                "creator_discovery": "NOT_CHECKED",
                "creator_history": "NOT_CHECKED",
            },
            "signals": [],
            "limitations": [
                "Positive token balance delta is an early recipient candidate, not proof of a DEX purchase.",
                "Shared funding does not prove shared ownership or coordinated intent.",
                "Only the first five observed early recipient candidates are checked for SOL/WSOL funding.",
                "Funding checks inspect at most 50 inbound SOL/WSOL transfers per wallet; no transfer-history pagination is performed.",
                "Creator history filters decoded Pump.fun create/create_v2 instructions by the creator argument; the scan is bounded to 1,000 program transactions and 20 returned matches.",
                "DEX buy/sell direction requires Parsed Events summary.type=swap and explicit input/output mint fields.",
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

        # Parsed Events scans provide decoded swaps, not transfer-based guesses.
        try:
            dex_scan = _parsed_scan_request(
                mint,
                {"mints": [{"mint": mint}]},
                now=now,
                budget_path=budget_path,
                cycle=cycle,
                request_callable=request_callable,
                sort_order="desc",
                result_limit=PARSED_SCAN_RESULT_LIMIT,
            )
            token["dex_swaps"] = {
                "status": (
                    "PARTIAL"
                    if not _scan_coverage(dex_scan)["complete_for_scanned_scope"]
                    else "AVAILABLE"
                ),
                **summarize_parsed_swaps(dex_scan["data"], mint),
                "coverage": _scan_coverage(dex_scan),
            }
            token["coverage"]["dex_swaps"] = token["dex_swaps"]["status"]
            if token["dex_swaps"]["buys"] or token["dex_swaps"]["sells"]:
                token["signals"].append({
                    "type": "PARSED_DEX_SWAPS",
                    "buys": token["dex_swaps"]["buys"],
                    "sells": token["dex_swaps"]["sells"],
                    "unique_signer_wallets": token["dex_swaps"]["unique_signer_wallets"],
                    "interpretation": (
                        "Direction inferred from decoded swap input/output mints; "
                        "non-swap transfers are excluded."
                    ),
                })
            if token["dex_swaps"]["status"] == "PARTIAL":
                token["limitations"].append(
                    "DEX swap history scan stopped before the end of the scanned scope."
                )
        except WalletBudgetExhausted as exc:
            token["dex_swaps"]["status"] = "BUDGET_EXHAUSTED"
            token["coverage"]["dex_swaps"] = "BUDGET_EXHAUSTED"
            token["limitations"].append(str(exc))
        except WalletIntelligenceError as exc:
            token["dex_swaps"]["status"] = "UNAVAILABLE"
            token["coverage"]["dex_swaps"] = "UNAVAILABLE"
            token["limitations"].append(str(exc))

        creator_discovery_scan = None
        try:
            creator_discovery_scan = _parsed_scan_request(
                mint,
                {
                    "programs": [{
                        "programId": PUMPFUN_PROGRAM,
                        "instructions": list(PUMPFUN_CREATE_INSTRUCTIONS),
                    }]
                },
                now=now,
                budget_path=budget_path,
                cycle=cycle,
                request_callable=request_callable,
                sort_order="asc",
                result_limit=5,
            )
            creator = extract_pumpfun_creator(
                creator_discovery_scan["data"], mint
            )
            token["creator"] = creator or {
                "address": None,
                "status": "NOT_IDENTIFIED",
                "evidence_basis": "NO_DECODED_PUMPFUN_CREATE_ARGUMENT",
            }
            creator_scan_coverage = _scan_coverage(creator_discovery_scan)
            token["coverage"]["creator_discovery"] = (
                "IDENTIFIED" if creator else (
                    "COMPLETE_NO_MATCH"
                    if creator_scan_coverage["complete_for_scanned_scope"]
                    else "PARTIAL_NO_MATCH"
                )
            )
        except WalletBudgetExhausted as exc:
            token["creator"] = {
                "address": None, "status": "BUDGET_EXHAUSTED",
                "evidence_basis": None,
            }
            token["coverage"]["creator_discovery"] = "BUDGET_EXHAUSTED"
            token["limitations"].append(str(exc))
        except WalletIntelligenceError as exc:
            token["creator"] = {
                "address": None, "status": "UNAVAILABLE",
                "evidence_basis": None,
            }
            token["coverage"]["creator_discovery"] = "UNAVAILABLE"
            token["limitations"].append(str(exc))

        creator_address = (
            token["creator"].get("address")
            if isinstance(token.get("creator"), dict) else None
        )
        creator_history_scan = None
        if creator_address:
            try:
                creator_history_scan = _parsed_scan_request(
                    PUMPFUN_PROGRAM,
                    {
                        "programs": [{
                            "programId": PUMPFUN_PROGRAM,
                            "instructions": list(PUMPFUN_CREATE_INSTRUCTIONS),
                        }]
                    },
                    now=now,
                    budget_path=budget_path,
                    cycle=cycle,
                    request_callable=request_callable,
                    sort_order="desc",
                    result_limit=CREATOR_HISTORY_RESULT_LIMIT,
                )
                launches = extract_pumpfun_creator_launches(
                    creator_history_scan["data"],
                    creator_address,
                    exclude_mint=mint,
                    max_records=CREATOR_HISTORY_RESULT_LIMIT,
                )
                token["creator_history"] = summarize_creator_history(
                    creator_address, launches, creator_history_scan, now
                )
                token["coverage"]["creator_history"] = (
                    token["creator_history"]["status"]
                )
                if launches:
                    token["signals"].append({
                        "type": "CREATOR_PRIOR_PUMPFUN_LAUNCHES",
                        "launches_returned": len(launches),
                        "launches_last_30d": token["creator_history"]["launches_last_30d"],
                        "interpretation": (
                            "Prior launches found from explicit Pump.fun create "
                            "instructions; this is not a profitability record."
                        ),
                    })
            except WalletBudgetExhausted as exc:
                token["creator_history"] = summarize_creator_history(
                    creator_address, [], None, now
                )
                token["creator_history"]["status"] = "BUDGET_EXHAUSTED"
                token["creator_history"]["limitations"].append(str(exc))
                token["coverage"]["creator_history"] = "BUDGET_EXHAUSTED"
            except WalletIntelligenceError as exc:
                token["creator_history"] = summarize_creator_history(
                    creator_address, [], None, now
                )
                token["creator_history"]["status"] = "UNAVAILABLE"
                token["creator_history"]["limitations"].append(str(exc))
                token["coverage"]["creator_history"] = "UNAVAILABLE"
        else:
            token["creator_history"] = summarize_creator_history(
                None, [], None, now
            )
            token["creator_history"]["status"] = "UNKNOWN_CREATOR"
            token["coverage"]["creator_history"] = "UNKNOWN_CREATOR"
            token["creator_history"]["limitations"].append(
                "Creator history cannot be queried until a creator address is verified."
            )

        if (
            token["dex_swaps"].get("status") != "AVAILABLE"
            or token["creator_history"].get("status") not in {"AVAILABLE", "EMPTY_IN_SCANNED_SCOPE"}
        ):
            token["status"] = "PARTIAL"

        token["requests_used"] = cycle["requests_used"]
        token["credits_estimated"] = cycle["credits_estimated"]
        collection_completed_at = datetime.now(timezone.utc).isoformat()
        token["completed_at"] = collection_completed_at
        report.update({
            "schema_version": 1, "provider": "HELIUS",
            "generated_at": now.isoformat(),
            "completed_at": collection_completed_at,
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
            "dex_buys": token["dex_swaps"].get("buys", 0),
            "dex_sells": token["dex_swaps"].get("sells", 0),
            "creator_status": token["creator"].get("status"),
            "creator_launches": token["creator_history"].get("launches_returned", 0),
            "requests_used": cycle["requests_used"],
            "credits_estimated": cycle["credits_estimated"],
        }
