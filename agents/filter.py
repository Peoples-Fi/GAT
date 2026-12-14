import json
import time
import math
import base64
import hashlib
import statistics

from pathlib import Path
from decimal import Decimal, InvalidOperation

import requests

from solders.pubkey import Pubkey

from datetime import datetime, timezone

# ============================================================
# CONFIGURATION
# ============================================================


from config import settings

ROOT = settings.ROOT

INPUT_FILE = settings.SCOUT_INPUT
OUTPUT_FILE = settings.FILTER_OUTPUT

RUGCHECK_URL = "https://api.rugcheck.xyz/v1/tokens"
SOLANA_RPC = settings.SOLANA_RPC_URL

TOKEN_PROGRAM = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN_2022_PROGRAM = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
WRAPPED_SOL_MINT = "So11111111111111111111111111111111111111112"

SYSTEM_PROGRAM = "11111111111111111111111111111111"

PUMPSWAP_PROGRAM = "pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA"

RAYDIUM_CLMM_PROGRAM = "CAMMCzo5YL8w4VFF8KVHrK22GGUsp5VTaW7grrKgrWqK"
RAYDIUM_LOCK_PROGRAM = "LockrWmn6K5twhz3y9w1dQERbmgSaRkfnTeTKbpofwE"

# Raydium CLMM PoolState account layout

RAYDIUM_CLMM_POOL_DISCRIMINATOR = bytes([
    247, 237, 227, 245, 215, 195, 222, 70
])

RAYDIUM_CLMM_TOKEN_MINT_0_OFFSET = 73
RAYDIUM_CLMM_TOKEN_MINT_1_OFFSET = 105

METEORA_DLMM_PROGRAM = "LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo"
METEORA_DAMM_V2_PROGRAM = "cpamdpZCGKUy5JxQXB4dcpGPiikHawvSWAd6mEn1sGG"
# Meteora DLMM LbPair account layout

METEORA_DLMM_LB_PAIR_DISCRIMINATOR = bytes([
    33, 11, 49, 98, 181, 101, 177, 13
])

METEORA_DLMM_TOKEN_X_MINT_OFFSET = 88
METEORA_DLMM_TOKEN_Y_MINT_OFFSET = 120


# Meteora DAMM v2 Pool account layout

METEORA_DAMM_V2_POOL_DISCRIMINATOR = bytes([
    241, 154, 109, 4, 17, 177, 109, 188
])

METEORA_DAMM_V2_TOKEN_A_MINT_OFFSET = 168
METEORA_DAMM_V2_TOKEN_B_MINT_OFFSET = 200

# Meteora DLMM Position account discriminators.

METEORA_POSITION_V2_DISCRIMINATOR = bytes([
    117, 176, 212, 199, 245, 180, 133, 182
])

METEORA_POSITION_LEGACY_DISCRIMINATOR = bytes([
    170, 188, 143, 228, 122, 64, 247, 208
])

# Meteora DLMM LimitOrder discriminator.

METEORA_LIMIT_ORDER_DISCRIMINATOR = bytes([
    137, 183, 212, 91, 115, 29, 141, 227
])

METEORA_POSITION_V2_MIN_SIZE = 8120

METEORA_POSITION_LB_PAIR_OFFSET = 8
METEORA_POSITION_OWNER_OFFSET = 40
METEORA_POSITION_SHARES_OFFSET = 72

METEORA_POSITION_LOWER_BIN_OFFSET = 7912
METEORA_POSITION_UPPER_BIN_OFFSET = 7916

METEORA_POSITION_OPERATOR_OFFSET = 7960
METEORA_POSITION_LOCK_OFFSET = 7992
METEORA_POSITION_SUBJECTED_LOCK_OFFSET = 8000
METEORA_POSITION_FEE_OWNER_OFFSET = 8001

METEORA_POSITION_INLINE_BINS = 70
METEORA_POSITION_SHARE_SIZE = 16

MAX_METEORA_POSITIONS_TO_PROCESS = 5000


TIMEOUT = settings.FILTER_TIMEOUT
DELAY_SECONDS = settings.FILTER_DELAY_SECONDS

MAX_TOP_HOLDER_PCT = settings.MAX_TOP_HOLDER_PCT
MAX_TOP10_HOLDERS_PCT = settings.MAX_TOP10_HOLDERS_PCT
CRITICAL_TOP10_PCT = settings.CRITICAL_TOP10_PCT

MAX_AUTHORITIES_TO_ANALYZE = settings.MAX_AUTHORITIES_TO_ANALYZE
MAX_TRANSACTIONS_PER_AUTHORITY = settings.MAX_TRANSACTIONS_PER_AUTHORITY

MIN_LP_LOCKED_PCT = settings.MIN_LP_LOCKED_PCT
MIN_MEANINGFUL_POOL_USD = settings.MIN_MEANINGFUL_POOL_USD

RPC_MIN_INTERVAL_SECONDS = settings.RPC_MIN_INTERVAL_SECONDS
RPC_MAX_ATTEMPTS = settings.RPC_MAX_ATTEMPTS
RPC_MAX_RETRY_WAIT = settings.RPC_MAX_RETRY_WAIT
RPC_MAX_HTTP_REQUESTS = settings.RPC_MAX_HTTP_REQUESTS

_rpc_http_requests = 0
_rpc_budget_exhausted = False

_last_rpc_request_time = 0.0
_last_rpc_errors = {}

def collect_verified_pool_vault_exclusions(lp_verification):
    """Collect only independently verified pool PDAs and explicit vault accounts."""
    pools = set()
    vaults = set()
    if not isinstance(lp_verification, dict):
        return {"pool_authorities": [], "vault_accounts": []}

    markets = lp_verification.get("markets")
    if not isinstance(markets, list):
        return {"pool_authorities": [], "vault_accounts": []}

    for item in markets:
        if not isinstance(item, dict):
            continue
        pool = item.get("pool")
        verified = (
            item.get("pool_pda_verified") is True
            or (
                item.get("pool_verified") is True
                and item.get("pair_verified") is True
            )
        )
        if not verified or not isinstance(pool, str) or not pool.strip():
            continue
        pools.add(pool.strip())

        pool_data = item.get("pool_data")
        if isinstance(pool_data, dict):
            for key in (
                "pool_base_token_account",
                "pool_quote_token_account",
                "token_a_vault",
                "token_b_vault",
                "token_x_vault",
                "token_y_vault",
            ):
                value = pool_data.get(key)
                if isinstance(value, str) and value.strip():
                    vaults.add(value.strip())

        for key in ("base_vault", "quote_vault"):
            value = item.get(key)
            if isinstance(value, str) and value.strip():
                vaults.add(value.strip())
            elif isinstance(value, dict):
                for address_key in ("address", "pubkey", "account"):
                    address = value.get(address_key)
                    if isinstance(address, str) and address.strip():
                        vaults.add(address.strip())

    return {
        "pool_authorities": sorted(pools),
        "vault_accounts": sorted(vaults),
    }


def _holder_concentration_from_balances(
    account_balances,
    authority_balances,
    eligible_supply,
):
    """Return concentration over circulating holders, excluding verified pool custody."""
    if (
        isinstance(eligible_supply, bool)
        or not isinstance(eligible_supply, Decimal)
        or not eligible_supply.is_finite()
        or eligible_supply <= 0
    ):
        raise ValueError("Eligible holder supply is unavailable after pool/vault exclusions.")

    accounts = sorted(
        account_balances,
        key=lambda item: item["amount"],
        reverse=True,
    )
    authorities = sorted(
        authority_balances.items(),
        key=lambda item: item[1]["amount"],
        reverse=True,
    )
    if not accounts or not authorities:
        raise ValueError("No eligible non-pool holder accounts remain.")

    top1_account_pct = accounts[0]["amount"] / eligible_supply * Decimal("100")
    top20_accounts_pct = sum(
        (item["amount"] for item in accounts[:20]), Decimal("0")
    ) / eligible_supply * Decimal("100")
    top1_authority_pct = authorities[0][1]["amount"] / eligible_supply * Decimal("100")
    top20_authorities_pct = sum(
        (item[1]["amount"] for item in authorities[:20]), Decimal("0")
    ) / eligible_supply * Decimal("100")

    percentages = (
        top1_account_pct,
        top20_accounts_pct,
        top1_authority_pct,
        top20_authorities_pct,
    )
    if any(not item.is_finite() or item < 0 or item > Decimal("100.01") for item in percentages):
        raise ValueError("Inconsistent eligible holder concentration percentages.")

    return {
        "top1_account_pct": top1_account_pct,
        "top20_accounts_pct": top20_accounts_pct,
        "top1_authority_pct": top1_authority_pct,
        "top20_authorities_pct": top20_authorities_pct,
        "eligible_holder_supply": eligible_supply,
        "eligible_accounts_checked": len(accounts),
        "eligible_authorities_checked": len(authorities),
    }

# ============================================================
# HTTP REQUEST HANDLER
# ============================================================


class SolanaRPCRequestError(RuntimeError):
    """Error HTTP de Solana RPC con clasificación de reintento."""

    def __init__(
        self,
        message,
        *,
        retryable=False,
        status_code=None,
        retry_after=None,
    ):
        super().__init__(message)
        self.retryable = retryable
        self.status_code = status_code
        self.retry_after = retry_after


def request_json(method, url, payload=None):
    global _rpc_http_requests
    global _rpc_budget_exhausted
    global _last_rpc_request_time

    is_solana_rpc = (
        isinstance(url, str)
        and bool(SOLANA_RPC)
        and url.rstrip("/") == SOLANA_RPC.rstrip("/")
    )

    if is_solana_rpc:
        if _rpc_http_requests >= RPC_MAX_HTTP_REQUESTS:
            _rpc_budget_exhausted = True
            print(
                "[RPC BUDGET] HTTP request limit reached: "
                f"{_rpc_http_requests}/{RPC_MAX_HTTP_REQUESTS}"
            )
            return None

        _rpc_http_requests += 1

        try:
            from agents.solana_rpc import (
                HeliusMonthlyBudgetError,
                request_with_shared_limit,
            )

            response = request_with_shared_limit(
                requests.request,
                method,
                url,
                json=payload,
                headers={"Accept": "application/json"},
                timeout=TIMEOUT,
                module="filter",
                min_interval_seconds=RPC_MIN_INTERVAL_SECONDS,
            )
        except HeliusMonthlyBudgetError:
            raise SolanaRPCRequestError(
                "Helius monthly credit budget blocked the request",
                retryable=False,
            ) from None
        except requests.RequestException as exc:
            # No incluir exc: puede contener la URL y credenciales.
            raise SolanaRPCRequestError(
                "Solana RPC transport failure",
                retryable=True,
            ) from exc

        status = response.status_code
        if status >= 400:
            from agents.solana_rpc import get_retry_after_seconds

            retry_after = get_retry_after_seconds(response)

            raise SolanaRPCRequestError(
                f"Solana RPC HTTP status {status}",
                retryable=status in {408, 429, 500, 502, 503, 504},
                status_code=status,
                retry_after=retry_after,
            )

        try:
            data = response.json()
        except ValueError as exc:
            raise SolanaRPCRequestError(
                "Solana RPC returned invalid JSON",
                retryable=False,
            ) from exc

        if not isinstance(data, dict):
            raise SolanaRPCRequestError(
                "Solana RPC returned a non-object JSON response",
                retryable=False,
            )

        return data

    # RugCheck conserva su política HTTP independiente.
    max_attempts = 4
    retry_status_codes = {429, 500, 502, 503, 504}

    for attempt in range(1, max_attempts + 1):
        try:
            response = requests.request(
                method,
                url,
                json=payload,
                headers={"Accept": "application/json"},
                timeout=TIMEOUT,
            )

            if response.status_code in retry_status_codes:
                if attempt < max_attempts:
                    retry_after = response.headers.get("Retry-After")
                    try:
                        wait_seconds = float(retry_after)
                    except (TypeError, ValueError):
                        wait_seconds = 2 ** attempt

                    wait_seconds = max(0, min(wait_seconds, 30))
                    print(
                        f"[FILTER RETRY] HTTP {response.status_code}. "
                        f"Intento {attempt}/{max_attempts}. "
                        f"Esperando {wait_seconds}s..."
                    )
                    time.sleep(wait_seconds)
                    continue

            response.raise_for_status()
            return response.json()

        except requests.RequestException as exc:
            if attempt < max_attempts:
                wait_seconds = min(2 ** attempt, 30)
                print(
                    "[FILTER RETRY] Error temporal en API externa. "
                    f"Intento {attempt}/{max_attempts}: {exc}"
                )
                time.sleep(wait_seconds)
                continue

            print("[FILTER API ERROR] API externa no disponible.")

        except ValueError:
            print("[FILTER API ERROR] Invalid JSON from external API.")
            return None

    return None


# ============================================================
# RUGCHECK API
# ============================================================

def get_rugcheck_report(mint):

    url = f"{RUGCHECK_URL}/{mint}/report"
    return request_json("GET", url)

def get_rugcheck_insider_graph(mint):

    if not isinstance(mint, str) or not mint.strip():
        return None

    url = (
        f"{RUGCHECK_URL}/{mint.strip()}"
        "/insiders/graph"
    )

    return request_json("GET", url)

# ============================================================
# SOLANA RPC
# ============================================================

def rpc_call(method, params):
    global _last_rpc_errors

    _last_rpc_errors[method] = None

    if not SOLANA_RPC:
        reason = "SOLANA_RPC_URL is not configured in .env"
        _last_rpc_errors[method] = reason
        print(f"[RPC ERROR] {reason}")
        return None

    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": method,
        "params": params,
    }

    retryable_messages = (
        "request deprioritized",
        "too many requests",
        "rate limit",
        "rate limited",
        "too many accounts",
        "node is behind",
        "service unavailable",
        "temporarily unavailable",
        "overloaded",
    )

    for attempt in range(1, RPC_MAX_ATTEMPTS + 1):
        try:
            data = request_json(
                "POST",
                SOLANA_RPC,
                payload,
            )

        except SolanaRPCRequestError as exc:
            reason = str(exc)
            _last_rpc_errors[method] = reason

            if exc.retryable and attempt < RPC_MAX_ATTEMPTS:
                if exc.retry_after is not None:
                    wait_seconds = min(exc.retry_after, 30)
                else:
                    wait_seconds = min(
                        2 ** attempt,
                        RPC_MAX_RETRY_WAIT,
                    )

                print(
                    f"[RPC RETRY] {method}: {reason}. "
                    f"Intento {attempt}/{RPC_MAX_ATTEMPTS}. "
                    f"Esperando {wait_seconds}s..."
                )
                time.sleep(wait_seconds)
                continue

            print(f"[RPC ERROR] {method}: {reason}")
            return None

        if _rpc_budget_exhausted:
            reason = (
                "Solana RPC HTTP request budget exhausted: "
                f"{_rpc_http_requests}/{RPC_MAX_HTTP_REQUESTS}"
            )
            _last_rpc_errors[method] = reason
            print(f"[RPC ERROR] {method}: {reason}")
            return None

        if not isinstance(data, dict):
            reason = "No valid JSON-RPC response received"
            _last_rpc_errors[method] = reason
            print(f"[RPC ERROR] {method}: {reason}")
            return None

        error = data.get("error")
        if error:
            if isinstance(error, dict):
                error_code = error.get("code")
                error_message = str(error.get("message", ""))
            else:
                error_code = None
                error_message = str(error)

            reason = (
                f"JSON-RPC error "
                f"(code={error_code}): {error_message}"
            )
            _last_rpc_errors[method] = reason

            normalized_message = error_message.lower()
            retryable = any(
                message in normalized_message
                for message in retryable_messages
            )

            if retryable and attempt < RPC_MAX_ATTEMPTS:
                wait_seconds = min(
                    2 ** attempt,
                    RPC_MAX_RETRY_WAIT,
                )
                print(
                    f"[RPC RETRY] {method}: {reason}. "
                    f"Intento {attempt}/{RPC_MAX_ATTEMPTS}. "
                    f"Esperando {wait_seconds}s..."
                )
                time.sleep(wait_seconds)
                continue

            print(f"[RPC ERROR] {method}: {reason}")
            return None

        if "result" not in data:
            reason = "JSON-RPC response does not contain result"
            _last_rpc_errors[method] = reason
            print(f"[RPC ERROR] {method}: {reason}")
            return None

        _last_rpc_errors[method] = None
        return data["result"]

    reason = "Maximum RPC attempts exceeded"
    _last_rpc_errors[method] = reason
    return None


def get_account_info(address):

    result = rpc_call(
        "getAccountInfo",
        [
            address,
            {
                "encoding": "base64",
                "commitment": "confirmed",
            },
        ],
    )

    if not isinstance(result, dict):
        return None

    return result.get("value")


def get_token_account_mints(addresses):

    if not isinstance(addresses, list):
        return {
            "available": False,
            "accounts": {},
            "requested": 0,
            "resolved": 0,
            "failed": 0,
            "failed_batches": 0,
            "batch_count": 0,
            "complete": False,
            "error": "Invalid addresses list",
        }

    unique_addresses = list(dict.fromkeys(
        address.strip()
        for address in addresses
        if isinstance(address, str) and address.strip()
    ))

    if not unique_addresses:
        return {
            "available": False,
            "accounts": {},
            "requested": 0,
            "resolved": 0,
            "failed": 0,
            "failed_batches": 0,
            "batch_count": 0,
            "complete": False,
            "error": "No valid account addresses",
        }

    accounts = {
        address: {
            "available": False,
            "mint": None,
            "error": None,
        }
        for address in unique_addresses
    }

    failed_batches = 0
    batch_count = 0

    for start in range(0, len(unique_addresses), 100):

        batch = unique_addresses[start:start + 100]
        batch_count += 1

        result = rpc_call(
            "getMultipleAccounts",
            [
                batch,
                {
                    "encoding": "base64",
                    "commitment": "confirmed",
                },
            ],
        )

        if not isinstance(result, dict):

            failed_batches += 1

            error = (
                _last_rpc_errors.get("getMultipleAccounts")
                or "Multiple accounts request failed"
            )

            for address in batch:
                accounts[address]["error"] = error

            continue

        values = result.get("value")

        if not isinstance(values, list) or len(values) != len(batch):

            failed_batches += 1

            for address in batch:
                accounts[address]["error"] = (
                    "Invalid multiple accounts response"
                )

            continue

        for address, account in zip(batch, values):

            if not isinstance(account, dict):
                accounts[address]["error"] = (
                    "Token account unavailable"
                )
                continue

            owner = account.get("owner")

            if owner not in (
                TOKEN_PROGRAM,
                TOKEN_2022_PROGRAM,
            ):
                accounts[address]["error"] = (
                    "Account is not owned by a supported token program"
                )
                continue

            try:
                raw_data = decode_account_data(account)

            except Exception as exc:
                accounts[address]["error"] = (
                    f"Account decoding failed: {exc}"
                )
                continue

            if len(raw_data) < 165:
                accounts[address]["error"] = (
                    "Invalid token account data length"
                )
                continue

            mint_bytes = raw_data[0:32]

            if len(mint_bytes) != 32 or mint_bytes == bytes(32):
                accounts[address]["error"] = (
                    "Invalid mint address bytes"
                )
                continue

            accounts[address] = {
                "available": True,
                "mint": base58_encode(mint_bytes),
                "token_program": owner,
                "error": None,
            }

    resolved = sum(
        1
        for account in accounts.values()
        if account.get("available") is True
    )

    failed = len(unique_addresses) - resolved

    complete = failed == 0

    return {
        "available": True,
        "accounts": accounts,
        "requested": len(unique_addresses),
        "resolved": resolved,
        "failed": failed,
        "failed_batches": failed_batches,
        "batch_count": batch_count,
        "complete": complete,
        "error": (
            None
            if complete
            else "One or more accounts could not be verified"
        ),
    }

def get_program_accounts(program_id, filters=None):

    config = {
        "encoding": "base64",
        "commitment": "confirmed",
    }

    if filters:
        config["filters"] = filters

    return rpc_call(
        "getProgramAccounts",
        [
            program_id,
            config,
        ],
    )


def get_token_supply(mint):

    result = rpc_call(
        "getTokenSupply",
        [
            mint,
            {"commitment": "confirmed"},
        ],
    )

    if not isinstance(result, dict):
        return None

    return result.get("value")


def decode_account_data(account):

    if not isinstance(account, dict):
        raise ValueError("Invalid account information")

    account_data = account.get("data")

    if (
        not isinstance(account_data, list)
        or not account_data
        or not isinstance(account_data[0], str)
    ):
        raise ValueError("Invalid account data")

    return base64.b64decode(
        account_data[0],
        validate=True,
    )


def decode_spl_token_account(data):

    if not isinstance(data, bytes):
        raise ValueError(
            "SPL Token account data must be bytes"
        )

    if len(data) != 165:
        raise ValueError(
            "Invalid SPL Token account size"
        )

    state = data[108]

    if state not in (1, 2):
        raise ValueError(
            "Invalid SPL Token account state"
        )

    return {
        "mint": base58_encode(data[0:32]),
        "authority": base58_encode(data[32:64]),
        "amount": int.from_bytes(
            data[64:72],
            byteorder="little",
        ),
        "state": state,
        "initialized": state == 1,
        "frozen": state == 2,
    }

# ============================================================

def decode_mint_authorities(data):

    if not isinstance(data, bytes):
        raise ValueError(
            "SPL Mint account data must be bytes"
        )

    if len(data) < 82:
        raise ValueError(
            "SPL Mint account data is incomplete"
        )

    mint_authority_option = int.from_bytes(
        data[0:4],
        byteorder="little",
    )

    freeze_authority_option = int.from_bytes(
        data[46:50],
        byteorder="little",
    )

    if mint_authority_option not in (0, 1):
        raise ValueError(
            "Invalid mint authority COption"
        )

    if freeze_authority_option not in (0, 1):
        raise ValueError(
            "Invalid freeze authority COption"
        )

    initialized = data[45]

    if initialized != 1:
        raise ValueError(
            "SPL Mint account is not initialized"
        )

    mint_authority = None
    freeze_authority = None

    if mint_authority_option == 1:
        mint_authority = base58_encode(data[4:36])

    if freeze_authority_option == 1:
        freeze_authority = base58_encode(data[50:82])

    return {
        "mint_authority": mint_authority,
        "freeze_authority": freeze_authority,
        "mint_authority_active": mint_authority is not None,
        "freeze_authority_active": freeze_authority is not None,
        "supply": int.from_bytes(data[36:44], byteorder="little"),
        "decimals": data[44],
        "initialized": True,
    }

# BASE58 ENCODING
# ============================================================

def _encode_base58(data):

    alphabet = (
        "123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
        "abcdefghijkmnopqrstuvwxyz"
    )

    leading_zeros = (
        len(data) - len(data.lstrip(b"\x00"))
    )

    number = int.from_bytes(data, "big")
    encoded = ""

    while number > 0:

        number, remainder = divmod(number, 58)
        encoded = alphabet[remainder] + encoded

    return "1" * leading_zeros + encoded


# ============================================================
# ANCHOR DISCRIMINATOR
# ============================================================

def get_anchor_discriminator(account_name):

    digest = hashlib.sha256(
        f"account:{account_name}".encode("utf-8")
    ).digest()

    return digest[:8]


# ============================================================
# TOKEN METADATA STRING READER
# ============================================================

def _read_metadata_string(data, offset):

    if offset + 4 > len(data):
        raise ValueError("Incomplete metadata string length")

    length = int.from_bytes(
        data[offset:offset + 4],
        "little",
    )

    offset += 4
    end = offset + length

    if end > len(data):
        raise ValueError("Metadata string exceeds extension length")

    value = data[offset:end].decode("utf-8")

    return value, end


# ============================================================
# TOKEN-2022 ON-CHAIN EXTENSION READER
# ============================================================

def get_onchain_token_2022_extensions(mint):

    extension_types = {
        18: "metadataPointer",
        19: "tokenMetadata",
    }

    result = rpc_call(
        "getAccountInfo",
        [
            mint,
            {
                "encoding": "base64",
                "commitment": "confirmed",
            },
        ],
    )

    def unavailable(reason, **extra):

        return {
            "available": False,
            "reason": reason,
            "active_extensions": [],
            "extension_details": [],
            **extra,
        }

    if not isinstance(result, dict):
        return unavailable("RPC account information unavailable")

    account = result.get("value")

    if not isinstance(account, dict):
        return unavailable("Mint account not found")

    owner = account.get("owner")

    if owner != TOKEN_2022_PROGRAM:

        return unavailable(
            "Mint is not owned by Token-2022",
            account_owner=owner,
        )

    try:
        raw = decode_account_data(account)
    except (ValueError, TypeError):
        return unavailable("Unable to decode base64 account data")

    if len(raw) == 82:

        return {
            "available": True,
            "account_owner": owner,
            "account_size": len(raw),
            "account_type": "Mint",
            "active_extensions": [],
            "extension_details": [],
            "metadata_pointer": None,
            "token_metadata": None,
            "unknown_extensions": [],
        }

    if len(raw) < 166:

        return unavailable(
            "Unexpected Token-2022 Mint account size",
            account_size=len(raw),
        )

    if raw[165] != 1:

        return unavailable(
            "Account is not identified as a Mint",
            account_type_byte=raw[165],
        )

    active_extensions = []
    extension_details = []
    unknown_extensions = []
    decoded = {}

    offset = 166

    try:

        while offset < len(raw):

            if offset + 4 > len(raw):

                if raw[offset:] == bytes(len(raw) - offset):
                    break

                raise ValueError("Incomplete TLV header")

            extension_type = int.from_bytes(
                raw[offset:offset + 2],
                "little",
            )

            extension_length = int.from_bytes(
                raw[offset + 2:offset + 4],
                "little",
            )

            offset += 4

            if extension_type == 0:
                break

            end = offset + extension_length

            if end > len(raw):
                raise ValueError("TLV extension exceeds account data length")

            payload = raw[offset:end]

            extension_name = extension_types.get(
                extension_type,
                f"unknown_extension_{extension_type}",
            )

            active_extensions.append(extension_name)

            detail = {
                "type": extension_type,
                "name": extension_name,
                "length": extension_length,
            }

            if extension_type == 18:

                if len(payload) != 64:
                    raise ValueError("Invalid MetadataPointer extension length")

                authority_bytes = payload[:32]
                address_bytes = payload[32:64]

                authority = (
                    None
                    if authority_bytes == bytes(32)
                    else _encode_base58(authority_bytes)
                )

                metadata_address = (
                    None
                    if address_bytes == bytes(32)
                    else _encode_base58(address_bytes)
                )

                decoded["metadata_pointer"] = {
                    "authority": authority,
                    "metadata_address": metadata_address,
                }

                detail["decoded"] = decoded["metadata_pointer"]

            elif extension_type == 19:

                if len(payload) < 72:
                    raise ValueError("TokenMetadata extension is too short")

                metadata_authority_bytes = payload[:32]
                metadata_mint_bytes = payload[32:64]

                update_authority = (
                    None
                    if metadata_authority_bytes == bytes(32)
                    else _encode_base58(metadata_authority_bytes)
                )

                metadata_mint = _encode_base58(metadata_mint_bytes)

                name, position = _read_metadata_string(payload, 64)
                symbol, position = _read_metadata_string(payload, position)
                uri, position = _read_metadata_string(payload, position)

                if position + 4 > len(payload):
                    raise ValueError("Missing additional metadata count")

                field_count = int.from_bytes(
                    payload[position:position + 4],
                    "little",
                )

                position += 4
                additional_metadata = {}

                if field_count > 1000:
                    raise ValueError("Unreasonable additional metadata count")

                for _ in range(field_count):

                    key, position = _read_metadata_string(
                        payload,
                        position,
                    )

                    value, position = _read_metadata_string(
                        payload,
                        position,
                    )

                    if key in additional_metadata:
                        raise ValueError("Duplicate additional metadata key")

                    additional_metadata[key] = value

                if position != len(payload):
                    raise ValueError("Unexpected trailing TokenMetadata data")

                decoded["token_metadata"] = {
                    "update_authority": update_authority,
                    "mint": metadata_mint,
                    "mint_matches_requested": metadata_mint == mint,
                    "name": name,
                    "symbol": symbol,
                    "uri": uri,
                    "additional_metadata": additional_metadata,
                }

                detail["decoded"] = decoded["token_metadata"]

            else:

                unknown_extensions.append({
                    "type": extension_type,
                    "length": extension_length,
                })

            extension_details.append(detail)
            offset = end

    except (ValueError, UnicodeDecodeError) as exc:

        return unavailable(
            f"Extension decoding failed: {exc}",
            account_owner=owner,
            account_size=len(raw),
            active_extensions=active_extensions,
            extension_details=extension_details,
        )

    return {
        "available": True,
        "account_owner": owner,
        "account_size": len(raw),
        "account_type": "Mint",
        "active_extensions": active_extensions,
        "extension_details": extension_details,
        "unknown_extensions": unknown_extensions,
        "metadata_pointer": decoded.get("metadata_pointer"),
        "token_metadata": decoded.get("token_metadata"),
    }


# ============================================================
# TOKEN-2022 METADATA COMPARISON
# ============================================================

def compare_token_2022_metadata(
    rugcheck_report,
    onchain_data,
    mint,
):

    if not isinstance(onchain_data, dict):

        return {
            "status": "INCOMPLETE",
            "fields": {},
            "reason": "On-chain data unavailable",
        }

    if not onchain_data.get("available"):

        return {
            "status": "INCOMPLETE",
            "fields": {},
            "reason": onchain_data.get(
                "reason",
                "On-chain verification unavailable",
            ),
        }

    if onchain_data.get("account_owner") != TOKEN_2022_PROGRAM:

        return {
            "status": "INCOMPLETE",
            "fields": {},
            "reason": "On-chain account owner is not Token-2022",
        }

    if onchain_data.get("account_type") != "Mint":

        return {
            "status": "INCOMPLETE",
            "fields": {},
            "reason": "On-chain account is not a Mint",
        }

    extensions = rugcheck_report.get("token_extensions")

    if not isinstance(extensions, dict):
        extensions = {}

    rug_pointer = extensions.get("metadataPointer")
    rug_metadata = extensions.get("tokenMetadata")

    chain_pointer = onchain_data.get("metadata_pointer")
    chain_metadata = onchain_data.get("token_metadata")

    fields = {}

    def compare_field(name, source, source_key, chain, chain_key):

        if (
            not isinstance(source, dict)
            or source_key not in source
            or not isinstance(chain, dict)
            or chain_key not in chain
        ):

            fields[name] = {
                "status": "INCOMPLETE",
                "rugcheck": None,
                "onchain": None,
            }

            return

        source_value = source[source_key]
        chain_value = chain[chain_key]

        fields[name] = {
            "status": "MATCH" if source_value == chain_value else "MISMATCH",
            "rugcheck": source_value,
            "onchain": chain_value,
        }

    compare_field(
        "metadata_pointer_authority",
        rug_pointer,
        "authority",
        chain_pointer,
        "authority",
    )

    compare_field(
        "metadata_pointer_address",
        rug_pointer,
        "metadataAddress",
        chain_pointer,
        "metadata_address",
    )

    compare_field(
        "metadata_update_authority",
        rug_metadata,
        "authority",
        chain_metadata,
        "update_authority",
    )

    compare_field(
        "metadata_mint",
        rug_metadata,
        "mint",
        chain_metadata,
        "mint",
    )

    compare_field(
        "metadata_name",
        rug_metadata,
        "name",
        chain_metadata,
        "name",
    )

    compare_field(
        "metadata_symbol",
        rug_metadata,
        "symbol",
        chain_metadata,
        "symbol",
    )

    compare_field(
        "metadata_uri",
        rug_metadata,
        "uri",
        chain_metadata,
        "uri",
    )

    if (
        isinstance(chain_metadata, dict)
        and "mint_matches_requested" in chain_metadata
    ):

        mint_matches = (
            chain_metadata["mint_matches_requested"] is True
        )

        fields["requested_mint_validation"] = {
            "status": "MATCH" if mint_matches else "MISMATCH",
            "expected": mint,
            "actual": chain_metadata.get("mint"),
        }

    else:

        fields["requested_mint_validation"] = {
            "status": "INCOMPLETE",
            "expected": mint,
            "actual": (
                chain_metadata.get("mint")
                if isinstance(chain_metadata, dict)
                else None
            ),
        }

    statuses = [
        item["status"]
        for item in fields.values()
    ]

    if "MISMATCH" in statuses:
        overall_status = "MISMATCH"
    elif "INCOMPLETE" in statuses:
        overall_status = "INCOMPLETE"
    else:
        overall_status = "VERIFIED"

    return {
        "status": overall_status,
        "fields": fields,
        "fields_checked": len(fields),
        "matches": statuses.count("MATCH"),
        "mismatches": statuses.count("MISMATCH"),
        "incomplete": statuses.count("INCOMPLETE"),
    }


# ============================================================
# PUMPSWAP POOL DECODER
# ============================================================

def decode_pumpswap_pool(data):

    if len(data) < 211:
        raise ValueError("PumpSwap pool account is too short")

    expected_discriminator = get_anchor_discriminator("Pool")

    if data[:8] != expected_discriminator:
        raise ValueError("Invalid PumpSwap Pool discriminator")

    offset = 8

    pool_bump = data[offset]
    offset += 1

    index = int.from_bytes(data[offset:offset + 2], "little")
    offset += 2

    creator = _encode_base58(data[offset:offset + 32])
    offset += 32

    base_mint = _encode_base58(data[offset:offset + 32])
    offset += 32

    quote_mint = _encode_base58(data[offset:offset + 32])
    offset += 32

    lp_mint = _encode_base58(data[offset:offset + 32])
    offset += 32

    pool_base_account = _encode_base58(data[offset:offset + 32])
    offset += 32

    pool_quote_account = _encode_base58(data[offset:offset + 32])
    offset += 32

    lp_supply = int.from_bytes(data[offset:offset + 8], "little")

    return {
        "pool_bump": pool_bump,
        "index": index,
        "creator": creator,
        "base_mint": base_mint,
        "quote_mint": quote_mint,
        "lp_mint": lp_mint,
        "pool_base_token_account": pool_base_account,
        "pool_quote_token_account": pool_quote_account,
        "lp_supply": lp_supply,
    }


# ============================================================
# SPL TOKEN ACCOUNT VALIDATION
# ============================================================

def verify_token_account(
    address,
    expected_mint,
    expected_authority=None,
):

    account = get_account_info(address)

    if not account:
        raise ValueError(f"Token account not found: {address}")

    token_program = account.get("owner")

    if token_program not in (TOKEN_PROGRAM, TOKEN_2022_PROGRAM):
        raise ValueError("Account is not owned by a supported token program")

    raw = decode_account_data(account)

    if len(raw) < 165:
        raise ValueError("Token account data is too short")

    actual_mint = _encode_base58(raw[:32])
    actual_authority = _encode_base58(raw[32:64])

    if actual_mint != expected_mint:
        raise ValueError(f"Token account mint mismatch: {address}")

    if (
        expected_authority is not None
        and actual_authority != expected_authority
    ):
        raise ValueError(f"Token account authority mismatch: {address}")

    return {
        "address": address,
        "program_owner": token_program,
        "mint": actual_mint,
        "authority": actual_authority,
        "data_size": len(raw),
    }


def _verify_pumpswap_pool_identity(pool_address, pool):
    """Verify the PumpSwap Pool PDA and its Token-2022 LP mint PDA."""
    if not isinstance(pool, dict):
        raise ValueError("PumpSwap pool state is invalid")

    index = pool.get("index")
    if (
        isinstance(index, bool)
        or not isinstance(index, int)
        or not 0 <= index <= 65535
    ):
        raise ValueError("PumpSwap pool index is invalid")

    try:
        program_id = Pubkey.from_string(PUMPSWAP_PROGRAM)
        creator = Pubkey.from_string(pool["creator"])
        base_mint = Pubkey.from_string(pool["base_mint"])
        quote_mint = Pubkey.from_string(pool["quote_mint"])
        pool_key = Pubkey.from_string(pool_address)
    except (KeyError, TypeError, ValueError):
        raise ValueError("PumpSwap pool PDA inputs are invalid") from None

    derived_pool, derived_bump = Pubkey.find_program_address(
        [
            b"pool",
            index.to_bytes(2, "little"),
            bytes(creator),
            bytes(base_mint),
            bytes(quote_mint),
        ],
        program_id,
    )

    if derived_pool != pool_key:
        raise ValueError("PumpSwap pool address does not match its PDA")

    pool_bump = pool.get("pool_bump")
    if (
        isinstance(pool_bump, bool)
        or not isinstance(pool_bump, int)
        or pool_bump != derived_bump
    ):
        raise ValueError("PumpSwap pool bump does not match its PDA")

    derived_lp_mint, _ = Pubkey.find_program_address(
        [b"pool_lp_mint", bytes(derived_pool)],
        program_id,
    )

    try:
        recorded_lp_mint = Pubkey.from_string(pool["lp_mint"])
    except (KeyError, TypeError, ValueError):
        raise ValueError("PumpSwap LP mint address is invalid") from None

    if derived_lp_mint != recorded_lp_mint:
        raise ValueError("PumpSwap LP mint does not match its PDA")

    return {
        "pool_pda": str(derived_pool),
        "lp_mint_pda": str(derived_lp_mint),
    }


# ============================================================
# PUMPSWAP LP VERIFIER
# ============================================================

def verify_pumpswap_pool(
    token_mint,
    pool_address,
    reported_lp_mint,
):

    result = {
        "protocol": "PUMPSWAP",
        "pool": pool_address,
        "available": False,
        "pool_verified": False,
        "pair_verified": False,
        "lp_mint_verified": False,
        "pool_pda_verified": False,
        "lp_mint_pda_verified": False,
        "vaults_verified": False,
        "mint_authority_classification": "UNVERIFIED",
        "mint_authority_matches_pool": False,
        "lock_verified": False,
        "status": "UNVERIFIED",
        "warnings": [],
        "critical": [],
    }

    try:

        pool_account = get_account_info(pool_address)

        if not pool_account:
            raise ValueError("PumpSwap pool account not found")

        if pool_account.get("owner") != PUMPSWAP_PROGRAM:
            raise ValueError("Pool owner does not match PumpSwap program")

        pool_data = decode_account_data(pool_account)
        pool = decode_pumpswap_pool(pool_data)
        _verify_pumpswap_pool_identity(pool_address, pool)

        result["pool_verified"] = True
        result["pool_pda_verified"] = True
        result["lp_mint_pda_verified"] = True

        if token_mint not in (pool["base_mint"], pool["quote_mint"]):
            raise ValueError("Analyzed token does not match pool mints")

        result["pair_verified"] = True

        if reported_lp_mint != pool["lp_mint"]:
            raise ValueError("Reported LP mint does not match on-chain pool LP mint")

        result["lp_mint_verified"] = True

        base_vault = verify_token_account(
            pool["pool_base_token_account"],
            pool["base_mint"],
            pool_address,
        )

        quote_vault = verify_token_account(
            pool["pool_quote_token_account"],
            pool["quote_mint"],
            pool_address,
        )

        result["vaults_verified"] = True

        lp_account = get_account_info(pool["lp_mint"])

        if not lp_account:
            raise ValueError("LP mint account not found")

        lp_owner = lp_account.get("owner")

        if lp_owner != TOKEN_2022_PROGRAM:
            raise ValueError("PumpSwap LP mint must be owned by Token-2022")

        lp_raw = decode_account_data(lp_account)
        lp_mint_data = decode_mint_authorities(lp_raw)

        raw_supply = lp_mint_data["supply"]
        raw_decimals = lp_mint_data["decimals"]

        supply_info = get_token_supply(pool["lp_mint"])

        if not isinstance(supply_info, dict):
            raise ValueError("LP mint supply unavailable")

        current_supply = int(supply_info["amount"])
        rpc_decimals = int(supply_info["decimals"])

        if raw_supply != current_supply:
            raise ValueError("LP mint supply mismatch between account data and RPC")

        if raw_decimals != rpc_decimals:
            raise ValueError("LP mint decimals mismatch between account data and RPC")

        mint_authority_matches_pool = (
            lp_mint_data["mint_authority_active"]
            and lp_mint_data["mint_authority"] == pool_address
        )

        if not lp_mint_data["mint_authority_active"]:
            mint_authority_classification = "REVOKED"
        elif mint_authority_matches_pool:
            # PumpSwap uses the verified Pool PDA to mint LP tokens on deposits.
            mint_authority_classification = "EXPECTED_PUMPSWAP_POOL_PDA"
        else:
            mint_authority_classification = "UNEXPECTED_ACTIVE_AUTHORITY"
            result["critical"].append(
                "PumpSwap LP mint has unexpected active mint authority: "
                + lp_mint_data["mint_authority"]
            )

        if lp_mint_data["freeze_authority_active"]:
            result["critical"].append(
                "PumpSwap LP mint has active freeze authority: "
                + lp_mint_data["freeze_authority"]
            )

        original_supply = int(pool["lp_supply"])

        if original_supply <= 0:
            raise ValueError("PumpSwap recorded LP supply is zero")

        if current_supply > original_supply:
            raise ValueError("Current LP supply exceeds recorded pool LP supply")

        if current_supply == 0:
            status = "ZERO_OUTSTANDING_SUPPLY"
            burn_status = "ZERO_SUPPLY_UNATTRIBUTED"
        else:
            status = "LP_TOKENS_OUTSTANDING"
            burn_status = "OUTSTANDING_SUPPLY"

        result.update({
            "available": True,
            "status": status,
            "burn_status": burn_status,
            "lp_mint": pool["lp_mint"],
            "lp_owner": lp_owner,
            "mint_authority": lp_mint_data["mint_authority"],
            "mint_authority_classification": mint_authority_classification,
            "mint_authority_matches_pool": mint_authority_matches_pool,
            "freeze_authority": lp_mint_data["freeze_authority"],
            "mint_authority_active": lp_mint_data["mint_authority_active"],
            "freeze_authority_active": lp_mint_data["freeze_authority_active"],
            "base_mint": pool["base_mint"],
            "quote_mint": pool["quote_mint"],
            "original_lp_supply": original_supply,
            "current_lp_supply": current_supply,
            "decimals": rpc_decimals,
            "pool_data": pool,
            "base_vault": base_vault,
            "quote_vault": quote_vault,
            "lock_verified": False,
        })

        lp_holder_analysis = {
            "available": False,
            "authority_analysis_available": False,
            "reason": "LP holder analysis not performed",
            "top1_authority_pct": None,
            "top20_authorities_pct": None,
            "unique_authorities_checked": 0,
            "authorities": [],
        }

        if current_supply > 0:

            try:

                lp_holder_data = get_rpc_holder_data(
                    pool["lp_mint"]
                )

                if isinstance(lp_holder_data, dict):

                    lp_holder_analysis.update({
                        "available": lp_holder_data.get(
                            "available",
                            False,
                        ),
                        "authority_analysis_available": (
                            lp_holder_data.get(
                                "authority_analysis_available",
                                False,
                            )
                        ),
                        "reason": (
                            lp_holder_data.get(
                                "authority_analysis_reason"
                            )
                            or lp_holder_data.get("reason")
                        ),
                        "top1_authority_pct": (
                            lp_holder_data.get(
                                "top1_authority_pct"
                            )
                        ),
                        "top20_authorities_pct": (
                            lp_holder_data.get(
                                "top20_authorities_pct"
                            )
                        ),
                        "unique_authorities_checked": (
                            lp_holder_data.get(
                                "unique_authorities_checked",
                                0,
                            )
                        ),
                        "authorities": (
                            lp_holder_data.get("authorities", [])
                        ),
                    })

            except Exception as exc:

                lp_holder_analysis["reason"] = str(exc)

            if not lp_holder_analysis["available"]:

                result["warnings"].append(
                    "LP holder analysis unavailable: "
                    + str(lp_holder_analysis["reason"])
                )

            elif not lp_holder_analysis[
                "authority_analysis_available"
            ]:

                result["warnings"].append(
                    "LP holder authority verification incomplete: "
                    + str(lp_holder_analysis["reason"])
                )

        result["lp_holder_analysis"] = lp_holder_analysis


        if current_supply == 0:

            result["warnings"].append(
                "LP mint has zero outstanding supply. "
                "This is consistent with LP tokens being burned; "
                "it is not proof of a locker-based liquidity lock."
            )

        else:

            result["warnings"].append(
                "LP tokens remain outstanding. "
                "Their custody and withdrawability have not "
                "been independently verified."
            )

    except Exception as exc:
        result["warnings"].append(str(exc))

    return result


# ============================================================
# RAYDIUM CLMM VERIFIER
# ============================================================
def decode_raydium_clmm_pool_mints(data):

    if not isinstance(data, bytes):
        raise ValueError(
            "Raydium pool account data must be bytes"
        )

    if len(data) < 8:
        raise ValueError(
            "Raydium pool account data is too short"
        )

    if data[:8] != RAYDIUM_CLMM_POOL_DISCRIMINATOR:
        raise ValueError(
            "Invalid Raydium CLMM PoolState discriminator"
        )

    mint_0_offset = RAYDIUM_CLMM_TOKEN_MINT_0_OFFSET
    mint_1_offset = RAYDIUM_CLMM_TOKEN_MINT_1_OFFSET

    mint_0_end = mint_0_offset + 32
    mint_1_end = mint_1_offset + 32

    if len(data) < max(mint_0_end, mint_1_end):
        raise ValueError(
            "Raydium CLMM PoolState account data is incomplete"
        )

    token_mint_0 = base58_encode(
        data[mint_0_offset:mint_0_end]
    )

    token_mint_1 = base58_encode(
        data[mint_1_offset:mint_1_end]
    )

    return {
        "available": True,
        "protocol": "RAYDIUM_CLMM",
        "token_mint_0": token_mint_0,
        "token_mint_1": token_mint_1,
    }


def decode_raydium_locked_clmm_position(data):

    discriminator = bytes([
        52, 23, 5, 7, 170, 90, 108, 213
    ])

    expected_size = 241

    if not isinstance(data, bytes):
        raise ValueError(
            "Locked CLMM position data must be bytes"
        )

    if len(data) < expected_size:
        raise ValueError(
            "Locked CLMM position account data is incomplete"
        )

    if data[:8] != discriminator:
        raise ValueError(
            "Invalid LockedClmmPositionState discriminator"
        )

    return {
        "available": True,
        "protocol": "RAYDIUM_BURN_AND_EARN_CLMM",
        "bump": data[8],
        "position_owner": base58_encode(data[9:41]),
        "pool_id": base58_encode(data[41:73]),
        "position_id": base58_encode(data[73:105]),
        "locked_nft_account": base58_encode(data[105:137]),
        "fee_nft_mint": base58_encode(data[137:169]),
        "recent_epoch": int.from_bytes(
            data[169:177],
            byteorder="little",
        ),
    }

def verify_raydium_clmm_pool(
    token_mint,
    pool_address,
):

    result = {
        "protocol": "RAYDIUM_CLMM",
        "pool": pool_address,
        "available": False,
        "owner_verified": False,
        "pool_verified": False,
        "pair_verified": False,
        "token_mint_0": None,
        "token_mint_1": None,
        "lock_verified": False,
        "status": "UNVERIFIED",
        "warnings": [],
    }

    try:

        if (
            not isinstance(token_mint, str)
            or not token_mint.strip()
        ):
            raise ValueError("Invalid token mint")

        account = get_account_info(pool_address)

        if not account:
            raise ValueError(
                "Raydium CLMM pool not found"
            )

        owner = account.get("owner")

        if owner != RAYDIUM_CLMM_PROGRAM:
            raise ValueError(
                "Pool owner does not match official Raydium CLMM program"
            )

        result["owner_verified"] = True
        result["program_owner"] = owner

        raw = decode_account_data(account)

        if not raw:
            raise ValueError(
                "Raydium CLMM pool account data unavailable"
            )

        result["available"] = True
        result["account_size"] = len(raw)

        decoded_pair = decode_raydium_clmm_pool_mints(
            raw
        )

        token_mint_0 = decoded_pair["token_mint_0"]
        token_mint_1 = decoded_pair["token_mint_1"]

        result.update({
            "pool_verified": True,
            "token_mint_0": token_mint_0,
            "token_mint_1": token_mint_1,
        })

        normalized_mint = token_mint.strip()

        if normalized_mint not in (
            token_mint_0,
            token_mint_1,
        ):

            result["status"] = (
                "POOL_OWNER_VERIFIED_TOKEN_PAIR_MISMATCH"
            )

            result["warnings"].append(
                "The requested token mint does not match "
                "either mint stored in the Raydium CLMM pool."
            )

            return result

        result["pair_verified"] = True

        result["status"] = (
            "POOL_AND_PAIR_VERIFIED_LOCK_UNVERIFIED"
        )

        result["warnings"].append(
            "Raydium CLMM pool owner and token pair verified, "
            "but position NFT, PersonalPositionState and "
            "Burn & Earn custody have not been decoded. "
            "Lock remains UNVERIFIED."
        )

    except Exception as exc:

        result["warnings"].append(str(exc))

        if (
            result["owner_verified"]
            and not result["pool_verified"]
        ):
            result["status"] = (
                "POOL_OWNER_VERIFIED_PAIR_UNVERIFIED"
            )

    return result

# ============================================================
# METEORA POSITION V2 DECODER
# ============================================================

def decode_meteora_position_v2(data, position_address):

    if not isinstance(data, bytes):
        raise ValueError("Position account data must be bytes")

    if len(data) < 8:
        raise ValueError(
            f"Position account is too short to read discriminator: "
            f"{len(data)} bytes"
        )

    discriminator = data[:8]

    if discriminator == METEORA_POSITION_LEGACY_DISCRIMINATOR:

        raise ValueError(
            "Legacy Position detected. "
            "This account uses the legacy layout and is not decoded."
        )

    if discriminator == METEORA_LIMIT_ORDER_DISCRIMINATOR:

        raise ValueError(
            "LimitOrder account is not a PositionV2 account"
        )

    if discriminator != METEORA_POSITION_V2_DISCRIMINATOR:

        raise ValueError(
            f"Unknown account discriminator: "
            f"{list(discriminator)}"
        )

    if len(data) < METEORA_POSITION_V2_MIN_SIZE:

        raise ValueError(
            f"PositionV2 account too short: "
            f"{len(data)} bytes; "
            f"minimum expected: {METEORA_POSITION_V2_MIN_SIZE}"
        )

    lb_pair = _encode_base58(
        data[
            METEORA_POSITION_LB_PAIR_OFFSET:
            METEORA_POSITION_LB_PAIR_OFFSET + 32
        ]
    )

    position_owner = _encode_base58(
        data[
            METEORA_POSITION_OWNER_OFFSET:
            METEORA_POSITION_OWNER_OFFSET + 32
        ]
    )

    shares = []

    offset = METEORA_POSITION_SHARES_OFFSET

    for index in range(METEORA_POSITION_INLINE_BINS):

        start = offset + index * METEORA_POSITION_SHARE_SIZE
        end = start + METEORA_POSITION_SHARE_SIZE

        if end > len(data):
            raise ValueError("Incomplete PositionV2 liquidity shares")

        amount = int.from_bytes(
            data[start:end],
            "little",
        )

        shares.append(amount)

    total_inline_shares = sum(shares)

    lower_bin_id = int.from_bytes(
        data[
            METEORA_POSITION_LOWER_BIN_OFFSET:
            METEORA_POSITION_LOWER_BIN_OFFSET + 4
        ],
        "little",
        signed=True,
    )

    upper_bin_id = int.from_bytes(
        data[
            METEORA_POSITION_UPPER_BIN_OFFSET:
            METEORA_POSITION_UPPER_BIN_OFFSET + 4
        ],
        "little",
        signed=True,
    )

    if lower_bin_id > upper_bin_id:
        raise ValueError("Invalid PositionV2 bin range")

    operator_bytes = data[
        METEORA_POSITION_OPERATOR_OFFSET:
        METEORA_POSITION_OPERATOR_OFFSET + 32
    ]

    operator = (
        None
        if operator_bytes == bytes(32)
        else _encode_base58(operator_bytes)
    )

    lock_release_point = int.from_bytes(
        data[
            METEORA_POSITION_LOCK_OFFSET:
            METEORA_POSITION_LOCK_OFFSET + 8
        ],
        "little",
    )

    bootstrap_locking_byte = data[
        METEORA_POSITION_SUBJECTED_LOCK_OFFSET
    ]

    fee_owner_bytes = data[
        METEORA_POSITION_FEE_OWNER_OFFSET:
        METEORA_POSITION_FEE_OWNER_OFFSET + 32
    ]

    fee_owner = (
        None
        if fee_owner_bytes == bytes(32)
        else _encode_base58(fee_owner_bytes)
    )

    return {
        "position": position_address,
        "account_type": "PositionV2",
        "account_size": len(data),
        "lb_pair": lb_pair,
        "position_owner": position_owner,
        "operator": operator,
        "lower_bin_id": lower_bin_id,
        "upper_bin_id": upper_bin_id,
        "inline_bin_count": len(shares),
        "inline_nonzero_bin_count": sum(
            1 for amount in shares if amount > 0
        ),
        "total_inline_shares": str(total_inline_shares),
        "has_inline_liquidity": total_inline_shares > 0,
        "lock_release_point": lock_release_point,
        "lock_parameter_present": lock_release_point > 0,
        "bootstrap_locking_byte_raw": bootstrap_locking_byte,
        "bootstrap_locking_semantics_verified": False,

        "fee_owner": fee_owner,
        "dynamic_extension_possible": (
            len(data) > METEORA_POSITION_V2_MIN_SIZE
        ),
        "dynamic_extension_decoded": False,
        "lock_verified": False,
    }


# ============================================================
# METEORA DLMM POSITION SCANNER
# ============================================================

def scan_meteora_dlmm_positions(pool_address):

    result = {
        "available": False,
        "scan_complete": False,
        "pool": pool_address,
        "program": METEORA_DLMM_PROGRAM,
        "positions_found": 0,
        "positions_decoded": 0,
        "positions_with_inline_liquidity": 0,
        "positions_without_inline_liquidity": 0,
        "positions_with_lock_parameter": 0,
        "legacy_positions_detected": 0,
        "limit_orders_detected": 0,
        "unrecognized_accounts": 0,
        "malformed_position_v2_accounts": 0,
        "positions": [],
        "legacy_position_accounts_covered": False,
        "scan_truncated": False,
        "lock_verified": False,
        "warnings": [],
    }

    scan_issues = False

    filters = [
        {
            "memcmp": {
                "offset": METEORA_POSITION_LB_PAIR_OFFSET,
                "bytes": pool_address,
            }
        }
    ]

    accounts = get_program_accounts(
        METEORA_DLMM_PROGRAM,
        filters,
    )

    if not isinstance(accounts, list):
        return result

    result["available"] = True
    result["positions_found"] = len(accounts)

    result["warnings"].append(
        "lock_release_point may represent a slot or timestamp "
        "depending on the pool configuration. Its unit, "
        "enforcement and custody semantics have not been "
        "independently verified."
    )

    if len(accounts) > MAX_METEORA_POSITIONS_TO_PROCESS:

        result["scan_truncated"] = True
        scan_issues = True

        result["warnings"].append(
            f"Position scan exceeded processing limit "
            f"of {MAX_METEORA_POSITIONS_TO_PROCESS}. "
            "Only the first accounts will be processed."
        )

        accounts = accounts[:MAX_METEORA_POSITIONS_TO_PROCESS]

    for item in accounts:

        if not isinstance(item, dict):

            result["warnings"].append(
                "Malformed account entry returned by RPC"
            )

            scan_issues = True
            continue

        position_address = item.get("pubkey")
        account = item.get("account")

        if not position_address or not isinstance(account, dict):

            result["warnings"].append(
                "Malformed position account returned by RPC"
            )

            scan_issues = True
            continue

        if account.get("owner") != METEORA_DLMM_PROGRAM:

            result["warnings"].append(
                f"Position account owner mismatch: {position_address}"
            )

            scan_issues = True
            continue

        try:

            raw = decode_account_data(account)

            if len(raw) < 8:

                result["malformed_position_v2_accounts"] += 1

                result["warnings"].append(
                    f"Account too short to identify discriminator: "
                    f"{position_address}"
                )

                scan_issues = True
                continue

            discriminator = raw[:8]

            if discriminator == METEORA_POSITION_LEGACY_DISCRIMINATOR:

                result["legacy_positions_detected"] += 1
                scan_issues = True

                result["warnings"].append(
                    f"Legacy Position detected: {position_address}. "
                    "Legacy layout is not decoded."
                )

                continue

            if discriminator == METEORA_LIMIT_ORDER_DISCRIMINATOR:

                result["limit_orders_detected"] += 1
                continue

            if discriminator != METEORA_POSITION_V2_DISCRIMINATOR:

                result["unrecognized_accounts"] += 1
                scan_issues = True

                result["warnings"].append(
                    f"Unknown account discriminator: "
                    f"{position_address}; "
                    f"{list(discriminator)}"
                )

                continue

            if len(raw) < METEORA_POSITION_V2_MIN_SIZE:

                result["malformed_position_v2_accounts"] += 1
                scan_issues = True

                result["warnings"].append(
                    f"PositionV2 account too short: "
                    f"{position_address}; "
                    f"{len(raw)} bytes"
                )

                continue

            position = decode_meteora_position_v2(
                raw,
                position_address,
            )

            if position["lb_pair"] != pool_address:

                result["warnings"].append(
                    f"Position pool mismatch: {position_address}"
                )

                scan_issues = True
                continue

            result["positions_decoded"] += 1

            if position["has_inline_liquidity"]:

                result["positions_with_inline_liquidity"] += 1

            else:

                result["positions_without_inline_liquidity"] += 1

            if position["lock_parameter_present"]:

                result["positions_with_lock_parameter"] += 1

            result["positions"].append(position)

        except (ValueError, TypeError, IndexError) as exc:

            result["warnings"].append(
                f"Position decode failed for {position_address}: {exc}"
            )

            scan_issues = True

    if result["legacy_positions_detected"]:

        result["warnings"].append(
            "Legacy Position accounts were detected but not decoded. "
            "The scan cannot be considered complete."
        )

    if result["limit_orders_detected"]:

        result["warnings"].append(
            f"{result['limit_orders_detected']} recognized LimitOrder "
            "accounts were excluded from liquidity position decoding."
        )

    if result["unrecognized_accounts"]:

        result["warnings"].append(
            "Unrecognized account discriminators were detected. "
            "The scan cannot be considered complete."
        )

    if result["malformed_position_v2_accounts"]:

        result["warnings"].append(
            "Malformed or incomplete PositionV2 accounts were detected."
        )

    if result["scan_truncated"]:

        result["warnings"].append(
            "Position scan was truncated because the processing limit "
            "was exceeded."
        )

    result["warnings"].append(
        "Only the 70 inline liquidity shares were decoded. "
        "Dynamic position extensions may contain additional bins."
    )

    result["warnings"].append(
        "lock_release_point may represent a slot or timestamp "
        "depending on the pool configuration. Its unit, "
        "enforcement and custody semantics have not been "
        "independently verified."
    )

    result["warnings"].append(
        "Position ownership does not by itself establish "
        "a protocol-enforced liquidity lock."
    )

    result["warnings"].append(
        "A zero inline liquidity share total does not prove "
        "that the position has no liquidity because dynamic "
        "extensions are not decoded."
    )

    result["lock_verified"] = False
    result["scan_complete"] = not scan_issues

    return result


# ============================================================
# METEORA VERIFIER
# ============================================================

def decode_meteora_pool_mints(data, protocol):
    if not isinstance(data, bytes):
        raise ValueError("Pool account data must be bytes")

    layouts = {
        "METEORA_DLMM": {
            "discriminator": METEORA_DLMM_LB_PAIR_DISCRIMINATOR,
            "token_a_offset": METEORA_DLMM_TOKEN_X_MINT_OFFSET,
            "token_b_offset": METEORA_DLMM_TOKEN_Y_MINT_OFFSET,
        },
        "METEORA_DAMM_V2": {
            "discriminator": METEORA_DAMM_V2_POOL_DISCRIMINATOR,
            "token_a_offset": METEORA_DAMM_V2_TOKEN_A_MINT_OFFSET,
            "token_b_offset": METEORA_DAMM_V2_TOKEN_B_MINT_OFFSET,
        },
    }

    layout = layouts.get(protocol)

    if layout is None:
        raise ValueError(
            f"Unsupported Meteora protocol: {protocol}"
        )

    discriminator = layout["discriminator"]

    if len(data) < 8:
        raise ValueError("Pool account data is too short")

    if data[:8] != discriminator:
        raise ValueError("Invalid Meteora pool discriminator")

    token_a_offset = layout["token_a_offset"]
    token_b_offset = layout["token_b_offset"]

    token_a_end = token_a_offset + 32
    token_b_end = token_b_offset + 32

    if len(data) < max(token_a_end, token_b_end):
        raise ValueError("Pool account data is incomplete")

        import base64

    def encode_base58(raw_bytes):
        alphabet = (
            "123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
            "abcdefghijkmnopqrstuvwxyz"
        )

        number = int.from_bytes(raw_bytes, "big")
        encoded = ""

        while number > 0:
            number, remainder = divmod(number, 58)
            encoded = alphabet[remainder] + encoded

        leading_zeros = len(raw_bytes) - len(
            raw_bytes.lstrip(b"\x00")
        )

        return ("1" * leading_zeros) + encoded

    token_a_mint = encode_base58(
        data[token_a_offset:token_a_end]
    )

    token_b_mint = encode_base58(
        data[token_b_offset:token_b_end]
    )

    return {
        "available": True,
        "protocol": protocol,
        "token_a_mint": token_a_mint,
        "token_b_mint": token_b_mint,
    }



def verify_meteora_pool(
    token_mint,
    pool_address,
    protocol,
):

    program_ids = {
        "METEORA_DLMM": METEORA_DLMM_PROGRAM,
        "METEORA_DAMM_V2": METEORA_DAMM_V2_PROGRAM,
    }

    expected_owner = program_ids.get(protocol)

    result = {
        "protocol": protocol,
        "pool": pool_address,
        "available": False,
        "pool_verified": False,
        "pair_verified": False,
        "token_a_mint": None,
        "token_b_mint": None,
        "lock_verified": False,
        "status": "UNVERIFIED",
        "warnings": [],
    }

    if not expected_owner:

        result["warnings"].append(
            "Unsupported Meteora protocol"
        )
        return result

    try:

        if (
            not isinstance(token_mint, str)
            or not token_mint.strip()
        ):
            raise ValueError("Invalid token mint")

        account = get_account_info(pool_address)

        if not account:
            raise ValueError(
                "Meteora pool account not found"
            )

        owner = account.get("owner")

        if owner != expected_owner:
            raise ValueError(
                "Pool owner does not match expected Meteora program"
            )

        raw = decode_account_data(account)

        if not raw:
            raise ValueError(
                "Meteora pool account data unavailable"
            )

        result.update({
            "available": True,
            "pool_verified": True,
            "program_owner": owner,
            "account_size": len(raw),
            "lock_verified": False,
        })

        # Independent token pair verification

        decoded_pair = decode_meteora_pool_mints(
            raw,
            protocol,
        )

        token_a_mint = decoded_pair["token_a_mint"]
        token_b_mint = decoded_pair["token_b_mint"]

        result.update({
            "token_a_mint": token_a_mint,
            "token_b_mint": token_b_mint,
        })

        normalized_mint = token_mint.strip()

        if normalized_mint not in (
            token_a_mint,
            token_b_mint,
        ):

            result["status"] = (
                "POOL_OWNER_VERIFIED_TOKEN_PAIR_MISMATCH"
            )

            result["warnings"].append(
                "The requested token mint does not match "
                "either mint stored in the Meteora pool."
            )

            return result

        result["pair_verified"] = True

        if protocol == "METEORA_DLMM":

            position_scan = scan_meteora_dlmm_positions(
                pool_address
            )

            result["position_scan"] = position_scan

            if not position_scan.get("available"):

                result["status"] = (
                    "POOL_OWNER_AND_PAIR_VERIFIED_POSITION_SCAN_UNAVAILABLE"
                )

            elif not position_scan.get("scan_complete"):

                result["status"] = (
                    "POOL_AND_PAIR_VERIFIED_POSITION_SCAN_INCOMPLETE"
                )

            elif position_scan.get("positions_decoded", 0) > 0:

                result["status"] = (
                    "POOL_AND_PAIR_VERIFIED_POSITIONS_DECODED_LOCK_UNVERIFIED"
                )

            else:

                result["status"] = (
                    "POOL_AND_PAIR_VERIFIED_NO_POSITIONS_RETURNED"
                )

            for warning in position_scan.get("warnings", []):

                result["warnings"].append(warning)

        else:

            result["status"] = (
                "POOL_AND_PAIR_VERIFIED_LOCK_UNVERIFIED"
            )

            result["warnings"].append(
                "Meteora DAMM v2 pool owner and token pair verified, "
                "but position accounts, liquidity shares and "
                "lock/vesting state have not been decoded."
            )

        result["warnings"].append(
            "Meteora pool verification does not establish "
            "that liquidity is locked or permanently inaccessible."
        )

    except Exception as exc:

        if result["pool_verified"]:
            result["status"] = (
                "POOL_OWNER_VERIFIED_PAIR_UNVERIFIED"
            )

        result["warnings"].append(str(exc))

    return result

# ============================================================
# LP MARKET VERIFICATION DISPATCHER
# ============================================================

def verify_liquidity_markets(
    token_mint,
    markets,
):

    results = []
    warnings = []
    critical = []

    if not isinstance(markets, list):

        return {
            "available": False,
            "markets": [],
            "warnings": [
                "Market information unavailable for LP verification"
            ],
            "critical": [],
        }

    for index, market in enumerate(markets):

        if not isinstance(market, dict):
            continue

        pool_address = market.get("pubkey")

        if not pool_address:
            continue

        market_type = str(
            market.get("marketType", "")
        ).lower()

        lp = market.get("lp") or {}

        if not isinstance(lp, dict):
            lp = {}

        lp_mint = (
            market.get("lpMint")
            or lp.get("lpMint")
        )

        if lp_mint == SYSTEM_PROGRAM:
            lp_mint = None

        try:

            base_usd = float(lp.get("baseUSD") or 0)
            quote_usd = float(lp.get("quoteUSD") or 0)

            if (
                not math.isfinite(base_usd)
                or not math.isfinite(quote_usd)
                or base_usd < 0
                or quote_usd < 0
            ):
                raise ValueError("Invalid market liquidity")

            market_liquidity = max(base_usd, quote_usd)

        except (TypeError, ValueError):

            market_liquidity = 0


        if market_liquidity < MIN_MEANINGFUL_POOL_USD:

            low_liquidity_item = {
                "market_index": index,
                "market_type": market_type,
                "pool": pool_address,
                "available": False,
                "status": "IGNORED_LOW_LIQUIDITY",
                "market_liquidity_usd": market_liquidity,
                "warnings": [],
                "critical": [],
            }

            if market_type in (
                "raydium_clmm",
                "raydiumclmm",
            ):

                structural_verification = (
                    verify_raydium_clmm_pool(
                        token_mint,
                        pool_address,
                    )
                )

                low_liquidity_item[
                    "structural_verification"
                ] = structural_verification

                for warning in structural_verification.get(
                    "warnings", []
                ):

                    warnings.append(
                        f"{market_type} {pool_address}: {warning}"
                    )

                for finding in structural_verification.get(
                    "critical", []
                ):

                    critical.append(
                        f"{market_type} {pool_address}: {finding}"
                    )

            else:

                warning = (
                    "Low-liquidity market was not independently "
                    "verified structurally"
                )

                low_liquidity_item["warnings"].append(warning)
                warnings.append(
                    f"{market_type} {pool_address}: {warning}"
                )

            results.append(low_liquidity_item)

            continue

        if market_type in (
            "pump_fun_amm",
            "pumpswap",
            "pump_swap",
        ):

            if not lp_mint:

                item = {
                    "protocol": "PUMPSWAP",
                    "pool": pool_address,
                    "available": False,
                    "status": "UNVERIFIED",
                    "warnings": [
                        "PumpSwap LP mint unavailable"
                    ],
                }

            else:

                item = verify_pumpswap_pool(
                    token_mint,
                    pool_address,
                    lp_mint,
                )

        elif market_type in (
            "raydium_clmm",
            "raydiumclmm",
        ):

            item = verify_raydium_clmm_pool(
                token_mint,
                pool_address,
            )

        elif market_type in (
            "meteora_dlmm",
            "meteoradlmm",
        ):

            item = verify_meteora_pool(
                token_mint,
                pool_address,
                "METEORA_DLMM",
            )

        elif market_type in (
            "meteora_damm_v2",
            "meteoradammv2",
        ):

            item = verify_meteora_pool(
                token_mint,
                pool_address,
                "METEORA_DAMM_V2",
            )

        else:

            item = {
                "protocol": market_type or "UNKNOWN",
                "pool": pool_address,
                "available": False,
                "status": "UNVERIFIED",
                "warnings": [
                    "No independent verifier implemented for this protocol"
                ],
            }

        item["market_index"] = index
        item["market_type"] = market_type

        item["market_liquidity_usd"] = round(
            market_liquidity,
            2,
        )

        item["reported_lp_mint"] = lp_mint

        results.append(item)

        for finding in item.get("critical", []):

            critical.append(
                f"{market_type} {pool_address}: {finding}"
            )

        for warning in item.get("warnings", []):

            warnings.append(
                f"{market_type} {pool_address}: {warning}"
            )

    return {
        "available": bool(results),
        "markets": results,
        "warnings": warnings,
        "critical": critical,
        "meaningful_markets_checked": sum(
            item.get("status") != "IGNORED_LOW_LIQUIDITY"
            for item in results
        ),
    }


# ============================================================
# RPC HOLDER DATA
# ============================================================

def base58_encode(data):

    alphabet = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"

    if not isinstance(data, bytes):
        raise TypeError("Expected bytes")

    if not data:
        return ""

    leading_zeros = len(data) - len(data.lstrip(b"\x00"))

    number = int.from_bytes(data, byteorder="big")

    encoded = ""

    while number > 0:

        number, remainder = divmod(number, 58)

        encoded = alphabet[remainder] + encoded

    return ("1" * leading_zeros) + encoded


def get_transaction_signatures(address, limit=20, before=None):

    if not isinstance(address, str) or not address.strip():

        return {
            "available": False,
            "address": address,
            "signatures": [],
            "signatures_received": 0,
            "malformed_records": 0,
            "has_more": False,
            "next_before": None,
            "error": "Invalid account address",
        }

    address = address.strip()

    if (
        not isinstance(limit, int)
        or isinstance(limit, bool)
        or limit < 1
        or limit > 1000
    ):

        return {
            "available": False,
            "address": address,
            "signatures": [],
            "signatures_received": 0,
            "malformed_records": 0,
            "has_more": False,
            "next_before": None,
            "error": "Invalid signature limit (must be 1-1000)",
        }

    if before is not None and (
        not isinstance(before, str) or not before.strip()
    ):

        return {
            "available": False,
            "address": address,
            "signatures": [],
            "signatures_received": 0,
            "malformed_records": 0,
            "has_more": False,
            "next_before": None,
            "error": "Invalid pagination cursor",
        }

    options = {
        "limit": limit,
        "commitment": "confirmed",
    }

    if before is not None:
        options["before"] = before.strip()

    result = rpc_call(
        "getSignaturesForAddress",
        [
            address,
            options,
        ],
    )

    if not isinstance(result, list):

        return {
            "available": False,
            "address": address,
            "signatures": [],
            "signatures_received": 0,
            "malformed_records": 0,
            "has_more": False,
            "next_before": None,
            "error": (
                _last_rpc_errors.get("getSignaturesForAddress")
                or "Invalid signatures response"
            ),
        }

    signatures = []
    malformed_records = 0

    for item in result:

        if not isinstance(item, dict):
            malformed_records += 1
            continue

        signature = item.get("signature")

        if not isinstance(signature, str) or not signature.strip():
            malformed_records += 1
            continue

        signature = signature.strip()

        block_time = item.get("blockTime")
        slot = item.get("slot")

        if block_time is not None and (
            not isinstance(block_time, int)
            or isinstance(block_time, bool)
        ):
            malformed_records += 1
            continue

        if slot is not None and (
            not isinstance(slot, int)
            or isinstance(slot, bool)
            or slot < 0
        ):
            malformed_records += 1
            continue

        signatures.append({
            "signature": signature,
            "block_time": block_time,
            "slot": slot,
            "err": item.get("err"),
        })

    has_more = len(result) == limit

    next_before = None

    if has_more and result:

        last_item = result[-1]

        if isinstance(last_item, dict):

            last_signature = last_item.get("signature")

            if (
                isinstance(last_signature, str)
                and last_signature.strip()
            ):
                next_before = last_signature.strip()

    return {
        "available": True,
        "address": address,
        "signatures": signatures,
        "signatures_received": len(signatures),
        "malformed_records": malformed_records,
        "has_more": has_more,
        "next_before": next_before,
        "error": None,
    }

def get_transaction_signature_history(
    address,
    max_signatures=100,
    page_size=50,
    max_pages=2,
):

    if (
        not isinstance(max_signatures, int)
        or isinstance(max_signatures, bool)
        or max_signatures < 1
        or max_signatures > 1000
    ):
        return {
            "available": False,
            "address": address,
            "signatures": [],
            "signatures_received": 0,
            "pages_fetched": 0,
            "complete": False,
            "has_more": False,
            "next_before": None,
            "error": "Invalid maximum signatures",
        }

    if (
        not isinstance(page_size, int)
        or isinstance(page_size, bool)
        or page_size < 1
        or page_size > 1000
    ):
        return {
            "available": False,
            "address": address,
            "signatures": [],
            "signatures_received": 0,
            "pages_fetched": 0,
            "complete": False,
            "has_more": False,
            "next_before": None,
            "error": "Invalid page size",
        }

    if (
        not isinstance(max_pages, int)
        or isinstance(max_pages, bool)
        or max_pages < 1
        or max_pages > 10
    ):
        return {
            "available": False,
            "address": address,
            "signatures": [],
            "signatures_received": 0,
            "pages_fetched": 0,
            "complete": False,
            "has_more": False,
            "next_before": None,
            "error": "Invalid maximum pages",
        }

    signatures = []
    seen_signatures = set()
    seen_cursors = set()

    cursor = None
    pages_fetched = 0
    malformed_records = 0
    complete = False
    error = None

    for _ in range(max_pages):

        remaining = max_signatures - len(signatures)

        if remaining <= 0:
            break

        current_limit = min(page_size, remaining)

        page = get_transaction_signatures(
            address,
            limit=current_limit,
            before=cursor,
        )

        if not isinstance(page, dict) or page.get("available") is not True:
            error = (
                page.get("error")
                if isinstance(page, dict)
                else None
            ) or "Signature page unavailable"
            break

        pages_fetched += 1

        page_malformed_records = page.get(
            "malformed_records",
            0,
        )

        if (
            not isinstance(page_malformed_records, int)
            or isinstance(page_malformed_records, bool)
            or page_malformed_records < 0
        ):
            page_malformed_records = 0

        malformed_records_detected = 0
        page_signatures = page.get("signatures")

        if not isinstance(page_signatures, list):
            error = "Invalid signature records response"
            malformed_records += page_malformed_records
            break

        for item in page_signatures:

            if not isinstance(item, dict):
                malformed_records_detected += 1
                continue

            signature = item.get("signature")

            if not isinstance(signature, str) or not signature:
                malformed_records_detected += 1
                continue

            if signature in seen_signatures:
                continue

            seen_signatures.add(signature)
            signatures.append(item)

            if len(signatures) >= max_signatures:
                break

        malformed_records += max(
            page_malformed_records,
            malformed_records_detected,
        )

        page_has_more = page.get("has_more")

        if not isinstance(page_has_more, bool):
            error = "Invalid pagination continuation status"
            break

        if not page_has_more:
            complete = True
            cursor = None
            break

        next_cursor = page.get("next_before")

        if not isinstance(next_cursor, str) or not next_cursor:
            error = "Pagination cursor unavailable"
            break

        if next_cursor in seen_cursors or next_cursor == cursor:
            error = "Repeated pagination cursor detected"
            break

        seen_cursors.add(next_cursor)
        cursor = next_cursor

        if len(signatures) >= max_signatures:
            break

    has_more = pages_fetched > 0 and not complete

    return {
        "available": pages_fetched > 0,
        "address": address,
        "signatures": signatures,
        "signatures_received": len(signatures),
        "pages_fetched": pages_fetched,
        "malformed_records": malformed_records,
        "complete": complete,
        "has_more": has_more,
        "next_before": cursor,
        "error": error,
    }


def get_transaction_details(signature):

    if not isinstance(signature, str) or not signature:

        return {
            "available": False,
            "signature": signature,
            "transaction": None,
            "error": "Invalid transaction signature",
        }

    result = rpc_call(
        "getTransaction",
        [
            signature,
            {
                "encoding": "jsonParsed",
                "commitment": "confirmed",
                "maxSupportedTransactionVersion": 1,
            },
        ],
    )

    if not isinstance(result, dict):

        return {
            "available": False,
            "signature": signature,
            "transaction": None,
            "error": (
                _last_rpc_errors.get("getTransaction")
                or "Transaction unavailable or not found"
            ),
        }

    transaction = result.get("transaction")
    meta = result.get("meta")

    if not isinstance(transaction, dict):

        return {
            "available": False,
            "signature": signature,
            "transaction": None,
            "error": "Invalid transaction structure",
        }

    if not isinstance(meta, dict):

        return {
            "available": False,
            "signature": signature,
            "transaction": None,
            "error": "Transaction metadata unavailable",
        }

    if meta.get("err") is not None:

        return {
            "available": False,
            "signature": signature,
            "transaction": None,
            "slot": result.get("slot"),
            "block_time": result.get("blockTime"),
            "failed": True,
            "transaction_error": meta.get("err"),
            "error": "Transaction execution failed",
        }

    return {
        "available": True,
        "signature": signature,
        "slot": result.get("slot"),
        "block_time": result.get("blockTime"),
        "transaction": transaction,
        "meta": meta,
        "failed": False,
        "error": None,
    }


def analyze_wallet_native_balance_changes(
    wallet,
    transaction_data,
):
    """Extract native SOL balance movement without classifying trades."""

    def unavailable(error):
        return {
            "available": False,
            "wallet": wallet,
            "account_index": None,
            "pre_balance_lamports": None,
            "post_balance_lamports": None,
            "native_balance_delta_lamports": None,
            "fee_lamports": None,
            "fee_payer": None,
            "delta_excluding_network_fee_lamports": None,
            "complete": False,
            "error": error,
        }

    if not isinstance(wallet, str) or not wallet.strip():
        return unavailable("Invalid wallet address")

    wallet = wallet.strip()

    if not isinstance(transaction_data, dict):
        return unavailable("Invalid transaction details")

    if transaction_data.get("available") is not True:
        return unavailable("Transaction details unavailable")

    transaction = transaction_data.get("transaction")
    meta = transaction_data.get("meta")

    if not isinstance(transaction, dict) or not isinstance(meta, dict):
        return unavailable("Transaction or metadata unavailable")

    if meta.get("err") is not None:
        return unavailable("Transaction execution failed")

    message = transaction.get("message")

    if not isinstance(message, dict):
        return unavailable("Transaction message unavailable")

    account_keys = message.get("accountKeys")
    pre_balances = meta.get("preBalances")
    post_balances = meta.get("postBalances")
    fee = meta.get("fee")

    if not isinstance(account_keys, list) or not account_keys:
        return unavailable("Transaction account keys unavailable")

    if not isinstance(pre_balances, list):
        return unavailable("Pre-SOL balances unavailable")

    if not isinstance(post_balances, list):
        return unavailable("Post-SOL balances unavailable")

    if len(account_keys) != len(pre_balances):
        return unavailable("Pre-SOL balance count does not match account keys")

    if len(account_keys) != len(post_balances):
        return unavailable("Post-SOL balance count does not match account keys")

    if (
        not isinstance(fee, int)
        or isinstance(fee, bool)
        or fee < 0
    ):
        return unavailable("Invalid transaction fee")

    normalized_keys = []

    for key in account_keys:
        if isinstance(key, str) and key:
            normalized_keys.append(key)
            continue

        if isinstance(key, dict):
            pubkey = key.get("pubkey")
            if isinstance(pubkey, str) and pubkey:
                normalized_keys.append(pubkey)
                continue

        return unavailable("Malformed transaction account key")

    wallet_indices = [
        index
        for index, key in enumerate(normalized_keys)
        if key == wallet
    ]

    if not wallet_indices:
        return unavailable("Wallet not present in transaction account keys")

    if len(wallet_indices) != 1:
        return unavailable("Wallet appears more than once in account keys")

    account_index = wallet_indices[0]

    pre_balance = pre_balances[account_index]
    post_balance = post_balances[account_index]

    for value in (pre_balance, post_balance):
        if (
            not isinstance(value, int)
            or isinstance(value, bool)
            or value < 0
        ):
            return unavailable("Malformed native SOL balance")

    fee_payer = account_index == 0
    native_delta = post_balance - pre_balance

    adjusted_delta = (
        native_delta + fee
        if fee_payer
        else native_delta
    )

    return {
        "available": True,
        "wallet": wallet,
        "account_index": account_index,
        "pre_balance_lamports": pre_balance,
        "post_balance_lamports": post_balance,
        "native_balance_delta_lamports": native_delta,
        "fee_lamports": fee,
        "fee_payer": fee_payer,
        "delta_excluding_network_fee_lamports": adjusted_delta,
        "complete": True,
        "error": None,
    }


def analyze_wallet_transaction_balance_changes(
    wallet,
    transaction_data,
):
    """Aggregate confirmed token balance deltas for one wallet."""

    def unavailable(error):
        return {
            "available": False,
            "wallet": wallet,
            "token_deltas": [],
            "token_mints_analyzed": 0,
            "malformed_balance_records": 0,
            "complete": False,
            "error": error,
        }

    if not isinstance(wallet, str) or not wallet.strip():
        return unavailable("Invalid wallet address")

    if not isinstance(transaction_data, dict):
        return unavailable("Invalid transaction details")

    if transaction_data.get("available") is not True:
        return unavailable("Transaction details unavailable")

    transaction = transaction_data.get("transaction")
    meta = transaction_data.get("meta")

    if not isinstance(transaction, dict) or not isinstance(meta, dict):
        return unavailable("Transaction or metadata unavailable")

    if meta.get("err") is not None:
        return unavailable("Transaction execution failed")

    message = transaction.get("message")

    if not isinstance(message, dict):
        return unavailable("Transaction message unavailable")

    account_keys = message.get("accountKeys")
    pre_balances = meta.get("preTokenBalances")
    post_balances = meta.get("postTokenBalances")

    if not isinstance(account_keys, list):
        return unavailable("Account keys unavailable")

    if not isinstance(pre_balances, list):
        return unavailable("Pre-token balances unavailable")

    if not isinstance(post_balances, list):
        return unavailable("Post-token balances unavailable")

    if not account_keys:
        return unavailable("Transaction account keys are empty")

    totals = {
        "pre": {},
        "post": {},
    }

    account_counts = {}
    seen_account_indices = {
        "pre": set(),
        "post": set(),
    }
    malformed_records = 0
    inconsistent_decimals = set()

    for side, records in (
        ("pre", pre_balances),
        ("post", post_balances),
    ):
        for record in records:

            if not isinstance(record, dict):
                malformed_records += 1
                continue

            owner = record.get("owner")

            if not isinstance(owner, str) or not owner:
                malformed_records += 1
                continue

            if owner != wallet.strip():
                continue

            account_index = record.get("accountIndex")
            mint = record.get("mint")
            token_amount = record.get("uiTokenAmount")

            if (
                not isinstance(account_index, int)
                or isinstance(account_index, bool)
                or account_index < 0
                or account_index >= len(account_keys)
            ):
                malformed_records += 1
                continue

            if not isinstance(mint, str) or not mint:
                malformed_records += 1
                continue

            if not isinstance(token_amount, dict):
                malformed_records += 1
                continue

            amount = token_amount.get("amount")
            decimals = token_amount.get("decimals")

            if (
                not isinstance(amount, str)
                or not amount.isdigit()
            ):
                malformed_records += 1
                continue

            if (
                not isinstance(decimals, int)
                or isinstance(decimals, bool)
                or decimals < 0
                or decimals > 255
            ):
                malformed_records += 1
                continue

            if account_index in seen_account_indices[side]:
                malformed_records += 1
                continue

            seen_account_indices[side].add(account_index)

            existing = totals[side].get(mint)

            if existing is None:
                totals[side][mint] = {
                    "amount": 0,
                    "decimals": decimals,
                }

            elif existing["decimals"] != decimals:
                inconsistent_decimals.add(mint)
                continue

            totals[side][mint]["amount"] += int(amount)

            account_counts.setdefault(mint, set()).add(
                account_index
            )

    token_deltas = []

    all_mints = set(totals["pre"]) | set(totals["post"])

    for mint in sorted(all_mints):

        if mint in inconsistent_decimals:
            continue

        before = totals["pre"].get(mint)
        after = totals["post"].get(mint)

        before_amount = before["amount"] if before else 0
        after_amount = after["amount"] if after else 0

        before_decimals = before["decimals"] if before else None
        after_decimals = after["decimals"] if after else None

        if (
            before_decimals is not None
            and after_decimals is not None
            and before_decimals != after_decimals
        ):
            inconsistent_decimals.add(mint)
            continue

        decimals = (
            after_decimals
            if after_decimals is not None
            else before_decimals
        )

        delta = after_amount - before_amount

        if delta == 0:
            continue

        token_deltas.append({
            "mint": mint,
            "pre_amount_raw": str(before_amount),
            "post_amount_raw": str(after_amount),
            "delta_amount_raw": str(delta),
            "decimals": decimals,
            "account_count": len(account_counts.get(mint, set())),
        })

    return {
        "available": True,
        "wallet": wallet.strip(),
        "token_deltas": token_deltas,
        "token_mints_analyzed": len(all_mints),
        "malformed_balance_records": malformed_records,
        "inconsistent_decimals": sorted(inconsistent_decimals),
        "complete": (
            malformed_records == 0
            and len(inconsistent_decimals) == 0
        ),
        "error": None,
    }




def identify_protocol_swap_instruction(program_id, instruction):
    """Decode known Anchor swap instructions; never infer direction from balances."""

    import hashlib

    protocols = {
        PUMPSWAP_PROGRAM: {
            "name": "PUMPSWAP",
            "instructions": {
                "buy": "BUY",
                "buy_exact_quote_in": "BUY",
                "sell": "SELL",
                "buy_v2": "BUY",
                "buy_exact_quote_in_v2": "BUY",
                "sell_v2": "SELL",
            },
        },
        RAYDIUM_CLMM_PROGRAM: {
            "name": "RAYDIUM_CLMM",
            "instructions": {
                "swap": None,
                "swap_v2": None,
                "swap_router_base_in": None,
            },
        },
        METEORA_DLMM_PROGRAM: {
            "name": "METEORA_DLMM",
            "instructions": {
                "swap": None,
                "swap2": None,
                "swap_exact_out": None,
                "swap_exact_out2": None,
                "swap_with_price_impact": None,
                "swap_with_price_impact2": None,
            },
        },
        METEORA_DAMM_V2_PROGRAM: {
            "name": "METEORA_DAMM_V2",
            "instructions": {
                "swap": None,
                "swap2": None,
            },
        },
    }

    protocol = protocols.get(program_id)

    result = {
        "recognized_protocol": protocol is not None,
        "protocol": protocol["name"] if protocol else None,
        "is_swap": False,
        "instruction_name": None,
        "trade_direction": "UNKNOWN",
        "evidence": None,
    }

    if protocol is None or not isinstance(instruction, dict):
        return result

    known = protocol["instructions"]

    # Discriminadores contrastados con el IDL oficial pump_amm.json.
    verified_discriminators = {
        PUMPSWAP_PROGRAM: {
            "buy": bytes.fromhex("66063d1201daebea"),
            "buy_exact_quote_in": bytes.fromhex("c62e1552b4d9e870"),
            "sell": bytes.fromhex("33e685a4017f83ad"),
            "buy_v2": bytes.fromhex("b817ee6167c5d33d"),
            "buy_exact_quote_in_v2": bytes.fromhex("c2ab1c46684d5b2f"),
            "sell_v2": bytes.fromhex("5df6823ce7e940b2"),
        },
        # Raydium: bytes derivados de instrucciones del código oficial.
        RAYDIUM_CLMM_PROGRAM: {
            "swap": bytes.fromhex("f8c69e91e17587c8"),
            "swap_v2": bytes.fromhex("2b04ed0b1ac91e62"),
            "swap_router_base_in": bytes.fromhex("457d73daf5baf2c4"),
        },
        # Meteora DLMM: discriminadores contrastados directamente
        # con MeteoraAg/dlmm-sdk/idls/dlmm.json.
        METEORA_DLMM_PROGRAM: {
            "swap": bytes.fromhex("f8c69e91e17587c8"),
            "swap2": bytes.fromhex("414b3f4ceb5b5b88"),
            "swap_exact_out": bytes.fromhex("fa49652126cf4bb8"),
            "swap_exact_out2": bytes.fromhex("2bd7f784893cf351"),
            "swap_with_price_impact": bytes.fromhex("38ade6d0ade49ccd"),
            "swap_with_price_impact2": bytes.fromhex("4a62c0d6b1334b33"),
        },
        # Meteora DAMM v2: discriminadores contrastados directamente
        # con MeteoraAg/damm-v2-sdk/src/idl/cp_amm.json.
        METEORA_DAMM_V2_PROGRAM: {
            "swap": bytes.fromhex("f8c69e91e17587c8"),
            "swap2": bytes.fromhex("414b3f4ceb5b5b88"),
        },
    }

    parsed = instruction.get("parsed")
    if isinstance(parsed, dict):
        parsed_name = parsed.get("type")
        if isinstance(parsed_name, str) and parsed_name in known:
            result.update({
                "is_swap": True,
                "instruction_name": parsed_name,
                "trade_direction": known[parsed_name] or "UNKNOWN",
                "evidence": "PARSED_INSTRUCTION_TYPE",
            })
            return result

    encoded = instruction.get("data")
    if not isinstance(encoded, str) or not encoded:
        return result

    alphabet = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
    values = {char: index for index, char in enumerate(alphabet)}

    number = 0
    try:
        for char in encoded:
            number = number * 58 + values[char]
    except KeyError:
        return result

    decoded = (
        (b"\\x00" * (len(encoded) - len(encoded.lstrip("1"))))
        + (number.to_bytes((number.bit_length() + 7) // 8, "big") if number else b"")
    )

    if len(decoded) < 8:
        return result

    discriminator = decoded[:8]

    official = verified_discriminators.get(program_id, {})

    for instruction_name, direction in known.items():
        expected = official.get(instruction_name)

        if expected is not None:
            evidence = (
                "OFFICIAL_SOURCE_ANCHOR_DERIVED"
                if program_id == RAYDIUM_CLMM_PROGRAM
                else "OFFICIAL_IDL_DISCRIMINATOR"
            )
        else:
            expected = hashlib.sha256(
                f"global:{instruction_name}".encode("utf-8")
            ).digest()[:8]
            evidence = "ANCHOR_DISCRIMINATOR_DERIVED"

        if discriminator == expected:
            result.update({
                "is_swap": True,
                "instruction_name": instruction_name,
                "trade_direction": direction or "UNKNOWN",
                "evidence": evidence,
            })
            return result

    return result


def extract_protocol_instruction_activity(transaction_data):
    """Inventory known swap-capable protocol activity without classifying trades."""

    def unavailable(error):
        return {
            "available": False,
            "protocol_instructions": [],
            "protocol_instruction_count": 0,
            "swap_instruction_count": 0,
            "malformed_instruction_records": 0,
            "complete": False,
            "error": error,
        }

    if not isinstance(transaction_data, dict):
        return unavailable("Invalid transaction data")

    if transaction_data.get("available") is False:
        return unavailable("Transaction details unavailable")

    transaction = transaction_data.get("transaction")
    meta = transaction_data.get("meta")

    if not isinstance(transaction, dict) or not isinstance(meta, dict):
        return unavailable("Transaction or metadata unavailable")

    if meta.get("err") is not None:
        return unavailable("Transaction execution failed")

    message = transaction.get("message")
    if not isinstance(message, dict):
        return unavailable("Transaction message unavailable")

    outer = message.get("instructions")
    inner_groups = meta.get("innerInstructions")

    if not isinstance(outer, list):
        return unavailable("Invalid outer instructions structure")

    if not isinstance(inner_groups, list):
        return unavailable("Inner instructions unavailable or malformed")

    protocols = {
        PUMPSWAP_PROGRAM: "PUMPSWAP",
        RAYDIUM_CLMM_PROGRAM: "RAYDIUM_CLMM",
        METEORA_DLMM_PROGRAM: "METEORA_DLMM",
        METEORA_DAMM_V2_PROGRAM: "METEORA_DAMM_V2",
    }

    records = []
    malformed = 0

    def inspect_instruction(instruction, location):
        nonlocal malformed

        if not isinstance(instruction, dict):
            malformed += 1
            return

        program_id = instruction.get("programId")

        if not isinstance(program_id, str):
            malformed += 1
            return

        protocol = protocols.get(program_id)

        if protocol is None:
            return

        parsed = instruction.get("parsed")
        parsed_type = None

        if isinstance(parsed, dict):
            candidate = parsed.get("type")
            if isinstance(candidate, str):
                parsed_type = candidate

        accounts = instruction.get("accounts")
        account_count = len(accounts) if isinstance(accounts, list) else None

        data = instruction.get("data")
        has_encoded_data = isinstance(data, str) and bool(data)
        swap_analysis = identify_protocol_swap_instruction(
            program_id,
            instruction,
        )

        records.append({
            "protocol": protocol,
            "program_id": program_id,
            "instruction_location": location,
            "parsed_type": parsed_type,
            "decoded": parsed_type is not None,
            "account_count": account_count,
            "has_encoded_data": has_encoded_data,
            "swap_analysis": swap_analysis,
        })

    for index, instruction in enumerate(outer):
        inspect_instruction(instruction, ("outer", index))

    for group in inner_groups:
        if not isinstance(group, dict):
            malformed += 1
            continue

        outer_index = group.get("index")
        instructions = group.get("instructions")

        if (
            not isinstance(outer_index, int)
            or isinstance(outer_index, bool)
            or outer_index < 0
            or not isinstance(instructions, list)
        ):
            malformed += 1
            continue

        for inner_index, instruction in enumerate(instructions):
            inspect_instruction(
                instruction,
                ("inner", outer_index, inner_index),
            )

    return {
        "available": True,
        "protocol_instructions": records,
        "protocol_instruction_count": len(records),
        "swap_instruction_count": sum(
            1
            for record in records
            if record["swap_analysis"]["is_swap"] is True
        ),
        "malformed_instruction_records": malformed,
        "complete": malformed == 0,
        "error": None,
    }


def extract_token_transfers(transaction_data):

    if not isinstance(transaction_data, dict):

        return {
            "available": False,
            "transfers": [],
            "transfer_count": 0,
            "unresolved_mints": 0,
            "inconsistent_mints": 0,
            "error": "Invalid transaction data",
        }


    transaction = transaction_data.get("transaction")
    meta = transaction_data.get("meta")

    if not isinstance(transaction, dict) or not isinstance(meta, dict):

        return {
            "available": False,
            "transfers": [],
            "transfer_count": 0,
            "unresolved_mints": 0,
            "inconsistent_mints": 0,
            "error": "Transaction or metadata unavailable",
        }

    if meta.get("err") is not None:

        return {
            "available": False,
            "transfers": [],
            "transfer_count": 0,
            "unresolved_mints": 0,
            "inconsistent_mints": 0,
            "error": "Transaction execution failed",
        }

    message = transaction.get("message")

    if not isinstance(message, dict):

        return {
            "available": False,
            "transfers": [],
            "transfer_count": 0,
            "unresolved_mints": 0,
            "inconsistent_mints": 0,
            "error": "Transaction message unavailable",
        }


    instructions = message.get("instructions", [])
    inner_groups = meta.get("innerInstructions")

    if not isinstance(instructions, list):

        return {
            "available": False,
            "transfers": [],
            "transfer_count": 0,
            "unresolved_mints": 0,
            "inconsistent_mints": 0,
            "error": "Invalid outer instructions structure",
        }

    if inner_groups is None:

        return {
            "available": False,
            "transfers": [],
            "transfer_count": 0,
            "unresolved_mints": 0,
            "inconsistent_mints": 0,
            "error": "Inner instructions unavailable",
        }

    if not isinstance(inner_groups, list):

        return {
            "available": False,
            "transfers": [],
            "transfer_count": 0,
            "unresolved_mints": 0,
            "inconsistent_mints": 0,
            "error": "Invalid inner instructions structure",
        }

    valid_programs = {
        TOKEN_PROGRAM,
        TOKEN_2022_PROGRAM,
    }

    all_instructions = []
    malformed_instruction_records = 0

    for index, instruction in enumerate(instructions):

        if not isinstance(instruction, dict):
            malformed_instruction_records += 1
            continue

        all_instructions.append({
            "instruction": instruction,
            "location": ("outer", index),
        })

    for group in inner_groups:

        if not isinstance(group, dict):
            malformed_instruction_records += 1
            continue

        group_instructions = group.get("instructions")

        if not isinstance(group_instructions, list):
            malformed_instruction_records += 1
            continue

        outer_index = group.get("index")

        if (
            not isinstance(outer_index, int)
            or isinstance(outer_index, bool)
            or outer_index < 0
        ):
            malformed_instruction_records += 1
            continue

        for inner_index, instruction in enumerate(group_instructions):

            if not isinstance(instruction, dict):
                malformed_instruction_records += 1
                continue

            all_instructions.append({
                "instruction": instruction,
                "location": ("inner", outer_index, inner_index),
            })


    account_addresses = []

    for entry in all_instructions:

        instruction = entry["instruction"]

        if not isinstance(instruction, dict):
            continue

        if instruction.get("programId") not in valid_programs:
            continue

        parsed = instruction.get("parsed")

        if not isinstance(parsed, dict):
            continue

        if parsed.get("type") != "transfer":
            continue

        info = parsed.get("info")

        if not isinstance(info, dict):
            continue

        source = info.get("source")
        destination = info.get("destination")

        if isinstance(source, str) and source:
            account_addresses.append(source)

        if isinstance(destination, str) and destination:
            account_addresses.append(destination)

    batch_mint_result = get_token_account_mints(
        account_addresses
    )

    account_mints = {}

    if isinstance(batch_mint_result, dict):
        account_mints = batch_mint_result.get(
            "accounts",
            {},
        )

    transfers = []
    unresolved_mints = 0
    inconsistent_mints = 0

    token_instructions_seen = 0
    unparsed_token_instructions = 0
    malformed_transfer_instructions = 0

    for entry in all_instructions:

        instruction = entry["instruction"]

        if not isinstance(instruction, dict):
            continue

        program_id = instruction.get("programId")

        if program_id not in valid_programs:
            continue

        token_instructions_seen += 1

        parsed = instruction.get("parsed")

        if not isinstance(parsed, dict):
            unparsed_token_instructions += 1
            continue

        instruction_type = parsed.get("type")

        if instruction_type not in (
            "transfer",
            "transferChecked",
        ):
            continue

        info = parsed.get("info")

        if not isinstance(info, dict):
            malformed_transfer_instructions += 1
            continue

        source = info.get("source")
        destination = info.get("destination")
        authority = info.get("authority")

        if not isinstance(source, str) or not source:
            malformed_transfer_instructions += 1
            continue

        if not isinstance(destination, str) or not destination:
            malformed_transfer_instructions += 1
            continue

        if instruction_type == "transferChecked":

            token_amount = info.get("tokenAmount")

            if not isinstance(token_amount, dict):
                malformed_transfer_instructions += 1
                continue

            amount = token_amount.get("amount")
            decimals = token_amount.get("decimals")
            mint = info.get("mint")

            if not isinstance(mint, str) or not mint:
                malformed_transfer_instructions += 1
                continue

        else:

            amount = info.get("amount")
            decimals = None
            mint = None

            amount = info.get("amount")
            decimals = None
            mint = None

        if not isinstance(amount, str) or not amount.isdigit():
            malformed_transfer_instructions += 1
            continue

        if decimals is not None and (
            not isinstance(decimals, int)
            or isinstance(decimals, bool)
            or decimals < 0
            or decimals > 255
        ):
            malformed_transfer_instructions += 1
            continue

        mint_status = "VERIFIED_FROM_INSTRUCTION"


        if mint is None:

            source_result = account_mints.get(source, {})
            destination_result = account_mints.get(destination, {})

            source_mint = (
                source_result.get("mint")
                if source_result.get("available") is True
                else None
            )

            destination_mint = (
                destination_result.get("mint")
                if destination_result.get("available") is True
                else None
            )

            if (
                not isinstance(source_mint, str)
                or not source_mint
            ):
                source_mint = None

            if (
                not isinstance(destination_mint, str)
                or not destination_mint
            ):
                destination_mint = None

            if (
                source_mint is not None
                and destination_mint is not None
            ):

                if source_mint == destination_mint:
                    mint = source_mint
                    mint_status = "VERIFIED_FROM_TOKEN_ACCOUNTS"

                else:
                    mint_status = "INCONSISTENT_ACCOUNT_MINTS"
                    inconsistent_mints += 1

            elif (
                source_mint is not None
                or destination_mint is not None
            ):

                mint = source_mint or destination_mint
                mint_status = "PARTIAL_ACCOUNT_EVIDENCE"
                unresolved_mints += 1

            else:

                mint_status = "UNRESOLVED"
                unresolved_mints += 1

        transfers.append({
            "program_id": program_id,
            "instruction_type": instruction_type,
            "source": source,
            "destination": destination,
            "authority": authority,
            "mint": mint,
            "mint_status": mint_status,
            "amount_raw": amount,
            "decimals": decimals,
            "instruction_location": entry["location"],
        })

        batch_mint_result = (
            batch_mint_result
            if isinstance(batch_mint_result, dict)
            else {}
        )

    return {
        "available": True,

        "token_instructions_seen": token_instructions_seen,
        "unparsed_token_instructions": unparsed_token_instructions,
        "malformed_transfer_instructions": malformed_transfer_instructions,

        "malformed_instruction_records": malformed_instruction_records,

        "instruction_analysis_complete": (
            malformed_instruction_records == 0
            and unparsed_token_instructions == 0
            and malformed_transfer_instructions == 0
        ),

        "transfers": transfers,
        "transfer_count": len(transfers),

        "unresolved_mints": unresolved_mints,
        "inconsistent_mints": inconsistent_mints,

        "account_mint_lookup_available": (
            batch_mint_result.get("available", False)
        ),

        "account_mint_lookup_requested": (
            batch_mint_result.get("requested", 0)
        ),

        "account_mint_lookup_resolved": (
            batch_mint_result.get("resolved", 0)
        ),

        "account_mint_lookup_failed": (
            batch_mint_result.get("failed", 0)
        ),

        "account_mint_lookup_failed_batches": (
            batch_mint_result.get("failed_batches", 0)
        ),

        "account_mint_lookup_batch_count": (
            batch_mint_result.get("batch_count", 0)
        ),

        "account_mint_lookup_complete": (
            batch_mint_result.get("complete", False)
        ),

        "account_mint_lookup_error": (
            batch_mint_result.get("error")
        ),

        "error": None,
    }

def analyze_wallet_transaction_history(

    address,

    max_transactions=20,

):

    if not isinstance(address, str) or not address.strip():

        return {

            "available": False,

            "address": address,

            "transactions_requested": max_transactions,

            "transactions_analyzed": 0,

            "successful_transactions": 0,

            "failed_transactions": 0,

            "unavailable_transactions": 0,

            "transfer_analysis_failures": 0,

            "token_balance_analysis_failures": 0,

            "native_balance_analysis_failures": 0,

            "protocol_analysis_failures": 0,

            "transfers": [],

            "transfer_count": 0,

            "transactions": [],

            "token_deltas": [],

            "protocol_instructions": [],

            "protocol_instruction_count": 0,

            "swap_instruction_count": 0,

            "malformed_protocol_instruction_records": 0,

            "unresolved_mints": 0,

            "inconsistent_mints": 0,

            "history_complete": False,

            "analysis_complete": False,

            "error": "Invalid account address",

        }



    address = address.strip()



    if (

        not isinstance(max_transactions, int)

        or isinstance(max_transactions, bool)

        or max_transactions < 1

        or max_transactions > 100

    ):

        return {

            "available": False,

            "address": address,

            "transactions_requested": max_transactions,

            "transactions_analyzed": 0,

            "successful_transactions": 0,

            "failed_transactions": 0,

            "unavailable_transactions": 0,

            "transfer_analysis_failures": 0,

            "token_balance_analysis_failures": 0,

            "native_balance_analysis_failures": 0,

            "protocol_analysis_failures": 0,

            "transfers": [],

            "transfer_count": 0,

            "transactions": [],

            "token_deltas": [],

            "protocol_instructions": [],

            "protocol_instruction_count": 0,

            "swap_instruction_count": 0,

            "malformed_protocol_instruction_records": 0,

            "unresolved_mints": 0,

            "inconsistent_mints": 0,

            "history_complete": False,

            "analysis_complete": False,

            "error": "Invalid transaction limit (must be 1-100)",

        }



    page_size = min(50, max_transactions)

    max_pages = (max_transactions + page_size - 1) // page_size



    history = get_transaction_signature_history(

        address,

        max_signatures=max_transactions,

        page_size=page_size,

        max_pages=max_pages,

    )



    if not isinstance(history, dict) or not history.get("available"):

        return {

            "available": False,

            "address": address,

            "transactions_requested": max_transactions,

            "transactions_analyzed": 0,

            "successful_transactions": 0,

            "failed_transactions": 0,

            "unavailable_transactions": 0,

            "transfer_analysis_failures": 0,

            "token_balance_analysis_failures": 0,

            "native_balance_analysis_failures": 0,

            "protocol_analysis_failures": 0,

            "transfers": [],

            "transfer_count": 0,

            "transactions": [],

            "token_deltas": [],

            "protocol_instructions": [],

            "protocol_instruction_count": 0,

            "swap_instruction_count": 0,

            "malformed_protocol_instruction_records": 0,

            "unresolved_mints": 0,

            "inconsistent_mints": 0,

            "history_complete": False,

            "analysis_complete": False,

            "error": (

                history.get("error")

                if isinstance(history, dict)

                else "Invalid transaction history response"

            ),

        }



    signatures = history.get("signatures", [])

    if not isinstance(signatures, list):

        signatures = []



    successful_transactions = 0

    failed_transactions = 0

    unavailable_transactions = 0

    transactions_analyzed = 0



    transfer_analysis_failures = 0

    token_balance_analysis_failures = 0

    native_balance_analysis_failures = 0

    protocol_analysis_failures = 0



    transfers = []

    transactions = []

    token_deltas = []

    protocol_instructions = []

    # Totales históricos SPL consolidados por mint.
    token_delta_accumulators = {}
    token_delta_aggregation_complete = True
    inconsistent_token_delta_decimals = []

    # Totales SOL. Las comisiones observadas no implican que
    # necesariamente hayan sido pagadas por la wallet analizada.
    native_balance_totals = {
        "native_balance_delta_lamports": 0,
        "delta_excluding_network_fee_lamports": 0,
        "wallet_fee_lamports": 0,
        "network_fee_lamports_observed": 0,
        "transactions_count": 0,
        "fee_payer_transactions": 0,
    }
    native_balance_aggregation_complete = True



    unresolved_mints = 0

    inconsistent_mints = 0



    token_instructions_seen = 0

    unparsed_token_instructions = 0

    malformed_transfer_instructions = 0



    account_mint_lookup_requested = 0

    account_mint_lookup_resolved = 0

    account_mint_lookup_failed = 0

    account_mint_lookup_failed_batches = 0

    account_mint_lookup_batch_count = 0

    account_mint_lookup_complete = True



    instruction_analysis_complete = True

    token_balance_analysis_complete = True

    native_balance_analysis_complete = True

    protocol_analysis_complete = True



    protocol_instruction_count = 0

    swap_instruction_count = 0

    malformed_protocol_instruction_records = 0



    errors = []



    def count_value(data, key):

        value = data.get(key, 0) if isinstance(data, dict) else 0

        if isinstance(value, bool):

            return 0

        try:

            value = int(value)

        except (TypeError, ValueError, OverflowError):

            return 0

        return max(0, value)



    def unavailable_result(message):

        return {

            "available": False,

            "complete": False,

            "error": message,

        }



    for signature_data in signatures:

        if not isinstance(signature_data, dict):

            unavailable_transactions += 1

            errors.append("Malformed signature record")

            continue



        signature = signature_data.get("signature")

        if not isinstance(signature, str) or not signature:

            unavailable_transactions += 1

            errors.append("Missing transaction signature")

            continue



        if signature_data.get("err") is not None:

            failed_transactions += 1

            continue



        details = get_transaction_details(signature)



        if not isinstance(details, dict) or not details.get("available"):

            if (

                isinstance(details, dict)

                and details.get("failed") is True

            ):

                failed_transactions += 1

            else:

                unavailable_transactions += 1

                if isinstance(details, dict):

                    errors.append(

                        details.get("error")

                        or "Transaction details unavailable"

                    )

                else:

                    errors.append("Invalid transaction details response")

            continue



        transactions_analyzed += 1

        successful_transactions += 1



        # Cada subanálisis se ejecuta de forma independiente.

        try:

            extracted = extract_token_transfers(details)

        except Exception as exc:

            extracted = unavailable_result(

                f"Transfer extraction exception: {exc}"

            )



        try:

            token_balance = analyze_wallet_transaction_balance_changes(

                address,

                details,

            )

        except Exception as exc:

            token_balance = unavailable_result(

                f"Token balance analysis exception: {exc}"

            )



        try:

            native_balance = analyze_wallet_native_balance_changes(

                address,

                details,

            )

        except Exception as exc:

            native_balance = unavailable_result(

                f"Native balance analysis exception: {exc}"

            )



        try:

            protocol_activity = extract_protocol_instruction_activity(

                details

            )

        except Exception as exc:

            protocol_activity = unavailable_result(

                f"Protocol analysis exception: {exc}"

            )



        # Transferencias SPL.

        transaction_transfers = []

        if (

            not isinstance(extracted, dict)

            or extracted.get("available") is not True

        ):

            transfer_analysis_failures += 1

            instruction_analysis_complete = False

            errors.append(

                extracted.get("error", "Transfer extraction unavailable")

                if isinstance(extracted, dict)

                else "Invalid transfer extraction response"

            )

        else:

            unresolved_mints += count_value(

                extracted, "unresolved_mints"

            )

            inconsistent_mints += count_value(

                extracted, "inconsistent_mints"

            )

            token_instructions_seen += count_value(

                extracted, "token_instructions_seen"

            )

            unparsed_token_instructions += count_value(

                extracted, "unparsed_token_instructions"

            )

            malformed_transfer_instructions += count_value(

                extracted, "malformed_transfer_instructions"

            )



            if extracted.get("instruction_analysis_complete") is not True:

                instruction_analysis_complete = False



            account_mint_lookup_requested += count_value(

                extracted, "account_mint_lookup_requested"

            )

            account_mint_lookup_resolved += count_value(

                extracted, "account_mint_lookup_resolved"

            )

            account_mint_lookup_failed += count_value(

                extracted, "account_mint_lookup_failed"

            )

            account_mint_lookup_failed_batches += count_value(

                extracted, "account_mint_lookup_failed_batches"

            )

            account_mint_lookup_batch_count += count_value(

                extracted, "account_mint_lookup_batch_count"

            )



            if (

                count_value(extracted, "account_mint_lookup_requested") > 0

                and extracted.get("account_mint_lookup_complete") is not True

            ):

                account_mint_lookup_complete = False



            raw_transfers = extracted.get("transfers", [])

            if not isinstance(raw_transfers, list):

                transfer_analysis_failures += 1

                instruction_analysis_complete = False

                errors.append("Invalid transfers structure")

            else:

                for transfer in raw_transfers:

                    if not isinstance(transfer, dict):

                        transfer_analysis_failures += 1

                        instruction_analysis_complete = False

                        errors.append("Malformed transfer record")

                        continue



                    transfer_record = dict(transfer)

                    transfer_record["signature"] = signature

                    transfer_record["slot"] = details.get("slot")

                    transfer_record["block_time"] = details.get(

                        "block_time"

                    )

                    transfers.append(transfer_record)

                    transaction_transfers.append(transfer_record)



        # Variaciones de balances SPL.

        if (

            not isinstance(token_balance, dict)

            or token_balance.get("available") is not True

        ):

            token_balance_analysis_failures += 1

            token_balance_analysis_complete = False

            errors.append(

                token_balance.get(

                    "error", "Token balance analysis unavailable"

                )

                if isinstance(token_balance, dict)

                else "Invalid token balance analysis response"

            )

        else:

            if token_balance.get("complete") is not True:

                token_balance_analysis_complete = False
                token_delta_aggregation_complete = False



            raw_deltas = token_balance.get("token_deltas", [])

            if not isinstance(raw_deltas, list):

                token_balance_analysis_complete = False

                errors.append("Invalid token delta structure")

            else:

                for delta in raw_deltas:

                    if not isinstance(delta, dict):

                        token_balance_analysis_complete = False

                        errors.append("Malformed token delta record")

                        continue

                    record = dict(delta)

                    record["signature"] = signature

                    record["slot"] = details.get("slot")

                    record["block_time"] = details.get("block_time")

                    token_deltas.append(record)
                    mint = record.get("mint")
                    raw_delta = record.get("delta_amount_raw")
                    decimals = record.get("decimals")
                    try:
                        valid_delta = (
                            isinstance(raw_delta, str)
                            and raw_delta.strip() == raw_delta
                            and raw_delta not in ("", "+", "-")
                        )
                        delta_integer = int(raw_delta) if valid_delta else 0
                    except (TypeError, ValueError, OverflowError):
                        valid_delta = False
                        delta_integer = 0
                    valid_decimals = (
                        isinstance(decimals, int)
                        and not isinstance(decimals, bool)
                        and 0 <= decimals <= 255
                    )
                    if not isinstance(mint, str) or not mint or not valid_delta or not valid_decimals:
                        token_delta_aggregation_complete = False
                        errors.append("Invalid token delta fields for historical aggregation")
                    else:
                        aggregate = token_delta_accumulators.get(mint)
                        if aggregate is None:
                            aggregate = {
                                "mint": mint,
                                "delta_amount_raw": 0,
                                "decimals": decimals,
                                "transactions_count": 0,
                                "signatures": set(),
                            }
                            token_delta_accumulators[mint] = aggregate
                        if aggregate["decimals"] != decimals:
                            token_delta_aggregation_complete = False
                            if mint not in inconsistent_token_delta_decimals:
                                inconsistent_token_delta_decimals.append(mint)
                            errors.append(f"Inconsistent decimals across transactions for mint {mint}")
                        else:
                            aggregate["delta_amount_raw"] += delta_integer
                            if signature not in aggregate["signatures"]:
                                aggregate["signatures"].add(signature)
                                aggregate["transactions_count"] += 1



        # Movimiento SOL. No se clasifica como compra o venta.

        if (

            not isinstance(native_balance, dict)

            or native_balance.get("available") is not True

        ):

            native_balance_analysis_failures += 1

            native_balance_analysis_complete = False

            errors.append(

                native_balance.get(

                    "error", "Native balance analysis unavailable"

                )

                if isinstance(native_balance, dict)

                else "Invalid native balance analysis response"

            )

        elif native_balance.get("complete") is not True:

            native_balance_analysis_complete = False



        if (
            not isinstance(native_balance, dict)
            or native_balance.get("available") is not True
            or native_balance.get("complete") is not True
        ):
            native_balance_aggregation_complete = False
        else:
            native_delta = native_balance.get(
                "native_balance_delta_lamports"
            )
            adjusted_delta = native_balance.get(
                "delta_excluding_network_fee_lamports"
            )
            fee = native_balance.get("fee_lamports")
            fee_payer = native_balance.get("fee_payer")

            valid_native_values = (
                isinstance(native_delta, int)
                and not isinstance(native_delta, bool)
                and isinstance(adjusted_delta, int)
                and not isinstance(adjusted_delta, bool)
                and isinstance(fee, int)
                and not isinstance(fee, bool)
                and fee >= 0
                and type(fee_payer) is bool
            )

            if not valid_native_values:
                native_balance_aggregation_complete = False
                errors.append(
                    "Invalid native balance fields for historical aggregation"
                )
            else:
                native_balance_totals[
                    "native_balance_delta_lamports"
                ] += native_delta

                native_balance_totals[
                    "delta_excluding_network_fee_lamports"
                ] += adjusted_delta

                native_balance_totals[
                    "network_fee_lamports_observed"
                ] += fee

                if fee_payer:
                    native_balance_totals["wallet_fee_lamports"] += fee
                    native_balance_totals["fee_payer_transactions"] += 1

                native_balance_totals["transactions_count"] += 1


        # Actividad de protocolos. La dirección no se infiere si no está

        # demostrada por el decodificador de la instrucción.

        if (

            not isinstance(protocol_activity, dict)

            or protocol_activity.get("available") is not True

        ):

            protocol_analysis_failures += 1

            protocol_analysis_complete = False

            errors.append(

                protocol_activity.get(

                    "error", "Protocol activity unavailable"

                )

                if isinstance(protocol_activity, dict)

                else "Invalid protocol activity response"

            )

        else:

            if protocol_activity.get("complete") is not True:

                protocol_analysis_complete = False



            protocol_instruction_count += count_value(

                protocol_activity, "protocol_instruction_count"

            )

            swap_instruction_count += count_value(

                protocol_activity, "swap_instruction_count"

            )

            malformed_protocol_instruction_records += count_value(

                protocol_activity, "malformed_instruction_records"

            )



            raw_protocols = protocol_activity.get(

                "protocol_instructions", []

            )

            if not isinstance(raw_protocols, list):

                protocol_analysis_complete = False

                errors.append("Invalid protocol instruction structure")

            else:

                for instruction in raw_protocols:

                    if not isinstance(instruction, dict):

                        protocol_analysis_complete = False

                        errors.append(

                            "Malformed protocol instruction record"

                        )

                        continue

                    record = dict(instruction)

                    record["signature"] = signature

                    record["slot"] = details.get("slot")

                    record["block_time"] = details.get("block_time")

                    protocol_instructions.append(record)



        transactions.append({

            "signature": signature,

            "slot": details.get("slot"),

            "block_time": details.get("block_time"),

            "transfers": transaction_transfers,

            "transfer_analysis": extracted,

            "token_balance_analysis": token_balance,

            "native_balance_analysis": native_balance,

            "protocol_activity": protocol_activity,

        })



    token_delta_totals = []

    for mint in sorted(token_delta_accumulators):
        aggregate = token_delta_accumulators[mint]
        token_delta_totals.append({
            "mint": mint,
            "delta_amount_raw": str(aggregate["delta_amount_raw"]),
            "decimals": aggregate["decimals"],
            "transactions_count": aggregate["transactions_count"],
            "signatures": sorted(aggregate["signatures"]),
        })

    native_balance_totals["complete"] = (
        native_balance_aggregation_complete
    )

    history_complete = history.get("complete") is True



    analysis_complete = (

        history_complete

        and unavailable_transactions == 0
        and failed_transactions == 0

        and transfer_analysis_failures == 0

        and token_balance_analysis_failures == 0

        and native_balance_analysis_failures == 0

        and protocol_analysis_failures == 0

        and history.get("malformed_records", 0) == 0

        and unresolved_mints == 0

        and inconsistent_mints == 0

        and account_mint_lookup_failed == 0

        and account_mint_lookup_complete

        and instruction_analysis_complete

        and token_balance_analysis_complete

        and native_balance_analysis_complete

        and protocol_analysis_complete
        and token_delta_aggregation_complete
        and native_balance_aggregation_complete

    )



    return {

        "available": True,

        "address": address,

        "transactions_requested": max_transactions,

        "transactions_received": len(signatures),

        "transactions_analyzed": transactions_analyzed,

        "successful_transactions": successful_transactions,

        "failed_transactions": failed_transactions,

        "unavailable_transactions": unavailable_transactions,



        "transfer_analysis_failures": transfer_analysis_failures,

        "token_balance_analysis_failures": token_balance_analysis_failures,

        "native_balance_analysis_failures": native_balance_analysis_failures,

        "protocol_analysis_failures": protocol_analysis_failures,



        "transfers": transfers,

        "transfer_count": len(transfers),

        "transactions": transactions,

        "token_deltas": token_deltas,
        "token_delta_totals": token_delta_totals,
        "token_delta_aggregation_complete": (
            token_delta_aggregation_complete
        ),
        "inconsistent_token_delta_decimals": (
            sorted(inconsistent_token_delta_decimals)
        ),

        "native_balance_totals": native_balance_totals,
        "native_balance_aggregation_complete": (
            native_balance_aggregation_complete
        ),

        "protocol_instructions": protocol_instructions,

        "protocol_instruction_count": protocol_instruction_count,

        "swap_instruction_count": swap_instruction_count,

        "malformed_protocol_instruction_records": (

            malformed_protocol_instruction_records

        ),



        "unresolved_mints": unresolved_mints,

        "inconsistent_mints": inconsistent_mints,



        "account_mint_lookup_requested": account_mint_lookup_requested,

        "account_mint_lookup_resolved": account_mint_lookup_resolved,

        "account_mint_lookup_failed": account_mint_lookup_failed,

        "account_mint_lookup_failed_batches": (

            account_mint_lookup_failed_batches

        ),

        "account_mint_lookup_batch_count": account_mint_lookup_batch_count,

        "account_mint_lookup_complete": account_mint_lookup_complete,



        "token_instructions_seen": token_instructions_seen,

        "unparsed_token_instructions": unparsed_token_instructions,

        "malformed_transfer_instructions": (

            malformed_transfer_instructions

        ),

        "instruction_analysis_complete": instruction_analysis_complete,



        "token_balance_analysis_complete": token_balance_analysis_complete,

        "native_balance_analysis_complete": native_balance_analysis_complete,

        "protocol_analysis_complete": protocol_analysis_complete,



        "pages_fetched": history.get("pages_fetched", 0),

        "history_complete": history_complete,

        "analysis_complete": analysis_complete,

        "has_more": history.get("has_more", False),

        "errors": errors,

        "error": history.get("error"),

    }

def get_rpc_holder_data(
    mint,
    *,
    excluded_accounts=None,
    excluded_authorities=None,
):

    # --------------------------------------------------------
    # CONFIGURATION
    # --------------------------------------------------------

    MAX_AUTHORITY_ATTEMPTS = 3
    excluded_account_addresses = {
        item.strip()
        for item in (excluded_accounts or [])
        if isinstance(item, str) and item.strip()
    }
    excluded_authority_addresses = {
        item.strip()
        for item in (excluded_authorities or [])
        if isinstance(item, str) and item.strip()
    }
    excluded_account_balances = {}

    # --------------------------------------------------------
    # 1. GET TOKEN SUPPLY
    # --------------------------------------------------------

    supply_result = rpc_call(
        "getTokenSupply",
        [
            mint,
            {"commitment": "confirmed"},
        ],
    )

    supply_error = _last_rpc_errors.get(
        "getTokenSupply"
    )

    if not isinstance(supply_result, dict):

        return {
            "available": False,
            "reason": (
                "getTokenSupply unavailable: "
                f"{supply_error or 'Unknown RPC error'}"
            ),
            "failed_method": "getTokenSupply",
        }

    supply_info = supply_result.get("value")

    if not isinstance(supply_info, dict):

        return {
            "available": False,
            "reason": "Invalid getTokenSupply value",
        }

    # --------------------------------------------------------
    # 2. VALIDATE TOKEN SUPPLY
    # --------------------------------------------------------

    try:

        total_supply_raw = int(
            supply_info["amount"]
        )

        decimals = int(
            supply_info["decimals"]
        )

        if total_supply_raw <= 0:
            raise ValueError("Token supply must be positive")

        if decimals < 0 or decimals > 255:
            raise ValueError("Invalid token decimals")

    except (
        KeyError,
        TypeError,
        ValueError,
        OverflowError,
    ) as exc:

        return {
            "available": False,
            "reason": f"Invalid RPC supply data: {exc}",
        }

    total_supply = Decimal(total_supply_raw)

    # --------------------------------------------------------
    # 3. HELPER: VALIDATE LARGEST TOKEN ACCOUNTS
    # --------------------------------------------------------

    def parse_largest_accounts(largest_result):

        if not isinstance(largest_result, dict):
            raise ValueError(
                "Invalid getTokenLargestAccounts response"
            )

        largest_accounts = largest_result.get("value")

        if not isinstance(largest_accounts, list):
            raise ValueError(
                "Invalid getTokenLargestAccounts value"
            )

        if not largest_accounts:
            raise ValueError(
                "Largest token accounts unavailable"
            )

        balances = []
        excluded_account_balances.clear()

        for account in largest_accounts:

            if not isinstance(account, dict):
                raise ValueError(
                    "Malformed largest account entry"
                )

            address = account.get("address")
            amount_raw = account.get("amount")

            if (
                not isinstance(address, str)
                or not address
            ):
                raise ValueError(
                    "Invalid token account address"
                )

            if amount_raw is None:
                raise ValueError(
                    "Missing raw token account amount"
                )

            amount = int(amount_raw)

            if amount < 0:
                raise ValueError(
                    "Negative token account balance"
                )

            normalized = {
                "address": address,
                "amount": Decimal(amount),
            }
            if address in excluded_account_addresses:
                excluded_account_balances[address] = Decimal(amount)
                continue
            balances.append(normalized)

        balances.sort(
            key=lambda item: item["amount"],
            reverse=True,
        )

        return balances

    # --------------------------------------------------------
    # 4. GET INITIAL LARGEST TOKEN ACCOUNTS
    # --------------------------------------------------------

    largest_result = rpc_call(
        "getTokenLargestAccounts",
        [
            mint,
            {"commitment": "confirmed"},
        ],
    )

    largest_error = _last_rpc_errors.get(
        "getTokenLargestAccounts"
    )

    if not isinstance(largest_result, dict):

        return {
            "available": False,
            "reason": (
                "getTokenLargestAccounts unavailable: "
                f"{largest_error or 'Unknown RPC error'}"
            ),
            "failed_method": "getTokenLargestAccounts",
        }

    try:

        balances = parse_largest_accounts(
            largest_result
        )

    except (
        TypeError,
        ValueError,
        KeyError,
        OverflowError,
    ) as exc:

        return {
            "available": False,
            "reason": f"Invalid largest account data: {exc}",
        }

    # --------------------------------------------------------
    # 5. HELPER: CALCULATE ACCOUNT CONCENTRATION
    # --------------------------------------------------------

    def calculate_account_concentration(current_balances):

        eligible_supply = (
            total_supply
            - sum(excluded_account_balances.values(), Decimal("0"))
        )
        if eligible_supply <= 0 or not current_balances:
            raise ValueError("No eligible holder supply remains after pool/vault exclusion.")

        top20_amount = sum(
            (item["amount"] for item in current_balances),
            Decimal("0"),
        )
        top1_pct = (
            current_balances[0]["amount"] / eligible_supply
        ) * Decimal("100")
        top20_pct = (
            top20_amount / eligible_supply
        ) * Decimal("100")

        if top20_pct > Decimal("100.01"):

            raise ValueError(
                "Inconsistent RPC account balances: "
                f"Top accounts represent {top20_pct:.2f}% "
                "of total supply"
            )

        return top1_pct, top20_pct

    try:

        top1_pct, top20_pct = (
            calculate_account_concentration(balances)
        )

    except ValueError as exc:

        return {
            "available": False,
            "reason": str(exc),
        }

    # --------------------------------------------------------
    # 6. BASE RESULT
    # --------------------------------------------------------

    result = {
        "available": True,

        "total_supply": float(
            total_supply / (Decimal(10) ** decimals)
        ),

        "decimals": decimals,

        "top1_account_pct": round(
            float(top1_pct),
            2,
        ),

        "top20_accounts_pct": round(
            float(top20_pct),
            2,
        ),

        "accounts_checked": len(balances),
        "excluded_pool_vault_account_count": len(excluded_account_balances),
        "excluded_pool_vault_accounts": sorted(excluded_account_balances),
        "excluded_pool_vault_balance_raw": str(
            sum(excluded_account_balances.values(), Decimal("0"))
        ),
        "excluded_pool_authorities": sorted(excluded_authority_addresses),

        "authority_analysis_available": False,

        "authority_analysis_reason": (
            "Not yet completed"
        ),

        "wallet_analysis_available": False,

        "wallet_analysis_reason": (
            "Token account authorities are not necessarily "
            "individual human wallets"
        ),
    }

    # --------------------------------------------------------
    # 7. AUTHORITY VERIFICATION ATTEMPTS
    # --------------------------------------------------------

    for attempt in range(MAX_AUTHORITY_ATTEMPTS):

        account_addresses = [
            item["address"]
            for item in balances
        ]

        accounts_result = rpc_call(
            "getMultipleAccounts",
            [
                account_addresses,
                {
                    "commitment": "confirmed",
                    "encoding": "base64",
                },
            ],
        )

        if not isinstance(accounts_result, dict):

            result["authority_analysis_reason"] = (
                "getMultipleAccounts unavailable: "
                f"{_last_rpc_errors.get('getMultipleAccounts') or 'Unknown RPC error'}"
            )

            return result

        account_values = accounts_result.get("value")

        if (
            not isinstance(account_values, list)
            or len(account_values) != len(balances)
        ):

            result["authority_analysis_reason"] = (
                "Incomplete getMultipleAccounts response"
            )

            return result

        # ----------------------------------------------------
        # 8. VERIFY TOKEN ACCOUNTS AND EXTRACT AUTHORITIES
        # ----------------------------------------------------

        authority_balances = {}
        eligible_account_balances = []
        excluded_authority_balance = Decimal("0")
        excluded_authority_accounts = 0
        ownership_errors = []
        balance_mismatch_errors = []

        for index, account_info in enumerate(account_values):

            token_account = balances[index]
            address = token_account["address"]

            if not isinstance(account_info, dict):

                ownership_errors.append(
                    f"Missing account data: {address}"
                )

                continue

            try:

                # --------------------------------------------
                # VERIFY TOKEN PROGRAM OWNER
                # --------------------------------------------

                account_program = account_info.get("owner")

                if account_program not in (
                    TOKEN_PROGRAM,
                    TOKEN_2022_PROGRAM,
                ):

                    raise ValueError(
                        "Account is not owned by SPL Token "
                        "or Token-2022"
                    )

                # --------------------------------------------
                # DECODE ACCOUNT DATA
                # --------------------------------------------

                raw_data = decode_account_data(
                    account_info
                )

                if len(raw_data) < 165:

                    raise ValueError(
                        "Token account data is too short"
                    )

                # --------------------------------------------
                # VERIFY MINT
                # --------------------------------------------

                account_mint = base58_encode(
                    raw_data[0:32]
                )

                if account_mint != mint:

                    raise ValueError(
                        "Token account mint mismatch"
                    )

                # --------------------------------------------
                # VERIFY RAW BALANCE
                # --------------------------------------------

                account_amount_raw = int.from_bytes(
                    raw_data[64:72],
                    "little",
                )

                rpc_amount_raw = int(
                    token_account["amount"]
                )

                if account_amount_raw != rpc_amount_raw:

                    raise ValueError(
                        "Token account balance mismatch "
                        "between RPC and account data"
                    )

                # --------------------------------------------
                # EXTRACT TOKEN ACCOUNT AUTHORITY
                # --------------------------------------------

                authority_bytes = raw_data[32:64]

                if authority_bytes == bytes(32):

                    raise ValueError(
                        "Zeroed token account authority"
                    )

                token_account_authority = base58_encode(
                    authority_bytes
                )

                if not token_account_authority:

                    raise ValueError(
                        "Invalid token account authority"
                    )

                # --------------------------------------------
                # EXCLUDE VERIFIED POOL PDA CUSTODY
                # --------------------------------------------

                if token_account_authority in excluded_authority_addresses:
                    excluded_authority_balance += token_account["amount"]
                    excluded_authority_accounts += 1
                    continue

                eligible_account_balances.append(token_account)

                # --------------------------------------------
                # GROUP BALANCES BY AUTHORITY
                # --------------------------------------------

                if token_account_authority not in authority_balances:

                    authority_balances[token_account_authority] = {
                        "amount": Decimal("0"),
                        "accounts": 0,
                        "programs": set(),
                    }

                authority_balances[
                    token_account_authority
                ]["amount"] += token_account["amount"]

                authority_balances[
                    token_account_authority
                ]["accounts"] += 1

                authority_balances[
                    token_account_authority
                ]["programs"].add(account_program)

            except (
                ValueError,
                TypeError,
                KeyError,
                OverflowError,
            ) as exc:

                error_message = f"{address}: {exc}"

                ownership_errors.append(
                    error_message
                )

                if "balance mismatch" in str(exc).lower():

                    balance_mismatch_errors.append(
                        error_message
                    )

        # ----------------------------------------------------
        # 9. RETRY ONLY IF ALL ERRORS ARE BALANCE MISMATCHES
        # ----------------------------------------------------

        if (
            balance_mismatch_errors
            and len(balance_mismatch_errors) == len(ownership_errors)
            and attempt < MAX_AUTHORITY_ATTEMPTS - 1
        ):

            print(
                "[RPC AUTHORITY RETRY] "
                f"Balance mismatch detected. "
                f"Refreshing largest accounts. "
                f"Attempt {attempt + 2}/"
                f"{MAX_AUTHORITY_ATTEMPTS}"
            )

            # Refresh supply before refreshing account balances.

            refreshed_supply = rpc_call(
                "getTokenSupply",
                [
                    mint,
                    {"commitment": "confirmed"},
                ],
            )

            if not isinstance(refreshed_supply, dict):

                result["authority_analysis_reason"] = (
                    "Authority verification retry failed: "
                    "refreshed getTokenSupply unavailable: "
                    f"{_last_rpc_errors.get('getTokenSupply') or 'Unknown RPC error'}"
                )

                result["authority_analysis_errors"] = (
                    ownership_errors[:10]
                )

                return result

            refreshed_supply_info = refreshed_supply.get("value")

            if not isinstance(refreshed_supply_info, dict):

                result["authority_analysis_reason"] = (
                    "Authority verification retry failed: "
                    "invalid refreshed getTokenSupply value"
                )

                result["authority_analysis_errors"] = (
                    ownership_errors[:10]
                )

                return result

            try:

                refreshed_raw_supply = int(
                    refreshed_supply_info["amount"]
                )

                refreshed_decimals = int(
                    refreshed_supply_info["decimals"]
                )

                if refreshed_raw_supply <= 0:
                    raise ValueError(
                        "Refreshed token supply must be positive"
                    )

                if not 0 <= refreshed_decimals <= 255:
                    raise ValueError(
                        "Invalid refreshed token decimals"
                    )

                if refreshed_decimals != decimals:
                    raise ValueError(
                        "Token decimals changed during authority retry"
                    )

            except (
                KeyError,
                TypeError,
                ValueError,
                OverflowError,
            ) as exc:

                result["authority_analysis_reason"] = (
                    "Authority verification retry failed: "
                    f"invalid refreshed supply data: {exc}"
                )

                result["authority_analysis_errors"] = (
                    ownership_errors[:10]
                )

                return result

            total_supply_raw = refreshed_raw_supply
            total_supply = Decimal(total_supply_raw)
            decimals = refreshed_decimals

            result["total_supply"] = float(
                total_supply / (Decimal(10) ** decimals)
            )

            result["decimals"] = decimals

            # Refresh largest accounts.

            refreshed_largest = rpc_call(
                "getTokenLargestAccounts",
                [
                    mint,
                    {"commitment": "confirmed"},
                ],
            )

            if not isinstance(refreshed_largest, dict):

                result["authority_analysis_reason"] = (
                    "Authority verification retry failed: "
                    "getTokenLargestAccounts unavailable: "
                    f"{_last_rpc_errors.get('getTokenLargestAccounts') or 'Unknown RPC error'}"
                )

                result["authority_analysis_errors"] = (
                    ownership_errors[:10]
                )

                return result

            try:

                balances = parse_largest_accounts(
                    refreshed_largest
                )

                top1_pct, top20_pct = (
                    calculate_account_concentration(balances)
                )

            except (
                TypeError,
                ValueError,
                KeyError,
                OverflowError,
            ) as exc:

                result["authority_analysis_reason"] = (
                    f"Authority verification retry failed: {exc}"
                )

                result["authority_analysis_errors"] = (
                    ownership_errors[:10]
                )

                return result

            # Update account-level concentration using refreshed data.

            result.update({

                "top1_account_pct": round(
                    float(top1_pct),
                    2,
                ),

                "top20_accounts_pct": round(
                    float(top20_pct),
                    2,
                ),

                "accounts_checked": len(balances),

            })

            continue

        # ----------------------------------------------------
        # 10. OWNERSHIP COVERAGE
        # ----------------------------------------------------

        identified_accounts = (
            sum(item["accounts"] for item in authority_balances.values())
            + excluded_authority_accounts
        )

        result["accounts_with_owner_identified"] = identified_accounts
        result["excluded_pool_vault_account_count"] = (
            len(excluded_account_balances) + excluded_authority_accounts
        )
        result["excluded_pool_authority_accounts"] = excluded_authority_accounts
        explicit_excluded_amount = sum(
            excluded_account_balances.values(), Decimal("0")
        )
        total_excluded_balance = (
            explicit_excluded_amount + excluded_authority_balance
        )
        eligible_holder_supply = total_supply - total_excluded_balance
        result["excluded_pool_vault_balance_raw"] = str(total_excluded_balance)
        result["eligible_holder_supply"] = (
            float(eligible_holder_supply / (Decimal(10) ** decimals))
            if eligible_holder_supply > 0 else 0.0
        )

        result["unique_authorities_checked"] = len(
            authority_balances
        )

        if ownership_errors:

            result["authority_analysis_reason"] = (
                "Incomplete token account authority verification"
            )

            result["authority_analysis_errors"] = (
                ownership_errors[:10]
            )

            return result

        if identified_accounts != len(balances):

            result["authority_analysis_reason"] = (
                "Token account authority coverage mismatch"
            )

            return result

        # ----------------------------------------------------
        # 11. CALCULATE AUTHORITY CONCENTRATION
        # ----------------------------------------------------

        sorted_authorities = sorted(
            authority_balances.items(),
            key=lambda item: item[1]["amount"],
            reverse=True,
        )

        top1_authority_amount = (
            sorted_authorities[0][1]["amount"]
        )

        top20_authority_amount = sum(
            (
                item[1]["amount"]
                for item in sorted_authorities[:20]
            ),
            Decimal("0"),
        )

        try:
            filtered_concentration = _holder_concentration_from_balances(
                eligible_account_balances,
                authority_balances,
                eligible_holder_supply,
            )
        except ValueError as exc:
            result["authority_analysis_reason"] = str(exc)
            return result

        top1_pct = filtered_concentration["top1_account_pct"]
        top20_pct = filtered_concentration["top20_accounts_pct"]
        top1_authority_pct = filtered_concentration["top1_authority_pct"]
        top20_authority_pct = filtered_concentration["top20_authorities_pct"]
        result.update({
            "top1_account_pct": round(float(top1_pct), 2),
            "top20_accounts_pct": round(float(top20_pct), 2),
            "eligible_accounts_checked": filtered_concentration[
                "eligible_accounts_checked"
            ],
            "eligible_authorities_checked": filtered_concentration[
                "eligible_authorities_checked"
            ],
            "excluded_pool_vault_authority_balance_raw": str(
                excluded_authority_balance
            ),
        })

        if top20_authority_pct > Decimal("100.01"):

            result["authority_analysis_reason"] = (
                "Inconsistent token account authority concentration"
            )

            return result

        # ----------------------------------------------------
        # 12. FINAL AUTHORITY ANALYSIS
        # ----------------------------------------------------

        result.update({

            "authority_analysis_available": True,

            "authority_analysis_reason": None,

            "top1_authority_pct": round(
                float(top1_authority_pct),
                2,
            ),

            "top20_authorities_pct": round(
                float(top20_authority_pct),
                2,
            ),

            "unique_authorities_checked": len(
                authority_balances
            ),

            "authorities": [

                {
                    "authority": authority,

                    "balance_pct": round(
                        float(
                            data["amount"] / total_supply
                            * Decimal("100")
                        ),
                        2,
                    ),

                    "token_accounts": data["accounts"],

                    "token_programs": sorted(
                        data["programs"]
                    ),
                }

                for authority, data in sorted_authorities
            ],
        })

        result["wallet_analysis_reason"] = (
            "Authority concentration calculated. "
            "Authorities are not necessarily individual wallets "
            "or beneficial owners."
        )

        return result

    # --------------------------------------------------------
    # 13. FINAL FALLBACK
    # --------------------------------------------------------

    result["authority_analysis_reason"] = (
        "Authority verification attempts exhausted"
    )

    return result

# ============================================================
# HOLDER CONCENTRATION
# ============================================================

def calculate_holder_concentration(report):

    holders = report.get("topHolders") or []
    percentages = []

    for holder in holders:

        if not isinstance(holder, dict):
            continue

        pct = holder.get("pct")

        try:

            if pct is not None:

                value = Decimal(str(pct))

                if (
                    not value.is_finite()
                    or value < 0
                    or value > 100
                ):

                    return {
                        "available": False,
                        "reason": "Invalid holder percentage detected",
                    }

                percentages.append(value)

        except (
            TypeError,
            ValueError,
            InvalidOperation,
        ):
            continue

    if not percentages:

        return {
            "available": False,
            "reason": "Holder percentages unavailable",
        }

    percentages.sort(reverse=True)
    total_reported_pct = sum(percentages)

    if total_reported_pct > Decimal("100.01"):

        return {
            "available": False,
            "reason": (
                f"Inconsistent RugCheck holder percentages: "
                f"{total_reported_pct:.2f}%"
            ),
        }

    return {
        "available": True,
        "top_holder_pct": round(float(percentages[0]), 2),
        "top10_pct": round(float(sum(percentages[:10])), 2),
        "holders_returned": len(percentages),
        "total_reported_pct": round(float(total_reported_pct), 2),
    }


# ============================================================
# TOKEN-2022 EXTENSION SECURITY ANALYSIS
# ============================================================

def analyze_token_2022_extensions(report):

    extensions = report.get("token_extensions")

    if not isinstance(extensions, dict):

        return {
            "available": False,
            "token_program": report.get("tokenProgram"),
            "active_extensions": [],
            "informational_extensions": [],
            "warnings": [
                "Token extension information unavailable"
            ],
            "critical": [],
        }

    active_extensions = []
    informational_extensions = []
    warnings = []
    critical = []

    def extension_present(value):
        return value is not None and value is not False

    if extensions.get("nonTransferable") is True:

        active_extensions.append("nonTransferable")
        critical.append("Token is non-transferable")

    transfer_fee = extensions.get("transferFeeConfig")

    if extension_present(transfer_fee):

        active_extensions.append("transferFeeConfig")

        warnings.append(
            "Transfer fee configuration detected; "
            "fee rates, maximum fees and authorities require verification"
        )

    default_state = extensions.get("defaultAccountState")

    if extension_present(default_state):

        active_extensions.append("defaultAccountState")

        warnings.append(
            "Default account state configuration detected; "
            "account initialization state requires verification"
        )

    permanent_delegate = extensions.get("permanentDelegate")

    if extension_present(permanent_delegate):

        active_extensions.append("permanentDelegate")

        critical.append(
            "Permanent delegate configuration detected; "
            "delegate permissions require verification"
        )

    transfer_hook = extensions.get("transferHook")

    if extension_present(transfer_hook):

        active_extensions.append("transferHook")

        warnings.append(
            "Transfer hook detected; hook program and "
            "upgrade authority require verification"
        )

    mint_close_authority = extensions.get("mintCloseAuthority")

    if extension_present(mint_close_authority):

        active_extensions.append("mintCloseAuthority")
        warnings.append("Mint close authority configuration detected")

    pausable = extensions.get("pausableConfig")

    if extension_present(pausable):

        active_extensions.append("pausableConfig")

        warnings.append(
            "Pausable token configuration detected; "
            "pause authority and current state require verification"
        )

    confidential = extensions.get("confidentialTransferMint")

    if extension_present(confidential):

        active_extensions.append("confidentialTransferMint")
        warnings.append("Confidential transfer configuration detected")

    confidential_fee = extensions.get("confidentialTransferFeeConfig")

    if extension_present(confidential_fee):

        active_extensions.append("confidentialTransferFeeConfig")

        warnings.append(
            "Confidential transfer fee configuration detected"
        )

    interest_bearing = extensions.get("interestBearingConfig")

    if extension_present(interest_bearing):

        active_extensions.append("interestBearingConfig")

        warnings.append(
            "Interest-bearing configuration detected; "
            "rate and authority require verification"
        )

    metadata_pointer = extensions.get("metadataPointer")

    if extension_present(metadata_pointer):

        active_extensions.append("metadataPointer")
        informational_extensions.append("metadataPointer")

    token_metadata = extensions.get("tokenMetadata")

    if extension_present(token_metadata):

        active_extensions.append("tokenMetadata")
        informational_extensions.append("tokenMetadata")

    for extension_name in (
        "groupPointer",
        "groupMemberPointer",
        "tokenGroup",
        "tokenGroupMember",
    ):

        value = extensions.get(extension_name)

        if extension_present(value):

            active_extensions.append(extension_name)
            informational_extensions.append(extension_name)

    scaled_amount = extensions.get("scaledUiAmountConfig")

    if extension_present(scaled_amount):

        active_extensions.append("scaledUiAmountConfig")

        warnings.append(
            "Scaled UI amount configuration detected; "
            "displayed token amounts require verification"
        )

    return {
        "available": True,
        "token_program": report.get("tokenProgram"),
        "active_extensions": active_extensions,
        "informational_extensions": informational_extensions,
        "warnings": warnings,
        "critical": critical,
        "non_transferable": extensions.get("nonTransferable") is True,
        "metadata_pointer": metadata_pointer,
        "token_metadata": token_metadata,
        "extension_count": len(active_extensions),
    }


# ============================================================
# MAIN TOKEN SECURITY ANALYSIS
# ============================================================

from datetime import datetime, timezone

def analyze_creator_history(creator, creator_tokens):

    result = {
        "available": False,
        "status": "UNAVAILABLE",
        "creator": creator,

        "history_completeness": "UNKNOWN",

        "tokens_received": 0,
        "tokens_analyzed": 0,

        "invalid_records": 0,
        "duplicate_records": 0,

        "tokens_with_market_cap": 0,
        "tokens_without_market_cap": 0,

        "tokens_with_creation_date": 0,
        "tokens_without_creation_date": 0,

        "earliest_creation": None,
        "latest_creation": None,

        "market_cap_min": None,
        "market_cap_max": None,
        "market_cap_median": None,

        "launches_last_24h": None,
        "launches_last_7d": None,
        "launches_last_30d": None,

        "average_launch_interval_hours": None,
        "median_launch_interval_hours": None,

        "tokens": [],
        "warnings": [],
    }

    # --------------------------------------------------------
    # 1. VALIDATE CREATOR
    # --------------------------------------------------------

    creator_valid = (
        isinstance(creator, str)
        and bool(creator.strip())
    )

    if not creator_valid:

        result["warnings"].append(
            "Creator address unavailable or invalid"
        )

    # --------------------------------------------------------
    # 2. VALIDATE HISTORY
    # --------------------------------------------------------

    if creator_tokens is None:

        result["warnings"].append(
            "Creator token history unavailable"
        )

        return result

    if not isinstance(creator_tokens, list):

        result["status"] = "INVALID"

        result["warnings"].append(
            "Creator token history has an invalid format"
        )

        return result

    result["available"] = True
    result["tokens_received"] = len(creator_tokens)

    if not creator_tokens:

        result["status"] = (
            "EMPTY" if creator_valid else "INCOMPLETE"
        )

        result["warnings"].append(
            "No creator token history records returned"
        )

        return result

    # --------------------------------------------------------
    # 3. INITIALIZE
    # --------------------------------------------------------

    seen_mints = set()

    creation_dates = []
    market_caps = []

    # One consistent UTC reference for all time windows.

    reference_time = datetime.now(timezone.utc)

    # --------------------------------------------------------
    # 4. ANALYZE RECORDS
    # --------------------------------------------------------

    for item in creator_tokens:

        if not isinstance(item, dict):

            result["invalid_records"] += 1
            continue

        mint = item.get("mint")

        if not isinstance(mint, str) or not mint.strip():

            result["invalid_records"] += 1
            continue

        mint = mint.strip()

        if mint in seen_mints:

            result["duplicate_records"] += 1
            continue

        seen_mints.add(mint)

        token_record = {
            "mint": mint,
            "market_cap": None,
            "created_at": None,
        }

        record_invalid = False

        # ----------------------------------------------------
        # MARKET CAP
        # ----------------------------------------------------

        market_cap = item.get("marketCap")

        if market_cap is None:

            result["tokens_without_market_cap"] += 1

        else:

            try:

                if isinstance(market_cap, bool):
                    raise ValueError("Boolean market cap")

                market_cap = float(market_cap)

                if (
                    not math.isfinite(market_cap)
                    or market_cap < 0
                ):
                    raise ValueError("Invalid market cap")

                token_record["market_cap"] = market_cap

                market_caps.append(market_cap)

                result["tokens_with_market_cap"] += 1

            except (TypeError, ValueError, OverflowError):

                result["tokens_without_market_cap"] += 1
                record_invalid = True

        # ----------------------------------------------------
        # CREATION DATE
        # ----------------------------------------------------

        created_at = item.get("createdAt")

        if not isinstance(created_at, str) or not created_at.strip():

            result["tokens_without_creation_date"] += 1

        else:

            try:

                normalized_date = created_at.strip()

                if normalized_date.endswith("Z"):

                    normalized_date = (
                        normalized_date[:-1] + "+00:00"
                    )

                parsed_date = datetime.fromisoformat(
                    normalized_date
                )

                if parsed_date.tzinfo is None:

                    parsed_date = parsed_date.replace(
                        tzinfo=timezone.utc
                    )

                parsed_date = parsed_date.astimezone(
                    timezone.utc
                )

                # Reject future creation dates.

                if parsed_date > reference_time:

                    raise ValueError(
                        "Creation date is in the future"
                    )

                token_record["created_at"] = (
                    parsed_date.isoformat()
                )

                creation_dates.append(parsed_date)

                result["tokens_with_creation_date"] += 1

            except (TypeError, ValueError, OverflowError):

                result["tokens_without_creation_date"] += 1
                record_invalid = True

        if record_invalid:

            result["invalid_records"] += 1

        result["tokens"].append(token_record)

    # --------------------------------------------------------
    # 5. TOTALS
    # --------------------------------------------------------

    result["tokens_analyzed"] = len(result["tokens"])

    # --------------------------------------------------------
    # 6. CREATION DATE STATISTICS
    # --------------------------------------------------------

    if creation_dates:

        creation_dates.sort()

        result["earliest_creation"] = (
            creation_dates[0].isoformat()
        )

        result["latest_creation"] = (
            creation_dates[-1].isoformat()
        )

        # Count launches relative to current UTC time.

        result["launches_last_24h"] = sum(
            0 <= (reference_time - date).total_seconds() <= 86400
            for date in creation_dates
        )

        result["launches_last_7d"] = sum(
            0 <= (reference_time - date).total_seconds() <= 604800
            for date in creation_dates
        )

        result["launches_last_30d"] = sum(
            0 <= (reference_time - date).total_seconds() <= 2592000
            for date in creation_dates
        )

        # ----------------------------------------------------
        # LAUNCH INTERVALS
        # ----------------------------------------------------

        intervals = []

        for index in range(1, len(creation_dates)):

            interval_seconds = (
                creation_dates[index]
                - creation_dates[index - 1]
            ).total_seconds()

            # Ignore simultaneous timestamps.

            if interval_seconds > 0:

                intervals.append(
                    interval_seconds / 3600
                )

        if intervals:

            result["average_launch_interval_hours"] = (
                sum(intervals) / len(intervals)
            )

            result["median_launch_interval_hours"] = (
                float(statistics.median(intervals))
            )

    # --------------------------------------------------------
    # 7. MARKET CAP STATISTICS
    # --------------------------------------------------------

    if market_caps:

        market_caps.sort()

        result["market_cap_min"] = market_caps[0]
        result["market_cap_max"] = market_caps[-1]

        result["market_cap_median"] = (
            float(statistics.median(market_caps))
        )

    # --------------------------------------------------------
    # 8. DATA QUALITY
    # --------------------------------------------------------

    if result["invalid_records"] > 0:

        result["warnings"].append(
            "Creator history contains invalid records"
        )

    if result["duplicate_records"] > 0:

        result["warnings"].append(
            "Duplicate creator token records detected"
        )

    if result["tokens_without_market_cap"] > 0:

        result["warnings"].append(
            "Some creator token records have missing or invalid market caps"
        )

    if result["tokens_without_creation_date"] > 0:

        result["warnings"].append(
            "Some creator token records have missing or invalid creation dates"
        )

    result["warnings"].append(
        "Creator history completeness cannot be independently established"
    )

    # --------------------------------------------------------
    # 9. FINAL CLASSIFICATION
    # --------------------------------------------------------

    if result["tokens_analyzed"] == 0:

        result["status"] = "EMPTY"

        result["warnings"].append(
            "No valid creator token records could be analyzed"
        )

    elif (
        result["invalid_records"] > 0
        or result["duplicate_records"] > 0
        or result["tokens_without_market_cap"] > 0
        or result["tokens_without_creation_date"] > 0
        or not creator_valid
    ):

        result["status"] = "INCOMPLETE"

    else:

        result["status"] = "AVAILABLE"

    return result

def analyze_insider_graph(graph):

    result = {
        "available": False,
        "analysis_complete": False,
        "network_type": None,
        "nodes_analyzed": 0,
        "unique_participants": 0,
        "links_analyzed": 0,
        "invalid_nodes": 0,
        "duplicate_nodes": 0,
        "invalid_links": 0,
        "orphan_links": 0,
        "warnings": [],
        "reason": None,
    }

    if not isinstance(graph, dict):
        result["reason"] = "Invalid insider graph response"
        return result

    nodes = graph.get("nodes")
    links = graph.get("links")

    if not isinstance(nodes, list):
        result["reason"] = "Invalid insider graph nodes structure"
        return result

    if not isinstance(links, list):
        result["reason"] = "Invalid insider graph links structure"
        return result

    network_type = graph.get("network_type")

    if network_type not in ("trade", "transfer"):
        result["warnings"].append(
            "Unknown or missing insider network type"
        )
    else:
        result["network_type"] = network_type

    valid_node_ids = set()
    participants = set()

    for node in nodes:

        if not isinstance(node, dict):
            result["invalid_nodes"] += 1
            continue

        node_id = node.get("id")

        if not isinstance(node_id, (str, int)):
            result["invalid_nodes"] += 1
            continue

        node_id = str(node_id).strip()

        if not node_id:
            result["invalid_nodes"] += 1
            continue

        if node_id in valid_node_ids:
            result["duplicate_nodes"] += 1
            continue

        valid_node_ids.add(node_id)
        result["nodes_analyzed"] += 1

        participant = node.get("participant")

        if isinstance(participant, str) and participant.strip():
            participants.add(participant.strip())

    result["unique_participants"] = len(participants)

    for link in links:

        if not isinstance(link, dict):
            result["invalid_links"] += 1
            continue

        source = link.get("source")
        target = link.get("target")

        if source is None or target is None:
            result["invalid_links"] += 1
            continue

        source = str(source).strip()
        target = str(target).strip()

        if not source or not target:
            result["invalid_links"] += 1
            continue

        if (
            source not in valid_node_ids
            or target not in valid_node_ids
        ):
            result["orphan_links"] += 1
            continue

        result["links_analyzed"] += 1

    result["available"] = True

    if result["nodes_analyzed"] == 0:
        result["warnings"].append(
            "Insider graph contains no valid nodes"
        )

    if result["invalid_nodes"] > 0:
        result["warnings"].append(
            "Insider graph contains invalid nodes"
        )

    if result["duplicate_nodes"] > 0:
        result["warnings"].append(
            "Insider graph contains duplicate nodes"
        )

    if result["invalid_links"] > 0:
        result["warnings"].append(
            "Insider graph contains invalid links"
        )

    if result["orphan_links"] > 0:
        result["warnings"].append(
            "Insider graph contains links to unknown nodes"
        )

    result["analysis_complete"] = (
        result["invalid_nodes"] == 0
        and result["duplicate_nodes"] == 0
        and result["invalid_links"] == 0
        and result["orphan_links"] == 0
        and result["network_type"] is not None
        and result["nodes_analyzed"] > 0
    )

    return result

def analyze_top_authority_histories(rpc_holders):

    result = {
        "available": False,
        "authorities_analyzed": 0,
        "authorities": [],
        "analysis_complete": False,
        "warnings": [],
        "reason": None,
    }

    if not isinstance(rpc_holders, dict):
        result["reason"] = "Invalid RPC holder response"
        return result

    if not rpc_holders.get("available"):
        result["reason"] = "RPC holder data unavailable"
        return result

    if not rpc_holders.get("authority_analysis_available"):
        result["reason"] = (
            rpc_holders.get("authority_analysis_reason")
            or "Authority analysis unavailable"
        )
        return result

    authority_records = rpc_holders.get("authorities")

    if not isinstance(authority_records, list):
        result["reason"] = "Invalid authority records structure"
        return result

    seen_addresses = set()
    selected_authorities = []

    for record in authority_records:

        if not isinstance(record, dict):
            continue

        address = record.get("authority")

        if not isinstance(address, str) or not address.strip():
            continue

        address = address.strip()

        if address in seen_addresses:
            continue

        seen_addresses.add(address)

        selected_authorities.append(record)

        if len(selected_authorities) >= MAX_AUTHORITIES_TO_ANALYZE:
            break

    if not selected_authorities:
        result["reason"] = "No valid authority addresses found"
        return result

    result["available"] = True

    all_analyses_complete = True

    for record in selected_authorities:

        address = record["authority"].strip()

        try:

            history = analyze_wallet_transaction_history(
                address,
                max_transactions=MAX_TRANSACTIONS_PER_AUTHORITY,
            )

        except Exception as exc:

            history = {
                "available": False,
                "address": address,
                "transactions_requested": (
                    MAX_TRANSACTIONS_PER_AUTHORITY
                ),
                "transactions_analyzed": 0,
                "transfers": [],
                "transfer_count": 0,
                "history_complete": False,
                "analysis_complete": False,
                "error": str(exc),
            }

        if not isinstance(history, dict):
            history = {
                "available": False,
                "address": address,
                "transactions_analyzed": 0,
                "transfers": [],
                "transfer_count": 0,
                "history_complete": False,
                "analysis_complete": False,
                "error": "Invalid authority history response",
            }

        authority_result = {
            "authority": address,
            "balance_pct": record.get("balance_pct"),
            "token_accounts": record.get("token_accounts"),
            "token_programs": record.get("token_programs", []),
            "history": history,
        }

        result["authorities"].append(authority_result)
        result["authorities_analyzed"] += 1

        if (
            history.get("available") is not True
            or history.get("analysis_complete") is not True
        ):

            all_analyses_complete = False

            result["warnings"].append(
                "Authority transaction history unavailable "
                "or incomplete: "
                f"{address}"
            )

    result["analysis_complete"] = (
        all_analyses_complete
        and result["authorities_analyzed"] > 0
    )

    return result


_FILTER_WARNING_RULES = (
    ("RugCheck moderate risk score:", "RUGCHECK_MODERATE_RISK", "ELEVATED"),
    ("Top holder concentration:", "TOP_HOLDER_CONCENTRATION", "ELEVATED"),
    ("Top 10 holders concentration:", "TOP10_HOLDER_CONCENTRATION", "ELEVATED"),
    ("Insider networks detected:", "INSIDER_NETWORKS_DETECTED", "ELEVATED"),
    ("Token metadata is mutable", "TOKEN_METADATA_MUTABLE", "ELEVATED"),
    ("Independent RPC top account concentration:", "RPC_TOP_ACCOUNT_CONCENTRATION", "ELEVATED"),
    ("RugCheck warnings:", "RUGCHECK_WARNING_FLAGS", "ELEVATED"),
    ("Transfer fee configuration detected;", "TOKEN_TRANSFER_FEE_CONFIG", "ELEVATED"),
    ("Default account state configuration detected;", "TOKEN_DEFAULT_ACCOUNT_STATE", "ELEVATED"),
    ("Transfer hook detected;", "TOKEN_TRANSFER_HOOK", "ELEVATED"),
    ("Pausable token configuration detected;", "TOKEN_PAUSABLE_CONFIG", "ELEVATED"),
    ("Confidential transfer fee configuration detected", "TOKEN_CONFIDENTIAL_FEE_CONFIG", "ELEVATED"),
    ("Interest-bearing configuration detected;", "TOKEN_INTEREST_BEARING_CONFIG", "ELEVATED"),
    ("Scaled UI amount configuration detected;", "TOKEN_SCALED_UI_AMOUNT", "ELEVATED"),
    ("High token concentration under one authority:", "HIGH_AUTHORITY_CONCENTRATION", "ELEVATED"),
    ("High concentration among authorities", "HIGH_TOP20_AUTHORITY_CONCENTRATION", "ELEVATED"),
    ("Low LP locked percentage in meaningful markets:", "LOW_LP_LOCK_PERCENTAGE", "ELEVATED"),
    ("Locker records found, but lock validity", "LOCKER_RECORDS_UNVERIFIED", "ELEVATED"),
    ("LP lock reported by market data,", "LP_LOCK_NOT_INDEPENDENTLY_VERIFIED", "ELEVATED"),
    ("Token-2022 metadata discrepancy detected", "TOKEN2022_METADATA_MISMATCH", "ELEVATED"),
    ("Creator history: suspicious prior launches", "CREATOR_PRIOR_LAUNCH_RISK", "ELEVATED"),
    ("Creator history: RugCheck", "CREATOR_HISTORY_RISK_CONTEXT", "ELEVATED"),
    ("Creator history: Creator history contains invalid records", "CREATOR_HISTORY_INVALID_RECORDS", "GAP"),
    ("Creator history: Duplicate creator token records", "CREATOR_HISTORY_DUPLICATE_RECORDS", "GAP"),
    ("Creator history: Some creator token records have missing", "CREATOR_HISTORY_MISSING_FIELDS", "GAP"),
    ("Creator history: Creator history completeness cannot", "CREATOR_HISTORY_INCOMPLETE", "GAP"),
    ("Creator history: No valid creator token records", "CREATOR_HISTORY_EMPTY", "GAP"),
    ("RugCheck report unavailable", "RUGCHECK_REPORT_UNAVAILABLE", "GAP"),
    ("Unable to verify security report", "SECURITY_REPORT_UNVERIFIED", "GAP"),
    ("Locker information unavailable", "LOCKER_INFORMATION_UNAVAILABLE", "GAP"),
    ("Independent LP verification unavailable", "LP_VERIFICATION_UNAVAILABLE", "GAP"),
    ("Token-2022 extensions could not be verified", "TOKEN2022_EXTENSION_DATA_UNAVAILABLE", "GAP"),
    ("RPC holder verification unavailable", "RPC_HOLDER_DATA_UNAVAILABLE", "GAP"),
    ("Mint authority information unavailable", "MINT_AUTHORITY_DATA_UNAVAILABLE", "GAP"),
    ("Freeze authority information unavailable", "FREEZE_AUTHORITY_DATA_UNAVAILABLE", "GAP"),
    ("RugCheck normalized score unavailable", "RUGCHECK_SCORE_UNAVAILABLE", "GAP"),
    ("RugCheck holder concentration data is invalid", "RUGCHECK_HOLDER_DATA_INVALID", "GAP"),
    ("RugCheck holder concentration unavailable", "RUGCHECK_HOLDER_DATA_UNAVAILABLE", "GAP"),
    ("Insider graph contains", "INSIDER_GRAPH_INVALID_OR_INCOMPLETE", "GAP"),
    ("RugCheck insider graph analysis is incomplete", "INSIDER_GRAPH_INCOMPLETE", "GAP"),
    ("Unknown or missing insider network type", "INSIDER_NETWORK_TYPE_UNAVAILABLE", "GAP"),
    ("Metadata mutability information unavailable", "METADATA_MUTABILITY_UNAVAILABLE", "GAP"),
    ("No meaningful liquidity market verified", "NO_MEANINGFUL_LIQUIDITY_MARKET", "GAP"),
    ("LP lock information incomplete in meaningful markets", "LP_LOCK_DATA_INCOMPLETE", "GAP"),
    ("No independent locker records or verified LP lock found", "NO_VERIFIED_LP_LOCK", "GAP"),
    ("Unknown Token-2022 extensions detected", "UNKNOWN_TOKEN2022_EXTENSION", "GAP"),
    ("Token-2022 metadata comparison incomplete", "TOKEN2022_METADATA_COMPARISON_INCOMPLETE", "GAP"),
    ("Token program unavailable;", "TOKEN_PROGRAM_UNAVAILABLE", "GAP"),
    ("Independent RPC account concentration unavailable", "RPC_ACCOUNT_CONCENTRATION_UNAVAILABLE", "GAP"),
    ("RPC authority concentration analysis unavailable:", "RPC_AUTHORITY_CONCENTRATION_UNAVAILABLE", "GAP"),
    ("RPC authority concentration data is invalid", "RPC_AUTHORITY_CONCENTRATION_INVALID", "GAP"),
    ("Authority transaction history analysis is incomplete:", "AUTHORITY_HISTORY_INCOMPLETE", "GAP"),
    ("Authority history:", "AUTHORITY_HISTORY_WARNING", "GAP"),
    ("Creator history:", "CREATOR_HISTORY_WARNING", "GAP"),
)


def _structured_filter_warning(warning):
    """Map a stable warning prefix to a code; unknowns fail closed as data gaps."""
    text = str(warning).strip()
    for prefix, code, category in _FILTER_WARNING_RULES:
        if text.startswith(prefix):
            return {
                "code": code,
                "category": category,
                "message": text,
            }
    return {
        "code": "FILTER_UNCLASSIFIED_WARNING",
        "category": "GAP",
        "message": text,
    }


_CONDITIONAL_FILTER_CODES = {
    "RUGCHECK_MODERATE_RISK",
    "TOP_HOLDER_CONCENTRATION",
    "TOP10_HOLDER_CONCENTRATION",
    "INSIDER_NETWORKS_DETECTED",
    "TOKEN_METADATA_MUTABLE",
    "RPC_TOP_ACCOUNT_CONCENTRATION",
}


def classify_security_findings(critical_findings, warning_findings):
    """Classify FILTER findings using structured codes, never substring heuristics."""
    critical = [
        str(item).strip()
        for item in (critical_findings or [])
        if str(item).strip()
    ]
    warning_records = [
        _structured_filter_warning(item)
        for item in (warning_findings or [])
        if str(item).strip()
    ]
    gap_records = [
        item for item in warning_records if item["category"] == "GAP"
    ]
    elevated_records = [
        item for item in warning_records if item["category"] == "ELEVATED"
    ]
    critical_codes = (
        ["FILTER_CRITICAL_FINDING"] if critical else []
    )
    gap_codes = [item["code"] for item in gap_records]
    elevated_codes = [item["code"] for item in elevated_records]

    if critical:
        severity = "CRITICAL"
    elif gap_records and elevated_records:
        severity = "ELEVATED_AND_UNVERIFIED"
    elif gap_records:
        severity = "UNVERIFIED"
    elif elevated_records:
        severity = "ELEVATED"
    else:
        severity = "CLEAR"

    conditional_eligible = (
        severity == "ELEVATED"
        and not critical
        and bool(elevated_codes)
        and all(code in _CONDITIONAL_FILTER_CODES for code in elevated_codes)
    )

    return {
        "severity": severity,
        "verification_complete": not gap_records,
        "conditional_eligible": conditional_eligible,
        "critical_findings": critical,
        "critical_codes": critical_codes,
        "elevated_findings": [
            item["message"] for item in elevated_records
        ],
        "elevated_codes": elevated_codes,
        "verification_gaps": [
            item["message"] for item in gap_records
        ],
        "verification_gap_codes": gap_codes,
        "reason_codes": critical_codes + elevated_codes + gap_codes,
        "finding_records": warning_records,
    }


def analyze_token(candidate):

    mint = candidate["mint"]
    symbol = candidate.get("symbol", "UNKNOWN")

    print(f"\n[FILTER] Analyzing {symbol}")
    print(f"Mint: {mint}")

    report = get_rugcheck_report(mint)

    if not isinstance(report, dict):

        return {
            "mint": mint,
            "symbol": symbol,
            "status": "REVIEW",
            "error": "RugCheck report unavailable",
            "checks": {
                "locker_scan_status": None,
                "locker_records_found": False,
                "locker_verified": False,
                "lp_verification": {
                    "available": False,
                    "markets": [],
                    "warnings": [
                        "RugCheck report unavailable"
                    ],
                },
                "token_2022_extensions": {
                    "available": False,
                    "active_extensions": [],
                    "warnings": [
                        "Token extension information unavailable"
                    ],
                    "critical": [],
                },
                "token_2022_onchain": {
                    "available": False,
                    "reason": "RugCheck report unavailable",
                },
                "token_2022_metadata_comparison": {
                    "status": "INCOMPLETE",
                    "fields": {},
                },
                "rpc_holder_data": {
                    "available": False,
                    "reason": "RugCheck report unavailable",
                },
            },
            "reasons": [
                "Unable to verify security report",
                "Locker information unavailable",
                "Independent LP verification unavailable",
                "Token-2022 extensions could not be verified",
                "RPC holder verification unavailable",
            ],
            "security_assessment": classify_security_findings(
                [],
                [
                    "Unable to verify security report",
                    "Locker information unavailable",
                    "Independent LP verification unavailable",
                    "Token-2022 extensions could not be verified",
                    "RPC holder verification unavailable",
                ],
            ),
        }

    reasons = []
    critical = []
    warnings = []

    token = report.get("token") or {}
    metadata = report.get("tokenMeta") or {}
    risks = report.get("risks") or []
    networks = report.get("insiderNetworks") or []

    if not isinstance(token, dict):
        token = {}

    if not isinstance(metadata, dict):
        metadata = {}

    if not isinstance(risks, list):
        risks = []

    if not isinstance(networks, list):
        networks = []

    # 1. Mint authority

    mint_authority = report.get("mintAuthority")

    if "mintAuthority" not in report:
        warnings.append(
            "Mint authority information unavailable"
        )

    elif mint_authority is not None:
        critical.append(
            "Mint authority is still active"
        )

    # 2. Freeze authority

    freeze_authority = report.get("freezeAuthority")

    if "freezeAuthority" not in report:
        warnings.append(
            "Freeze authority information unavailable"
        )

    elif freeze_authority is not None:
        critical.append(
            "Freeze authority is still active"
        )

    # 3. RugCheck normalized risk score

    normalized_score = report.get("score_normalised")

    try:

        normalized_score = float(normalized_score)

        if not math.isfinite(normalized_score):
            normalized_score = None

    except (TypeError, ValueError):

        normalized_score = None

    if normalized_score is None:

        warnings.append(
            "RugCheck normalized score unavailable"
        )

    elif normalized_score > 40:

        critical.append(
            f"RugCheck normalized risk score: {normalized_score}"
        )

    elif normalized_score >= 21:

        warnings.append(
            f"RugCheck moderate risk score: {normalized_score}"
        )

    # 4. RugCheck risk flags

    danger_risks = []
    warning_risks = []

    for risk in risks:

        if not isinstance(risk, dict):
            continue

        name = risk.get("name", "Unknown risk")
        level = str(risk.get("level", "")).lower()

        if level == "danger":
            danger_risks.append(name)

        elif level == "warn":
            warning_risks.append(name)

    if danger_risks:

        critical.append(
            "RugCheck danger risks: " + ", ".join(danger_risks)
        )

    if warning_risks:

        warnings.append(
            "RugCheck warnings: " + ", ".join(warning_risks)
        )

    # 5. RugCheck holder concentration

    holder_data = calculate_holder_concentration(report)

    if not isinstance(holder_data, dict):
        holder_data = {
            "available": False,
            "reason": "Invalid holder concentration response",
        }

    if holder_data.get("available"):

        try:

            top_holder_pct = float(
                holder_data.get("top_holder_pct")
            )

            top10_pct = float(
                holder_data.get("top10_pct")
            )

            if (
                not math.isfinite(top_holder_pct)
                or not math.isfinite(top10_pct)
                or not 0 <= top_holder_pct <= 100
                or not 0 <= top10_pct <= 100
            ):
                raise ValueError(
                    "Invalid holder concentration percentages"
                )

            if top_holder_pct >= MAX_TOP_HOLDER_PCT:

                warnings.append(
                    f"Top holder concentration: {top_holder_pct}%"
                )

            if top10_pct >= CRITICAL_TOP10_PCT:

                critical.append(
                    f"Top 10 holders concentration: {top10_pct}%"
                )

            elif top10_pct >= MAX_TOP10_HOLDERS_PCT:

                warnings.append(
                    f"Top 10 holders concentration: {top10_pct}%"
                )

        except (TypeError, ValueError):

            warnings.append(
                "RugCheck holder concentration data is invalid"
            )

            holder_data["available"] = False

    else:

        warnings.append(
            holder_data.get(
                "reason",
                "RugCheck holder concentration unavailable",
            )
        )

    # 6. Insider networks

    insider_details = [
        network
        for network in networks
        if isinstance(network, dict)
    ]

    if insider_details:

        network_types = sorted({
            str(network.get("type", "unknown"))
            for network in insider_details
        })

        warnings.append(
            "Insider networks detected: " + ", ".join(network_types)
        )

    # 6B. RugCheck insider graph analysis

    insider_graph_analysis = analyze_insider_graph(None)

    if insider_details:

        insider_graph = get_rugcheck_insider_graph(mint)

        insider_graph_analysis = analyze_insider_graph(
            insider_graph
        )

        if not insider_graph_analysis.get("analysis_complete"):

            warnings.append(
                "RugCheck insider graph analysis is incomplete: "
                + str(
                    insider_graph_analysis.get("reason")
                    or "Graph validation failed"
                )
            )

        for graph_warning in insider_graph_analysis.get(
            "warnings", []
        ):

            warnings.append(
                "Insider graph: " + graph_warning
            )

    # 7. Metadata mutability

    metadata_mutable = metadata.get("mutable")

    if metadata_mutable is True:

        warnings.append(
            "Token metadata is mutable"
        )

    elif metadata_mutable is None:

        warnings.append(
            "Metadata mutability information unavailable"
        )

    # 8. Liquidity market analysis

    markets = report.get("markets") or []

    if not isinstance(markets, list):
        markets = []

    meaningful_markets = []
    ignored_markets = []

    for index, market in enumerate(markets):

        if not isinstance(market, dict):
            continue

        lp = market.get("lp") or {}

        if not isinstance(lp, dict):
            continue

        try:

            base_usd = float(lp.get("baseUSD") or 0)
            quote_usd = float(lp.get("quoteUSD") or 0)

            if (
                not math.isfinite(base_usd)
                or not math.isfinite(quote_usd)
                or base_usd < 0
                or quote_usd < 0
            ):
                ignored_markets.append(index)
                continue

            market_liquidity = max(base_usd, quote_usd)

            if market_liquidity < MIN_MEANINGFUL_POOL_USD:
                ignored_markets.append(index)
                continue

            pct = lp.get("lpLockedPct")

            if pct is None:

                meaningful_markets.append({
                    "market_type": market.get("marketType"),
                    "pool": market.get("pubkey"),
                    "liquidity_usd": round(market_liquidity, 2),
                    "lp_locked_pct": None,
                })

                continue

            pct = float(pct)

            if (
                not math.isfinite(pct)
                or not 0 <= pct <= 100
            ):

                meaningful_markets.append({
                    "market_type": market.get("marketType"),
                    "pool": market.get("pubkey"),
                    "liquidity_usd": round(market_liquidity, 2),
                    "lp_locked_pct": None,
                })

                continue

            meaningful_markets.append({
                "market_type": market.get("marketType"),
                "pool": market.get("pubkey"),
                "liquidity_usd": round(market_liquidity, 2),
                "lp_locked_pct": round(pct, 2),
            })

        except (TypeError, ValueError):

            ignored_markets.append(index)

    known_lp_percentages = [
        market["lp_locked_pct"]
        for market in meaningful_markets
        if market["lp_locked_pct"] is not None
    ]

    if not meaningful_markets:

        min_lp_locked = None

        warnings.append(
            "No meaningful liquidity market verified"
        )

    elif len(known_lp_percentages) != len(meaningful_markets):

        min_lp_locked = (
            min(known_lp_percentages)
            if known_lp_percentages
            else None
        )

        warnings.append(
            "LP lock information incomplete in meaningful markets"
        )

    else:

        min_lp_locked = min(known_lp_percentages)

        if min_lp_locked < MIN_LP_LOCKED_PCT:

            warnings.append(
                f"Low LP locked percentage in meaningful markets: "
                f"{min_lp_locked}%"
            )

    # 8B. RugCheck locker information

    locker_scan_status = report.get("lockerScanStatus")

    lockers = report.get("lockers")
    locker_owners = report.get("lockerOwners")

    if not isinstance(lockers, dict):
        lockers = {}

    if not isinstance(locker_owners, dict):
        locker_owners = {}

    locker_records_found = bool(lockers)
    locker_verified = False

    if locker_records_found:

        warnings.append(
            "Locker records found, but lock validity and expiry "
            "have not been independently verified"
        )

    else:

        market_reports_lp_lock = any(
            market["lp_locked_pct"] is not None
            and market["lp_locked_pct"] > 0
            for market in meaningful_markets
        )

        if market_reports_lp_lock:

            warnings.append(
                "LP lock reported by market data, "
                "but no independent locker records were found"
            )

        else:

            warnings.append(
                "No independent locker records or verified LP lock found"
            )

    # 8C. Independent LP verification

    lp_verification = verify_liquidity_markets(
        mint,
        markets,
    )

    for warning in lp_verification.get("warnings", []):

        warnings.append(
            f"Independent LP verification: {warning}"
        )

    for finding in lp_verification.get("critical", []):

        critical.append(
            f"Independent LP verification: {finding}"
        )

    # 9. Token-2022 extension security analysis

    token_2022_data = analyze_token_2022_extensions(report)

    warnings.extend(
        token_2022_data.get("warnings", [])
    )

    if token_2022_data.get("available"):

        critical.extend(
            token_2022_data.get("critical", [])
        )

    # 9B. Independent Token-2022 metadata verification

    token_program = report.get("tokenProgram")

    if token_program == TOKEN_2022_PROGRAM:

        onchain_token_2022 = get_onchain_token_2022_extensions(mint)

        metadata_comparison = compare_token_2022_metadata(
            report,
            onchain_token_2022,
            mint,
        )

        if onchain_token_2022.get("unknown_extensions"):

            warnings.append(
                "Unknown Token-2022 extensions detected "
                "by the independent on-chain reader"
            )

        comparison_status = metadata_comparison.get("status")

        if comparison_status == "MISMATCH":

            warnings.append(
                "Token-2022 metadata discrepancy detected "
                "between RugCheck and Solana RPC"
            )

        elif comparison_status == "INCOMPLETE":

            warnings.append(
                "Token-2022 metadata comparison incomplete"
            )

    elif token_program is None:

        onchain_token_2022 = {
            "available": False,
            "reason": "Token program information unavailable",
        }

        metadata_comparison = {
            "status": "INCOMPLETE",
            "fields": {},
        }

        warnings.append(
            "Token program unavailable; "
            "independent metadata verification incomplete"
        )

    else:

        onchain_token_2022 = {
            "available": True,
            "applicable": False,
            "account_owner": token_program,
        }

        metadata_comparison = {
            "status": "NOT_APPLICABLE",
            "fields": {},
        }

    # 10. Independent Solana RPC holder verification.
    # Exclude only pool PDAs and vault token accounts proven by on-chain
    # protocol verification; never guess wallet addresses from labels.
    holder_exclusions = collect_verified_pool_vault_exclusions(
        lp_verification
    )
    rpc_holders = get_rpc_holder_data(
        mint,
        excluded_accounts=holder_exclusions["vault_accounts"],
        excluded_authorities=holder_exclusions["pool_authorities"],
    )

    if not isinstance(rpc_holders, dict):

        rpc_holders = {
            "available": False,
            "reason": "Invalid RPC holder response",
        }

    rpc_account_concentration = {
        "available": False,
        "top1_account_pct": None,
    }

    rpc_authority_concentration = {
        "available": False,
        "top1_authority_pct": None,
        "top20_authorities_pct": None,
    }

    if not rpc_holders.get("available"):

        warnings.append(
            rpc_holders.get(
                "reason",
                "RPC holder information unavailable",
            )
        )

    else:

        # 10A. RPC account concentration

        try:

            rpc_top1_account = float(
                rpc_holders.get("top1_account_pct")
            )

            if (
                not math.isfinite(rpc_top1_account)
                or not 0 <= rpc_top1_account <= 100
            ):
                raise ValueError(
                    "Invalid RPC top account percentage"
                )

            rpc_account_concentration = {
                "available": True,
                "top1_account_pct": round(
                    rpc_top1_account, 4
                ),
            }

            if rpc_top1_account >= MAX_TOP_HOLDER_PCT:

                warnings.append(
                    "Independent RPC top account concentration: "
                    f"{rpc_top1_account:.2f}%"
                )

        except (TypeError, ValueError):

            warnings.append(
                "Independent RPC account concentration unavailable "
                "or invalid"
            )

        # 10B. RPC authority concentration

        if not rpc_holders.get("authority_analysis_available"):

            warnings.append(
                "RPC authority concentration analysis unavailable: "
                + str(
                    rpc_holders.get(
                        "authority_analysis_reason",
                        "Authority verification incomplete",
                    )
                )
            )

        else:

            try:

                top1_authority_pct = float(
                    rpc_holders.get("top1_authority_pct")
                )

                top20_authorities_pct = float(
                    rpc_holders.get("top20_authorities_pct")
                )

                if (
                    not math.isfinite(top1_authority_pct)
                    or not math.isfinite(top20_authorities_pct)
                    or not 0 <= top1_authority_pct <= 100
                    or not 0 <= top20_authorities_pct <= 100
                    or top1_authority_pct > top20_authorities_pct + 0.01
                ):

                    raise ValueError(
                        "Invalid RPC authority concentration percentages"
                    )

                rpc_authority_concentration = {
                    "available": True,
                    "top1_authority_pct": round(
                        top1_authority_pct, 4
                    ),
                    "top20_authorities_pct": round(
                        top20_authorities_pct, 4
                    ),
                }

                if top1_authority_pct >= MAX_TOP_HOLDER_PCT:

                    warnings.append(
                        "High token concentration under one authority: "
                        f"{top1_authority_pct:.2f}%"
                    )

                if top20_authorities_pct >= CRITICAL_TOP10_PCT:

                    critical.append(
                        "Critical concentration among authorities "
                        "represented in the largest 20 token accounts: "
                        f"{top20_authorities_pct:.2f}%"
                    )

                elif top20_authorities_pct >= MAX_TOP10_HOLDERS_PCT:

                    warnings.append(
                        "High concentration among authorities "
                        "represented in the largest 20 token accounts: "
                        f"{top20_authorities_pct:.2f}%"
                    )

            except (TypeError, ValueError):

                warnings.append(
                    "RPC authority concentration data is invalid"
                )

                rpc_authority_concentration = {
                    "available": False,
                    "top1_authority_pct": None,
                    "top20_authorities_pct": None,
                    "reason": "Invalid authority concentration percentages",
                }

    # ------------------------------------------------------------
    # 10C. AUTHORITY TRANSACTION HISTORY
    # ------------------------------------------------------------

    authority_transaction_analysis = (
        analyze_top_authority_histories(rpc_holders)
    )

    if (
        rpc_holders.get("available")
        and rpc_holders.get("authority_analysis_available")
        and not authority_transaction_analysis.get("analysis_complete")
    ):

        warnings.append(
            "Authority transaction history analysis is incomplete: "
            + str(
                authority_transaction_analysis.get("reason")
                or "One or more authority histories could not be fully analyzed"
            )
        )

        for warning in authority_transaction_analysis.get("warnings", []):

            warnings.append(
                f"Authority history: {warning}"
            )

    # ------------------------------------------------------------
# 11. CREATOR HISTORY
# ------------------------------------------------------------
    creator = report.get("creator")
    creator_tokens = report.get("creatorTokens")

    creator_history = analyze_creator_history(
        creator,
        creator_tokens,
    )

    # Integrate creator history warnings

    for warning in creator_history.get("warnings", []):

        warnings.append(
            f"Creator history: {warning}"
        )

    # 12. Final classification

    if critical:

        status = "REJECTED"
        reasons.extend(critical)

    elif warnings:

        status = "REVIEW"
        reasons.extend(warnings)

    else:

        status = "PASSED"

    # 13. Final result
    security_assessment = classify_security_findings(
        critical,
        warnings,
    )

    return {
        "mint": mint,
        "symbol": symbol,
        "name": candidate.get("name"),
        "strategy": candidate.get("strategy"),
        "strategy_version": candidate.get("strategy_version"),
        "strategies": candidate.get("strategies", []),
        "scout_score": candidate.get("score"),
        "rugcheck_score_normalised": normalized_score,
        "status": status,
        "checks": {
            "mint_authority_active": (
                mint_authority is not None
                if "mintAuthority" in report
                else None
            ),
            "freeze_authority_active": (
                freeze_authority is not None
                if "freezeAuthority" in report
                else None
            ),
            "holder_concentration": holder_data,
            "rpc_holder_data": rpc_holders,
            "pool_vault_holder_exclusions": holder_exclusions,
            "rpc_account_concentration": rpc_account_concentration,
            "rpc_authority_concentration": rpc_authority_concentration,
            "authority_transaction_analysis": authority_transaction_analysis,
            "insider_networks_detected": len(insider_details),
            "insider_network_details": insider_details,
            "insider_graph_analysis": insider_graph_analysis,
            "metadata_mutable": metadata_mutable,
            "lp_locked_min_pct": min_lp_locked,
            "lp_markets_analyzed": meaningful_markets,
            "lp_markets_ignored": ignored_markets,
            "locker_scan_status": locker_scan_status,
            "locker_records_found": locker_records_found,
            "locker_verified": locker_verified,
            "lockers": lockers,
            "locker_owners": locker_owners,
            "lp_verification": lp_verification,
            "rugcheck_risks": risks,
            "creator": creator,
            "creator_tokens": creator_tokens,
            "creator_history_analysis": creator_history,
            "token_program": token_program,
            "token_2022_extensions": token_2022_data,
            "token_2022_onchain": onchain_token_2022,
            "token_2022_metadata_comparison": metadata_comparison,
        },
        "reasons": reasons,
        "reason_codes": security_assessment["reason_codes"],
        "security_assessment": security_assessment,
    }

# ============================================================
# FILTER MAIN
# ============================================================

def _preserve_candidate_strategy_identity(result, candidate):
    """Conserva la identidad del candidato incluso ante errores de FILTER."""
    if not isinstance(result, dict) or not isinstance(candidate, dict):
        return result

    for field in ("strategy", "strategy_version", "strategies"):
        if field in candidate:
            result[field] = candidate[field]

    return result


def main():

    print("=" * 60)
    print("GAT | FILTER MODULE")
    print("Mode: SECURITY ANALYSIS ONLY")
    print("Trading execution: DISABLED")
    print("=" * 60)

    # Clear previous cycle security results
    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    with OUTPUT_FILE.open("w", encoding="utf-8") as file:
        json.dump([], file)

    # Load one validated policy snapshot per FILTER cycle. Invalid policy state
    # blocks the cycle; FILTER never falls back to weaker static thresholds.
    try:
        from agents import adaptive_policy

        policy_document = adaptive_policy.load_policy(
            settings.ADAPTIVE_POLICY_FILE
        )
        active_policy = policy_document["active_policy"]
        active_policy_version = policy_document["active_version"]
        filter_policy_snapshot = {
            key: active_policy[key]
            for key in (
                "max_top_holder_pct",
                "max_top10_holders_pct",
                "critical_top10_pct",
                "min_lp_locked_pct",
                "min_meaningful_pool_usd",
            )
        }
        global MAX_TOP_HOLDER_PCT
        global MAX_TOP10_HOLDERS_PCT
        global CRITICAL_TOP10_PCT
        global MIN_LP_LOCKED_PCT
        global MIN_MEANINGFUL_POOL_USD

        MAX_TOP_HOLDER_PCT = active_policy["max_top_holder_pct"]
        MAX_TOP10_HOLDERS_PCT = active_policy["max_top10_holders_pct"]
        CRITICAL_TOP10_PCT = active_policy["critical_top10_pct"]
        MIN_LP_LOCKED_PCT = active_policy["min_lp_locked_pct"]
        MIN_MEANINGFUL_POOL_USD = active_policy["min_meaningful_pool_usd"]
        print(
            "[FILTER POLICY] "
            f"version={active_policy_version}; "
            f"top1={MAX_TOP_HOLDER_PCT:g}%; "
            f"top10={MAX_TOP10_HOLDERS_PCT:g}%; "
            f"critical={CRITICAL_TOP10_PCT:g}%; "
            f"lp_locked={MIN_LP_LOCKED_PCT:g}%; "
            f"pool_usd={MIN_MEANINGFUL_POOL_USD:g}"
        )
    except Exception as exc:
        print(
            "[FILTER POLICY ERROR] Active policy unavailable; "
            f"cycle blocked ({type(exc).__name__})."
        )
        return

    if not INPUT_FILE.exists():

        print("\nCandidates file not found.")
        print("Run SCOUT first: python agents/scout.py")
        return

    try:

        with INPUT_FILE.open("r", encoding="utf-8") as file:
            candidates = json.load(file)

    except (OSError, json.JSONDecodeError) as exc:

        print(
            f"[FILTER ERROR] Cannot read candidates: {exc}"
        )

        return

    if not isinstance(candidates, list):

        print(
            "[FILTER ERROR] Candidates file must contain a JSON list"
        )

        return

    if not candidates:

        print("\nNo qualified candidates to analyze.")
        return


    global _rpc_http_requests
    global _rpc_budget_exhausted
    global _last_rpc_request_time

    _rpc_http_requests = 0
    _rpc_budget_exhausted = False
    _last_rpc_request_time = 0.0

    results = []

    for index, candidate in enumerate(candidates, start=1):

        print(
            f"\n[FILTER] Candidate {index}/{len(candidates)}"
        )

        try:

            if not isinstance(candidate, dict):
                raise ValueError("Invalid candidate format")

            if not candidate.get("mint"):
                raise ValueError("Candidate mint is missing")

            result = analyze_token(candidate)

        except Exception as exc:

            print(
                f"[FILTER ERROR] Candidate failed: {exc}"
            )

            result = {
                "mint": (
                    candidate.get("mint")
                    if isinstance(candidate, dict)
                    else None
                ),
                "symbol": (
                    candidate.get("symbol", "UNKNOWN")
                    if isinstance(candidate, dict)
                    else "UNKNOWN"
                ),
                "status": "REVIEW",
                "error": str(exc),
                "reasons": [
                    "Unexpected analysis error",
                    str(exc),
                ],
                "security_assessment": classify_security_findings(
                    [],
                    ["Unexpected analysis error"],
                ),
                "checks": {
                    "locker_verified": False,
                    "lp_verification": {
                        "available": False,
                        "markets": [],
                        "warnings": [
                            "Unexpected analysis error"
                        ],
                    },
                },
            }

        result = _preserve_candidate_strategy_identity(
            result,
            candidate,
        )
        result["filter_policy_version"] = active_policy_version
        result["filter_policy_snapshot"] = dict(filter_policy_snapshot)
        results.append(result)

        print(f"Status: {result['status']}")

        for reason in result.get("reasons", []):
            print(f"  - {reason}")

        time.sleep(DELAY_SECONDS)

    OUTPUT_FILE.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    with OUTPUT_FILE.open("w", encoding="utf-8") as file:

        json.dump(
            results,
            file,
            indent=2,
            ensure_ascii=False,
        )

    passed = sum(
        r["status"] == "PASSED"
        for r in results
    )

    review = sum(
        r["status"] == "REVIEW"
        for r in results
    )

    rejected = sum(
        r["status"] == "REJECTED"
        for r in results
    )

    print("\n" + "=" * 60)
    print("FILTER SUMMARY")
    print("=" * 60)

    print(f"Analyzed: {len(results)}")
    print(f"PASSED: {passed}")
    print(f"REVIEW: {review}")
    print(f"REJECTED: {rejected}")

    severity_counts = {}
    reason_code_counts = {}
    for item in results:
        assessment = item.get("security_assessment")
        if not isinstance(assessment, dict):
            continue
        severity = assessment.get("severity", "UNKNOWN")
        severity_counts[severity] = severity_counts.get(severity, 0) + 1
        for code in assessment.get("reason_codes", []):
            if isinstance(code, str) and code:
                reason_code_counts[code] = reason_code_counts.get(code, 0) + 1

    print(f"SEVERITY_COUNTS: {json.dumps(severity_counts, sort_keys=True)}")
    print(f"REASON_CODE_COUNTS: {json.dumps(reason_code_counts, sort_keys=True)}")
    print(
        f"RPC HTTP requests: "
        f"{_rpc_http_requests}/{RPC_MAX_HTTP_REQUESTS}"
    )
    print(
        f"RPC budget exhausted: "
        f"{_rpc_budget_exhausted}"
    )
    print(f"Results saved: {OUTPUT_FILE}")
    print("Trading execution: DISABLED")


if __name__ == "__main__":
    main()
