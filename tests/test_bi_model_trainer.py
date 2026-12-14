from datetime import datetime, timedelta, timezone

from agents import bi_model_trainer


BASE = datetime(2026, 1, 1, tzinfo=timezone.utc)


def label(mint, index, rug=False):
    observed = BASE + timedelta(hours=index)
    return {
        "mint": mint,
        "label_status": "LABELED",
        "label": "RUG" if rug else "NOT_RUG_BY_24H",
        "baseline": {
            "observed_at": observed.isoformat(),
            "liquidity_usd": 5000 + index * 10,
            "market_cap_usd": 100000 + index * 100,
            "volume_1h_usd": 20000 + index * 20,
            "age_hours": 1 + index / 10,
            "buys_1h": 20 + index,
            "sells_1h": 10 + index / 2,
        },
        "pessimistic_net_return_pct": -95.0 if rug else 12.0 + index / 10,
    }


def shadow(mint, index, approved=True):
    observed = BASE + timedelta(hours=index, minutes=5)
    return {
        "event_type": "GROK_AB_SHADOW_COMPARISON",
        "mint": mint,
        "observed_at": observed.isoformat(),
        "grok_status": "COMPLETED",
        "grok_cycle_id_valid": True,
        "grok_decision": "APPROVE" if approved else "WATCH",
        "actual_with_grok": "TRADE_CANDIDATE" if approved else "WATCHLIST",
    }


def test_model_waits_until_minimum_independent_sample_plus_holdout():
    labels = [label(f"Mint{i}", i, i % 2 == 0) for i in range(34)]
    report = bi_model_trainer.build_report(
        {"labels": labels},
        [shadow(f"Mint{i}", i) for i in range(34)],
        now=BASE + timedelta(days=10),
    )

    assert report["status"] == "WAITING_FOR_INDEPENDENT_SAMPLE"
    assert report["training_data"]["independent_labeled_mints"] == 34
    assert report["required_total_mints"] == 35
    assert report["model"] is None


def test_model_uses_chronological_holdout_and_grok_feature():
    labels = [label(f"Mint{i}", i, i % 3 == 0) for i in range(40)]
    shadow_rows = [shadow(f"Mint{i}", i, i % 2 == 0) for i in range(40)]
    report = bi_model_trainer.build_report(
        {"labels": labels + [labels[0]]},
        shadow_rows,
        now=BASE + timedelta(days=10),
    )

    assert report["status"] == "TRAINED_SHADOW_ONLY"
    assert report["training_data"]["independent_labeled_mints"] == 40
    assert report["training_data"]["grok_feature_available_mints"] == 40
    assert report["split"]["training_mints"] == 32
    assert report["split"]["validation_mints"] == 8
    assert report["split"]["temporal_order"] == "TRAINING_BEFORE_VALIDATION"
    assert "grok_approved" in report["features"]
    assert report["validation"]["rug_probability_brier_score"] >= 0
    assert report["operationally_enabled"] is False
    assert report["execution_authorized"] is False
    assert report["filter_or_risk_overrides"] is False
