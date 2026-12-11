from agents import analyst


def make_candidate(**overrides):
    candidate = {
        "strategy": "EARLY-STAGE",
        "score": 80,
        "mint": "MINT_A",
        "symbol": "TEST",
        "liquidity": 30000,
        "volume_1h": 50000,
        "market_cap": 100000,
        "age_hours": 5,
    }
    candidate.update(overrides)
    return candidate


def make_filter_result(mint, status="REVIEW"):
    return {
        "mint": mint,
        "status": status,
        "reasons": ["Test security warning"],
    }


def test_analyze_candidate_preserves_review_status():
    results = analyst.analyze_candidates(
        [make_candidate()],
        [make_filter_result("MINT_A")],
    )

    result = results[0]

    assert result["filter_status"] == "REVIEW"
    assert result["security_approved"] is False
    assert result["trading_allowed"] is False
    assert result["opportunity_score"] is not None


def test_duplicate_symbols_are_matched_by_mint():
    candidates = [
        make_candidate(mint="MINT_A"),
        make_candidate(mint="MINT_B"),
    ]
    filters = [
        make_filter_result("MINT_A", "REVIEW"),
        make_filter_result("MINT_B", "REJECTED"),
    ]

    results = analyst.analyze_candidates(candidates, filters)

    assert len(results) == 2
    assert results[0]["filter_status"] == "REVIEW"
    assert results[1]["filter_status"] == "REJECTED"


def test_passed_is_the_only_approved_status():
    results = analyst.analyze_candidates(
        [make_candidate()],
        [make_filter_result("MINT_A", "PASSED")],
    )

    assert results[0]["security_approved"] is True
    assert results[0]["trading_allowed"] is False


def test_missing_market_data_returns_insufficient_data():
    candidate = make_candidate()
    del candidate["volume_1h"]

    score, reasons = analyst.calculate_opportunity(candidate)

    assert score is None
    assert reasons
    assert analyst.classify_opportunity(score) == "INSUFFICIENT_DATA"


def test_unknown_strategy_returns_no_score():
    candidate = make_candidate(strategy="UNKNOWN")

    score, reasons = analyst.calculate_opportunity(candidate)

    assert score is None
    assert reasons


def test_negative_market_data_returns_no_score():
    candidate = make_candidate(liquidity=-100)

    score, reasons = analyst.calculate_opportunity(candidate)

    assert score is None
    assert reasons


def test_missing_filter_result_is_not_approved():
    results = analyst.analyze_candidates(
        [make_candidate()],
        [],
    )

    assert results[0]["filter_status"] == "NOT_FOUND"
    assert results[0]["security_approved"] is False
    assert results[0]["trading_allowed"] is False


def test_non_finite_market_data_is_rejected():
    invalid_values = [
        ("score", float("nan")),
        ("score", float("inf")),
        ("liquidity", float("inf")),
        ("volume_1h", float("nan")),
        ("market_cap", float("-inf")),
        ("age_hours", float("inf")),
    ]

    for field, value in invalid_values:
        candidate = make_candidate(**{field: value})
        score, reasons = analyst.calculate_opportunity(candidate)

        assert score is None, f"{field} accepted value {value}"
        assert "Non-finite numeric market data" in reasons

def test_main_removes_stale_output_when_input_loading_fails(tmp_path, monkeypatch):
    output = tmp_path / "analyst_results.json"
    output.write_text('[{"stale": true}]', encoding="utf-8")

    monkeypatch.setattr(analyst, "OUTPUT", output)

    def fail_loading(path):
        raise FileNotFoundError("Simulated missing input")

    monkeypatch.setattr(analyst, "load_json", fail_loading)

    import pytest
    with pytest.raises(FileNotFoundError):
        analyst.main()

    assert not output.exists()


def test_main_removes_temporary_file_when_replace_fails(tmp_path, monkeypatch):
    output = tmp_path / "analyst_results.json"
    monkeypatch.setattr(analyst, "OUTPUT", output)
    monkeypatch.setattr(analyst, "load_json", lambda path: [])
    monkeypatch.setattr(analyst, "analyze_candidates", lambda scout, filters: [])

    def fail_replace(self, target):
        raise OSError("Simulated replace failure")

    monkeypatch.setattr(analyst.Path, "replace", fail_replace)

    import pytest
    with pytest.raises(OSError, match="Simulated replace failure"):
        analyst.main()

    assert not output.exists()
    assert not output.with_name(output.name + ".tmp").exists()


def test_analyst_uses_adaptive_weights():
    import copy
    from agents import strategy_lab

    candidate = make_candidate()
    baseline_score, _ = analyst.calculate_opportunity(candidate)

    profile = copy.deepcopy(strategy_lab.BASELINE_PROFILE)
    profile["analyst"]["weights"] = {
        "scout_score": 50.0,
        "liquidity": 15.0,
        "volume": 15.0,
        "market_cap": 10.0,
        "age": 10.0,
    }

    adaptive_score, _ = analyst.calculate_opportunity(candidate, profile)

    assert adaptive_score != baseline_score


def test_analyst_resolves_the_profile_version_from_scout(monkeypatch):
    import copy
    from agents import strategy_lab

    document = strategy_lab.default_document()
    profile_v1 = copy.deepcopy(document["active_profile"])

    profile_v1["analyst"]["weights"] = {
        "scout_score": 50.0,
        "liquidity": 15.0,
        "volume": 15.0,
        "market_cap": 10.0,
        "age": 10.0,
    }

    document["active_version"] = 1
    document["active_profile"] = profile_v1
    document["history"].append({
        "version": 1,
        "profile": profile_v1,
        "source": "test",
        "reason": "Perfil challenger de prueba.",
        "created_at": "2026-12-09T10:00:00+00:00",
        "action": "promote",
        "challenger_id": "test-challenger",
        "comparison_id": "test-comparison",
    })

    monkeypatch.setattr(
        analyst.strategy_lab,
        "load_strategy_lab",
        lambda: document,
    )

    candidates = [
        make_candidate(mint="VERSION_0", strategy_version=0),
        make_candidate(mint="VERSION_1", strategy_version=1),
    ]

    results = analyst.analyze_candidates(candidates, [])

    assert results[0]["strategy_version"] == 0
    assert results[1]["strategy_version"] == 1
    assert (
        results[0]["opportunity_score"]
        != results[1]["opportunity_score"]
    )


def test_unknown_strategy_version_fails_closed():
    result = analyst.analyze_candidates(
        [make_candidate(strategy_version=999)],
        [],
    )[0]

    assert result["strategy_version"] == 999
    assert result["opportunity_score"] is None
    assert result["opportunity_class"] == "INSUFFICIENT_DATA"
    assert result["security_approved"] is False
    assert result["trading_allowed"] is False



def test_only_allowlisted_verified_review_can_be_conditionally_eligible():
    mint = "So11111111111111111111111111111111111111112"
    scout_candidate = {
        "mint": mint,
        "symbol": "TEST",
        "name": "Test Token",
        "strategy": "EARLY-STAGE",
        "strategy_version": 0,
        "score": 80.0,
        "liquidity": 50000.0,
        "volume_1h": 60000.0,
        "market_cap": 150000.0,
        "age_hours": 5.0,
        "price_usd": 0.001,
        "price_observed_at": "2026-12-11T12:00:00+00:00",
        "sources": ["LATEST PROFILES"],
    }
    filter_result = {
        "mint": mint,
        "status": "REVIEW",
        "reasons": ["RugCheck moderate risk score: 25"],
        "security_assessment": {
            "severity": "ELEVATED",
            "verification_complete": True,
            "conditional_eligible": True,
            "critical_findings": [],
            "elevated_findings": ["RugCheck moderate risk score: 25"],
            "verification_gaps": [],
        },
    }

    result = analyst.analyze_candidates(
        [scout_candidate],
        [filter_result],
        profiles_by_version={0: analyst.strategy_lab.BASELINE_PROFILE},
    )[0]

    assert result["filter_status"] == "REVIEW"
    assert result["security_approved"] is False
    assert result["security_conditional"] is True
    assert result["trading_allowed"] is False
