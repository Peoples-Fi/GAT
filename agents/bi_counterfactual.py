"""FILTER-bypass counterfactual analysis.

Analytical only. It never changes live pipeline approvals or submits orders.
The hypothetical path bypasses FILTER and reruns the existing ANALYST,
RISK, EXECUTOR and PAPER logic.
"""

import json
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from config import settings
from agents import (
    analyst,
    opportunity_ranker,
    risk,
    executor,
    bi_simulator,
    paper_trader,
)


DATA_DIR = Path(settings.DATA_DIR)
DECISIONS_FILE = DATA_DIR / "pipeline_decisions.jsonl"
HISTORY_FILE = DATA_DIR / "scout_history.json"
OBSERVATIONS_FILE = DATA_DIR / "market_observations.jsonl"
OUTPUT_FILE = DATA_DIR / "bi_filter_bypass_report.json"


def load_decisions(path=None):
    source = Path(path or DECISIONS_FILE)
    if not source.exists():
        return []

    results = []
    with source.open("r", encoding="utf-8") as file:
        for line in file:
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue

            if (
                isinstance(item, dict)
                and item.get("event_type") == "PIPELINE_DECISION"
                and isinstance(item.get("cycle_id"), str)
                and isinstance(item.get("mint"), str)
                and isinstance(item.get("agent"), str)
            ):
                results.append(item)

    return results


def _group_decisions(events):
    groups = {}

    for event in events:
        key = (event["cycle_id"], event["mint"])
        group = groups.setdefault(
            key,
            {
                "SCOUT": [],
                "FILTER": [],
                "ANALYST": [],
                "OPPORTUNITY_RANKER": [],
                "RISK": [],
                "EXECUTOR": [],
            },
        )

        agent = event["agent"]
        if agent in group:
            if agent == "SCOUT":
                group[agent].append(event)
            else:
                group[agent] = [event]

    return groups


def _build_analyst_candidate(scout_event):
    market = scout_event.get("market_data")
    if not isinstance(market, dict):
        market = {}

    return {
        "mint": scout_event.get("mint"),
        "symbol": scout_event.get("symbol"),
        "name": scout_event.get("name"),
        "strategy": scout_event.get("strategy"),
        "score": scout_event.get("score"),
        "liquidity": market.get("liquidity_usd"),
        "volume_1h": market.get("volume_1h_usd"),
        "market_cap": market.get("market_cap_usd"),
        "age_hours": market.get("age_hours"),
        "price_usd": market.get("price_usd"),
        "price_observed_at": market.get("price_observed_at"),
        "price_timestamp_quality": market.get("price_timestamp_quality", "UNKNOWN"),
    }


def _decision_snapshot(item):
    if not isinstance(item, dict):
        return None
    return {
        "decision_status": item.get("decision_status"),
        "decision": item.get("decision"),
        "rank": item.get("rank"),
        "rank_score": item.get("rank_score"),
        "data_quality_score": item.get("data_quality_score"),
        "security_classification": item.get("security_classification"),
        "security_conditional": item.get("security_conditional"),
        "risk_multiplier": item.get("risk_multiplier"),
        "effective_risk_per_trade_pct": item.get(
            "effective_risk_per_trade_pct"
        ),
        "score": item.get("score"),
        "reasons": item.get("reasons", []),
    }


def _merge_first_price(history_record, scout_event):
    record = dict(history_record or {})

    fields = (
        "first_market_price_usd",
        "first_market_observation_at",
        "first_market_liquidity_usd",
        "first_market_price_observed_at",
        "first_market_price_timestamp_quality",
        "first_market_pair_address",
        "first_market_price_context",
        "bi_tracking_origin",
        "first_seen_at",
    )

    for field in fields:
        if record.get(field) is None:
            record[field] = scout_event.get(field)

    market = scout_event.get("market_data")
    if not isinstance(market, dict):
        market = {}
    if record.get("first_market_price_timestamp_quality") is None:
        record["first_market_price_timestamp_quality"] = market.get(
            "price_timestamp_quality", "UNKNOWN"
        )
    if record.get("first_market_price_observed_at") is None:
        record["first_market_price_observed_at"] = market.get(
            "price_observed_at"
        )
    if record.get("first_market_liquidity_usd") is None:
        record["first_market_liquidity_usd"] = (
            market.get("liquidity_usd", market.get("liquidity"))
        )

    return record


def _simulate_one_group(
    cycle_id,
    mint,
    group,
    history,
    observations_by_mint,
):
    scout_event = next(
        (
            item for item in group["SCOUT"]
            if item.get("decision_status") == "QUALIFIED"
        ),
        None,
    )
    filter_event = group["FILTER"][0] if group["FILTER"] else None

    if scout_event is None or filter_event is None:
        return None

    filter_status = filter_event.get("decision_status")
    if filter_status not in ("REVIEW", "REJECTED"):
        return None

    record = _merge_first_price(
        history.get(mint),
        scout_event,
    )

    path, path_error = bi_simulator._build_price_path(
        mint,
        record,
        observations_by_mint.get(mint, []),
    )

    analysis_window_hours = float(paper_trader.MAX_HOLD_HOURS)
    analysis_path = path or []
    analysis_window_horizon_reached = False
    analysis_window_complete = False
    target_at = None
    elapsed_hours = None

    analysis_path, analysis_window_horizon_reached, target_at = (
        bi_simulator._path_through_horizon(
            analysis_path,
            analysis_window_hours,
        )
    )
    analysis_window_coverage = (
        bi_simulator._measure_temporal_coverage(analysis_path)
    )
    analysis_window_complete = (
        analysis_window_horizon_reached
        and analysis_window_coverage["interval_coverage_complete"]
    )

    if analysis_path:
        window_start = analysis_path[0]["_observed_datetime"]
        elapsed_hours = (
            analysis_path[-1]["_observed_datetime"] - window_start
        ).total_seconds() / 3600.0

    # Re-ejecutar ANALYST suponiendo FILTER aprobado únicamente
    # dentro de este contrafactual.
    candidate = _build_analyst_candidate(scout_event)
    synthetic_filter = {
        "mint": mint,
        "status": "PASSED",
        "reasons": [],
    }

    analyst_results = analyst.analyze_candidates(
        [candidate],
        [synthetic_filter],
    )

    if analyst_results:
        analyst_result = analyst_results[0]
    else:
        analyst_result = {
            "mint": mint,
            "filter_status": "PASSED",
            "security_approved": True,
            "opportunity_score": None,
            "trading_allowed": False,
            "market_data": {},
            "analysis_reasons": ["ANALYST returned no result"],
        }

    if analysis_path:
        analyst_result.setdefault("market_data", {})
        analyst_result["market_data"]["price_usd"] = (
            analysis_path[0]["price_usd"]
        )
        analyst_result["market_data"]["price_observed_at"] = (
            analysis_path[0].get("price_observed_at")
            or analysis_path[0]["observed_at"]
        )
        analyst_result["market_data"]["price_timestamp_quality"] = (
            analysis_path[0].get(
                "price_timestamp_quality",
                analyst_result["market_data"].get(
                    "price_timestamp_quality", "UNKNOWN"
                ),
            )
        )

    ranked_results = opportunity_ranker.rank_candidates(
        [analyst_result],
        [],
        require_grok=False,
    )
    if ranked_results:
        ranker_result = ranked_results[0]
    else:
        ranker_result = {
            "mint": mint,
            "decision": "WATCH",
            "filter_status": "NOT_EVALUATED",
            "security_approved": False,
            "opportunity_score": None,
            "market_data": {},
            "trading_allowed": False,
            "reasons": ["Opportunity Ranker returned no result."],
        }

    risk_result = risk.evaluate_candidate(
        ranker_result,
        require_grok=False,
    )
    execution_result = executor.evaluate_execution(
        risk_result,
        require_grok=False,
    )

    buy_hold = {"status": "INSUFFICIENT_FOLLOWUP_DATA"}
    paper_result = {"status": "NOT_RUN"}

    if path_error:
        data_status = path_error
    elif len(analysis_path) < 2:
        data_status = "INSUFFICIENT_FOLLOWUP_DATA"
    elif analysis_window_complete:
        data_status = "COMPLETE_24H_WINDOW"
    elif analysis_window_horizon_reached:
        data_status = "INSUFFICIENT_TEMPORAL_COVERAGE_24H_WINDOW"
    else:
        data_status = "PROVISIONAL_24H_WINDOW"

    if len(analysis_path) >= 2:
        buy_hold = bi_simulator.simulate_buy_and_hold(
            analysis_path[0]["price_usd"],
            analysis_path[-1]["price_usd"],
        )

        if not analysis_window_complete:
            buy_hold["status"] = (
                "PROVISIONAL_INSUFFICIENT_TEMPORAL_COVERAGE"
                if analysis_window_horizon_reached
                else "PROVISIONAL_MARK_TO_MARKET"
            )
            buy_hold["is_provisional"] = True
            buy_hold["provisional_reason"] = (
                "TEMPORAL_GAPS_EXCEED_300_SECONDS"
                if analysis_window_horizon_reached
                else "ANALYSIS_HORIZON_NOT_REACHED"
            )

    if execution_result.get("simulation_approved") is True:
        if len(analysis_path) >= 2:
            paper_result = bi_simulator._simulate_paper_path(
                mint,
                scout_event.get("symbol"),
                scout_event.get("strategy"),
                analysis_path,
                candidate_override=execution_result,
            )

        else:
            if path_error == "MISSING_FIRST_MARKET_PRICE":
                paper_result = {
                    "status": "NOT_RUN",
                    "reason": "MISSING_FIRST_MARKET_PRICE",
                    "live_execution": False,
                    "orders_submitted": 0,
                }
            else:
                paper_result = {
                    "status": "INSUFFICIENT_FOLLOWUP_DATA",
                    "live_execution": False,
                    "orders_submitted": 0,
                }
    else:
        paper_result = {
            "status": "NOT_RUN",
            "reason": (
                execution_result.get("reasons")
                or ["EXECUTOR did not approve simulation"]
            ),
            "live_execution": False,
            "orders_submitted": 0,
        }

    paper_temporal_coverage = None
    if paper_result.get("status") == "SIMULATED":
        closed_at = bi_simulator._parse_timestamp(
            paper_result.get("closed_at")
        )
        paper_path = [
            item
            for item in analysis_path
            if closed_at is None
            or item["_observed_datetime"] <= closed_at
        ]
        paper_temporal_coverage = (
            bi_simulator._measure_temporal_coverage(paper_path)
        )
        paper_result["temporal_coverage"] = paper_temporal_coverage

        paper_coverage_complete = paper_temporal_coverage[
            "interval_coverage_complete"
        ]

        if not paper_coverage_complete:
            paper_result["simulation_status"] = "SIMULATED"
            paper_result["status"] = (
                "PROVISIONAL_INSUFFICIENT_TEMPORAL_COVERAGE"
            )
            paper_result["is_provisional"] = True
            paper_result["provisional_reason"] = (
                "TEMPORAL_GAPS_EXCEED_300_SECONDS_BEFORE_EXIT"
            )
        elif (
            paper_result.get("exit_reason") == "CYCLE_END"
            and not analysis_window_horizon_reached
        ):
            paper_result["status"] = "PROVISIONAL_MARK_TO_MARKET"
            paper_result["is_provisional"] = True
            paper_result["provisional_reason"] = (
                "ANALYSIS_HORIZON_NOT_REACHED"
            )

    if ranker_result.get("decision") != "TRADE_CANDIDATE":
        classification = "BLOCKED_BY_OPPORTUNITY_RANKER"
    elif risk_result.get("risk_status") != "ELIGIBLE_FOR_SIMULATION":
        classification = "BLOCKED_BY_REMAINING_RISK_CONTROLS"
    elif execution_result.get("simulation_approved") is not True:
        classification = "BLOCKED_BY_EXECUTOR"
    elif len(analysis_path) < 2:
        classification = "INCONCLUSIVE_INSUFFICIENT_PRICE_HISTORY"
    elif paper_result.get("status") == (
        "PROVISIONAL_INSUFFICIENT_TEMPORAL_COVERAGE"
    ):
        classification = "INCONCLUSIVE_TEMPORAL_COVERAGE"
    elif paper_result.get("status") == "PROVISIONAL_MARK_TO_MARKET":
        classification = "IN_PROGRESS_DATA_CAPTURE"
    elif paper_result.get("status") != "SIMULATED":
        classification = "INCONCLUSIVE_PAPER_SIMULATION"
    elif paper_result.get("realized_pnl_usd", 0) > 0:
        classification = "FILTER_BYPASS_WOULD_HAVE_PROFITED"
    elif paper_result.get("realized_pnl_usd", 0) < 0:
        classification = "FILTER_BYPASS_WOULD_HAVE_LOST"
    else:
        classification = "FILTER_BYPASS_WOULD_HAVE_BEEN_FLAT"

    actual = {}
    for agent in (
        "ANALYST", "OPPORTUNITY_RANKER", "RISK", "EXECUTOR"
    ):
        if group[agent]:
            actual[agent] = _decision_snapshot(group[agent][0])

    entry = analysis_path[0] if analysis_path else None
    final = analysis_path[-1] if analysis_path else None

    return {
        "schema_version": 1,
        "cycle_id": cycle_id,
        "mint": mint,
        "symbol": scout_event.get("symbol"),
        "strategy": scout_event.get("strategy"),
        "first_seen_at": record.get("first_seen_at"),
        "first_market_price_context": record.get(
            "first_market_price_context"
        ),
        "entry": (
            {
                "price_usd": entry["price_usd"],
                "observed_at": entry["observed_at"],
                "pair_address": entry.get("pair_address"),
            }
            if entry else None
        ),
        "period_end": (
            {
                "price_usd": final["price_usd"],
                "observed_at": final["observed_at"],
            }
            if final else None
        ),
        "analysis_window": {
            "required_hours": analysis_window_hours,
            "target_end_at": (
                target_at.isoformat() if target_at else None
            ),
            "actual_end_at": (
                final["observed_at"] if final else None
            ),
            "observed_hours": elapsed_hours,
            "horizon_reached": analysis_window_horizon_reached,
            "complete": analysis_window_complete,
            "coverage_complete": analysis_window_complete,
            "temporal_coverage": analysis_window_coverage,
            "status": data_status,
        },
        "observation_count": len(analysis_path),
        "original_filter_decision": {
            "status": filter_status,
            "reasons": filter_event.get("reasons", []),
            "checks": filter_event.get("checks"),
        },
        "actual_downstream_decisions": actual,
        "counterfactual_filter": "BYPASSED_ANALYTIC_ONLY",
        "counterfactual_analyst": {
            "opportunity_score": analyst_result.get("opportunity_score"),
            "opportunity_class": analyst_result.get("opportunity_class"),
            "security_approved": analyst_result.get("security_approved"),
            "reasons": analyst_result.get("analysis_reasons", []),
        },
        "counterfactual_opportunity_ranker": {
            "decision": ranker_result.get("decision"),
            "rank": ranker_result.get("rank"),
            "rank_score": ranker_result.get("rank_score"),
            "data_quality_score": ranker_result.get("data_quality_score"),
            "security_classification": ranker_result.get(
                "security_classification"
            ),
            "reasons": ranker_result.get("reasons", []),
        },
        "counterfactual_risk": {
            "status": risk_result.get("risk_status"),
            "reasons": risk_result.get("reasons", []),
        },
        "counterfactual_executor": {
            "status": execution_result.get("execution_status"),
            "approved": execution_result.get("simulation_approved"),
            "reasons": execution_result.get("reasons", []),
        },
        "market_buy_and_hold": buy_hold,
        "paper_rules": paper_result,
        "price_history_status": data_status,
        "classification": classification,
        "interpretation": (
            "Resultado hipotético de omitir FILTER conservando ANALYST, "
            "RISK, EXECUTOR y PAPER. Una rentabilidad positiva no demuestra "
            "que el token fuera seguro ni que FILTER se equivocara."
        ),
        "live_execution": False,
        "orders_submitted": 0,
    }


def _group_start_time(group, cycle_id):
    for agent in ("SCOUT", "FILTER", "ANALYST", "RISK", "EXECUTOR"):
        for item in group.get(agent, []):
            value = item.get("pipeline_started_at")
            if isinstance(value, str):
                return value
    return str(cycle_id)


def generate_filter_bypass_report(
    decisions_path=None,
    history_path=None,
    observations_path=None,
    output_path=None,
    ohlcv_path=None,
):
    decisions = load_decisions(decisions_path)

    history_source = Path(history_path or HISTORY_FILE)
    if history_source.exists():
        with history_source.open("r", encoding="utf-8") as file:
            history = json.load(file)
        if not isinstance(history, dict):
            raise ValueError("scout_history.json debe ser un objeto JSON.")
    else:
        history = {}

    observations = bi_simulator.load_combined_market_observations(
        observations_path or OBSERVATIONS_FILE,
        ohlcv_path,
    )
    observations_by_mint = defaultdict(list)
    for item in observations:
        observations_by_mint[item["mint"]].append(item)

    cycle_groups = _group_decisions(decisions)

    # Consolidar ciclos por mint. Solo se consideran pérdidas potenciales
    # cuando FILTER revisó/rechazó y el pipeline no llegó a simular el token.
    # Las revisiones condicionales que RISK/EXECUTOR sí aprobaron para PAPER
    # no se contabilizan como oportunidades perdidas.
    by_mint = defaultdict(list)
    for (cycle_id, mint), group in cycle_groups.items():
        by_mint[mint].append((cycle_id, group))

    results = []

    for mint, mint_cycles in by_mint.items():
        filter_history = []
        first_blocked_case = None

        for cycle_id, group in mint_cycles:
            filter_event = (
                group["FILTER"][0] if group["FILTER"] else None
            )

            if filter_event is not None:
                filter_history.append({
                    "cycle_id": cycle_id,
                    "pipeline_started_at": filter_event.get(
                        "pipeline_started_at"
                    ),
                    "status": filter_event.get("decision_status"),
                    "reasons": filter_event.get("reasons", []),
                })

            scout_event = next(
                (
                    item for item in group["SCOUT"]
                    if item.get("decision_status") == "QUALIFIED"
                ),
                None,
            )

            ranker_event = (
                group["OPPORTUNITY_RANKER"][0]
                if group["OPPORTUNITY_RANKER"]
                else None
            )
            risk_event = (
                group["RISK"][0] if group["RISK"] else None
            )
            executor_event = (
                group["EXECUTOR"][0] if group["EXECUTOR"] else None
            )
            was_conditionally_simulated = (
                ranker_event is not None
                and ranker_event.get("decision_status") == "TRADE_CANDIDATE"
                and risk_event is not None
                and risk_event.get("decision_status") == "ELIGIBLE_FOR_SIMULATION"
                and executor_event is not None
                and executor_event.get("decision_status") == "APPROVED"
            )

            if (
                first_blocked_case is None
                and scout_event is not None
                and filter_event is not None
                and not was_conditionally_simulated
                and filter_event.get("decision_status") in (
                    "REVIEW",
                    "REJECTED",
                )
            ):
                first_blocked_case = (
                    cycle_id,
                    group,
                    filter_event,
                )

        if first_blocked_case is None:
            continue

        cycle_id, group, first_filter_event = first_blocked_case

        result = _simulate_one_group(
            cycle_id,
            mint,
            group,
            history,
            observations_by_mint,
        )

        if result is None:
            continue

        result["filter_decision_history"] = filter_history
        result["related_cycle_ids"] = [
            cycle_id_item for cycle_id_item, _ in mint_cycles
        ]

        first_block_index = next(
            (
                index
                for index, item in enumerate(filter_history)
                if item["cycle_id"] == cycle_id
            ),
            -1,
        )
        later_filter_history = (
            filter_history[first_block_index + 1:]
            if first_block_index >= 0
            else []
        )
        result["later_filter_pass_seen"] = any(
            item["status"] == "PASSED"
            for item in later_filter_history
        )

        if result["later_filter_pass_seen"]:
            result["interpretation"] += (
                " El historial muestra que FILTER aprobó el token en un "
                "ciclo posterior; no debe describirse como un bloqueo "
                "permanente."
            )

        results.append(result)

    counts = Counter(item["classification"] for item in results)

    report = {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "mode": "FILTER_BYPASS_COUNTERFACTUAL_ONLY",
        "live_execution": False,
        "orders_submitted": 0,
        "analysis_window_hours": float(paper_trader.MAX_HOLD_HOURS),
        "summary": {
            "cases_total": len(results),
            "unique_tokens": len({item["mint"] for item in results}),
            "classification_counts": dict(counts),
            "portfolio_pnl_aggregation": False,
        },
        "limitations": [
            "Se genera un solo caso por mint, usando el primer ciclo en "
            "que SCOUT calificó y FILTER devolvió REVIEW o REJECTED.",
            "Se conserva el historial de decisiones FILTER de ciclos posteriores.",
            "La ventana inicial dura el máximo de permanencia PAPER configurado.",
            "Si no existe una observación que alcance el horizonte, la "
            "rentabilidad se marca como provisional.",
            "ANALYST, Opportunity Ranker, RISK y EXECUTOR se vuelven a "
            "ejecutar; FILTER se marca como aprobado solo dentro del análisis.",
            "Las revisiones condicionales que sí llegaron a PAPER no se cuentan como bypass.",
            "Las simulaciones PAPER se aíslan por token con capital independiente.",
            "Los resultados no son una cartera consolidada ni descuentan "
            "competencia por capital entre tokens.",
            "Los snapshots y cierres OHLCV amplían la cobertura temporal, "
            "pero las simulaciones usan únicamente precios observados y "
            "cierres de velas completas.",
            "Los máximos y mínimos OHLCV no se usan para simular ejecuciones: "
            "no se conoce la secuencia intravela ni puede confirmarse si "
            "un SL o TP habría sido alcanzado y ejecutado dentro de la vela.",
            "La cobertura de precios y una rentabilidad hipotética no "
            "demuestran la seguridad del token.",
        ],
        "cases": results,
    }

    output = Path(output_path or OUTPUT_FILE)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(output.name + ".tmp")

    with temporary.open("w", encoding="utf-8") as file:
        json.dump(
            report,
            file,
            ensure_ascii=False,
            indent=2,
            allow_nan=False,
        )
        file.flush()

    temporary.replace(output)
    return report
