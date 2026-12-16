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

