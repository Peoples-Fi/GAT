import math
import os
from pathlib import Path
from dotenv import load_dotenv
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"

load_dotenv(ROOT / ".env")


# ============================================================
# SOLANA RPC
# ============================================================

def _build_solana_rpc_url(helius_api_key, fallback_url):
    """Build a Helius URL, preserving an explicitly configured Helius host."""
    api_key = (
        helius_api_key.strip()
        if isinstance(helius_api_key, str)
        else ""
    )
    configured_url = (
        fallback_url.strip()
        if isinstance(fallback_url, str)
        else ""
    )

    if api_key:
        if configured_url:
            try:
                parsed = urlsplit(configured_url)
                hostname = (parsed.hostname or "").lower()
                is_helius_host = (
                    hostname == "helius-rpc.com"
                    or hostname.endswith(".helius-rpc.com")
                )
                has_unsafe_authority = (
                    parsed.username is not None
                    or parsed.password is not None
                    or parsed.port is not None
                    or bool(parsed.fragment)
                )
            except ValueError:
                raise ValueError(
                    "SOLANA_RPC_URL de Helius contiene una URL inválida."
                ) from None

            if is_helius_host:
                if parsed.scheme != "https" or has_unsafe_authority:
                    raise ValueError(
                        "SOLANA_RPC_URL de Helius debe usar HTTPS "
                        "sin credenciales, puerto ni fragmento."
                    )

                query = parse_qsl(parsed.query, keep_blank_values=True)
                configured_keys = [
                    value for key, value in query if key == "api-key"
                ]
                if len(configured_keys) > 1:
                    raise ValueError(
                        "SOLANA_RPC_URL contiene parámetros api-key duplicados."
                    )
                if configured_keys and configured_keys[0] != api_key:
                    raise ValueError(
                        "HELIUS_API_KEY no coincide con la clave de SOLANA_RPC_URL."
                    )
                if not configured_keys:
                    query.append(("api-key", api_key))

                return urlunsplit((
                    "https",
                    parsed.netloc,
                    parsed.path or "/",
                    urlencode(query),
                    "",
                ))

        return (
            "https://mainnet.helius-rpc.com/?"
            + urlencode({"api-key": api_key})
        )

    return configured_url


HELIUS_API_KEY = os.getenv("HELIUS_API_KEY", "").strip()
SOLANA_RPC_URL = _build_solana_rpc_url(
    HELIUS_API_KEY,
    os.getenv("SOLANA_RPC_URL", ""),
)
SOLANA_WS_URL = os.getenv("SOLANA_WS_URL", "").strip()


def _positive_float_env(name, default):
    try:
        value = float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default

    return value if value > 0 and math.isfinite(value) else default


def _positive_int_env(name, default):
    try:
        value = int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default

    return value if value >= 1 else default


def _bounded_float_env(name, default, minimum, maximum):
    try:
        value = float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default

    if not math.isfinite(value):
        return default

    return value if minimum <= value <= maximum else default


def _bool_env(name, default=False):
    value = os.getenv(name)

    if value is None:
        return default

    return value.strip().lower() in {"1", "true", "yes", "on"}


# ============================================================
# CONTINUOUS LISTENER SERVICE
# ============================================================

# Desactivado por defecto para evitar consumo WebSocket global accidental.
GAT_LISTENER_ENABLED = (
    os.getenv("GAT_LISTENER_ENABLED", "false").strip().lower()
    in {"1", "true", "yes", "on"}
)

GAT_CYCLE_INTERVAL_SECONDS = _positive_float_env(
    "GAT_CYCLE_INTERVAL_SECONDS",
    300.0,
)

GAT_LISTENER_BATCH_WINDOW_SECONDS = _positive_float_env(
    "GAT_LISTENER_BATCH_WINDOW_SECONDS",
    3.0,
)

GAT_LISTENER_EVENT_QUEUE_SIZE = _positive_int_env(
    "GAT_LISTENER_EVENT_QUEUE_SIZE",
    1000,
)

GAT_LISTENER_MAX_BATCH_SIZE = _positive_int_env(
    "GAT_LISTENER_MAX_BATCH_SIZE",
    100,
)

GAT_LISTENER_WORKER_COUNT = min(
    32,
    _positive_int_env("GAT_LISTENER_WORKER_COUNT", 4),
)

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

# Helius Free allowance is 1M credits/month; keep 10% headroom by default.
HELIUS_RPC_MONTHLY_CREDIT_LIMIT = min(
    1_000_000,
    _positive_int_env("GAT_HELIUS_MONTHLY_CREDIT_LIMIT", 900_000),
)
HELIUS_RPC_CREDIT_CYCLE_START_DAY = min(
    31,
    _positive_int_env("GAT_HELIUS_CREDIT_CYCLE_START_DAY", 1),
)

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
# PAPER TRADING
# ============================================================

# Desactivado por defecto: se habilitará solo tras validar el motor.
PAPER_TRADING_ENABLED = _bool_env(
    "GAT_PAPER_TRADING_ENABLED",
    False,
)

# Las posiciones PAPER nunca dependen de que Grok esté disponible para salir.
PAPER_INVALID_QUOTE_WRITE_OFF_CYCLES = min(
    1000, _positive_int_env("GAT_PAPER_INVALID_QUOTE_WRITE_OFF_CYCLES", 3)
)
PAPER_LIQUIDITY_COLLAPSE_RATIO = _bounded_float_env(
    "GAT_PAPER_LIQUIDITY_COLLAPSE_RATIO", 0.10, 0.0, 0.50
)
PAPER_LIQUIDITY_IMPACT_BPS = _bounded_float_env(
    "GAT_PAPER_LIQUIDITY_IMPACT_BPS", 2500.0, 0.0, 10000.0
)
PAPER_PESSIMISTIC_EXTRA_SLIPPAGE_BPS = _bounded_float_env(
    "GAT_PAPER_PESSIMISTIC_EXTRA_SLIPPAGE_BPS", 300.0, 0.0, 5000.0
)
PAPER_PESSIMISTIC_MAX_SLIPPAGE_BPS = _bounded_float_env(
    "GAT_PAPER_PESSIMISTIC_MAX_SLIPPAGE_BPS", 5000.0, 100.0, 10000.0
)

PAPER_INITIAL_CAPITAL = _positive_float_env(
    "GAT_PAPER_INITIAL_CAPITAL",
    INITIAL_CAPITAL,
)

# Costes asumidos por lado, no tarifas garantizadas de un DEX.
PAPER_COMMISSION_RATE = _bounded_float_env(
    "GAT_PAPER_COMMISSION_RATE",
    0.003,
    0.0,
    0.05,
)

PAPER_SLIPPAGE_BPS = _bounded_float_env(
    "GAT_PAPER_SLIPPAGE_BPS",
    100.0,
    0.0,
    5000.0,
)

PAPER_STOP_LOSS_PCT = _bounded_float_env(
    "GAT_PAPER_STOP_LOSS_PCT",
    15.0,
    0.1,
    95.0,
)

PAPER_TAKE_PROFIT_PCT = _bounded_float_env(
    "GAT_PAPER_TAKE_PROFIT_PCT",
    30.0,
    0.1,
    1000.0,
)

PAPER_MAX_HOLD_HOURS = _positive_float_env(
    "GAT_PAPER_MAX_HOLD_HOURS",
    24.0,
)

PAPER_MAX_PRICE_AGE_SECONDS = _positive_float_env(
    "GAT_PAPER_MAX_PRICE_AGE_SECONDS",
    60.0,
)

PAPER_REENTRY_COOLDOWN_SECONDS = _positive_int_env(
    "GAT_PAPER_REENTRY_COOLDOWN_SECONDS",
    3600,
)

PAPER_MIN_POSITION_USD = _positive_float_env(
    "GAT_PAPER_MIN_POSITION_USD",
    1.0,
)

PAPER_STATE_FILE = DATA_DIR / "paper_trading_state.json"
PAPER_OUTPUT_FILE = DATA_DIR / "paper_trading_results.json"
ADAPTIVE_POLICY_FILE = DATA_DIR / "adaptive_strategy_policy.json"


# ============================================================
# GROK / xAI LLM ADAPTER
# ============================================================

GAT_LLM_ENABLED = _bool_env("GAT_LLM_ENABLED", False)

# Secret: nunca registrar ni imprimir este valor.
XAI_API_KEY = os.getenv("XAI_API_KEY", "").strip()

XAI_BASE_URL = os.getenv(
    "XAI_BASE_URL",
    "https://api.x.ai/v1",
).strip().rstrip("/")

XAI_MODEL = os.getenv("XAI_MODEL", "grok-4.7").strip()

GAT_LLM_TIMEOUT_SECONDS = _bounded_float_env(
    "GAT_LLM_TIMEOUT_SECONDS",
    30.0,
    1.0,
    120.0,
)

# Grok Director performs structured decisions and optional X/Web searches.
# Keep its longer timeout isolated from other LLM integrations.
# xAI recommends streaming and >=900s for agentic reasoning requests.
GAT_GROK_DIRECTOR_TIMEOUT_SECONDS = _bounded_float_env(
    "GAT_GROK_DIRECTOR_TIMEOUT_SECONDS",
    900.0,
    1.0,
    900.0,
)

GAT_LLM_MAX_OUTPUT_TOKENS = min(
    8192,
    _positive_int_env("GAT_LLM_MAX_OUTPUT_TOKENS", 1200),
)

GAT_LLM_MAX_INPUT_CHARS = min(
    100000,
    _positive_int_env("GAT_LLM_MAX_INPUT_CHARS", 30000),
)

GAT_LLM_TOOLS_ENABLED = _bool_env(
    "GAT_LLM_TOOLS_ENABLED",
    False,
)

GAT_LLM_MAX_TOOL_CALLS = min(
    10,
    _positive_int_env("GAT_LLM_MAX_TOOL_CALLS", 3),
)

# False evita almacenar las respuestas de GAT en xAI por defecto.
GAT_LLM_STORE_RESPONSES = _bool_env(
    "GAT_LLM_STORE_RESPONSES",
    False,
)

# Descubrimiento autónomo de tokens mediante búsquedas server-side de xAI.
# Requiere activación independiente; no habilita herramientas del Director.
GAT_GROK_SCOUT_ENABLED = _bool_env(
    "GAT_GROK_SCOUT_ENABLED",
    False,
)
GAT_GROK_SCOUT_SOURCE = os.getenv(
    "GAT_GROK_SCOUT_SOURCE",
    "x_search",
).strip().lower()

# Grok Director es la inteligencia analítica obligatoria de cada ciclo.
# Se puede deshabilitar explícitamente para diagnóstico, pero RANKER/RISK
# bloquearán candidatos mientras no exista una decisión válida de Grok.
GAT_GROK_DIRECTOR_ENABLED = _bool_env(
    "GAT_GROK_DIRECTOR_ENABLED",
    False,
)
GAT_GROK_DIRECTOR_BATCH_SIZE = min(
    10,
    _positive_int_env("GAT_GROK_DIRECTOR_BATCH_SIZE", 10),
)
GAT_GROK_DIRECTOR_MAX_REQUESTS_PER_UTC_DAY = min(
    10000,
    _positive_int_env("GAT_GROK_DIRECTOR_MAX_REQUESTS_PER_UTC_DAY", 2000),
)
GAT_GROK_DIRECTOR_MAX_COST_USD_PER_UTC_DAY = _bounded_float_env(
    "GAT_GROK_DIRECTOR_MAX_COST_USD_PER_UTC_DAY", 0.25, 0.01, 100.0
)
# Precios base por millón de tokens para grok-4.7 (≤200k prompt tokens).
# Si xAI cambia el modelo o su tarifa, los valores son configurables por entorno.
GAT_GROK_DIRECTOR_INPUT_USD_PER_MILLION = _bounded_float_env(
    "GAT_GROK_DIRECTOR_INPUT_USD_PER_MILLION", 2.0, 0.0, 1000.0
)
GAT_GROK_DIRECTOR_CACHED_INPUT_USD_PER_MILLION = _bounded_float_env(
    "GAT_GROK_DIRECTOR_CACHED_INPUT_USD_PER_MILLION", 0.5, 0.0, 1000.0
)
GAT_GROK_DIRECTOR_OUTPUT_USD_PER_MILLION = _bounded_float_env(
    "GAT_GROK_DIRECTOR_OUTPUT_USD_PER_MILLION", 6.0, 0.0, 1000.0
)
GAT_GROK_DIRECTOR_SEARCH_COST_ESTIMATE_USD = _bounded_float_env(
    "GAT_GROK_DIRECTOR_SEARCH_COST_ESTIMATE_USD", 0.01, 0.0, 10.0
)
GAT_GROK_DIRECTOR_REASONING_EFFORT = os.getenv(
    "GAT_GROK_DIRECTOR_REASONING_EFFORT", "low"
).strip().lower()
if GAT_GROK_DIRECTOR_REASONING_EFFORT not in {"low", "medium", "high"}:
    raise ValueError("GAT_GROK_DIRECTOR_REASONING_EFFORT inválido.")
GAT_GROK_DIRECTOR_SEARCH_ENABLED = _bool_env(
    "GAT_GROK_DIRECTOR_SEARCH_ENABLED",
    False,
)

GAT_GROK_DIRECTOR_OUTPUT_FILE = DATA_DIR / "grok_director_results.json"
GAT_GROK_DIRECTOR_USAGE_FILE = DATA_DIR / "grok_director_usage.json"
GAT_GROK_DIRECTOR_HISTORY_FILE = DATA_DIR / "grok_director_history.jsonl"
GAT_GROK_AB_SHADOW_FILE = DATA_DIR / "grok_ab_shadow.jsonl"

# Umbral único compartido por ANALYST/RANKER/RISK.
MIN_OPPORTUNITY_SCORE = _bounded_float_env(
    "GAT_MIN_OPPORTUNITY_SCORE", 60.0, 0.0, 100.0
)

# Definición operacional de rug para BI; se etiqueta solo con 24h completas
# o cuando se observa antes un evento de pérdida extrema.
BI_RUG_LIQUIDITY_DROP_PCT = _bounded_float_env(
    "GAT_BI_RUG_LIQUIDITY_DROP_PCT", 80.0, 1.0, 100.0
)
BI_RUG_PRICE_DROP_PCT = _bounded_float_env(
    "GAT_BI_RUG_PRICE_DROP_PCT", 90.0, 1.0, 100.0
)
BI_RUG_HORIZON_HOURS = _positive_float_env(
    "GAT_BI_RUG_HORIZON_HOURS", 24.0
)
BI_MIN_INDEPENDENT_MINTS = min(
    100000, _positive_int_env("GAT_BI_MIN_INDEPENDENT_MINTS", 30)
)
BI_RUG_MAX_OBSERVATION_GAP_SECONDS = _positive_float_env(
    "GAT_BI_RUG_MAX_OBSERVATION_GAP_SECONDS", 3600.0
)
BI_OUTCOME_LABELS_ENABLED = _bool_env(
    "GAT_BI_OUTCOME_LABELS_ENABLED", True
)
BI_OUTCOME_LABELS_FILE = DATA_DIR / "bi_outcome_labels.json"
BI_FILTER_METRICS_ENABLED = _bool_env(
    "GAT_BI_FILTER_METRICS_ENABLED", True
)
BI_FILTER_METRICS_FILE = DATA_DIR / "bi_filter_metrics.json"
BI_REFERENCE_NOTIONAL_USD = _positive_float_env(
    "GAT_BI_REFERENCE_NOTIONAL_USD", 2.0
)
BI_SIGNAL_MODEL_ENABLED = _bool_env(
    "GAT_BI_SIGNAL_MODEL_ENABLED", True
)
BI_SIGNAL_MODEL_FILE = DATA_DIR / "bi_signal_model.json"
BI_SIGNAL_MODEL_MIN_MINTS = min(
    100000, _positive_int_env("GAT_BI_SIGNAL_MODEL_MIN_MINTS", 30)
)
BI_GROK_VALUE_ENABLED = _bool_env(
    "GAT_BI_GROK_VALUE_ENABLED", True
)
BI_GROK_VALUE_FILE = DATA_DIR / "bi_grok_value_monthly.json"

# Incubadora Listener: solo programas de launchpad explícitamente reconocidos.
GAT_LISTENER_KNOWN_LAUNCHPAD_PROGRAM_IDS = tuple(
    item.strip()
    for item in os.getenv(
        "GAT_LISTENER_KNOWN_LAUNCHPAD_PROGRAM_IDS",
        "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P",
    ).split(",")
    if item.strip()
)
GAT_LISTENER_INCUBATOR_ENABLED = _bool_env(
    "GAT_LISTENER_INCUBATOR_ENABLED", True
)
GAT_LISTENER_INCUBATOR_POLL_SECONDS = _positive_float_env(
    "GAT_LISTENER_INCUBATOR_POLL_SECONDS", 10.0
)
GAT_LISTENER_INCUBATOR_MAX_PENDING = min(
    100000, _positive_int_env("GAT_LISTENER_INCUBATOR_MAX_PENDING", 5000)
)
GAT_LISTENER_INCUBATOR_STATE_FILE = DATA_DIR / "listener_incubator_state.json"
GAT_LISTENER_INCUBATOR_OBSERVATIONS_FILE = (
    DATA_DIR / "listener_incubator_observations.jsonl"
)
GAT_LISTENER_INCUBATOR_MAX_BATCH_SIZE = min(
    100, _positive_int_env("GAT_LISTENER_INCUBATOR_MAX_BATCH_SIZE", 20)
)

# Máximo una propuesta adaptativa por semana y un parámetro por propuesta.
GAT_ADAPTIVE_MAX_PROPOSALS_PER_UTC_WEEK = min(
    1, _positive_int_env("GAT_ADAPTIVE_MAX_PROPOSALS_PER_UTC_WEEK", 1)
)



# ============================================================
# BI HISTORICAL MARKET DATA (READ ONLY)
# ============================================================

BI_MARKET_DATA_ENABLED = _bool_env(
    "GAT_BI_MARKET_DATA_ENABLED",
    True,
)

BI_MARKET_DATA_INTERVAL_SECONDS = _positive_float_env(
    "GAT_BI_MARKET_DATA_INTERVAL_SECONDS",
    300.0,
)

BI_MARKET_DATA_FILE = DATA_DIR / "market_ohlcv.jsonl"

GECKOTERMINAL_BASE_URL = (
    "https://api.geckoterminal.com/api/v2"
)
GECKOTERMINAL_NETWORK = "solana"
GECKOTERMINAL_TIMEOUT = _positive_float_env(
    "GAT_GECKOTERMINAL_TIMEOUT",
    20.0,
)
# Margen conservador frente al límite público variable de GeckoTerminal.
GECKOTERMINAL_MIN_INTERVAL_SECONDS = _positive_float_env(
    "GAT_GECKOTERMINAL_MIN_INTERVAL_SECONDS",
    7.0,
)
GECKOTERMINAL_MAX_RETRIES = min(
    5,
    _positive_int_env("GAT_GECKOTERMINAL_MAX_RETRIES", 3),
)
GECKOTERMINAL_MAX_PAGES = min(
    10,
    _positive_int_env("GAT_GECKOTERMINAL_MAX_PAGES", 3),
)

# GMGN solo utiliza la API Key normal para consultas de mercado.
# Nunca se carga ni se requiere GMGN_PRIVATE_KEY.
GMGN_API_KEY = os.getenv("GMGN_API_KEY", "").strip()
GMGN_CLI_PATH = os.getenv("GMGN_CLI_PATH", "gmgn-cli").strip()
GMGN_TIMEOUT = _positive_float_env(
    "GAT_GMGN_TIMEOUT",
    30.0,
)
BI_GMGN_ENABLED = _bool_env(
    "GAT_BI_GMGN_ENABLED",
    False,
)

BI_MARKET_DATA_MAX_REQUESTS_PER_CYCLE = min(
    20,
    _positive_int_env(
        "GAT_BI_MARKET_DATA_MAX_REQUESTS_PER_CYCLE",
        4,
    ),
)

# ============================================================
# WALLET INTELLIGENCE (READ ONLY; DISABLED BY DEFAULT)
# ============================================================

GAT_WALLET_INTELLIGENCE_ENABLED = _bool_env(
    "GAT_WALLET_INTELLIGENCE_ENABLED",
    False,
)
# Operator attestation only; no automatic Helius account-quota API is called.
GAT_WALLET_INTELLIGENCE_QUOTA_CONFIRMED = _bool_env(
    "GAT_WALLET_INTELLIGENCE_QUOTA_CONFIRMED",
    False,
)
GAT_WALLET_INTELLIGENCE_INTERVAL_SECONDS = _positive_float_env(
    "GAT_WALLET_INTELLIGENCE_INTERVAL_SECONDS",
    86400.0,
)
WALLET_INTELLIGENCE_TIMEOUT_SECONDS = min(
    15.0,
    _positive_float_env("GAT_WALLET_INTELLIGENCE_TIMEOUT_SECONDS", 10.0),
)
WALLET_INTELLIGENCE_MAX_REQUESTS_PER_CYCLE = min(
    9,
    _positive_int_env("GAT_WALLET_INTELLIGENCE_MAX_REQUESTS_PER_CYCLE", 9),
)
WALLET_INTELLIGENCE_PARSED_SCAN_MAX_TRANSACTIONS = min(
    1000,
    _positive_int_env("GAT_WALLET_INTELLIGENCE_PARSED_SCAN_MAX_TRANSACTIONS", 1000),
)
WALLET_INTELLIGENCE_MAX_TRANSACTIONS = min(
    100,
    _positive_int_env("GAT_WALLET_INTELLIGENCE_MAX_TRANSACTIONS", 100),
)
WALLET_INTELLIGENCE_MAX_EARLY_WALLETS = min(
    5,
    _positive_int_env("GAT_WALLET_INTELLIGENCE_MAX_EARLY_WALLETS", 5),
)
WALLET_INTELLIGENCE_MAX_CREDITS_PER_DAY = min(
    150,
    _positive_int_env("GAT_WALLET_INTELLIGENCE_MAX_CREDITS_PER_DAY", 150),
)
WALLET_INTELLIGENCE_CACHE_SECONDS = _positive_float_env(
    "GAT_WALLET_INTELLIGENCE_CACHE_SECONDS",
    86400.0,
)
def _wallet_intelligence_rpc_url(explicit_url):
    """Require a separate explicit endpoint for plan-gated wallet research."""
    return explicit_url.strip() if isinstance(explicit_url, str) else ""


WALLET_INTELLIGENCE_RPC_URL = _wallet_intelligence_rpc_url(
    os.getenv("GAT_WALLET_INTELLIGENCE_RPC_URL", "")
)


# ============================================================
# LP VERIFIER
# ============================================================

LP_VERIFIER_TIMEOUT = 20


# ============================================================
# DATA FILES
# ============================================================

SCOUT_INPUT = DATA_DIR / "scout_candidates.json"
SCOUT_EVALUATIONS_FILE = DATA_DIR / "scout_evaluations.jsonl"
SCOUT_WATCHLIST_OUTPUT = DATA_DIR / "scout_watchlist.json"
OPPORTUNITY_RANKER_OUTPUT = DATA_DIR / "opportunity_rankings.json"
FILTER_OUTPUT = DATA_DIR / "filter_results.json"
ANALYST_INPUT = FILTER_OUTPUT
ANALYST_OUTPUT = DATA_DIR / "analyst_results.json"
RISK_INPUT = OPPORTUNITY_RANKER_OUTPUT
RISK_OUTPUT = DATA_DIR / "risk_results.json"
EXECUTOR_INPUT = RISK_OUTPUT
EXECUTOR_OUTPUT = DATA_DIR / "execution_results.json"
LOGGER_OUTPUT = DATA_DIR / "gat_history.jsonl"
WALLET_INTELLIGENCE_OUTPUT = DATA_DIR / "wallet_intelligence_report.json"
WALLET_INTELLIGENCE_BUDGET_FILE = DATA_DIR / "wallet_intelligence_budget.json"
HELIUS_RPC_MONTHLY_BUDGET_FILE = DATA_DIR / "helius_rpc_monthly_budget.json"


# ============================================================
# SAFETY
# ============================================================

LIVE_TRADING_ENABLED = False
