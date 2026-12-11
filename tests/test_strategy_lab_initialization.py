from agents import strategy_lab


def test_initialize_strategy_lab_persists_baseline(tmp_path):
    path = tmp_path / "strategy_lab.json"

    result = strategy_lab.initialize_strategy_lab(path)

    assert path.is_file()
    assert result["schema_version"] == strategy_lab.SCHEMA_VERSION
    assert result["active_version"] == 0
    assert result["active_profile"] == strategy_lab.BASELINE_PROFILE
    assert result["challengers"] == []
    assert len(result["history"]) == 1
    assert result["history"][0]["action"] == "baseline"

    loaded = strategy_lab.load_strategy_lab(path)
    assert loaded == result


def test_initialize_strategy_lab_never_replaces_existing_state(tmp_path):
    path = tmp_path / "strategy_lab.json"

    strategy_lab.initialize_strategy_lab(path)

    proposal = strategy_lab.propose_challenger(
        path,
        {
            "scout.strategies.EARLY-STAGE.min_liquidity_usd": 25000.0
        },
        "Challenger que debe conservarse.",
    )

    original_bytes = path.read_bytes()

    result = strategy_lab.initialize_strategy_lab(path)

    assert path.read_bytes() == original_bytes
    assert result["active_version"] == 0
    assert len(result["challengers"]) == 1
    assert result["challengers"][0]["challenger_id"] == (
        proposal["challenger_id"]
    )
    assert result["challengers"][0]["status"] == "PENDING"
