
import pytest

from agents import filter as filter_agent


TOKEN_PROGRAM = filter_agent.TOKEN_PROGRAM


def make_meteora_position_v2():

    data = bytearray(
        filter_agent.METEORA_POSITION_V2_MIN_SIZE
    )

    data[:8] = (
        filter_agent.METEORA_POSITION_V2_DISCRIMINATOR
    )

    data[
        filter_agent.METEORA_POSITION_LB_PAIR_OFFSET:
        filter_agent.METEORA_POSITION_LB_PAIR_OFFSET + 32
    ] = bytes([1]) * 32

    data[
        filter_agent.METEORA_POSITION_OWNER_OFFSET:
        filter_agent.METEORA_POSITION_OWNER_OFFSET + 32
    ] = bytes([2]) * 32

    data[
        filter_agent.METEORA_POSITION_SHARES_OFFSET:
        filter_agent.METEORA_POSITION_SHARES_OFFSET + 16
    ] = (100).to_bytes(16, "little")

    data[
        filter_agent.METEORA_POSITION_LOWER_BIN_OFFSET:
        filter_agent.METEORA_POSITION_LOWER_BIN_OFFSET + 4
    ] = (-10).to_bytes(4, "little", signed=True)

    data[
        filter_agent.METEORA_POSITION_UPPER_BIN_OFFSET:
        filter_agent.METEORA_POSITION_UPPER_BIN_OFFSET + 4
    ] = (10).to_bytes(4, "little", signed=True)

    data[
        filter_agent.METEORA_POSITION_LOCK_OFFSET:
        filter_agent.METEORA_POSITION_LOCK_OFFSET + 8
    ] = (123456).to_bytes(8, "little")

    data[
        filter_agent.METEORA_POSITION_SUBJECTED_LOCK_OFFSET
    ] = 1

    return bytes(data)


def make_meteora_pool_data(protocol):
    layouts = {
        "METEORA_DLMM": (
            filter_agent.METEORA_DLMM_LB_PAIR_DISCRIMINATOR,
            filter_agent.METEORA_DLMM_TOKEN_X_MINT_OFFSET,
            filter_agent.METEORA_DLMM_TOKEN_Y_MINT_OFFSET,
        ),
        "METEORA_DAMM_V2": (
            filter_agent.METEORA_DAMM_V2_POOL_DISCRIMINATOR,
            filter_agent.METEORA_DAMM_V2_TOKEN_A_MINT_OFFSET,
            filter_agent.METEORA_DAMM_V2_TOKEN_B_MINT_OFFSET,
        ),
    }

    discriminator, token_a_offset, token_b_offset = (
        layouts[protocol]
    )

    data = bytearray(
        max(token_a_offset, token_b_offset) + 32
    )

    data[:8] = discriminator

    data[token_a_offset:token_a_offset + 32] = (
        bytes([1]) * 32
    )

    data[token_b_offset:token_b_offset + 32] = (
        bytes([2]) * 32
    )

    return bytes(data)

def make_raydium_clmm_pool_data(
    token_mint_0=None,
    token_mint_1=None,
):
    data = bytearray(237)

    data[:8] = (
        filter_agent.RAYDIUM_CLMM_POOL_DISCRIMINATOR
    )

    if token_mint_0 is not None:
        data[73:105] = token_mint_0

    if token_mint_1 is not None:
        data[105:137] = token_mint_1

    return bytes(data)


def make_raydium_locked_clmm_position_data():

    data = bytearray(241)

    data[:8] = bytes([
        52, 23, 5, 7, 170, 90, 108, 213
    ])

    data[8] = 7
    data[9:41] = bytes([1]) * 32
    data[41:73] = bytes([2]) * 32
    data[73:105] = bytes([3]) * 32
    data[105:137] = bytes([4]) * 32
    data[137:169] = bytes([5]) * 32
    data[169:177] = (123).to_bytes(
        8,
        byteorder="little",
    )

    return bytes(data)

@pytest.mark.parametrize(
    "protocol",
    [
        "METEORA_DLMM",
        "METEORA_DAMM_V2",
    ],
)

def test_decode_meteora_pool_mints(protocol):

    data = make_meteora_pool_data(protocol)

    result = filter_agent.decode_meteora_pool_mints(
        data,
        protocol,
    )

    assert result["available"] is True
    assert result["protocol"] == protocol

    assert result["token_a_mint"] == (
        "4vJ9JU1bJJE96FWSJKvHsmmFADCg4gpZQff4P3bkLKi"
    )

    assert result["token_b_mint"] == (
        "8qbHbw2BbbTHBW1sbeqakYXVKRQM8Ne7pLK7m6CVfeR"
    )

def test_decode_raydium_clmm_pool_mints():

    mint_0 = bytes([1]) * 32
    mint_1 = bytes([2]) * 32

    data = make_raydium_clmm_pool_data(
        mint_0,
        mint_1,
    )

    result = filter_agent.decode_raydium_clmm_pool_mints(
        data
    )

    assert result["available"] is True
    assert result["protocol"] == "RAYDIUM_CLMM"
    assert result["token_mint_0"] == filter_agent.base58_encode(mint_0)
    assert result["token_mint_1"] == filter_agent.base58_encode(mint_1)


def test_decode_raydium_clmm_rejects_invalid_discriminator():

    data = bytearray(
        make_raydium_clmm_pool_data(
            bytes([1]) * 32,
            bytes([2]) * 32,
        )
    )

    data[0] ^= 0xFF

    with pytest.raises(ValueError, match="discriminator"):
        filter_agent.decode_raydium_clmm_pool_mints(
            bytes(data)
        )


def test_decode_raydium_clmm_rejects_short_data():

    with pytest.raises(ValueError, match="too short"):
        filter_agent.decode_raydium_clmm_pool_mints(
            b"short"
        )


def test_decode_raydium_clmm_rejects_incomplete_data():

    data = bytearray(120)

    data[:8] = (
        filter_agent.RAYDIUM_CLMM_POOL_DISCRIMINATOR
    )

    with pytest.raises(ValueError, match="incomplete"):
        filter_agent.decode_raydium_clmm_pool_mints(
            bytes(data)
        )


def test_decode_raydium_clmm_rejects_non_bytes():

    with pytest.raises(ValueError, match="must be bytes"):
        filter_agent.decode_raydium_clmm_pool_mints(
            "invalid"
        )


def test_decode_raydium_locked_clmm_position():

    data = make_raydium_locked_clmm_position_data()

    result = filter_agent.decode_raydium_locked_clmm_position(
        data
    )

    assert result["available"] is True
    assert result["protocol"] == "RAYDIUM_BURN_AND_EARN_CLMM"
    assert result["bump"] == 7

    assert result["position_owner"] == (
        filter_agent.base58_encode(bytes([1]) * 32)
    )

    assert result["pool_id"] == (
        filter_agent.base58_encode(bytes([2]) * 32)
    )

    assert result["position_id"] == (
        filter_agent.base58_encode(bytes([3]) * 32)
    )

    assert result["locked_nft_account"] == (
        filter_agent.base58_encode(bytes([4]) * 32)
    )

    assert result["fee_nft_mint"] == (
        filter_agent.base58_encode(bytes([5]) * 32)
    )

    assert result["recent_epoch"] == 123


def test_decode_raydium_locked_clmm_rejects_invalid_discriminator():

    data = bytearray(
        make_raydium_locked_clmm_position_data()
    )

    data[0] ^= 0xFF

    with pytest.raises(ValueError, match="discriminator"):
        filter_agent.decode_raydium_locked_clmm_position(
            bytes(data)
        )


def test_decode_raydium_locked_clmm_rejects_incomplete_data():

    with pytest.raises(ValueError, match="incomplete"):
        filter_agent.decode_raydium_locked_clmm_position(
            bytes(200)
        )


def test_decode_raydium_locked_clmm_rejects_non_bytes():

    with pytest.raises(ValueError, match="must be bytes"):
        filter_agent.decode_raydium_locked_clmm_position(
            "invalid"
        )


def make_spl_token_account_data(
    mint=None,
    authority=None,
    amount=1,
    state=1,
):

    data = bytearray(165)

    data[0:32] = mint or bytes([1]) * 32
    data[32:64] = authority or bytes([2]) * 32
    data[64:72] = amount.to_bytes(
        8,
        byteorder="little",
    )
    data[108] = state

    return bytes(data)


def test_decode_spl_token_account():

    mint = bytes([1]) * 32
    authority = bytes([2]) * 32

    data = make_spl_token_account_data(
        mint=mint,
        authority=authority,
        amount=1,
        state=1,
    )

    result = filter_agent.decode_spl_token_account(data)

    assert result["mint"] == filter_agent.base58_encode(mint)
    assert result["authority"] == filter_agent.base58_encode(authority)
    assert result["amount"] == 1
    assert result["state"] == 1
    assert result["initialized"] is True
    assert result["frozen"] is False


def test_decode_spl_token_account_detects_frozen_state():

    data = make_spl_token_account_data(state=2)

    result = filter_agent.decode_spl_token_account(data)

    assert result["frozen"] is True
    assert result["initialized"] is False


def test_decode_spl_token_account_rejects_invalid_size():

    with pytest.raises(ValueError, match="size"):
        filter_agent.decode_spl_token_account(bytes(200))


def test_decode_spl_token_account_rejects_invalid_state():

    data = make_spl_token_account_data(state=0)

    with pytest.raises(ValueError, match="state"):
        filter_agent.decode_spl_token_account(data)


def test_decode_spl_token_account_rejects_non_bytes():

    with pytest.raises(ValueError, match="must be bytes"):
        filter_agent.decode_spl_token_account("invalid")


@pytest.mark.parametrize(
    "protocol",
    [
        "METEORA_DLMM",
        "METEORA_DAMM_V2",
    ],
)

def test_verify_meteora_pool_confirms_token_pair(
    monkeypatch,
    protocol,
):

    data = make_meteora_pool_data(protocol)

    expected_owner = {
        "METEORA_DLMM": filter_agent.METEORA_DLMM_PROGRAM,
        "METEORA_DAMM_V2": filter_agent.METEORA_DAMM_V2_PROGRAM,
    }[protocol]

    monkeypatch.setattr(
        filter_agent,
        "get_account_info",
        lambda address: {"owner": expected_owner},
    )

    monkeypatch.setattr(
        filter_agent,
        "decode_account_data",
        lambda account: data,
    )

    monkeypatch.setattr(
        filter_agent,
        "scan_meteora_dlmm_positions",
        lambda address: {
            "available": True,
            "scan_complete": True,
            "positions_decoded": 0,
            "warnings": [],
        },
    )

    token_mint = (
        "4vJ9JU1bJJE96FWSJKvHsmmFADCg4gpZQff4P3bkLKi"
    )

    result = filter_agent.verify_meteora_pool(
        token_mint,
        "TEST_POOL",
        protocol,
    )

    assert result["available"] is True
    assert result["pool_verified"] is True
    assert result["pair_verified"] is True
    assert result["lock_verified"] is False


@pytest.mark.parametrize(
    "protocol",
    [
        "METEORA_DLMM",
        "METEORA_DAMM_V2",
    ],
)
def test_verify_meteora_pool_rejects_token_pair_mismatch(
    monkeypatch,
    protocol,
):

    data = make_meteora_pool_data(protocol)

    expected_owner = {
        "METEORA_DLMM": filter_agent.METEORA_DLMM_PROGRAM,
        "METEORA_DAMM_V2": filter_agent.METEORA_DAMM_V2_PROGRAM,
    }[protocol]

    monkeypatch.setattr(
        filter_agent,
        "get_account_info",
        lambda address: {"owner": expected_owner},
    )

    monkeypatch.setattr(
        filter_agent,
        "decode_account_data",
        lambda account: data,
    )

    monkeypatch.setattr(
        filter_agent,
        "scan_meteora_dlmm_positions",
        lambda address: pytest.fail(
            "Position scan must not run after pair mismatch"
        ),
    )

    result = filter_agent.verify_meteora_pool(
        "11111111111111111111111111111111",
        "TEST_POOL",
        protocol,
    )

    assert result["pool_verified"] is True
    assert result["pair_verified"] is False
    assert result["status"] == (
        "POOL_OWNER_VERIFIED_TOKEN_PAIR_MISMATCH"
    )


@pytest.mark.parametrize(
    "protocol",
    [
        "METEORA_DLMM",
        "METEORA_DAMM_V2",
    ],
)
def test_verify_meteora_pool_rejects_invalid_discriminator(
    monkeypatch,
    protocol,
):

    expected_owner = {
        "METEORA_DLMM": filter_agent.METEORA_DLMM_PROGRAM,
        "METEORA_DAMM_V2": filter_agent.METEORA_DAMM_V2_PROGRAM,
    }[protocol]

    monkeypatch.setattr(
        filter_agent,
        "get_account_info",
        lambda address: {"owner": expected_owner},
    )

    monkeypatch.setattr(
        filter_agent,
        "decode_account_data",
        lambda account: bytes(300),
    )

    result = filter_agent.verify_meteora_pool(
        "4vJ9JU1bJJE96FWSJKvHsmmFADCg4gpZQff4P3bkLKi",
        "TEST_POOL",
        protocol,
    )

    assert result["pool_verified"] is True
    assert result["pair_verified"] is False
    assert result["status"] == (
        "POOL_OWNER_VERIFIED_PAIR_UNVERIFIED"
    )

def test_verify_raydium_clmm_pool_confirms_token_pair(
    monkeypatch,
):

    token_mint = filter_agent.base58_encode(
        bytes([1]) * 32
    )

    other_mint = filter_agent.base58_encode(
        bytes([2]) * 32
    )

    pool_data = make_raydium_clmm_pool_data(
        bytes([1]) * 32,
        bytes([2]) * 32,
    )

    monkeypatch.setattr(
        filter_agent,
        "get_account_info",
        lambda address: {
            "owner": filter_agent.RAYDIUM_CLMM_PROGRAM
        },
    )

    monkeypatch.setattr(
        filter_agent,
        "decode_account_data",
        lambda account: pool_data,
    )

    result = filter_agent.verify_raydium_clmm_pool(
        token_mint,
        "RaydiumTestPoolAddress",
    )

    assert result["available"] is True
    assert result["pool_verified"] is True
    assert result["pair_verified"] is True

    assert result["token_mint_0"] == token_mint
    assert result["token_mint_1"] == other_mint

    assert result["lock_verified"] is False

    assert result["status"] == (
        "POOL_AND_PAIR_VERIFIED_LOCK_UNVERIFIED"
    )

def test_verify_raydium_clmm_pool_rejects_token_pair_mismatch(
    monkeypatch,
):

    requested_mint = filter_agent.base58_encode(
        bytes([3]) * 32
    )

    mint_0 = bytes([1]) * 32
    mint_1 = bytes([2]) * 32

    pool_data = make_raydium_clmm_pool_data(
        mint_0,
        mint_1,
    )

    monkeypatch.setattr(
        filter_agent,
        "get_account_info",
        lambda address: {
            "owner": filter_agent.RAYDIUM_CLMM_PROGRAM
        },
    )

    monkeypatch.setattr(
        filter_agent,
        "decode_account_data",
        lambda account: pool_data,
    )

    result = filter_agent.verify_raydium_clmm_pool(
        requested_mint,
        "RaydiumTestPoolAddress",
    )

    assert result["available"] is True
    assert result["pool_verified"] is True
    assert result["pair_verified"] is False

    assert result["status"] == (
        "POOL_OWNER_VERIFIED_TOKEN_PAIR_MISMATCH"
    )

    assert result["lock_verified"] is False

def test_verify_raydium_clmm_pool_rejects_wrong_owner(
    monkeypatch,
):

    token_mint = filter_agent.base58_encode(
        bytes([1]) * 32
    )

    monkeypatch.setattr(
        filter_agent,
        "get_account_info",
        lambda address: {
            "owner": "WrongProgram111111111111111111111111111"
        },
    )

    result = filter_agent.verify_raydium_clmm_pool(
        token_mint,
        "RaydiumTestPoolAddress",
    )

    assert result["available"] is False
    assert result["pool_verified"] is False
    assert result["pair_verified"] is False
    assert result["lock_verified"] is False

    assert result["status"] == "UNVERIFIED"

    assert any(
        "owner does not match" in warning.lower()
        for warning in result["warnings"]
    )

def test_verify_raydium_clmm_pool_rejects_invalid_discriminator(
    monkeypatch,
):

    token_mint = filter_agent.base58_encode(
        bytes([1]) * 32
    )

    pool_data = bytearray(
        make_raydium_clmm_pool_data(
            bytes([1]) * 32,
            bytes([2]) * 32,
        )
    )

    pool_data[0] ^= 0xFF

    monkeypatch.setattr(
        filter_agent,
        "get_account_info",
        lambda address: {
            "owner": filter_agent.RAYDIUM_CLMM_PROGRAM
        },
    )

    monkeypatch.setattr(
        filter_agent,
        "decode_account_data",
        lambda account: bytes(pool_data),
    )

    result = filter_agent.verify_raydium_clmm_pool(
        token_mint,
        "RaydiumTestPoolAddress",
    )

    assert result["available"] is True
    assert result["owner_verified"] is True
    assert result["pool_verified"] is False
    assert result["pair_verified"] is False
    assert result["lock_verified"] is False

    assert result["status"] == (
        "POOL_OWNER_VERIFIED_PAIR_UNVERIFIED"
    )

    assert any(
        "discriminator" in warning.lower()
        for warning in result["warnings"]
    )

def test_verify_raydium_clmm_pool_rejects_incomplete_data(
    monkeypatch,
):

    token_mint = filter_agent.base58_encode(
        bytes([1]) * 32
    )

    pool_data = bytearray(120)

    pool_data[:8] = (
        filter_agent.RAYDIUM_CLMM_POOL_DISCRIMINATOR
    )

    monkeypatch.setattr(
        filter_agent,
        "get_account_info",
        lambda address: {
            "owner": filter_agent.RAYDIUM_CLMM_PROGRAM
        },
    )

    monkeypatch.setattr(
        filter_agent,
        "decode_account_data",
        lambda account: bytes(pool_data),
    )

    result = filter_agent.verify_raydium_clmm_pool(
        token_mint,
        "RaydiumTestPoolAddress",
    )

    assert result["available"] is True
    assert result["pair_verified"] is False
    assert result["lock_verified"] is False
    assert result["owner_verified"] is True
    assert result["pool_verified"] is False
    assert result["status"] == (
        "POOL_OWNER_VERIFIED_PAIR_UNVERIFIED"
    )

    assert any(
        "incomplete" in warning.lower()
        for warning in result["warnings"]
    )

def test_decode_meteora_pool_mints_rejects_unsupported_protocol():

    with pytest.raises(ValueError):
        filter_agent.decode_meteora_pool_mints(
            bytes(300),
            "UNKNOWN_PROTOCOL",
        )


def test_decode_meteora_pool_mints_rejects_short_data():

    with pytest.raises(ValueError):
        filter_agent.decode_meteora_pool_mints(
            b"short",
            "METEORA_DLMM",
        )


def test_decode_meteora_pool_mints_rejects_invalid_discriminator():

    data = bytes(300)

    with pytest.raises(ValueError):
        filter_agent.decode_meteora_pool_mints(
            data,
            "METEORA_DLMM",
        )


def test_decode_meteora_pool_mints_rejects_incomplete_data():

    discriminator = (
        filter_agent.METEORA_DLMM_LB_PAIR_DISCRIMINATOR
    )

    data = discriminator + bytes(50)

    with pytest.raises(ValueError):
        filter_agent.decode_meteora_pool_mints(
            data,
            "METEORA_DLMM",
        )


def make_transaction(instructions):
    return {
        "transaction": {
            "message": {
                "instructions": instructions
            }
        },
        "meta": {
            "err": None,
            "innerInstructions": []
        }
    }


def test_normal_token_instructions(monkeypatch):
    monkeypatch.setattr(
        filter_agent,
        "get_token_account_mints",
        lambda addresses: {
            "available": False,
            "accounts": {},
            "requested": 0,
            "resolved": 0,
            "failed": 0,
            "failed_batches": 0,
            "batch_count": 0,
            "complete": False,
            "error": "No valid account addresses"
        }
    )

    transaction = make_transaction([
        {
            "programId": TOKEN_PROGRAM,
            "parsed": {
                "type": "approve",
                "info": {"amount": "100"}
            }
        },
        {
            "programId": TOKEN_PROGRAM,
            "parsed": {
                "type": "closeAccount",
                "info": {}
            }
        },
        {
            "programId": TOKEN_PROGRAM,
            "parsed": {
                "type": "mintTo",
                "info": {"amount": "100"}
            }
        }
    ])

    result = filter_agent.extract_token_transfers(transaction)

    assert result["available"] is True
    assert result["transfer_count"] == 0
    assert result["token_instructions_seen"] == 3
    assert result["unparsed_token_instructions"] == 0
    assert result["malformed_transfer_instructions"] == 0
    assert result["instruction_analysis_complete"] is True


def test_unparsed_token_instruction(monkeypatch):
    monkeypatch.setattr(
        filter_agent,
        "get_token_account_mints",
        lambda addresses: {
            "available": False,
            "accounts": {},
            "requested": 0,
            "resolved": 0,
            "failed": 0,
            "failed_batches": 0,
            "batch_count": 0,
            "complete": False,
            "error": "No valid account addresses"
        }
    )

    transaction = make_transaction([
        {
            "programId": TOKEN_PROGRAM,
            "accounts": ["ACCOUNT_A", "ACCOUNT_B"],
            "data": "UNKNOWN_INSTRUCTION_DATA"
        }
    ])

    result = filter_agent.extract_token_transfers(transaction)

    assert result["available"] is True
    assert result["transfer_count"] == 0
    assert result["token_instructions_seen"] == 1
    assert result["unparsed_token_instructions"] == 1
    assert result["malformed_transfer_instructions"] == 0
    assert result["instruction_analysis_complete"] is False


def test_malformed_transfer_instruction(monkeypatch):
    monkeypatch.setattr(
        filter_agent,
        "get_token_account_mints",
        lambda addresses: {
            "available": True,
            "accounts": {},
            "requested": len(addresses),
            "resolved": 0,
            "failed": len(addresses),
            "failed_batches": 0,
            "batch_count": 1,
            "complete": False,
            "error": "Mock account lookup"
        }
    )

    transaction = make_transaction([
        {
            "programId": TOKEN_PROGRAM,
            "parsed": {
                "type": "transfer",
                "info": {
                    "destination": "DESTINATION_ACCOUNT",
                    "amount": "1000",
                    "authority": "AUTHORITY"
                }
            }
        }
    ])

    result = filter_agent.extract_token_transfers(transaction)

    assert result["available"] is True
    assert result["transfer_count"] == 0
    assert result["token_instructions_seen"] == 1
    assert result["unparsed_token_instructions"] == 0
    assert result["malformed_transfer_instructions"] == 1
    assert result["instruction_analysis_complete"] is False


def test_valid_transfer(monkeypatch):
    monkeypatch.setattr(
        filter_agent,
        "get_token_account_mints",
        lambda addresses: {
            "available": True,
            "accounts": {
                "SOURCE_ACCOUNT": {
                    "available": True,
                    "mint": "TEST_MINT"
                },
                "DESTINATION_ACCOUNT": {
                    "available": True,
                    "mint": "TEST_MINT"
                }
            },
            "requested": 2,
            "resolved": 2,
            "failed": 0,
            "failed_batches": 0,
            "batch_count": 1,
            "complete": True,
            "error": None
        }
    )

    transaction = make_transaction([
        {
            "programId": TOKEN_PROGRAM,
            "parsed": {
                "type": "transfer",
                "info": {
                    "source": "SOURCE_ACCOUNT",
                    "destination": "DESTINATION_ACCOUNT",
                    "amount": "1000",
                    "authority": "AUTHORITY"
                }
            }
        }
    ])

    result = filter_agent.extract_token_transfers(transaction)

    assert result["available"] is True
    assert result["transfer_count"] == 1
    assert result["token_instructions_seen"] == 1
    assert result["unparsed_token_instructions"] == 0
    assert result["malformed_transfer_instructions"] == 0
    assert result["transfers"][0]["mint"] == "TEST_MINT"
    assert (
        result["transfers"][0]["mint_status"]
        == "VERIFIED_FROM_TOKEN_ACCOUNTS"
    )
    assert result["instruction_analysis_complete"] is True


def test_wallet_history_aggregates_transfers(monkeypatch):
    monkeypatch.setattr(
        filter_agent,
        "get_transaction_signature_history",
        lambda *args, **kwargs: {
            "available": True,
            "signatures": [
                {"signature": "SIG_001", "err": None},
                {"signature": "SIG_002", "err": None},
            ],
            "complete": True,
            "pages_fetched": 1,
            "malformed_records": 0,
            "has_more": False,
            "error": None,
        },
    )

    monkeypatch.setattr(
        filter_agent,
        "get_transaction_details",
        lambda signature: {
            "available": True,
            "slot": 100,
            "block_time": 1700000000,
        },
    )

    monkeypatch.setattr(
        filter_agent,
        "extract_token_transfers",
        lambda transaction: {
            "available": True,
            "transfers": [
                {
                    "mint": "TEST_MINT",
                    "amount_raw": "1000",
                    "mint_status": "VERIFIED_FROM_INSTRUCTION",
                }
            ],
            "unresolved_mints": 0,
            "inconsistent_mints": 0,
            "token_instructions_seen": 2,
            "unparsed_token_instructions": 0,
            "malformed_transfer_instructions": 0,
            "instruction_analysis_complete": True,
        },
    )

    result = filter_agent.analyze_wallet_transaction_history(
        "TEST_WALLET",
        max_transactions=2,
    )

    assert result["available"] is True
    assert result["transactions_analyzed"] == 2
    assert result["successful_transactions"] == 2
    assert result["transfer_count"] == 2
    assert result["token_instructions_seen"] == 4
    assert result["instruction_analysis_complete"] is True
    assert result["history_complete"] is True
    assert result["analysis_complete"] is True
    assert result["transfers"][0]["signature"] == "SIG_001"
    assert result["transfers"][1]["signature"] == "SIG_002"


def test_wallet_history_detects_incomplete_instruction_analysis(monkeypatch):
    monkeypatch.setattr(
        filter_agent,
        "get_transaction_signature_history",
        lambda *args, **kwargs: {
            "available": True,
            "signatures": [
                {"signature": "SIG_001", "err": None},
            ],
            "complete": True,
            "pages_fetched": 1,
            "malformed_records": 0,
            "has_more": False,
            "error": None,
        },
    )

    monkeypatch.setattr(
        filter_agent,
        "get_transaction_details",
        lambda signature: {
            "available": True,
            "slot": 100,
            "block_time": 1700000000,
        },
    )

    monkeypatch.setattr(
        filter_agent,
        "extract_token_transfers",
        lambda transaction: {
            "available": True,
            "transfers": [],
            "unresolved_mints": 0,
            "inconsistent_mints": 0,
            "token_instructions_seen": 3,
            "unparsed_token_instructions": 1,
            "malformed_transfer_instructions": 0,
            "instruction_analysis_complete": False,
        },
    )

    result = filter_agent.analyze_wallet_transaction_history(
        "TEST_WALLET",
        max_transactions=1,
    )

    assert result["available"] is True
    assert result["transactions_analyzed"] == 1
    assert result["unparsed_token_instructions"] == 1
    assert result["instruction_analysis_complete"] is False
    assert result["history_complete"] is True
    assert result["analysis_complete"] is False


def test_wallet_history_detects_unavailable_transaction(monkeypatch):
    monkeypatch.setattr(
        filter_agent,
        "get_transaction_signature_history",
        lambda *args, **kwargs: {
            "available": True,
            "signatures": [
                {"signature": "SIG_001", "err": None},
            ],
            "complete": True,
            "pages_fetched": 1,
            "malformed_records": 0,
            "has_more": False,
            "error": None,
        },
    )

    monkeypatch.setattr(
        filter_agent,
        "get_transaction_details",
        lambda signature: {
            "available": False,
            "failed": False,
            "error": "RPC connection failed",
        },
    )

    result = filter_agent.analyze_wallet_transaction_history(
        "TEST_WALLET",
        max_transactions=1,
    )

    assert result["available"] is True
    assert result["transactions_analyzed"] == 0
    assert result["unavailable_transactions"] == 1
    assert result["history_complete"] is True
    assert result["analysis_complete"] is False
    assert "RPC connection failed" in result["errors"]


def test_signature_history_first_page_failure(monkeypatch):
    monkeypatch.setattr(
        filter_agent,
        "get_transaction_signatures",
        lambda *args, **kwargs: {
            "available": False,
            "signatures": [],
            "malformed_records": 0,
            "error": "RPC connection failed",
        },
    )

    result = filter_agent.get_transaction_signature_history(
        "TEST_WALLET",
        max_signatures=10,
        page_size=5,
        max_pages=2,
    )

    assert result["available"] is False
    assert result["signatures_received"] == 0
    assert result["pages_fetched"] == 0
    assert result["complete"] is False
    assert result["has_more"] is False
    assert result["error"] == "RPC connection failed"


def test_signature_history_handles_malformed_records(monkeypatch):
    monkeypatch.setattr(
        filter_agent,
        "get_transaction_signatures",
        lambda *args, **kwargs: {
            "available": True,
            "signatures": [
                None,
                "INVALID_RECORD",
                {"signature": "SIG_VALID"},
            ],
            "malformed_records": 2,
            "has_more": False,
            "next_before": None,
            "error": None,
        },
    )

    result = filter_agent.get_transaction_signature_history(
        "TEST_WALLET",
        max_signatures=10,
        page_size=10,
        max_pages=1,
    )

    assert result["available"] is True
    assert result["signatures_received"] == 1
    assert result["signatures"][0]["signature"] == "SIG_VALID"
    assert result["malformed_records"] == 2
    assert result["complete"] is True

def test_top_authority_histories_analyzes_only_three(monkeypatch):
    calls = []

    def mock_history(address, max_transactions):
        calls.append((address, max_transactions))

        return {
            "available": True,
            "analysis_complete": True,
            "transfer_count": 0,
            "transfers": [],
        }

    monkeypatch.setattr(
        filter_agent,
        "analyze_wallet_transaction_history",
        mock_history,
    )

    rpc_holders = {
        "available": True,
        "authority_analysis_available": True,
        "authorities": [
            {"authority": "AUTHORITY_A", "balance_pct": 30},
            {"authority": "AUTHORITY_B", "balance_pct": 20},
            {"authority": "AUTHORITY_C", "balance_pct": 10},
            {"authority": "AUTHORITY_D", "balance_pct": 5},
        ],
    }

    result = filter_agent.analyze_top_authority_histories(
        rpc_holders
    )

    assert result["available"] is True
    assert result["authorities_analyzed"] == 3
    assert result["analysis_complete"] is True

    assert [call[0] for call in calls] == [
        "AUTHORITY_A",
        "AUTHORITY_B",
        "AUTHORITY_C",
    ]

    assert all(
        call[1] == filter_agent.MAX_TRANSACTIONS_PER_AUTHORITY
        for call in calls
    )


def test_top_authority_histories_ignores_duplicate_addresses(monkeypatch):
    calls = []

    def mock_history(address, max_transactions):
        calls.append(address)

        return {
            "available": True,
            "analysis_complete": True,
            "transfers": [],
        }

    monkeypatch.setattr(
        filter_agent,
        "analyze_wallet_transaction_history",
        mock_history,
    )

    rpc_holders = {
        "available": True,
        "authority_analysis_available": True,
        "authorities": [
            {"authority": "AUTHORITY_A", "balance_pct": 30},
            {"authority": "AUTHORITY_A", "balance_pct": 25},
            {"authority": "AUTHORITY_B", "balance_pct": 20},
        ],
    }

    result = filter_agent.analyze_top_authority_histories(
        rpc_holders
    )

    assert result["authorities_analyzed"] == 2
    assert result["analysis_complete"] is True
    assert calls == ["AUTHORITY_A", "AUTHORITY_B"]


def test_top_authority_histories_detects_incomplete_history(monkeypatch):
    monkeypatch.setattr(
        filter_agent,
        "analyze_wallet_transaction_history",
        lambda *args, **kwargs: {
            "available": True,
            "analysis_complete": False,
            "transfers": [],
            "error": "Incomplete transaction history",
        },
    )

    rpc_holders = {
        "available": True,
        "authority_analysis_available": True,
        "authorities": [
            {"authority": "AUTHORITY_A", "balance_pct": 30},
        ],
    }

    result = filter_agent.analyze_top_authority_histories(
        rpc_holders
    )

    assert result["available"] is True
    assert result["authorities_analyzed"] == 1
    assert result["analysis_complete"] is False
    assert len(result["warnings"]) == 1
    assert "AUTHORITY_A" in result["warnings"][0]


def test_top_authority_histories_handles_unavailable_rpc():
    rpc_holders = {
        "available": False,
        "authority_analysis_available": False,
        "authorities": [],
    }

    result = filter_agent.analyze_top_authority_histories(
        rpc_holders
    )

    assert result["available"] is False
    assert result["authorities_analyzed"] == 0
    assert result["analysis_complete"] is False
    assert result["reason"] == "RPC holder data unavailable"
    assert result["authorities"] == []

def test_analyze_token_includes_authority_history_warnings(monkeypatch):

    report = {
        "token": {},
        "tokenMeta": {
            "mutable": False,
        },
        "risks": [],
        "insiderNetworks": [],
        "mintAuthority": None,
        "freezeAuthority": None,
        "score_normalised": 1,
        "markets": [],
        "lockers": {},
        "lockerOwners": {},
        "tokenProgram": TOKEN_PROGRAM,
        "creator": None,
        "creatorTokens": [],
    }

    rpc_holders = {
        "available": True,
        "top1_account_pct": 1,
        "authority_analysis_available": True,
        "top1_authority_pct": 1,
        "top20_authorities_pct": 2,
        "authorities": [
            {
                "authority": "AUTHORITY_A",
                "balance_pct": 2,
                "token_accounts": 1,
                "token_programs": [TOKEN_PROGRAM],
            }
        ],
    }

    authority_analysis = {
        "available": True,
        "authorities_analyzed": 1,
        "authorities": [],
        "analysis_complete": False,
        "warnings": [
            "History incomplete for AUTHORITY_A",
        ],
        "reason": None,
    }

    monkeypatch.setattr(
        filter_agent,
        "get_rugcheck_report",
        lambda mint: report,
    )

    monkeypatch.setattr(
        filter_agent,
        "calculate_holder_concentration",
        lambda report: {
            "available": True,
            "top_holder_pct": 1,
            "top10_pct": 2,
        },
    )

    monkeypatch.setattr(
        filter_agent,
        "verify_liquidity_markets",
        lambda mint, markets: {
            "available": True,
            "markets": [],
            "warnings": [],
        },
    )

    monkeypatch.setattr(
        filter_agent,
        "analyze_token_2022_extensions",
        lambda report: {
            "available": True,
            "warnings": [],
            "critical": [],
        },
    )

    monkeypatch.setattr(
        filter_agent,
        "get_rpc_holder_data",
        lambda mint: rpc_holders,
    )

    monkeypatch.setattr(
        filter_agent,
        "analyze_top_authority_histories",
        lambda holders: authority_analysis,
    )

    monkeypatch.setattr(
        filter_agent,
        "analyze_creator_history",
        lambda creator, tokens: {
            "warnings": [],
        },
    )

    result = filter_agent.analyze_token({
        "mint": "TEST_MINT",
        "symbol": "TEST",
    })

    assert result["status"] == "REVIEW"

    assert (
        result["checks"]["authority_transaction_analysis"]
        == authority_analysis
    )

    assert any(
        "Authority transaction history analysis is incomplete"
        in reason
        for reason in result["reasons"]
    )

def test_analyze_token_includes_insider_graph_analysis(monkeypatch):

    report = {
        "token": {},
        "tokenMeta": {
            "mutable": False,
        },
        "risks": [],
        "insiderNetworks": [
            {
                "type": "transfer",
            }
        ],
        "mintAuthority": None,
        "freezeAuthority": None,
        "score_normalised": 1,
        "markets": [],
        "lockers": {},
        "lockerOwners": {},
        "tokenProgram": TOKEN_PROGRAM,
        "creator": None,
        "creatorTokens": [],
    }

    rpc_holders = {
        "available": True,
        "top1_account_pct": 1,
        "authority_analysis_available": True,
        "top1_authority_pct": 1,
        "top20_authorities_pct": 2,
        "authorities": [],
    }

    graph = {
        "available": True,
        "analysis_complete": True,
        "network_type": "transfer",
        "nodes_analyzed": 2,
        "unique_participants": 2,
        "links_analyzed": 1,
        "invalid_nodes": 0,
        "duplicate_nodes": 0,
        "invalid_links": 0,
        "orphan_links": 0,
        "warnings": [],
        "reason": None,
    }

    monkeypatch.setattr(
        filter_agent,
        "get_rugcheck_report",
        lambda mint: report,
    )

    monkeypatch.setattr(
        filter_agent,
        "get_rugcheck_insider_graph",
        lambda mint: {
            "network_type": "transfer",
            "nodes": [
                {"id": "A", "participant": "WALLET_A"},
                {"id": "B", "participant": "WALLET_B"},
            ],
            "links": [
                {"source": "A", "target": "B"},
            ],
        },
    )

    monkeypatch.setattr(
        filter_agent,
        "calculate_holder_concentration",
        lambda report: {
            "available": True,
            "top_holder_pct": 1,
            "top10_pct": 2,
        },
    )

    monkeypatch.setattr(
        filter_agent,
        "verify_liquidity_markets",
        lambda mint, markets: {
            "available": True,
            "markets": [],
            "warnings": [],
        },
    )

    monkeypatch.setattr(
        filter_agent,
        "analyze_token_2022_extensions",
        lambda report: {
            "available": True,
            "warnings": [],
            "critical": [],
        },
    )

    monkeypatch.setattr(
        filter_agent,
        "get_rpc_holder_data",
        lambda mint: rpc_holders,
    )

    monkeypatch.setattr(
        filter_agent,
        "analyze_top_authority_histories",
        lambda holders: {
            "available": False,
            "authorities_analyzed": 0,
            "authorities": [],
            "analysis_complete": False,
            "warnings": [],
            "reason": "No authority records",
        },
    )

    monkeypatch.setattr(
        filter_agent,
        "analyze_insider_graph",
        lambda data: graph,
    )

    monkeypatch.setattr(
        filter_agent,
        "analyze_creator_history",
        lambda creator, tokens: {
            "warnings": [],
        },
    )

    result = filter_agent.analyze_token({
        "mint": "TEST_MINT",
        "symbol": "TEST",
    })

    assert (
        result["checks"]["insider_graph_analysis"]
        == graph
    )

    assert result["checks"]["insider_networks_detected"] == 1

    assert any(
        "Insider networks detected" in reason
        for reason in result["reasons"]
    )

def test_analyze_token_warns_when_insider_graph_is_incomplete(monkeypatch):

    report = {
        "token": {},
        "tokenMeta": {"mutable": False},
        "risks": [],
        "insiderNetworks": [{"type": "transfer"}],
        "mintAuthority": None,
        "freezeAuthority": None,
        "score_normalised": 1,
        "markets": [],
        "lockers": {},
        "lockerOwners": {},
        "tokenProgram": TOKEN_PROGRAM,
        "creator": None,
        "creatorTokens": [],
    }

    rpc_holders = {
        "available": True,
        "top1_account_pct": 1,
        "authority_analysis_available": True,
        "top1_authority_pct": 1,
        "top20_authorities_pct": 2,
        "authorities": [],
    }

    monkeypatch.setattr(
        filter_agent,
        "get_rugcheck_report",
        lambda mint: report,
    )

    monkeypatch.setattr(
        filter_agent,
        "get_rugcheck_insider_graph",
        lambda mint: None,
    )

    monkeypatch.setattr(
        filter_agent,
        "calculate_holder_concentration",
        lambda report: {
            "available": True,
            "top_holder_pct": 1,
            "top10_pct": 2,
        },
    )

    monkeypatch.setattr(
        filter_agent,
        "verify_liquidity_markets",
        lambda mint, markets: {
            "available": True,
            "markets": [],
            "warnings": [],
        },
    )

    monkeypatch.setattr(
        filter_agent,
        "analyze_token_2022_extensions",
        lambda report: {
            "available": True,
            "warnings": [],
            "critical": [],
        },
    )

    monkeypatch.setattr(
        filter_agent,
        "get_rpc_holder_data",
        lambda mint: rpc_holders,
    )

    monkeypatch.setattr(
        filter_agent,
        "analyze_top_authority_histories",
        lambda holders: {
            "available": False,
            "authorities_analyzed": 0,
            "authorities": [],
            "analysis_complete": False,
            "warnings": [],
            "reason": "No authority records",
        },
    )

    monkeypatch.setattr(
        filter_agent,
        "analyze_creator_history",
        lambda creator, tokens: {
            "warnings": [],
        },
    )

    result = filter_agent.analyze_token({
        "mint": "TEST_MINT",
        "symbol": "TEST",
    })

    graph_analysis = result["checks"]["insider_graph_analysis"]

    assert graph_analysis["available"] is False
    assert graph_analysis["analysis_complete"] is False

    assert any(
        "RugCheck insider graph analysis is incomplete"
        in reason
        for reason in result["reasons"]
    )
    assert result["status"] == "REVIEW"

def test_get_rugcheck_insider_graph(monkeypatch):

    captured = {}

    expected_response = {
        "nodes": [],
        "links": [],
    }

    def mock_request_json(method, url):

        captured["method"] = method
        captured["url"] = url

        return expected_response

    monkeypatch.setattr(
        filter_agent,
        "request_json",
        mock_request_json,
    )

    result = filter_agent.get_rugcheck_insider_graph(
        "TEST_MINT"
    )

    assert result == expected_response
    assert captured["method"] == "GET"
    assert captured["url"] == (
        f"{filter_agent.RUGCHECK_URL}"
        "/TEST_MINT/insiders/graph"
    )


def test_get_rugcheck_insider_graph_rejects_invalid_mint():

    result = filter_agent.get_rugcheck_insider_graph("")

    assert result is None

def test_analyze_insider_graph_valid():

    graph = {
        "network_type": "trade",
        "nodes": [
            {"id": "A", "participant": "WALLET_A"},
            {"id": "B", "participant": "WALLET_B"},
            {"id": "C", "participant": "WALLET_A"},
        ],
        "links": [
            {"source": "A", "target": "B"},
            {"source": "B", "target": "C"},
        ],
    }

    result = filter_agent.analyze_insider_graph(graph)

    assert result["available"] is True
    assert result["analysis_complete"] is True
    assert result["network_type"] == "trade"
    assert result["nodes_analyzed"] == 3
    assert result["unique_participants"] == 2
    assert result["links_analyzed"] == 2


def test_analyze_insider_graph_detects_duplicate_nodes():

    graph = {
        "network_type": "transfer",
        "nodes": [
            {"id": "A", "participant": "WALLET_A"},
            {"id": "A", "participant": "WALLET_B"},
        ],
        "links": [],
    }

    result = filter_agent.analyze_insider_graph(graph)

    assert result["available"] is True
    assert result["analysis_complete"] is False
    assert result["duplicate_nodes"] == 1


def test_analyze_insider_graph_detects_invalid_links():

    graph = {
        "network_type": "trade",
        "nodes": [
            {"id": "A", "participant": "WALLET_A"},
        ],
        "links": [
            {"source": "A", "target": "UNKNOWN"},
            {"source": "A"},
            None,
        ],
    }

    result = filter_agent.analyze_insider_graph(graph)

    assert result["available"] is True
    assert result["analysis_complete"] is False
    assert result["orphan_links"] == 1
    assert result["invalid_links"] == 2


def test_analyze_insider_graph_rejects_invalid_response():

    result = filter_agent.analyze_insider_graph({
        "network_type": "trade",
        "nodes": "INVALID",
        "links": [],
    })

    assert result["available"] is False
    assert result["analysis_complete"] is False
    assert result["reason"] == (
        "Invalid insider graph nodes structure"
    )


def test_analyze_insider_graph_detects_unknown_network_type():

    graph = {
        "network_type": "unknown",
        "nodes": [
            {"id": "A", "participant": "WALLET_A"},
        ],
        "links": [],
    }

    result = filter_agent.analyze_insider_graph(graph)

    assert result["available"] is True
    assert result["analysis_complete"] is False
    assert result["network_type"] is None
    assert len(result["warnings"]) > 0


def test_decode_meteora_position_v2_preserves_raw_lock_data():

    data = make_meteora_position_v2()

    result = filter_agent.decode_meteora_position_v2(
        data,
        "TEST_POSITION",
    )

    assert result["account_type"] == "PositionV2"
    assert result["position"] == "TEST_POSITION"

    assert result["inline_bin_count"] == 70
    assert result["inline_nonzero_bin_count"] == 1

    assert result["total_inline_shares"] == "100"
    assert result["has_inline_liquidity"] is True

    assert result["lower_bin_id"] == -10
    assert result["upper_bin_id"] == 10

    assert result["lock_release_point"] == 123456

    assert result["bootstrap_locking_byte_raw"] == 1
    assert result["bootstrap_locking_semantics_verified"] is False

    assert result["lock_verified"] is False


def test_decode_meteora_position_v2_rejects_short_account():

    data = (
        filter_agent.METEORA_POSITION_V2_DISCRIMINATOR
        + bytes(20)
    )

    with pytest.raises(
        ValueError,
        match="PositionV2 account too short",
    ):
        filter_agent.decode_meteora_position_v2(
            data,
            "TEST_POSITION",
        )


def test_decode_meteora_position_v2_rejects_unknown_discriminator():

    data = bytes(8) + bytes(
        filter_agent.METEORA_POSITION_V2_MIN_SIZE
    )

    with pytest.raises(
        ValueError,
        match="Unknown account discriminator",
    ):
        filter_agent.decode_meteora_position_v2(
            data,
            "TEST_POSITION",
        )


def test_decode_meteora_position_v2_rejects_legacy_position():

    data = (
        filter_agent.METEORA_POSITION_LEGACY_DISCRIMINATOR
        + bytes(
            filter_agent.METEORA_POSITION_V2_MIN_SIZE
        )
    )

    with pytest.raises(
        ValueError,
        match="Legacy Position detected",
    ):
        filter_agent.decode_meteora_position_v2(
            data,
            "TEST_POSITION",
        )


def test_decode_meteora_position_v2_rejects_limit_order():

    data = (
        filter_agent.METEORA_LIMIT_ORDER_DISCRIMINATOR
        + bytes(
            filter_agent.METEORA_POSITION_V2_MIN_SIZE
        )
    )

    with pytest.raises(
        ValueError,
        match="LimitOrder account is not a PositionV2",
    ):
        filter_agent.decode_meteora_position_v2(
            data,
            "TEST_POSITION",
        )


def test_decode_meteora_position_v2_rejects_invalid_bin_range():

    data = bytearray(make_meteora_position_v2())

    data[
        filter_agent.METEORA_POSITION_LOWER_BIN_OFFSET:
        filter_agent.METEORA_POSITION_LOWER_BIN_OFFSET + 4
    ] = (20).to_bytes(4, "little", signed=True)

    data[
        filter_agent.METEORA_POSITION_UPPER_BIN_OFFSET:
        filter_agent.METEORA_POSITION_UPPER_BIN_OFFSET + 4
    ] = (10).to_bytes(4, "little", signed=True)

    with pytest.raises(
        ValueError,
        match="Invalid PositionV2 bin range",
    ):
        filter_agent.decode_meteora_position_v2(
            bytes(data),
            "TEST_POSITION",
        )


def test_decode_meteora_position_v2_reads_all_inline_shares():

    data = bytearray(make_meteora_position_v2())

    shares_offset = (
        filter_agent.METEORA_POSITION_SHARES_OFFSET
    )

    share_size = (
        filter_agent.METEORA_POSITION_SHARE_SIZE
    )

    inline_bins = (
        filter_agent.METEORA_POSITION_INLINE_BINS
    )

    for index in range(inline_bins):

        start = shares_offset + index * share_size

        data[start:start + share_size] = (
            (index + 1).to_bytes(share_size, "little")
        )

    result = filter_agent.decode_meteora_position_v2(
        bytes(data),
        "TEST_POSITION",
    )

    assert result["inline_bin_count"] == 70
    assert result["inline_nonzero_bin_count"] == 70

    assert result["total_inline_shares"] == str(
        sum(range(1, 71))
    )

    assert result["has_inline_liquidity"] is True


def test_decode_meteora_position_v2_detects_dynamic_extension():

    data = (
        make_meteora_position_v2()
        + bytes(128)
    )

    result = filter_agent.decode_meteora_position_v2(
        data,
        "TEST_POSITION",
    )

    assert result["account_size"] == (
        filter_agent.METEORA_POSITION_V2_MIN_SIZE + 128
    )

    assert result["dynamic_extension_possible"] is True
    assert result["dynamic_extension_decoded"] is False

    assert result["lock_verified"] is False


@pytest.mark.parametrize("raw_value", [0, 1, 255])
def test_decode_meteora_position_v2_does_not_interpret_lock_byte(
    raw_value,
):

    data = bytearray(make_meteora_position_v2())

    data[
        filter_agent.METEORA_POSITION_SUBJECTED_LOCK_OFFSET
    ] = raw_value

    result = filter_agent.decode_meteora_position_v2(
        bytes(data),
        "TEST_POSITION",
    )

    assert result["bootstrap_locking_byte_raw"] == raw_value

    assert (
        result["bootstrap_locking_semantics_verified"]
        is False
    )

    assert result["lock_verified"] is False


def make_pumpswap_lp_account_data(supply, decimals=6):
    data = bytearray(82)

    data[36:44] = supply.to_bytes(8, "little")
    data[44] = decimals

    return bytes(data)

@pytest.mark.parametrize(
    (
        "current_supply",
        "expected_status",
        "expected_burn_status",
        "holder_data",
        "expected_holder_available",
        "expected_authority_available",
    ),
    [
        (
            0,
            "ZERO_OUTSTANDING_SUPPLY",
            "ZERO_SUPPLY_UNATTRIBUTED",
            None,
            False,
            False,
        ),
        (
            500,
            "LP_TOKENS_OUTSTANDING",
            "OUTSTANDING_SUPPLY",
            {
                "available": True,
                "authority_analysis_available": True,
                "authority_analysis_reason": None,
                "top1_authority_pct": 70.0,
                "top20_authorities_pct": 100.0,
                "unique_authorities_checked": 2,
                "authorities": [
                    {
                        "authority": "AUTHORITY_1",
                        "balance_pct": 70.0,
                        "token_accounts": 1,
                        "token_programs": [filter_agent.TOKEN_PROGRAM],
                    },
                    {
                        "authority": "AUTHORITY_2",
                        "balance_pct": 30.0,
                        "token_accounts": 1,
                        "token_programs": [filter_agent.TOKEN_PROGRAM],
                    },
                ],
            },
            True,
            True,
        ),
        (
            500,
            "LP_TOKENS_OUTSTANDING",
            "OUTSTANDING_SUPPLY",
            {
                "available": True,
                "authority_analysis_available": False,
                "authority_analysis_reason": "RPC verification incomplete",
                "top1_authority_pct": None,
                "top20_authorities_pct": None,
                "unique_authorities_checked": 0,
                "authorities": [],
            },
            True,
            False,
        ),
    ],
)

def test_verify_pumpswap_pool_classifies_lp_supply(
    monkeypatch,
    current_supply,
    expected_status,
    expected_burn_status,
    holder_data,
    expected_holder_available,
    expected_authority_available,
):
    pool_account = {
        "owner": filter_agent.PUMPSWAP_PROGRAM,
        "data": "POOL_ACCOUNT",
    }

    lp_account = {
        "owner": filter_agent.TOKEN_PROGRAM,
        "data": "LP_ACCOUNT",
    }

    pool = {
        "base_mint": "TOKEN_MINT",
        "quote_mint": "QUOTE_MINT",
        "lp_mint": "LP_MINT",
        "pool_base_token_account": "BASE_VAULT",
        "pool_quote_token_account": "QUOTE_VAULT",
        "lp_supply": 1000,
    }

    lp_raw = make_pumpswap_lp_account_data(
        current_supply
    )

    def mock_get_account_info(address):
        if address == "POOL_ADDRESS":
            return pool_account

        if address == "LP_MINT":
            return lp_account

        return None

    def mock_decode_account_data(account):
        if account is pool_account:
            return b"POOL_DATA"

        if account is lp_account:
            return lp_raw

        raise ValueError("Unexpected account")

    monkeypatch.setattr(
        filter_agent,
        "get_account_info",
        mock_get_account_info,
    )

    monkeypatch.setattr(
        filter_agent,
        "decode_account_data",
        mock_decode_account_data,
    )

    monkeypatch.setattr(
        filter_agent,
        "decode_pumpswap_pool",
        lambda data: pool,
    )

    monkeypatch.setattr(
        filter_agent,
        "verify_token_account",
        lambda *args: {"verified": True},
    )

    monkeypatch.setattr(
        filter_agent,
        "get_token_supply",
        lambda mint: {
            "amount": str(current_supply),
            "decimals": 6,
        },
    )

    holder_calls = []

    def mock_get_rpc_holder_data(mint):
        holder_calls.append(mint)
        return holder_data

    monkeypatch.setattr(
        filter_agent,
        "get_rpc_holder_data",
        mock_get_rpc_holder_data,
    )

    result = filter_agent.verify_pumpswap_pool(
        "TOKEN_MINT",
        "POOL_ADDRESS",
        "LP_MINT",
    )

    assert result["available"] is True
    assert result["pool_verified"] is True
    assert result["pair_verified"] is True
    assert result["lp_mint_verified"] is True
    assert result["vaults_verified"] is True

    assert result["status"] == expected_status
    assert result["burn_status"] == expected_burn_status

    assert result["current_lp_supply"] == current_supply
    assert result["original_lp_supply"] == 1000

    assert result["lock_verified"] is False


    holder_analysis = result["lp_holder_analysis"]

    assert (
        holder_analysis["available"]
        is expected_holder_available
    )

    assert (
        holder_analysis["authority_analysis_available"]
        is expected_authority_available
    )

    if current_supply == 0:

        assert holder_calls == []
        assert holder_analysis["reason"] == (
            "LP holder analysis not performed"
        )

    else:

        assert holder_calls == ["LP_MINT"]

    if expected_authority_available:

        assert holder_analysis["top1_authority_pct"] == 70.0
        assert holder_analysis["top20_authorities_pct"] == 100.0
        assert holder_analysis["unique_authorities_checked"] == 2
        assert len(holder_analysis["authorities"]) == 2

    elif current_supply > 0:

        assert "RPC verification incomplete" in (
            holder_analysis["reason"]
        )

        assert any(
            "authority verification incomplete" in warning
            for warning in result["warnings"]
        )

def test_verify_liquidity_markets_checks_low_liquidity_raydium_pool(
    monkeypatch,
):
    verifier_calls = []

    def mock_verify_raydium_clmm_pool(token_mint, pool_address):
        verifier_calls.append((token_mint, pool_address))

        return {
            "protocol": "RAYDIUM_CLMM",
            "pool": pool_address,
            "available": True,
            "owner_verified": True,
            "pool_verified": True,
            "pair_verified": True,
            "lock_verified": False,
            "status": "POOL_AND_PAIR_VERIFIED_LOCK_UNVERIFIED",
            "warnings": [],
        }

    monkeypatch.setattr(
        filter_agent,
        "verify_raydium_clmm_pool",
        mock_verify_raydium_clmm_pool,
    )

    result = filter_agent.verify_liquidity_markets(
        "TOKEN_MINT",
        [
            {
                "pubkey": "RAYDIUM_POOL",
                "marketType": "raydium_clmm",
                "lp": {
                    "baseUSD": "348.30",
                    "quoteUSD": "300.00",
                },
            }
        ],
    )

    assert verifier_calls == [
        ("TOKEN_MINT", "RAYDIUM_POOL")
    ]

    assert len(result["markets"]) == 1

    market = result["markets"][0]

    assert market["available"] is False
    assert market["status"] == "IGNORED_LOW_LIQUIDITY"
    assert market["market_liquidity_usd"] == 348.3

    assert market["structural_verification"]["owner_verified"] is True
    assert market["structural_verification"]["pool_verified"] is True
    assert market["structural_verification"]["pair_verified"] is True
    assert market["structural_verification"]["lock_verified"] is False

    assert result["meaningful_markets_checked"] == 0
