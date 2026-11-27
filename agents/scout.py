
import os
import time
import requests
from datetime import datetime, timezone
import json
from pathlib import Path


from config import settings

BASE_URL = settings.DEXSCREENER_BASE_URL

STRATEGIES = settings.SCOUT_STRATEGIES

SEARCH_QUERIES = settings.SCOUT_SEARCH_QUERIES

HEADERS = {"User-Agent": "GAT-Scout/1.0"}
TIMEOUT = settings.SCOUT_TIMEOUT
BATCH_SIZE = settings.SCOUT_BATCH_SIZE

def get_json(url, params=None):
    """Consulta una URL y devuelve JSON; errores no detienen todo el escaneo."""
    try:
        response = requests.get(
            url,
            params=params,
            headers=HEADERS,
            timeout=TIMEOUT,
        )
        response.raise_for_status()
        return response.json()
    except requests.RequestException as exc:
        print(f"[API ERROR] {url}: {exc}")
    except ValueError:
        print(f"[API ERROR] Respuesta JSON inválida: {url}")

    return None


def save_candidates(results):
    output = []

    for strategy, tokens in results.items():
        for item in tokens:
            if item["status"] != "QUALIFIED":
                continue

            metrics = item["metrics"]

            output.append({
                "strategy": strategy,
                "score": item["score"],
                "mint": metrics["address"],
                "symbol": metrics["symbol"],
                "name": metrics["name"],
                "pair_address": metrics["pair_address"],
                "liquidity": metrics["liquidity"],
                "market_cap": metrics["market_cap"],
                "volume_1h": metrics["volume_1h"],
                "age_hours": metrics["age_hours"],
                "sources": metrics["sources"],
            })

    # Una misma dirección puede calificar en más de una estrategia.
    unique = {}

    for candidate in output:
        mint = candidate["mint"]

        if mint not in unique:
            unique[mint] = candidate
        else:
            unique[mint]["strategies"] = list(set(
                unique[mint].get("strategies", [unique[mint]["strategy"]])
                + [candidate["strategy"]]
            ))

    for candidate in unique.values():
        candidate.setdefault(
            "strategies",
            [candidate["strategy"]]
        )

    data_dir = Path(__file__).resolve().parents[1] / "data"
    data_dir.mkdir(parents=True, exist_ok=True)

    output_file = data_dir / "scout_candidates.json"

    with output_file.open("w", encoding="utf-8") as file:
        json.dump(
            list(unique.values()),
            file,
            indent=2,
            ensure_ascii=False,
        )

    print(f"\n[SCOUT] Candidates saved: {len(unique)}")
    print(f"[SCOUT] File: {output_file}")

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


def discover_tokens():
    """Combina varios feeds públicos de DexScreener."""
    found = {}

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
        data = get_json(url)

        for item in as_list(data):
            if item.get("chainId") != "solana":
                continue

            add_token(
                found,
                item.get("tokenAddress"),
                source_name,
            )

        time.sleep(0.25)

    # Búsquedas configuradas por el usuario.
    # Cada búsqueda devuelve pares que coinciden con el término.
    for query in SEARCH_QUERIES:
        data = get_json(
            f"{BASE_URL}/latest/dex/search",
            params={"q": query},
        )

        for pair in as_list(data):
            if pair.get("chainId") != "solana":
                continue

            base = pair.get("baseToken") or {}
            add_token(
                found,
                base.get("address"),
                f"SEARCH: {query}",
            )

        time.sleep(0.25)

    return found


def fetch_pairs(token_addresses):
    """Consulta tokens en lotes de hasta 30 direcciones."""
    all_pairs = []

    for start in range(0, len(token_addresses), BATCH_SIZE):
        batch = token_addresses[start:start + BATCH_SIZE]
        addresses = ",".join(batch)

        url = f"{BASE_URL}/tokens/v1/solana/{addresses}"
        data = get_json(url)

        all_pairs.extend(as_list(data))
        time.sleep(0.25)

    return all_pairs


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


def extract_metrics(pair):
    now_ms = datetime.now(timezone.utc).timestamp() * 1000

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
        "market_cap": number(pair.get("marketCap")),
        "liquidity": number(liquidity.get("usd"), 0),
        "volume_1h": number(volume.get("h1"), 0),
        "price_change_1h": number(price_change.get("h1")),
        "age_hours": age_hours,
        "buys_1h": number(h1_txns.get("buys"), 0),
        "sells_1h": number(h1_txns.get("sells"), 0),
    }


def evaluate(metrics, rules):
    """Devuelve QUALIFIED, WATCHLIST o REJECTED."""
    age = metrics["age_hours"]
    liquidity = metrics["liquidity"]
    volume = metrics["volume_1h"]
    market_cap = metrics["market_cap"]
    change = metrics["price_change_1h"]

    # Sin métricas esenciales no se debe asumir que el token es válido.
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

    # La antigüedad fuera del rango nunca se convierte en WATCHLIST.
    if not checks["age"]:
        return "REJECTED", [f"Age outside range: {age:.2f}h"]

    # WATCHLIST solo para fallos moderados y cercanos a los umbrales.
    near_liquidity = liquidity >= rules["min_liquidity_usd"] * 0.70
    near_volume = volume >= rules["min_volume_1h_usd"] * 0.70
    near_market_cap = (
        rules["min_market_cap_usd"] * 0.70
        <= market_cap
        <= rules["max_market_cap_usd"] * 1.30
    )
    near_price = (
        rules["min_price_change_1h"] - 20
        <= change
        <= rules["max_price_change_1h"] + 20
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


def calculate_score(metrics):
    """
    Puntuación de actividad de 0 a 100.
    No es una puntuación de seguridad ni una probabilidad de éxito.
    """
    liquidity = metrics["liquidity"]
    volume = metrics["volume_1h"]
    age = metrics["age_hours"]
    change = metrics["price_change_1h"]
    buys = metrics["buys_1h"]
    sells = metrics["sells_1h"]

    # Liquidez: máximo 30 puntos.
    liquidity_score = min(liquidity / 100_000, 1) * 30

    # Volumen: máximo 25 puntos.
    volume_score = min(volume / 250_000, 1) * 25

    # Antigüedad: máximo 15 puntos.
    age_score = 0
    if age is not None:
        age_score = min(age / 24, 1) * 15

    # Movimiento de precio moderado: máximo 15 puntos.
    stability_score = 0
    if change is not None:
        stability_score = max(
            0,
            15 - (abs(change) / 20),
        )
        stability_score = min(stability_score, 15)

    # Equilibrio de compras/ventas: máximo 15 puntos.
    total_txns = buys + sells
    balance_score = 0

    if total_txns > 0:
        buy_ratio = buys / total_txns
        balance_score = max(
            0,
            15 - abs(0.5 - buy_ratio) * 30,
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


def main():
    print("=" * 60)
    print("GAT | SCOUT MODULE")
    print("Mode: DISCOVERY AND ANALYSIS ONLY")
    print("Trading execution: DISABLED")
    print("=" * 60)

    discovered = discover_tokens()
    addresses = list(discovered.keys())

    print(f"\nUnique Solana tokens discovered: {len(addresses)}")

    if not addresses:
        print("No tokens discovered. Check API connectivity.")
        return

    pairs = fetch_pairs(addresses)

    print(f"Pair records received: {len(pairs)}")

    results = {
        strategy: []
        for strategy in STRATEGIES
    }

    missing_pairs = 0

    for address in addresses:
        pair = select_best_pair(address, pairs)

        if pair is None:
            missing_pairs += 1
            continue

        metrics = extract_metrics(pair)
        metrics["sources"] = sorted(discovered[address])

        for strategy, rules in STRATEGIES.items():
            status, reasons = evaluate(metrics, rules)

            results[strategy].append({
                "status": status,
                "score": calculate_score(metrics),
                "reasons": reasons,
                "metrics": metrics,
            })

    print(f"Tokens without matching pair: {missing_pairs}")
    print_results(results)
    save_candidates(results)

    print("\n" + "=" * 60)
    print("SCOUT scan completed.")
    print("No transactions were executed.")
    print("=" * 60)


if __name__ == "__main__":
    main()
