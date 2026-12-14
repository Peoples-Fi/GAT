
import os
import time
import requests
import math
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path


from config import settings
from agents import strategy_lab
import tempfile

BASE_URL = settings.DEXSCREENER_BASE_URL

STRATEGIES = settings.SCOUT_STRATEGIES

SEARCH_QUERIES = settings.SCOUT_SEARCH_QUERIES

HEADERS = {"User-Agent": "GAT-Scout/1.0"}
TIMEOUT = settings.SCOUT_TIMEOUT
BATCH_SIZE = settings.SCOUT_BATCH_SIZE


SCOUT_DATA_DIR = Path(__file__).resolve().parents[1] / "data"
SCOUT_HISTORY_FILE = SCOUT_DATA_DIR / "scout_history.json"
SCOUT_OUTPUT_FILE = SCOUT_DATA_DIR / "scout_candidates.json"
SCOUT_WATCHLIST_FILE = SCOUT_DATA_DIR / "scout_watchlist.json"
SCOUT_MARKET_OBSERVATIONS_FILE = SCOUT_DATA_DIR / "market_observations.jsonl"
SCOUT_EVALUATIONS_FILE = SCOUT_DATA_DIR / "scout_evaluations.jsonl"

REEVALUATION_INTERVAL_SECONDS = 1800
SIGNIFICANT_CHANGE_PCT = 25.0
PRICE_CHANGE_DELTA = 20.0


def load_scout_history():
    """Carga el historial persistente de tokens."""
    if not SCOUT_HISTORY_FILE.exists():
        return {}

    try:
        with SCOUT_HISTORY_FILE.open("r", encoding="utf-8") as file:
            history = json.load(file)

        return history if isinstance(history, dict) else {}

    except (OSError, json.JSONDecodeError):
        print("[SCOUT HISTORY] Could not read history. Starting empty.")
        return {}


def save_scout_history(history):
    """Guarda el historial persistentemente mediante escritura atómica."""
    if not isinstance(history, dict):
        raise ValueError("El historial SCOUT debe ser un diccionario.")

    history_path = Path(SCOUT_HISTORY_FILE)
    history_path.parent.mkdir(parents=True, exist_ok=True)

    temp_path = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=history_path.parent,
            prefix=f".{history_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as file:
            temp_path = Path(file.name)

            json.dump(
                history,
                file,
                indent=2,
                ensure_ascii=False,
                allow_nan=False,
            )

            file.flush()
            os.fsync(file.fileno())

        # Publica el archivo completo de forma atómica.
        os.replace(temp_path, history_path)
        temp_path = None

    finally:
        if temp_path is not None:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass


def has_significant_market_change(current, previous):
    """Detecta cambios importantes en las métricas del token."""
    if not isinstance(previous, dict):
        return True

    for key in ("liquidity", "volume_1h", "market_cap"):
        current_value = current.get(key)
        previous_value = previous.get(key)

        if current_value is None or previous_value is None:
            continue

        if previous_value == 0:
            if current_value != 0:
                return True
            continue

        change_pct = (
            abs(current_value - previous_value)
            / abs(previous_value)
        ) * 100

        if change_pct >= SIGNIFICANT_CHANGE_PCT:
            return True

    current_change = current.get("price_change_1h")
    previous_change = previous.get("price_change_1h")

    if current_change is not None and previous_change is not None:
        if abs(current_change - previous_change) >= PRICE_CHANGE_DELTA:
            return True

    return False


def should_analyze_token(record, metrics):
    """Decide si un token nuevo o conocido debe reevaluarse."""
    if not isinstance(record, dict):
        return True

    last_analyzed = record.get("last_analyzed_at")

    if not last_analyzed:
        return True

    try:
        last_time = datetime.fromisoformat(last_analyzed)

        if last_time.tzinfo is None:
            last_time = last_time.replace(tzinfo=timezone.utc)

        elapsed = (
            datetime.now(timezone.utc) - last_time
        ).total_seconds()

    except (TypeError, ValueError):
        return True

    if elapsed >= REEVALUATION_INTERVAL_SECONDS:
        return True

    return has_significant_market_change(
        metrics,
        record.get("last_analyzed_metrics"),
    )

def get_json_result(url, params=None):
    """
    Ejecuta una petición y distingue respuestas válidas de errores.
    No devuelve cuerpos de error ni información sensible del proveedor.
    """
    try:
        response = requests.get(
            url,
            params=params,
            headers=HEADERS,
            timeout=TIMEOUT,
        )
        response.raise_for_status()

    except requests.RequestException as exc:
        status_code = getattr(
            getattr(exc, "response", None),
            "status_code",
            None,
        )

        if status_code is not None:
            error = f"HTTP_ERROR_{status_code}"
        else:
            error = f"REQUEST_ERROR_{type(exc).__name__}"

        print(f"[API ERROR] {error}")
        return {
            "ok": False,
            "data": None,
            "error": error,
        }

    try:
        payload = response.json()
    except ValueError:
        print("[API ERROR] INVALID_JSON")
        return {
            "ok": False,
            "data": None,
            "error": "INVALID_JSON",
        }

    if not isinstance(payload, (dict, list)):
        print("[API ERROR] INVALID_SCHEMA")
        return {
            "ok": False,
            "data": None,
            "error": "INVALID_SCHEMA",
        }

    return {
        "ok": True,
        "data": payload,
        "error": None,
    }


def get_json(url, params=None):
    """
    Mantiene la interfaz anterior para consumidores existentes.
    Devuelve JSON válido o None ante errores.
    """
    result = get_json_result(url, params=params)
    return result["data"] if result["ok"] else None


def save_candidates(results):
    output = []

    for strategy, tokens in results.items():
        for item in tokens:
            if item["status"] != "QUALIFIED":
                continue

            metrics = item["metrics"]

            output.append({
                "strategy": strategy,
                "strategy_version": item.get("strategy_version", 0),
                "score": item["score"],
                "mint": metrics["address"],
                "symbol": metrics["symbol"],
                "name": metrics["name"],
                "pair_address": metrics["pair_address"],
                "liquidity": metrics["liquidity"],
                "market_cap": metrics["market_cap"],
                "volume_1h": metrics["volume_1h"],
                "age_hours": metrics["age_hours"],
                "price_usd": metrics.get("price_usd"),
                "price_observed_at": metrics.get("price_observed_at"),
                "price_timestamp_quality": metrics.get(
                    "price_timestamp_quality", "UNKNOWN"
                ),
                "price_timestamp_field": metrics.get("price_timestamp_field"),
                "market_observed_at": metrics.get("market_observed_at"),
                "sources": metrics["sources"],
                "grok_discovery": metrics.get("grok_discovery"),
            })

    # Una misma dirección puede calificar en más de una estrategia.
    unique = {}

    for candidate in output:
        mint = candidate["mint"]

        if mint not in unique:
            unique[mint] = candidate
        else:
            unique[mint]["strategies"] = sorted(set(
                unique[mint].get(
                    "strategies",
                    [unique[mint]["strategy"]],
                ) + [candidate["strategy"]]
            ))

    for candidate in unique.values():
        candidate.setdefault(
            "strategies",
            [candidate["strategy"]]
        )

    output_file = Path(SCOUT_OUTPUT_FILE)
    output_file.parent.mkdir(parents=True, exist_ok=True)

    temp_path = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=output_file.parent,
            prefix=f".{output_file.name}.",
            suffix=".tmp",
            delete=False,
        ) as file:
            temp_path = Path(file.name)

            json.dump(
                list(unique.values()),
                file,
                indent=2,
                ensure_ascii=False,
                allow_nan=False,
            )

            file.flush()
            os.fsync(file.fileno())

        os.replace(temp_path, output_file)
        temp_path = None

    finally:
        if temp_path is not None:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass

    print(f"\\n[SCOUT] Candidates saved: {len(unique)}")
    print(f"[SCOUT] File: {output_file}")



def save_watchlist(results):
    """Persiste candidatos WATCHLIST sin incorporarlos al flujo de FILTER."""
    if not isinstance(results, dict):
        raise ValueError("Los resultados WATCHLIST deben ser un diccionario.")

    qualified_mints = {
        item.get("metrics", {}).get("address")
        for tokens in results.values()
        for item in tokens
        if isinstance(item, dict)
        and item.get("status") == "QUALIFIED"
        and isinstance(item.get("metrics"), dict)
        and isinstance(item.get("metrics", {}).get("address"), str)
    }

    unique = {}

    for strategy, tokens in results.items():
        if not isinstance(tokens, list):
            continue

        for item in tokens:
            if not isinstance(item, dict) or item.get("status") != "WATCHLIST":
                continue

            metrics = item.get("metrics")
            if not isinstance(metrics, dict):
                continue

            mint = metrics.get("address")
            if not isinstance(mint, str) or not mint.strip():
                continue

            mint = mint.strip()
            # Una calificación QUALIFIED en cualquier estrategia tiene
            # precedencia y evita duplicar el mismo mint en WATCHLIST.
            if mint in qualified_mints:
                continue

            candidate = {
                "status": "WATCHLIST",
                "strategy": strategy,
                "strategies": [strategy],
                "strategy_version": item.get("strategy_version", 0),
                "score": item.get("score"),
                "mint": mint,
                "symbol": metrics.get("symbol"),
                "name": metrics.get("name"),
                "pair_address": metrics.get("pair_address"),
                "liquidity": metrics.get("liquidity"),
                "market_cap": metrics.get("market_cap"),
                "volume_1h": metrics.get("volume_1h"),
                "age_hours": metrics.get("age_hours"),
                "price_usd": metrics.get("price_usd"),
                "price_observed_at": metrics.get("price_observed_at"),
                "price_timestamp_quality": metrics.get(
                    "price_timestamp_quality", "UNKNOWN"
                ),
                "price_timestamp_field": metrics.get("price_timestamp_field"),
                "market_observed_at": metrics.get("market_observed_at"),
                "sources": metrics.get("sources", []),
                "reasons": item.get("reasons", []),
                "grok_discovery": metrics.get("grok_discovery"),
            }

            if mint not in unique:
                unique[mint] = candidate
                continue

            existing = unique[mint]
            existing["strategies"] = sorted(set(
                existing["strategies"] + [strategy]
            ))
            existing["reasons"] = list(dict.fromkeys(
                existing["reasons"] + candidate["reasons"]
            ))
            existing["sources"] = sorted(set(
                existing["sources"] + candidate["sources"]
            ))

    output_file = Path(SCOUT_WATCHLIST_FILE)
    output_file.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=output_file.parent,
            prefix=f".{output_file.name}.",
            suffix=".tmp",
            delete=False,
        ) as file:
            temp_path = Path(file.name)
            json.dump(
                list(unique.values()),
                file,
                indent=2,
                ensure_ascii=False,
                allow_nan=False,
            )
            file.flush()
            os.fsync(file.fileno())

        os.replace(temp_path, output_file)
        temp_path = None

    finally:
        if temp_path is not None:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass

    print(f"[SCOUT] WATCHLIST saved: {len(unique)}")
    print(f"[SCOUT] WATCHLIST file: {output_file}")
    return len(unique)


def as_list(data):
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("pairs", "tokens", "data"):
            if isinstance(data.get(key), list):
                return data[key]
    return []


def add_token(found, address, source):
    """Registra una dirección Solana una sola vez y conserva sus fuentes."""
    if not address or not isinstance(address, str):
        return

    address = address.strip()
    if not address:
        return

    if address not in found:
        found[address] = set()

    found[address].add(source)


class DiscoveryResults(dict):
    """Diccionario compatible que conserva el estado de cada fuente."""

    def __init__(self):
        super().__init__()
        self.query_status = {
            "successful_sources": [],
            "failed_sources": [],
        }


class PairResults(list):
    """Lista compatible que conserva el estado de cada lote consultado."""

    def __init__(self):
        super().__init__()
        self.query_status = {
            "successful_batches": [],
            "failed_batches": [],
        }


def has_supported_list_payload(data):
    """Comprueba que la respuesta tenga una estructura reconocida."""
    if isinstance(data, list):
        return True

    if isinstance(data, dict):
        return any(
            isinstance(data.get(key), list)
            for key in ("pairs", "tokens", "data")
        )

    return False


def discover_tokens():
    """Combina feeds y registra por separado los errores de cada fuente."""
    found = DiscoveryResults()

    sources = [
        (
            "LATEST PROFILES",
            f"{BASE_URL}/token-profiles/latest/v1",
        ),
        (
            "LATEST BOOSTS",
            f"{BASE_URL}/token-boosts/latest/v1",
        ),
        (
            "TOP BOOSTS",
            f"{BASE_URL}/token-boosts/top/v1",
        ),
        (
            "COMMUNITY TAKEOVERS",
            f"{BASE_URL}/community-takeovers/latest/v1",
        ),
    ]

    for source_name, url in sources:
        result = get_json_result(url)

        if not result["ok"]:
            found.query_status["failed_sources"].append({
                "source": source_name,
                "error": result["error"],
            })
            time.sleep(0.25)
            continue

        data = result["data"]

        if not has_supported_list_payload(data):
            found.query_status["failed_sources"].append({
                "source": source_name,
                "error": "INVALID_SCHEMA",
            })
            time.sleep(0.25)
            continue

        found.query_status["successful_sources"].append(source_name)

        for item in as_list(data):
            if not isinstance(item, dict):
                continue

            if item.get("chainId") != "solana":
                continue

            add_token(
                found,
                item.get("tokenAddress"),
                source_name,
            )

        time.sleep(0.25)

    # Búsquedas configuradas por el usuario.
    for query in SEARCH_QUERIES:
        source_name = f"SEARCH: {query}"

        result = get_json_result(
            f"{BASE_URL}/latest/dex/search",
            params={"q": query},
        )

        if not result["ok"]:
            found.query_status["failed_sources"].append({
                "source": source_name,
                "error": result["error"],
            })
            time.sleep(0.25)
            continue

        data = result["data"]

        if not has_supported_list_payload(data):
            found.query_status["failed_sources"].append({
                "source": source_name,
                "error": "INVALID_SCHEMA",
            })
            time.sleep(0.25)
            continue

        found.query_status["successful_sources"].append(source_name)

        for pair in as_list(data):
            if not isinstance(pair, dict):
                continue

            if pair.get("chainId") != "solana":
                continue

            base = pair.get("baseToken") or {}
            if not isinstance(base, dict):
                continue

            add_token(
                found,
                base.get("address"),
                source_name,
            )

        time.sleep(0.25)

    return found


def fetch_pairs(token_addresses):
    """Consulta lotes y conserva errores sin alterar el contrato de lista."""
    results = PairResults()

    for start in range(0, len(token_addresses), BATCH_SIZE):
        batch = token_addresses[start:start + BATCH_SIZE]
        addresses = ",".join(batch)

        url = f"{BASE_URL}/tokens/v1/solana/{addresses}"
        result = get_json_result(url)

        if not result["ok"]:
            results.query_status["failed_batches"].append({
                "addresses": list(batch),
                "error": result["error"],
            })
            time.sleep(0.25)
            continue

        data = result["data"]

        if not has_supported_list_payload(data):
            results.query_status["failed_batches"].append({
                "addresses": list(batch),
                "error": "INVALID_SCHEMA",
            })
            time.sleep(0.25)
            continue

        results.query_status["successful_batches"].append(
            list(batch)
        )
        results.extend(as_list(data))
        time.sleep(0.25)

    return results


def number(value, default=None):
    try:
        if value is None:
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def select_best_pair(address, pairs):
    """Elige el pool con mayor liquidez donde el token sea base."""
    matching = []

    for pair in pairs:
        base = pair.get("baseToken") or {}

        if (
            pair.get("chainId") == "solana"
            and base.get("address") == address
        ):
            liquidity = number(
                (pair.get("liquidity") or {}).get("usd"),
                0,
            )
            matching.append((liquidity, pair))

    if not matching:
        return None

    matching.sort(key=lambda item: item[0], reverse=True)
    return matching[0][1]


def _provider_price_timestamp(pair):
    """Return only an explicit provider timestamp; never substitute query time."""
    now = datetime.now(timezone.utc)
    for field in (
        "priceUpdatedAt",
        "priceObservedAt",
        "lastTradeAt",
        "lastTradeTimestamp",
        "updatedAt",
    ):
        value = pair.get(field)
        parsed = None
        if isinstance(value, str):
            try:
                parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError:
                parsed = None
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            try:
                epoch = float(value)
                if epoch > 10_000_000_000:
                    epoch /= 1000.0
                if math.isfinite(epoch) and epoch > 0:
                    parsed = datetime.fromtimestamp(epoch, timezone.utc)
            except (OverflowError, OSError, ValueError):
                parsed = None

        if parsed is None or parsed.tzinfo is None:
            continue
        parsed = parsed.astimezone(timezone.utc)
        if parsed <= now + timedelta(seconds=5):
            return parsed.isoformat(), field

    return None, None


def extract_metrics(pair):
    now = datetime.now(timezone.utc)
    now_ms = now.timestamp() * 1000
    provider_timestamp, provider_timestamp_field = _provider_price_timestamp(pair)

    created_at = number(pair.get("pairCreatedAt"))
    age_hours = (
        (now_ms - created_at) / 3_600_000
        if created_at is not None and created_at > 0
        else None
    )

    txns = pair.get("txns") or {}
    h1_txns = txns.get("h1") or {}

    volume = pair.get("volume") or {}
    price_change = pair.get("priceChange") or {}
    liquidity = pair.get("liquidity") or {}

    base = pair.get("baseToken") or {}

    return {
        "address": base.get("address"),
        "name": base.get("name", "Unknown"),
        "symbol": base.get("symbol", "UNKNOWN"),
        "pair_address": pair.get("pairAddress"),
        "dex": pair.get("dexId"),
        "url": pair.get("url"),
        "price_usd": number(pair.get("priceUsd")),
        "price_observed_at": provider_timestamp,
        "price_timestamp_quality": (
            "PROVIDER" if provider_timestamp is not None else "UNKNOWN"
        ),
        "price_timestamp_field": provider_timestamp_field,
        "market_observed_at": now.isoformat(),
        "market_cap": number(pair.get("marketCap")),
        "liquidity": number(liquidity.get("usd"), 0),
        "volume_1h": number(volume.get("h1"), 0),
        "price_change_1h": number(price_change.get("h1")),
        "age_hours": age_hours,
        "buys_1h": number(h1_txns.get("buys"), 0),
        "sells_1h": number(h1_txns.get("sells"), 0),
    }



def append_market_observation(metrics):
    """Agrega una observación de mercado sin sobrescribir las anteriores."""
    import math

    if not isinstance(metrics, dict):
        return False

    mint = metrics.get("address")
    pair_address = metrics.get("pair_address")
    observed_at = (
        metrics.get("market_observed_at")
        or metrics.get("price_observed_at")
    )

    if not all(
        isinstance(value, str) and value.strip()
        for value in (mint, pair_address, observed_at)
    ):
        return False

    def finite_number(value):
        if (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value)
        ):
            return value
        return None

    observation = {
        "schema_version": 1,
        "source": "dexscreener",
        "chain": "solana",
        "mint": mint.strip(),
        "symbol": metrics.get("symbol"),
        "name": metrics.get("name"),
        "pair_address": pair_address.strip(),
        "dex": metrics.get("dex"),
        "observed_at": observed_at,
        "price_observed_at": metrics.get("price_observed_at"),
        "price_timestamp_quality": metrics.get(
            "price_timestamp_quality", "UNKNOWN"
        ),
        "price_timestamp_field": metrics.get("price_timestamp_field"),
        "price_usd": finite_number(metrics.get("price_usd")),
        "liquidity_usd": finite_number(metrics.get("liquidity")),
        "market_cap_usd": finite_number(metrics.get("market_cap")),
        "volume_1h_usd": finite_number(metrics.get("volume_1h")),
        "age_hours": finite_number(metrics.get("age_hours")),
        "price_change_1h_pct": finite_number(
            metrics.get("price_change_1h")
        ),
        "buys_1h": finite_number(metrics.get("buys_1h")),
        "sells_1h": finite_number(metrics.get("sells_1h")),
    }

    output_file = Path(SCOUT_MARKET_OBSERVATIONS_FILE)
    output_file.parent.mkdir(parents=True, exist_ok=True)

    with output_file.open("a", encoding="utf-8") as file:
        json.dump(
            observation,
            file,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        )
        file.write("\n")
        file.flush()

    return True


def capture_first_market_observation(record, metrics):
    """Fija una sola vez el primer precio válido observado por GAT."""
    import math

    if not isinstance(record, dict) or not isinstance(metrics, dict):
        return False

    # Este dato es inmutable una vez capturado.
    if record.get("first_market_price_usd") is not None:
        return False

    price = metrics.get("price_usd")
    provider_price_at = metrics.get("price_observed_at")
    observed_at = (
        metrics.get("market_observed_at")
        or provider_price_at
    )
    pair_address = metrics.get("pair_address")

    if (
        isinstance(price, bool)
        or not isinstance(price, (int, float))
        or not math.isfinite(price)
        or price <= 0
        or not isinstance(observed_at, str)
        or not observed_at.strip()
        or not isinstance(pair_address, str)
        or not pair_address.strip()
    ):
        return False

    record["first_market_observation_at"] = observed_at
    record["first_market_price_observed_at"] = provider_price_at
    record["first_market_price_timestamp_quality"] = metrics.get(
        "price_timestamp_quality", "UNKNOWN"
    )
    record["first_market_price_usd"] = float(price)
    record["first_market_liquidity_usd"] = (
        float(metrics["liquidity"])
        if isinstance(metrics.get("liquidity"), (int, float))
        and not isinstance(metrics.get("liquidity"), bool)
        and math.isfinite(metrics["liquidity"])
        and metrics["liquidity"] > 0
        else None
    )
    record["first_market_pair_address"] = pair_address.strip()
    record["first_market_dex"] = metrics.get("dex")
    record["first_market_source"] = "dexscreener"

    if record.get("bi_tracking_origin") == "DISCOVERED_AFTER_BI_ENABLEMENT":
        record["first_market_price_context"] = (
            "FIRST_CYCLE_AFTER_DISCOVERY"
        )
    else:
        record["first_market_price_context"] = (
            "BASELINE_AFTER_BI_ENABLEMENT"
        )

    return True


def append_scout_event(event):
    """Guarda eventos de SCOUT en JSONL sin sobrescribir eventos anteriores."""
    if not isinstance(event, dict):
        return False

    for field in ("event_type", "mint", "observed_at"):
        value = event.get(field)
        if not isinstance(value, str) or not value.strip():
            return False

    output_file = Path(SCOUT_EVALUATIONS_FILE)
    output_file.parent.mkdir(parents=True, exist_ok=True)

    with output_file.open("a", encoding="utf-8") as file:
        json.dump(
            event,
            file,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        )
        file.write("\n")
        file.flush()

    return True


def append_scout_evaluation(
    metrics,
    record,
    strategy,
    status,
    score,
    reasons,
    strategy_version=0,
):
    """Archiva cada resultado estratégico, también WATCHLIST y REJECTED."""
    import math

    def finite_number(value):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return float(value) if math.isfinite(value) else None

    if not isinstance(metrics, dict) or not isinstance(record, dict):
        return False

    if (
        isinstance(strategy_version, bool)
        or not isinstance(strategy_version, int)
        or strategy_version < 0
    ):
        return False

    sources = metrics.get("sources")
    if not isinstance(sources, (list, tuple, set)):
        sources = []

    if not isinstance(reasons, (list, tuple)):
        reasons = []

    event = {
        "schema_version": 1,
        "event_type": "SCOUT_STRATEGY_EVALUATION",
        "source": "gat_scout",
        "chain": "solana",
        "mint": metrics.get("address"),
        "symbol": metrics.get("symbol"),
        "name": metrics.get("name"),
        "pair_address": metrics.get("pair_address"),
        "dex": metrics.get("dex"),
        "observed_at": (
            metrics.get("market_observed_at")
            or metrics.get("price_observed_at")
        ),
        "price_observed_at": metrics.get("price_observed_at"),
        "price_timestamp_quality": metrics.get(
            "price_timestamp_quality", "UNKNOWN"
        ),
        "price_timestamp_field": metrics.get("price_timestamp_field"),
        "first_seen_at": record.get("first_seen_at"),
        "first_market_observation_at": record.get(
            "first_market_observation_at"
        ),
        "first_market_price_observed_at": record.get(
            "first_market_price_observed_at"
        ),
        "first_market_price_timestamp_quality": record.get(
            "first_market_price_timestamp_quality", "UNKNOWN"
        ),
        "bi_tracking_origin": record.get("bi_tracking_origin"),
        "first_market_price_context": record.get(
            "first_market_price_context"
        ),
        "first_market_price_usd": finite_number(
            record.get("first_market_price_usd")
        ),
        "first_market_liquidity_usd": finite_number(
            record.get("first_market_liquidity_usd")
        ),
        "first_market_pair_address": record.get(
            "first_market_pair_address"
        ),
        "discovery_sources": sorted(
            str(source) for source in sources if source
        ),
        "strategy": str(strategy),
        "strategy_version": strategy_version,
        "status": str(status),
        "score": finite_number(score),
        "reasons": [str(reason) for reason in reasons],
        "price_usd": finite_number(metrics.get("price_usd")),
        "liquidity_usd": finite_number(metrics.get("liquidity")),
        "market_cap_usd": finite_number(metrics.get("market_cap")),
        "volume_1h_usd": finite_number(metrics.get("volume_1h")),
        "price_change_1h_pct": finite_number(
            metrics.get("price_change_1h")
        ),
        "age_hours": finite_number(metrics.get("age_hours")),
        "buys_1h": finite_number(metrics.get("buys_1h")),
        "sells_1h": finite_number(metrics.get("sells_1h")),
    }

    if not isinstance(event["observed_at"], str):
        event["observed_at"] = datetime.now(timezone.utc).isoformat()

    return append_scout_event(event)



def evaluate(metrics, rules, watchlist=None):
    """Evalúa el token con umbrales estratégicos y criterios WATCHLIST."""
    if watchlist is None:
        watchlist = strategy_lab.BASELINE_PROFILE["scout"]["watchlist"]

    age = metrics["age_hours"]
    liquidity = metrics["liquidity"]
    volume = metrics["volume_1h"]
    market_cap = metrics["market_cap"]
    change = metrics["price_change_1h"]

    # La ausencia de métricas esenciales nunca se considera válida.
    if any(value is None for value in (age, market_cap, change)):
        return "REJECTED", ["Missing essential market data"]

    checks = {
        "age": rules["min_age_hours"] <= age <= rules["max_age_hours"],
        "liquidity": liquidity >= rules["min_liquidity_usd"],
        "volume": volume >= rules["min_volume_1h_usd"],
        "market_cap": (
            rules["min_market_cap_usd"]
            <= market_cap
            <= rules["max_market_cap_usd"]
        ),
        "price_change": (
            rules["min_price_change_1h"]
            <= change
            <= rules["max_price_change_1h"]
        ),
    }

    failed = [key for key, passed in checks.items() if not passed]

    if not failed:
        return "QUALIFIED", []

    # Una antigüedad fuera del rango nunca pasa a WATCHLIST.
    if not checks["age"]:
        return "REJECTED", [f"Age outside range: {age:.2f}h"]

    near_ratio = watchlist["near_min_ratio"]
    near_liquidity = (
        liquidity >= rules["min_liquidity_usd"] * near_ratio
    )
    near_volume = (
        volume >= rules["min_volume_1h_usd"] * near_ratio
    )

    near_market_cap = (
        rules["min_market_cap_usd"]
        * watchlist["market_cap_min_ratio"]
        <= market_cap
        <= rules["max_market_cap_usd"]
        * watchlist["market_cap_max_multiplier"]
    )

    margin = watchlist["price_change_margin_pct"]
    near_price = (
        rules["min_price_change_1h"] - margin
        <= change
        <= rules["max_price_change_1h"] + margin
    )

    if (
        near_liquidity
        and near_volume
        and near_market_cap
        and near_price
    ):
        return "WATCHLIST", [
            f"Near-threshold: {key}" for key in failed
        ]

    return "REJECTED", [
        f"Failed: {key}" for key in failed
    ]


def calculate_score(metrics, profile=None):
    """
    Score adaptable de actividad entre 0 y 100.

    No representa seguridad ni probabilidad de éxito.
    Recibe el bloque SCOUT o el perfil estratégico completo.
    """
    if profile is None:
        profile = strategy_lab.BASELINE_PROFILE["scout"]
    elif "scout" in profile:
        profile = profile["scout"]

    weights = profile["score_weights"]
    scales = profile["score_scales"]

    liquidity = metrics["liquidity"]
    volume = metrics["volume_1h"]
    age = metrics["age_hours"]
    change = metrics["price_change_1h"]
    buys = metrics["buys_1h"]
    sells = metrics["sells_1h"]

    liquidity_score = (
        min(liquidity / scales["liquidity_target_usd"], 1)
        * weights["liquidity"]
    )

    volume_score = (
        min(volume / scales["volume_target_usd"], 1)
        * weights["volume"]
    )

    age_score = 0.0
    if age is not None:
        age_score = (
            min(age / scales["age_target_hours"], 1)
            * weights["age"]
        )

    stability_score = 0.0
    if change is not None:
        stability_score = max(
            0.0,
            weights["stability"]
            - abs(change) / scales["stability_change_pct"],
        )

    total_txns = buys + sells
    balance_score = 0.0

    if total_txns > 0:
        buy_ratio = buys / total_txns
        balance_score = max(
            0.0,
            weights["balance"]
            - abs(0.5 - buy_ratio) * 2 * weights["balance"],
        )

    score = (
        liquidity_score
        + volume_score
        + age_score
        + stability_score
        + balance_score
    )

    return round(min(score, 100), 2)



def print_results(results):
    for strategy, tokens in results.items():
        print(f"\n--- {strategy} ---")

        for status in ("QUALIFIED", "WATCHLIST", "REJECTED"):
            selected = [
                item for item in tokens
                if item["status"] == status
            ]

            print(f"{status}: {len(selected)}")

            if status == "REJECTED":
                # Los rechazados no compiten en el ranking.
                for item in selected[:5]:
                    m = item["metrics"]
                    print(
                        f"  [REJECTED] {m['symbol']} | "
                        f"Mint: {m['address']} | "
                        f"Reasons: {'; '.join(item['reasons'])}"
                    )
                continue

            selected.sort(
                key=lambda item: item["score"],
                reverse=True,
            )

            for item in selected:
                m = item["metrics"]

                print(
                    f"  [{status}] {m['symbol']} | "
                    f"Score: {item['score']:.1f}/100"
                )
                print(f"    Mint: {m['address']}")
                print(f"    Pair: {m['pair_address']}")
                print(f"    Liquidity: ${m['liquidity']:,.0f}")
                print(f"    Volume 1H: ${m['volume_1h']:,.0f}")
                print(f"    Market Cap: ${m['market_cap']:,.0f}")
                print(f"    Age: {m['age_hours']:.2f}h")
                print(f"    Sources: {', '.join(m['sources'])}")

                if item["reasons"]:
                    print("    Reasons:", "; ".join(item["reasons"]))



def merge_listener_tokens(discovered, listener_tokens=None):
    """Añade mints del Listener y conserva el estado del descubrimiento."""
    if not isinstance(discovered, dict):
        raise TypeError("SCOUT discovery result must be a dictionary")

    merged = DiscoveryResults()

    for address, sources in discovered.items():
        merged[address] = set(sources)

    previous_status = getattr(discovered, "query_status", None)

    if isinstance(previous_status, dict):
        merged.query_status = {
            "successful_sources": list(
                previous_status.get("successful_sources", [])
            ),
            "failed_sources": list(
                previous_status.get("failed_sources", [])
            ),
        }

    if listener_tokens is None:
        return merged

    if not isinstance(listener_tokens, (list, tuple)):
        raise TypeError("listener_tokens must be a list or tuple")

    for event in listener_tokens:
        if not isinstance(event, dict):
            continue

        mint = event.get("mint")

        if not isinstance(mint, str):
            continue

        mint = mint.strip()

        if not mint:
            continue

        merged.setdefault(mint, set()).add("ONCHAIN_LISTENER")

    return merged



def discover_grok_candidates():
    """Consulta Grok Scout solo si su bandera independiente está habilitada."""
    try:
        from agents.llm.grok_scout import GrokScout

        result = GrokScout().discover()
    except Exception as exc:
        return {
            "status": "ERROR",
            "candidates": [],
            "error_type": type(exc).__name__,
        }

    if not isinstance(result, dict):
        return {
            "status": "INVALID_RESPONSE",
            "candidates": [],
        }

    return result


def merge_grok_candidates(discovered, grok_result):
    """Añade únicamente mints Solana validados y conserva su evidencia."""
    if not isinstance(discovered, dict):
        raise TypeError("SCOUT discovery result must be a dictionary")

    merged = DiscoveryResults()
    for address, sources in discovered.items():
        merged[address] = set(sources)

    previous_status = getattr(discovered, "query_status", None)
    if isinstance(previous_status, dict):
        merged.query_status = {
            "successful_sources": list(
                previous_status.get("successful_sources", [])
            ),
            "failed_sources": list(
                previous_status.get("failed_sources", [])
            ),
        }

    metadata_by_mint = {}
    if (
        not isinstance(grok_result, dict)
        or grok_result.get("status") != "COMPLETED"
        or not isinstance(grok_result.get("candidates"), list)
    ):
        return merged, metadata_by_mint

    from solders.pubkey import Pubkey

    for candidate in grok_result["candidates"]:
        if not isinstance(candidate, dict):
            continue

        mint = candidate.get("mint")
        if not isinstance(mint, str):
            continue

        mint = mint.strip()
        try:
            parsed_mint = Pubkey.from_string(mint)
        except (TypeError, ValueError):
            continue

        if str(parsed_mint) != mint:
            continue

        merged.setdefault(mint, set()).add("GROK_SCOUT")
        evidence_urls = candidate.get("evidence_urls")
        if not isinstance(evidence_urls, list):
            evidence_urls = []

        metadata_by_mint[mint] = {
            "summary": (
                candidate.get("summary")
                if isinstance(candidate.get("summary"), str)
                else ""
            ),
            "confidence": candidate.get("confidence"),
            "sources": (
                candidate.get("sources")
                if isinstance(candidate.get("sources"), list)
                else ["GROK_SCOUT"]
            ),
            "evidence_urls": [
                url for url in evidence_urls
                if isinstance(url, str)
            ][:5],
        }

    return merged, metadata_by_mint


def main(listener_tokens=None):
    print("=" * 60)
    print("GAT | SCOUT MODULE")
    print("Mode: DISCOVERY AND ANALYSIS ONLY")
    print("Trading execution: DISABLED")
    print("=" * 60)

    # Congelar una sola versión durante todo el ciclo SCOUT.
    strategy_snapshot = strategy_lab.load_active_profile()
    strategy_version = strategy_snapshot["active_version"]
    scout_profile = strategy_snapshot["profile"]["scout"]
    strategies = scout_profile["strategies"]

    # Compatibilidad con pruebas e integraciones que sustituyen STRATEGIES.
    if STRATEGIES is not settings.SCOUT_STRATEGIES:
        strategies = STRATEGIES

    SCOUT_DATA_DIR.mkdir(parents=True, exist_ok=True)

    history = load_scout_history()
    discovered = discover_tokens()
    grok_result = discover_grok_candidates()

    discovery_status = getattr(discovered, "query_status", {})
    failed_sources = (
        discovery_status.get("failed_sources", [])
        if isinstance(discovery_status, dict)
        else []
    )

    discovered = merge_listener_tokens(
        discovered,
        listener_tokens,
    )
    discovered, grok_metadata_by_mint = merge_grok_candidates(
        discovered,
        grok_result,
    )
    print(
        "[SCOUT] Grok Scout: "
        f"{grok_result.get('status', 'UNKNOWN')} "
        f"({len(grok_metadata_by_mint)} validated mints)"
    )
    addresses = list(discovered.keys())

    print(f"\\nUnique Solana tokens discovered: {len(addresses)}")

    if failed_sources:
        print(
            f"[SCOUT] Discovery source failures: {len(failed_sources)}"
        )
        for failure in failed_sources:
            print(
                "[SCOUT] Source unavailable: "
                f"{failure.get('source', 'UNKNOWN')} "
                f"({failure.get('error', 'UNKNOWN_ERROR')})"
            )

    if not addresses:
        if failed_sources:
            print(
                "[SCOUT] Discovery incomplete. "
                "Previous candidates file preserved."
            )
        else:
            print("[SCOUT] No tokens found in successful discovery sources.")
            empty_results = {
                strategy: []
                for strategy in strategies
            }
            save_candidates(empty_results)
            save_watchlist(empty_results)

        save_scout_history(history)
        return

    now = datetime.now(timezone.utc).isoformat()

    # Persistir el primer contacto antes de consultar los pares.
    for address in addresses:
        record = history.get(address)

        if not isinstance(record, dict):
            record = {
                "first_seen_at": now,
                "last_analyzed_at": None,
                "last_analyzed_metrics": None,
                "bi_tracking_origin": "DISCOVERED_AFTER_BI_ENABLEMENT",
                "bi_tracking_started_at": now,
            }
            history[address] = record
        else:
            record.setdefault(
                "bi_tracking_origin",
                "PREEXISTING_AT_BI_ENABLEMENT",
            )
            record.setdefault("bi_tracking_started_at", now)

        if not isinstance(record.get("first_seen_at"), str) or not record.get(
            "first_seen_at", ""
        ).strip():
            record["first_seen_at"] = now

        record["last_seen_at"] = now

        previous_sources = record.get("discovery_sources", [])
        if not isinstance(previous_sources, (list, tuple, set)):
            previous_sources = []

        record["discovery_sources"] = sorted({
            str(item).strip()
            for item in list(previous_sources) + list(discovered[address])
            if str(item).strip()
        })

    save_scout_history(history)

    pairs = fetch_pairs(addresses)

    print(f"[SCOUT] Pair records received: {len(pairs)}")

    pair_status = getattr(pairs, "query_status", None)

    if isinstance(pair_status, dict):
        successful_batches = pair_status.get("successful_batches", [])
        failed_batches = pair_status.get("failed_batches", [])

        successfully_queried = {
            address
            for batch in successful_batches
            for address in batch
        }
    else:
        # Compatibilidad con listas simples usadas por consumidores
        # existentes y pruebas que sustituyen fetch_pairs().
        failed_batches = []
        successfully_queried = set(addresses)

    if failed_batches:
        print(
            f"[SCOUT] Pair query failures: {len(failed_batches)}"
        )

    discovery_complete = not failed_sources
    pairs_complete = not failed_batches
    scan_complete = discovery_complete and pairs_complete

    results = {
        strategy: []
        for strategy in strategies
    }

    missing_pairs = 0
    skipped_tokens = 0
    analyzed_tokens = 0
    query_failed_tokens = 0

    for address in addresses:
        record = history[address]
        pair = select_best_pair(address, pairs)

        if pair is None:
            if address not in successfully_queried:
                query_failed_tokens += 1
                record["last_pair_status"] = "QUERY_FAILED"
                record["last_pair_query_at"] = now

                matching_failure = next(
                    (
                        failure
                        for failure in failed_batches
                        if address in failure.get("addresses", [])
                    ),
                    None,
                )

                if matching_failure:
                    record["last_pair_query_error"] = matching_failure.get(
                        "error",
                        "UNKNOWN_ERROR",
                    )

                append_scout_event({
                    "schema_version": 1,
                    "event_type": "SCOUT_PAIR_QUERY_FAILED",
                    "source": "gat_scout",
                    "chain": "solana",
                    "mint": address,
                    "observed_at": now,
                    "first_seen_at": record.get("first_seen_at"),
                    "discovery_sources": record.get("discovery_sources", []),
                    "status": "NOT_EVALUABLE",
                    "reason": "Market provider query failed; launch remains unlabeled",
                })
                print(
                    f"[SCOUT] Pair lookup inconclusive for {address}: "
                    "provider query failed."
                )
                continue

            missing_pairs += 1
            record["last_pair_status"] = "NOT_FOUND"
            record["last_pair_check_at"] = now
            record.pop("last_pair_query_error", None)

            append_scout_event({
                "schema_version": 1,
                "event_type": "SCOUT_PAIR_NOT_FOUND",
                "source": "gat_scout",
                "chain": "solana",
                "mint": address,
                "observed_at": now,
                "first_seen_at": record.get("first_seen_at"),
                "discovery_sources": record.get("discovery_sources", []),
                "status": "NOT_EVALUABLE",
                "reason": "No matching Solana pair returned by DexScreener",
            })
            continue

        metrics = extract_metrics(pair)
        metrics["sources"] = sorted(discovered[address])

        grok_context = grok_metadata_by_mint.get(address)
        if grok_context:
            metrics["grok_discovery"] = grok_context
            record["grok_discovery"] = grok_context

        record["last_pair_status"] = "FOUND"
        record["last_pair_check_at"] = (
            metrics.get("market_observed_at")
            or metrics.get("price_observed_at")
        )
        record.pop("last_pair_query_error", None)

        append_market_observation(metrics)
        capture_first_market_observation(record, metrics)

        price = metrics.get("price_usd")
        if (
            isinstance(price, (int, float))
            and not isinstance(price, bool)
        ):
            record["last_price_usd"] = price

        record["last_market_observation_at"] = (
            metrics.get("market_observed_at")
            or metrics.get("price_observed_at")
        )
        record["last_pair_address"] = metrics.get("pair_address")

        if not should_analyze_token(record, metrics):
            print(
                f"[SCOUT] {metrics['symbol']}: "
                "sin cambios significativos; verificando métricas actuales."
            )

        analyzed_tokens += 1
        score = calculate_score(metrics, scout_profile)

        for strategy, rules in strategies.items():
            status, reasons = evaluate(metrics, rules, scout_profile['watchlist'])

            results[strategy].append({
                "status": status,
                "score": score,
                "strategy_version": strategy_version,
                "reasons": reasons,
                "metrics": metrics,
            })

            append_scout_evaluation(
                metrics,
                record,
                strategy,
                status,
                score,
                reasons,
                strategy_version=strategy_version,
            )

        record["last_analyzed_at"] = datetime.now(
            timezone.utc
        ).isoformat()

        record["last_analyzed_metrics"] = {
            key: metrics.get(key)
            for key in (
                "liquidity",
                "volume_1h",
                "market_cap",
                "price_change_1h",
            )
        }

        record["last_qualified"] = any(
            item["status"] == "QUALIFIED"
            for tokens in results.values()
            for item in tokens
            if item["metrics"]["address"] == address
        )

    save_scout_history(history)

    print(f"[SCOUT] Tokens without matching pair: {missing_pairs}")
    print(f"[SCOUT] Tokens with inconclusive pair lookup: {query_failed_tokens}")
    print(f"[SCOUT] Tokens analyzed: {analyzed_tokens}")
    print(f"[SCOUT] Tokens skipped (no significant change): {skipped_tokens}")

    print_results(results)

    if scan_complete:
        save_candidates(results)
        save_watchlist(results)
    else:
        print(
            "[SCOUT] Incomplete scan: previous candidates file preserved."
        )

    print("\\n" + "=" * 60)
    print("SCOUT scan completed.")
    print("No transactions were executed.")
    print("=" * 60)


if __name__ == "__main__":
    main()
