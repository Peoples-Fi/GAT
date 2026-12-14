"""Read-only evaluation of wallet signals against subsequent BI market data.

Signal availability is anchored to the wallet report collection timestamp,
not historical on-chain event timestamps. This avoids look-ahead bias.
"""
import json
import math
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


MIN_INDEPENDENT_MINTS_EXPLORATORY = 30
MIN_INDEPENDENT_MINTS_MANUAL_REVIEW = 100
WILSON_Z_95 = 1.959963984540054


def _first_sample_per_mint(rows):
    """Select the earliest available wallet collection for each mint."""
    first_by_mint = {}
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        mint = row.get("mint")
        observed_at = _parse_timestamp(row.get("wallet_collection_at"))
        if not isinstance(mint, str) or not mint.strip() or observed_at is None:
            continue
        previous = first_by_mint.get(mint)
        if previous is None or observed_at < previous[0]:
            first_by_mint[mint] = (observed_at, row)
    return [
        item[1]
        for item in sorted(
            first_by_mint.values(),
            key=lambda item: (item[0], item[1]["mint"]),
        )
    ]


def _horizon_returns(rows, horizon):
    returns = []
    mints = set()
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        outcomes = row.get("outcomes")
        outcome = outcomes.get(horizon) if isinstance(outcomes, dict) else None
        if not isinstance(outcome, dict) or outcome.get("status") != "SIMULATED":
            continue
        value = _finite_number(outcome.get("net_return_pct"))
        if value is None:
            continue
        returns.append(value)
        if isinstance(row.get("mint"), str):
            mints.add(row["mint"])
    return returns, mints


def _wilson_interval_pct(successes, total):
    """Return a two-sided 95% Wilson score interval in percentage points."""
    if (
        isinstance(successes, bool)
        or not isinstance(successes, int)
        or isinstance(total, bool)
        or not isinstance(total, int)
        or total < 1
        or successes < 0
        or successes > total
    ):
        return None
    proportion = successes / total
    z_squared = WILSON_Z_95 ** 2
    denominator = 1.0 + z_squared / total
    centre = (
        proportion + z_squared / (2.0 * total)
    ) / denominator
    margin = (
        WILSON_Z_95
        * math.sqrt(
            proportion * (1.0 - proportion) / total
            + z_squared / (4.0 * total * total)
        )
        / denominator
    )
    return [
        round(max(0.0, centre - margin) * 100.0, 4),
        round(min(1.0, centre + margin) * 100.0, 4),
    ]


def _sample_status(sample_count):
    if sample_count < MIN_INDEPENDENT_MINTS_EXPLORATORY:
        return "INSUFFICIENT_INDEPENDENT_MINTS"
    if sample_count < MIN_INDEPENDENT_MINTS_MANUAL_REVIEW:
        return "EXPLORATORY_ONLY"
    return "MINIMUM_COUNT_FOR_MANUAL_REVIEW_REACHED"


def _performance_summary(rows, horizon, *, direction=None, independent=True):
    returns, mints = _horizon_returns(rows, horizon)
    evaluated = len(returns)
    favorable = sum(value > 0 for value in returns)
    unfavorable = evaluated - favorable
    false_positives = (
        unfavorable if direction == "BULLISH_CANDIDATE" else None
    )
    summary = {
        "evaluated": evaluated,
        "unique_mints_evaluated": len(mints),
        "favorable_after_costs": favorable,
        "unfavorable_or_flat_after_costs": unfavorable,
        "favorable_rate_pct": (
            favorable / evaluated * 100.0 if evaluated else None
        ),
        "mean_net_return_pct": (
            sum(returns) / evaluated if evaluated else None
        ),
        "median_net_return_pct": (
            statistics.median(returns) if evaluated else None
        ),
        "false_positives": false_positives,
        "false_positive_rate_pct": (
            false_positives / evaluated * 100.0
            if evaluated and false_positives is not None
            else None
        ),
    }
    if independent:
        summary.update({
            "sample_unit": "UNIQUE_MINT_FIRST_WALLET_COLLECTION",
            "sample_status": _sample_status(len(mints)),
            "minimum_mints_for_exploratory": (
                MIN_INDEPENDENT_MINTS_EXPLORATORY
            ),
            "minimum_mints_for_manual_review": (
                MIN_INDEPENDENT_MINTS_MANUAL_REVIEW
            ),
            "favorable_rate_wilson_95_ci_pct": (
                _wilson_interval_pct(favorable, evaluated)
                if evaluated else None
            ),
            "false_positive_wilson_95_ci_pct": (
                _wilson_interval_pct(false_positives, evaluated)
                if evaluated and false_positives is not None
                else None
            ),
        })
    else:
        summary["sample_unit"] = "REPEATED_COLLECTION_SAMPLES_CORRELATED"
        summary["sample_status"] = "DESCRIPTIVE_ONLY_NOT_INDEPENDENT"
    return summary


def _aggregate_outcomes(rows, *, independent=True):
    result = {}
    for horizon in HORIZONS_MINUTES:
        result[horizon] = _performance_summary(
            rows,
            horizon,
            independent=independent,
        )
    return result


def _signal_aggregates(rows, independent_rows=None, no_signal_rows=None):
    """Separate repeated descriptive samples from the first-mint cohort."""
    independent_rows = (
        independent_rows if isinstance(independent_rows, list) else []
    )
    no_signal_rows = (
        no_signal_rows if isinstance(no_signal_rows, list) else []
    )
    by_signal = {}
    signal_types = sorted({
        feature["type"]
        for row in rows
        for feature in row.get("signals", [])
        if isinstance(feature, dict) and isinstance(feature.get("type"), str)
    })
    for signal_type in signal_types:
        matching = [
            (row, feature)
            for row in rows
            for feature in row.get("signals", [])
            if isinstance(feature, dict) and feature.get("type") == signal_type
        ]
        independent_matching = [
            row for row in independent_rows
            if any(
                isinstance(feature, dict)
                and feature.get("type") == signal_type
                for feature in row.get("signals", [])
            )
        ]
        direction = SIGNAL_DIRECTIONS.get(signal_type, "NON_DIRECTIONAL")
        horizons = {}
        repeated_sample_horizons = {}
        for horizon in HORIZONS_MINUTES:
            signal_summary = _performance_summary(
                independent_matching,
                horizon,
                direction=direction,
                independent=True,
            )
            baseline_summary = _performance_summary(
                no_signal_rows,
                horizon,
                independent=True,
            )
            signal_rate = signal_summary["favorable_rate_pct"]
            baseline_rate = baseline_summary["favorable_rate_pct"]
            signal_mean = signal_summary["mean_net_return_pct"]
            baseline_mean = baseline_summary["mean_net_return_pct"]
            signal_summary["comparison_vs_no_signal_first_sample"] = {
                "baseline_evaluated": baseline_summary["evaluated"],
                "favorable_rate_delta_percentage_points": (
                    signal_rate - baseline_rate
                    if signal_rate is not None and baseline_rate is not None
                    else None
                ),
                "mean_net_return_delta_pct": (
                    signal_mean - baseline_mean
                    if signal_mean is not None and baseline_mean is not None
                    else None
                ),
            }
            horizons[horizon] = signal_summary
            repeated_sample_horizons[horizon] = _performance_summary(
                [row for row, _ in matching],
                horizon,
                direction=direction,
                independent=False,
            )
        by_signal[signal_type] = {
            "direction": direction,
            "evaluation_samples_with_signal": len(matching),
            "unique_mints_with_signal": len({
                row["mint"] for row, _ in matching
                if isinstance(row.get("mint"), str)
            }),
            "independent_first_sample_mints_with_signal": len({
                row["mint"] for row in independent_matching
            }),
            "horizons": horizons,
            "descriptive_repeated_sample_horizons": repeated_sample_horizons,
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

    first_sample_rows = _first_sample_per_mint(results)
    no_signal_rows = [
        row for row in first_sample_rows if not row.get("signals")
    ]
    baseline_rows = [
        row for row in first_sample_rows
        if any(
            isinstance(outcome, dict)
            and outcome.get("status") == "SIMULATED"
            for outcome in row.get("outcomes", {}).values()
        )
    ]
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
            "independent_sample_unit": (
                "earliest wallet collection per unique mint; repeated "
                "collections are reported separately as correlated samples"
            ),
            "favorable_rate_confidence_interval": "95% Wilson score interval",
            "minimum_independent_mints_for_exploratory": (
                MIN_INDEPENDENT_MINTS_EXPLORATORY
            ),
            "minimum_independent_mints_for_manual_review": (
                MIN_INDEPENDENT_MINTS_MANUAL_REVIEW
            ),
            "sample_thresholds_are_advisory": True,
        },
        "summary": {
            "tokens_total": len(results),
            "tokens_with_market_anchor": sum(
                row.get("market_anchor", {}).get("status") == "AVAILABLE"
                for row in first_sample_rows
            ),
            "tokens_with_signals": sum(
                bool(row.get("signals")) for row in first_sample_rows
            ),
            "tokens_without_signals": len(no_signal_rows),
            "tokens_with_any_evaluated_horizon": len(baseline_rows),
            "evaluation_samples_total": len(results),
            "independent_first_sample_mints": len(first_sample_rows),
            "unique_mints": len({row["mint"] for row in results}),
            "unique_mints_across_all_samples": len({
                row["mint"] for row in results
            }),
            "latest_wallet_report_tokens": len(current_results),
            "first_sample_mints_with_signals": sum(
                bool(row.get("signals")) for row in first_sample_rows
            ),
            "first_sample_mints_without_signals": len(no_signal_rows),
            "first_sample_mints_with_market_anchor": sum(
                row.get("market_anchor", {}).get("status") == "AVAILABLE"
                for row in first_sample_rows
            ),
            "first_sample_mints_with_any_evaluated_horizon": len(baseline_rows),
            "baseline_all_tokens": _aggregate_outcomes(first_sample_rows),
            "no_signal_baseline": _aggregate_outcomes(no_signal_rows),
            "descriptive_repeated_sample_outcomes": _aggregate_outcomes(
                results,
                independent=False,
            ),
        },
        "by_signal": _signal_aggregates(
            results,
            first_sample_rows,
            no_signal_rows,
        ),
        "limitations": [
            "Signal evaluations are persisted as one record per mint and wallet collection timestamp. Statistical cohort metrics use only the earliest sample per mint; later samples are descriptive and correlated.",
            "A 30-mint exploratory threshold and 100-mint manual-review threshold are internal triage heuristics, not proof of predictive validity or authorization to trade.",
            "Wilson intervals quantify uncertainty in observed favorable rates; they do not correct selection bias, overlapping market regimes, or signal confounding.",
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
