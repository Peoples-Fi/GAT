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


def evaluate_candidate(candidate, *, require_grok=True):
    reasons = []

    mint = candidate.get("mint")
    filter_status = candidate.get("filter_status", "UNKNOWN")
    security_approved = candidate.get("security_approved") is True
    opportunity_score = candidate.get("opportunity_score")
    rank_decision = candidate.get("decision")
    security_assessment = candidate.get("security_assessment")
    grok_status = candidate.get("grok_status")
    grok_decision = candidate.get("grok_decision")
    grok_security = candidate.get("grok_security_assessment")
    grok_risk_multiplier = candidate.get("grok_risk_multiplier")
    grok_directive = candidate.get("grok_portfolio_directive")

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

    if rank_decision != "TRADE_CANDIDATE":
        reasons.append(
            "Opportunity Ranker did not classify candidate as TRADE_CANDIDATE"
        )

    if require_grok:
        if grok_status != "COMPLETED" or grok_decision != "APPROVE":
            reasons.append("GROK DIRECTOR approval for this cycle is required")

        if candidate.get("grok_required_checks"):
            reasons.append("GROK DIRECTOR requires additional security checks")
    else:
        grok_status = "HISTORICAL_REPLAY_BYPASS"
        grok_decision = "NOT_APPLICABLE"

    if require_grok:
        if grok_security in {"CRITICAL", "INSUFFICIENT_DATA"}:
            reasons.append("GROK DIRECTOR security assessment blocks eligibility")
        elif grok_security == "ELEVATED" and not conditional_security:
            reasons.append(
                "GROK DIRECTOR elevated security risk lacks FILTER conditional eligibility"
            )
        elif grok_security != "CLEAR" and grok_security != "ELEVATED":
            reasons.append("GROK DIRECTOR security assessment is missing or invalid")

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
        elif opportunity_score < settings.MIN_OPPORTUNITY_SCORE:
            reasons.append("Opportunity score below minimum threshold")

    if candidate.get("trading_allowed") is not False:
        reasons.append("Trading must remain disabled in this version")

    if not require_grok:
        grok_risk_multiplier = 1.0

    if (
        isinstance(grok_risk_multiplier, bool)
        or not isinstance(grok_risk_multiplier, (int, float))
        or not math.isfinite(grok_risk_multiplier)
        or not 0 <= grok_risk_multiplier <= 1
    ):
        reasons.append("GROK DIRECTOR risk multiplier is missing or invalid")
        grok_risk_multiplier = 0.0

    if not require_grok:
        grok_directive = {
            "capital_posture": "HISTORICAL_REPLAY_BASELINE",
            "risk_budget_multiplier": 1.0,
            "max_open_positions": MAX_OPEN_POSITIONS,
            "max_total_exposure_pct": MAX_TOTAL_EXPOSURE_PCT,
            "max_daily_loss_pct": MAX_DAILY_LOSS_PCT,
        }
    elif not isinstance(grok_directive, dict):
        reasons.append("GROK DIRECTOR capital directive is required")
        grok_directive = {}

    posture = grok_directive.get("capital_posture")
    if require_grok and posture not in {
        "CAPITAL_PRESERVATION", "DEFENSIVE", "BALANCED", "AGGRESSIVE"
    }:
        reasons.append("GROK DIRECTOR capital posture is invalid")

    portfolio_multiplier = grok_directive.get("risk_budget_multiplier")
    if (
        isinstance(portfolio_multiplier, bool)
        or not isinstance(portfolio_multiplier, (int, float))
        or not math.isfinite(portfolio_multiplier)
        or not 0 <= portfolio_multiplier <= 1
    ):
        reasons.append("GROK DIRECTOR portfolio risk multiplier is invalid")
        portfolio_multiplier = 0.0

    raw_max_positions = grok_directive.get("max_open_positions")
    if (
        isinstance(raw_max_positions, bool)
        or not isinstance(raw_max_positions, int)
        or raw_max_positions < 0
    ):
        reasons.append("GROK DIRECTOR max_open_positions is invalid")
        raw_max_positions = 0

    raw_exposure_pct = grok_directive.get("max_total_exposure_pct")
    if (
        isinstance(raw_exposure_pct, bool)
        or not isinstance(raw_exposure_pct, (int, float))
        or not math.isfinite(raw_exposure_pct)
        or not 0 <= raw_exposure_pct <= 100
    ):
        reasons.append("GROK DIRECTOR max_total_exposure_pct is invalid")
        raw_exposure_pct = 0.0

    raw_daily_loss_pct = grok_directive.get("max_daily_loss_pct")
    if (
        isinstance(raw_daily_loss_pct, bool)
        or not isinstance(raw_daily_loss_pct, (int, float))
        or not math.isfinite(raw_daily_loss_pct)
        or not 0 <= raw_daily_loss_pct <= 100
    ):
        reasons.append("GROK DIRECTOR max_daily_loss_pct is invalid")
        raw_daily_loss_pct = 0.0

    # Grok can only tighten existing hard limits; never increase them.
    grok_max_open_positions = min(MAX_OPEN_POSITIONS, raw_max_positions)
    grok_max_total_exposure_pct = min(
        MAX_TOTAL_EXPOSURE_PCT,
        float(raw_exposure_pct),
    )
    grok_max_daily_loss_pct = min(
        MAX_DAILY_LOSS_PCT,
        float(raw_daily_loss_pct),
    )

    if require_grok and (
        grok_max_open_positions <= 0
        or grok_max_total_exposure_pct <= 0
        or grok_max_daily_loss_pct <= 0
    ):
        reasons.append("GROK DIRECTOR capital directive disables new entries")

    try:
        policy_document = adaptive_policy.load_policy(
            settings.ADAPTIVE_POLICY_FILE
        )
        active_policy = policy_document["active_policy"]
    except (OSError, ValueError, TypeError, KeyError):
        active_policy = None
        reasons.append("Active adaptive policy is unavailable or invalid")

    conditional_multiplier = 0.5 if conditional_security else 1.0
    risk_multiplier = min(
        conditional_multiplier,
        float(grok_risk_multiplier),
        float(portfolio_multiplier),
    )
    if require_grok and risk_multiplier <= 0:
        reasons.append("GROK DIRECTOR risk budget is zero")

    base_policy_risk_pct = (
        min(
            float(active_policy["risk_per_trade_pct"]),
            MAX_RISK_PER_TRADE_PCT,
        )
        if active_policy is not None
        else 0.0
    )
    effective_risk_per_trade_pct = (
        base_policy_risk_pct * risk_multiplier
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
        "grok_status": grok_status,
        "grok_decision": grok_decision,
        "grok_score": candidate.get("grok_score"),
        "grok_security_assessment": grok_security,
        "grok_security_concerns": candidate.get("grok_security_concerns", []),
        "grok_required_checks": candidate.get("grok_required_checks", []),
        "grok_rationale": candidate.get("grok_rationale"),
        "grok_capital_posture": posture,
        "grok_risk_budget_multiplier": portfolio_multiplier,
        "grok_risk_multiplier": float(grok_risk_multiplier),
        "grok_max_open_positions": grok_max_open_positions,
        "grok_max_total_exposure_pct": grok_max_total_exposure_pct,
        "grok_max_daily_loss_pct": grok_max_daily_loss_pct,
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
            policy_document["active_version"]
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
