import json
import math
import os
import tempfile
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from config import settings
from agents import bi_simulator, bi_counterfactual


HISTORY_FILE = Path(bi_simulator.SCOUT_HISTORY_FILE)
OBSERVATIONS_FILE = Path(bi_simulator.MARKET_OBSERVATIONS_FILE)
OHLCV_FILE = Path(settings.BI_MARKET_DATA_FILE)
DECISIONS_FILE = Path(bi_counterfactual.DECISIONS_FILE)
OUTPUT_FILE = Path(settings.DATA_DIR) / "bi_coverage_report.json"


def _positive_number(value):
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None

    if not math.isfinite(number) or number <= 0:
        return None

    return number


def _parse_timestamp(value):
    try:
        return bi_simulator._parse_timestamp(value)
    except (TypeError, ValueError, OverflowError):
        return None


def _jsonl_quality(path):
    result = {
        "path": str(path),
        "exists": Path(path).is_file(),
        "lines": 0,
        "json_objects": 0,
        "invalid_json_lines": 0,
        "non_object_records": 0,
    }

    if not result["exists"]:
        return result

    with Path(path).open("r", encoding="utf-8") as file:
        for line in file:
            if not line.strip():
                continue

            result["lines"] += 1

            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                result["invalid_json_lines"] += 1
                continue

            if isinstance(item, dict):
                result["json_objects"] += 1
            else:
                result["non_object_records"] += 1

    return result


def _load_decision_evidence(path):
    """Only same-cycle SCOUT QUALIFIED + FILTER REVIEW/REJECTED is evidence."""
    source = Path(path)
    quality = _jsonl_quality(source)

    grouped = {}
    valid_decisions = 0
    invalid_pipeline_records = 0

    if source.is_file():
        with source.open("r", encoding="utf-8") as file:
            for line in file:
                if not line.strip():
                    continue

                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue

                if not isinstance(item, dict):
                    continue

                if item.get("event_type") != "PIPELINE_DECISION":
                    continue

                cycle_id = item.get("cycle_id")
                mint = item.get("mint")
                agent = item.get("agent")

                if not all(
                    isinstance(value, str) and value.strip()
                    for value in (cycle_id, mint, agent)
                ):
                    invalid_pipeline_records += 1
                    continue

                valid_decisions += 1
                key = (cycle_id, mint)
                group = grouped.setdefault(
                    key,
                    {
                        "scout_qualified": False,
                        "filter_block_statuses": set(),
                    },
                )

                status = item.get("decision_status")

                if agent == "SCOUT" and status == "QUALIFIED":
                    group["scout_qualified"] = True

                if agent == "FILTER" and status in ("REVIEW", "REJECTED"):
                    group["filter_block_statuses"].add(status)

    blocked_cycles_by_mint = defaultdict(list)

    for (cycle_id, mint), group in grouped.items():
        if (
            group["scout_qualified"]
            and group["filter_block_statuses"]
        ):
            blocked_cycles_by_mint[mint].append({
                "cycle_id": cycle_id,
                "filter_statuses": sorted(
                    group["filter_block_statuses"]
                ),
            })

    for mint in blocked_cycles_by_mint:
        blocked_cycles_by_mint[mint].sort(
            key=lambda item: item["cycle_id"]
        )

    quality.update({
        "valid_pipeline_decisions": valid_decisions,
        "invalid_pipeline_records": invalid_pipeline_records,
        "unique_decision_tokens": len({
            mint for _, mint in grouped
        }),
        "unique_tokens_with_qualified_filter_block": len(
            blocked_cycles_by_mint
        ),
        "qualifying_blocked_cycles": sum(
            len(cycles)
            for cycles in blocked_cycles_by_mint.values()
        ),
    })

    return blocked_cycles_by_mint, quality


def _write_json_atomic(report, output):
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)

    fd, name = tempfile.mkstemp(
        prefix=f".{output.name}.",
        suffix=".tmp",
        dir=str(output.parent),
    )
    temporary = Path(name)

    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(
                report,
                file,
                ensure_ascii=False,
                indent=2,
                allow_nan=False,
            )
            file.flush()
            os.fsync(file.fileno())

        os.replace(temporary, output)

    except Exception:
        temporary.unlink(missing_ok=True)
        raise

    return output


def generate_bi_coverage_report(
    history_path=None,
    observations_path=None,
    ohlcv_path=None,
    decisions_path=None,
    output_path=None,
):
    """Generate a read-only audit of historical BI evidence and eligibility."""
    history_source = Path(history_path or HISTORY_FILE)
    observations_source = Path(
        observations_path or OBSERVATIONS_FILE
    )
    ohlcv_source = Path(ohlcv_path or OHLCV_FILE)
    decisions_source = Path(decisions_path or DECISIONS_FILE)
    output = Path(output_path or OUTPUT_FILE)

    if not history_source.is_file():
        raise FileNotFoundError(
            f"No existe el historial SCOUT: {history_source}"
        )

    with history_source.open("r", encoding="utf-8") as file:
        history = json.load(file)

    if not isinstance(history, dict):
        raise ValueError(
            "scout_history.json debe contener un objeto JSON."
        )

    observations = bi_simulator.load_combined_market_observations(
        observations_source,
        ohlcv_source,
    )

    observations_by_mint = defaultdict(list)
    for item in observations:
        if (
            isinstance(item, dict)
            and isinstance(item.get("mint"), str)
        ):
            observations_by_mint[item["mint"]].append(item)

    blocked_cycles_by_mint, decision_quality = (
        _load_decision_evidence(decisions_source)
    )

    analysis_window_hours = float(
        bi_simulator.paper_trader.MAX_HOLD_HOURS
    )

    token_results = []

    for mint, raw_record in history.items():
        record = raw_record if isinstance(raw_record, dict) else {}

        entry_price = _positive_number(
            record.get("first_market_price_usd")
        )
        entry_at = _parse_timestamp(
            record.get("first_market_observation_at")
        )

        first_pool = record.get("first_market_pair_address")
        first_pool = (
            first_pool.strip()
            if isinstance(first_pool, str) and first_pool.strip()
            else None
        )
        fallback_pool = record.get("last_pair_address")
        fallback_pool = (
            fallback_pool.strip()
            if isinstance(fallback_pool, str) and fallback_pool.strip()
            else None
        )

        raw_observations = observations_by_mint.get(mint, [])
        path = None
        path_error = None
        reconstruction_reason = None

        if not isinstance(raw_record, dict):
            reconstruction_reason = "INVALID_HISTORY_RECORD"
        elif entry_price is None:
            reconstruction_reason = "MISSING_FIRST_MARKET_PRICE"
        elif entry_at is None:
            reconstruction_reason = "MISSING_FIRST_MARKET_TIMESTAMP"
        else:
            path, path_error = bi_simulator._build_price_path(
                mint,
                record,
                raw_observations,
            )

            if path_error:
                reconstruction_reason = path_error
            elif not isinstance(path, list) or len(path) < 2:
                reconstruction_reason = "INSUFFICIENT_FOLLOWUP_DATA"

        path = path if isinstance(path, list) else []
        reconstructable = (
            reconstruction_reason is None and len(path) >= 2
        )

        followup_count = max(0, len(path) - 1)
        source_counts = Counter(
            str(item.get("source") or "UNKNOWN")
            for item in path[1:]
        )

        window_path, full_horizon, target_at = (
            bi_simulator._path_through_horizon(
                path,
                analysis_window_hours,
            )
        )
        temporal_coverage = bi_simulator._measure_temporal_coverage(
            window_path
        )

        observed_hours = None
        if len(window_path) >= 2:
            start_at = window_path[0]["_observed_datetime"]
            end_at = window_path[-1]["_observed_datetime"]
            observed_hours = (
                end_at - start_at
            ).total_seconds() / 3600.0

        full_horizon_coverage_complete = (
            full_horizon
            and temporal_coverage["interval_coverage_complete"]
        )

        qualifying_cycles = blocked_cycles_by_mint.get(mint, [])

        if not decisions_source.is_file():
            filter_status = "DECISION_HISTORY_MISSING"
            counterfactual_status = (
                "NOT_EVALUABLE_MISSING_DECISION_HISTORY"
            )
        elif not qualifying_cycles:
            filter_status = "NO_QUALIFIED_FILTER_BLOCK_EVIDENCE"
            counterfactual_status = (
                "NOT_EVALUABLE_NO_FILTER_BLOCK_EVIDENCE"
            )
        elif not reconstructable:
            filter_status = "FILTER_BLOCK_EVIDENCE_FOUND"
            counterfactual_status = (
                "NOT_RECONSTRUCTABLE_MARKET_DATA"
            )
        elif not full_horizon:
            filter_status = "FILTER_BLOCK_EVIDENCE_FOUND"
            counterfactual_status = "PROVISIONAL_MARKET_WINDOW"
        elif not full_horizon_coverage_complete:
            filter_status = "FILTER_BLOCK_EVIDENCE_FOUND"
            counterfactual_status = (
                "PROVISIONAL_INSUFFICIENT_TEMPORAL_COVERAGE"
            )
        else:
            filter_status = "FILTER_BLOCK_EVIDENCE_FOUND"
            counterfactual_status = (
                "ELIGIBLE_FOR_FULL_HORIZON_COUNTERFACTUAL"
            )

        entry = {
            "price_usd": entry_price,
            "observed_at": (
                entry_at.isoformat() if entry_at else None
            ),
            "pool_address": first_pool,
            "pool_source": (
                "FIRST_MARKET_OBSERVATION" if first_pool else None
            ),
            "last_known_pool_address": fallback_pool,
        }

        token_results.append({
            "mint": mint,
            "symbol": record.get("symbol"),
            "strategy": record.get("strategy"),
            "reconstruction_status": (
                "RECONSTRUCTABLE"
                if reconstructable
                else "NON_RECONSTRUCTABLE"
            ),
            "reconstruction_reason": reconstruction_reason,
            "first_contact": {
                **entry,
                "has_valid_price": entry_price is not None,
                "has_valid_timestamp": entry_at is not None,
                "has_pool_address": first_pool is not None,
                "has_last_known_pool_address": fallback_pool is not None,
                "price_and_timestamp_complete": (
                    entry_price is not None and entry_at is not None
                ),
            },
            "market_data": {
                "raw_observations_available": len(raw_observations),
                "usable_path_observations": len(path),
                "followup_observations": followup_count,
                "followup_source_counts": dict(source_counts),
                "observed_hours": observed_hours,
                "required_counterfactual_hours": analysis_window_hours,
                "full_analysis_window_observed": full_horizon,
                "full_analysis_window_coverage_complete": (
                    full_horizon_coverage_complete
                ),
                "temporal_coverage": temporal_coverage,
                "analysis_window_target_at": (
                    target_at.isoformat() if target_at else None
                ),
            },
            "filter_bypass_evidence": {
                "status": filter_status,
                "qualifying_cycles": qualifying_cycles,
            },
            "counterfactual_data_status": counterfactual_status,
        })

    reconstruction_counts = Counter(
        item["reconstruction_status"]
        for item in token_results
    )
    reconstruction_reason_counts = Counter(
        item["reconstruction_reason"]
        for item in token_results
        if item["reconstruction_reason"] is not None
    )
    filter_status_counts = Counter(
        item["filter_bypass_evidence"]["status"]
        for item in token_results
    )
    counterfactual_counts = Counter(
        item["counterfactual_data_status"]
        for item in token_results
    )

    full_horizon_candidates = sum(
        item["counterfactual_data_status"]
        == "ELIGIBLE_FOR_FULL_HORIZON_COUNTERFACTUAL"
        for item in token_results
    )
    provisional_candidates = sum(
        item["counterfactual_data_status"] in (
            "PROVISIONAL_MARKET_WINDOW",
            "PROVISIONAL_INSUFFICIENT_TEMPORAL_COVERAGE",
        )
        for item in token_results
    )
    insufficient_temporal_coverage_candidates = sum(
        item["counterfactual_data_status"]
        == "PROVISIONAL_INSUFFICIENT_TEMPORAL_COVERAGE"
        for item in token_results
    )

    snapshot_quality = _jsonl_quality(observations_source)
    ohlcv_quality = _jsonl_quality(ohlcv_source)

    report = {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "mode": "BI_DATA_COVERAGE_AUDIT_ONLY",
        "live_execution": False,
        "orders_submitted": 0,
        "report_is_performance_analysis": False,
        "sources": {
            "scout_history": {
                "path": str(history_source),
                "exists": True,
                "tokens": len(history),
            },
            "market_observations": snapshot_quality,
            "market_ohlcv": ohlcv_quality,
            "pipeline_decisions": decision_quality,
        },
        "summary": {
            "history_tokens_total": len(history),
            "tokens_with_loaded_market_observations": len(
                observations_by_mint
            ),
            "tokens_reconstructable": reconstruction_counts.get(
                "RECONSTRUCTABLE", 0
            ),
            "tokens_non_reconstructable": reconstruction_counts.get(
                "NON_RECONSTRUCTABLE", 0
            ),
            "reconstruction_status_counts": dict(
                reconstruction_counts
            ),
            "reconstruction_reason_counts": dict(
                reconstruction_reason_counts
            ),
            "first_contact": {
                "with_valid_price": sum(
                    item["first_contact"]["has_valid_price"]
                    for item in token_results
                ),
                "with_valid_timestamp": sum(
                    item["first_contact"]["has_valid_timestamp"]
                    for item in token_results
                ),
                "with_pool_address": sum(
                    item["first_contact"]["has_pool_address"]
                    for item in token_results
                ),
                "with_valid_price_and_timestamp": sum(
                    item["first_contact"]["price_and_timestamp_complete"]
                    for item in token_results
                ),
            },
            "filter_bypass": {
                "tokens_with_block_evidence": len(
                    blocked_cycles_by_mint
                ),
                "history_tokens_with_block_evidence": sum(
                    bool(item["filter_bypass_evidence"]["qualifying_cycles"])
                    for item in token_results
                ),
                "status_counts": dict(filter_status_counts),
            },
            "counterfactual": {
                "full_horizon_candidates": full_horizon_candidates,
                "provisional_candidates": provisional_candidates,
                "insufficient_temporal_coverage_candidates": (
                    insufficient_temporal_coverage_candidates
                ),
                "status_counts": dict(counterfactual_counts),
                "analysis_window_hours": analysis_window_hours,
                "results_generated": False,
            },
        },
        "limitations": [
            "Este documento audita disponibilidad y elegibilidad de datos; "
            "no calcula rentabilidades ni ejecuta simulaciones.",
            "Un token solo es reconstruible si conserva el precio y timestamp "
            "del primer contacto y tiene al menos una observación posterior válida.",
            "Un caso contrafactual requiere SCOUT QUALIFIED y FILTER REVIEW "
            "o REJECTED dentro del mismo ciclo documentado.",
            "La ausencia del journal de decisiones significa ausencia de "
            "evidencia verificable, no prueba de que FILTER nunca bloqueara "
            "un token.",
            "La elegibilidad de horizonte completo requiere alcanzar el "
            "máximo de permanencia PAPER y no presentar huecos superiores "
            "a 300 segundos entre observaciones consecutivas.",
            "Una observación posterior o una rentabilidad hipotética no "
            "demuestran que el token fuera seguro ni que FILTER se equivocara.",
            "No se consultan proveedores externos ni se inicia el worker BI.",
        ],
        "tokens": token_results,
    }

    _write_json_atomic(report, output)
    return report
