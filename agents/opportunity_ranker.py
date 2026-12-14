"""Read-only opportunity ranking across qualified and WATCHLIST candidates."""

import json
import math
import os
import tempfile
from pathlib import Path

from config import settings


ANALYST_INPUT = settings.ANALYST_OUTPUT
WATCHLIST_INPUT = settings.SCOUT_WATCHLIST_OUTPUT
OUTPUT = settings.OPPORTUNITY_RANKER_OUTPUT
GROK_DIRECTOR_INPUT = settings.GAT_GROK_DIRECTOR_OUTPUT_FILE
MIN_OPPORTUNITY_SCORE = settings.MIN_OPPORTUNITY_SCORE

_DECISION_PRIORITY = {
    "TRADE_CANDIDATE": 0,
    "WATCH": 1,
    "LOW_OPPORTUNITY": 2,
    "REJECT": 3,
}


def _finite_number(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _market_data(candidate):
    data = candidate.get("market_data")
    if isinstance(data, dict):
        return data
    return {
        key: candidate.get(key)
        for key in (
            "price_usd",
            "price_observed_at",
            "price_timestamp_quality",
            "liquidity",
            "volume_1h",
            "market_cap",
            "age_hours",
        )
    }


def calculate_data_quality(candidate):
    """Puntuación de completitud; no pretende medir la seguridad del token."""
    data = _market_data(candidate)
    checks = {
        "price": (
            (value := _finite_number(data.get("price_usd"))) is not None
            and value > 0
        ),
        "price_timestamp": (
            isinstance(data.get("price_observed_at"), str)
            and bool(data.get("price_observed_at", "").strip())
            and data.get("price_timestamp_quality") == "PROVIDER"
        ),
        "liquidity": (
            (value := _finite_number(data.get("liquidity"))) is not None
            and value >= 0
        ),
        "volume_1h": (
            (value := _finite_number(data.get("volume_1h"))) is not None
            and value >= 0
        ),
        "market_cap": (
            (value := _finite_number(data.get("market_cap"))) is not None
            and value >= 0
        ),
        "age_hours": (
            (value := _finite_number(data.get("age_hours"))) is not None
            and value >= 0
        ),
    }
    missing = [name for name, valid in checks.items() if not valid]
    score = round((len(checks) - len(missing)) / len(checks) * 100, 2)
    return score, missing


def _security_classification(filter_status, assessment):
    if isinstance(assessment, dict):
        severity = assessment.get("severity")
        critical_findings = assessment.get("critical_findings")
        if severity == "CRITICAL" or (
            isinstance(critical_findings, list) and critical_findings
        ):
            return "CRITICAL_OR_POLICY_REJECT"
        if severity in {
            "UNVERIFIED",
            "ELEVATED",
            "ELEVATED_AND_UNVERIFIED",
        }:
            return severity
        if (
            severity == "CLEAR"
            and assessment.get("verification_complete") is True
        ):
            return "VERIFIED_CLEAR"
        return "UNVERIFIED"
    if filter_status == "REJECTED":
        return "CRITICAL_OR_POLICY_REJECT"
    if filter_status == "PASSED":
        return "VERIFIED_CLEAR"
    if filter_status == "REVIEW":
        return "UNCLASSIFIED_REVIEW"
    return "NOT_EVALUATED"


def _build_ranked_record(
    candidate,
    *,
    is_watchlist,
    grok_decision=None,
    portfolio_directive=None,
    grok_status="MISSING",
    require_grok=True,
):
    if not isinstance(candidate, dict):
        return None

    mint = candidate.get("mint")
    if not isinstance(mint, str) or not mint.strip():
        return None
    mint = mint.strip()

    market_data = _market_data(candidate)
    data_quality, missing_data = calculate_data_quality(candidate)

    assessment = candidate.get("security_assessment")
    filter_status = (
        "NOT_EVALUATED"
        if is_watchlist
        else str(candidate.get("filter_status", "UNKNOWN")).upper()
    )
    security_classification = _security_classification(
        filter_status,
        assessment,
    )

    analyst_score = _finite_number(candidate.get("opportunity_score"))
    scout_score = _finite_number(candidate.get("score"))
    if scout_score is None:
        scout_score = _finite_number(market_data.get("scout_score"))

    if analyst_score is not None and 0 <= analyst_score <= 100:
        potential_score = analyst_score
        score_basis = "ANALYST_OPPORTUNITY_SCORE"
    elif is_watchlist and scout_score is not None and 0 <= scout_score <= 100:
        potential_score = scout_score
        score_basis = "SCOUT_SCORE_PROXY"
    else:
        potential_score = None
        score_basis = "UNAVAILABLE"

    rank_score = (
        round(potential_score * 0.8 + data_quality * 0.2, 2)
        if potential_score is not None
        else None
    )

    assessment_severity = (
        assessment.get("severity")
        if isinstance(assessment, dict)
        else None
    )
    critical_findings = (
        assessment.get("critical_findings")
        if isinstance(assessment, dict)
        else []
    )
    verification_complete = (
        assessment.get("verification_complete")
        if isinstance(assessment, dict)
        else None
    )
    conditional_security = (
        not is_watchlist
        and filter_status == "REVIEW"
        and candidate.get("security_conditional") is True
        and isinstance(assessment, dict)
        and assessment_severity == "ELEVATED"
        and verification_complete is True
        and assessment.get("conditional_eligible") is True
        and not critical_findings
    )

    if conditional_security and rank_score is not None:
        rank_score = round(rank_score * 0.90, 2)

    grok_decision = grok_decision if isinstance(grok_decision, dict) else None
    grok_choice = (
        grok_decision.get("decision")
        if grok_decision is not None
        else None
    )
    grok_security = (
        grok_decision.get("security_assessment")
        if grok_decision is not None
        else None
    )
    grok_risk_multiplier = (
        _finite_number(grok_decision.get("risk_multiplier"))
        if grok_decision is not None
        else None
    )
    grok_gate_valid = (
        not require_grok
        or (
            grok_status == "COMPLETED"
            and isinstance(portfolio_directive, dict)
            and grok_choice in {"APPROVE", "WATCH", "REJECT"}
            and grok_security in {"CLEAR", "ELEVATED", "CRITICAL", "INSUFFICIENT_DATA"}
            and grok_risk_multiplier is not None
            and 0 <= grok_risk_multiplier <= 1
        )
    )

    reasons = []
    hard_filter_veto = (
        filter_status == "REJECTED"
        or assessment_severity == "CRITICAL"
        or (isinstance(critical_findings, list) and bool(critical_findings))
    )

    # 1) Vetos duros FILTER/seguridad: Grok no puede degradarlos a WATCH.
    if hard_filter_veto:
        decision = "REJECT"
        reasons.extend(
            candidate.get("filter_reasons", [])
            if isinstance(candidate.get("filter_reasons"), list)
            else []
        )
        if assessment_severity == "CRITICAL" or critical_findings:
            reasons.append("FILTER security assessment contains critical findings.")
    # Grok can reject WATCHLIST records, but cannot approve them or bypass FILTER.
    elif (
        is_watchlist
        and require_grok
        and grok_gate_valid
        and (grok_choice == "REJECT" or grok_security == "CRITICAL")
    ):
        decision = "REJECT"
        reasons.append("GROK DIRECTOR rejected the WATCHLIST token or identified critical risk.")
        reasons.extend(grok_decision.get("security_concerns", []))
    # 2) Datos ausentes: no gastar Grok ni habilitar una clasificación optimista.
    elif missing_data:
        decision = "WATCH"
        reasons.append("Required market data is missing or invalid.")
    elif is_watchlist:
        decision = "WATCH"
        reasons.extend(
            candidate.get("reasons", [])
            if isinstance(candidate.get("reasons"), list)
            else []
        )
        reasons.append(
            "SCOUT WATCHLIST: FILTER was not run; this record cannot be "
            "treated as security-approved or eligible for execution."
        )
        if require_grok and not grok_gate_valid:
            reasons.append("GROK DIRECTOR decision is missing, invalid, or incomplete.")
        elif require_grok and grok_choice == "APPROVE":
            reasons.append("GROK approved observation only; FILTER was not run.")
    elif filter_status != "PASSED" and not conditional_security:
        decision = "WATCH"
        reasons.extend(candidate.get("filter_reasons", []))
        reasons.append("FILTER approval is not available.")
    elif candidate.get("security_approved") is not True and not conditional_security:
        decision = "WATCH"
        reasons.append("FILTER status and security approval are inconsistent.")
    elif (
        isinstance(assessment, dict)
        and (
            assessment_severity not in {"CLEAR", "ELEVATED"}
            or verification_complete is not True
            or (assessment_severity == "ELEVATED" and not conditional_security)
        )
    ):
        decision = "WATCH"
        reasons.append("FILTER security assessment is elevated or incomplete.")
    # 3) Grok is a second-level analyst and may veto only after hard filters pass.
    elif require_grok and not grok_gate_valid:
        decision = "WATCH"
        reasons.append("GROK DIRECTOR decision is missing, invalid, or incomplete.")
    elif require_grok and (
        grok_choice == "REJECT" or grok_security == "CRITICAL"
    ):
        decision = "REJECT"
        reasons.append("GROK DIRECTOR rejected the opportunity or found critical risk.")
        reasons.extend(grok_decision.get("security_concerns", []))
    elif require_grok and (
        grok_choice != "APPROVE"
        or grok_security == "INSUFFICIENT_DATA"
        or (grok_security == "ELEVATED" and not conditional_security)
    ):
        decision = "WATCH"
        reasons.append("GROK DIRECTOR did not approve a fully verified opportunity.")
        reasons.append(grok_decision.get("rationale", ""))
        reasons.extend(grok_decision.get("required_checks", []))
    elif require_grok and grok_decision.get("required_checks"):
        decision = "WATCH"
        reasons.extend(grok_decision.get("required_checks", []))
    elif require_grok and grok_risk_multiplier <= 0:
        decision = "WATCH"
        reasons.append("GROK DIRECTOR assigned a zero risk budget.")
    # 4) Threshold is evaluated only after hard gates and data completeness.
    elif conditional_security:
        decision = "TRADE_CANDIDATE"
        reasons.append(
            "GROK approved with FILTER conditional eligibility; capital risk remains reduced."
        )
    elif analyst_score is None or not 0 <= analyst_score <= 100:
        decision = "WATCH"
        reasons.append("Opportunity score is unavailable or invalid.")
    elif analyst_score < MIN_OPPORTUNITY_SCORE:
        decision = "LOW_OPPORTUNITY"
        reasons.append("Opportunity score is below the configured ranking threshold.")
    else:
        decision = "TRADE_CANDIDATE"

    if missing_data:
        reasons.append("Incomplete market data: " + ", ".join(missing_data))

    if isinstance(candidate.get("analysis_reasons"), list):
        reasons.extend(candidate["analysis_reasons"])

    if isinstance(candidate.get("filter_reasons"), list):
        reasons.extend(candidate["filter_reasons"])

    effective_grok_multiplier = (
        min(grok_risk_multiplier, 0.5)
        if require_grok and conditional_security and grok_risk_multiplier is not None
        else grok_risk_multiplier if require_grok else 1.0
    )

    return {
        "mint": mint,
        "symbol": candidate.get("symbol"),
        "name": candidate.get("name"),
        "strategy": candidate.get("strategy"),
        "strategies": candidate.get("strategies", []),
        "strategy_version": candidate.get("strategy_version"),
        "decision": decision,
        "security_classification": security_classification,
        "filter_status": filter_status,
        "security_approved": (
            not is_watchlist
            and filter_status == "PASSED"
            and candidate.get("security_approved") is True
            and security_classification == "VERIFIED_CLEAR"
        ),
        "security_assessment": assessment,
        "security_conditional": conditional_security,
        "grok_status": grok_status,
        "grok_decision": grok_choice,
        "grok_score": grok_decision.get("score") if grok_decision else None,
        "grok_confidence": grok_decision.get("confidence") if grok_decision else None,
        "grok_security_assessment": grok_security,
        "grok_security_concerns": (
            grok_decision.get("security_concerns", []) if grok_decision else []
        ),
        "grok_required_checks": (
            grok_decision.get("required_checks", []) if grok_decision else []
        ),
        "grok_rationale": (
            grok_decision.get("rationale") if grok_decision else None
        ),
        "grok_narrative": (
            grok_decision.get("narrative") if grok_decision else None
        ),
        "grok_catalysts": (
            grok_decision.get("catalysts", []) if grok_decision else []
        ),
        "grok_risks": (
            grok_decision.get("risks", []) if grok_decision else []
        ),
        "grok_evidence_urls": (
            grok_decision.get("evidence_urls", []) if grok_decision else []
        ),
        "grok_risk_multiplier": effective_grok_multiplier,
        "grok_portfolio_directive": portfolio_directive,
        "grok_portfolio_security_alerts": (
            portfolio_directive.get("security_alerts", [])
            if isinstance(portfolio_directive, dict)
            else []
        ),
        "opportunity_score": analyst_score,
        "scout_score": scout_score,
        "score_basis": score_basis,
        "data_quality_score": data_quality,
        "missing_market_data": missing_data,
        "missing_data": missing_data,
        "rank_score": rank_score,
        "market_data": market_data,
        "discovery_sources": candidate.get("discovery_sources", candidate.get("sources", [])),
        "grok_discovery": candidate.get("grok_discovery"),
        "filter_reasons": candidate.get("filter_reasons", []),
        "analysis_reasons": candidate.get("analysis_reasons", []),
        "reasons": list(dict.fromkeys(str(reason) for reason in reasons if reason)),
        "simulation_allowed": False,
        "trading_allowed": False,
        "execution_authorized": False,
    }

def rank_candidates(
    analyst_results,
    watchlist_candidates,
    grok_result=None,
    *,
    require_grok=True,
    cycle_id=None,
):
    """Fuse ANALYST/WATCHLIST data with the mandatory Grok Director verdict."""
    if not isinstance(analyst_results, list):
        raise ValueError("ANALYST results must be a JSON list")
    if not isinstance(watchlist_candidates, list):
        raise ValueError("WATCHLIST candidates must be a JSON list")

    grok_status = (
        grok_result.get("status")
        if isinstance(grok_result, dict)
        else "MISSING"
    )
    if require_grok and cycle_id is not None and (
        not isinstance(cycle_id, str)
        or not cycle_id.strip()
        or not isinstance(grok_result, dict)
        or grok_result.get("cycle_id") != cycle_id
    ):
        grok_status = "CYCLE_ID_MISMATCH"
    if not require_grok:
        grok_status = "HISTORICAL_REPLAY_BYPASS"
    portfolio_directive = (
        grok_result.get("portfolio_directive")
        if isinstance(grok_result, dict)
        else None
    )
    raw_decisions = (
        grok_result.get("candidates")
        if isinstance(grok_result, dict)
        else None
    )
    grok_by_mint = {}
    if (
        grok_status == "COMPLETED"
        and isinstance(portfolio_directive, dict)
        and isinstance(raw_decisions, list)
        and grok_result.get("candidate_count") == len(raw_decisions)
    ):
        for item in raw_decisions:
            if (
                not isinstance(item, dict)
                or not isinstance(item.get("mint"), str)
                or item["mint"] in grok_by_mint
            ):
                grok_by_mint = {}
                grok_status = "INVALID"
                break
            grok_by_mint[item["mint"]] = item
    else:
        if grok_status != "CYCLE_ID_MISMATCH":
            grok_status = "MISSING_OR_INCOMPLETE"

    if not require_grok:
        grok_by_mint = {}
        portfolio_directive = None

    by_mint = {}
    for candidate in analyst_results:
        mint = candidate.get("mint") if isinstance(candidate, dict) else None
        record = _build_ranked_record(
            candidate,
            is_watchlist=False,
            grok_decision=grok_by_mint.get(mint),
            portfolio_directive=portfolio_directive,
            grok_status=grok_status,
            require_grok=require_grok,
        )
        if record is not None:
            by_mint[record["mint"]] = record

    for candidate in watchlist_candidates:
        mint = candidate.get("mint") if isinstance(candidate, dict) else None
        record = _build_ranked_record(
            candidate,
            is_watchlist=True,
            grok_decision=grok_by_mint.get(mint),
            portfolio_directive=portfolio_directive,
            grok_status=grok_status,
            require_grok=require_grok,
        )
        if record is None or record["mint"] in by_mint:
            continue
        by_mint[record["mint"]] = record

    records = list(by_mint.values())
    records.sort(
        key=lambda item: (
            _DECISION_PRIORITY.get(item["decision"], 9),
            -(item["rank_score"] if item["rank_score"] is not None else -1),
            -(item["data_quality_score"]),
            item["mint"],
        )
    )

    for index, record in enumerate(records, start=1):
        record["rank"] = index

    return records

def _load_json_list(path, *, required):
    path = Path(path)
    if not path.exists():
        if required:
            raise FileNotFoundError(f"Required input file not found: {path}")
        return []

    with path.open("r", encoding="utf-8") as file:
        data = json.load(file)

    if not isinstance(data, list):
        raise ValueError(f"Expected a JSON list in {path}")
    return data


def main(*, cycle_id=None):
    analyst_results = _load_json_list(ANALYST_INPUT, required=True)
    watchlist_candidates = _load_json_list(
        WATCHLIST_INPUT,
        required=False,
    )
    try:
        with Path(GROK_DIRECTOR_INPUT).open("r", encoding="utf-8") as file:
            grok_result = json.load(file)
    except (OSError, json.JSONDecodeError):
        grok_result = {"status": "MISSING_OR_INVALID"}

    rankings = rank_candidates(
        analyst_results,
        watchlist_candidates,
        grok_result=grok_result,
        cycle_id=cycle_id,
    )

    # Baseline contrafactual sin Grok: observacional y nunca ejecutable.
    ab_shadow_status = {"status": "SKIPPED_NO_CYCLE_ID"}
    if isinstance(cycle_id, str) and cycle_id.strip():
        baseline_rankings = rank_candidates(
            analyst_results,
            watchlist_candidates,
            grok_result=None,
            require_grok=False,
        )
        try:
            from agents import grok_ab_shadow

            shadow_result = grok_result
            if (
                not isinstance(shadow_result, dict)
                or shadow_result.get("cycle_id") != cycle_id
            ):
                shadow_result = {
                    "status": "CYCLE_ID_MISMATCH",
                    "cycle_id": None,
                }
            ab_shadow_status = grok_ab_shadow.record_cycle(
                cycle_id,
                baseline_rankings,
                rankings,
                grok_result=shadow_result,
            )
        except Exception as exc:
            # Un fallo del journal A/B jamás modifica el ranking operativo.
            ab_shadow_status = {
                "status": "ERROR",
                "error_type": type(exc).__name__,
            }

    output = Path(OUTPUT)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=output.parent,
            prefix=f".{output.name}.",
            suffix=".tmp",
            delete=False,
        ) as file:
            temporary = Path(file.name)
            json.dump(
                rankings,
                file,
                indent=2,
                ensure_ascii=False,
                allow_nan=False,
            )
            file.flush()
            os.fsync(file.fileno())

        os.replace(temporary, output)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)

    summary = {
        "status": "COMPLETED",
        "grok_status": (
            grok_result.get("status")
            if isinstance(grok_result, dict)
            else "MISSING"
        ),
        "portfolio_directive": (
            grok_result.get("portfolio_directive")
            if isinstance(grok_result, dict)
            else None
        ),
        "candidate_count": len(rankings),
        "trade_candidate_count": sum(
            item["decision"] == "TRADE_CANDIDATE"
            for item in rankings
        ),
        "watch_count": sum(item["decision"] == "WATCH" for item in rankings),
        "rejected_count": sum(item["decision"] == "REJECT" for item in rankings),
        "output": str(output),
        "ab_shadow": ab_shadow_status,
        "trading_allowed": False,
        "execution_authorized": False,
    }
    print(
        "[OPPORTUNITY RANKER] Completed: "
        f"{summary['candidate_count']} records, "
        f"{summary['trade_candidate_count']} trade candidates, "
        f"{summary['watch_count']} watch, "
        f"{summary['rejected_count']} rejected."
    )
    print(
        "[OPPORTUNITY RANKER] Grok Director: "
        f"{summary['grok_status']}"
    )
    print(f"[OPPORTUNITY RANKER] Results: {output}")
    print("[OPPORTUNITY RANKER] Trading execution: DISABLED")
    return summary
