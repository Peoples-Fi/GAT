import json
from pathlib import Path



from config import settings

INPUT = settings.RISK_INPUT
OUTPUT = settings.RISK_OUTPUT

INITIAL_CAPITAL = settings.INITIAL_CAPITAL
MAX_RISK_PER_TRADE_PCT = settings.MAX_RISK_PER_TRADE_PCT
MAX_DAILY_LOSS_PCT = settings.MAX_DAILY_LOSS_PCT
MAX_TOTAL_EXPOSURE_PCT = settings.MAX_TOTAL_EXPOSURE_PCT
MAX_OPEN_POSITIONS = settings.MAX_OPEN_POSITIONS



def load_analyst_results():
    if not INPUT.exists():
        raise FileNotFoundError(f"Required input not found: {INPUT}")

    with INPUT.open("r", encoding="utf-8") as file:
        data = json.load(file)

    if not isinstance(data, list):
        raise ValueError("ANALYST results must be a JSON list")

    return data


def evaluate_candidate(candidate):
    reasons = []

    filter_status = candidate.get("filter_status", "UNKNOWN")
    security_approved = candidate.get("security_approved") is True
    opportunity_score = candidate.get("opportunity_score")

    if filter_status != "PASSED" or not security_approved:
        reasons.append("Security approval from FILTER is required")

    if opportunity_score is None:
        reasons.append("Opportunity score is unavailable")
    else:
        try:
            opportunity_score = float(opportunity_score)
        except (TypeError, ValueError):
            reasons.append("Opportunity score is invalid")
            opportunity_score = None

    if opportunity_score is not None:
        if not 0 <= opportunity_score <= 100:
            reasons.append("Opportunity score outside valid range")
        elif opportunity_score < 60:
            reasons.append("Opportunity score below minimum threshold")

    if candidate.get("trading_allowed") is not False:
        reasons.append("Trading must remain disabled in this version")

    eligible = len(reasons) == 0

    return {
        "mint": candidate.get("mint"),
        "symbol": candidate.get("symbol"),
        "opportunity_score": opportunity_score,
        "filter_status": filter_status,
        "security_approved": security_approved,
        "risk_status": "ELIGIBLE_FOR_SIMULATION" if eligible else "BLOCKED",
        "simulation_allowed": eligible,
        "trading_allowed": False,
        "position_size_usd": 0.0,
        "risk_budget_usd": round(
            INITIAL_CAPITAL * MAX_RISK_PER_TRADE_PCT / 100, 2
        ),
        "reasons": reasons,
    }


def evaluate_candidates(candidates):
    return [evaluate_candidate(candidate) for candidate in candidates]


def main():
    candidates = load_analyst_results()
    results = evaluate_candidates(candidates)

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)

    with OUTPUT.open("w", encoding="utf-8") as file:
        json.dump(results, file, indent=2, ensure_ascii=False)

    print(f"RISK completed: {len(results)} candidates evaluated")
    print(f"Results saved to: {OUTPUT}")
    print("Trading execution: DISABLED")


if __name__ == "__main__":
    main()
