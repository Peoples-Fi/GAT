from agents import bi_filter_metrics


def test_filter_rug_metrics_group_labeled_outcomes_by_security_severity():
    filter_results = [
        {
            "mint": "MintA",
            "status": "REJECTED",
            "reason_codes": ["FILTER_CRITICAL_FINDING"],
            "security_assessment": {"severity": "CRITICAL"},
        },
        {
            "mint": "MintB",
            "status": "REVIEW",
            "reason_codes": ["RPC_HOLDER_DATA_UNAVAILABLE"],
            "security_assessment": {
                "severity": "UNVERIFIED",
                "verification_gap_codes": ["RPC_HOLDER_DATA_UNAVAILABLE"],
            },
        },
        {
            "mint": "MintC",
            "status": "PASSED",
            "reason_codes": [],
            "security_assessment": {"severity": "CLEAR"},
        },
    ]
    outcomes = {
        "generated_at": "2026-12-14T12:00:00+00:00",
        "rug_definition": {
            "horizon_hours": 24,
            "price_drawdown_pct": 90,
            "liquidity_drawdown_pct": 80,
        },
        "labels": [
            {"mint": "MintA", "label_status": "LABELED", "label": "RUG"},
            {"mint": "MintB", "label_status": "LABELED", "label": "NOT_RUG_BY_24H"},
            {"mint": "MintC", "label_status": "PENDING_24H_WINDOW", "label": None},
        ],
    }

    report = bi_filter_metrics.build_report(
        filter_results,
        outcomes,
        generated_at="2026-12-14T12:01:00+00:00",
    )

    assert report["summary"]["unique_mints"] == 3
    assert report["summary"]["labeled_mints"] == 2
    assert report["summary"]["severity_counts"] == {
        "CLEAR": 1,
        "CRITICAL": 1,
        "UNVERIFIED": 1,
    }
    by_severity = report["rug_outcomes_by_filter_severity"]
    assert by_severity["CRITICAL"]["rug_mints"] == 1
    assert by_severity["CRITICAL"]["rug_rate"] == 1.0
    assert by_severity["UNVERIFIED"]["not_rug_mints"] == 1
    assert by_severity["CLEAR"]["mints_labeled"] == 0
    assert by_severity["CLEAR"]["sample_status"] == "INSUFFICIENT_SAMPLE"
    assert report["interpretation"].startswith("Severity cohorts are descriptive")


def test_filter_metrics_accept_logger_decision_records_and_count_data_gaps():
    filter_events = [
        {
            "agent": "FILTER",
            "mint": "MintGap",
            "decision_status": "REVIEW",
            "security_assessment": {
                "severity": "UNVERIFIED",
                "reason_codes": ["RPC_HOLDER_DATA_UNAVAILABLE"],
                "verification_gap_codes": ["RPC_HOLDER_DATA_UNAVAILABLE"],
            },
        },
        {
            "agent": "FILTER",
            "mint": "MintClear",
            "decision_status": "PASSED",
            "security_assessment": {
                "severity": "CLEAR",
                "reason_codes": [],
                "verification_gap_codes": [],
            },
        },
    ]
    outcomes = {
        "labels": [
            {"mint": "MintGap", "label_status": "LABELED", "label": "RUG"},
            {
                "mint": "MintClear",
                "label_status": "INSUFFICIENT_24H_COVERAGE",
                "label": None,
            },
        ]
    }

    report = bi_filter_metrics.build_report(filter_events, outcomes)
    assert report["summary"]["status_counts"] == {
        "REVIEW": 1,
        "PASSED": 1,
    }
    assert report["summary"]["missing_data_mints"] == 1
    assert report["summary"]["missing_data_code_counts"] == {
        "RPC_HOLDER_DATA_UNAVAILABLE": 1
    }
    assert report["rug_outcomes_by_filter_severity"]["UNVERIFIED"]["rug_rate"] == 1.0
    assert report["cohort_basis"].startswith("first FILTER evaluation")


def test_filter_bi_ignores_duplicate_mints_and_unlabeled_outcomes():
    results = [
        {
            "mint": "MintA",
            "status": "PASSED",
            "security_assessment": {"severity": "CLEAR"},
        },
        {
            "mint": "MintA",
            "status": "REVIEW",
            "security_assessment": {"severity": "UNVERIFIED"},
        },
    ]
    labels = {
        "labels": [
            {"mint": "MintA", "label_status": "INSUFFICIENT_24H_COVERAGE", "label": None}
        ]
    }

    report = bi_filter_metrics.build_report(results, labels)

    assert report["summary"]["unique_mints"] == 1
    assert report["summary"]["labeled_mints"] == 0
    assert report["rug_outcomes_by_filter_severity"]["CLEAR"]["rug_rate"] is None
