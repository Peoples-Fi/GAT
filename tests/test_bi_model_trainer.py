from datetime import datetime, timedelta, timezone

from agents import bi_model_trainer


BASE = datetime(2026, 1, 1, tzinfo=timezone.utc)


def label(mint, index, rug=False):
    observed = BASE + timedelta(hours=index)
    event_at = observed + timedelta(hours=2) if rug else None
    return {
        "mint": mint,
        "label_status": "LABELED",
        "label": "RUG" if rug else "NOT_RUG_BY_24H",
        "rug_event_at": event_at.isoformat() if event_at else None,
        "discovery_sources": ["LATEST PROFILES"],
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


def market_observations(mint, index, rug=False):
    first_seen = BASE + timedelta(hours=index)
    decision_at = first_seen + timedelta(minutes=5)
    pair = f"PAIR_{mint}"

    def row(observed_at, price):
        return {
            "mint": mint,
            "pair_address": pair,
            "source": "dexscreener",
            "observed_at": observed_at.isoformat(),
            "price_usd": price,
            "liquidity_usd": 10000,
            "market_cap_usd": 100000 + index * 100,
            "volume_1h_usd": 20000 + index * 20,
            "age_hours": 1 + index / 10,
            "buys_1h": 20 + index,
            "sells_1h": 10 + index / 2,
        }

    result = [row(first_seen, 1.0)]
    for hour in range(1, 25):
        price = 0.05 if rug and hour >= 2 else 1.1
        result.append(row(decision_at + timedelta(hours=hour), price))
    return result


def test_model_waits_until_minimum_independent_sample_plus_holdout():
    labels = [label(f"Mint{i}", i, i % 2 == 0) for i in range(34)]
    observations = [
        item for i in range(34)
        for item in market_observations(f"Mint{i}", i, i % 2 == 0)
    ]
    report = bi_model_trainer.build_report(
        {"labels": labels},
        [shadow(f"Mint{i}", i) for i in range(34)],
        observations,
        now=BASE + timedelta(days=10),
    )

    assert report["status"] == "WAITING_FOR_INDEPENDENT_SAMPLE"
    assert report["training_data"]["independent_labeled_mints"] == 34
    assert report["required_total_mints"] == 35
    assert report["model"] is None


def test_model_uses_grok_time_aligned_outcomes_and_chronological_holdout():
    labels = [label(f"Mint{i}", i, i % 3 == 0) for i in range(40)]
    shadow_rows = [shadow(f"Mint{i}", i, i % 2 == 0) for i in range(40)]
    observations = [
        item for i in range(40)
        for item in market_observations(f"Mint{i}", i, i % 3 == 0)
    ]
    report = bi_model_trainer.build_report(
        {"labels": labels + [labels[0]]},
        shadow_rows,
        observations,
        now=BASE + timedelta(days=10),
    )

    assert report["status"] == "TRAINED_SHADOW_ONLY"
    assert report["training_data"]["independent_labeled_mints"] == 40
    assert report["training_data"]["grok_feature_available_mints"] == 40
    assert report["training_data"]["market_observations_aligned_to_grok_time"] is True
    assert report["training_data"]["outcome_horizon_hours_from_grok_decision"] == 24
    assert report["split"]["training_mints"] == 32
    assert report["split"]["validation_mints"] == 8
    assert report["split"]["temporal_order"] == "TRAINING_BEFORE_VALIDATION"
    assert "grok_approved" in report["features"]
    assert report["validation"]["rug_probability_brier_score"] >= 0
    assert report["operationally_enabled"] is False
    assert report["execution_authorized"] is False
    assert report["filter_or_risk_overrides"] is False


def test_model_excludes_decisions_after_prior_rug_and_stale_market_anchor():
    labels = [
        label("PriorRug", 0, True),
        label("StaleMint", 1, False),
    ]
    labels[0]["rug_event_at"] = (
        BASE - timedelta(minutes=1)
    ).isoformat()
    shadows = [shadow("PriorRug", 0), shadow("StaleMint", 1)]
    observations = [
        *market_observations("PriorRug", 0, True),
        *market_observations("StaleMint", 1, False),
    ]
    # The only market quote for StaleMint is older than the allowed anchor age.
    for item in observations:
        if item["mint"] == "StaleMint" and item["observed_at"] == (
            BASE + timedelta(hours=1)
        ).isoformat():
            item["observed_at"] = (
                BASE + timedelta(hours=1) - timedelta(minutes=20)
            ).isoformat()
    report = bi_model_trainer.build_report(
        {"labels": labels}, shadows, observations,
        now=BASE + timedelta(days=5),
    )
    assert report["training_data"]["independent_labeled_mints"] == 0
