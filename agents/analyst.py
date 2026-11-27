import json
from pathlib import Path


SCOUT_INPUT = Path("data/scout_candidates.json")
FILTER_INPUT = Path("data/filter_results.json")
OUTPUT = Path("data/analyst_results.json")


STRATEGY_LIMITS = {
    "EARLY-STAGE": {
        "min_liquidity": 15000,
        "min_volume": 25000,
        "min_market_cap": 25000,
        "max_market_cap": 300000,
        "min_age": 0.25,
        "max_age": 24,
    },
    "ESTABLISHED": {
        "min_liquidity": 40000,
        "min_volume": 50000,
        "min_market_cap": 300000,
        "max_market_cap": 20000000,
        "min_age": 6,
        "max_age": 720,
    },
}


def load_json(path):
    if not path.exists():
        raise FileNotFoundError(f"Required input file not found: {path}")

    with path.open("r", encoding="utf-8") as file:
        data = json.load(file)

    if not isinstance(data, list):
        raise ValueError(f"Expected a JSON list in {path}")

    return data


def clamp_score(value):
    return max(0.0, min(100.0, float(value)))


def calculate_opportunity(candidate):
    strategy = candidate.get("strategy")

    if strategy not in STRATEGY_LIMITS:
        return None, ["Unknown or missing SCOUT strategy"]

    limits = STRATEGY_LIMITS[strategy]
    required = (
        "score",
        "liquidity",
        "volume_1h",
        "market_cap",
        "age_hours",
    )

    missing = [
        field for field in required
        if candidate.get(field) is None
    ]

    if missing:
        return None, [f"Missing market data: {', '.join(missing)}"]

    try:
        scout_score = clamp_score(candidate["score"])
        liquidity = float(candidate["liquidity"])
        volume = float(candidate["volume_1h"])
        market_cap = float(candidate["market_cap"])
        age = float(candidate["age_hours"])
    except (TypeError, ValueError):
        return None, ["Invalid numeric market data"]

    if min(liquidity, volume, market_cap, age) < 0:
        return None, ["Negative market data is invalid"]

    liquidity_score = clamp_score(
        liquidity / limits["min_liquidity"] * 100
    )
    volume_score = clamp_score(
        volume / limits["min_volume"] * 100
    )

    if limits["min_market_cap"] <= market_cap <= limits["max_market_cap"]:
        market_cap_score = 100.0
    else:
        market_cap_score = 0.0

    if limits["min_age"] <= age <= limits["max_age"]:
        age_score = 100.0
    else:
        age_score = 0.0

    total = (
        scout_score * 0.30
        + liquidity_score * 0.25
        + volume_score * 0.25
        + market_cap_score * 0.10
        + age_score * 0.10
    )

    return round(clamp_score(total), 2), []


def classify_opportunity(score):
    if score is None:
        return "INSUFFICIENT_DATA"
    if score >= 80:
        return "STRONG"
    if score >= 60:
        return "MODERATE"
    return "WEAK"


def analyze_candidates(scout_candidates, filter_results):
    filter_by_mint = {
        item.get("mint"): item
        for item in filter_results
        if item.get("mint")
    }

    results = []

    for candidate in scout_candidates:
        mint = candidate.get("mint")
        filter_result = filter_by_mint.get(mint)

        if not mint:
            continue

        if filter_result is None:
            filter_status = "NOT_FOUND"
            filter_reasons = ["No matching FILTER result"]
        else:
            filter_status = filter_result.get("status", "UNKNOWN")
            filter_reasons = filter_result.get("reasons", [])

        score, analysis_reasons = calculate_opportunity(candidate)

        results.append({
            "mint": mint,
            "symbol": candidate.get("symbol"),
            "name": candidate.get("name"),
            "strategy": candidate.get("strategy"),
            "opportunity_score": score,
            "opportunity_class": classify_opportunity(score),
            "filter_status": filter_status,
            "security_approved": filter_status == "PASSED",
            "trading_allowed": False,
            "market_data": {
                "scout_score": candidate.get("score"),
                "liquidity": candidate.get("liquidity"),
                "volume_1h": candidate.get("volume_1h"),
                "market_cap": candidate.get("market_cap"),
                "age_hours": candidate.get("age_hours"),
            },
            "analysis_reasons": analysis_reasons,
            "filter_reasons": filter_reasons,
        })

    return results


def main():
    scout_candidates = load_json(SCOUT_INPUT)
    filter_results = load_json(FILTER_INPUT)

    results = analyze_candidates(scout_candidates, filter_results)

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with OUTPUT.open("w", encoding="utf-8") as file:
        json.dump(results, file, indent=2, ensure_ascii=False)

    print(f"ANALYST completed: {len(results)} candidates analyzed")
    print(f"Results saved to: {OUTPUT}")
    print("Trading execution: DISABLED")


if __name__ == "__main__":
    main()
