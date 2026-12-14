import json
import math
from pathlib import Path

from agents import strategy_lab


SCOUT_INPUT = Path("data/scout_candidates.json")
FILTER_INPUT = Path("data/filter_results.json")
OUTPUT = Path("data/analyst_results.json")


# Interfaz histórica de compatibilidad derivada del baseline de Strategy Lab.
# Los cálculos operativos usan siempre el perfil versionado del candidato.
STRATEGY_LIMITS = {
    name: {
        "min_liquidity": rules["min_liquidity_usd"],
        "min_volume": rules["min_volume_1h_usd"],
        "min_market_cap": rules["min_market_cap_usd"],
        "max_market_cap": rules["max_market_cap_usd"],
        "min_age": rules["min_age_hours"],
        "max_age": rules["max_age_hours"],
    }
    for name, rules in strategy_lab.BASELINE_PROFILE["scout"]["strategies"].items()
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


def calculate_opportunity(candidate, profile=None):
    if profile is None:
        profile = strategy_lab.BASELINE_PROFILE

    profile = strategy_lab.validate_profile(profile)
    strategy = candidate.get("strategy")
    strategies = profile["scout"]["strategies"]

    if strategy not in strategies:
        return None, ["Unknown or missing SCOUT strategy"]

    limits = strategies[strategy]
    weights = profile["analyst"]["weights"]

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
        scout_score = float(candidate["score"])
        liquidity = float(candidate["liquidity"])
        volume = float(candidate["volume_1h"])
        market_cap = float(candidate["market_cap"])
        age = float(candidate["age_hours"])
    except (TypeError, ValueError):
        return None, ["Invalid numeric market data"]

    numeric_values = (
        scout_score,
        liquidity,
        volume,
        market_cap,
        age,
    )

    if not all(math.isfinite(value) for value in numeric_values):
        return None, ["Non-finite numeric market data"]

    scout_score = clamp_score(scout_score)

    if min(liquidity, volume, market_cap, age) < 0:
        return None, ["Negative market data is invalid"]

    liquidity_score = clamp_score(
        liquidity / limits["min_liquidity_usd"] * 100
    )
    volume_score = clamp_score(
        volume / limits["min_volume_1h_usd"] * 100
    )

    market_cap_score = (
        100.0
        if limits["min_market_cap_usd"]
        <= market_cap
        <= limits["max_market_cap_usd"]
        else 0.0
    )

    age_score = (
        100.0
        if limits["min_age_hours"] <= age <= limits["max_age_hours"]
        else 0.0
    )

    total = (
        scout_score * weights["scout_score"] / 100.0
        + liquidity_score * weights["liquidity"] / 100.0
        + volume_score * weights["volume"] / 100.0
        + market_cap_score * weights["market_cap"] / 100.0
        + age_score * weights["age"] / 100.0
    )

    return round(clamp_score(total), 2), []


def classify_opportunity(score, profile=None):
    if score is None:
        return "INSUFFICIENT_DATA"

    if profile is None:
        profile = strategy_lab.BASELINE_PROFILE

    thresholds = profile["analyst"]["classification"]

    if score >= thresholds["strong_min_score"]:
        return "STRONG"

    if score >= thresholds["moderate_min_score"]:
        return "MODERATE"

    return "WEAK"


def analyze_candidates(
    scout_candidates,
    filter_results,
    profiles_by_version=None,
):
    # Resolver el historial una sola vez por ejecución.
    if profiles_by_version is None:
        lab_document = strategy_lab.load_strategy_lab()
        profiles_by_version = {
            item["version"]: item["profile"]
            for item in lab_document["history"]
        }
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

        strategy_version = candidate.get("strategy_version", 0)

        valid_version = (
            isinstance(strategy_version, int)
            and not isinstance(strategy_version, bool)
            and strategy_version >= 0
        )

        profile = (
            profiles_by_version.get(strategy_version)
            if valid_version
            else None
        )

        security_assessment = (
            filter_result.get("security_assessment")
            if isinstance(filter_result, dict)
            else None
        )
        security_conditional = (
            filter_status == "REVIEW"
            and isinstance(security_assessment, dict)
            and security_assessment.get("severity") == "ELEVATED"
            and security_assessment.get("verification_complete") is True
            and security_assessment.get("conditional_eligible") is True
            and not security_assessment.get("critical_findings")
        )

        if profile is None:
            score = None
            analysis_reasons = [
                f"Unknown strategy profile version: {strategy_version}"
            ]
        else:
            score, analysis_reasons = calculate_opportunity(
                candidate,
                profile,
            )

        results.append({
            "mint": mint,
            "symbol": candidate.get("symbol"),
            "name": candidate.get("name"),
            "strategy": candidate.get("strategy"),
            "strategies": candidate.get("strategies", []),
            "strategy_version": (
                strategy_version if valid_version else None
            ),
            "opportunity_score": score,
            "opportunity_class": (
                classify_opportunity(score, profile)
                if profile is not None
                else "INSUFFICIENT_DATA"
            ),
            "filter_status": filter_status,
            "security_assessment": security_assessment,
            "security_approved": filter_status == "PASSED",
            "security_conditional": security_conditional,
            "discovery_sources": candidate.get("sources", []),
            "grok_discovery": candidate.get("grok_discovery"),
            "trading_allowed": False,
            "market_data": {
                "scout_score": candidate.get("score"),
                "price_usd": candidate.get("price_usd"),
                "price_observed_at": candidate.get("price_observed_at"),
                "price_timestamp_quality": candidate.get(
                    "price_timestamp_quality", "LEGACY_UNVERIFIED"
                ),
                "price_timestamp_field": candidate.get("price_timestamp_field"),
                "market_observed_at": candidate.get("market_observed_at"),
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
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.unlink(missing_ok=True)

    scout_candidates = load_json(SCOUT_INPUT)
    filter_results = load_json(FILTER_INPUT)
    results = analyze_candidates(scout_candidates, filter_results)

    temporary = OUTPUT.with_name(OUTPUT.name + ".tmp")
    try:
        with temporary.open("w", encoding="utf-8") as file:
            json.dump(results, file, indent=2, ensure_ascii=False)
        temporary.replace(OUTPUT)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise

    print(f"ANALYST completed: {len(results)} candidates analyzed")
    print(f"Results saved to: {OUTPUT}")
    print("Trading execution: DISABLED")


if __name__ == "__main__":
    main()
