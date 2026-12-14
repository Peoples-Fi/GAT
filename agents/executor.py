import json
import math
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

    if not all(isinstance(candidate, dict) for candidate in data):
        raise ValueError("Every RISK result must be a JSON object")

    return data


def evaluate_execution(candidate, *, require_grok=True):
    if not isinstance(candidate, dict):
        raise ValueError("Candidate must be a JSON object")

    reasons = []

    if LIVE_TRADING_ENABLED:
        reasons.append("Live trading is prohibited in this version")

    if candidate.get("risk_status") != "ELIGIBLE_FOR_SIMULATION":
        reasons.append("Candidate is not eligible according to RISK")

    if candidate.get("simulation_allowed") is not True:
        reasons.append("Simulation approval is required")

    if candidate.get("trading_allowed") is not False:
        reasons.append("Live trading must remain disabled")

    if require_grok:
        if (
            candidate.get("grok_status") != "COMPLETED"
            or candidate.get("grok_decision") != "APPROVE"
        ):
            reasons.append("GROK DIRECTOR approval is required")

        if candidate.get("grok_security_assessment") not in {
            "CLEAR", "ELEVATED",
        }:
            reasons.append("GROK DIRECTOR security assessment is missing or blocks execution")

        required_checks = candidate.get("grok_required_checks")
        if not isinstance(required_checks, list) or required_checks:
            reasons.append("GROK DIRECTOR requires further security checks")

        posture = candidate.get("grok_capital_posture")
        if posture not in {
            "CAPITAL_PRESERVATION", "DEFENSIVE", "BALANCED", "AGGRESSIVE",
        }:
            reasons.append("Missing or invalid Grok capital posture")

        numeric_limits = {
            "grok_risk_multiplier": 1.0,
            "grok_risk_budget_multiplier": 1.0,
            "grok_max_total_exposure_pct": 100.0,
            "grok_max_daily_loss_pct": 100.0,
        }
        for field, maximum in numeric_limits.items():
            value = candidate.get(field)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or not 0 <= value <= maximum
            ):
                reasons.append(
                    f"Missing or invalid Grok capital control: {field}"
                )
            elif value == 0:
                reasons.append(
                    f"Grok capital directive disables execution: {field}"
                )

        max_positions = candidate.get("grok_max_open_positions")
        if (
            isinstance(max_positions, bool)
            or not isinstance(max_positions, int)
            or max_positions < 1
        ):
            reasons.append(
                "Missing or invalid Grok capital control: grok_max_open_positions"
            )

    approved = len(reasons) == 0

    return {
        "mint": candidate.get("mint"),
        "symbol": candidate.get("symbol"),
        "strategy": candidate.get("strategy"),
        "strategy_version": candidate.get("strategy_version"),
        "strategies": candidate.get("strategies", []),
        "market_data": (
            candidate.get("market_data")
            if isinstance(candidate.get("market_data"), dict)
            else {}
        ),
        "opportunity_score": candidate.get("opportunity_score"),
        "risk_multiplier": candidate.get("risk_multiplier", 1.0),
        "effective_risk_per_trade_pct": candidate.get(
            "effective_risk_per_trade_pct"
        ),
        "security_conditional": candidate.get("security_conditional", False),
        "grok_status": candidate.get("grok_status"),
        "grok_decision": candidate.get("grok_decision"),
        "grok_security_assessment": candidate.get("grok_security_assessment"),
        "grok_required_checks": candidate.get("grok_required_checks", []),
        "grok_capital_posture": candidate.get("grok_capital_posture"),
        "grok_risk_budget_multiplier": candidate.get("grok_risk_budget_multiplier"),
        "grok_risk_multiplier": candidate.get("grok_risk_multiplier"),
        "grok_max_open_positions": candidate.get("grok_max_open_positions"),
        "grok_max_total_exposure_pct": candidate.get("grok_max_total_exposure_pct"),
        "grok_max_daily_loss_pct": candidate.get("grok_max_daily_loss_pct"),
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
    if not isinstance(candidates, list):
        raise ValueError("Candidates must be a list")

    return [evaluate_execution(candidate) for candidate in candidates]


def main():
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)

    temporary = OUTPUT.with_name(OUTPUT.name + ".tmp")

    # Invalidate results from any previous cycle before processing.
    OUTPUT.unlink(missing_ok=True)
    temporary.unlink(missing_ok=True)

    try:
        candidates = load_risk_results()
        results = evaluate_candidates(candidates)

        with temporary.open("w", encoding="utf-8") as file:
            json.dump(results, file, indent=2, ensure_ascii=False)
            file.flush()

        temporary.replace(OUTPUT)

    except Exception:
        temporary.unlink(missing_ok=True)
        OUTPUT.unlink(missing_ok=True)
        raise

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
