"""Append-only A/B shadow comparison for the marginal value of Grok.

The baseline replay is observational only: it never writes execution approval,
modifies the ranker result, or changes PAPER/RISK permissions.
"""
import fcntl
import json
import math
import os
from datetime import datetime, timezone
from pathlib import Path


def _finite_number(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def build_comparisons(
    cycle_id,
    baseline_records,
    actual_records,
    *,
    grok_result=None,
    observed_at=None,
):
    if not isinstance(cycle_id, str) or not cycle_id.strip():
        raise ValueError("cycle_id requerido para A/B shadow.")
    if not isinstance(baseline_records, list) or not isinstance(actual_records, list):
        raise ValueError("A/B inputs deben ser listas.")

    baseline = {
        item["mint"]: item for item in baseline_records
        if isinstance(item, dict)
        and isinstance(item.get("mint"), str)
        and item["mint"].strip()
    }
    actual = {
        item["mint"]: item for item in actual_records
        if isinstance(item, dict)
        and isinstance(item.get("mint"), str)
        and item["mint"].strip()
    }
    result = grok_result if isinstance(grok_result, dict) else {}
    grok_status = result.get("status", "MISSING")
    valid_grok = (
        grok_status == "COMPLETED"
        and result.get("cycle_id") == cycle_id
    )
    prefilter = result.get("prefilter") if isinstance(result.get("prefilter"), dict) else {}
    prefilter_by_mint = {
        item.get("mint"): item
        for item in prefilter.get("decisions", [])
        if isinstance(item, dict) and isinstance(item.get("mint"), str)
    }
    cycle_cost = _finite_number(result.get("usage_cost_usd"))
    usage = result.get("usage") if isinstance(result.get("usage"), dict) else {}
    timestamp = observed_at or datetime.now(timezone.utc).isoformat()

    rows = []
    for row_index, mint in enumerate(sorted(set(baseline) | set(actual))):
        base = baseline.get(mint, {})
        live = actual.get(mint, {})
        base_decision = base.get("decision", "NOT_PRESENT")
        actual_decision = live.get("decision", "NOT_PRESENT")
        prefilter_item = prefilter_by_mint.get(mint, {})
        prefilter_status = prefilter_item.get("status")
        if prefilter_status == "BLOCKED":
            comparison = "RISK_PREFILTER_BLOCKED"
        elif not valid_grok:
            comparison = "GROK_UNAVAILABLE"
        elif (
            base_decision == "TRADE_CANDIDATE"
            and actual_decision != "TRADE_CANDIDATE"
        ):
            comparison = "GROK_VETOED_BASELINE_CANDIDATE"
        elif (
            base_decision != "TRADE_CANDIDATE"
            and actual_decision == "TRADE_CANDIDATE"
        ):
            comparison = "GROK_APPROVED_BASELINE_WATCH"
        elif base_decision == actual_decision:
            comparison = "UNCHANGED"
        else:
            comparison = "DECISION_CHANGED"

        rows.append({
            "schema_version": 1,
            "event_type": "GROK_AB_SHADOW_COMPARISON",
            "cycle_id": cycle_id,
            "observed_at": timestamp,
            "mint": mint,
            "baseline_without_grok": base_decision,
            "actual_with_grok": actual_decision,
            "comparison": comparison,
            "filter_status": live.get("filter_status", base.get("filter_status")),
            "grok_status": grok_status,
            "grok_cycle_id_valid": valid_grok,
            "grok_assessed_at": result.get("assessed_at"),
            "grok_prefilter_status": prefilter_status or (
                "NOT_RECORDED" if valid_grok else "GROK_UNAVAILABLE"
            ),
            "grok_prefilter_reason_codes": (
                prefilter_item.get("reason_codes", [])
                if isinstance(prefilter_item.get("reason_codes"), list)
                else []
            ),
            "grok_decision": (
                live.get("grok_decision")
                if prefilter_status != "BLOCKED" else None
            ),
            "grok_score": _finite_number(live.get("grok_score")),
            "grok_requests_made": _finite_number(result.get("requests_made")),
            "grok_usage": usage,
            "baseline_rank_score": _finite_number(base.get("rank_score")),
            "actual_rank_score": _finite_number(live.get("rank_score")),
            # Cost belongs to a cycle, never to a candidate row.
            "cycle_cost_usd": None,
            "cycle_cost_record": False,
            "cost_reporting_status": (
                "CYCLE_LEVEL" if valid_grok and cycle_cost is not None
                else "UNAVAILABLE"
            ),
            "live_execution": False,
            "execution_authorized": False,
        })
    return rows


def _shadow_record_key(item):
    event_type = item.get("event_type")
    cycle_id = item.get("cycle_id")
    if event_type == "GROK_AB_SHADOW_CYCLE":
        return cycle_id, "__CYCLE__"
    return cycle_id, item.get("mint")


def build_cycle_record(cycle_id, grok_result=None, *, observed_at=None):
    """Store one Grok usage/cost record per cycle, including empty cycles."""
    if not isinstance(cycle_id, str) or not cycle_id.strip():
        raise ValueError("cycle_id requerido para el registro de ciclo A/B.")
    result = grok_result if isinstance(grok_result, dict) else {}
    status = result.get("status", "MISSING")
    valid = status == "COMPLETED" and result.get("cycle_id") == cycle_id
    cost = _finite_number(result.get("usage_cost_usd"))
    usage = result.get("usage") if isinstance(result.get("usage"), dict) else {}
    requests = _finite_number(result.get("requests_made"))
    return {
        "schema_version": 1,
        "event_type": "GROK_AB_SHADOW_CYCLE",
        "cycle_id": cycle_id,
        "observed_at": observed_at or datetime.now(timezone.utc).isoformat(),
        "grok_status": status,
        "grok_cycle_id_valid": valid,
        "requests_made": requests,
        "candidate_count": result.get("candidate_count", 0),
        "usage": usage,
        "cost_in_usd_ticks": (
            result.get("usage", {}).get("cost_in_usd_ticks")
            if isinstance(result.get("usage"), dict) else None
        ),
        "cycle_cost_usd": round(cost, 8) if cost is not None else None,
        "cost_reporting_status": result.get(
            "cost_reporting_status",
            "AVAILABLE" if cost is not None else "UNAVAILABLE",
        ),
        "prefilter": result.get("prefilter"),
        "comparison_scope": (
            "OPPORTUNITY_RANKER_ONLY; FILTER hard vetoes and market-data "
            "requirements remain active; no downstream execution is simulated"
        ),
        "baseline_execution_authorized": False,
        "live_execution": False,
        "execution_authorized": False,
    }


def append_comparisons(path, rows):
    """Persist A/B rows and cycle records idempotently under a process lock."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if not isinstance(rows, list):
        raise ValueError("rows debe ser una lista.")
    if not rows:
        return {"status": "EMPTY", "written": 0, "duplicates": 0}

    lock_path = target.with_name(target.name + ".lock")
    lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        os.fchmod(lock_fd, 0o600)
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        existing = set()
        if target.exists():
            with target.open("r", encoding="utf-8") as handle:
                for line in handle:
                    try:
                        item = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(item, dict):
                        existing.add(_shadow_record_key(item))

        pending = []
        duplicates = 0
        seen = set()
        for item in rows:
            if not isinstance(item, dict):
                raise ValueError("Registro A/B inválido.")
            key = _shadow_record_key(item)
            if not isinstance(key[0], str) or not key[0]:
                raise ValueError("Registro A/B sin cycle_id.")
            if key[1] != "__CYCLE__" and (
                not isinstance(key[1], str) or not key[1]
            ):
                raise ValueError("Registro A/B sin mint.")
            if key in existing or key in seen:
                duplicates += 1
                continue
            json.dumps(item, ensure_ascii=False, allow_nan=False)
            pending.append(item)
            seen.add(key)

        if pending:
            fd = os.open(target, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
            try:
                os.fchmod(fd, 0o600)
                with os.fdopen(fd, "a", encoding="utf-8") as handle:
                    fd = -1
                    for item in pending:
                        handle.write(
                            json.dumps(
                                item,
                                ensure_ascii=False,
                                separators=(",", ":"),
                                allow_nan=False,
                            ) + "\n"
                        )
                    handle.flush()
                    os.fsync(handle.fileno())
            finally:
                if fd >= 0:
                    os.close(fd)

        return {
            "status": "COMPLETED",
            "written": len(pending),
            "duplicates": duplicates,
            "path": str(target),
        }
    finally:
        fcntl.flock(lock_fd, fcntl.LOCK_UN)
        os.close(lock_fd)


def record_cycle(
    cycle_id,
    baseline_records,
    actual_records,
    *,
    grok_result=None,
    path=None,
):
    from config import settings

    rows = build_comparisons(
        cycle_id,
        baseline_records,
        actual_records,
        grok_result=grok_result,
    )
    cycle_record = build_cycle_record(cycle_id, grok_result=grok_result)
    comparison_counts = {}
    for item in rows:
        label = item.get("comparison")
        if isinstance(label, str):
            comparison_counts[label] = comparison_counts.get(label, 0) + 1
    cycle_record.update({
        "baseline_trade_candidate_count": sum(
            item.get("decision") == "TRADE_CANDIDATE"
            for item in baseline_records if isinstance(item, dict)
        ),
        "actual_trade_candidate_count": sum(
            item.get("decision") == "TRADE_CANDIDATE"
            for item in actual_records if isinstance(item, dict)
        ),
        "risk_prefilter_blocked_count": sum(
            item.get("comparison") == "RISK_PREFILTER_BLOCKED" for item in rows
        ),
        "candidate_comparison_count": len(rows),
        "comparison_counts": comparison_counts,
        "comparison_scope": (
            "OPPORTUNITY_RANKER_ONLY; FILTER hard vetoes and market-data "
            "requirements remain active; no downstream execution is simulated"
        ),
    })
    rows.append(cycle_record)
    return append_comparisons(
        path or settings.GAT_GROK_AB_SHADOW_FILE,
        rows,
    )
