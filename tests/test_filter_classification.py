from agents.filter import classify_security_findings


def test_critical_finding_remains_critical():
    result = classify_security_findings(
        ["Mint authority is still active"],
        ["RPC holder information unavailable"],
    )

    assert result["severity"] == "CRITICAL"
    assert result["verification_complete"] is False


def test_observed_noncritical_warning_is_elevated_not_unknown():
    result = classify_security_findings(
        [],
        ["RugCheck moderate risk score: 25"],
    )

    assert result["severity"] == "ELEVATED"
    assert result["verification_complete"] is True
    assert result["conditional_eligible"] is True
    assert result["elevated_findings"] == [
        "RugCheck moderate risk score: 25"
    ]


def test_missing_verification_is_distinguished_from_elevated_risk():
    result = classify_security_findings(
        [],
        ["RPC holder information unavailable"],
    )

    assert result["severity"] == "UNVERIFIED"
    assert result["verification_complete"] is False
    assert result["verification_gaps"] == [
        "RPC holder information unavailable"
    ]


def test_mixed_warning_and_verification_gap_are_both_preserved():
    result = classify_security_findings(
        [],
        [
            "RugCheck moderate risk score: 25",
            "RPC holder information unavailable",
        ],
    )

    assert result["severity"] == "ELEVATED_AND_UNVERIFIED"
    assert result["verification_complete"] is False
    assert len(result["elevated_findings"]) == 1
    assert len(result["verification_gaps"]) == 1



def test_unrecognized_warning_is_not_conditionally_eligible():
    result = classify_security_findings(
        [],
        ["Creator history: suspicious prior launches"],
    )

    assert result["severity"] == "ELEVATED"
    assert result["verification_complete"] is True
    assert result["conditional_eligible"] is False


def test_holder_concentration_warning_can_be_conditionally_eligible():
    result = classify_security_findings(
        [],
        ["Top 10 holders concentration: 55.0%"],
    )

    assert result["severity"] == "ELEVATED"
    assert result["conditional_eligible"] is True



def test_warning_classification_returns_stable_codes_without_substring_search():
    result = classify_security_findings(
        [],
        [
            "RugCheck moderate risk score: 25",
            "RPC holder information unavailable",
            "Creator history: suspicious prior launches",
        ],
    )

    assert result["severity"] == "ELEVATED_AND_UNVERIFIED"
    assert result["elevated_codes"] == [
        "RUGCHECK_MODERATE_RISK",
        "CREATOR_PRIOR_LAUNCH_RISK",
    ]
    assert result["verification_gap_codes"] == [
        "FILTER_UNCLASSIFIED_WARNING",
    ]
    assert result["reason_codes"] == [
        "RUGCHECK_MODERATE_RISK",
        "CREATOR_PRIOR_LAUNCH_RISK",
        "FILTER_UNCLASSIFIED_WARNING",
    ]


def test_unknown_warning_is_fail_closed_and_explicitly_unclassified():
    result = classify_security_findings(
        [],
        ["A new warning with an unknown format"],
    )

    assert result["severity"] == "UNVERIFIED"
    assert result["verification_complete"] is False
    assert result["reason_codes"] == ["FILTER_UNCLASSIFIED_WARNING"]
    assert result["verification_gap_codes"] == ["FILTER_UNCLASSIFIED_WARNING"]


def test_critical_findings_emit_structured_critical_code():
    result = classify_security_findings(
        ["Mint authority is still active"],
        [],
    )

    assert result["severity"] == "CRITICAL"
    assert result["critical_codes"] == ["FILTER_CRITICAL_FINDING"]
    assert result["reason_codes"] == ["FILTER_CRITICAL_FINDING"]
