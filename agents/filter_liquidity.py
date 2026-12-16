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

