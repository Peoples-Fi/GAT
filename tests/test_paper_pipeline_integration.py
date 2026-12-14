
import json
from datetime import datetime, timezone

import main as pipeline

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



def test_continuous_service_routes_listener_mint_to_incubator_without_pipeline(
    monkeypatch,
):
    import asyncio
    import main as pipeline

    mint = "So11111111111111111111111111111111111111112"
    launchpad = "KnownPumpLaunchpadProgram"
    event = {
        "mint": mint,
        "signature": "ContinuousIncubatorSignature",
        "program_id": pipeline.listener.TOKEN_PROGRAM,
        "launchpad_program_id": launchpad,
        "launchpad_verified": True,
        "creator_address": None,
    }
    registered = []
    cycles = []
    listener_stopped = []
    incubator_stopped = []

    monkeypatch.setattr(pipeline.settings, "GAT_LISTENER_ENABLED", True)
    monkeypatch.setattr(pipeline.settings, "GAT_LISTENER_INCUBATOR_ENABLED", True)
    monkeypatch.setattr(
        pipeline.settings,
        "GAT_LISTENER_KNOWN_LAUNCHPAD_PROGRAM_IDS",
        (launchpad,),
    )
    monkeypatch.setattr(
        pipeline.settings, "SOLANA_RPC_URL",
        "https://rpc.example.invalid",
    )
    monkeypatch.setattr(
        pipeline.settings, "SOLANA_WS_URL",
        "wss://rpc.example.invalid",
    )
    monkeypatch.setattr(
        pipeline.listener, "resolve_websocket_endpoint",
        lambda **kwargs: "wss://rpc.example.invalid",
    )

    async def fake_listener(on_mint, **kwargs):
        try:
            await on_mint(event)
            await asyncio.Event().wait()
        finally:
            listener_stopped.append(True)

    async def fake_incubator_run(self):
        try:
            await asyncio.Event().wait()
        finally:
            incubator_stopped.append(True)

    monkeypatch.setattr(pipeline.listener, "run_listener", fake_listener)
    monkeypatch.setattr(
        pipeline.listener_incubator.ListenerIncubator,
        "register",
        lambda self, record: registered.append(record) or {
            "status": "QUEUED",
            "queued": True,
            "execution_eligible": False,
        },
    )
    monkeypatch.setattr(
        pipeline.listener_incubator.ListenerIncubator,
        "run",
        fake_incubator_run,
    )
    monkeypatch.setattr(
        pipeline, "main",
        lambda listener_tokens=None: cycles.append(listener_tokens or []),
    )

    completed = asyncio.run(
        pipeline.run_service(
            cycle_interval_seconds=300,
            batch_window_seconds=0.05,
            event_queue_size=10,
            max_batch_size=10,
            max_cycles=1,
        )
    )

    assert completed == 1
    assert registered == [event]
    assert cycles == [[]]
    assert listener_stopped == [True]
    assert incubator_stopped == [True]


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
