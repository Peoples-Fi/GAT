from datetime import datetime, timezone

from agents import bi_grok_value


NOW = datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc)


def _rows(count=35, *, comparison="GROK_VETOED_BASELINE_CANDIDATE", cycle_cost=0.001):
    shadow = []
    labels = []
    for index in range(count):
        mint = f"MonthlyMint{index:04d}"
        shadow.append({
            "cycle_id": "one-cycle" if index < 5 else f"cycle-{index}",
            "observed_at": "2026-12-14T12:00:00+00:00",
            "mint": mint,
            "comparison": comparison,
            "baseline_without_grok": "TRADE_CANDIDATE",
            "actual_with_grok": "WATCH" if "VETOED" in comparison else "TRADE_CANDIDATE",
            "grok_decision": "REJECT" if "VETOED" in comparison else "APPROVE",
            "cycle_cost_usd": cycle_cost,
            "grok_status": "COMPLETED",
        })
        labels.append({
            "mint": mint,
            "label_status": "LABELED",
            "label": "RUG" if index % 2 == 0 else "NOT_RUG_BY_24H",
            "pessimistic_net_return_pct": -50.0 if index % 2 == 0 else -20.0,
        })
    return shadow, {"labels": labels}


def test_monthly_grok_value_counts_each_mint_and_cycle_once():
    shadow, outcomes = _rows()
    report = bi_grok_value.build_report(
        shadow,
        outcomes,
        now=NOW,
        minimum_mints=30,
        reference_notional_usd=2.0,
    )

    assert report["independent_mints"] == 35
    assert report["unique_cycles_charged"] == 31
    assert report["xai_api_cost_usd"] == 0.031
    assert report["gross_counterfactual_value_usd"] > 0
    assert report["net_grok_value_usd"] > 0
    assert report["recommendation"] == "POSITIVE_NET_VALUE_REVIEW_REQUIRED"
    assert report["automatic_grok_disable"] is False


def test_grok_value_requires_30_independent_mints():
    shadow, outcomes = _rows(29)
    report = bi_grok_value.build_report(
        shadow,
        outcomes,
        now=NOW,
        minimum_mints=30,
    )

    assert report["status"] == "INSUFFICIENT_SAMPLE"
    assert report["recommendation"] == "OFFLINE_ONLY_INSUFFICIENT_DATA"


def test_grok_approvals_with_pessimistic_losses_have_negative_value():
    shadow, outcomes = _rows(
        35,
        comparison="GROK_APPROVED_BASELINE_WATCH",
        cycle_cost=0.02,
    )
    report = bi_grok_value.build_report(
        shadow,
        outcomes,
        now=NOW,
        minimum_mints=30,
    )

    assert report["gross_counterfactual_value_usd"] < 0
    assert report["net_grok_value_usd"] < 0
    assert report["recommendation"] == "RECOMMEND_OFFLINE_ONLY"


def test_grok_value_ignores_unlabeled_or_insufficient_24h_outcomes():
    shadow, outcomes = _rows(35)
    for item in outcomes["labels"]:
        item["label_status"] = "INSUFFICIENT_24H_COVERAGE"

    report = bi_grok_value.build_report(
        shadow,
        outcomes,
        now=NOW,
        minimum_mints=30,
    )

    assert report["independent_mints"] == 0
    assert report["mints_without_labeled_outcome"] == 35
    assert report["recommendation"] == "OFFLINE_ONLY_INSUFFICIENT_DATA"
