
import hashlib
import json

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


def make_spl_mint_data(
    mint_authority=None,
    freeze_authority=None,
    supply=1000,
    decimals=6,
    initialized=1,
):
    data = bytearray(82)

    if mint_authority is not None:
        data[0:4] = (1).to_bytes(4, "little")
        data[4:36] = mint_authority

    data[36:44] = supply.to_bytes(8, "little")
    data[44] = decimals
    data[45] = initialized

    if freeze_authority is not None:
        data[46:50] = (1).to_bytes(4, "little")
        data[50:82] = freeze_authority

    return bytes(data)


def test_decode_mint_authorities_with_revoked_authorities():
    result = filter_agent.decode_mint_authorities(
        make_spl_mint_data()
    )

    assert result["mint_authority"] is None
    assert result["freeze_authority"] is None
    assert result["mint_authority_active"] is False
    assert result["freeze_authority_active"] is False
    assert result["supply"] == 1000
    assert result["decimals"] == 6
    assert result["initialized"] is True


def test_decode_mint_authorities_with_active_authorities():
    mint_authority = bytes([1]) * 32
    freeze_authority = bytes([2]) * 32

    result = filter_agent.decode_mint_authorities(
        make_spl_mint_data(
            mint_authority=mint_authority,
            freeze_authority=freeze_authority,
        )
    )

    assert result["mint_authority"] == filter_agent.base58_encode(
        mint_authority
    )
    assert result["freeze_authority"] == filter_agent.base58_encode(
        freeze_authority
    )
    assert result["mint_authority_active"] is True
    assert result["freeze_authority_active"] is True


@pytest.mark.parametrize(
    ("mint_authority", "freeze_authority", "expected_mint", "expected_freeze"),
    [
        (bytes([1]) * 32, None, True, False),
        (None, bytes([2]) * 32, False, True),
    ],
)
def test_decode_mint_authorities_detects_each_authority_independently(
    mint_authority,
    freeze_authority,
    expected_mint,
    expected_freeze,
):
    result = filter_agent.decode_mint_authorities(
        make_spl_mint_data(
            mint_authority=mint_authority,
            freeze_authority=freeze_authority,
        )
    )

    assert result["mint_authority_active"] is expected_mint
    assert result["freeze_authority_active"] is expected_freeze


def test_decode_mint_authorities_rejects_invalid_mint_option():
    data = bytearray(make_spl_mint_data())
    data[0:4] = (2).to_bytes(4, "little")

    with pytest.raises(ValueError, match="mint authority COption"):
        filter_agent.decode_mint_authorities(bytes(data))


def test_decode_mint_authorities_rejects_invalid_freeze_option():
    data = bytearray(make_spl_mint_data())
    data[46:50] = (2).to_bytes(4, "little")

    with pytest.raises(ValueError, match="freeze authority COption"):
        filter_agent.decode_mint_authorities(bytes(data))


def test_decode_mint_authorities_rejects_uninitialized_mint():
    data = make_spl_mint_data(initialized=0)

    with pytest.raises(ValueError, match="not initialized"):
        filter_agent.decode_mint_authorities(data)


def test_decode_mint_authorities_rejects_incomplete_data():
    with pytest.raises(ValueError, match="incomplete"):
        filter_agent.decode_mint_authorities(bytes(81))


def test_decode_mint_authorities_rejects_non_bytes():
    with pytest.raises(ValueError, match="must be bytes"):
        filter_agent.decode_mint_authorities("invalid")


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
    monkeypatch.setattr(filter_agent, "analyze_wallet_transaction_balance_changes", lambda *args, **kwargs: {"available": True, "complete": True, "token_deltas": []})
    monkeypatch.setattr(filter_agent, "analyze_wallet_native_balance_changes", lambda *args, **kwargs: {"available": True, "complete": True, "native_balance_delta_lamports": 0, "delta_excluding_network_fee_lamports": 0, "fee_lamports": 0, "fee_payer": False})
    monkeypatch.setattr(filter_agent, "extract_protocol_instruction_activity", lambda *args, **kwargs: {"available": True, "complete": True, "protocol_instructions": [], "protocol_instruction_count": 0, "swap_instruction_count": 0, "malformed_instruction_records": 0})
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
    monkeypatch.setattr(filter_agent, "analyze_wallet_transaction_balance_changes", lambda *args, **kwargs: {"available": True, "complete": True, "token_deltas": []})
    monkeypatch.setattr(filter_agent, "analyze_wallet_native_balance_changes", lambda *args, **kwargs: {"available": True, "complete": True, "native_balance_delta_lamports": 0, "delta_excluding_network_fee_lamports": 0, "fee_lamports": 0, "fee_payer": False})
    monkeypatch.setattr(filter_agent, "extract_protocol_instruction_activity", lambda *args, **kwargs: {"available": True, "complete": True, "protocol_instructions": [], "protocol_instruction_count": 0, "swap_instruction_count": 0, "malformed_instruction_records": 0})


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

def test_signature_history_preserves_cursor_at_signature_limit(monkeypatch):
    monkeypatch.setattr(
        filter_agent,
        "get_transaction_signatures",
        lambda *args, **kwargs: {
            "available": True,
            "signatures": [
                {"signature": "SIG_001"},
                {"signature": "SIG_002"},
            ],
            "malformed_records": 0,
            "has_more": True,
            "next_before": "SIG_002",
            "error": None,
        },
    )

    result = filter_agent.get_transaction_signature_history(
        "TEST_WALLET",
        max_signatures=2,
        page_size=2,
        max_pages=3,
    )

    assert result["available"] is True
    assert result["signatures_received"] == 2
    assert result["complete"] is False
    assert result["has_more"] is True
    assert result["next_before"] == "SIG_002"


def test_signature_history_preserves_last_page_cursor(monkeypatch):
    calls = []

    def mock_page(address, limit=20, before=None):
        calls.append({
            "limit": limit,
            "before": before,
        })

        if before is None:
            return {
                "available": True,
                "signatures": [
                    {"signature": "SIG_001"},
                    {"signature": "SIG_002"},
                ],
                "malformed_records": 0,
                "has_more": True,
                "next_before": "SIG_002",
                "error": None,
            }

        return {
            "available": True,
            "signatures": [
                {"signature": "SIG_003"},
            ],
            "malformed_records": 0,
            "has_more": True,
            "next_before": "SIG_003",
            "error": None,
        }

    monkeypatch.setattr(
        filter_agent,
        "get_transaction_signatures",
        mock_page,
    )

    result = filter_agent.get_transaction_signature_history(
        "TEST_WALLET",
        max_signatures=3,
        page_size=2,
        max_pages=3,
    )

    assert result["signatures_received"] == 3
    assert result["complete"] is False
    assert result["has_more"] is True
    assert result["next_before"] == "SIG_003"

    assert calls == [
        {"limit": 2, "before": None},
        {"limit": 1, "before": "SIG_002"},
    ]


def test_signature_history_marks_exact_end_as_complete(monkeypatch):
    monkeypatch.setattr(
        filter_agent,
        "get_transaction_signatures",
        lambda *args, **kwargs: {
            "available": True,
            "signatures": [
                {"signature": "SIG_001"},
                {"signature": "SIG_002"},
            ],
            "malformed_records": 0,
            "has_more": False,
            "next_before": None,
            "error": None,
        },
    )

    result = filter_agent.get_transaction_signature_history(
        "TEST_WALLET",
        max_signatures=2,
        page_size=2,
        max_pages=1,
    )

    assert result["signatures_received"] == 2
    assert result["complete"] is True
    assert result["has_more"] is False
    assert result["next_before"] is None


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
        lambda mint, **kwargs: rpc_holders,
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
        lambda mint, **kwargs: rpc_holders,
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
        lambda mint, **kwargs: None,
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
        lambda mint, **kwargs: rpc_holders,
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


def make_pumpswap_lp_account_data(
    supply,
    decimals=6,
    mint_authority=None,
    freeze_authority=None,
):
    data = bytearray(82)

    data[36:44] = supply.to_bytes(8, "little")
    data[44] = decimals
    data[45] = 1

    if mint_authority is not None:
        data[0:4] = (1).to_bytes(4, "little")
        data[4:36] = mint_authority

    if freeze_authority is not None:
        data[46:50] = (1).to_bytes(4, "little")
        data[50:82] = freeze_authority

    return bytes(data)

def make_pumpswap_pool_identity():
    program_id = filter_agent.Pubkey.from_string(
        filter_agent.PUMPSWAP_PROGRAM
    )
    creator = filter_agent.Pubkey.from_bytes(bytes([11]) * 32)
    base_mint = filter_agent.Pubkey.from_bytes(bytes([12]) * 32)
    quote_mint = filter_agent.Pubkey.from_bytes(bytes([13]) * 32)
    index = 0

    pool_key, pool_bump = filter_agent.Pubkey.find_program_address(
        [
            b"pool",
            index.to_bytes(2, "little"),
            bytes(creator),
            bytes(base_mint),
            bytes(quote_mint),
        ],
        program_id,
    )
    lp_mint, _ = filter_agent.Pubkey.find_program_address(
        [b"pool_lp_mint", bytes(pool_key)],
        program_id,
    )

    pool = {
        "pool_bump": pool_bump,
        "index": index,
        "creator": str(creator),
        "base_mint": str(base_mint),
        "quote_mint": str(quote_mint),
        "lp_mint": str(lp_mint),
        "pool_base_token_account": "BASE_VAULT",
        "pool_quote_token_account": "QUOTE_VAULT",
        "lp_supply": 1000,
    }
    return str(pool_key), str(lp_mint), pool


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
        "owner": filter_agent.TOKEN_2022_PROGRAM,
        "data": "LP_ACCOUNT",
    }

    pool_address, lp_mint, pool = make_pumpswap_pool_identity()

    lp_raw = make_pumpswap_lp_account_data(
        current_supply
    )

    def mock_get_account_info(address):
        if address == pool_address:
            return pool_account

        if address == lp_mint:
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

    def mock_get_rpc_holder_data(mint, **kwargs):
        holder_calls.append(mint)
        return holder_data

    monkeypatch.setattr(
        filter_agent,
        "get_rpc_holder_data",
        mock_get_rpc_holder_data,
    )

    result = filter_agent.verify_pumpswap_pool(
        pool["base_mint"],
        pool_address,
        lp_mint,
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

        assert holder_calls == [lp_mint]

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



@pytest.mark.parametrize(
    (
        "mint_authority_kind",
        "freeze_authority",
        "expected_critical_count",
        "expected_classification",
    ),
    [
        ("revoked", None, 0, "REVOKED"),
        ("pool", None, 0, "EXPECTED_PUMPSWAP_POOL_PDA"),
        ("external", None, 1, "UNEXPECTED_ACTIVE_AUTHORITY"),
        ("pool", bytes([2]) * 32, 1, "EXPECTED_PUMPSWAP_POOL_PDA"),
        ("external", bytes([2]) * 32, 2, "UNEXPECTED_ACTIVE_AUTHORITY"),
    ],
)
def test_verify_pumpswap_classifies_active_lp_mint_authorities(
    monkeypatch,
    mint_authority_kind,
    freeze_authority,
    expected_critical_count,
    expected_classification,
):
    pool_address, lp_mint, pool = make_pumpswap_pool_identity()
    pool_account = {
        "owner": filter_agent.PUMPSWAP_PROGRAM,
        "data": "POOL_ACCOUNT",
    }
    lp_account = {
        "owner": filter_agent.TOKEN_2022_PROGRAM,
        "data": "LP_ACCOUNT",
    }

    if mint_authority_kind == "pool":
        mint_authority = bytes(filter_agent.Pubkey.from_string(pool_address))
    elif mint_authority_kind == "external":
        mint_authority = bytes([1]) * 32
    else:
        mint_authority = None

    lp_raw = make_pumpswap_lp_account_data(
        500,
        mint_authority=mint_authority,
        freeze_authority=freeze_authority,
    )

    def mock_get_account_info(address):
        if address == pool_address:
            return pool_account
        if address == lp_mint:
            return lp_account
        return None

    def mock_decode_account_data(account):
        if account is pool_account:
            return b"POOL_DATA"
        if account is lp_account:
            return lp_raw
        raise ValueError("Unexpected account")

    monkeypatch.setattr(filter_agent, "get_account_info", mock_get_account_info)
    monkeypatch.setattr(filter_agent, "decode_account_data", mock_decode_account_data)
    monkeypatch.setattr(filter_agent, "decode_pumpswap_pool", lambda data: pool)
    monkeypatch.setattr(
        filter_agent,
        "verify_token_account",
        lambda *args: {"verified": True},
    )
    monkeypatch.setattr(
        filter_agent,
        "get_token_supply",
        lambda mint: {"amount": "500", "decimals": 6},
    )
    monkeypatch.setattr(filter_agent, "get_rpc_holder_data", lambda mint, **kwargs: None)

    result = filter_agent.verify_pumpswap_pool(
        pool["base_mint"],
        pool_address,
        lp_mint,
    )

    assert result["available"] is True
    assert result["pool_pda_verified"] is True
    assert result["lp_mint_pda_verified"] is True
    assert result["mint_authority_active"] is (mint_authority_kind != "revoked")
    assert result["freeze_authority_active"] is (freeze_authority is not None)
    assert result["mint_authority_classification"] == expected_classification
    assert result["mint_authority_matches_pool"] is (mint_authority_kind == "pool")
    assert len(result["critical"]) == expected_critical_count

    if mint_authority_kind == "external":
        assert any(
            "unexpected active mint authority" in finding
            for finding in result["critical"]
        )

    if freeze_authority is not None:
        assert any(
            "active freeze authority" in finding
            for finding in result["critical"]
        )


def test_pumpswap_pool_identity_rejects_invalid_pool_and_lp_pdas():
    pool_address, lp_mint, pool = make_pumpswap_pool_identity()

    verified = filter_agent._verify_pumpswap_pool_identity(
        pool_address,
        pool,
    )
    assert verified["pool_pda"] == pool_address
    assert verified["lp_mint_pda"] == lp_mint

    wrong_pool_bump = dict(pool)
    wrong_pool_bump["pool_bump"] = (pool["pool_bump"] + 1) % 256
    with pytest.raises(ValueError, match="pool bump"):
        filter_agent._verify_pumpswap_pool_identity(
            pool_address,
            wrong_pool_bump,
        )

    wrong_lp_mint = dict(pool)
    wrong_lp_mint["lp_mint"] = str(
        filter_agent.Pubkey.from_bytes(bytes([99]) * 32)
    )
    with pytest.raises(ValueError, match="LP mint does not match"):
        filter_agent._verify_pumpswap_pool_identity(
            pool_address,
            wrong_lp_mint,
        )

    wrong_pool_address = str(
        filter_agent.Pubkey.from_bytes(bytes([98]) * 32)
    )
    with pytest.raises(ValueError, match="pool address does not match"):
        filter_agent._verify_pumpswap_pool_identity(
            wrong_pool_address,
            pool,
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


def test_analyze_token_rejects_critical_lp_finding(monkeypatch):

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
            "critical": ["LP mint authority is still active"],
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
        lambda mint, **kwargs: rpc_holders,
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

    assert result["status"] == "REJECTED"

    assert (
        result["checks"]["authority_transaction_analysis"]
        == authority_analysis
    )

    assert any(
        "Independent LP verification: LP mint authority is still active"
        in reason
        for reason in result["reasons"]
    )


def test_get_rpc_holder_data_stops_retry_when_refreshed_supply_fails(
    monkeypatch,
):
    mint_bytes = bytes([1]) * 32
    mint = filter_agent.base58_encode(mint_bytes)

    raw_account = bytearray(165)
    raw_account[0:32] = mint_bytes
    raw_account[32:64] = bytes([2]) * 32
    raw_account[64:72] = (99).to_bytes(8, "little")

    calls = {
        "getTokenSupply": 0,
        "getTokenLargestAccounts": 0,
        "getMultipleAccounts": 0,
    }

    def mock_rpc_call(method, params):

        calls[method] = calls.get(method, 0) + 1

        if method == "getTokenSupply":

            if calls[method] == 1:
                return {
                    "value": {
                        "amount": "1000",
                        "decimals": 0,
                    },
                }

            filter_agent._last_rpc_errors[
                "getTokenSupply"
            ] = "Simulated RPC failure"

            return None

        if method == "getTokenLargestAccounts":

            return {
                "value": [
                    {
                        "address": "ACCOUNT_1",
                        "amount": "100",
                    },
                ],
            }

        if method == "getMultipleAccounts":

            return {
                "value": [
                    {
                        "owner": TOKEN_PROGRAM,
                        "data": "ignored",
                    },
                ],
            }

        raise AssertionError(
            f"Unexpected RPC method: {method}"
        )

    monkeypatch.setattr(
        filter_agent,
        "_last_rpc_errors",
        {},
    )

    monkeypatch.setattr(
        filter_agent,
        "rpc_call",
        mock_rpc_call,
    )

    monkeypatch.setattr(
        filter_agent,
        "decode_account_data",
        lambda account: bytes(raw_account),
    )

    result = filter_agent.get_rpc_holder_data(mint)

    assert calls["getTokenSupply"] == 2
    assert calls["getTokenLargestAccounts"] == 1
    assert calls["getMultipleAccounts"] == 1

    assert result["available"] is True
    assert result["authority_analysis_available"] is False

    assert result["top1_account_pct"] == 10.0
    assert result["total_supply"] == 1000.0

    assert (
        "refreshed getTokenSupply unavailable"
        in result["authority_analysis_reason"]
    )

    assert result["authority_analysis_errors"]


def test_malformed_inner_instruction_group_is_detected(monkeypatch):

    transaction = make_transaction([])
    transaction["meta"]["innerInstructions"] = [None]

    result = filter_agent.extract_token_transfers(transaction)

    assert result["available"] is True
    assert result["malformed_instruction_records"] == 1
    assert result["instruction_analysis_complete"] is False


def test_malformed_inner_instruction_list_is_detected(monkeypatch):

    transaction = make_transaction([])
    transaction["meta"]["innerInstructions"] = [
        {
            "index": 0,
            "instructions": "invalid",
        }
    ]

    result = filter_agent.extract_token_transfers(transaction)

    assert result["available"] is True
    assert result["malformed_instruction_records"] == 1
    assert result["instruction_analysis_complete"] is False


def test_malformed_inner_instruction_record_is_detected(monkeypatch):

    transaction = make_transaction([])
    transaction["meta"]["innerInstructions"] = [
        {
            "index": 0,
            "instructions": [None],
        }
    ]

    result = filter_agent.extract_token_transfers(transaction)

    assert result["available"] is True
    assert result["malformed_instruction_records"] == 1
    assert result["instruction_analysis_complete"] is False


def test_malformed_outer_instruction_record_is_detected(monkeypatch):

    transaction = make_transaction([None])

    result = filter_agent.extract_token_transfers(transaction)

    assert result["available"] is True
    assert result["malformed_instruction_records"] == 1
    assert result["instruction_analysis_complete"] is False

def make_balance_transaction(pre, post):
    return {
        "available": True,
        "transaction": {
            "message": {
                "accountKeys": [
                    {"pubkey": "WALLET_A"},
                    {"pubkey": "TOKEN_ACCOUNT_A"},
                    {"pubkey": "TOKEN_ACCOUNT_B"},
                ]
            }
        },
        "meta": {
            "err": None,
            "preTokenBalances": pre,
            "postTokenBalances": post,
        },
    }


def make_balance_record(index, mint, amount, owner="WALLET_A"):
    return {
        "accountIndex": index,
        "mint": mint,
        "owner": owner,
        "uiTokenAmount": {
            "amount": str(amount),
            "decimals": 6,
        },
    }


def test_wallet_balance_changes_detects_positive_delta():
    transaction = make_balance_transaction(
        [],
        [make_balance_record(1, "MINT_A", 150)],
    )

    result = filter_agent.analyze_wallet_transaction_balance_changes(
        "WALLET_A",
        transaction,
    )

    assert result["available"] is True
    assert result["complete"] is True
    assert result["token_deltas"][0]["delta_amount_raw"] == "150"


def test_wallet_balance_changes_detects_negative_delta():
    transaction = make_balance_transaction(
        [make_balance_record(1, "MINT_A", 250)],
        [],
    )

    result = filter_agent.analyze_wallet_transaction_balance_changes(
        "WALLET_A",
        transaction,
    )

    assert result["available"] is True
    assert result["complete"] is True
    assert result["token_deltas"][0]["delta_amount_raw"] == "-250"


def test_wallet_balance_changes_aggregates_token_accounts():
    transaction = make_balance_transaction(
        [
            make_balance_record(1, "MINT_A", 10),
            make_balance_record(2, "MINT_A", 20),
        ],
        [
            make_balance_record(1, "MINT_A", 40),
            make_balance_record(2, "MINT_A", 60),
        ],
    )

    result = filter_agent.analyze_wallet_transaction_balance_changes(
        "WALLET_A",
        transaction,
    )

    assert result["available"] is True
    assert result["complete"] is True
    assert result["token_deltas"][0]["pre_amount_raw"] == "30"
    assert result["token_deltas"][0]["post_amount_raw"] == "100"
    assert result["token_deltas"][0]["delta_amount_raw"] == "70"
    assert result["token_deltas"][0]["account_count"] == 2


def test_wallet_balance_changes_rejects_duplicate_account_index():
    transaction = make_balance_transaction(
        [
            make_balance_record(1, "MINT_A", 10),
            make_balance_record(1, "MINT_A", 20),
        ],
        [
            make_balance_record(1, "MINT_A", 40),
        ],
    )

    result = filter_agent.analyze_wallet_transaction_balance_changes(
        "WALLET_A",
        transaction,
    )

    assert result["available"] is True
    assert result["complete"] is False
    assert result["malformed_balance_records"] == 1

    # El segundo registro duplicado no debe inflar el saldo.
    assert result["token_deltas"][0]["pre_amount_raw"] == "10"
    assert result["token_deltas"][0]["post_amount_raw"] == "40"
    assert result["token_deltas"][0]["delta_amount_raw"] == "30"
    assert result["token_deltas"][0]["account_count"] == 1


def test_wallet_balance_changes_rejects_missing_owner():
    transaction = make_balance_transaction(
        [],
        [make_balance_record(1, "MINT_A", 150, owner=None)],
    )

    result = filter_agent.analyze_wallet_transaction_balance_changes(
        "WALLET_A",
        transaction,
    )

    assert result["available"] is True
    assert result["complete"] is False
    assert result["malformed_balance_records"] == 1
    assert result["token_deltas"] == []


def test_wallet_native_balance_changes_excludes_fee_for_payer():
    transaction_data = {
        "available": True,
        "transaction": {
            "message": {
                "accountKeys": ["TEST_WALLET", "OTHER_WALLET"]
            }
        },
        "meta": {
            "err": None,
            "preBalances": [1_000_000_000, 500_000_000],
            "postBalances": [899_995_000, 600_000_000],
            "fee": 5_000,
        },
    }

    result = filter_agent.analyze_wallet_native_balance_changes(
        "TEST_WALLET",
        transaction_data,
    )

    assert result["available"] is True
    assert result["fee_payer"] is True
    assert result["native_balance_delta_lamports"] == -100_005_000
    assert result["delta_excluding_network_fee_lamports"] == -100_000_000
    assert result["complete"] is True


def test_wallet_native_balance_changes_does_not_adjust_non_payer():
    transaction_data = {
        "available": True,
        "transaction": {
            "message": {
                "accountKeys": ["FEE_PAYER", "TEST_WALLET"]
            }
        },
        "meta": {
            "err": None,
            "preBalances": [1_000_000_000, 500_000_000],
            "postBalances": [999_995_000, 450_000_000],
            "fee": 5_000,
        },
    }

    result = filter_agent.analyze_wallet_native_balance_changes(
        "TEST_WALLET",
        transaction_data,
    )

    assert result["available"] is True
    assert result["fee_payer"] is False
    assert result["native_balance_delta_lamports"] == -50_000_000
    assert result["delta_excluding_network_fee_lamports"] == -50_000_000


def test_wallet_native_balance_changes_supports_parsed_account_keys():
    transaction_data = {
        "available": True,
        "transaction": {
            "message": {
                "accountKeys": [
                    {
                        "pubkey": "TEST_WALLET",
                        "signer": True,
                        "writable": True,
                    },
                    {
                        "pubkey": "OTHER_WALLET",
                        "signer": False,
                        "writable": True,
                    },
                ]
            }
        },
        "meta": {
            "err": None,
            "preBalances": [100, 200],
            "postBalances": [150, 150],
            "fee": 0,
        },
    }

    result = filter_agent.analyze_wallet_native_balance_changes(
        "TEST_WALLET",
        transaction_data,
    )

    assert result["available"] is True
    assert result["account_index"] == 0
    assert result["native_balance_delta_lamports"] == 50
    assert result["complete"] is True


def test_wallet_native_balance_changes_rejects_malformed_balances():
    transaction_data = {
        "available": True,
        "transaction": {
            "message": {
                "accountKeys": ["TEST_WALLET"]
            }
        },
        "meta": {
            "err": None,
            "preBalances": [100],
            "postBalances": [True],
            "fee": 0,
        },
    }

    result = filter_agent.analyze_wallet_native_balance_changes(
        "TEST_WALLET",
        transaction_data,
    )

    assert result["available"] is False
    assert result["complete"] is False
    assert "Malformed native SOL balance" in result["error"]


def test_wallet_native_balance_changes_rejects_duplicate_wallet_keys():
    transaction_data = {
        "available": True,
        "transaction": {
            "message": {
                "accountKeys": ["TEST_WALLET", "TEST_WALLET"]
            }
        },
        "meta": {
            "err": None,
            "preBalances": [100, 200],
            "postBalances": [100, 200],
            "fee": 0,
        },
    }

    result = filter_agent.analyze_wallet_native_balance_changes(
        "TEST_WALLET",
        transaction_data,
    )

    assert result["available"] is False
    assert result["complete"] is False
    assert "more than once" in result["error"]


def test_wrapped_sol_mint_constant():
    assert (
        filter_agent.WRAPPED_SOL_MINT
        == "So11111111111111111111111111111111111111112"
    )


def test_protocol_activity_detects_outer_pumpswap_instruction():
    transaction = make_transaction([
        {
            "programId": filter_agent.PUMPSWAP_PROGRAM,
            "accounts": ["POOL", "USER"],
            "data": "encoded_instruction",
        }
    ])

    result = filter_agent.extract_protocol_instruction_activity(
        transaction
    )

    assert result["available"] is True
    assert result["complete"] is True
    assert result["protocol_instruction_count"] == 1
    record = result["protocol_instructions"][0]
    assert record["protocol"] == "PUMPSWAP"
    assert record["instruction_location"] == ("outer", 0)
    assert record["decoded"] is False


def test_protocol_activity_detects_inner_meteora_instruction():
    transaction = make_transaction([])
    transaction["meta"]["innerInstructions"] = [
        {
            "index": 0,
            "instructions": [
                {
                    "programId": filter_agent.METEORA_DLMM_PROGRAM,
                    "accounts": ["POOL", "USER"],
                    "data": "encoded_instruction",
                }
            ],
        }
    ]

    result = filter_agent.extract_protocol_instruction_activity(
        transaction
    )

    assert result["available"] is True
    assert result["complete"] is True
    assert result["protocol_instruction_count"] == 1
    record = result["protocol_instructions"][0]
    assert record["protocol"] == "METEORA_DLMM"
    assert record["instruction_location"] == ("inner", 0, 0)


def test_protocol_activity_excludes_raydium_lock_program():
    transaction = make_transaction([
        {
            "programId": filter_agent.RAYDIUM_LOCK_PROGRAM,
            "accounts": ["LOCK"],
            "data": "encoded_instruction",
        }
    ])

    result = filter_agent.extract_protocol_instruction_activity(
        transaction
    )

    assert result["available"] is True
    assert result["protocol_instruction_count"] == 0
    assert result["complete"] is True


def test_protocol_activity_marks_malformed_inner_groups_incomplete():
    transaction = make_transaction([])
    transaction["meta"]["innerInstructions"] = [
        {"index": True, "instructions": []}
    ]

    result = filter_agent.extract_protocol_instruction_activity(
        transaction
    )

    assert result["available"] is True
    assert result["complete"] is False
    assert result["malformed_instruction_records"] == 1


def test_protocol_activity_rejects_unavailable_metadata():
    result = filter_agent.extract_protocol_instruction_activity({
        "available": False,
        "error": "RPC unavailable",
    })

    assert result["available"] is False
    assert result["complete"] is False
    assert result["protocol_instructions"] == []


def _test_anchor_base58_instruction_data(name):
    import hashlib

    alphabet = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
    raw = hashlib.sha256(
        f"global:{name}".encode("utf-8")
    ).digest()[:8]

    leading_zeros = len(raw) - len(raw.lstrip(b"\\x00"))
    number = int.from_bytes(raw, "big")
    encoded = ""

    while number:
        number, remainder = divmod(number, 58)
        encoded = alphabet[remainder] + encoded

    return ("1" * leading_zeros) + (encoded or ("" if leading_zeros else "1"))


def test_swap_decoder_identifies_pumpswap_buy():
    instruction = {
        "data": _test_anchor_base58_instruction_data("buy")
    }
    result = filter_agent.identify_protocol_swap_instruction(
        filter_agent.PUMPSWAP_PROGRAM,
        instruction,
    )

    assert result["is_swap"] is True
    assert result["protocol"] == "PUMPSWAP"
    assert result["instruction_name"] == "buy"
    assert result["trade_direction"] == "BUY"
    assert result["evidence"] == "OFFICIAL_IDL_DISCRIMINATOR"


def test_swap_decoder_identifies_pumpswap_sell_v2():
    instruction = {
        "data": _test_anchor_base58_instruction_data("sell_v2")
    }
    result = filter_agent.identify_protocol_swap_instruction(
        filter_agent.PUMPSWAP_PROGRAM,
        instruction,
    )

    assert result["is_swap"] is True
    assert result["instruction_name"] == "sell_v2"
    assert result["trade_direction"] == "SELL"


def test_swap_decoder_identifies_meteora_dlmm_swap():
    instruction = {
        "data": _test_anchor_base58_instruction_data("swap2")
    }
    result = filter_agent.identify_protocol_swap_instruction(
        filter_agent.METEORA_DLMM_PROGRAM,
        instruction,
    )

    assert result["is_swap"] is True
    assert result["protocol"] == "METEORA_DLMM"
    assert result["trade_direction"] == "UNKNOWN"


def test_swap_decoder_identifies_raydium_clmm_swap_v2():
    instruction = {
        "data": _test_anchor_base58_instruction_data("swap_v2")
    }
    result = filter_agent.identify_protocol_swap_instruction(
        filter_agent.RAYDIUM_CLMM_PROGRAM,
        instruction,
    )

    assert result["is_swap"] is True
    assert result["protocol"] == "RAYDIUM_CLMM"
    assert result["instruction_name"] == "swap_v2"
    assert result["trade_direction"] == "UNKNOWN"


def test_swap_decoder_rejects_non_swap_instruction():
    instruction = {
        "data": _test_anchor_base58_instruction_data("open_position")
    }
    result = filter_agent.identify_protocol_swap_instruction(
        filter_agent.RAYDIUM_CLMM_PROGRAM,
        instruction,
    )

    assert result["recognized_protocol"] is True
    assert result["is_swap"] is False
    assert result["trade_direction"] == "UNKNOWN"


def test_swap_decoder_rejects_malformed_data():
    result = filter_agent.identify_protocol_swap_instruction(
        filter_agent.PUMPSWAP_PROGRAM,
        {"data": "0OIl-invalid"},
    )

    assert result["recognized_protocol"] is True
    assert result["is_swap"] is False
    assert result["instruction_name"] is None


def test_protocol_activity_includes_pumpswap_buy_analysis():
    transaction = make_transaction([{
        "programId": filter_agent.PUMPSWAP_PROGRAM,
        "data": _test_anchor_base58_instruction_data("buy"),
        "accounts": [],
    }])

    result = filter_agent.extract_protocol_instruction_activity(
        transaction
    )

    assert result["available"] is True
    assert result["protocol_instruction_count"] == 1
    assert result["swap_instruction_count"] == 1

    analysis = result["protocol_instructions"][0]["swap_analysis"]
    assert analysis["is_swap"] is True
    assert analysis["instruction_name"] == "buy"
    assert analysis["trade_direction"] == "BUY"


def test_protocol_activity_includes_meteora_unknown_direction():
    transaction = make_transaction([{
        "programId": filter_agent.METEORA_DLMM_PROGRAM,
        "data": _test_anchor_base58_instruction_data("swap2"),
        "accounts": [],
    }])

    result = filter_agent.extract_protocol_instruction_activity(
        transaction
    )

    assert result["swap_instruction_count"] == 1
    analysis = result["protocol_instructions"][0]["swap_analysis"]
    assert analysis["is_swap"] is True
    assert analysis["trade_direction"] == "UNKNOWN"


def test_protocol_activity_rejects_malformed_program_id():
    transaction = make_transaction([{
        "programId": {"unexpected": "object"},
        "accounts": [],
    }])

    result = filter_agent.extract_protocol_instruction_activity(
        transaction
    )

    assert result["available"] is True
    assert result["protocol_instruction_count"] == 0
    assert result["malformed_instruction_records"] == 1
    assert result["complete"] is False


def test_protocol_activity_does_not_mark_non_swap_as_swap():
    transaction = make_transaction([{
        "programId": filter_agent.RAYDIUM_CLMM_PROGRAM,
        "data": _test_anchor_base58_instruction_data("open_position"),
        "accounts": [],
    }])

    result = filter_agent.extract_protocol_instruction_activity(
        transaction
    )

    assert result["protocol_instruction_count"] == 1
    assert result["swap_instruction_count"] == 0

    analysis = result["protocol_instructions"][0]["swap_analysis"]
    assert analysis["is_swap"] is False
    assert analysis["trade_direction"] == "UNKNOWN"


def _test_base58_encode_raw_bytes(raw):
    alphabet = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
    number = int.from_bytes(raw, "big")
    encoded = ""

    while number:
        number, remainder = divmod(number, 58)
        encoded = alphabet[remainder] + encoded

    leading_zeros = len(raw) - len(raw.lstrip(b"\\x00"))
    return ("1" * leading_zeros) + (
        encoded or ("" if leading_zeros else "1")
    )


def test_pumpswap_official_idl_discriminators():
    vectors = [
        ("buy", "66063d1201daebea", "BUY"),
        ("buy_exact_quote_in", "c62e1552b4d9e870", "BUY"),
        ("sell", "33e685a4017f83ad", "SELL"),
        ("buy_v2", "b817ee6167c5d33d", "BUY"),
        ("buy_exact_quote_in_v2", "c2ab1c46684d5b2f", "BUY"),
        ("sell_v2", "5df6823ce7e940b2", "SELL"),
    ]

    for name, expected_hex, direction in vectors:
        raw = bytes.fromhex(expected_hex)

        instruction = {
            "data": _test_base58_encode_raw_bytes(raw),
        }

        result = filter_agent.identify_protocol_swap_instruction(
            filter_agent.PUMPSWAP_PROGRAM,
            instruction,
        )

        assert result["is_swap"] is True, name
        assert result["instruction_name"] == name
        assert result["trade_direction"] == direction
        assert result["evidence"] == "OFFICIAL_IDL_DISCRIMINATOR"


def test_raydium_clmm_official_discriminator_vectors():
    vectors = [
        ("swap", "f8c69e91e17587c8"),
        ("swap_v2", "2b04ed0b1ac91e62"),
        ("swap_router_base_in", "457d73daf5baf2c4"),
    ]

    for name, expected_hex in vectors:
        instruction = {
            "data": _test_base58_encode_raw_bytes(
                bytes.fromhex(expected_hex)
            ),
        }

        result = filter_agent.identify_protocol_swap_instruction(
            filter_agent.RAYDIUM_CLMM_PROGRAM,
            instruction,
        )

        assert result["recognized_protocol"] is True, name
        assert result["is_swap"] is True, name
        assert result["instruction_name"] == name
        assert result["trade_direction"] == "UNKNOWN"
        assert result["evidence"] == "OFFICIAL_SOURCE_ANCHOR_DERIVED"


def test_meteora_dlmm_official_idl_discriminator_vectors():
    vectors = [
        ("swap", "f8c69e91e17587c8"),
        ("swap2", "414b3f4ceb5b5b88"),
        ("swap_exact_out", "fa49652126cf4bb8"),
        ("swap_exact_out2", "2bd7f784893cf351"),
        ("swap_with_price_impact", "38ade6d0ade49ccd"),
        ("swap_with_price_impact2", "4a62c0d6b1334b33"),
    ]

    for name, expected_hex in vectors:
        instruction = {
            "data": _test_base58_encode_raw_bytes(
                bytes.fromhex(expected_hex)
            )
        }

        result = filter_agent.identify_protocol_swap_instruction(
            filter_agent.METEORA_DLMM_PROGRAM,
            instruction,
        )

        assert result["recognized_protocol"] is True
        assert result["protocol"] == "METEORA_DLMM"
        assert result["is_swap"] is True
        assert result["instruction_name"] == name
        assert result["trade_direction"] == "UNKNOWN"
        assert result["evidence"] == "OFFICIAL_IDL_DISCRIMINATOR"


def test_meteora_damm_v2_official_idl_discriminator_vectors():
    vectors = [
        ("swap", "f8c69e91e17587c8"),
        ("swap2", "414b3f4ceb5b5b88"),
    ]

    for name, expected_hex in vectors:
        instruction = {
            "data": _test_base58_encode_raw_bytes(
                bytes.fromhex(expected_hex)
            )
        }

        result = filter_agent.identify_protocol_swap_instruction(
            filter_agent.METEORA_DAMM_V2_PROGRAM,
            instruction,
        )

        assert result["recognized_protocol"] is True
        assert result["protocol"] == "METEORA_DAMM_V2"
        assert result["is_swap"] is True
        assert result["instruction_name"] == name
        assert result["trade_direction"] == "UNKNOWN"
        assert result["evidence"] == "OFFICIAL_IDL_DISCRIMINATOR"


def test_wallet_history_integrates_balance_and_protocol_analysis(monkeypatch):
    monkeypatch.setattr(
        filter_agent,
        "get_transaction_signature_history",
        lambda *args, **kwargs: {
            "available": True,
            "signatures": [{"signature": "SIG_INTEGRATION", "err": None}],
            "complete": True,
            "pages_fetched": 1,
            "malformed_records": 0,
            "has_more": False,
            "error": None,
        },
    )

    details = {
        "available": True,
        "slot": 123,
        "block_time": 1700000000,
        "transaction": {
            "message": {
                "accountKeys": [
                    {"pubkey": "TEST_WALLET", "signer": True, "writable": True},
                    {"pubkey": "TOKEN_ACCOUNT_A"},
                ],
                "instructions": [],
            }
        },
        "meta": {
            "err": None,
            "innerInstructions": [],
            "preTokenBalances": [],
            "postTokenBalances": [
                {
                    "accountIndex": 1,
                    "mint": "MINT_A",
                    "owner": "TEST_WALLET",
                    "uiTokenAmount": {
                        "amount": "250",
                        "decimals": 6,
                    },
                }
            ],
            "preBalances": [1000, 500],
            "postBalances": [1100, 400],
            "fee": 0,
        },
    }

    monkeypatch.setattr(
        filter_agent,
        "get_transaction_details",
        lambda signature: details,
    )

    result = filter_agent.analyze_wallet_transaction_history(
        "TEST_WALLET",
        max_transactions=1,
    )

    assert result["transactions_analyzed"] == 1
    assert result["transfer_analysis_failures"] == 0
    assert result["token_balance_analysis_failures"] == 0
    assert result["native_balance_analysis_failures"] == 0
    assert result["protocol_analysis_failures"] == 0

    assert len(result["transactions"]) == 1
    assert result["transactions"][0]["signature"] == "SIG_INTEGRATION"

    assert len(result["token_deltas"]) == 1
    assert result["token_deltas"][0]["mint"] == "MINT_A"
    assert result["token_deltas"][0]["delta_amount_raw"] == "250"

    native = result["transactions"][0]["native_balance_analysis"]
    assert native["native_balance_delta_lamports"] == 100

    assert result["protocol_instruction_count"] == 0
    assert result["swap_instruction_count"] == 0
    assert result["analysis_complete"] is True


def test_wallet_history_aggregates_token_and_native_balances(monkeypatch):
    monkeypatch.setattr(
        filter_agent,
        "get_transaction_signature_history",
        lambda *args, **kwargs: {
            "available": True,
            "signatures": [
                {"signature": "SIG_AGG_001", "err": None},
                {"signature": "SIG_AGG_002", "err": None},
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
        lambda details: {
            "available": True,
            "transfers": [],
            "unresolved_mints": 0,
            "inconsistent_mints": 0,
            "token_instructions_seen": 0,
            "unparsed_token_instructions": 0,
            "malformed_transfer_instructions": 0,
            "instruction_analysis_complete": True,
        },
    )

    token_deltas_by_signature = {
        "SIG_AGG_001": [
            {
                "mint": "MINT_AGG",
                "delta_amount_raw": "100",
                "decimals": 6,
            }
        ],
        "SIG_AGG_002": [
            {
                "mint": "MINT_AGG",
                "delta_amount_raw": "-40",
                "decimals": 6,
            }
        ],
    }

    native_by_signature = {
        "SIG_AGG_001": {
            "available": True,
            "complete": True,
            "native_balance_delta_lamports": -10,
            "delta_excluding_network_fee_lamports": -5,
            "fee_lamports": 5,
            "fee_payer": True,
        },
        "SIG_AGG_002": {
            "available": True,
            "complete": True,
            "native_balance_delta_lamports": 30,
            "delta_excluding_network_fee_lamports": 35,
            "fee_lamports": 5,
            "fee_payer": False,
        },
    }

    monkeypatch.setattr(
        filter_agent,
        "analyze_wallet_transaction_balance_changes",
        lambda wallet, details: {
            "available": True,
            "complete": True,
            "token_deltas": token_deltas_by_signature[
                "SIG_AGG_001" if details["slot"] == 100 else "SIG_AGG_002"
            ],
        },
    )

    # Cada llamada recibe el mismo fixture de detalles; se utiliza el orden
    # de ejecución para asociar los dos resultados de forma determinista.
    token_call_index = {"value": 0}

    def token_analyzer(wallet, details):
        index = token_call_index["value"]
        token_call_index["value"] += 1
        signature = ("SIG_AGG_001", "SIG_AGG_002")[index]
        return {
            "available": True,
            "complete": True,
            "token_deltas": token_deltas_by_signature[signature],
        }

    monkeypatch.setattr(
        filter_agent,
        "analyze_wallet_transaction_balance_changes",
        token_analyzer,
    )

    native_call_index = {"value": 0}

    def native_analyzer(wallet, details):
        index = native_call_index["value"]
        native_call_index["value"] += 1
        signature = ("SIG_AGG_001", "SIG_AGG_002")[index]
        return native_by_signature[signature]

    monkeypatch.setattr(
        filter_agent,
        "analyze_wallet_native_balance_changes",
        native_analyzer,
    )

    monkeypatch.setattr(
        filter_agent,
        "extract_protocol_instruction_activity",
        lambda *args, **kwargs: {
            "available": True,
            "complete": True,
            "protocol_instructions": [],
            "protocol_instruction_count": 0,
            "swap_instruction_count": 0,
            "malformed_instruction_records": 0,
        },
    )

    result = filter_agent.analyze_wallet_transaction_history(
        "TEST_WALLET",
        max_transactions=2,
    )

    assert result["transactions_analyzed"] == 2
    assert len(result["token_deltas"]) == 2
    assert len(result["token_delta_totals"]) == 1

    token_total = result["token_delta_totals"][0]
    assert token_total["mint"] == "MINT_AGG"
    assert token_total["delta_amount_raw"] == "60"
    assert token_total["decimals"] == 6
    assert token_total["transactions_count"] == 2
    assert token_total["signatures"] == [
        "SIG_AGG_001",
        "SIG_AGG_002",
    ]

    native_total = result["native_balance_totals"]
    assert native_total["native_balance_delta_lamports"] == 20
    assert native_total["delta_excluding_network_fee_lamports"] == 30
    assert native_total["wallet_fee_lamports"] == 5
    assert native_total["network_fee_lamports_observed"] == 10
    assert native_total["transactions_count"] == 2
    assert native_total["fee_payer_transactions"] == 1
    assert native_total["complete"] is True

    assert result["token_delta_aggregation_complete"] is True
    assert result["native_balance_aggregation_complete"] is True
    assert result["analysis_complete"] is True


    # Una respuesta SPL incompleta invalida también la completitud
    # del agregado, aunque los deltas recibidos tengan formato válido.
    token_call_index["value"] = 0
    native_call_index["value"] = 0

    def incomplete_token_analyzer(wallet, details):
        index = token_call_index["value"]
        token_call_index["value"] += 1
        signature = ("SIG_AGG_001", "SIG_AGG_002")[index]
        return {
            "available": True,
            "complete": False,
            "token_deltas": token_deltas_by_signature[signature],
        }

    monkeypatch.setattr(
        filter_agent,
        "analyze_wallet_transaction_balance_changes",
        incomplete_token_analyzer,
    )

    partial_result = filter_agent.analyze_wallet_transaction_history(
        "TEST_WALLET",
        max_transactions=2,
    )

    assert partial_result["token_delta_totals"][0]["delta_amount_raw"] == "60"
    assert partial_result["token_delta_aggregation_complete"] is False
    assert partial_result["analysis_complete"] is False


def test_wallet_history_failed_transaction_invalidates_analysis_complete(
    monkeypatch,
):
    monkeypatch.setattr(
        filter_agent,
        "get_transaction_signature_history",
        lambda *args, **kwargs: {
            "available": True,
            "signatures": [
                {
                    "signature": "SIG_FAILED",
                    "err": {"InstructionError": [0, "Custom"]},
                }
            ],
            "complete": True,
            "pages_fetched": 1,
            "malformed_records": 0,
            "has_more": False,
            "error": None,
        },
    )

    result = filter_agent.analyze_wallet_transaction_history(
        "TEST_WALLET",
        max_transactions=1,
    )

    assert result["available"] is True
    assert result["failed_transactions"] == 1
    assert result["successful_transactions"] == 0
    assert result["history_complete"] is True
    assert result["analysis_complete"] is False


def test_get_transaction_signatures_keeps_cursor_when_last_metadata_is_malformed(
    monkeypatch,
):
    monkeypatch.setattr(filter_agent, "_last_rpc_errors", {})

    def mock_rpc_call(method, params):
        assert method == "getSignaturesForAddress"
        assert params[0] == "TEST_WALLET"
        assert params[1]["limit"] == 2

        return [
            {
                "signature": "SIG_001",
                "blockTime": 1700000000,
                "slot": 100,
                "err": None,
            },
            {
                "signature": "SIG_002",
                "blockTime": "INVALID",
                "slot": 101,
                "err": None,
            },
        ]

    monkeypatch.setattr(filter_agent, "rpc_call", mock_rpc_call)

    result = filter_agent.get_transaction_signatures(
        "TEST_WALLET",
        limit=2,
    )

    assert result["available"] is True
    assert result["signatures_received"] == 1
    assert result["signatures"][0]["signature"] == "SIG_001"
    assert result["malformed_records"] == 1
    assert result["has_more"] is True
    assert result["next_before"] == "SIG_002"


def test_get_transaction_signatures_rejects_whitespace_signature(
    monkeypatch,
):
    monkeypatch.setattr(filter_agent, "_last_rpc_errors", {})

    def mock_rpc_call(method, params):
        return [
            {
                "signature": "SIG_001",
                "blockTime": 1700000000,
                "slot": 100,
                "err": None,
            },
            {
                "signature": "   ",
                "blockTime": 1700000001,
                "slot": 101,
                "err": None,
            },
        ]

    monkeypatch.setattr(filter_agent, "rpc_call", mock_rpc_call)

    result = filter_agent.get_transaction_signatures(
        "TEST_WALLET",
        limit=2,
    )

    assert result["available"] is True
    assert result["signatures_received"] == 1
    assert result["malformed_records"] == 1
    assert result["has_more"] is True
    assert result["next_before"] is None


def test_signature_history_stops_when_rpc_last_cursor_is_unusable(
    monkeypatch,
):
    monkeypatch.setattr(filter_agent, "_last_rpc_errors", {})

    def mock_rpc_call(method, params):
        return [
            {
                "signature": "SIG_001",
                "blockTime": 1700000000,
                "slot": 100,
                "err": None,
            },
            {
                "signature": "   ",
                "blockTime": 1700000001,
                "slot": 101,
                "err": None,
            },
        ]

    monkeypatch.setattr(filter_agent, "rpc_call", mock_rpc_call)

    result = filter_agent.get_transaction_signature_history(
        "TEST_WALLET",
        max_signatures=10,
        page_size=2,
        max_pages=3,
    )

    assert result["available"] is True
    assert result["signatures_received"] == 1
    assert result["signatures"][0]["signature"] == "SIG_001"
    assert result["pages_fetched"] == 1
    assert result["complete"] is False
    assert result["has_more"] is True
    assert result["next_before"] is None
    assert result["error"] == "Pagination cursor unavailable"


def test_main_writes_filter_statuses_and_fails_closed(
    tmp_path, monkeypatch
):
    import json
    from agents import filter as filter_agent

    input_file = tmp_path / "scout_candidates.json"
    output_file = tmp_path / "filter_results.json"

    candidates = [
        {"mint": "SyntheticMintPassed123", "symbol": "PASS"},
        {"mint": "SyntheticMintReview123", "symbol": "REVIEW"},
        {"mint": "SyntheticMintRejected123", "symbol": "REJECT"},
        {"mint": "SyntheticMintError123", "symbol": "ERROR"},
    ]

    input_file.write_text(
        json.dumps(candidates),
        encoding="utf-8",
    )

    monkeypatch.setattr(filter_agent, "INPUT_FILE", input_file)
    monkeypatch.setattr(filter_agent, "OUTPUT_FILE", output_file)

    # Evita esperas entre candidatos.
    monkeypatch.setattr(
        filter_agent.time,
        "sleep",
        lambda *args, **kwargs: None,
    )

    expected_statuses = {
        "SyntheticMintPassed123": "PASSED",
        "SyntheticMintReview123": "REVIEW",
        "SyntheticMintRejected123": "REJECTED",
    }

    def fake_analyze_token(candidate):
        mint = candidate["mint"]

        if mint == "SyntheticMintError123":
            raise RuntimeError("Synthetic analysis failure")

        return {
            "mint": mint,
            "symbol": candidate["symbol"],
            "status": expected_statuses[mint],
            "reasons": [],
        }

    monkeypatch.setattr(
        filter_agent,
        "analyze_token",
        fake_analyze_token,
    )

    filter_agent.main()

    assert output_file.exists()

    results = json.loads(
        output_file.read_text(encoding="utf-8")
    )

    assert len(results) == 4

    by_mint = {
        result["mint"]: result
        for result in results
    }

    assert by_mint["SyntheticMintPassed123"]["status"] == "PASSED"
    assert by_mint["SyntheticMintReview123"]["status"] == "REVIEW"
    assert by_mint["SyntheticMintRejected123"]["status"] == "REJECTED"

    # Los errores inesperados deben fallar de forma segura.
    error_result = by_mint["SyntheticMintError123"]

    assert error_result["status"] == "REVIEW"
    assert error_result["checks"]["locker_verified"] is False
    assert error_result["checks"]["lp_verification"]["available"] is False
    assert "Synthetic analysis failure" in error_result["error"]


def _policy_validation_artifacts(tmp_path, comparison_id):
    artifacts = []
    for gate in ("BACKTEST", "SHADOW", "PAPER_COMPARISON"):
        filename = f"{gate.lower()}-report.json"
        raw = json.dumps({
            "gate": gate, "comparison_id": comparison_id, "passed": True,
        }, sort_keys=True).encode("utf-8")
        (tmp_path / filename).write_bytes(raw)
        artifacts.append({
            "gate": gate,
            "file": filename,
            "sha256": hashlib.sha256(raw).hexdigest(),
        })
    return {"passed": True, "comparison_id": comparison_id, "artifacts": artifacts}


def test_filter_loads_versioned_adaptive_thresholds(tmp_path, monkeypatch):
    from agents import adaptive_policy

    policy_path = tmp_path / "adaptive_policy.json"
    proposal = adaptive_policy.propose_policy(
        policy_path,
        {
            "max_top_holder_pct": 17.0,
            "max_top10_holders_pct": 42.0,
            "critical_top10_pct": 66.0,
            "min_lp_locked_pct": 58.0,
            "min_meaningful_pool_usd": 1750.0,
        },
        "Verified FILTER policy test.",
    )
    adaptive_policy.activate_policy(
        policy_path,
        proposal["proposal_id"],
        _policy_validation_artifacts(tmp_path, "filter-test-001"),
    )

    input_path = tmp_path / "scout_candidates.json"
    output_path = tmp_path / "filter_results.json"
    input_path.write_text(
        json.dumps([{"mint": "MintA", "symbol": "TEST"}]),
        encoding="utf-8",
    )

    monkeypatch.setattr(filter_agent, "analyze_token", lambda candidate: {
        "mint": candidate["mint"],
        "symbol": candidate["symbol"],
        "status": "PASSED",
        "reasons": [],
    })
    monkeypatch.setattr(filter_agent, "DELAY_SECONDS", 0)
    monkeypatch.setattr(filter_agent, "INPUT_FILE", input_path)
    monkeypatch.setattr(filter_agent, "OUTPUT_FILE", output_path)
    monkeypatch.setattr(filter_agent, "MAX_TOP_HOLDER_PCT", 20.0)
    monkeypatch.setattr(filter_agent, "MAX_TOP10_HOLDERS_PCT", 50.0)
    monkeypatch.setattr(filter_agent, "CRITICAL_TOP10_PCT", 70.0)
    monkeypatch.setattr(filter_agent, "MIN_LP_LOCKED_PCT", 50.0)
    monkeypatch.setattr(filter_agent, "MIN_MEANINGFUL_POOL_USD", 1000.0)
    monkeypatch.setattr(
        filter_agent.settings, "ADAPTIVE_POLICY_FILE", policy_path
    )

    filter_agent.main()

    assert filter_agent.MAX_TOP_HOLDER_PCT == 17.0
    assert filter_agent.MAX_TOP10_HOLDERS_PCT == 42.0
    assert filter_agent.CRITICAL_TOP10_PCT == 66.0
    assert filter_agent.MIN_LP_LOCKED_PCT == 58.0
    assert filter_agent.MIN_MEANINGFUL_POOL_USD == 1750.0

    results = json.loads(output_path.read_text(encoding="utf-8"))
    assert results[0]["filter_policy_version"] == 1
    assert results[0]["filter_policy_snapshot"] == {
        "max_top_holder_pct": 17.0,
        "max_top10_holders_pct": 42.0,
        "critical_top10_pct": 66.0,
        "min_lp_locked_pct": 58.0,
        "min_meaningful_pool_usd": 1750.0,
    }


def test_filter_fails_closed_on_corrupt_adaptive_policy(tmp_path, monkeypatch):
    policy_path = tmp_path / "adaptive_policy.json"
    policy_path.write_text("{invalid", encoding="utf-8")
    input_path = tmp_path / "scout_candidates.json"
    output_path = tmp_path / "filter_results.json"
    input_path.write_text("[]", encoding="utf-8")

    monkeypatch.setattr(filter_agent, "INPUT_FILE", input_path)
    monkeypatch.setattr(filter_agent, "OUTPUT_FILE", output_path)
    monkeypatch.setattr(
        filter_agent.settings, "ADAPTIVE_POLICY_FILE", policy_path
    )

    filter_agent.main()

    assert output_path.read_text(encoding="utf-8") == "[]"



def test_verified_pool_and_vault_exclusions_are_explicit_and_deterministic():
    lp_verification = {
        "markets": [
            {
                "pool": "VerifiedPoolPDA",
                "pool_pda_verified": True,
                "pool_data": {
                    "pool_base_token_account": "VerifiedBaseVault",
                    "pool_quote_token_account": "VerifiedQuoteVault",
                },
            },
            {
                "pool": "UnverifiedPool",
                "pool_verified": True,
                "pair_verified": False,
                "pool_data": {
                    "pool_base_token_account": "UnverifiedVault",
                },
            },
        ]
    }

    result = filter_agent.collect_verified_pool_vault_exclusions(
        lp_verification
    )

    assert result == {
        "pool_authorities": ["VerifiedPoolPDA"],
        "vault_accounts": [
            "VerifiedBaseVault",
            "VerifiedQuoteVault",
        ],
    }


def test_holder_concentration_excludes_verified_pool_and_vault_supply(
    monkeypatch,
):
    mint_bytes = bytes([1]) * 32
    mint = filter_agent.base58_encode(mint_bytes)
    pool_authority = filter_agent.base58_encode(bytes([3]) * 32)

    def token_account(authority_byte, raw_amount):
        raw = bytearray(165)
        raw[0:32] = mint_bytes
        raw[32:64] = bytes([authority_byte]) * 32
        raw[64:72] = raw_amount.to_bytes(8, "little")
        return bytes(raw)

    account_payloads = {
        "POOL_AUTHORITY_ACCOUNT": token_account(3, 300),
        "NORMAL_HOLDER_ACCOUNT": token_account(2, 100),
    }
    calls = []

    def mock_rpc_call(method, params):
        calls.append((method, params))
        if method == "getTokenSupply":
            return {
                "value": {
                    "amount": "1000",
                    "decimals": 0,
                }
            }
        if method == "getTokenLargestAccounts":
            return {
                "value": [
                    {"address": "DIRECT_VAULT_ACCOUNT", "amount": "200"},
                    {"address": "POOL_AUTHORITY_ACCOUNT", "amount": "300"},
                    {"address": "NORMAL_HOLDER_ACCOUNT", "amount": "100"},
                ]
            }
        if method == "getMultipleAccounts":
            return {
                "value": [
                    {
                        "owner": TOKEN_PROGRAM,
                        "data": "ignored",
                        "test_address": "POOL_AUTHORITY_ACCOUNT",
                    },
                    {
                        "owner": TOKEN_PROGRAM,
                        "data": "ignored",
                        "test_address": "NORMAL_HOLDER_ACCOUNT",
                    },
                ]
            }
        raise AssertionError(f"Unexpected RPC method: {method}")

    monkeypatch.setattr(filter_agent, "_last_rpc_errors", {})
    monkeypatch.setattr(filter_agent, "rpc_call", mock_rpc_call)
    monkeypatch.setattr(
        filter_agent,
        "decode_account_data",
        lambda account: account_payloads[account["test_address"]],
    )

    result = filter_agent.get_rpc_holder_data(
        mint,
        excluded_accounts=["DIRECT_VAULT_ACCOUNT"],
        excluded_authorities=[pool_authority],
    )

    assert result["available"] is True
    assert result["authority_analysis_available"] is True
    assert result["top1_account_pct"] == 20.0
    assert result["top20_accounts_pct"] == 20.0
    assert result["top1_authority_pct"] == 20.0
    assert result["top20_authorities_pct"] == 20.0
    assert result["eligible_holder_supply"] == 500.0
    assert result["excluded_pool_vault_account_count"] == 2
    assert result["excluded_pool_authority_accounts"] == 1
    assert result["excluded_pool_vault_balance_raw"] == "500"
    assert result["eligible_accounts_checked"] == 1
    assert result["eligible_authorities_checked"] == 1

    method_names = [method for method, _ in calls]
    assert method_names == [
        "getTokenSupply",
        "getTokenLargestAccounts",
        "getMultipleAccounts",
    ]
