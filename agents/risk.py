import json
import math
from pathlib import Path



from config import settings
from agents import adaptive_policy

INPUT = settings.RISK_INPUT
OUTPUT = settings.RISK_OUTPUT

INITIAL_CAPITAL = settings.INITIAL_CAPITAL
MAX_RISK_PER_TRADE_PCT = settings.MAX_RISK_PER_TRADE_PCT
MAX_DAILY_LOSS_PCT = settings.MAX_DAILY_LOSS_PCT
MAX_TOTAL_EXPOSURE_PCT = settings.MAX_TOTAL_EXPOSURE_PCT
MAX_OPEN_POSITIONS = settings.MAX_OPEN_POSITIONS


BASE58_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def is_valid_solana_mint(value):
    """Comprueba que el mint sea una clave pública Solana Base58 de 32 bytes."""
    if not isinstance(value, str) or not value or value != value.strip():
        return False

    if any(character not in BASE58_ALPHABET for character in value):
        return False

    decoded = 0

    for character in value:
        decoded = decoded * 58 + BASE58_ALPHABET.index(character)

    leading_zeros = len(value) - len(value.lstrip("1"))
    decoded_bytes = (
        (decoded.bit_length() + 7) // 8
        if decoded
        else 0
    )

    return leading_zeros + decoded_bytes == 32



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

    mint = candidate.get("mint")
    filter_status = candidate.get("filter_status", "UNKNOWN")
    security_approved = candidate.get("security_approved") is True
    opportunity_score = candidate.get("opportunity_score")
    rank_decision = candidate.get("decision")
    security_assessment = candidate.get("security_assessment")
    conditional_security = (
        filter_status == "REVIEW"
        and candidate.get("security_conditional") is True
        and isinstance(security_assessment, dict)
        and security_assessment.get("severity") == "ELEVATED"
        and security_assessment.get("verification_complete") is True
        and security_assessment.get("conditional_eligible") is True
        and not security_assessment.get("critical_findings")
    )
    full_security_approval = (
        filter_status == "PASSED" and security_approved
    )

    if not is_valid_solana_mint(mint):
        reasons.append("Valid token mint is required")

    if not full_security_approval and not conditional_security:
        reasons.append(
            "Full FILTER approval or explicitly bounded conditional "
            "security eligibility is required"
        )

    if rank_decision is not None and rank_decision != "TRADE_CANDIDATE":
        reasons.append(
            "Opportunity Ranker did not classify candidate as TRADE_CANDIDATE"
        )

    if isinstance(security_assessment, dict):
        severity = security_assessment.get("severity")
        critical_findings = security_assessment.get("critical_findings")
        if severity == "CRITICAL" or (
            isinstance(critical_findings, list) and critical_findings
        ):
            reasons.append(
                "FILTER security assessment contains critical findings"
            )
        if conditional_security:
            if not (
                severity == "ELEVATED"
                and security_assessment.get("verification_complete") is True
                and security_assessment.get("conditional_eligible") is True
                and not critical_findings
            ):
                reasons.append(
                    "Conditional security findings failed validation"
                )
        elif (
            severity != "CLEAR"
            or security_assessment.get("verification_complete") is not True
        ):
            reasons.append(
                "FILTER security assessment is elevated or incomplete"
            )

    if opportunity_score is None:
        reasons.append("Opportunity score is unavailable")
    else:
        try:
            opportunity_score = float(opportunity_score)
        except (TypeError, ValueError):
            reasons.append("Opportunity score is invalid")
            opportunity_score = None

    if opportunity_score is not None:
        if not math.isfinite(opportunity_score):
            reasons.append("Opportunity score must be finite")
            opportunity_score = None
        elif not 0 <= opportunity_score <= 100:
            reasons.append("Opportunity score outside valid range")
        elif opportunity_score < 60:
            reasons.append("Opportunity score below minimum threshold")

    if candidate.get("trading_allowed") is not False:
        reasons.append("Trading must remain disabled in this version")

    try:
        active_policy = adaptive_policy.load_policy(
            settings.ADAPTIVE_POLICY_FILE
        )["active_policy"]
    except (OSError, ValueError, TypeError):
        active_policy = None
        reasons.append("Active adaptive policy is unavailable or invalid")

    risk_multiplier = 0.5 if conditional_security else 1.0
    effective_risk_per_trade_pct = (
        active_policy["risk_per_trade_pct"] * risk_multiplier
        if active_policy is not None
        else 0.0
    )
    eligible = len(reasons) == 0

    return {
        "mint": candidate.get("mint"),
        "symbol": candidate.get("symbol"),
        "strategy": candidate.get("strategy"),
        "strategy_version": candidate.get("strategy_version"),
        "strategies": candidate.get("strategies", []),
        "decision": rank_decision,
        "rank": candidate.get("rank"),
        "rank_score": candidate.get("rank_score"),
        "data_quality_score": candidate.get("data_quality_score"),
        "security_classification": candidate.get("security_classification"),
        "discovery_sources": candidate.get("discovery_sources", []),
        "grok_discovery": candidate.get("grok_discovery"),
        "market_data": (
            candidate.get("market_data")
            if isinstance(candidate.get("market_data"), dict)
            else {}
        ),
        "opportunity_score": opportunity_score,
        "filter_status": filter_status,
        "security_approved": security_approved,
        "security_conditional": conditional_security,
        "risk_multiplier": risk_multiplier,
        "effective_risk_per_trade_pct": effective_risk_per_trade_pct,
        "risk_status": "ELIGIBLE_FOR_SIMULATION" if eligible else "BLOCKED",
        "simulation_allowed": eligible,
        "trading_allowed": False,
        "position_size_usd": 0.0,
        "risk_budget_usd": round(
            INITIAL_CAPITAL * effective_risk_per_trade_pct / 100, 2
        ),
        "active_policy_version": (
            adaptive_policy.load_policy(settings.ADAPTIVE_POLICY_FILE)["active_version"]
            if active_policy is not None else None
        ),
        "reasons": reasons,
    }


def evaluate_candidates(candidates):
    return [evaluate_candidate(candidate) for candidate in candidates]


def main():
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.unlink(missing_ok=True)

    candidates = load_analyst_results()
    results = evaluate_candidates(candidates)

    temporary = OUTPUT.with_name(OUTPUT.name + ".tmp")
    try:
        with temporary.open("w", encoding="utf-8") as file:
            json.dump(results, file, indent=2, ensure_ascii=False)
        temporary.replace(OUTPUT)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise

    print(f"RISK completed: {len(results)} candidates evaluated")
    print(f"Results saved to: {OUTPUT}")
    print("Trading execution: DISABLED")


if __name__ == "__main__":
    main()
