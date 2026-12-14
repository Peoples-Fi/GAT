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
