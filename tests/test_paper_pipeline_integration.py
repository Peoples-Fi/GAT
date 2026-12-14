
import json
from datetime import datetime, timezone

import pytest
import main as pipeline


@pytest.fixture(autouse=True)
def disable_phase1_artifact_writes(monkeypatch):
    monkeypatch.setattr(pipeline.settings, "BI_OUTCOME_LABELS_ENABLED", False)
    monkeypatch.setattr(pipeline.settings, "BI_FILTER_METRICS_ENABLED", False)

from agents import (
    analyst,
    opportunity_ranker,
    risk,
    executor,
    paper_trader,
    logger,
)


def write_json(path, data):
    path.write_text(
        json.dumps(data, indent=2),
        encoding="utf-8",
    )




def install_fake_grok_director(monkeypatch, pipeline, analyst_file, output_file):
    """Provide deterministic, cycle-local Grok decisions without an API call."""
    def run_cycle(cycle_id=None, scout_evaluations_offset=0):
        try:
            analysts = json.loads(
                analyst_file.read_text(encoding="utf-8")
            )
        except FileNotFoundError:
            analysts = []

        decisions = []
        for item in analysts:
            mint = item.get("mint")
            if not isinstance(mint, str) or not mint:
                continue
            decisions.append({
                "mint": mint,
                "decision": "APPROVE",
                "score": 90,
                "confidence": "high",
                "security_assessment": "CLEAR",
                "risk_multiplier": 1.0,
                "rationale": "Synthetic test approval for downstream integration.",
                "narrative": "Test-only narrative.",
                "catalysts": [],
                "security_concerns": [],
                "required_checks": [],
                "risks": [],
                "evidence_urls": [],
            })

        result = {
            "schema_version": 1,
            "cycle_id": cycle_id,
            "status": "COMPLETED",
            "candidate_count": len(decisions),
            "requests_made": 1,
            "usage": {"input_tokens": 1, "output_tokens": 1},
            "portfolio_directive": {
                "capital_posture": "BALANCED",
                "risk_budget_multiplier": 1.0,
                "max_open_positions": 3,
                "max_total_exposure_pct": 20.0,
                "max_daily_loss_pct": 3.0,
                "rationale": "Synthetic test portfolio directive.",
                "security_alerts": [],
            },
            "candidates": decisions,
        }
        write_json(output_file, result)
        return result

    monkeypatch.setattr(
        pipeline.GrokDirector,
        "run_cycle",
        staticmethod(run_cycle),
    )


def test_real_pipeline_opens_paper_position_in_isolated_directory(
    tmp_path, monkeypatch
):
    mint = "So11111111111111111111111111111111111111112"
    now = datetime.now(timezone.utc)

    scout_file = tmp_path / "scout_candidates.json"
    filter_file = tmp_path / "filter_results.json"
    analyst_file = tmp_path / "analyst_results.json"
    ranked_file = tmp_path / "opportunity_rankings.json"
    risk_file = tmp_path / "risk_results.json"
    execution_file = tmp_path / "execution_results.json"

    state_file = tmp_path / "paper_trading_state.json"
    paper_summary_file = tmp_path / "paper_trading_results.json"
    history_file = tmp_path / "gat_history.jsonl"

    candidate = {
        "strategy": "EARLY-STAGE",
        "score": 85.0,
        "mint": mint,
        "symbol": "PAPERTEST",
        "name": "Paper Pipeline Integration",
        "pair_address": "SyntheticPair",
        "liquidity": 50000.0,
        "market_cap": 150000.0,
        "volume_1h": 60000.0,
        "age_hours": 5.0,
        "price_usd": 1.0,
        "price_observed_at": now.isoformat(),
        "price_timestamp_quality": "PROVIDER",
        "sources": ["ONCHAIN_LISTENER"],
    }

    filter_result = {
        "mint": mint,
        "symbol": "PAPERTEST",
        "status": "PASSED",
        "reasons": [],
        "checks": {},
    }

    # Solo SCOUT y FILTER se sustituyen por archivos sintéticos.
    # ANALYST, RISK, EXECUTOR y PAPER_TRADER son reales.
    def fake_scout():
        write_json(scout_file, [candidate])

    def fake_filter():
        write_json(filter_file, [filter_result])

    monkeypatch.setattr(pipeline.scout, "main", fake_scout)
    monkeypatch.setattr(pipeline.filter_agent, "main", fake_filter)

    # Rutas temporales de ANALYST.
    monkeypatch.setattr(analyst, "SCOUT_INPUT", scout_file)
    monkeypatch.setattr(analyst, "FILTER_INPUT", filter_file)
    monkeypatch.setattr(analyst, "OUTPUT", analyst_file)

    # Ranker y RISK usan únicamente archivos temporales de esta prueba.
    monkeypatch.setattr(opportunity_ranker, "ANALYST_INPUT", analyst_file)
    monkeypatch.setattr(
        opportunity_ranker, "WATCHLIST_INPUT", tmp_path / "scout_watchlist.json"
    )
    monkeypatch.setattr(opportunity_ranker, "OUTPUT", ranked_file)
    grok_file = tmp_path / "grok_director_results.json"
    monkeypatch.setattr(opportunity_ranker, "GROK_DIRECTOR_INPUT", grok_file)
    install_fake_grok_director(
        monkeypatch,
        pipeline,
        analyst_file,
        grok_file,
    )

    monkeypatch.setattr(risk, "INPUT", ranked_file)
    monkeypatch.setattr(risk, "OUTPUT", risk_file)

    # Rutas temporales de EXECUTOR.
    monkeypatch.setattr(executor, "INPUT", risk_file)
    monkeypatch.setattr(executor, "OUTPUT", execution_file)

    # Rutas temporales del motor PAPER.
    monkeypatch.setattr(paper_trader, "INPUT", execution_file)
    monkeypatch.setattr(paper_trader, "STATE_FILE", state_file)
    monkeypatch.setattr(
        paper_trader,
        "OUTPUT_FILE",
        paper_summary_file,
    )

    # Habilitar solamente el entorno ficticio durante esta prueba.
    monkeypatch.setattr(
        paper_trader.settings,
        "PAPER_TRADING_ENABLED",
        True,
    )

    assert executor.LIVE_TRADING_ENABLED is False

    # LOGGER real: inspecciona los seis resultados aislados.
    monkeypatch.setattr(logger, "DATA_DIR", tmp_path)
    monkeypatch.setattr(logger, "OUTPUT", history_file)
    monkeypatch.setattr(
        logger, "DECISIONS_OUTPUT", tmp_path / "pipeline_decisions.jsonl"
    )
    monkeypatch.setattr(
        logger, "SCOUT_EVALUATIONS_FILE", tmp_path / "scout_evaluations.jsonl"
    )
    monkeypatch.setattr(
        pipeline.scout, "SCOUT_EVALUATIONS_FILE",
        tmp_path / "scout_evaluations.jsonl",
    )
    monkeypatch.setattr(logger, "PAPER_OUTPUT", paper_summary_file)

    monkeypatch.setattr(
        logger,
        "AGENT_FILES",
        {
            "SCOUT": scout_file,
            "FILTER": filter_file,
            "ANALYST": analyst_file,
            "OPPORTUNITY_RANKER": ranked_file,
            "RISK": risk_file,
            "EXECUTOR": execution_file,
        },
    )

    result = pipeline.main()

    assert result["pipeline_status"] == "COMPLETED"

    # Verificar estados de los seis agentes del ciclo.
    statuses = {
        item["agent"]: item["status"]
        for item in result["agents"]
    }

    assert statuses == {
        "SCOUT": "COMPLETED",
        "FILTER": "COMPLETED",
        "ANALYST": "COMPLETED",
        "GROK_DIRECTOR": "COMPLETED",
        "OPPORTUNITY_RANKER": "COMPLETED",
        "RISK": "COMPLETED",
        "EXECUTOR": "COMPLETED",
        "PAPER_TRADER": "COMPLETED",
    }

    # Verificar resultados de ANALYST.
    analyst_results = json.loads(
        analyst_file.read_text(encoding="utf-8")
    )

    assert len(analyst_results) == 1
    assert analyst_results[0]["security_approved"] is True
    assert analyst_results[0]["opportunity_score"] >= 60

    # Verificar resultados de RISK.
    risk_results = json.loads(
        risk_file.read_text(encoding="utf-8")
    )

    assert risk_results[0]["risk_status"] == "ELIGIBLE_FOR_SIMULATION"
    assert risk_results[0]["simulation_allowed"] is True

    # Verificar autorización de EXECUTOR.
    execution_results = json.loads(
        execution_file.read_text(encoding="utf-8")
    )

    assert execution_results[0]["simulation_approved"] is True
    assert execution_results[0]["order_submitted"] is False
    assert execution_results[0]["live_execution"] is False

    # Verificar apertura de posición en PAPER_TRADER.
    state = json.loads(
        state_file.read_text(encoding="utf-8")
    )

    summary = json.loads(
        paper_summary_file.read_text(encoding="utf-8")
    )

    assert mint in state["positions"]
    assert len(state["positions"]) == 1

    position = state["positions"][mint]

    assert position["quantity"] > 0
    assert position["entry_fill_price"] > 1.0
    assert position["entry_fee_usd"] > 0
    assert position["risk_budget_usd"] <= 0.40
    assert position["estimated_stop_loss_usd"] <= 0.40 + 1e-9

    assert state["cash_balance"] < 40.0
    assert summary["open_positions"] == 1
    assert len(summary["entries_opened"]) == 1
    assert summary["live_execution"] is False
    assert summary["orders_submitted"] == 0

    # LOGGER debe haber reconocido PAPER_TRADER como activo.
    history = [
        json.loads(line)
        for line in history_file.read_text(encoding="utf-8").splitlines()
    ]

    assert len(history) == 1
    assert history[0]["pipeline_status"] == "COMPLETED"
    assert history[0]["paper_trading_enabled"] is True
    assert history[0]["agents"][-1]["agent"] == "PAPER_TRADER"
    assert history[0]["agents"][-1]["status"] == "OK"

    assert executor.LIVE_TRADING_ENABLED is False
    assert summary["orders_submitted"] == 0



def test_continuous_service_delivers_listener_mint_to_real_scout_and_paper(
    tmp_path, monkeypatch
):
    import asyncio

    import main as pipeline
    from agents import scout
    from agents import filter as filter_agent

    mint = "So11111111111111111111111111111111111111112"
    now = datetime.now(timezone.utc)

    scout_file = tmp_path / "scout_candidates.json"
    history_scout = tmp_path / "scout_history.json"

    filter_file = tmp_path / "filter_results.json"
    analyst_file = tmp_path / "analyst_results.json"
    ranked_file = tmp_path / "opportunity_rankings.json"
    risk_file = tmp_path / "risk_results.json"
    execution_file = tmp_path / "execution_results.json"

    paper_state_file = tmp_path / "paper_trading_state.json"
    paper_summary_file = tmp_path / "paper_trading_results.json"
    logger_file = tmp_path / "gat_history.jsonl"

    event = {
        "mint": mint,
        "signature": "ContinuousPaperTestSignature",
        "program_id": pipeline.listener.TOKEN_PROGRAM,
    }

    pair = {
        "chainId": "solana",
        "baseToken": {
            "address": mint,
            "name": "Continuous Paper Test",
            "symbol": "PAPERTEST",
        },
        "pairAddress": "ContinuousPaperPair",
        "pairCreatedAt": (
            now.timestamp() - 5 * 3600
        ) * 1000,
        "marketCap": 150000,
        "priceUsd": "1.0",
        "priceUpdatedAt": now.isoformat(),
        "liquidity": {"usd": 50000},
        "volume": {"h1": 60000},
        "priceChange": {"h1": 10},
        "txns": {"h1": {"buys": 60, "sells": 40}},
        "dexId": "integration-test",
        "url": "https://example.invalid",
    }

    listener_stopped = []

    # Esta prueba verifica expresamente la integración del Listener.
    monkeypatch.setattr(
        pipeline.settings,
        "GAT_LISTENER_ENABLED",
        True,
    )

    # Servicio: no se realiza ninguna conexión real.
    monkeypatch.setattr(
        pipeline.settings,
        "SOLANA_RPC_URL",
        "https://rpc.example.invalid",
    )
    monkeypatch.setattr(
        pipeline.settings,
        "SOLANA_WS_URL",
        "wss://rpc.example.invalid",
    )
    monkeypatch.setattr(
        pipeline.listener,
        "resolve_websocket_endpoint",
        lambda **kwargs: "wss://rpc.example.invalid",
    )

    async def fake_listener(on_mint, **kwargs):
        try:
            await on_mint(event)
            await asyncio.Event().wait()
        finally:
            listener_stopped.append(True)

    monkeypatch.setattr(
        pipeline.listener,
        "run_listener",
        fake_listener,
    )

    # SCOUT real con descubrimiento y mercado simulados.
    monkeypatch.setattr(scout, "SCOUT_DATA_DIR", tmp_path)
    monkeypatch.setattr(scout, "SCOUT_HISTORY_FILE", history_scout)
    monkeypatch.setattr(scout, "SCOUT_OUTPUT_FILE", scout_file)
    monkeypatch.setattr(
        scout, "SCOUT_WATCHLIST_FILE", tmp_path / "scout_watchlist.json"
    )
    monkeypatch.setattr(
        scout,
        "SCOUT_MARKET_OBSERVATIONS_FILE",
        tmp_path / "market_observations.jsonl",
    )
    monkeypatch.setattr(
        scout,
        "SCOUT_EVALUATIONS_FILE",
        tmp_path / "scout_evaluations.jsonl",
    )
    monkeypatch.setattr(scout, "discover_tokens", lambda: {})
    monkeypatch.setattr(
        scout,
        "fetch_pairs",
        lambda addresses: [pair] if mint in addresses else [],
    )

    # FILTER simulado: no consulta RPC ni RugCheck.
    def fake_filter_main():
        candidates = json.loads(
            scout_file.read_text(encoding="utf-8")
        )

        results = [
            {
                "mint": item["mint"],
                "symbol": item["symbol"],
                "status": "PASSED",
                "reasons": [],
                "checks": {},
            }
            for item in candidates
        ]

        filter_file.write_text(
            json.dumps(results, indent=2),
            encoding="utf-8",
        )

    monkeypatch.setattr(filter_agent, "main", fake_filter_main)

    # ANALYST y RISK reales.
    monkeypatch.setattr(analyst, "SCOUT_INPUT", scout_file)
    monkeypatch.setattr(analyst, "FILTER_INPUT", filter_file)
    monkeypatch.setattr(analyst, "OUTPUT", analyst_file)

    monkeypatch.setattr(opportunity_ranker, "ANALYST_INPUT", analyst_file)
    monkeypatch.setattr(
        opportunity_ranker, "WATCHLIST_INPUT", tmp_path / "scout_watchlist.json"
    )
    monkeypatch.setattr(opportunity_ranker, "OUTPUT", ranked_file)
    grok_file = tmp_path / "grok_director_results.json"
    monkeypatch.setattr(opportunity_ranker, "GROK_DIRECTOR_INPUT", grok_file)
    install_fake_grok_director(
        monkeypatch,
        pipeline,
        analyst_file,
        grok_file,
    )
    monkeypatch.setattr(risk, "INPUT", ranked_file)
    monkeypatch.setattr(risk, "OUTPUT", risk_file)

    # EXECUTOR real.
    monkeypatch.setattr(executor, "INPUT", risk_file)
    monkeypatch.setattr(executor, "OUTPUT", execution_file)

    # PAPER_TRADER real, habilitado solo en esta prueba.
    monkeypatch.setattr(
        pipeline.settings,
        "PAPER_TRADING_ENABLED",
        True,
    )
    monkeypatch.setattr(paper_trader, "INPUT", execution_file)
    monkeypatch.setattr(
        paper_trader,
        "STATE_FILE",
        paper_state_file,
    )
    monkeypatch.setattr(
        paper_trader,
        "OUTPUT_FILE",
        paper_summary_file,
    )

    # LOGGER real y completamente aislado.
    monkeypatch.setattr(logger, "DATA_DIR", tmp_path)
    monkeypatch.setattr(logger, "OUTPUT", logger_file)
    monkeypatch.setattr(
        logger, "DECISIONS_OUTPUT", tmp_path / "pipeline_decisions.jsonl"
    )
    monkeypatch.setattr(
        logger, "SCOUT_EVALUATIONS_FILE", tmp_path / "scout_evaluations.jsonl"
    )
    monkeypatch.setattr(
        pipeline.scout, "SCOUT_EVALUATIONS_FILE",
        tmp_path / "scout_evaluations.jsonl",
    )
    monkeypatch.setattr(
        logger,
        "PAPER_OUTPUT",
        paper_summary_file,
    )
    monkeypatch.setattr(
        logger,
        "AGENT_FILES",
        {
            "SCOUT": scout_file,
            "FILTER": filter_file,
            "ANALYST": analyst_file,
            "OPPORTUNITY_RANKER": ranked_file,
            "RISK": risk_file,
            "EXECUTOR": execution_file,
        },
    )

    assert executor.LIVE_TRADING_ENABLED is False

    cycles = asyncio.run(
        pipeline.run_service(
            cycle_interval_seconds=300,
            batch_window_seconds=0.05,
            event_queue_size=10,
            max_batch_size=10,
            max_cycles=1,
        )
    )

    assert cycles == 1
    assert listener_stopped == [True]

    # Verificar que SCOUT recibió el evento real del servicio simulado.
    scout_candidates = json.loads(
        scout_file.read_text(encoding="utf-8")
    )

    assert len(scout_candidates) == 1
    assert scout_candidates[0]["mint"] == mint
    assert "ONCHAIN_LISTENER" in scout_candidates[0]["sources"]

    # Verificar autorización de seguridad.
    analyst_results = json.loads(
        analyst_file.read_text(encoding="utf-8")
    )
    risk_results = json.loads(
        risk_file.read_text(encoding="utf-8")
    )
    execution_results = json.loads(
        execution_file.read_text(encoding="utf-8")
    )

    assert analyst_results[0]["security_approved"] is True
    assert risk_results[0]["risk_status"] == "ELIGIBLE_FOR_SIMULATION"
    assert execution_results[0]["simulation_approved"] is True

    # Verificar la posición ficticia creada por PAPER real.
    state = json.loads(
        paper_state_file.read_text(encoding="utf-8")
    )
    summary = json.loads(
        paper_summary_file.read_text(encoding="utf-8")
    )

    assert mint in state["positions"]
    assert summary["status"] == "ACTIVE"
    assert summary["open_positions"] == 1
    assert len(summary["entries_opened"]) == 1
    assert summary["cash_balance"] < 40
    assert summary["live_execution"] is False
    assert summary["orders_submitted"] == 0

    position = state["positions"][mint]

    assert position["quantity"] > 0
    assert position["entry_fee_usd"] > 0
    assert position["estimated_stop_loss_usd"] <= 0.40 + 1e-9

    # Verificar que LOGGER registró el ciclo y el simulador.
    log_entries = [
        json.loads(line)
        for line in logger_file.read_text(
            encoding="utf-8"
        ).splitlines()
    ]

    assert len(log_entries) == 1
    assert log_entries[0]["pipeline_status"] == "COMPLETED"
    assert log_entries[0]["paper_trading_enabled"] is True
    assert log_entries[0]["agents"][-1]["agent"] == "PAPER_TRADER"
    assert log_entries[0]["agents"][-1]["status"] == "OK"

    assert executor.LIVE_TRADING_ENABLED is False

def test_actual_paper_main_disabled_does_not_create_state(
    tmp_path, monkeypatch
):
    state_file = tmp_path / "paper_state.json"
    summary_file = tmp_path / "paper_summary.json"

    monkeypatch.setattr(
        paper_trader.settings,
        "PAPER_TRADING_ENABLED",
        False,
    )
    monkeypatch.setattr(
        paper_trader,
        "INPUT",
        tmp_path / "missing_execution_results.json",
    )
    monkeypatch.setattr(paper_trader, "STATE_FILE", state_file)
    monkeypatch.setattr(paper_trader, "OUTPUT_FILE", summary_file)

    result = paper_trader.main()

    assert result["status"] == "DISABLED"
    assert result["live_execution"] is False
    assert result["orders_submitted"] == 0

    assert not state_file.exists()
    assert not summary_file.exists()
