from datetime import datetime, timedelta, timezone

from agents import bi_discovery_reweighting


BASE = datetime(2026, 1, 1, tzinfo=timezone.utc)


def test_source_cohorts_deduplicate_mints_and_boost_is_not_paid_promotion():
    labels = []
    for index in range(30):
        labels.append({
            "mint": f"Mint{index}",
            "label_status": "LABELED",
            "label": "RUG" if index % 3 == 0 else "NOT_RUG_BY_24H",
            "pessimistic_net_return_pct": -50.0 if index % 3 == 0 else 10.0,
            "discovery_sources": ["LATEST BOOSTS"],
        })
    labels.append(dict(labels[0]))

    report = bi_discovery_reweighting.build_report(
        {"labels": labels},
        now=BASE + timedelta(days=5),
    )

    source = report["sources"]["LATEST BOOSTS"]
    assert source["independent_labeled_mints"] == 30
    assert source["sample_status"] == "ELIGIBLE_FOR_MANUAL_REVIEW"
    assert source["source_class"] == "BOOST_SIGNAL_NOT_PROOF_OF_PAID_PROMOTION"
    assert source["automatically_applied"] is False
    assert source["proposed_weight_change"] is None
    assert report["policy"]["automatic_reweighting"] is False
    assert report["policy"]["source_weights_modified"] is False
    assert report["policy"]["paid_promotion_claims"] is False


def test_source_with_insufficient_mints_never_receives_weight_recommendation():
    report = bi_discovery_reweighting.build_report({
        "labels": [{
            "mint": "MintA",
            "label_status": "LABELED",
            "label": "NOT_RUG_BY_24H",
            "pessimistic_net_return_pct": 20,
            "discovery_sources": ["SEARCH: meme"],
        }]
    })
    source = report["sources"]["SEARCH: meme"]
    assert source["recommendation"] == "HOLD_INSUFFICIENT_DATA"
    assert source["proposed_weight_change"] is None
