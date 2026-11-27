
import json
from pathlib import Path


INPUT = Path("data/risk_results.json")
OUTPUT = Path("data/execution_results.json")

LIVE_TRADING_ENABLED = False


def load_risk_results():
    if not INPUT.exists():
        raise FileNotFoundError(f"Required input not found: {INPUT}")

    with INPUT.open("r", encoding="utf-8") as file:
        data = json.load(file)

    if not isinstance(data, list):
        raise ValueError("RISK results must be a JSON list")

    return data


def evaluate_execution(candidate):
    reasons = []

    if LIVE_TRADING_ENABLED:
        reasons.append("Live trading is prohibited in this version")

    if candidate.get("risk_status") != "ELIGIBLE_FOR_SIMULATION":
        reasons.append("Candidate is not eligible according to RISK")

    if candidate.get("simulation_allowed") is not True:
        reasons.append("Simulation approval is required")

    if candidate.get("trading_allowed") is not False:
        reasons.append("Live trading must remain disabled")

    approved = len(reasons) == 0

    return {
        "mint": candidate.get("mint"),
        "symbol": candidate.get("symbol"),
        "execution_status": (
            "SIMULATION_APPROVED" if approved else "BLOCKED"
        ),
        "simulation_approved": approved,
        "live_execution": False,
        "order_submitted": False,
        "position_size_usd": 0.0,
        "reasons": reasons,
    }


def evaluate_candidates(candidates):
    return [evaluate_execution(candidate) for candidate in candidates]


def main():
    candidates = load_risk_results()
    results = evaluate_candidates(candidates)

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)

    with OUTPUT.open("w", encoding="utf-8") as file:
        json.dump(results, file, indent=2, ensure_ascii=False)

    approved = sum(
        item["simulation_approved"] for item in results
    )

    print(f"EXECUTOR completed: {len(results)} candidates evaluated")
    print(f"Simulation approved: {approved}")
    print(f"Blocked: {len(results) - approved}")
    print(f"Results saved to: {OUTPUT}")
    print("Live execution: DISABLED")
    print("Orders submitted: 0")


if __name__ == "__main__":
    main()
