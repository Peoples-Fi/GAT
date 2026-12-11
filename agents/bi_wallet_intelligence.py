"""Read-only evaluation of wallet signals against subsequent BI market data.

Signal availability is anchored to the wallet report collection timestamp,
not historical on-chain event timestamps. This avoids look-ahead bias.
"""
import json
import statistics
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from agents import bi_simulator
from config import settings


WALLET_REPORT_FILE = Path(settings.WALLET_INTELLIGENCE_OUTPUT)
HISTORY_FILE = Path(settings.DATA_DIR) / "scout_history.json"
OBSERVATIONS_FILE = Path(settings.DATA_DIR) / "market_observations.jsonl"
OHLCV_FILE = Path(settings.BI_MARKET_DATA_FILE)
OUTPUT_FILE = Path(settings.DATA_DIR) / "bi_wallet_signal_report.json"
SIGNAL_HISTORY_FILE = Path(settings.DATA_DIR) / "bi_wallet_signal_history.jsonl"
MAX_SIGNAL_HISTORY_RECORDS = 10000

HORIZONS_MINUTES = {
    "5m": 5,
    "15m": 15,
    "1h": 60,
    "6h": 360,
    "24h": 1440,
}
ENTRY_MAX_STALENESS_SECONDS = 600
HORIZON_MAX_DELAY_SECONDS = 900

SIGNAL_DIRECTIONS = {
    "EARLY_TOKEN_BALANCE_INCREASE": "BULLISH_CANDIDATE",
    "PARSED_DEX_NET_BUY_PRESSURE": "BULLISH_CANDIDATE",
    "PARSED_DEX_NET_SELL_PRESSURE": "RISK_CONTEXT",
    "PARSED_DEX_BALANCED_ACTIVITY": "NON_DIRECTIONAL",
    "CREATOR_PRIOR_PUMPFUN_LAUNCHES": "NON_DIRECTIONAL",
    "SHARED_INCOMING_SOL_FUNDER": "RISK_CONTEXT",
}


def _read_json(path, default=None):
    source = Path(path)
    if not source.exists():
        return default
    with source.open("r", encoding="utf-8") as stream:
        return json.load(stream)


def _parse_timestamp(value):
    return bi_simulator._parse_timestamp(value)


def _finite_number(value):
    return bi_simulator._finite_number(value)


def _valid_count(value):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value


def _wallet_features(token, collected_at):
    """Build features only from evidence available in the saved collection."""
    features = []
    if not isinstance(token, dict):
        return features

    early_wallets = token.get("early_wallets")
    valid_early = []
    for item in early_wallets if isinstance(early_wallets, list) else []:
        if not isinstance(item, dict):
            continue
        observed_at = _parse_timestamp(item.get("first_observed_at"))
        wallet = item.get("wallet")
        if (
            observed_at is not None
            and observed_at <= collected_at
            and isinstance(wallet, str)
            and wallet.strip()
        ):
            valid_early.append(item)

    if valid_early:
        features.append({
            "type": "EARLY_TOKEN_BALANCE_INCREASE",
            "direction": SIGNAL_DIRECTIONS["EARLY_TOKEN_BALANCE_INCREASE"],
            "wallet_count": len({
                item["wallet"] for item in valid_early
            }),
            "evidence_basis": "POSITIVE_TOKEN_BALANCE_DELTA",
            "interpretation": (
                "Early token recipients; these may be transfers and are not "
                "proof of DEX purchases."
            ),
        })

    dex = token.get("dex_swaps")
    dex = dex if isinstance(dex, dict) else {}
    transactions = dex.get("transactions")
    seen = set()
    swaps = []
    for item in transactions if isinstance(transactions, list) else []:
        if not isinstance(item, dict):
            continue
        direction = item.get("direction")
        if direction not in {"BUY", "SELL"}:
            continue
        block_time = _parse_timestamp(item.get("block_time"))
        if block_time is None or block_time > collected_at:
            continue
        signature = item.get("signature")
        if isinstance(signature, str) and signature in seen:
            continue
        if isinstance(signature, str):
            seen.add(signature)
        swaps.append(item)

    buys = sum(item["direction"] == "BUY" for item in swaps)
    sells = sum(item["direction"] == "SELL" for item in swaps)
    if buys or sells:
        if buys > sells:
            swap_type = "PARSED_DEX_NET_BUY_PRESSURE"
        elif sells > buys:
            swap_type = "PARSED_DEX_NET_SELL_PRESSURE"
        else:
            swap_type = "PARSED_DEX_BALANCED_ACTIVITY"
        features.append({
            "type": swap_type,
            "direction": SIGNAL_DIRECTIONS[swap_type],
            "buy_count": buys,
            "sell_count": sells,
            "unique_trader_wallets": len({
                item.get("trader_wallet") for item in swaps
                if isinstance(item.get("trader_wallet"), str)
            }),
            "sampled_swap_count": len(swaps),
            "metric_basis": "TRANSACTION_COUNT_NOT_TOKEN_VOLUME",
            "source_status": dex.get("status", "UNKNOWN"),
            "evidence_basis": "PARSED_SWAP_INPUT_OUTPUT_MINTS",
            "interpretation": (
                "Swap direction uses explicit parsed input/output mint fields; "
                "this is an observed sample, not the full market's order flow."
            ),
        })

    creator = token.get("creator")
    creator = creator if isinstance(creator, dict) else {}
    creator_history = token.get("creator_history")
    creator_history = (
        creator_history if isinstance(creator_history, dict) else {}
    )
    creator_created_at = _parse_timestamp(creator.get("created_at"))
    creator_address = creator.get("address")
    verified_creator_history = (
        creator.get("status") == "IDENTIFIED"
        and isinstance(creator_address, str)
        and creator_history.get("creator") == creator_address
        and creator_created_at is not None
        and creator_created_at <= collected_at
    )
    launches = creator_history.get("launches")
    valid_launches = []
    mint = token.get("mint")
    if verified_creator_history:
        for item in launches if isinstance(launches, list) else []:
            launch_mint = item.get("mint") if isinstance(item, dict) else None
            if (
                not isinstance(item, dict)
                or not isinstance(launch_mint, str)
                or not launch_mint.strip()
                or launch_mint == mint
            ):
                continue
            created_at = _parse_timestamp(item.get("created_at"))
            if (
                created_at is not None
                and created_at < creator_created_at
                and created_at <= collected_at
            ):
                valid_launches.append(item)
    if valid_launches:
        features.append({
            "type": "CREATOR_PRIOR_PUMPFUN_LAUNCHES",
            "direction": SIGNAL_DIRECTIONS["CREATOR_PRIOR_PUMPFUN_LAUNCHES"],
            "prior_launches_observed": len({
                item["mint"] for item in valid_launches
            }),
            "target_token_created_at": creator_created_at.isoformat(),
            "source_status": creator_history.get("status", "UNKNOWN"),
            "evidence_basis": (
                "VERIFIED_CREATOR_AND_DECODED_PRIOR_PUMPFUN_CREATE_INSTRUCTIONS"
            ),
            "interpretation": (
                "Launches strictly before the current token's verified "
                "Pump.fun creation are contextual history, not a creator "
                "profitability or token-quality record."
            ),
        })

    shared_funders = token.get("shared_funders")
    valid_funders = [
        item for item in (
            shared_funders if isinstance(shared_funders, list) else []
        )
        if isinstance(item, dict)
        and _valid_count(item.get("wallet_count")) >= 2
    ]
    if valid_funders:
        features.append({
            "type": "SHARED_INCOMING_SOL_FUNDER",
            "direction": SIGNAL_DIRECTIONS["SHARED_INCOMING_SOL_FUNDER"],
            "shared_funder_count": len(valid_funders),
            "wallets_linked": sorted({
                wallet
                for item in valid_funders
                for wallet in (
                    item.get("wallets")
                    if isinstance(item.get("wallets"), list) else []
                )
                if isinstance(wallet, str)
            }),
            "evidence_basis": "COMMON_INCOMING_SOL_OR_WSOL_FUNDER",
            "interpretation": (
                "Common funding source is an association only; it does not "
                "prove shared ownership, coordination, or malicious intent."
            ),
        })

    return features


def _market_anchor(mint, history_record, observations, collected_at):
    path, error = bi_simulator._build_price_path(
        mint, history_record, observations
    )
    if error:
        return None, {
            "status": error,
            "entry_staleness_seconds": None,
        }

    eligible = []
    for item in path:
        if item["_observed_datetime"] > collected_at:
            continue
        if item.get("observation_type") in {
            "OHLCV_CLOSE", "OHLCV_EMPTY_INTERVAL"
        }:
            # Candle closes may be backfilled after the wallet signal was
            # collected. Such a candle was not yet available as an entry quote.
            retrieved_at = _parse_timestamp(item.get("source_observed_at"))
            if retrieved_at is None or retrieved_at > collected_at:
                continue
        eligible.append(item)
    if not eligible:
        return None, {
            "status": "NO_MARKET_PRICE_AT_SIGNAL_TIME",
            "entry_staleness_seconds": None,
        }

    entry = eligible[-1]
    staleness = max(
        0.0,
        (collected_at - entry["_observed_datetime"]).total_seconds(),
    )
    if staleness > ENTRY_MAX_STALENESS_SECONDS:
        return None, {
            "status": "STALE_MARKET_PRICE_AT_SIGNAL_TIME",
            "entry_staleness_seconds": staleness,
            "maximum_staleness_seconds": ENTRY_MAX_STALENESS_SECONDS,
        }

    return {
        "path": path,
        "entry": entry,
        "entry_staleness_seconds": staleness,
    }, {
        "status": "AVAILABLE",
        "entry_staleness_seconds": staleness,
        "maximum_staleness_seconds": ENTRY_MAX_STALENESS_SECONDS,
    }


def _measure_horizon(anchor, collected_at, horizon_minutes):
    target_at = collected_at + timedelta(minutes=horizon_minutes)
    future = [
        item for item in anchor["path"]
        if item["_observed_datetime"] >= target_at
    ]
    if not future:
        return {
            "status": "INSUFFICIENT_FOLLOWUP_DATA",
            "target_at": target_at.isoformat(),
            "maximum_delay_seconds": HORIZON_MAX_DELAY_SECONDS,
        }

    exit_point = future[0]
    delay = (
        exit_point["_observed_datetime"] - target_at
    ).total_seconds()
    if delay > HORIZON_MAX_DELAY_SECONDS:
        return {
            "status": "NO_OBSERVATION_WITHIN_HORIZON_TOLERANCE",
            "target_at": target_at.isoformat(),
            "first_observation_after_target_at": (
                exit_point["_observed_datetime"].isoformat()
            ),
            "horizon_delay_seconds": delay,
            "maximum_delay_seconds": HORIZON_MAX_DELAY_SECONDS,
        }

    entry = anchor["entry"]
    simulation = bi_simulator.simulate_buy_and_hold(
        entry["price_usd"],
        exit_point["price_usd"],
    )
    gross_change = (
        (exit_point["price_usd"] / entry["price_usd"]) - 1.0
    ) * 100.0
    return {
        "status": "SIMULATED",
        "target_at": target_at.isoformat(),
        "entry_observed_at": entry["observed_at"],
        "entry_reference_price_usd": entry["price_usd"],
        "exit_observed_at": exit_point["observed_at"],
        "exit_reference_price_usd": exit_point["price_usd"],
        "horizon_delay_seconds": delay,
        "gross_price_change_pct": gross_change,
        "net_return_pct": simulation["return_pct"],
        "net_pnl_usd": simulation["realized_pnl_usd"],
        "total_fees_usd": simulation["total_fees_usd"],
        "favorable_after_costs": simulation["return_pct"] > 0,
        "cost_model": {
            "commission_rate_per_side": float(
                settings.PAPER_COMMISSION_RATE
            ),
            "slippage_bps_per_side": float(
                settings.PAPER_SLIPPAGE_BPS
            ),
        },
        "position_sizing": simulation["position_sizing"],
        "live_execution": False,
        "orders_submitted": 0,
    }


def _aggregate_outcomes(rows):
    result = {}
    for horizon in HORIZONS_MINUTES:
        selected = [
            row["outcomes"][horizon]
            for row in rows
            if isinstance(row.get("outcomes"), dict)
            and row["outcomes"].get(horizon, {}).get("status") == "SIMULATED"
        ]
        returns = [
            item["net_return_pct"] for item in selected
            if _finite_number(item.get("net_return_pct")) is not None
        ]
        favorable = sum(value > 0 for value in returns)
        result[horizon] = {
            "evaluated": len(returns),
            "favorable_after_costs": favorable,
            "unfavorable_or_flat_after_costs": len(returns) - favorable,
            "favorable_rate_pct": (
                favorable / len(returns) * 100.0 if returns else None
            ),
            "mean_net_return_pct": (
                sum(returns) / len(returns) if returns else None
            ),
            "median_net_return_pct": (
                statistics.median(returns) if returns else None
            ),
        }
    return result


def _signal_aggregates(rows):
    by_signal = {}
    signal_types = sorted({
        feature["type"]
        for row in rows
        for feature in row.get("signals", [])
    })
    for signal_type in signal_types:
        matching = [
            (row, feature)
            for row in rows
            for feature in row.get("signals", [])
            if feature.get("type") == signal_type
        ]
        direction = SIGNAL_DIRECTIONS.get(signal_type, "NON_DIRECTIONAL")
        horizons = {}
        for horizon in HORIZONS_MINUTES:
            outcomes = [
                row["outcomes"][horizon]
                for row, _ in matching
                if row.get("outcomes", {}).get(horizon, {}).get("status")
                == "SIMULATED"
            ]
            returns = [
                item["net_return_pct"] for item in outcomes
                if _finite_number(item.get("net_return_pct")) is not None
            ]
            favorable = sum(value > 0 for value in returns)
            false_positives = (
                sum(value <= 0 for value in returns)
                if direction == "BULLISH_CANDIDATE"
                else None
            )
            horizons[horizon] = {
                "evaluated": len(returns),
                "favorable_after_costs": favorable,
                "unfavorable_or_flat_after_costs": (
                    len(returns) - favorable
                ),
                "favorable_rate_pct": (
                    favorable / len(returns) * 100.0 if returns else None
                ),
                "false_positives": false_positives,
                "false_positive_rate_pct": (
                    false_positives / len(returns) * 100.0
                    if returns and false_positives is not None
                    else None
                ),
                "mean_net_return_pct": (
                    sum(returns) / len(returns) if returns else None
                ),
                "median_net_return_pct": (
                    statistics.median(returns) if returns else None
                ),
            }
        by_signal[signal_type] = {
            "direction": direction,
            "evaluation_samples_with_signal": len(matching),
            "unique_mints_with_signal": len({
                row["mint"] for row, _ in matching
            }),
            "horizons": horizons,
        }
    return by_signal


def _atomic_write(path, report):
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(output.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as stream:
        json.dump(
            report,
            stream,
            ensure_ascii=False,
            indent=2,
            allow_nan=False,
        )
        stream.flush()
    temporary.replace(output)


def _read_signal_history(path):
    source = Path(path)
    if not source.exists():
        return []
    records = []
    with source.open("r", encoding="utf-8") as stream:
        for line in stream:
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if (
                isinstance(item, dict)
                and isinstance(item.get("mint"), str)
                and isinstance(item.get("wallet_collection_at"), str)
                and isinstance(item.get("signals"), list)
                and isinstance(item.get("outcomes"), dict)
                and _parse_timestamp(item["wallet_collection_at"]) is not None
            ):
                records.append(item)
    return records


def _merge_signal_history(previous, current, evaluated_at):
    """Upsert one immutable signal sample per mint and collection timestamp."""
    merged = {}
    for item in previous if isinstance(previous, list) else []:
        if not isinstance(item, dict):
            continue
        mint = item.get("mint")
        collected_at = item.get("wallet_collection_at")
        if (
            isinstance(mint, str)
            and isinstance(collected_at, str)
            and _parse_timestamp(collected_at) is not None
        ):
            merged[(mint, collected_at)] = item

    for item in current if isinstance(current, list) else []:
        if not isinstance(item, dict):
            continue
        mint = item.get("mint")
        collected_at = item.get("wallet_collection_at")
        if (
            not isinstance(mint, str)
            or not isinstance(collected_at, str)
            or _parse_timestamp(collected_at) is None
        ):
            continue
        key = (mint, collected_at)
        existing = merged.get(key)
        if existing is None:
            record = dict(item)
            record["first_evaluated_at"] = evaluated_at
        else:
            record = dict(existing)
            # Evidence and the signal-time entry are immutable for this sample.
            record["signals"] = existing.get("signals", item.get("signals", []))
            old_anchor = existing.get("market_anchor")
            if isinstance(old_anchor, dict) and old_anchor.get("status") == "AVAILABLE":
                record["market_anchor"] = old_anchor
            else:
                record["market_anchor"] = item.get("market_anchor", old_anchor)
            record.update({
                "symbol": item.get("symbol", record.get("symbol")),
                "wallet_collection_status": item.get(
                    "wallet_collection_status",
                    record.get("wallet_collection_status"),
                ),
                "wallet_coverage": item.get(
                    "wallet_coverage", record.get("wallet_coverage", {})
                ),
                "live_execution": False,
                "orders_submitted": 0,
            })

            # Once a horizon has a simulated result, never downgrade it to
            # missing data merely because a later replay has less coverage.
            outcomes = dict(existing.get("outcomes", {}))
            for horizon, outcome in item.get("outcomes", {}).items():
                previous_outcome = outcomes.get(horizon)
                if (
                    not isinstance(previous_outcome, dict)
                    or previous_outcome.get("status") != "SIMULATED"
                    or (
                        isinstance(outcome, dict)
                        and outcome.get("status") == "SIMULATED"
                    )
                ):
                    outcomes[horizon] = outcome
            record["outcomes"] = outcomes
            record["first_evaluated_at"] = existing.get(
                "first_evaluated_at", evaluated_at
            )

        record["last_evaluated_at"] = evaluated_at
        merged[key] = record

    records = list(merged.values())
    records.sort(key=lambda item: (
        _parse_timestamp(item["wallet_collection_at"]),
        item["mint"],
    ))
    return records[-MAX_SIGNAL_HISTORY_RECORDS:]


def _atomic_write_jsonl(path, records):
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(output.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as stream:
        for item in records:
            stream.write(json.dumps(
                item,
                ensure_ascii=False,
                allow_nan=False,
                separators=(",", ":"),
            ))
            stream.write("\n")
        stream.flush()
    temporary.replace(output)


def generate_wallet_signal_report(
    *,
    wallet_report_path=None,
    history_path=None,
    observations_path=None,
    ohlcv_path=None,
    output_path=None,
    signal_history_path=None,
):
    """Join wallet evidence to subsequent observed prices; never affects trading."""
    wallet_path = Path(wallet_report_path or WALLET_REPORT_FILE)
    history_source = Path(history_path or HISTORY_FILE)
    observations_source = Path(observations_path or OBSERVATIONS_FILE)
    candles_source = Path(ohlcv_path or OHLCV_FILE)
    output = Path(output_path or OUTPUT_FILE)
    signal_history_source = Path(signal_history_path or SIGNAL_HISTORY_FILE)

    if not wallet_path.exists():
        report = {
            "schema_version": 1,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "mode": "WALLET_SIGNAL_OUTCOME_ANALYSIS_ONLY",
            "status": "MISSING_WALLET_REPORT",
            "summary": {"tokens_total": 0},
            "tokens": [],
            "by_signal": {},
            "limitations": [
                "No wallet-intelligence report was available at generation time."
            ],
            "live_execution": False,
            "orders_submitted": 0,
        }
        _atomic_write(output, report)
        return report

    wallet_report = _read_json(wallet_path)
    if (
        not isinstance(wallet_report, dict)
        or wallet_report.get("schema_version") != 1
        or not isinstance(wallet_report.get("tokens"), list)
    ):
        raise ValueError("wallet_intelligence_report.json schema is invalid.")

    history = _read_json(history_source, default={})
    if not isinstance(history, dict):
        raise ValueError("scout_history.json must contain a JSON object.")

    observations = bi_simulator.load_combined_market_observations(
        observations_source,
        candles_source,
    )
    observations_by_mint = defaultdict(list)
    for item in observations:
        if isinstance(item, dict) and isinstance(item.get("mint"), str):
            observations_by_mint[item["mint"]].append(item)

    generated_at = datetime.now(timezone.utc).isoformat()
    results = []
    seen_mints = set()
    for token in wallet_report["tokens"]:
        if not isinstance(token, dict):
            continue
        mint = token.get("mint")
        if not isinstance(mint, str) or not mint.strip() or mint in seen_mints:
            continue
        seen_mints.add(mint)
        collected_at = _parse_timestamp(
            token.get("completed_at")
            or wallet_report.get("completed_at")
            or token.get("observed_at")
            or wallet_report.get("generated_at")
        )
        if collected_at is None:
            results.append({
                "mint": mint,
                "status": "MISSING_WALLET_COLLECTION_TIMESTAMP",
                "signals": [],
                "outcomes": {},
                "live_execution": False,
                "orders_submitted": 0,
            })
            continue

        signals = _wallet_features(token, collected_at)
        history_record = history.get(mint)
        anchor, anchor_status = _market_anchor(
            mint,
            history_record,
            observations_by_mint.get(mint, []),
            collected_at,
        )
        outcomes = {}
        for horizon, minutes in HORIZONS_MINUTES.items():
            outcomes[horizon] = (
                _measure_horizon(anchor, collected_at, minutes)
                if anchor is not None
                else {
                    "status": anchor_status["status"],
                    "target_at": (
                        collected_at + timedelta(minutes=minutes)
                    ).isoformat(),
                }
            )

        results.append({
            "mint": mint,
            "symbol": token.get("symbol"),
            "wallet_collection_at": collected_at.isoformat(),
            "wallet_collection_status": token.get("status", "UNKNOWN"),
            "wallet_coverage": (
                token.get("coverage")
                if isinstance(token.get("coverage"), dict) else {}
            ),
            "market_anchor": (
                {
                    "status": "AVAILABLE",
                    "price_usd": anchor["entry"]["price_usd"],
                    "observed_at": anchor["entry"]["observed_at"],
                    "staleness_seconds": anchor["entry_staleness_seconds"],
                    "maximum_staleness_seconds": ENTRY_MAX_STALENESS_SECONDS,
                }
                if anchor is not None else anchor_status
            ),
            "signals": signals,
            "outcomes": outcomes,
            "live_execution": False,
            "orders_submitted": 0,
        })

    current_results = results
    history_records = _merge_signal_history(
        _read_signal_history(signal_history_source),
        current_results,
        generated_at,
    )
    _atomic_write_jsonl(signal_history_source, history_records)
    unkeyed_results = [
        item for item in current_results
        if not isinstance(item.get("wallet_collection_at"), str)
        or _parse_timestamp(item.get("wallet_collection_at")) is None
    ]
    results = [*history_records, *unkeyed_results]

    baseline_rows = [
        row for row in results
        if any(
            outcome.get("status") == "SIMULATED"
            for outcome in row.get("outcomes", {}).values()
        )
    ]
    no_signal_rows = [row for row in results if not row.get("signals")]
    report = {
        "schema_version": 1,
        "generated_at": generated_at,
        "mode": "WALLET_SIGNAL_OUTCOME_ANALYSIS_ONLY",
        "status": "COMPLETED" if results else "NO_TOKEN_RECORDS",
        "live_execution": False,
        "orders_submitted": 0,
        "assumptions": {
            "signal_availability_timestamp": (
                "wallet_intelligence token completed_at, falling back to "
                "observed_at/generated_at; never historical transaction time"
            ),
            "entry_price": (
                "last non-empty market observation at or before wallet "
                "collection time, same SCOUT pool only"
            ),
            "entry_max_staleness_seconds": ENTRY_MAX_STALENESS_SECONDS,
            "horizons_minutes": dict(HORIZONS_MINUTES),
            "maximum_horizon_delay_seconds": HORIZON_MAX_DELAY_SECONDS,
            "net_outcome_engine": "agents.bi_simulator.simulate_buy_and_hold",
            "commission_rate_per_side": float(
                settings.PAPER_COMMISSION_RATE
            ),
            "slippage_bps_per_side": float(settings.PAPER_SLIPPAGE_BPS),
            "isolated_initial_capital_usd": float(settings.PAPER_INITIAL_CAPITAL),
            "false_positive_definition": (
                "Bullish-candidate signal followed by net return <= 0 after "
                "both-side commission and slippage."
            ),
        },
        "summary": {
            "tokens_total": len(results),
            "unique_mints": len({row["mint"] for row in results}),
            "latest_wallet_report_tokens": len(current_results),
            "tokens_with_signals": sum(bool(row["signals"]) for row in results),
            "tokens_without_signals": len(no_signal_rows),
            "tokens_with_market_anchor": sum(
                row.get("market_anchor", {}).get("status") == "AVAILABLE"
                for row in results
            ),
            "tokens_with_any_evaluated_horizon": len(baseline_rows),
            "baseline_all_tokens": _aggregate_outcomes(results),
            "no_signal_baseline": _aggregate_outcomes(no_signal_rows),
        },
        "by_signal": _signal_aggregates(results),
        "limitations": [
            "Signal evaluations are persisted as one record per mint and wallet collection timestamp; repeated observations for one mint are correlated samples, not independent tokens.",
            "Signal history is capped at 10,000 records; oldest records are dropped when the cap is reached.",
            "Signal availability is the wallet collection timestamp. Earlier on-chain block times are evidence attributes, not information-availability timestamps.",
            "Positive token-balance deltas can be transfers, not DEX buys.",
            "Parsed DEX swaps are a bounded provider sample and do not represent complete market-wide order flow.",
            "Pump.fun creator history is not evidence of creator profitability or token quality.",
            "Shared funding does not prove common ownership, coordination, or malicious intent.",
            "Market outcomes use the same SCOUT pool and observed prices only; stale entry prices and missing horizons are not imputed.",
            "Horizon prices are the first observed price at or after the target, within the declared delay tolerance; this is not an exact-time fill.",
            "Net returns include configured fixed commission and slippage but do not model market impact, pool depth, latency, or intrabar execution.",
            "Association and false-positive rates do not establish causality or prove that a signal should change FILTER, RISK, ranking, or execution.",
            "This module is read-only and never creates orders or changes trading approvals.",
        ],
        "tokens": results,
    }
    _atomic_write(output, report)
    return report
