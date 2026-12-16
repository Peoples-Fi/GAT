from datetime import datetime, timedelta, timezone

from agents import bi_grok_permanence


DECISION_AT = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
CYCLE_ID = "CYCLE_PERMANENCE"


def cycle_record(*, cost_ticks=30_000_000, candidate_count=30, requests=3, cost_status="PROVIDER_REPORTED"):
    return {
        "event_type": "GROK_AB_SHADOW_CYCLE",
        "cycle_id": CYCLE_ID,
        "observed_at": DECISION_AT.isoformat(),
        "grok_status": "COMPLETED",
        "grok_cycle_id_valid": True,
        "requests_made": requests,
        "candidate_count": candidate_count,
        "cost_in_usd_ticks": cost_ticks,
        "cycle_cost_usd": (
            cost_ticks / bi_grok_permanence.USD_TICKS_PER_DOLLAR
            if cost_ticks is not None else None
        ),
        "cost_reporting_status": cost_status,
    }


def comparison(index, *, veto=True):
    mint = f"MINT_{index}"
    return {
        "event_type": "GROK_AB_SHADOW_COMPARISON",
        "cycle_id": CYCLE_ID,
        "mint": mint,
        "observed_at": DECISION_AT.isoformat(),
        "grok_assessed_at": DECISION_AT.isoformat(),
        "grok_status": "COMPLETED",
        "grok_cycle_id_valid": True,
        "grok_prefilter_status": "ELIGIBLE_FOR_GROK",
        "grok_decision": "REJECT" if veto else "APPROVE",
        "comparison": (
            "GROK_VETOED_BASELINE_CANDIDATE" if veto else "UNCHANGED"
        ),
        "baseline_without_grok": "TRADE_CANDIDATE",
        "actual_with_grok": "WATCH" if veto else "TRADE_CANDIDATE",
        "filter_status": "PASSED",
        "discovery_sources": ["LATEST PROFILES"],
    }


def observations_for(mint, *, rug=False, gain=False):
    pair = f"POOL_{mint}"

    def row(observed_at, price):
        return {
            "mint": mint,
            "pair_address": pair,
            "source": "dexscreener",
            "observed_at": observed_at.isoformat(),
            "price_usd": price,
            "liquidity_usd": 10000,
            "market_cap_usd": 50000,
            "volume_1h_usd": 1000,
            "age_hours": 1,
            "buys_1h": 30,
            "sells_1h": 10,
        }

    rows = [row(DECISION_AT, 1.0)]
    for hour in range(1, 25):
        price = 0.05 if rug and hour >= 5 else 1.05 if gain else 1.0
        rows.append(row(DECISION_AT + timedelta(hours=hour), price))
    return rows


def usage_ledger(
    *, requests=3, cost_ticks=30_000_000,
    reserved_ticks=0, unpriced_requests=0,
):
    return {
        "schema_version": 1,
        "days": {
            "2026-12-01": {
                "requests": requests,
                "total_cost_in_usd_ticks": cost_ticks,
                "reserved_cost_in_usd_ticks": reserved_ticks,
                "unpriced_requests": unpriced_requests,
                "budget_overrun": False,
            }
        },
    }


def test_monthly_permanence_calculates_avoided_losses_foregone_gains_and_cost():
    shadow = [cycle_record()]
    shadow.extend(
        comparison(index, veto=True)
        for index in range(20)
    )
    shadow.extend(
        comparison(index, veto=False)
        for index in range(20, 30)
    )
    market = []
    for index in range(20):
        market.extend(observations_for(
            f"MINT_{index}",
            rug=index < 10,
            gain=index >= 10,
        ))

    observation_index = bi_grok_permanence._observations_by_mint(
        market, now=DECISION_AT + timedelta(hours=30)
    )
    sample_outcome = bi_grok_permanence._counterfactual_outcome(
        "MINT_0",
        DECISION_AT,
        observation_index,
        now=DECISION_AT + timedelta(hours=30),
        discovery_sources=["LATEST PROFILES"],
    )
    assert sample_outcome["status"] == "COMPLETED", sample_outcome

    report = bi_grok_permanence.build_report(
        shadow,
        market,
        now=DECISION_AT + timedelta(hours=30),
        month="2026-12",
        usage_report=usage_ledger(),
    )
    summary = report["summary"]

    assert summary["independent_mints_reviewed"] == 30
    assert summary["veto_events"] == 20
    assert summary["gross_losses_avoided_usd"] > 0
    assert summary["gains_vetoed_usd"] > 0
    assert summary["api_cost_usd"] == 0.003
    assert summary["net_month_value_usd"] == (
        summary["gross_losses_avoided_usd"]
        - summary["gains_vetoed_usd"]
        - summary["api_cost_usd"]
    )
    assert summary["net_value_per_mint_ci95"] is not None
    assert summary["recommendation"] == "KEEP_GROK_OPERATIONAL_REVIEW"
    assert summary["recommendation_is_automatic"] is False
    assert summary["operational_setting_changed"] is False
    assert report["automatically_disabled"] is False


def test_monthly_permanence_holds_when_api_cost_is_missing():
    shadow = [cycle_record(
        cost_ticks=None, candidate_count=1, requests=1, cost_status="UNAVAILABLE"
    ), comparison(1)]
    report = bi_grok_permanence.build_report(
        shadow, [],
        now=DECISION_AT + timedelta(hours=1),
        month="2026-12",
    )
    assert report["summary"]["cost_complete"] is False
    assert report["summary"]["api_cost_usd"] is None
    assert report["summary"]["recommendation"] == "HOLD_COST_DATA_INCOMPLETE"


def test_monthly_permanence_requires_minimum_independent_mints():
    shadow = [cycle_record(cost_ticks=10_000_000, candidate_count=5, requests=1)]
    shadow.extend(comparison(index, veto=True) for index in range(5))
    report = bi_grok_permanence.build_report(
        shadow, [],
        now=DECISION_AT + timedelta(hours=1),
        month="2026-12",
        usage_report=usage_ledger(requests=1, cost_ticks=10_000_000),
    )
    assert report["summary"]["independent_mints_reviewed"] == 5
    assert report["summary"]["recommendation"] == "COLLECT_MORE_INDEPENDENT_MINTS"


def test_prefilter_block_is_never_counted_as_a_grok_veto():
    blocked = comparison(100, veto=True)
    blocked["grok_prefilter_status"] = "BLOCKED"
    shadow = [cycle_record(
        cost_ticks=0, candidate_count=0, requests=0
    ), blocked]
    report = bi_grok_permanence.build_report(
        shadow, [],
        now=DECISION_AT + timedelta(hours=1),
        month="2026-12",
        usage_report=usage_ledger(requests=0, cost_ticks=0),
    )
    assert report["summary"]["veto_events"] == 0
    assert report["summary"]["independent_mints_reviewed"] == 0


def test_usage_ledger_cost_without_shadow_cycle_blocks_cost_allocation():
    report = bi_grok_permanence.build_report(
        [],
        [],
        now=DECISION_AT + timedelta(hours=1),
        month="2026-12",
        usage_report=usage_ledger(requests=1, cost_ticks=10_000_000),
    )
    assert report["summary"]["api_cost_usd"] == 0.001
    assert report["summary"]["cost_complete"] is True
    assert report["summary"]["shadow_costs_reconciled_to_usage_ledger"] is False
    assert report["summary"]["cost_allocations_complete"] is False
    assert report["summary"]["recommendation"] == "HOLD_COST_ALLOCATION_INCOMPLETE"


def test_usage_ledger_open_reservation_blocks_permanence_conclusion():
    report = bi_grok_permanence.build_report(
        [],
        [],
        now=DECISION_AT + timedelta(hours=1),
        month="2026-12",
        usage_report=usage_ledger(
            requests=1, cost_ticks=0, reserved_ticks=5_000_000_000
        ),
    )
    assert report["summary"]["cost_complete"] is False
    assert report["summary"]["api_cost_usd"] is None
    assert report["summary"]["recommendation"] == "HOLD_COST_DATA_INCOMPLETE"
