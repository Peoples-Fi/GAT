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

