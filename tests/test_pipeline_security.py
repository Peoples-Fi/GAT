
import json

from agents import (
    filter as filter_agent,
    analyst,
    risk,
    executor,
)


def test_filter_analyst_risk_executor_file_contracts(
    tmp_path, monkeypatch
):
    # Direcciones Solana válidas para probar la validación de RISK.
    mint_passed = "So11111111111111111111111111111111111111112"
    mint_review = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
    mint_rejected = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
    mint_error = "11111111111111111111111111111111"

    for mint in (
        mint_passed,
        mint_review,
        mint_rejected,
        mint_error,
    ):
        assert risk.is_valid_solana_mint(mint)

    scout_file = tmp_path / "scout_candidates.json"
    filter_file = tmp_path / "filter_results.json"
    analyst_file = tmp_path / "analyst_results.json"
    risk_file = tmp_path / "risk_results.json"
    execution_file = tmp_path / "execution_results.json"

    base_candidate = {
        "strategy": "EARLY-STAGE",
        "score": 85.0,
        "name": "Security Integration Test",
        "liquidity": 50000.0,
        "volume_1h": 60000.0,
        "market_cap": 150000.0,
        "age_hours": 5.0,
        "sources": ["ONCHAIN_LISTENER"],
    }

    candidates = [
        {**base_candidate, "mint": mint_passed, "symbol": "PASS"},
        {**base_candidate, "mint": mint_review, "symbol": "REVIEW"},
        {**base_candidate, "mint": mint_rejected, "symbol": "REJECT"},
        {**base_candidate, "mint": mint_error, "symbol": "ERROR"},
    ]

    scout_file.write_text(
        json.dumps(candidates),
        encoding="utf-8",
    )

    statuses = {
        mint_passed: "PASSED",
        mint_review: "REVIEW",
        mint_rejected: "REJECTED",
    }

    def fake_analyze_token(candidate):
        mint = candidate["mint"]

        if mint == mint_error:
            raise RuntimeError("Synthetic analysis failure")

        return {
            "mint": mint,
            "symbol": candidate["symbol"],
            "status": statuses[mint],
            "reasons": [],
        }

    # FILTER real: solo su analizador externo está simulado.
    monkeypatch.setattr(filter_agent, "INPUT_FILE", scout_file)
    monkeypatch.setattr(filter_agent, "OUTPUT_FILE", filter_file)
    monkeypatch.setattr(
        filter_agent,
        "analyze_token",
        fake_analyze_token,
    )
    monkeypatch.setattr(
        filter_agent.time,
        "sleep",
        lambda *args, **kwargs: None,
    )

    # ANALYST real.
    monkeypatch.setattr(analyst, "SCOUT_INPUT", scout_file)
    monkeypatch.setattr(analyst, "FILTER_INPUT", filter_file)
    monkeypatch.setattr(analyst, "OUTPUT", analyst_file)

    # RISK real.
    monkeypatch.setattr(risk, "INPUT", analyst_file)
    monkeypatch.setattr(risk, "OUTPUT", risk_file)

    # EXECUTOR real, sin operaciones reales.
    monkeypatch.setattr(executor, "INPUT", risk_file)
    monkeypatch.setattr(executor, "OUTPUT", execution_file)

    assert executor.LIVE_TRADING_ENABLED is False

    # Ejecutar los cuatro agentes en su orden real.
    filter_agent.main()
    analyst.main()
    risk.main()
    executor.main()

    filter_results = json.loads(
        filter_file.read_text(encoding="utf-8")
    )
    analyst_results = json.loads(
        analyst_file.read_text(encoding="utf-8")
    )
    risk_results = json.loads(
        risk_file.read_text(encoding="utf-8")
    )
    execution_results = json.loads(
        execution_file.read_text(encoding="utf-8")
    )

    assert len(filter_results) == 4
    assert len(analyst_results) == 4
    assert len(risk_results) == 4
    assert len(execution_results) == 4

    by_filter = {item["mint"]: item for item in filter_results}
    by_analyst = {item["mint"]: item for item in analyst_results}
    by_risk = {item["mint"]: item for item in risk_results}
    by_execution = {item["mint"]: item for item in execution_results}

    assert by_filter[mint_passed]["status"] == "PASSED"
    assert by_filter[mint_review]["status"] == "REVIEW"
    assert by_filter[mint_rejected]["status"] == "REJECTED"
    assert by_filter[mint_error]["status"] == "REVIEW"

    # ANALYST debe conservar la decisión de FILTER.
    assert by_analyst[mint_passed]["security_approved"] is True

    for mint in (mint_review, mint_rejected, mint_error):
        assert by_analyst[mint]["security_approved"] is False
        assert by_analyst[mint]["trading_allowed"] is False

    # RISK solo permite simulación con FILTER PASSED.
    assert (
        by_risk[mint_passed]["risk_status"]
        == "ELIGIBLE_FOR_SIMULATION"
    )
    assert by_risk[mint_passed]["simulation_allowed"] is True

    for mint in (mint_review, mint_rejected, mint_error):
        assert by_risk[mint]["risk_status"] == "BLOCKED"
        assert by_risk[mint]["simulation_allowed"] is False

    # EXECUTOR nunca envía órdenes reales.
    assert (
        by_execution[mint_passed]["execution_status"]
        == "SIMULATION_APPROVED"
    )

    for mint in (mint_review, mint_rejected, mint_error):
        assert by_execution[mint]["execution_status"] == "BLOCKED"

    for result in execution_results:
        assert result["live_execution"] is False
        assert result["order_submitted"] is False
        assert result["position_size_usd"] == 0.0

    assert executor.LIVE_TRADING_ENABLED is False
