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
