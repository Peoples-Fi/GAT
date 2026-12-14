"""BI outcome labels for 24-hour rug-risk cohorts.

A rug label is an observed outcome, not a prediction:
- liquidity drawdown >= configured threshold, OR
- price drawdown >= configured threshold,
within the configured horizon from the first observed market snapshot.

A negative label is emitted only when the horizon has sufficient temporal
coverage. Source cohorts may overlap when a mint was found by multiple feeds.
"""
import json
import math
import os
import tempfile
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from config import settings


OBSERVATIONS_FILE = settings.DATA_DIR / "market_observations.jsonl"
SCOUT_EVENTS_FILE = settings.SCOUT_EVALUATIONS_FILE
OUTPUT_FILE = settings.BI_OUTCOME_LABELS_FILE


def _timestamp(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def _number(value):
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) and result >= 0 else None


def _read_jsonl(path):
    path = Path(path)
    if not path.exists():
        return []
    rows = []
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(item, dict):
                rows.append(item)
    return rows


def _source_map(events):
    """Return every discovered mint, including launches without a market pair."""
    sources = defaultdict(set)
    accepted_events = {
        "SCOUT_STRATEGY_EVALUATION",
        "SCOUT_PAIR_NOT_FOUND",
        "SCOUT_PAIR_QUERY_FAILED",
    }
    for event in events:
        if not isinstance(event, dict):
            continue
        if event.get("event_type") not in accepted_events:
            continue
        mint = event.get("mint")
        if not isinstance(mint, str) or not mint.strip():
            continue
        mint = mint.strip()
        sources.setdefault(mint, set())
        raw = event.get("discovery_sources", [])
        if isinstance(raw, (list, tuple, set)):
            for source in raw:
                if isinstance(source, str) and source.strip():
                    sources[mint].add(source.strip())
    return sources


def _wilson_interval(successes, total, z=1.959963984540054):
    if total <= 0:
        return None, None
    rate = successes / total
    denominator = 1 + z * z / total
    center = (rate + z * z / (2 * total)) / denominator
    margin = (
        z
        * math.sqrt(
            rate * (1 - rate) / total
            + z * z / (4 * total * total)
        )
        / denominator
    )
    return max(0.0, center - margin), min(1.0, center + margin)


def _pessimistic_net_return_pct(entry, exit_):
    """Fixed-size 24h return with two-sided fees and liquidity-sensitive costs."""
    entry_price = entry.get("price_usd")
    exit_price = exit_.get("price_usd")
    entry_liquidity = entry.get("liquidity_usd")
    exit_liquidity = exit_.get("liquidity_usd")
    values = (entry_price, exit_price, entry_liquidity, exit_liquidity)
    if any(
        value is None or not math.isfinite(value) or value <= 0
        for value in values
    ):
        return None, None

    notional = float(settings.BI_REFERENCE_NOTIONAL_USD)
    fee = float(settings.PAPER_COMMISSION_RATE)
    base_slippage = float(settings.PAPER_SLIPPAGE_BPS)
    impact_cap = float(settings.PAPER_LIQUIDITY_IMPACT_BPS)
    extra = float(settings.PAPER_PESSIMISTIC_EXTRA_SLIPPAGE_BPS)
    max_slippage = float(settings.PAPER_PESSIMISTIC_MAX_SLIPPAGE_BPS)

    def slippage(liquidity, pessimistic):
        impact = min(
            impact_cap,
            impact_cap * notional / liquidity,
        )
        value = base_slippage + impact
        if pessimistic:
            value = min(value + extra, max_slippage)
        return min(value, 9999.0) / 10000.0

    entry_nominal_slip = slippage(entry_liquidity, False)
    exit_nominal_slip = slippage(exit_liquidity, False)
    entry_pess_slip = slippage(entry_liquidity, True)
    exit_pess_slip = slippage(exit_liquidity, True)

    def compute(entry_slip, exit_slip):
        buy_fill = entry_price * (1.0 + entry_slip)
        quantity = notional / buy_fill
        initial_cost = notional * (1.0 + fee)
        exit_value = quantity * exit_price * (1.0 - exit_slip) * (1.0 - fee)
        return (exit_value / initial_cost - 1.0) * 100.0

    return (
        compute(entry_nominal_slip, exit_nominal_slip),
        compute(entry_pess_slip, exit_pess_slip),
    )


def _label_mint(
    mint,
    observations,
    sources,
    *,
    now,
    horizon_hours,
    price_drop_pct,
    liquidity_drop_pct,
    max_gap_seconds,
):
    cutoff = observations[0]["observed_at"] + timedelta(hours=horizon_hours)
    window = [
        row for row in observations
        if observations[0]["observed_at"] <= row["observed_at"] <= cutoff
    ]
    baseline = window[0]
    base_price = baseline["price_usd"]
    base_liquidity = baseline["liquidity_usd"]
    reasons = []
    rug_event = None
    times = [row["observed_at"] for row in window]
    gaps = [
        (right - left).total_seconds()
        for left, right in zip(times, times[1:])
    ]
    horizon_end_gap = max(
        0.0, (cutoff - window[-1]["observed_at"]).total_seconds()
    )
    temporal_coverage_reached = (
        observations[-1]["observed_at"]
        >= cutoff - timedelta(seconds=max_gap_seconds)
    )
    horizon_coverage_ok = (
        temporal_coverage_reached
        and len(window) >= 4
        and bool(gaps)
        and max(gaps) <= max_gap_seconds
        and horizon_end_gap <= max_gap_seconds
    )
    baseline_metrics_complete = (
        base_price is not None
        and base_price > 0
        and base_liquidity is not None
        and base_liquidity > 0
    )
    observation_metrics_complete = all(
        row["price_usd"] is not None
        and row["price_usd"] >= 0
        and row["liquidity_usd"] is not None
        and row["liquidity_usd"] >= 0
        for row in window
    )

    for row in window[1:]:
        price_rug = (
            base_price is not None
            and base_price > 0
            and row["price_usd"] is not None
            and row["price_usd"] <= base_price * (1.0 - price_drop_pct / 100.0)
        )
        liquidity_rug = (
            base_liquidity is not None
            and base_liquidity > 0
            and row["liquidity_usd"] is not None
            and row["liquidity_usd"]
            <= base_liquidity * (1.0 - liquidity_drop_pct / 100.0)
        )
        if price_rug or liquidity_rug:
            if price_rug:
                reasons.append("PRICE_DRAWDOWN_THRESHOLD")
            if liquidity_rug:
                reasons.append("LIQUIDITY_DRAWDOWN_THRESHOLD")
            rug_event = row
            break

    if rug_event is not None:
        label_status = "LABELED"
        label = "RUG"
        event_at = rug_event["observed_at"]
    elif not baseline_metrics_complete:
        label_status = "INSUFFICIENT_BASELINE"
        label = None
        event_at = None
    else:
        if not temporal_coverage_reached:
            label_status = "PENDING_24H_WINDOW"
            label = None
        elif horizon_coverage_ok and observation_metrics_complete:
            label_status = "LABELED"
            label = "NOT_RUG_BY_24H"
        else:
            label_status = "INSUFFICIENT_24H_COVERAGE"
            label = None
        event_at = None

    end_sample = window[-1]
    net_return_pct = None
    pessimistic_net_return_pct = None
    return_observed_at = None
    if label_status == "LABELED" and horizon_coverage_ok:
        net_return_pct, pessimistic_net_return_pct = (
            _pessimistic_net_return_pct(baseline, end_sample)
        )
        if net_return_pct is not None:
            return_observed_at = end_sample["observed_at"].isoformat()

    return {
        "schema_version": 1,
        "mint": mint,
        "label_status": label_status,
        "label": label,
        "label_definition": {
            "horizon_hours": horizon_hours,
            "price_drop_pct": price_drop_pct,
            "liquidity_drop_pct": liquidity_drop_pct,
            "operator": "OR",
        },
        "baseline": {
            "observed_at": baseline["observed_at"].isoformat(),
            "price_usd": base_price,
            "liquidity_usd": base_liquidity,
            "market_cap_usd": baseline.get("market_cap_usd"),
            "volume_1h_usd": baseline.get("volume_1h_usd"),
            "age_hours": baseline.get("age_hours"),
            "buys_1h": baseline.get("buys_1h"),
            "sells_1h": baseline.get("sells_1h"),
            "source": baseline["source"],
        },
        "net_return_pct": net_return_pct,
        "pessimistic_net_return_pct": pessimistic_net_return_pct,
        "return_observed_at": return_observed_at,
        "return_horizon_hours": (
            float(horizon_hours) if return_observed_at else None
        ),
        "return_cost_assumptions": {
            "reference_notional_usd": settings.BI_REFERENCE_NOTIONAL_USD,
            "commission_rate_per_side": settings.PAPER_COMMISSION_RATE,
            "base_slippage_bps_per_side": settings.PAPER_SLIPPAGE_BPS,
            "liquidity_impact_cap_bps": settings.PAPER_LIQUIDITY_IMPACT_BPS,
            "pessimistic_extra_slippage_bps_per_side": settings.PAPER_PESSIMISTIC_EXTRA_SLIPPAGE_BPS,
            "return_requires_full_horizon_coverage": True,
        },
        "last_observation_in_window": {
            "observed_at": end_sample["observed_at"].isoformat(),
            "price_usd": end_sample["price_usd"],
            "liquidity_usd": end_sample["liquidity_usd"],
        },
        "rug_event_at": event_at.isoformat() if event_at else None,
        "rug_reasons": reasons,
        "observation_count_24h": len(window),
        "baseline_metrics_complete": baseline_metrics_complete,
        "observation_metrics_complete": observation_metrics_complete,
        "temporal_coverage_complete": horizon_coverage_ok,
        "discovery_sources": sorted(sources),
        "evaluated_at": now.isoformat(),
    }


def build_report(
    observations,
    scout_events,
    *,
    now=None,
    horizon_hours=None,
    price_drop_pct=None,
    liquidity_drop_pct=None,
    max_gap_seconds=None,
):
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        raise ValueError("now debe incluir zona horaria.")
    current = current.astimezone(timezone.utc)
    horizon_hours = (
        settings.BI_RUG_HORIZON_HOURS if horizon_hours is None else horizon_hours
    )
    price_drop_pct = (
        settings.BI_RUG_PRICE_DROP_PCT if price_drop_pct is None else price_drop_pct
    )
    liquidity_drop_pct = (
        settings.BI_RUG_LIQUIDITY_DROP_PCT
        if liquidity_drop_pct is None else liquidity_drop_pct
    )
    max_gap_seconds = (
        settings.BI_RUG_MAX_OBSERVATION_GAP_SECONDS
        if max_gap_seconds is None else max_gap_seconds
    )
    for value, name in (
        (horizon_hours, "horizon_hours"),
        (price_drop_pct, "price_drop_pct"),
        (liquidity_drop_pct, "liquidity_drop_pct"),
        (max_gap_seconds, "max_gap_seconds"),
    ):
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or value <= 0
        ):
            raise ValueError(f"{name} debe ser positivo y finito.")
    if price_drop_pct >= 100 or liquidity_drop_pct >= 100:
        raise ValueError("Los umbrales de drawdown deben ser menores que 100.")

    by_mint = defaultdict(list)
    for raw in observations:
        if not isinstance(raw, dict):
            continue
        mint = raw.get("mint")
        observed_at = _timestamp(raw.get("observed_at"))
        if not isinstance(mint, str) or not mint.strip() or observed_at is None:
            continue
        price = _number(raw.get("price_usd"))
        liquidity = _number(raw.get("liquidity_usd"))
        if price is None and liquidity is None:
            continue
        by_mint[mint].append({
            "observed_at": observed_at,
            "price_usd": price,
            "liquidity_usd": liquidity,
            "source": str(raw.get("source") or "UNKNOWN"),
            "market_cap_usd": _number(raw.get("market_cap_usd")),
            "volume_1h_usd": _number(raw.get("volume_1h_usd")),
            "age_hours": _number(raw.get("age_hours")),
            "buys_1h": _number(raw.get("buys_1h")),
            "sells_1h": _number(raw.get("sells_1h")),
        })

    sources = _source_map(scout_events)
    labels = []
    # Every discovered mint receives a record. Missing price history is
    # explicitly unlabeled; it is never converted into a NOT_RUG outcome.
    all_mints = sorted(set(by_mint) | set(sources))
    for mint in all_mints:
        rows = by_mint.get(mint, [])
        if not rows:
            labels.append({
                "schema_version": 1,
                "mint": mint,
                "label_status": "NO_MARKET_OBSERVATIONS",
                "label": None,
                "label_definition": {
                    "horizon_hours": float(horizon_hours),
                    "price_drop_pct": float(price_drop_pct),
                    "liquidity_drop_pct": float(liquidity_drop_pct),
                    "operator": "OR",
                },
                "baseline": None,
                "last_observation_in_window": None,
                "rug_event_at": None,
                "rug_reasons": [],
                "observation_count_24h": 0,
                "discovery_sources": sorted(sources.get(mint, set())),
                "net_return_pct": None,
                "pessimistic_net_return_pct": None,
                "evaluated_at": current.isoformat(),
            })
            continue
        rows.sort(key=lambda item: item["observed_at"])
        labels.append(_label_mint(
            mint,
            rows,
            sources.get(mint, set()),
            now=current,
            horizon_hours=float(horizon_hours),
            price_drop_pct=float(price_drop_pct),
            liquidity_drop_pct=float(liquidity_drop_pct),
            max_gap_seconds=float(max_gap_seconds),
        ))

    status_counts = defaultdict(int)
    rug_count = 0
    labeled_count = 0
    source_stats = defaultdict(lambda: {
        "mints_seen": 0,
        "mints_labeled": 0,
        "rug_mints": 0,
        "not_rug_mints": 0,
    })
    for item in labels:
        status_counts[item["label_status"]] += 1
        if item["label_status"] != "LABELED":
            continue
        labeled_count += 1
        if item["label"] == "RUG":
            rug_count += 1
        for source in item["discovery_sources"]:
            stats = source_stats[source]
            stats["mints_labeled"] += 1
            if item["label"] == "RUG":
                stats["rug_mints"] += 1
            elif item["label"] == "NOT_RUG_BY_24H":
                stats["not_rug_mints"] += 1

    all_source_mints = defaultdict(set)
    for mint, source_set in sources.items():
        for source in source_set:
            all_source_mints[source].add(mint)
    for source, mint_set in all_source_mints.items():
        source_stats[source]["mints_seen"] = len(mint_set)
    for stats in source_stats.values():
        denom = stats["mints_labeled"]
        stats["rug_rate"] = (
            stats["rug_mints"] / denom if denom else None
        )
        lower, upper = _wilson_interval(stats["rug_mints"], denom)
        stats["rug_rate_ci95"] = (
            [lower, upper] if lower is not None else None
        )
        stats["sample_status"] = (
            "INSUFFICIENT_SAMPLE"
            if denom < settings.BI_MIN_INDEPENDENT_MINTS
            else "EXPLORATORY"
            if denom < 100
            else "ELIGIBLE_FOR_MANUAL_REVIEW"
        )

    overall_lower, overall_upper = _wilson_interval(rug_count, labeled_count)
    overall_rug_rate = rug_count / labeled_count if labeled_count else None
    source_reweighting = {}
    for source, stats in sorted(source_stats.items()):
        source_lower, source_upper = (
            stats["rug_rate_ci95"]
            if stats["rug_rate_ci95"] is not None
            else (None, None)
        )
        recommendation = "HOLD_INSUFFICIENT_DATA"
        if (
            stats["mints_labeled"] >= settings.BI_MIN_INDEPENDENT_MINTS
            and overall_lower is not None
            and source_lower is not None
            and source_upper is not None
        ):
            if source_lower > overall_upper:
                recommendation = "REDUCE_WEIGHT_REVIEW"
            elif source_upper < overall_lower:
                recommendation = "INCREASE_WEIGHT_REVIEW"
            else:
                recommendation = "NO_CLEAR_DIFFERENCE"
        source_reweighting[source] = {
            "recommendation": recommendation,
            "proposed_weight_change": None,
            "automatically_applied": False,
            "basis": "Wilson 95% CI vs pooled labeled-mint rug rate",
        }

    return {
        "schema_version": 1,
        "generated_at": current.isoformat(),
        "rug_definition": {
            "horizon_hours": float(horizon_hours),
            "price_drawdown_pct": float(price_drop_pct),
            "liquidity_drawdown_pct": float(liquidity_drop_pct),
            "combination": "PRICE OR LIQUIDITY",
            "observation_time": "GAT_RECEIVED_AT",
            "source_quote_time_required_for_execution": True,
        },
        "sample_thresholds": {
            "independent_mints_minimum": settings.BI_MIN_INDEPENDENT_MINTS,
            "minimum_for_manual_review": 100,
        },
        "summary": {
            "launches_discovered": len(labels),
            "mints_observed": len(by_mint),
            "mints_without_market_observations": len(labels) - len(by_mint),
            "mints_labeled": labeled_count,
            "rug_mints": rug_count,
            "rug_rate": rug_count / labeled_count if labeled_count else None,
            "status_counts": dict(status_counts),
        },
        "by_discovery_source": {
            source: source_stats[source]
            for source in sorted(source_stats)
        },
        "source_reweighting_review": {
            "pooled_rug_rate": overall_rug_rate,
            "pooled_rug_rate_ci95": (
                [overall_lower, overall_upper]
                if overall_lower is not None else None
            ),
            "sources": source_reweighting,
            "automatic_reweighting": False,
        },
        "labels": labels,
        "interpretation": (
            "Source cohorts may overlap and are observational, not causal. "
            "Missing 24h coverage is not a negative rug label."
        ),
    }


def _atomic_json(path, payload):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=str(target.parent),
    )
    temporary = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(
                payload,
                handle,
                indent=2,
                ensure_ascii=False,
                allow_nan=False,
            )
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def main(
    *,
    observations_path=None,
    scout_events_path=None,
    output_path=None,
    now=None,
):
    if not settings.BI_OUTCOME_LABELS_ENABLED:
        return {"status": "DISABLED", "mints_observed": 0}
    report = build_report(
        _read_jsonl(observations_path or OBSERVATIONS_FILE),
        _read_jsonl(scout_events_path or SCOUT_EVENTS_FILE),
        now=now,
    )
    _atomic_json(output_path or OUTPUT_FILE, report)
    return {
        "status": "COMPLETED",
        "mints_observed": report["summary"]["mints_observed"],
        "mints_labeled": report["summary"]["mints_labeled"],
        "rug_rate": report["summary"]["rug_rate"],
        "output": str(output_path or OUTPUT_FILE),
    }
