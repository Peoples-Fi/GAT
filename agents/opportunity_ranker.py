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
MIN_OPPORTUNITY_SCORE = 60.0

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


def _build_ranked_record(candidate, *, is_watchlist):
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
        scout_score = _finite_number(
            market_data.get("scout_score")
        )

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

    reasons = []
    if is_watchlist:
        decision = "WATCH"
        reasons.extend(
            candidate.get("reasons", [])
            if isinstance(candidate.get("reasons"), list)
            else []
        )
        reasons.append(
            "SCOUT WATCHLIST: FILTER was not run; this record cannot be "
            "treated as security-approved."
        )
    elif (
        filter_status == "REJECTED"
        or assessment_severity == "CRITICAL"
        or (isinstance(critical_findings, list) and critical_findings)
    ):
        decision = "REJECT"
        reasons.extend(candidate.get("filter_reasons", []))
        if assessment_severity == "CRITICAL" or critical_findings:
            reasons.append("FILTER security assessment contains critical findings.")
    elif conditional_security:
        decision = "TRADE_CANDIDATE"
        reasons.append(
            "Conditional paper-only eligibility: risk budget is reduced."
        )
    elif filter_status != "PASSED":
        decision = "WATCH"
        reasons.extend(candidate.get("filter_reasons", []))
        if not reasons:
            reasons.append("FILTER approval is not available.")
    elif candidate.get("security_approved") is not True:
        decision = "WATCH"
        reasons.append("FILTER status and security approval are inconsistent.")
    elif (
        isinstance(assessment, dict)
        and (
            assessment_severity != "CLEAR"
            or verification_complete is not True
        )
    ):
        decision = "WATCH"
        reasons.append("FILTER security assessment is elevated or incomplete.")
    elif "price" in missing_data or "price_timestamp" in missing_data:
        decision = "WATCH"
        reasons.append(
            "A fresh, timestamped market price is required before ranking "
            "as a trade candidate."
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
        "opportunity_score": analyst_score,
        "scout_score": scout_score,
        "score_basis": score_basis,
        "data_quality_score": data_quality,
        "missing_market_data": missing_data,
        "rank_score": rank_score,
        "market_data": market_data,
        "discovery_sources": candidate.get("discovery_sources", candidate.get("sources", [])),
        "grok_discovery": candidate.get("grok_discovery"),
        "filter_reasons": candidate.get("filter_reasons", []),
        "analysis_reasons": candidate.get("analysis_reasons", []),
        "reasons": list(dict.fromkeys(str(reason) for reason in reasons)),
        "simulation_allowed": False,
        "trading_allowed": False,
        "execution_authorized": False,
    }


def rank_candidates(analyst_results, watchlist_candidates):
    """Fusiona candidatos ANALYST y WATCHLIST; ANALYST tiene precedencia."""
    if not isinstance(analyst_results, list):
        raise ValueError("ANALYST results must be a JSON list")
    if not isinstance(watchlist_candidates, list):
        raise ValueError("WATCHLIST candidates must be a JSON list")

    by_mint = {}
    for candidate in analyst_results:
        record = _build_ranked_record(candidate, is_watchlist=False)
        if record is not None:
            by_mint[record["mint"]] = record

    for candidate in watchlist_candidates:
        record = _build_ranked_record(candidate, is_watchlist=True)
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


def main():
    analyst_results = _load_json_list(ANALYST_INPUT, required=True)
    watchlist_candidates = _load_json_list(
        WATCHLIST_INPUT,
        required=False,
    )
    rankings = rank_candidates(analyst_results, watchlist_candidates)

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
        "candidate_count": len(rankings),
        "trade_candidate_count": sum(
            item["decision"] == "TRADE_CANDIDATE"
            for item in rankings
        ),
        "watch_count": sum(item["decision"] == "WATCH" for item in rankings),
        "rejected_count": sum(item["decision"] == "REJECT" for item in rankings),
        "output": str(output),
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
    print(f"[OPPORTUNITY RANKER] Results: {output}")
    print("[OPPORTUNITY RANKER] Trading execution: DISABLED")
    return summary
