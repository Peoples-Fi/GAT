

import hashlib
import base64
from pathlib import Path

import requests



# ============================================================
# CONFIGURATION
# ============================================================


from config import settings

ROOT = settings.ROOT

SOLANA_RPC = settings.SOLANA_RPC_URL
TIMEOUT = settings.LP_VERIFIER_TIMEOUT

PUMPSWAP_PROGRAM_ID = (
    "pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA"
)

RAYDIUM_CLMM_PROGRAM_ID = (
    "CAMMCzo5YL8w4VFF8KVHrK22GGUsp5VTaW7grrKgrWqK"
)

RAYDIUM_LOCK_PROGRAM_ID = (
    "LockrWmn6K5twhz3y9w1dQERbmgSaRkfnTeTKbpofwE"
)

METEORA_DLMM_PROGRAM_ID = (
    "LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo"
)

METEORA_DAMM_V1_PROGRAM_ID = (
    "Eo7WjKq67rjJQSZxS6z3YkapzY3eMj6Xy8X5EQVn5UaB"
)

METEORA_DAMM_V2_PROGRAM_ID = (
    "cpamdpZCGKUy5JxQXB4dcpGPiikHawvSWAd6mEn1sGG"
)

SYSTEM_PROGRAM_ID = "11111111111111111111111111111111"

TOKEN_PROGRAM_ID = (
    "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
)

TOKEN_2022_PROGRAM_ID = (
    "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
)


# ============================================================
# SOLANA RPC
# ============================================================

def rpc_call(method, params):

    if not SOLANA_RPC:
        raise RuntimeError("SOLANA_RPC_URL not configured")

    from agents.solana_rpc import request_with_shared_limit

    try:
        response = request_with_shared_limit(
            requests.post,
            SOLANA_RPC,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": method,
                "params": params,
            },
            timeout=TIMEOUT,
            module="lp_verifier",
            min_interval_seconds=settings.RPC_MIN_INTERVAL_SECONDS,
        )
    except requests.RequestException:
        # Requests exceptions may contain the full URL, including api-key.
        raise RuntimeError("Solana RPC transport failure") from None

    status = getattr(response, "status_code", None)
    if not isinstance(status, int) or isinstance(status, bool):
        raise RuntimeError("Solana RPC returned an invalid HTTP status")
    if status >= 400:
        raise RuntimeError(f"Solana RPC HTTP status {status}")

    try:
        payload = response.json()
    except ValueError:
        raise RuntimeError("Solana RPC returned invalid JSON") from None

    if not isinstance(payload, dict):
        raise RuntimeError("Solana RPC returned a non-object response")
    if payload.get("error") is not None:
        raise RuntimeError("Solana RPC error response")

    return payload.get("result")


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


# ============================================================
# GENERAL HELPERS
# ============================================================

def decode_account_data(account):

    if not isinstance(account, dict):
        raise ValueError("Invalid account information")

    encoded = account.get("data")

    if not isinstance(encoded, list) or not encoded:
        raise ValueError("Account data unavailable")

    return base64.b64decode(encoded[0])


def get_anchor_discriminator(account_name):

    digest = hashlib.sha256(
        f"account:{account_name}".encode("utf-8")
    ).digest()

    return digest[:8]


def read_pubkey(data, offset):

    end = offset + 32

    if end > len(data):
        raise ValueError("Incomplete public key")

    return base58_encode(data[offset:end])


def base58_encode(data):

    alphabet = (
        "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
    )

    leading_zeros = len(data) - len(data.lstrip(b"\x00"))

    number = int.from_bytes(data, "big")

    encoded = ""

    while number > 0:
        number, remainder = divmod(number, 58)
        encoded = alphabet[remainder] + encoded

    return "1" * leading_zeros + encoded


def empty_result(protocol, pool):

    return {
        "protocol": protocol,
        "pool": pool,
        "available": False,
        "pool_verified": False,
        "pair_verified": False,
        "lp_mint_verified": False,
        "lock_verified": False,
        "status": "UNVERIFIED",
        "warnings": [],
    }


# ============================================================
# PUMPSWAP POOL DECODER
# ============================================================

def decode_pumpswap_pool(data):

    """
    Decodes the official PumpSwap Pool account layout.

    Anchor discriminator: 8 bytes
    pool_bump:             1 byte
    index:                 2 bytes
    creator:              32 bytes
    base_mint:            32 bytes
    quote_mint:           32 bytes
    lp_mint:              32 bytes
    pool_base_account:    32 bytes
    pool_quote_account:   32 bytes
    lp_supply:             8 bytes
    """

    if len(data) < 211:
        raise ValueError("PumpSwap pool account is too short")

    expected = get_anchor_discriminator("Pool")

    if data[:8] != expected:
        raise ValueError("Invalid PumpSwap Pool discriminator")

    offset = 8

    pool_bump = data[offset]
    offset += 1

    index = int.from_bytes(
        data[offset:offset + 2],
        "little",
    )
    offset += 2

    creator = read_pubkey(data, offset)
    offset += 32

    base_mint = read_pubkey(data, offset)
    offset += 32

    quote_mint = read_pubkey(data, offset)
    offset += 32

    lp_mint = read_pubkey(data, offset)
    offset += 32

    pool_base_account = read_pubkey(data, offset)
    offset += 32

    pool_quote_account = read_pubkey(data, offset)
    offset += 32

    lp_supply = int.from_bytes(
        data[offset:offset + 8],
        "little",
    )

    return {
        "pool_bump": pool_bump,
        "index": index,
        "creator": creator,
        "base_mint": base_mint,
        "quote_mint": quote_mint,
        "lp_mint": lp_mint,
        "pool_base_account": pool_base_account,
        "pool_quote_account": pool_quote_account,
        "lp_supply": lp_supply,
    }


# ============================================================
# PUMPSWAP VERIFIER
# ============================================================

def verify_pumpswap_pool(token_mint, pool_address, reported_lp_mint):

    result = empty_result("PUMPSWAP", pool_address)

    try:

        pool_account = get_account_info(pool_address)

        if not pool_account:
            raise ValueError("PumpSwap pool account not found")

        owner = pool_account.get("owner")

        if owner != PUMPSWAP_PROGRAM_ID:
            raise ValueError("Pool owner does not match PumpSwap")

        data = decode_account_data(pool_account)

        pool = decode_pumpswap_pool(data)

        result["pool_verified"] = True

        # Verify that the analyzed token belongs to this pool.

        if token_mint not in (
            pool["base_mint"],
            pool["quote_mint"],
        ):
            raise ValueError(
                "Analyzed token does not match pool base/quote mint"
            )

        result["pair_verified"] = True

        # Verify the LP mint reported by the market source.

        if reported_lp_mint != pool["lp_mint"]:
            raise ValueError(
                "Reported LP mint does not match on-chain pool LP mint"
            )

        result["lp_mint_verified"] = True

        # Verify the LP mint account itself.

        lp_account = get_account_info(pool["lp_mint"])

        if not lp_account:
            raise ValueError("LP mint account not found")

        lp_owner = lp_account.get("owner")

        if lp_owner not in (
            TOKEN_PROGRAM_ID,
            TOKEN_2022_PROGRAM_ID,
        ):
            raise ValueError("LP mint has an unexpected token program")

        supply_info = get_token_supply(pool["lp_mint"])

        if not isinstance(supply_info, dict):
            raise ValueError("LP mint supply unavailable")

        current_supply = int(supply_info["amount"])
        original_supply = int(pool["lp_supply"])

        if original_supply <= 0:
            raise ValueError("Pool original LP supply is zero")

        if current_supply > original_supply:
            raise ValueError(
                "Current LP supply exceeds pool recorded LP supply"
            )

        burned_amount = original_supply - current_supply

        burned_pct = (
            burned_amount / original_supply
        ) * 100

        result.update({
            "available": True,
            "status": (
                "BURNED"
                if current_supply == 0
                else (
                    "PARTIALLY_BURNED"
                    if burned_amount > 0
                    else "CIRCULATING"
                )
            ),
            "lp_owner": lp_owner,
            "lp_mint": pool["lp_mint"],
            "base_mint": pool["base_mint"],
            "quote_mint": pool["quote_mint"],
            "original_lp_supply": original_supply,
            "current_lp_supply": current_supply,
            "burned_lp_amount": burned_amount,
            "burned_lp_pct": round(burned_pct, 4),
            "decimals": int(supply_info["decimals"]),
            "lock_verified": False,
            "pool_data": pool,
        })

        if current_supply == 0:

            result["warnings"].append(
                "LP mint supply is zero. This indicates no "
                "outstanding LP tokens, not an independently "
                "verified liquidity lock."
            )

        elif burned_amount > 0:

            result["warnings"].append(
                "Some LP supply has been burned, but outstanding "
                "LP tokens may still be withdrawable."
            )

        else:

            result["warnings"].append(
                "LP supply remains outstanding. No lock has "
                "been independently verified."
            )

    except Exception as exc:

        result["warnings"].append(str(exc))

    return result


# ============================================================
# RAYDIUM CLMM VERIFIER
# ============================================================

def verify_raydium_clmm_pool(token_mint, pool_address):

    result = empty_result("RAYDIUM_CLMM", pool_address)

    try:

        account = get_account_info(pool_address)

        if not account:
            raise ValueError("Raydium CLMM pool not found")

        owner = account.get("owner")

        if owner != RAYDIUM_CLMM_PROGRAM_ID:
            raise ValueError(
                "Pool owner does not match official Raydium CLMM"
            )

        result.update({
            "available": True,
            "pool_verified": True,
            "status": "POOL_OWNER_VERIFIED_LOCK_UNVERIFIED",
            "program_owner": owner,
            "lock_program": RAYDIUM_LOCK_PROGRAM_ID,
            "lock_verified": False,
        })

        result["warnings"].append(
            "Raydium CLMM position NFT, PersonalPositionState "
            "and Burn & Earn custody have not yet been decoded. "
            "Liquidity lock remains UNVERIFIED."
        )

    except Exception as exc:

        result["warnings"].append(str(exc))

    return result


# ============================================================
# METEORA VERIFIER
# ============================================================

def verify_meteora_pool(token_mint, pool_address, protocol):

    result = empty_result(protocol, pool_address)

    program_ids = {
        "METEORA_DLMM": METEORA_DLMM_PROGRAM_ID,
        "METEORA_DAMM_V1": METEORA_DAMM_V1_PROGRAM_ID,
        "METEORA_DAMM_V2": METEORA_DAMM_V2_PROGRAM_ID,
    }

    expected_owner = program_ids.get(protocol)

    if not expected_owner:
        result["warnings"].append(
            "Unknown Meteora protocol type"
        )
        return result

    try:

        account = get_account_info(pool_address)

        if not account:
            raise ValueError("Meteora pool account not found")

        owner = account.get("owner")

        if owner != expected_owner:
            raise ValueError(
                "Pool owner does not match expected Meteora program"
            )

        result.update({
            "available": True,
            "pool_verified": True,
            "status": "POOL_OWNER_VERIFIED_LOCK_UNVERIFIED",
            "program_owner": owner,
            "lock_verified": False,
        })

        result["warnings"].append(
            "Meteora position, liquidity shares and lock/vesting "
            "state have not yet been independently decoded. "
            "Liquidity lock remains UNVERIFIED."
        )

    except Exception as exc:

        result["warnings"].append(str(exc))

    return result


# ============================================================
# MARKET DISPATCHER
# ============================================================

def verify_liquidity_markets(token_mint, markets):

    results = []

    warnings = []

    if not isinstance(markets, list):

        return {
            "available": False,
            "markets": [],
            "warnings": [
                "Market information unavailable for LP verification"
            ],
        }

    for market in markets:

        if not isinstance(market, dict):
            continue

        pool_address = market.get("pubkey")

        if not pool_address:
            continue

        market_type = str(
            market.get("marketType", "")
        ).lower()

        lp_mint = market.get("lpMint")

        # Ignore placeholder addresses.

        if lp_mint == SYSTEM_PROGRAM_ID:
            lp_mint = None

        if market_type == "pump_fun_amm":

            if not lp_mint:

                item = empty_result(
                    "PUMPSWAP",
                    pool_address,
                )

                item["warnings"].append(
                    "PumpSwap LP mint unavailable"
                )

            else:

                item = verify_pumpswap_pool(
                    token_mint,
                    pool_address,
                    lp_mint,
                )

        elif market_type == "raydium_clmm":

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
            "meteora_dammv2",
        ):

            item = verify_meteora_pool(
                token_mint,
                pool_address,
                "METEORA_DAMM_V2",
            )

        elif market_type in (
            "meteora_damm",
            "meteora_damm_v1",
        ):

            item = verify_meteora_pool(
                token_mint,
                pool_address,
                "METEORA_DAMM_V1",
            )

        else:

            item = empty_result(
                market_type or "UNKNOWN",
                pool_address,
            )

            item["warnings"].append(
                "No independent verifier implemented for this market type"
            )

        item["market_type"] = market_type

        item["reported_lp_mint"] = lp_mint

        results.append(item)

        for warning in item["warnings"]:

            warnings.append(
                f"{pool_address}: {warning}"
            )

    return {
        "available": bool(results),
        "markets": results,
        "warnings": warnings,
    }