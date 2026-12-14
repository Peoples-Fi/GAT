"""Historical, simulation-only BI engine for GAT.

No network calls, live orders, or modifications to the PAPER account files.
Uses isolated per-token simulations and the existing PAPER accounting engine.
"""

import json
import math
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from config import settings
from agents import paper_trader


DATA_DIR = Path(settings.DATA_DIR)
SCOUT_HISTORY_FILE = DATA_DIR / "scout_history.json"
MARKET_OBSERVATIONS_FILE = DATA_DIR / "market_observations.jsonl"
OHLCV_FILE = Path(settings.BI_MARKET_DATA_FILE)
BI_REPORT_FILE = DATA_DIR / "bi_simulation_report.json"


def _parse_timestamp(value):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None

    if parsed.tzinfo is None:
        return None

    return parsed.astimezone(timezone.utc)


def _finite_number(value):
    if isinstance(value, bool):
        return None
    if not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value):
        return None
    return float(value)


def load_market_observations(path=None):
    """Load valid JSONL market snapshots without modifying the source."""
    source = Path(path or MARKET_OBSERVATIONS_FILE)
    if not source.exists():
        return []

    observations = []

    with source.open("r", encoding="utf-8") as file:
        for line_number, line in enumerate(file, start=1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue

            if not isinstance(item, dict):
                continue

            mint = item.get("mint")
            price = _finite_number(item.get("price_usd"))
            observed_at = _parse_timestamp(
                item.get("observed_at", item.get("price_observed_at"))
            )

            if (
                not isinstance(mint, str)
                or not mint.strip()
                or price is None
                or price <= 0
                or observed_at is None
            ):
                continue

            normalized = dict(item)
            normalized["mint"] = mint.strip()
            normalized["price_usd"] = price
            normalized["observed_at"] = observed_at.isoformat()
            normalized["_observed_datetime"] = observed_at
            normalized["_source_line"] = line_number
            observations.append(normalized)

    return observations


def _timeframe_seconds(timeframe, aggregate):
    """Return the duration represented by one OHLCV candle."""
    units = {
        "minute": 60,
        "hour": 3600,
        "day": 86400,
    }
    if timeframe not in units:
        return None
    if (
        not isinstance(aggregate, int)
        or isinstance(aggregate, bool)
        or aggregate < 1
    ):
        return None
    return units[timeframe] * aggregate


def load_ohlcv_observations(path=None):
    """Load completed OHLCV candles as observations at candle close.

    Provider retrieval time is retained for provenance. The simulated
    market timestamp is the candle close, not its opening or retrieval time.
    """
    source = Path(path or OHLCV_FILE)
    if not source.exists():
        return []

    selected_by_key = {}

    with source.open("r", encoding="utf-8") as file:
        for line_number, line in enumerate(file, start=1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue

            if not isinstance(item, dict):
                continue

            mint = item.get("mint")
            pool_address = item.get("pool_address")
            timeframe = item.get("timeframe")
            aggregate = item.get("aggregate")
            duration = _timeframe_seconds(timeframe, aggregate)
            timestamp_number = _finite_number(item.get("timestamp"))

            if (
                not isinstance(mint, str)
                or not mint.strip()
                or not isinstance(pool_address, str)
                or not pool_address.strip()
                or duration is None
                or timestamp_number is None
                or timestamp_number <= 0
                or not timestamp_number.is_integer()
            ):
                continue

            try:
                timestamp = int(timestamp_number)
                candle_open_at = datetime.fromtimestamp(
                    timestamp, tz=timezone.utc
                )
                candle_close_at = candle_open_at + timedelta(
                    seconds=duration
                )
            except (OverflowError, OSError, ValueError):
                continue

            source_observed_at = _parse_timestamp(
                item.get("source_observed_at")
            )
            if source_observed_at is None:
                continue

            # A candle is usable only after its close was observable.
            if source_observed_at < candle_close_at:
                continue

            supplied_open_at = item.get("candle_open_at")
            if supplied_open_at is not None:
                parsed_open_at = _parse_timestamp(supplied_open_at)
                if parsed_open_at != candle_open_at:
                    continue

            open_price = _finite_number(item.get("open"))
            high_price = _finite_number(item.get("high"))
            low_price = _finite_number(item.get("low"))
            close_price = _finite_number(item.get("close"))
            volume_usd = _finite_number(item.get("volume_usd"))

            prices = (
                open_price,
                high_price,
                low_price,
                close_price,
            )
            if (
                any(value is None or value <= 0 for value in prices)
                or volume_usd is None
                or volume_usd < 0
                or high_price < max(
                    open_price, close_price, low_price
                )
                or low_price > min(
                    open_price, close_price, high_price
                )
            ):
                continue

            dedupe_key = (
                mint.strip(),
                pool_address.strip(),
                timeframe,
                aggregate,
                timestamp,
            )

            candidate = {
                **item,
                "mint": mint.strip(),
                "pool_address": pool_address.strip(),
                "price_usd": close_price,
                "observed_at": candle_close_at.isoformat(),
                "candle_open_at": candle_open_at.isoformat(),
                "candle_close_at": candle_close_at.isoformat(),
                "source_observed_at": source_observed_at.isoformat(),
                "observation_type": (
                    "OHLCV_CLOSE"
                    if volume_usd > 0
                    else "OHLCV_EMPTY_INTERVAL"
                ),
                "has_market_activity": volume_usd > 0,
                "is_empty_interval": volume_usd == 0,
                "timeframe_seconds": duration,
                "_observed_datetime": candle_close_at,
                "_source_line": line_number,
            }

            existing = selected_by_key.get(dedupe_key)
            candidate_rank = (source_observed_at, line_number)

            if existing is None or candidate_rank > existing[:2]:
                selected_by_key[dedupe_key] = (
                    source_observed_at,
                    line_number,
                    candidate,
                )

    observations = [
        entry[2] for entry in selected_by_key.values()
    ]

    return sorted(
        observations,
        key=lambda item: (
            item["_observed_datetime"],
            item["mint"],
            item["pool_address"],
        ),
    )


def load_combined_market_observations(
    observations_path=None,
    ohlcv_path=None,
):
    """Load snapshots and completed OHLCV closes for shared BI replay."""
    candles = load_ohlcv_observations(ohlcv_path)
    snapshots = load_market_observations(
        observations_path or MARKET_OBSERVATIONS_FILE
    )
    return candles + snapshots


def _is_empty_ohlcv_interval(item):
    """Identifica intervalos OHLCV sin actividad negociada."""
    if not isinstance(item, dict):
        return False

    observation_type = item.get("observation_type")

    if observation_type not in (
        "OHLCV_CLOSE",
        "OHLCV_EMPTY_INTERVAL",
    ):
        return False

    if observation_type == "OHLCV_EMPTY_INTERVAL":
        return True

    if item.get("is_empty_interval") is True:
        return True

    if item.get("has_market_activity") is False:
        return True

    volume_usd = _finite_number(item.get("volume_usd"))
    return volume_usd == 0 if volume_usd is not None else False


def _build_price_path(mint, history_record, observations):
    """Build an ordered path anchored to SCOUT's immutable first price."""
    if not isinstance(history_record, dict):
        return None, "MISSING_HISTORY_RECORD"

    entry_price = _finite_number(
        history_record.get("first_market_price_usd")
    )
    entry_at = _parse_timestamp(
        history_record.get("first_market_observation_at")
    )

    if entry_price is None or entry_price <= 0 or entry_at is None:
        return None, "MISSING_FIRST_MARKET_PRICE"

    expected_pool = history_record.get("first_market_pair_address")
    if not isinstance(expected_pool, str) or not expected_pool.strip():
        return None, "MISSING_FIRST_MARKET_POOL"

    expected_pool = expected_pool.strip()

    # The history record is authoritative for the first observed price.
    by_timestamp = {
        entry_at: {
            "mint": mint,
            "price_usd": entry_price,
            "observed_at": entry_at.isoformat(),
            "source": history_record.get(
                "first_market_source", "scout_history"
            ),
            "pair_address": history_record.get(
                "first_market_pair_address"
            ),
            "liquidity_usd": _finite_number(
                history_record.get("first_market_liquidity_usd")
            ),
            "_source_priority": 3,
        }
    }

    for item in observations:
        if not isinstance(item, dict) or item.get("mint") != mint:
            continue

        is_ohlcv = item.get("observation_type") in (
            "OHLCV_CLOSE",
            "OHLCV_EMPTY_INTERVAL",
        )

        # La continuidad temporal nunca es una cotización ejecutable.
        if is_ohlcv and _is_empty_ohlcv_interval(item):
            continue

        observation_pool = (
            item.get("pool_address")
            if is_ohlcv
            else item.get("pair_address")
        )

        if (
            not isinstance(observation_pool, str)
            or observation_pool.strip() != expected_pool
        ):
            continue

        price = _finite_number(item.get("price_usd"))
        observed_at = _parse_timestamp(
            item.get("observed_at", item.get("price_observed_at"))
        )

        if (
            price is None
            or price <= 0
            or observed_at is None
        ):
            continue

        if observed_at == entry_at:
            if (
                observation_pool == expected_pool
                and _finite_number(item.get("liquidity_usd")) is not None
                and _finite_number(item.get("liquidity_usd")) > 0
            ):
                by_timestamp[entry_at]["liquidity_usd"] = float(
                    item["liquidity_usd"]
                )
            continue
        if observed_at < entry_at:
            continue

        # Snapshots take precedence over candle closes at identical times.
        priority = 1 if is_ohlcv else 2
        existing = by_timestamp.get(observed_at)
        if (
            existing is not None
            and existing.get("_source_priority", 2) > priority
        ):
            continue

        by_timestamp[observed_at] = {
            **item,
            "mint": mint,
            "price_usd": price,
            "observed_at": observed_at.isoformat(),
            "_source_priority": priority,
        }

    path = [
        {
            **item,
            "_observed_datetime": timestamp,
        }
        for timestamp, item in sorted(by_timestamp.items())
    ]

    return path, None


def _measure_temporal_coverage(path, reference_interval_seconds=300):
    """Measure observed time coverage against a reference sampling interval."""
    if (
        isinstance(reference_interval_seconds, bool)
        or not isinstance(reference_interval_seconds, (int, float))
        or not math.isfinite(reference_interval_seconds)
        or reference_interval_seconds <= 0
    ):
        raise ValueError("reference_interval_seconds debe ser positivo y finito.")

    timestamps = []

    for item in path if isinstance(path, (list, tuple)) else []:
        if not isinstance(item, dict):
            continue

        observed_at = item.get("_observed_datetime")
        if not isinstance(observed_at, datetime):
            observed_at = _parse_timestamp(
                item.get("observed_at", item.get("price_observed_at"))
            )
        elif observed_at.tzinfo is None:
            observed_at = None
        else:
            observed_at = observed_at.astimezone(timezone.utc)

        if observed_at is not None:
            timestamps.append(observed_at)

    timestamps = sorted(set(timestamps))
    gaps = [
        (later - earlier).total_seconds()
        for earlier, later in zip(timestamps, timestamps[1:])
    ]
    gaps = [gap for gap in gaps if gap > 0]

    reference = float(reference_interval_seconds)
    elapsed_seconds = sum(gaps)
    covered_seconds = sum(min(gap, reference) for gap in gaps)
    gaps_over_reference = sum(gap > reference for gap in gaps)

    return {
        "reference_interval_seconds": reference,
        "observation_count": len(timestamps),
        "interval_count": len(gaps),
        "observed_span_seconds": elapsed_seconds,
        "max_gap_seconds": max(gaps) if gaps else 0.0,
        "gaps_over_reference_interval": gaps_over_reference,
        "covered_seconds_at_reference_resolution": covered_seconds,
        "interval_coverage_ratio": (
            covered_seconds / elapsed_seconds
            if elapsed_seconds > 0
            else None
        ),
        "interval_coverage_complete": (
            bool(gaps) and gaps_over_reference == 0
        ),
    }


def _path_through_horizon(path, horizon_hours):
    """Return the path through the first observation reaching its horizon."""
    if (
        isinstance(horizon_hours, bool)
        or not isinstance(horizon_hours, (int, float))
        or not math.isfinite(horizon_hours)
        or horizon_hours <= 0
    ):
        raise ValueError("horizon_hours debe ser positivo y finito.")

    if not isinstance(path, list) or not path:
        return [], False, None

    start_at = path[0].get("_observed_datetime")
    if not isinstance(start_at, datetime) or start_at.tzinfo is None:
        start_at = _parse_timestamp(path[0].get("observed_at"))

    if start_at is None:
        return list(path), False, None

    start_at = start_at.astimezone(timezone.utc)
    target_at = start_at + timedelta(hours=float(horizon_hours))

    for index, item in enumerate(path):
        if index == 0 or not isinstance(item, dict):
            continue

        observed_at = item.get("_observed_datetime")
        if not isinstance(observed_at, datetime):
            observed_at = _parse_timestamp(item.get("observed_at"))

        if observed_at is not None and observed_at >= target_at:
            return path[:index + 1], True, target_at

    return list(path), False, target_at


def simulate_buy_and_hold(
    entry_price,
    exit_price,
    initial_capital=None,
):
    """Full-capital isolated buy-and-hold, including both-side costs."""
    capital = (
        float(initial_capital)
        if initial_capital is not None
        else float(paper_trader.INITIAL_CAPITAL)
    )

    if not math.isfinite(capital) or capital <= 0:
        raise ValueError("initial_capital debe ser positivo y finito.")

    entry = _finite_number(entry_price)
    exit_ = _finite_number(exit_price)

    if entry is None or entry <= 0 or exit_ is None or exit_ <= 0:
        raise ValueError("Los precios de entrada y salida deben ser válidos.")

    fee = paper_trader.COMMISSION_RATE
    slippage = paper_trader.SLIPPAGE_BPS / 10000.0

    # The entire capital includes the entry commission.
    notional = capital / (1.0 + fee)
    entry_fill = entry * (1.0 + slippage)
    quantity = notional / entry_fill
    entry_fee = notional * fee
    cost_basis = notional + entry_fee

    exit_fill = exit_ * (1.0 - slippage)
    gross_proceeds = quantity * exit_fill
    exit_fee = gross_proceeds * fee
    net_proceeds = gross_proceeds - exit_fee
    pnl = net_proceeds - cost_basis

    return {
        "status": "SIMULATED",
        "initial_capital_usd": capital,
        "notional_usd": notional,
        "quantity": quantity,
        "entry_reference_price_usd": entry,
        "entry_fill_price_usd": entry_fill,
        "entry_fee_usd": entry_fee,
        "exit_reference_price_usd": exit_,
        "exit_fill_price_usd": exit_fill,
        "exit_fee_usd": exit_fee,
        "total_fees_usd": entry_fee + exit_fee,
        "gross_proceeds_usd": gross_proceeds,
        "net_proceeds_usd": net_proceeds,
        "realized_pnl_usd": pnl,
        "return_pct": pnl / capital * 100.0,
        "position_sizing": "FULL_CAPITAL_ISOLATED_PER_TOKEN",
        "live_execution": False,
        "orders_submitted": 0,
    }


def _paper_quote(item):
    return {
        "price_usd": item["price_usd"],
        "price_observed_at": item["observed_at"],
        "liquidity_usd": _finite_number(item.get("liquidity_usd")),
    }


def _simulate_paper_path(
    mint, symbol, strategy, market_path, candidate_override=None
):
    """Replay one isolated token through the existing PAPER engine."""
    entry = market_path[0]
    entry_at = entry["_observed_datetime"]

    state = paper_trader.create_initial_state(now=entry_at)

    if candidate_override is not None:
        if not isinstance(candidate_override, dict):
            raise ValueError("candidate_override debe ser un objeto.")
        candidate = dict(candidate_override)
    else:
        candidate = {
            "mint": mint,
            "symbol": symbol,
            "strategy": strategy or "BI_COUNTERFACTUAL",
            "execution_status": "SIMULATION_APPROVED",
            "simulation_approved": True,
            "live_execution": False,
            "order_submitted": False,
            "market_data": {
                "price_usd": entry["price_usd"],
                "price_observed_at": entry["observed_at"],
                "market_cap": entry.get("market_cap_usd"),
                "liquidity": entry.get("liquidity_usd"),
            },
        }

    state, summary = paper_trader.process_cycle(
        [candidate],
        state=state,
        quotes={mint: _paper_quote(entry)},
        now=entry_at,
        require_grok=False,
    )

    if not summary.get("entries_opened"):
        blocked = next(
            (
                decision.get("reason")
                for decision in summary.get("decisions", [])
                if decision.get("mint") == mint
            ),
            "PAPER_ENTRY_NOT_OPENED",
        )
        return {
            "status": "BLOCKED",
            "reason": blocked,
            "live_execution": False,
            "orders_submitted": 0,
        }

    closed_trade = None

    for item in market_path[1:]:
        observed_at = item["_observed_datetime"]

        state, summary = paper_trader.process_cycle(
            [],
            state=state,
            quotes={mint: _paper_quote(item)},
            now=observed_at,
        )

        if state["trade_history"]:
            closed_trade = state["trade_history"][-1]
            break

    # If SL, TP, or max hold did not close the position during the
    # observed period, liquidate it at the final observed snapshot.
    if closed_trade is None and mint in state["positions"]:
        last = market_path[-1]
        paper_trader._close_position(
            state,
            mint,
            last["price_usd"],
            "CYCLE_END",
            last["_observed_datetime"],
        )
        closed_trade = state["trade_history"][-1]

    if closed_trade is None:
        return {
            "status": "NO_CLOSED_TRADE",
            "live_execution": False,
            "orders_submitted": 0,
        }

    account = paper_trader._account_metrics(state)
    initial_capital = float(paper_trader.INITIAL_CAPITAL)
    pnl = float(closed_trade["realized_pnl_usd"])

    return {
        "status": "SIMULATED",
        "initial_capital_usd": initial_capital,
        "notional_usd": float(closed_trade["notional_usd"]),
        "quantity": float(closed_trade["quantity"]),
        "entry_reference_price_usd": float(
            closed_trade["entry_reference_price"]
        ),
        "entry_fill_price_usd": float(closed_trade["entry_fill_price"]),
        "exit_reference_price_usd": float(
            closed_trade["exit_reference_price"]
        ),
        "exit_fill_price_usd": float(closed_trade["exit_fill_price"]),
        "entry_fee_usd": float(closed_trade["entry_fee_usd"]),
        "exit_fee_usd": float(closed_trade["exit_fee_usd"]),
        "total_fees_usd": float(closed_trade["total_fees_usd"]),
        "realized_pnl_usd": pnl,
        "trade_return_pct": float(closed_trade["return_pct"]),
        "account_return_pct": pnl / initial_capital * 100.0,
        "exit_reason": closed_trade["exit_reason"],
        "opened_at": closed_trade["opened_at"],
        "closed_at": closed_trade["closed_at"],
        "final_cash_usd": float(account["cash_balance"]),
        "final_equity_usd": float(account["equity"]),
        "live_execution": False,
        "orders_submitted": 0,
        "engine": "agents.paper_trader.process_cycle",
    }


def simulate_token(mint, history_record, observations):
    """Return buy-and-hold and PAPER outcomes for one discovered token."""
    if not isinstance(mint, str) or not mint.strip():
        raise ValueError("mint inválido.")

    if not isinstance(observations, list):
        raise ValueError("observations debe ser una lista.")

    path, error = _build_price_path(
        mint.strip(),
        history_record,
        observations,
    )

    if error:
        return {
            "mint": mint,
            "status": error,
            "buy_and_hold": {"status": error},
            "paper_rules": {"status": error},
            "live_execution": False,
        }

    if len(path) < 2:
        return {
            "mint": mint,
            "status": "INSUFFICIENT_FOLLOWUP_DATA",
            "entry": {
                "price_usd": path[0]["price_usd"],
                "observed_at": path[0]["observed_at"],
            },
            "buy_and_hold": {
                "status": "INSUFFICIENT_FOLLOWUP_DATA"
            },
            "paper_rules": {
                "status": "INSUFFICIENT_FOLLOWUP_DATA"
            },
            "observation_count": len(path),
            "live_execution": False,
        }

    entry = path[0]
    final = path[-1]

    entry_at = entry["_observed_datetime"]
    expected_pool = history_record["first_market_pair_address"].strip()

    coverage_path = list(path)
    empty_interval_keys = set()

    for item in observations:
        if not isinstance(item, dict):
            continue
        if item.get("mint") != mint:
            continue
        if not _is_empty_ohlcv_interval(item):
            continue

        observation_pool = item.get("pool_address")
        if (
            not isinstance(observation_pool, str)
            or observation_pool.strip() != expected_pool
        ):
            continue

        observed_at = _parse_timestamp(
            item.get("observed_at", item.get("price_observed_at"))
        )
        if observed_at is None or observed_at <= entry_at:
            continue

        raw_timestamp = item.get("timestamp")
        if (
            isinstance(raw_timestamp, bool)
            or not isinstance(raw_timestamp, int)
        ):
            interval_identity = observed_at.isoformat()
        else:
            interval_identity = raw_timestamp

        empty_interval_keys.add((
            observation_pool.strip(),
            item.get("timeframe"),
            item.get("aggregate"),
            interval_identity,
        ))

        coverage_path.append({
            **item,
            "_observed_datetime": observed_at,
        })

    coverage_path.sort(
        key=lambda item: item["_observed_datetime"]
    )

    cycle_end_at = coverage_path[-1]["_observed_datetime"]

    price_staleness_seconds = max(
        0.0,
        (cycle_end_at - final["_observed_datetime"]).total_seconds(),
    )

    price_matches_cycle_end = (
        final["_observed_datetime"] == cycle_end_at
    )

    buy_hold = simulate_buy_and_hold(
        entry["price_usd"],
        final["price_usd"],
    )

    buy_hold.update({
        "exit_reference_at": final["observed_at"],
        "exit_reference_basis": (
            "LAST_NON_EMPTY_MARKET_OBSERVATION"
        ),
        "exit_reference_matches_cycle_end": price_matches_cycle_end,
        "exit_price_staleness_seconds_at_cycle_end": (
            price_staleness_seconds
        ),
    })

    paper = _simulate_paper_path(
        mint.strip(),
        history_record.get("symbol") if isinstance(history_record, dict) else None,
        history_record.get("strategy") if isinstance(history_record, dict) else None,
        path,
    )

    if isinstance(paper, dict):
        paper.update({
            "simulation_end_at": final["observed_at"],
            "simulation_end_matches_cycle_end": (
                price_matches_cycle_end
            ),
            "simulation_end_price_staleness_seconds": (
                price_staleness_seconds
            ),
        })

    elapsed_hours = (
        final["_observed_datetime"] - entry["_observed_datetime"]
    ).total_seconds() / 3600.0

    return {
        "schema_version": 1,
        "mint": mint.strip(),
        "symbol": (
            history_record.get("symbol")
            if isinstance(history_record, dict)
            else None
        ),
        "status": "SIMULATED",
        "first_seen_at": history_record.get("first_seen_at"),
        "bi_tracking_origin": history_record.get("bi_tracking_origin"),
        "first_market_price_context": history_record.get(
            "first_market_price_context"
        ),
        "entry": {
            "price_usd": entry["price_usd"],
            "observed_at": entry["observed_at"],
            "pair_address": entry.get("pair_address"),
            "source": entry.get("source"),
        },
        "period_end": {
            "price_usd": final["price_usd"],
            "observed_at": final["observed_at"],
            "price_basis": "LAST_NON_EMPTY_MARKET_OBSERVATION",
            "matches_cycle_end": price_matches_cycle_end,
            "staleness_seconds_at_cycle_end": (
                price_staleness_seconds
            ),
        },
        "observation_count": len(path),
        "holding_period_hours": elapsed_hours,
        "coverage_period_hours": (
            (cycle_end_at - entry_at).total_seconds() / 3600.0
        ),
        "buy_and_hold": buy_hold,
        "paper_rules": paper,
        "data_quality": {
            "resolution": (
                "MIXED_OHLCV_CLOSES_AND_PRICE_SNAPSHOTS"
                if any(
                    item.get("observation_type") == "OHLCV_CLOSE"
                    for item in path
                )
                and any(
                    item.get("observation_type") != "OHLCV_CLOSE"
                    for item in path[1:]
                )
                else (
                    "OHLCV_CANDLE_CLOSES"
                    if any(
                        item.get("observation_type") == "OHLCV_CLOSE"
                        for item in path
                    )
                    else "OBSERVED_PRICE_SNAPSHOTS"
                )
            ),
            "ohlcv_candle_count": sum(
                item.get("observation_type") == "OHLCV_CLOSE"
                for item in path
            ),
            "snapshot_count": sum(
                item.get("observation_type") != "OHLCV_CLOSE"
                for item in path[1:]
            ),
            "ohlcv_timeframes": sorted({
                f'{item.get("timeframe")}-{item.get("aggregate")}'
                for item in path
                if item.get("observation_type") == "OHLCV_CLOSE"
            }),
            "ohlcv_price_field": "CLOSE",
            "ohlcv_timestamp_policy": "CANDLE_CLOSE_TIME_UTC",
            "temporal_coverage": (
                _measure_temporal_coverage(coverage_path)
            ),
            "ohlcv_empty_interval_count": len(empty_interval_keys),
            "empty_intervals_used_for_execution": 0,
            "last_non_empty_market_observation_at": (
                final["observed_at"]
            ),
            "market_price_staleness_seconds_at_cycle_end": (
                price_staleness_seconds
            ),
            "provider_retrieval_time_used_as_market_time": False,
            "intrabar_sequence_known": False,
            "intrabar_sl_tp_detection": "NOT_MODELED_CLOSE_ONLY",
            "ohlcv_high_low_used_for_execution": False,
            "market_impact_modelled": False,
            "slippage_model": "FIXED_BPS_PER_SIDE",
            "cycle_end": cycle_end_at.isoformat(),
            "warning": (
                "PAPER procesa cierres OHLCV con volumen positivo y "
                "snapshots como cotizaciones puntuales. Las velas OHLCV "
                "de volumen cero solo se utilizan para continuidad temporal "
                "y cobertura; nunca como cotizaciones de ejecución. Si la "
                "cobertura termina después de la última observación no vacía, "
                "la salida simulada usa esa última observación y reporta "
                "su antigüedad respecto al final de cobertura. No se usa "
                "high/low para reconstruir SL/TP intravela; se desconoce "
                "el orden de los movimientos dentro de cada vela. "
                "source_observed_at conserva la hora de recuperación "
                "del proveedor, pero la simulación temporal usa la hora "
                "de cierre de la vela. No se modela impacto de mercado "
                "por tamaño de orden."
            ),
        },
        "live_execution": False,
        "orders_submitted": 0,
    }


def generate_bi_report(
    history_path=None,
    observations_path=None,
    output_path=None,
    ohlcv_path=None,
):
    """Generate one report record per token in scout_history.json."""
    history_source = Path(history_path or SCOUT_HISTORY_FILE)
    observations_source = Path(
        observations_path or MARKET_OBSERVATIONS_FILE
    )
    output = Path(output_path or BI_REPORT_FILE)

    if not history_source.exists():
        raise FileNotFoundError(
            f"No existe el historial SCOUT: {history_source}"
        )

    with history_source.open("r", encoding="utf-8") as file:
        history = json.load(file)

    if not isinstance(history, dict):
        raise ValueError("scout_history.json debe contener un objeto JSON.")

    observations = load_combined_market_observations(
        observations_source,
        ohlcv_path,
    )
    results_by_mint = defaultdict(list)

    for item in observations:
        results_by_mint[item["mint"]].append(item)

    results = []
    for mint, record in history.items():
        if not isinstance(record, dict):
            record = {}
        results.append(
            simulate_token(
                mint,
                record,
                results_by_mint.get(mint, []),
            )
        )

    status_counts = defaultdict(int)
    for item in results:
        status_counts[item["status"]] += 1

    report = {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "mode": "HISTORICAL_SIMULATION_ONLY",
        "live_execution": False,
        "orders_submitted": 0,
        "assumptions": {
            "initial_capital_per_isolated_token_usd": (
                float(paper_trader.INITIAL_CAPITAL)
            ),
            "commission_rate_per_side": (
                float(paper_trader.COMMISSION_RATE)
            ),
            "slippage_bps_per_side": (
                float(paper_trader.SLIPPAGE_BPS)
            ),
            "stop_loss_pct": float(paper_trader.STOP_LOSS_PCT),
            "take_profit_pct": float(paper_trader.TAKE_PROFIT_PCT),
            "max_hold_hours": float(paper_trader.MAX_HOLD_HOURS),
            "risk_per_trade_pct": float(
                paper_trader.RISK_PER_TRADE_PCT
            ),
            "max_daily_loss_pct": float(
                paper_trader.DAILY_LOSS_LIMIT_PCT
            ),
            "max_total_exposure_pct": float(
                paper_trader.MAX_TOTAL_EXPOSURE_PCT
            ),
            "max_open_positions": int(
                paper_trader.MAX_OPEN_POSITIONS
            ),
            "buy_and_hold_sizing": "FULL_CAPITAL_PER_TOKEN",
            "paper_sizing": "EXISTING_PAPER_RISK_ENGINE",
            "portfolio_aggregation": False,
        },
        "limitations": [
            "Cada token se simula en una cuenta aislada; los resultados "
            "no representan una cartera con capital compartido.",
            "Las velas OHLCV aportan únicamente su precio de cierre a la "
            "trayectoria; high y low no se usan para simular ejecuciones.",
            "El orden de los movimientos intravela no se puede reconstruir; "
            "no se garantiza detectar SL/TP tocados y revertidos dentro "
            "de una vela.",
            "La hora simulada de una vela es su cierre UTC; "
            "source_observed_at se conserva como hora de recuperación "
            "del proveedor, no como hora de mercado.",
            "El slippage es fijo y no modela impacto de mercado ni profundidad.",
            "Las velas OHLCV con volumen cero se conservan para continuidad "
            "temporal y cobertura, pero nunca se usan como cotizaciones de "
            "entrada, salida o ejecución.",
            "Si la cobertura termina después de la última observación no "
            "vacía, la salida simulada utiliza la última observación no vacía "
            "y reporta su antigüedad respecto al final de cobertura.",
            "Los tokens sin precio inicial o sin observaciones posteriores "
            "no reciben una rentabilidad inventada.",
        ],
        "summary": {
            "tokens_total": len(results),
            "status_counts": dict(status_counts),
        },
        "tokens": results,
    }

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
