import os
from pathlib import Path
from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"

load_dotenv(ROOT / ".env")


# ============================================================
# SOLANA RPC
# ============================================================

SOLANA_RPC_URL = os.getenv("SOLANA_RPC_URL", "").strip()

try:
    RPC_MAX_HTTP_REQUESTS = max(
        1,
        int(os.getenv("GAT_RPC_MAX_HTTP_REQUESTS", "500")),
    )
except (TypeError, ValueError):
    RPC_MAX_HTTP_REQUESTS = 500


# ============================================================
# SCOUT
# ============================================================

DEXSCREENER_BASE_URL = "https://api.dexscreener.com"
SCOUT_TIMEOUT = 15
SCOUT_BATCH_SIZE = 30

SCOUT_SEARCH_QUERIES = [
    item.strip()
    for item in os.getenv("SCOUT_SEARCH_QUERIES", "").split(",")
    if item.strip()
]

SCOUT_STRATEGIES = {
    "EARLY-STAGE": {
        "min_age_hours": 0.25,
        "max_age_hours": 24,
        "min_liquidity_usd": 15_000,
        "min_volume_1h_usd": 25_000,
        "min_market_cap_usd": 25_000,
        "max_market_cap_usd": 300_000,
        "min_price_change_1h": -60,
        "max_price_change_1h": 250,
    },
    "ESTABLISHED": {
        "min_age_hours": 6,
        "max_age_hours": 720,
        "min_liquidity_usd": 40_000,
        "min_volume_1h_usd": 50_000,
        "min_market_cap_usd": 300_000,
        "max_market_cap_usd": 20_000_000,
        "min_price_change_1h": -35,
        "max_price_change_1h": 80,
    },
}


# ============================================================
# FILTER
# ============================================================

FILTER_TIMEOUT = 20
FILTER_DELAY_SECONDS = 1.5

MAX_TOP_HOLDER_PCT = 20.0
MAX_TOP10_HOLDERS_PCT = 50.0
CRITICAL_TOP10_PCT = 70.0

MAX_AUTHORITIES_TO_ANALYZE = 3
MAX_TRANSACTIONS_PER_AUTHORITY = 20

MIN_LP_LOCKED_PCT = 50.0
MIN_MEANINGFUL_POOL_USD = 1000.0

RPC_MIN_INTERVAL_SECONDS = 0.5
RPC_MAX_ATTEMPTS = 4
RPC_MAX_RETRY_WAIT = 20

MAX_METEORA_POSITIONS_TO_PROCESS = 5000


# ============================================================
# RISK
# ============================================================

INITIAL_CAPITAL = 40.0
MAX_RISK_PER_TRADE_PCT = 1.0
MAX_DAILY_LOSS_PCT = 3.0
MAX_TOTAL_EXPOSURE_PCT = 20.0
MAX_OPEN_POSITIONS = 3


# ============================================================
# LP VERIFIER
# ============================================================

LP_VERIFIER_TIMEOUT = 20


# ============================================================
# DATA FILES
# ============================================================

SCOUT_INPUT = DATA_DIR / "scout_candidates.json"
FILTER_OUTPUT = DATA_DIR / "filter_results.json"
ANALYST_INPUT = FILTER_OUTPUT
ANALYST_OUTPUT = DATA_DIR / "analyst_results.json"
RISK_INPUT = ANALYST_OUTPUT
RISK_OUTPUT = DATA_DIR / "risk_results.json"
EXECUTOR_INPUT = RISK_OUTPUT
EXECUTOR_OUTPUT = DATA_DIR / "execution_results.json"
LOGGER_OUTPUT = DATA_DIR / "gat_history.jsonl"


# ============================================================
# SAFETY
# ============================================================

LIVE_TRADING_ENABLED = False
