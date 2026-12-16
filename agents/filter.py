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

# Public compatibility facade. Components share this namespace so
# existing imports and monkeypatches continue to work.
_FILTER_COMPONENTS = (
    "filter_holders.py",
    "filter_assessment.py",
    "filter_rpc.py",
    "filter_token_accounts.py",
    "filter_liquidity.py",
    "filter_wallet_history.py",
    "filter_holder_analysis.py",
    "filter_security_analysis.py",
    "filter_pipeline.py",
)

for _component_name in _FILTER_COMPONENTS:
    _component_path = Path(__file__).with_name(_component_name)
    _component_source = _component_path.read_text(encoding="utf-8")
    exec(compile(_component_source, str(_component_path), 'exec'), globals())

del _component_name, _component_path, _component_source, _FILTER_COMPONENTS
