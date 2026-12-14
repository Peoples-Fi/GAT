from agents import bi_signal_model


def _training_fixture(count=40):
    labels = []
    filter_results = []
    shadow_rows = []
    for index in range(count):
        mint = f"IndependentMint{index:04d}"
        rug = index % 2 == 0
        labels.append({
            "mint": mint,
            "label_status": "LABELED",
            "label": "RUG" if rug else "NOT_RUG_BY_24H",
            "return_horizon_hours": 24.0,
            "pessimistic_net_return_pct": -20.0 if rug else 8.0 + index / 10,
            "baseline": {
                "price_usd": 0.001 + index / 100000,
                "liquidity_usd": 5000 + index * 100,
                "market_cap_usd": 10000 + index * 1000,
                "volume_1h_usd": 20000 + index * 500,
                "age_hours": 0.5 + index / 10,
                "buys_1h": 20 + index,
                "sells_1h": 10 + index,
            },
        })
        filter_results.append({
            "mint": mint,
            "status": "PASSED",
            "security_assessment": {
                "severity": "CLEAR" if not rug else "ELEVATED"
            },
        })
        shadow_rows.append({
            "mint": mint,
            "observed_at": f"2026-12-14T12:{index % 60:02d}:00+00:00",
            "grok_decision": "APPROVE" if index % 3 else "WATCH",
            "actual_with_grok": "TRADE_CANDIDATE" if index % 3 else "WATCH",
        })
    return {
        "schema_version": 1,
        "labels": labels,
    }, filter_results, shadow_rows


def test_offline_model_requires_30_independent_mints():
    labels, filters, shadow = _training_fixture(29)
    rows = bi_signal_model.build_dataset(labels, filters, shadow)
    result = bi_signal_model.train_models(rows)

    assert result["status"] == "INSUFFICIENT_SAMPLE"
    assert result["independent_mints"] == 29
    assert result["promotion_eligible"] is False


def test_offline_model_trains_rug_and_net_return_with_holdout():
    labels, filters, shadow = _training_fixture(40)
    rows = bi_signal_model.build_dataset(labels, filters, shadow)
    result = bi_signal_model.train_models(rows)

    assert result["status"] == "TRAINED_OFFLINE_NOT_PROMOTED"
    assert result["independent_mints"] == 40
    assert result["rug_model"]["status"] == "TRAINED_OFFLINE_NOT_PROMOTED"
    assert result["net_return_model"]["status"] == "TRAINED_OFFLINE_NOT_PROMOTED"
    assert result["rug_model"]["out_of_sample_mints"] >= 2
    assert result["net_return_model"]["out_of_sample_mints"] >= 2
    assert "grok_approved" in result["rug_model"]["feature_names"]
    assert result["includes_grok_approval_feature"] is True
    assert result["hard_vetoes_remain_code"] is True
    assert result["activation"] == "NOT_CONNECTED_TO_OPERATIONAL_PIPELINE"
    assert result["promotion_eligible"] is False


def test_dataset_counts_each_mint_once_and_omits_missing_outcomes():
    labels, filters, shadow = _training_fixture(3)
    labels["labels"].append(dict(labels["labels"][0]))
    labels["labels"][-1]["return_horizon_hours"] = None
    labels["labels"][-1]["pessimistic_net_return_pct"] = None

    rows = bi_signal_model.build_dataset(labels, filters, shadow)

    assert len(rows) == 3
    assert len({row["mint"] for row in rows}) == 3
    assert rows[0]["features"]["grok_feature_available"] == 1.0
