"""Read-only evidence context for the GAT Grok Director."""

import json
import math
from datetime import datetime, timezone
from pathlib import Path

from config import settings


SCHEMA_VERSION = 1
MAX_SOURCE_BYTES = 25_000_000


class ContextBuildError(ValueError):
    """Context cannot be safely constructed."""


def _utc_now(value=None):
    if value is None:
        return datetime.now(timezone.utc)
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ContextBuildError("now requiere zona horaria.")
    return value.astimezone(timezone.utc)


def _timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if math.isfinite(value) else None


def _safe_text(value, limit=300):
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value[:limit] if value else None


def _text_list(value, limit=10, item_limit=300):
    if not isinstance(value, list):
        return []
    return [
        item.strip()[:item_limit]
        for item in value[:limit]
        if isinstance(item, str) and item.strip()
    ]


def _count_map(value):
    if not isinstance(value, dict):
        return {}
    result = {}
    for key, count in value.items():
        number = _number(count)
        if isinstance(key, str) and number is not None and number >= 0:
            result[key[:100]] = number
    return result


def _load_source(name, path, now, max_age_hours):
    path = Path(path)
    result = {
        "name": name,
        "file": path.name,
        "status": "MISSING",
        "generated_at": None,
        "modified_at": None,
        "age_hours": None,
        "freshness_basis": None,
        "record_count": None,
        "_data": None,
        "_effective_time": None,
    }

    if not path.is_file():
        return result

    try:
        stat = path.stat()
    except OSError:
        result["status"] = "UNREADABLE"
        return result

    modified = datetime.fromtimestamp(stat.st_mtime, timezone.utc)
    result["modified_at"] = modified.isoformat()

    if stat.st_size > MAX_SOURCE_BYTES:
        result["status"] = "TOO_LARGE"
        return result

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        result["status"] = "INVALID_JSON"
        return result

    if not isinstance(data, (dict, list)):
        result["status"] = "INVALID_ROOT"
        return result

    generated_raw = data.get("generated_at") if isinstance(data, dict) else None

    if generated_raw is not None:
        effective = _timestamp(generated_raw)
        if effective is None:
            result["status"] = "INVALID_TIMESTAMP"
            result["_data"] = data
            return result
        result["generated_at"] = effective.isoformat()
        result["freshness_basis"] = "generated_at"
    else:
        effective = modified
        result["freshness_basis"] = "file_modified_at"

    age_seconds = (now - effective).total_seconds()
    result["age_hours"] = round(age_seconds / 3600.0, 3)
    result["_effective_time"] = effective
    result["_data"] = data

    if isinstance(data, list):
        result["record_count"] = len(data)
    elif isinstance(data.get("tokens"), list):
        result["record_count"] = len(data["tokens"])
    elif isinstance(data.get("cases"), list):
        result["record_count"] = len(data["cases"])

    if age_seconds < -300:
        result["status"] = "FUTURE_TIMESTAMP"
    elif age_seconds > max_age_hours * 3600:
        result["status"] = "STALE"
    else:
        result["status"] = "FRESH"

    return result


def _public_source(source):
    return {
        key: value
        for key, value in source.items()
        if not key.startswith("_")
    }


def _summary(source):
    data = source.get("_data")
    if not isinstance(data, dict):
        return {}
    value = data.get("summary")
    return value if isinstance(value, dict) else {}


def _limitations(data, limit=10):
    value = data.get("limitations") if isinstance(data, dict) else None
    return _text_list(value, limit=limit)


def _simulation_evidence(source):
    data = source.get("_data")
    if not isinstance(data, dict):
        return None

    summary = _summary(source)
    raw_assumptions = data.get("assumptions")
    raw_assumptions = raw_assumptions if isinstance(raw_assumptions, dict) else {}

    allowed_assumptions = (
        "initial_capital_per_isolated_token_usd",
        "commission_rate_per_side",
        "slippage_bps_per_side",
        "stop_loss_pct",
        "take_profit_pct",
        "max_hold_hours",
        "risk_per_trade_pct",
        "max_daily_loss_pct",
        "max_total_exposure_pct",
        "max_open_positions",
        "portfolio_aggregation",
    )

    assumptions = {}
    for key in allowed_assumptions:
        value = raw_assumptions.get(key)
        if isinstance(value, bool) or isinstance(value, str):
            assumptions[key] = value
        elif _number(value) is not None:
            assumptions[key] = value

    return {
        "file": source["file"],
        "freshness": source["status"],
        "generated_at": source["generated_at"],
        "age_hours": source["age_hours"],
        "mode": _safe_text(data.get("mode"), 100),
        "live_execution": data.get("live_execution")
            if isinstance(data.get("live_execution"), bool) else None,
        "orders_submitted": _number(data.get("orders_submitted")),
        "summary": {
            "tokens_total": _number(summary.get("tokens_total")),
            "status_counts": _count_map(summary.get("status_counts")),
        },
        "assumptions": assumptions,
        "limitations": _limitations(data),
    }


def _counterfactual_evidence(source):
    data = source.get("_data")
    if not isinstance(data, dict):
        return None

    summary = _summary(source)
    return {
        "file": source["file"],
        "freshness": source["status"],
        "generated_at": source["generated_at"],
        "age_hours": source["age_hours"],
        "mode": _safe_text(data.get("mode"), 100),
        "live_execution": data.get("live_execution")
            if isinstance(data.get("live_execution"), bool) else None,
        "orders_submitted": _number(data.get("orders_submitted")),
        "analysis_window_hours": _number(data.get("analysis_window_hours")),
        "summary": {
            "cases_total": _number(summary.get("cases_total")),
            "unique_tokens": _number(summary.get("unique_tokens")),
            "classification_counts": _count_map(
                summary.get("classification_counts")
            ),
            "portfolio_pnl_aggregation": (
                summary.get("portfolio_pnl_aggregation")
                if isinstance(summary.get("portfolio_pnl_aggregation"), bool)
                else None
            ),
        },
        "limitations": _limitations(data),
    }


def _coverage_evidence(source):
    data = source.get("_data")
    if not isinstance(data, dict):
        return None

    summary = _summary(source)
    raw_sources = data.get("sources")
    raw_sources = raw_sources if isinstance(raw_sources, dict) else {}

    safe_sources = {}
    allowed_source_fields = (
        "exists", "tokens", "lines", "json_objects",
        "invalid_json_lines", "non_object_records",
        "valid_pipeline_decisions", "invalid_pipeline_records",
        "unique_decision_tokens", "unique_tokens_with_qualified_filter_block",
        "qualifying_blocked_cycles",
    )

    for name, metrics in raw_sources.items():
        if not isinstance(metrics, dict):
            continue
        cleaned = {}
        for field in allowed_source_fields:
            value = metrics.get(field)
            if isinstance(value, bool) or _number(value) is not None:
                cleaned[field] = value
        safe_sources[str(name)[:80]] = cleaned

    first = summary.get("first_contact")
    first = first if isinstance(first, dict) else {}
    bypass = summary.get("filter_bypass")
    bypass = bypass if isinstance(bypass, dict) else {}
    counter = summary.get("counterfactual")
    counter = counter if isinstance(counter, dict) else {}

    def selected_numbers(source, keys):
        return {
            key: _number(source.get(key))
            for key in keys
            if _number(source.get(key)) is not None
        }

    return {
        "file": source["file"],
        "freshness": source["status"],
        "generated_at": source["generated_at"],
        "age_hours": source["age_hours"],
        "mode": _safe_text(data.get("mode"), 100),
        "report_is_performance_analysis": (
            data.get("report_is_performance_analysis")
            if isinstance(data.get("report_is_performance_analysis"), bool)
            else None
        ),
        "summary": {
            "history_tokens_total": _number(summary.get("history_tokens_total")),
            "tokens_with_loaded_market_observations": _number(
                summary.get("tokens_with_loaded_market_observations")
            ),
            "tokens_reconstructable": _number(
                summary.get("tokens_reconstructable")
            ),
            "tokens_non_reconstructable": _number(
                summary.get("tokens_non_reconstructable")
            ),
            "reconstruction_status_counts": _count_map(
                summary.get("reconstruction_status_counts")
            ),
            "reconstruction_reason_counts": _count_map(
                summary.get("reconstruction_reason_counts")
            ),
            "first_contact": selected_numbers(first, (
                "with_valid_price", "with_valid_timestamp",
                "with_pool_address", "with_valid_price_and_timestamp",
            )),
            "filter_bypass": selected_numbers(bypass, (
                "tokens_with_block_evidence",
                "history_tokens_with_block_evidence",
            )),
            "counterfactual": selected_numbers(counter, (
                "full_horizon_candidates", "provisional_candidates",
                "insufficient_temporal_coverage_candidates",
                "analysis_window_hours",
            )),
        },
        "sources": safe_sources,
        "limitations": _limitations(data),
    }


def _candidate_snapshot(analyst, risk, now, max_market_age_seconds):
    mint = analyst.get("mint")
    if not isinstance(mint, str) or not mint.strip():
        return None, "INVALID_MINT"

    analyst_market = analyst.get("market_data")
    risk_market = risk.get("market_data")
    analyst_market = analyst_market if isinstance(analyst_market, dict) else {}
    risk_market = risk_market if isinstance(risk_market, dict) else {}

    market = {}
    for key in (
        "price_usd", "liquidity", "volume_1h",
        "market_cap", "age_hours", "scout_score",
    ):
        value = risk_market.get(key, analyst_market.get(key))
        if _number(value) is not None:
            market[key] = value

    observed_raw = risk_market.get(
        "price_observed_at", analyst_market.get("price_observed_at")
    )
    observed = _timestamp(observed_raw)
    price = _number(market.get("price_usd"))

    if price is None or price <= 0 or observed is None:
        return None, "MISSING_OR_INVALID_PRICE"

    age_seconds = (now - observed).total_seconds()
    if age_seconds < -5:
        return None, "FUTURE_PRICE_TIMESTAMP"
    if age_seconds > max_market_age_seconds:
        return None, "STALE_MARKET_PRICE"

    filter_status = risk.get("filter_status")
    if not isinstance(filter_status, str):
        filter_status = analyst.get("filter_status")
    if not isinstance(filter_status, str):
        filter_status = "UNKNOWN"

    security = risk.get("security_approved")
    if not isinstance(security, bool):
        security = analyst.get("security_approved")
    if not isinstance(security, bool):
        security = None

    simulation_allowed = (
        risk.get("simulation_allowed") is True
        and filter_status == "PASSED"
        and security is True
    )

    candidate = {
        "mint": mint.strip()[:64],
        "symbol": _safe_text(analyst.get("symbol"), 40),
        "strategy": _safe_text(analyst.get("strategy"), 60),
        "opportunity_score": _number(analyst.get("opportunity_score")),
        "opportunity_class": _safe_text(
            analyst.get("opportunity_class"), 40
        ),
        "filter_status": filter_status[:40],
        "security_approved": security,
        "risk_status": _safe_text(risk.get("risk_status"), 60) or "UNKNOWN",
        "simulation_allowed": simulation_allowed,
        "trading_allowed": False,
        "market_data": {
            **market,
            "price_observed_at": observed.isoformat(),
            "price_age_seconds": round(max(0.0, age_seconds), 3),
        },
        "reasons": {
            "analyst": _text_list(analyst.get("analysis_reasons"), 6, 180),
            "filter": _text_list(analyst.get("filter_reasons"), 8, 180),
            "risk": _text_list(risk.get("reasons"), 8, 180),
        },
    }
    return candidate, "CURRENT_MARKET"


def _candidate_evidence(analyst_source, risk_source, now,
                        max_market_age_seconds, max_candidates):
    analyst_data = analyst_source.get("_data")
    risk_data = risk_source.get("_data")

    if not isinstance(analyst_data, list) or not isinstance(risk_data, list):
        return [], {
            "status": "UNAVAILABLE",
            "analyst_records": 0,
            "risk_records": 0,
            "matched_records": 0,
            "fresh_market_candidates": 0,
            "stale_or_invalid_market_candidates": 0,
            "truncated": False,
        }

    analysts = {
        item.get("mint"): item
        for item in analyst_data
        if isinstance(item, dict) and isinstance(item.get("mint"), str)
    }
    risks = {
        item.get("mint"): item
        for item in risk_data
        if isinstance(item, dict) and isinstance(item.get("mint"), str)
    }

    matched = []
    invalid_count = 0

    for mint, analyst in analysts.items():
        risk = risks.get(mint)
        if risk is None:
            continue
        item, status = _candidate_snapshot(
            analyst, risk, now, max_market_age_seconds
        )
        if item is None:
            invalid_count += 1
        else:
            matched.append(item)

    paired_files_fresh = (
        analyst_source["status"] == "FRESH"
        and risk_source["status"] == "FRESH"
    )

    analyst_time = analyst_source.get("_effective_time")
    risk_time = risk_source.get("_effective_time")
    pair_aligned = (
        analyst_time is not None
        and risk_time is not None
        and abs((analyst_time - risk_time).total_seconds()) <= 300
    )

    source_ready = paired_files_fresh and pair_aligned
    current_candidates = matched if source_ready else []
    truncated = len(current_candidates) > max_candidates

    return current_candidates[:max_candidates], {
        "status": (
            "FRESH_MATCHED"
            if source_ready and current_candidates
            else "HISTORICAL_OR_INCOMPLETE"
        ),
        "analyst_records": len(analyst_data),
        "risk_records": len(risk_data),
        "matched_records": len(set(analysts) & set(risks)),
        "fresh_market_candidates": len(matched),
        "stale_or_invalid_market_candidates": invalid_count,
        "source_files_within_5_minutes": pair_aligned,
        "truncated": truncated,
    }


def _wallet_intelligence_evidence(source, now, max_age_hours):
    data = source.get("_data")
    if not isinstance(data, dict):
        return None

    raw_tokens = data.get("tokens")
    raw_tokens = raw_tokens if isinstance(raw_tokens, list) else []
    tokens = []
    for item in raw_tokens[:10]:
        if not isinstance(item, dict):
            continue
        observed = _timestamp(item.get("observed_at"))
        if observed is None:
            continue
        age_seconds = (now - observed).total_seconds()
        if age_seconds < -300 or age_seconds > max_age_hours * 3600:
            continue

        early_wallets = []
        raw_early = item.get("early_wallets")
        for wallet in (raw_early[:5] if isinstance(raw_early, list) else []):
            if not isinstance(wallet, dict):
                continue
            address = _safe_text(wallet.get("wallet"), 64)
            if not address:
                continue
            early_wallets.append({
                "wallet": address,
                "first_observed_at": _safe_text(wallet.get("first_observed_at"), 40),
                "token_amount_delta": _number(wallet.get("token_amount_delta")),
                "signature": _safe_text(wallet.get("signature"), 120),
                "slot": _number(wallet.get("slot")),
            })

        shared_funders = []
        raw_shared = item.get("shared_funders")
        for relation in (raw_shared[:10] if isinstance(raw_shared, list) else []):
            if not isinstance(relation, dict):
                continue
            funder = _safe_text(relation.get("funder"), 64)
            if not funder:
                continue
            shared_funders.append({
                "funder": funder,
                "wallets": _text_list(relation.get("wallets"), 5, 64),
                "wallet_count": _number(relation.get("wallet_count")),
                "signal": "SHARED_INCOMING_SOL_FUNDER",
                "interpretation": (
                    "Observed common funding source; not proof of shared ownership."
                ),
            })

        wallet_funding = []
        raw_funding = item.get("wallet_funding")
        for funding in (raw_funding[:5] if isinstance(raw_funding, list) else []):
            if not isinstance(funding, dict):
                continue
            wallet = _safe_text(funding.get("wallet"), 64)
            if not wallet:
                continue
            wallet_funding.append({
                "wallet": wallet,
                "status": _safe_text(funding.get("status"), 60),
                "funders": _text_list(funding.get("funders"), 10, 64),
            })

        creator_raw = item.get("creator")
        creator_raw = creator_raw if isinstance(creator_raw, dict) else {}
        creator = {
            "address": _safe_text(creator_raw.get("address"), 64),
            "status": _safe_text(creator_raw.get("status"), 40),
            "instruction": _safe_text(creator_raw.get("instruction"), 40),
            "program_id": _safe_text(creator_raw.get("program_id"), 64),
            "signature": _safe_text(creator_raw.get("signature"), 120),
            "created_at": _safe_text(creator_raw.get("created_at"), 40),
            "fee_payer": _safe_text(creator_raw.get("fee_payer"), 64),
            "evidence_basis": _safe_text(creator_raw.get("evidence_basis"), 100),
        }

        raw_history = item.get("creator_history")
        raw_history = raw_history if isinstance(raw_history, dict) else {}
        creator_launches = []
        raw_launches = raw_history.get("launches")
        for launch in (raw_launches[:20] if isinstance(raw_launches, list) else []):
            if not isinstance(launch, dict):
                continue
            launch_mint = _safe_text(launch.get("mint"), 64)
            if not launch_mint:
                continue
            creator_launches.append({
                "mint": launch_mint,
                "created_at": _safe_text(launch.get("created_at"), 40),
                "signature": _safe_text(launch.get("signature"), 120),
                "instruction": _safe_text(launch.get("instruction"), 40),
                "program_id": _safe_text(launch.get("program_id"), 64),
                "evidence_basis": _safe_text(launch.get("evidence_basis"), 100),
            })
        history_coverage = raw_history.get("coverage")
        history_coverage = (
            history_coverage if isinstance(history_coverage, dict) else {}
        )
        creator_history = {
            "creator": _safe_text(raw_history.get("creator"), 64),
            "status": _safe_text(raw_history.get("status"), 40),
            "history_scope": _safe_text(raw_history.get("history_scope"), 100),
            "launches_returned": _number(raw_history.get("launches_returned")),
            "launches_last_24h": _number(raw_history.get("launches_last_24h")),
            "launches_last_7d": _number(raw_history.get("launches_last_7d")),
            "launches_last_30d": _number(raw_history.get("launches_last_30d")),
            "earliest_launch": _safe_text(raw_history.get("earliest_launch"), 40),
            "latest_launch": _safe_text(raw_history.get("latest_launch"), 40),
            "median_launch_interval_hours": _number(
                raw_history.get("median_launch_interval_hours")
            ),
            "coverage": {
                "stopped_on": _safe_text(history_coverage.get("stopped_on"), 40),
                "scanned_transactions": _number(
                    history_coverage.get("scanned_transactions")
                ),
                "matched_transactions": _number(
                    history_coverage.get("matched_transactions")
                ),
                "pagination_pending": (
                    history_coverage.get("pagination_pending")
                    if isinstance(history_coverage.get("pagination_pending"), bool)
                    else None
                ),
                "complete_for_scanned_scope": (
                    history_coverage.get("complete_for_scanned_scope")
                    if isinstance(
                        history_coverage.get("complete_for_scanned_scope"), bool
                    ) else None
                ),
                "credits_charged": _number(
                    history_coverage.get("credits_charged")
                ),
            },
            "launches": creator_launches,
            "limitations": _text_list(raw_history.get("limitations"), 10, 240),
        }

        raw_dex = item.get("dex_swaps")
        raw_dex = raw_dex if isinstance(raw_dex, dict) else {}
        dex_transactions = []
        raw_dex_transactions = raw_dex.get("transactions")
        for swap in (
            raw_dex_transactions[:25]
            if isinstance(raw_dex_transactions, list) else []
        ):
            if not isinstance(swap, dict):
                continue
            signature = _safe_text(swap.get("signature"), 120)
            if not signature:
                continue
            dex_transactions.append({
                "signature": signature,
                "block_time": _safe_text(swap.get("block_time"), 40),
                "direction": _safe_text(swap.get("direction"), 40),
                "protocol": _safe_text(swap.get("protocol"), 60),
                "trader_wallet": _safe_text(swap.get("trader_wallet"), 64),
                "fee_payer": _safe_text(swap.get("fee_payer"), 64),
                "input_mint": _safe_text(swap.get("input_mint"), 64),
                "input_amount": _safe_text(swap.get("input_amount"), 80),
                "output_mint": _safe_text(swap.get("output_mint"), 64),
                "output_amount": _safe_text(swap.get("output_amount"), 80),
                "description": _safe_text(swap.get("description"), 240),
                "evidence_basis": _safe_text(swap.get("evidence_basis"), 100),
            })
        dex_swaps = {
            "status": _safe_text(raw_dex.get("status"), 40),
            "buys": _number(raw_dex.get("buys")),
            "sells": _number(raw_dex.get("sells")),
            "round_trip_or_complex": _number(
                raw_dex.get("round_trip_or_complex")
            ),
            "unique_signer_wallets": _number(
                raw_dex.get("unique_signer_wallets")
            ),
            "fee_payers": _number(raw_dex.get("fee_payers")),
            "first_observed_swap": _safe_text(
                raw_dex.get("first_observed_swap"), 40
            ),
            "last_observed_swap": _safe_text(
                raw_dex.get("last_observed_swap"), 40
            ),
            "coverage": (
                {
                    "stopped_on": _safe_text(
                        (raw_dex.get("coverage") or {}).get("stopped_on"), 40
                    ),
                    "scanned_transactions": _number(
                        (raw_dex.get("coverage") or {}).get("scanned_transactions")
                    ),
                    "matched_transactions": _number(
                        (raw_dex.get("coverage") or {}).get("matched_transactions")
                    ),
                    "pagination_pending": (
                        (raw_dex.get("coverage") or {}).get("pagination_pending")
                        if isinstance(
                            (raw_dex.get("coverage") or {}).get("pagination_pending"),
                            bool,
                        ) else None
                    ),
                    "complete_for_scanned_scope": (
                        (raw_dex.get("coverage") or {}).get(
                            "complete_for_scanned_scope"
                        )
                        if isinstance(
                            (raw_dex.get("coverage") or {}).get(
                                "complete_for_scanned_scope"
                            ), bool
                        ) else None
                    ),
                    "credits_charged": _number(
                        (raw_dex.get("coverage") or {}).get("credits_charged")
                    ),
                }
                if isinstance(raw_dex.get("coverage"), dict) else None
            ),
            "transactions": dex_transactions,
            "limitations": _text_list(raw_dex.get("limitations"), 8, 240),
        }

        coverage = item.get("coverage")
        coverage = coverage if isinstance(coverage, dict) else {}
        tokens.append({
            "mint": _safe_text(item.get("mint"), 64),
            "symbol": _safe_text(item.get("symbol"), 40),
            "status": _safe_text(item.get("status"), 40),
            "decision_at_analysis": _safe_text(item.get("decision_at_analysis"), 40),
            "observed_at": observed.isoformat(),
            "age_hours": round(max(0.0, age_seconds) / 3600.0, 3),
            "transactions_scanned": _number(item.get("transactions_scanned")),
            "early_wallets": early_wallets,
            "wallet_funding": wallet_funding,
            "shared_funders": shared_funders,
            "creator": creator,
            "creator_history": creator_history,
            "dex_swaps": dex_swaps,
            "coverage": {
                "transaction_history": _safe_text(
                    coverage.get("transaction_history"), 60
                ),
                "funding_history": _safe_text(
                    coverage.get("funding_history"), 60
                ),
                "wallets_checked": _number(coverage.get("wallets_checked")),
                "history_limit_reached": (
                    coverage.get("history_limit_reached")
                    if isinstance(coverage.get("history_limit_reached"), bool)
                    else None
                ),
                "funding_sample_limit_reached": (
                    coverage.get("funding_sample_limit_reached")
                    if isinstance(coverage.get("funding_sample_limit_reached"), bool)
                    else None
                ),
                "dex_swaps": _safe_text(coverage.get("dex_swaps"), 40),
                "creator_discovery": _safe_text(
                    coverage.get("creator_discovery"), 40
                ),
                "creator_history": _safe_text(
                    coverage.get("creator_history"), 40
                ),
            },
            "limitations": _text_list(item.get("limitations"), 10, 240),
        })

    status_counts = {}
    for token in tokens:
        status = token.get("status")
        if isinstance(status, str):
            status_counts[status] = status_counts.get(status, 0) + 1

    return {
        "file": source["file"],
        "freshness": source["status"],
        "generated_at": source["generated_at"],
        "age_hours": source["age_hours"],
        "provider": _safe_text(data.get("provider"), 40),
        "credits_estimated": _number(data.get("credits_estimated")),
        "requests_used": _number(data.get("requests_used")),
        "summary": {
            "tokens_reported": len(raw_tokens),
            "tokens_current": len(tokens),
            "status_counts": status_counts,
            "early_wallet_candidates": sum(
                len(token["early_wallets"]) for token in tokens
            ),
            "shared_funder_signals": sum(
                len(token["shared_funders"]) for token in tokens
            ),
            "dex_buys": sum(
                _number(token["dex_swaps"].get("buys")) or 0 for token in tokens
            ),
            "dex_sells": sum(
                _number(token["dex_swaps"].get("sells")) or 0 for token in tokens
            ),
            "creators_identified": sum(
                1 for token in tokens
                if token["creator"].get("status") == "IDENTIFIED"
            ),
            "creator_prior_launches": sum(
                _number(token["creator_history"].get("launches_returned")) or 0
                for token in tokens
            ),
        },
        "tokens": tokens,
        "limitations": _limitations(data),
    }


def build_director_context(
    *,
    data_dir=None,
    simulation_path=None,
    final_simulation_paths=None,
    counterfactual_path=None,
    coverage_path=None,
    wallet_intelligence_path=None,
    analyst_path=None,
    risk_path=None,
    now=None,
    max_age_hours=6.0,
    max_market_age_seconds=60.0,
    max_candidates=25,
):
    """Build a bounded, read-only evidence package. Never submits orders."""
    now = _utc_now(now)

    if (
        isinstance(max_age_hours, bool)
        or not isinstance(max_age_hours, (int, float))
        or not math.isfinite(max_age_hours)
        or max_age_hours <= 0
    ):
        raise ContextBuildError("max_age_hours debe ser positivo.")

    if (
        isinstance(max_market_age_seconds, bool)
        or not isinstance(max_market_age_seconds, (int, float))
        or not math.isfinite(max_market_age_seconds)
        or max_market_age_seconds <= 0
    ):
        raise ContextBuildError("max_market_age_seconds debe ser positivo.")

    if (
        isinstance(max_candidates, bool)
        or not isinstance(max_candidates, int)
        or not 1 <= max_candidates <= 100
    ):
        raise ContextBuildError("max_candidates debe estar entre 1 y 100.")

    root = Path(settings.DATA_DIR if data_dir is None else data_dir)

    def path_or_default(value, filename):
        return Path(value) if value is not None else root / filename

    simulation_file = path_or_default(
        simulation_path, "bi_simulation_report.json"
    )
    counter_file = path_or_default(
        counterfactual_path, "bi_filter_bypass_report.json"
    )
    coverage_file = path_or_default(
        coverage_path, "bi_coverage_report.json"
    )
    wallet_intelligence_file = path_or_default(
        wallet_intelligence_path, "wallet_intelligence_report.json"
    )
    analyst_file = path_or_default(analyst_path, "analyst_results.json")
    risk_file = path_or_default(risk_path, "risk_results.json")

    if final_simulation_paths is None:
        final_files = sorted(
            root.glob("bi_report_final_*.json"),
            key=lambda item: item.stat().st_mtime,
            reverse=True,
        )[:3]
    else:
        final_files = [Path(item) for item in final_simulation_paths][:3]

    sources = {
        "simulation": _load_source(
            "simulation", simulation_file, now, max_age_hours
        ),
        "counterfactual": _load_source(
            "counterfactual", counter_file, now, max_age_hours
        ),
        "coverage": _load_source(
            "coverage", coverage_file, now, max_age_hours
        ),
        "wallet_intelligence": _load_source(
            "wallet_intelligence", wallet_intelligence_file, now, max_age_hours
        ),
        "analyst": _load_source(
            "analyst", analyst_file, now, max_age_hours
        ),
        "risk": _load_source(
            "risk", risk_file, now, max_age_hours
        ),
    }

    for index, file in enumerate(final_files, start=1):
        sources[f"final_simulation_{index}"] = _load_source(
            f"final_simulation_{index}", file, now, max_age_hours
        )

    coverage_summary = _summary(sources["coverage"])
    coverage_token_count = _number(
        coverage_summary.get("history_tokens_total")
    )

    simulation_reports = []
    comparisons = []

    for name, source in sources.items():
        if name != "simulation" and not name.startswith("final_simulation_"):
            continue

        item = _simulation_evidence(source)
        if item is None:
            continue

        count = item["summary"]["tokens_total"]
        coverage_time = sources["coverage"].get("_effective_time")
        report_time = source.get("_effective_time")

        time_aligned = (
            report_time is not None
            and coverage_time is not None
            and abs((report_time - coverage_time).total_seconds()) <= 300
        )
        count_matches = (
            count is not None
            and coverage_token_count is not None
            and count == coverage_token_count
        )

        item["coverage_snapshot_comparable"] = (
            time_aligned and count_matches
        )
        simulation_reports.append(item)

        comparisons.append({
            "simulation_file": source["file"],
            "coverage_file": sources["coverage"]["file"],
            "timestamps_within_5_minutes": time_aligned,
            "token_counts_match": count_matches,
            "comparable": time_aligned and count_matches,
        })

    counter_evidence = _counterfactual_evidence(sources["counterfactual"])
    coverage_evidence = _coverage_evidence(sources["coverage"])
    wallet_intelligence_evidence = _wallet_intelligence_evidence(
        sources["wallet_intelligence"], now, max_age_hours
    )

    counter_time = sources["counterfactual"].get("_effective_time")
    coverage_time = sources["coverage"].get("_effective_time")
    counter_aligned = (
        counter_time is not None
        and coverage_time is not None
        and abs((counter_time - coverage_time).total_seconds()) <= 300
    )

    candidates, candidate_quality = _candidate_evidence(
        sources["analyst"],
        sources["risk"],
        now,
        max_market_age_seconds,
        max_candidates,
    )

    reconstructable = (
        coverage_evidence["summary"]["tokens_reconstructable"]
        if coverage_evidence is not None else None
    )
    cases_total = (
        counter_evidence["summary"]["cases_total"]
        if counter_evidence is not None else None
    )

    current_available = (
        candidate_quality["status"] == "FRESH_MATCHED"
        and bool(candidates)
    )

    limitations = [
        "Este paquete es contexto de análisis, no autorización de trading.",
        "Informes históricos y candidatos actuales se mantienen separados.",
        "Archivos de candidatos deben ser recientes y estar alineados temporalmente.",
        "Precios de mercado fuera de la ventana de frescura se excluyen de candidatos actuales.",
        "Resultados por token en cuentas aisladas no representan una cartera consolidada.",
        "Oportunidades contrafactuales no demuestran que una compra fuera segura.",
        "Grok solo puede proponer cambios; la validación y activación son locales.",
    ]

    if reconstructable == 0:
        limitations.append(
            "La auditoría registra cero tokens reconstruibles; no hay base "
            "suficiente para cuantificar rentabilidad de oportunidades perdidas."
        )

    if cases_total == 0:
        limitations.append(
            "El informe contrafactual no contiene casos; no se pueden "
            "extraer conclusiones de rendimiento sobre filtros omitidos."
        )

    if not current_available:
        limitations.append(
            "No hay candidatos con fuentes Analyst/Risk recientes, alineadas "
            "y precios suficientemente frescos."
        )

    if wallet_intelligence_evidence is None:
        limitations.append(
            "La inteligencia de wallets no está disponible; el proveedor "
            "opcional permanece desactivado o no ha generado un informe."
        )
    elif wallet_intelligence_evidence["freshness"] != "FRESH":
        limitations.append(
            "La inteligencia de wallets es histórica u obsoleta y no debe "
            "tratarse como señal actual."
        )
    if wallet_intelligence_evidence is not None:
        limitations.extend(wallet_intelligence_evidence["limitations"][:5])

    return {
        "schema_version": SCHEMA_VERSION,
        "context_type": "GAT_GROK_DIRECTOR_READ_ONLY",
        "generated_at": now.isoformat(),
        "context_status": (
            "CURRENT_CANDIDATES_AVAILABLE"
            if current_available
            else "INSUFFICIENT_CURRENT_EVIDENCE"
        ),
        "freshness_policy": {
            "source_max_age_hours": float(max_age_hours),
            "market_price_max_age_seconds": float(max_market_age_seconds),
            "stale_data_role": "HISTORICAL_ONLY",
        },
        "execution_authority": {
            "can_submit_orders": False,
            "can_enable_paper": False,
            "can_enable_live_trading": False,
            "can_activate_policy": False,
            "can_execute_local_tools": False,
        },
        "source_status": {
            name: _public_source(source)
            for name, source in sources.items()
        },
        "candidate_quality": candidate_quality,
        "current_candidates": candidates,
        "historical_evidence": {
            "simulation_reports": simulation_reports,
            "counterfactual_report": counter_evidence,
            "coverage_report": coverage_evidence,
            "wallet_intelligence_report": wallet_intelligence_evidence,
        },
        "cross_report_validation": {
            "simulation_coverage_comparisons": comparisons,
            "counterfactual_coverage_timestamps_aligned": counter_aligned,
            "reports_must_remain_separate": True,
        },
        "data_quality": {
            "historical_reports_available": bool(simulation_reports),
            "current_candidates_available": current_available,
            "tokens_reconstructable": reconstructable,
            "counterfactual_cases": cases_total,
        },
        "limitations": limitations,
        "decision_scope": {
            "allowed": [
                "ANALYZE_EVIDENCE",
                "IDENTIFY_DATA_GAPS",
                "PROPOSE_RESEARCH",
                "PROPOSE_POLICY_FOR_VALIDATION",
                "COMPARE_HYPOTHESES",
            ],
            "forbidden": [
                "SUBMIT_ORDERS",
                "CHANGE_ACCOUNT_BALANCE",
                "CHANGE_SECURITY_APPROVAL",
                "BYPASS_RISK_GUARD",
                "ACTIVATE_POLICY",
                "ENABLE_LIVE_TRADING",
            ],
        },
    }


def context_to_json(context, max_chars=30000):
    """Serialize the bounded context for an LLM request."""
    if (
        isinstance(max_chars, bool)
        or not isinstance(max_chars, int)
        or max_chars < 1
    ):
        raise ContextBuildError("max_chars inválido.")

    try:
        encoded = json.dumps(
            context,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        )
    except (TypeError, ValueError):
        raise ContextBuildError("El contexto no es JSON válido.") from None

    if len(encoded) > max_chars:
        raise ContextBuildError(
            f"El contexto supera el límite de {max_chars} caracteres."
        )

    return encoded
