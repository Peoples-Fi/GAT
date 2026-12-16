import pytest
import main


@pytest.fixture(autouse=True)
def disable_phase1_artifact_writes(monkeypatch):
    monkeypatch.setattr(main.settings, "BI_OUTCOME_LABELS_ENABLED", False)
    monkeypatch.setattr(main.settings, "BI_FILTER_METRICS_ENABLED", False)
    monkeypatch.setattr(main.settings, "BI_MODEL_TRAINING_ENABLED", False)
    monkeypatch.setattr(main.settings, "BI_DISCOVERY_REWEIGHTING_ENABLED", False)
    monkeypatch.setattr(main.settings, "GAT_GROK_POSTMORTEM_ENABLED", False)


def _stub_grok_director(monkeypatch, calls=None, status="COMPLETED"):
    def run(cycle_id=None, scout_evaluations_offset=0):
        if calls is not None:
            calls.append("grok_director")
        return {
            "status": status,
            "cycle_id": cycle_id,
            "candidate_count": 0,
            "candidates": [],
            "portfolio_directive": {
                "capital_posture": "DEFENSIVE",
                "risk_budget_multiplier": 0.5,
                "max_open_positions": 1,
                "max_total_exposure_pct": 10.0,
                "max_daily_loss_pct": 1.0,
                "rationale": "Test directive",
                "security_alerts": [],
            } if status == "COMPLETED" else None,
        }

    monkeypatch.setattr(main.GrokDirector, "run_cycle", run)


def test_pipeline_executes_agents_in_order(monkeypatch):
    calls = []
    _stub_grok_director(monkeypatch, calls=calls)

    for name in (
        "scout", "filter_agent", "analyst", "opportunity_ranker",
        "risk", "executor", "paper_trader",
    ):
        monkeypatch.setattr(
            getattr(main, name),
            "main",
            lambda name=name, **kwargs: calls.append(name),
        )

    monkeypatch.setattr(
        main.logger,
        "main",
        lambda *args, **kwargs: calls.append("logger"),
    )
    monkeypatch.setattr(
        main.bi_outcome_labels,
        "main",
        lambda: calls.append("labels") or {"status": "COMPLETED"},
    )
    monkeypatch.setattr(
        main.bi_filter_metrics,
        "main",
        lambda: calls.append("filter_metrics") or {"status": "COMPLETED"},
    )
    monkeypatch.setattr(
        main.bi_model_trainer,
        "main",
        lambda: calls.append("model_training") or {"status": "WAITING_FOR_INDEPENDENT_SAMPLE"},
    )
    monkeypatch.setattr(
        main.bi_discovery_reweighting,
        "main",
        lambda: calls.append("discovery_reweighting") or {"status": "COMPLETED"},
    )

    monkeypatch.setattr(
        main.bi_postmortem,
        "main",
        lambda: calls.append("postmortem") or {"status": "COMPLETED"},
    )
    monkeypatch.setattr(
        main.bi_grok_permanence,
        "main",
        lambda: calls.append("grok_permanence") or {"status": "COMPLETED"},
    )

    main.main()

    assert calls == [
        "scout",
        "filter_agent",
        "analyst",
        "grok_director",
        "opportunity_ranker",
        "risk",
        "executor",
        "paper_trader",
        "logger",
        "labels",
        "filter_metrics",
        "model_training",
        "discovery_reweighting",
        "postmortem",
        "grok_permanence",
    ]


def test_phase1_measurements_are_independent_and_fail_isolated(monkeypatch):
    calls = []

    monkeypatch.setattr(
        main.bi_outcome_labels,
        "main",
        lambda: calls.append("labels") or {"status": "COMPLETED"},
    )

    def fail_filter_metrics():
        calls.append("filter_metrics")
        raise RuntimeError("Synthetic metrics failure")

    monkeypatch.setattr(
        main.bi_filter_metrics,
        "main",
        fail_filter_metrics,
    )

    result = main._refresh_phase1_measurements()

    assert calls == ["labels", "filter_metrics"]
    assert result["outcome_labels"]["status"] == "COMPLETED"
    assert result["filter_metrics"] == {
        "status": "ERROR",
        "error_type": "RuntimeError",
    }


def test_phase2_measurements_are_fail_isolated(monkeypatch):
    calls = []

    monkeypatch.setattr(
        main.bi_outcome_labels,
        "main",
        lambda: calls.append("labels") or {"status": "COMPLETED"},
    )
    monkeypatch.setattr(
        main.bi_filter_metrics,
        "main",
        lambda: calls.append("filter") or {"status": "COMPLETED"},
    )

    def fail_model():
        calls.append("model")
        raise RuntimeError("model failure")

    monkeypatch.setattr(main.bi_model_trainer, "main", fail_model)
    monkeypatch.setattr(
        main.bi_discovery_reweighting,
        "main",
        lambda: calls.append("reweighting") or {"status": "COMPLETED"},
    )

    result = main._refresh_phase1_measurements()

    assert calls == ["labels", "filter", "model", "reweighting"]
    assert result["model_training"] == {
        "status": "ERROR", "error_type": "RuntimeError"
    }
    assert result["discovery_reweighting"]["status"] == "COMPLETED"


def test_phase3_measurements_are_independent_and_fail_isolated(monkeypatch):
    calls = []

    def fail_postmortem():
        calls.append("postmortem")
        raise RuntimeError("postmortem failure")

    monkeypatch.setattr(main.bi_postmortem, "main", fail_postmortem)
    monkeypatch.setattr(
        main.bi_grok_permanence,
        "main",
        lambda: calls.append("permanence") or {"status": "COMPLETED"},
    )

    result = main._refresh_phase3_measurements()

    assert calls == ["postmortem", "permanence"]
    assert result["paper_postmortem"] == {
        "status": "ERROR", "error_type": "RuntimeError"
    }
    assert result["grok_permanence"]["status"] == "COMPLETED"


def test_pipeline_stops_after_agent_failure(monkeypatch):
    calls = []

    def fail_scout():
        calls.append("scout")
        raise RuntimeError("Simulated SCOUT failure")

    monkeypatch.setattr(main.scout, "main", fail_scout)

    for name in (
        "filter_agent", "analyst", "opportunity_ranker",
        "risk", "executor", "paper_trader"
    ):
        monkeypatch.setattr(
            getattr(main, name),
            "main",
            lambda name=name, **kwargs: calls.append(name),
        )

    monkeypatch.setattr(
        main.logger,
        "main",
        lambda *args, **kwargs: calls.append("logger"),
    )

    try:
        main.main()
    except RuntimeError:
        pass

    assert calls == ["scout", "paper_trader", "logger"]


def test_pipeline_records_cycle_and_agent_states(monkeypatch):
    logged_cycles = []
    _stub_grok_director(monkeypatch)

    for name in (
        "scout", "filter_agent", "analyst", "opportunity_ranker",
        "risk", "executor", "paper_trader",
    ):
        monkeypatch.setattr(
            getattr(main, name),
            "main",
            lambda *args, **kwargs: None,
        )

    monkeypatch.setattr(
        main.logger,
        "main",
        lambda cycle=None: logged_cycles.append(cycle),
    )

    result = main.main()

    assert result["cycle_id"]
    assert result["pipeline_status"] == "COMPLETED"
    assert result["failed_agent"] is None
    assert len(result["agents"]) == 8
    assert all(
        agent["status"] == "COMPLETED"
        for agent in result["agents"]
    )
    assert logged_cycles[0]["cycle_id"] == result["cycle_id"]


def test_pipeline_records_failed_agent(monkeypatch):
    logged_cycles = []

    def fail_scout():
        raise RuntimeError("Simulated SCOUT failure")

    monkeypatch.setattr(main.scout, "main", fail_scout)

    for name in (
        "filter_agent", "analyst", "opportunity_ranker",
        "risk", "executor", "paper_trader"
    ):
        monkeypatch.setattr(
            getattr(main, name),
            "main",
            lambda *args, **kwargs: None,
        )

    monkeypatch.setattr(
        main.logger,
        "main",
        lambda cycle=None: logged_cycles.append(cycle),
    )

    try:
        main.main()
    except RuntimeError:
        pass
    else:
        raise AssertionError("Expected SCOUT failure")

    cycle = logged_cycles[0]

    assert cycle["pipeline_status"] == "FAILED"
    assert cycle["failed_agent"] == "SCOUT"
    assert cycle["agents"][0]["status"] == "FAILED"
    assert all(
        agent["status"] == "PENDING"
        for agent in cycle["agents"][1:-1]
    )
    assert cycle["agents"][-1]["status"] == "COMPLETED"
    assert cycle["paper_management_mode"] == "EXITS_ONLY"
    assert cycle["new_entries_allowed"] is False
    assert "Simulated SCOUT failure" in cycle["error"]

def test_pipeline_passes_listener_mints_to_scout(monkeypatch):
    _stub_grok_director(monkeypatch)
    received = []
    events = [
        {
            "mint": "ListenerMint123",
            "signature": "TestSignature123",
            "program_id": "TokenProgram",
        }
    ]

    monkeypatch.setattr(
        main.scout,
        "main",
        lambda listener_tokens=None: received.extend(
            listener_tokens or []
        ),
    )

    for name in (
        "filter_agent", "analyst", "opportunity_ranker",
        "risk", "executor", "paper_trader"
    ):
        monkeypatch.setattr(
            getattr(main, name),
            "main",
            lambda *args, **kwargs: None,
        )

    monkeypatch.setattr(
        main.logger,
        "main",
        lambda *args, **kwargs: None,
    )

    result = main.main(listener_tokens=events)

    assert received == events
    assert result["pipeline_status"] == "COMPLETED"

def test_run_service_delivers_listener_events_and_stops(monkeypatch):
    import asyncio
    monkeypatch.setattr(main.settings, "GAT_LISTENER_ENABLED", True)
    monkeypatch.setattr(main.settings, "GAT_LISTENER_FEEDS_PIPELINE", True)

    received_batches = []
    listener_stopped = []

    event = {
        "mint": "ContinuousListenerMint123",
        "signature": "ContinuousSignature123",
        "program_id": "TokenProgram",
    }

    async def fake_listener(on_mint, **kwargs):
        try:
            await on_mint(event)
            await asyncio.Event().wait()
        finally:
            listener_stopped.append(True)

    def fake_pipeline(listener_tokens=None):
        received_batches.append(listener_tokens or [])

    monkeypatch.setattr(
        main.listener,
        "resolve_websocket_endpoint",
        lambda **kwargs: "wss://example.invalid",
    )

    monkeypatch.setattr(
        main.listener,
        "run_listener",
        fake_listener,
    )

    monkeypatch.setattr(
        main.settings,
        "SOLANA_RPC_URL",
        "https://rpc.example.invalid",
    )

    monkeypatch.setattr(
        main.settings,
        "SOLANA_WS_URL",
        "wss://example.invalid",
    )

    monkeypatch.setattr(main, "main", fake_pipeline)

    result = asyncio.run(
        main.run_service(max_cycles=1)
    )

    assert result == 1
    assert received_batches == [[event]]
    assert listener_stopped == [True]


def test_run_service_observation_only_listener_registers_without_pipeline_cycles(
    monkeypatch,
):
    import asyncio

    event = {
        "mint": "IncubatorOnlyMint123",
        "signature": "IncubatorOnlySignature123",
        "program_id": "LaunchpadProgram",
    }
    registered = []
    received_batches = []
    listener_stopped = []

    monkeypatch.setattr(main.settings, "GAT_LISTENER_ENABLED", True)
    monkeypatch.setattr(main.settings, "GAT_LISTENER_FEEDS_PIPELINE", False)
    monkeypatch.setattr(main.settings, "BI_LISTENER_INCUBATOR_ENABLED", True)
    monkeypatch.setattr(
        main.settings, "BI_LISTENER_INCUBATOR_INTERVAL_SECONDS", 60.0
    )
    monkeypatch.setattr(main.settings, "BI_MARKET_DATA_ENABLED", False)
    monkeypatch.setattr(main.settings, "GAT_WALLET_INTELLIGENCE_ENABLED", False)
    monkeypatch.setattr(
        main.listener,
        "resolve_websocket_endpoint",
        lambda **kwargs: "wss://example.invalid",
    )
    monkeypatch.setattr(
        main.settings, "SOLANA_RPC_URL", "https://rpc.example.invalid"
    )
    monkeypatch.setattr(main.settings, "SOLANA_WS_URL", "wss://example.invalid")
    monkeypatch.setattr(
        main.bi_listener_incubator,
        "register_launch",
        lambda record: registered.append(record) or {"status": "REGISTERED"},
    )

    async def fake_listener(on_mint, **kwargs):
        try:
            await on_mint(event)
            await asyncio.Event().wait()
        finally:
            listener_stopped.append(True)

    def fake_pipeline(listener_tokens=None):
        received_batches.append(listener_tokens or [])

    monkeypatch.setattr(main.listener, "run_listener", fake_listener)
    monkeypatch.setattr(main, "main", fake_pipeline)

    result = asyncio.run(
        main.run_service(cycle_interval_seconds=0.001, max_cycles=2)
    )

    assert result == 2
    assert registered == [event]
    # The service runs its two scheduled cycles, but the Listener event
    # neither enters the queue nor triggers an additional pipeline cycle.
    assert received_batches == [[], []]
    assert listener_stopped == [True]


def test_run_service_bi_worker_does_not_block_pipeline_and_waits_on_shutdown(
    monkeypatch,
):
    import asyncio
    import threading
    import time

    received_batches = []
    collector_started = threading.Event()
    collector_finished = threading.Event()
    second_cycle_during_collection = []

    async def fake_listener(on_mint, **kwargs):
        await asyncio.Event().wait()

    def fake_pipeline(listener_tokens=None):
        received_batches.append(listener_tokens or [])

        if len(received_batches) == 2:
            second_cycle_during_collection.append(
                collector_started.is_set()
                and not collector_finished.is_set()
            )

    def fake_collect():
        collector_started.set()
        time.sleep(0.08)
        collector_finished.set()
        return {
            "status": "OK",
            "tokens_checked": 2,
            "requests_used": 1,
            "candles_added": 10,
        }

    monkeypatch.setattr(
        main.listener,
        "resolve_websocket_endpoint",
        lambda **kwargs: "wss://example.invalid",
    )
    monkeypatch.setattr(main.listener, "run_listener", fake_listener)
    monkeypatch.setattr(
        main.settings, "SOLANA_RPC_URL", "https://rpc.example.invalid"
    )
    monkeypatch.setattr(
        main.settings, "SOLANA_WS_URL", "wss://example.invalid"
    )
    monkeypatch.setattr(
        main.settings, "BI_MARKET_DATA_ENABLED", True
    )
    monkeypatch.setattr(
        main.settings, "BI_MARKET_DATA_INTERVAL_SECONDS", 0.001
    )
    monkeypatch.setattr(
        main.bi_market_data,
        "collect_pending_market_data",
        fake_collect,
    )
    monkeypatch.setattr(main, "main", fake_pipeline)

    result = asyncio.run(
        main.run_service(
            cycle_interval_seconds=0.01,
            max_cycles=2,
        )
    )

    assert result == 2
    assert len(received_batches) == 2
    assert second_cycle_during_collection == [True]
    # El cierre espera al hilo de recolección antes de finalizar.
    assert collector_finished.is_set()


def test_run_service_refreshes_wallet_signal_bi_after_market_collection(
    monkeypatch, tmp_path,
):
    import asyncio
    import threading
    import time

    received_batches = []
    analysis_started = threading.Event()
    analysis_finished = threading.Event()
    pipeline_overlap = []

    wallet_report = tmp_path / "wallet_intelligence_report.json"
    wallet_report.write_text("{}", encoding="utf-8")

    async def fake_listener(on_mint, **kwargs):
        await asyncio.Event().wait()

    def fake_pipeline(listener_tokens=None):
        received_batches.append(listener_tokens or [])
        if len(received_batches) == 2:
            pipeline_overlap.append(
                analysis_started.is_set() and not analysis_finished.is_set()
            )

    def fake_collect():
        return {
            "status": "OK",
            "tokens_checked": 1,
            "requests_used": 1,
            "candles_added": 5,
        }

    def fake_generate():
        analysis_started.set()
        time.sleep(0.05)
        analysis_finished.set()
        return {
            "status": "COMPLETED",
            "summary": {
                "tokens_total": 1,
                "tokens_with_market_anchor": 1,
            },
        }

    monkeypatch.setattr(main.listener, "run_listener", fake_listener)
    monkeypatch.setattr(main.settings, "GAT_LISTENER_ENABLED", False)
    monkeypatch.setattr(main.settings, "BI_MARKET_DATA_ENABLED", True)
    monkeypatch.setattr(main.settings, "BI_MARKET_DATA_INTERVAL_SECONDS", 0.001)
    monkeypatch.setattr(
        main.settings, "WALLET_INTELLIGENCE_OUTPUT", wallet_report
    )
    monkeypatch.setattr(
        main.bi_market_data, "collect_pending_market_data", fake_collect
    )
    monkeypatch.setattr(
        main.bi_wallet_intelligence,
        "generate_wallet_signal_report",
        fake_generate,
    )
    monkeypatch.setattr(main, "main", fake_pipeline)

    result = asyncio.run(
        main.run_service(cycle_interval_seconds=0.01, max_cycles=2)
    )

    assert result == 2
    assert len(received_batches) == 2
    assert analysis_started.is_set()
    assert analysis_finished.is_set()
    assert pipeline_overlap == [True]


def test_run_service_bi_worker_errors_do_not_stop_pipeline(monkeypatch):
    import asyncio

    received_batches = []

    async def fake_listener(on_mint, **kwargs):
        await asyncio.Event().wait()

    def fake_pipeline(listener_tokens=None):
        received_batches.append(listener_tokens or [])

    def failing_collector():
        raise RuntimeError("Simulated BI provider failure")

    monkeypatch.setattr(
        main.listener,
        "resolve_websocket_endpoint",
        lambda **kwargs: "wss://example.invalid",
    )
    monkeypatch.setattr(main.listener, "run_listener", fake_listener)
    monkeypatch.setattr(
        main.settings, "SOLANA_RPC_URL", "https://rpc.example.invalid"
    )
    monkeypatch.setattr(
        main.settings, "SOLANA_WS_URL", "wss://example.invalid"
    )
    monkeypatch.setattr(
        main.settings, "BI_MARKET_DATA_ENABLED", True
    )
    monkeypatch.setattr(
        main.settings, "BI_MARKET_DATA_INTERVAL_SECONDS", 0.001
    )
    monkeypatch.setattr(
        main.bi_market_data,
        "collect_pending_market_data",
        failing_collector,
    )
    monkeypatch.setattr(main, "main", fake_pipeline)

    result = asyncio.run(
        main.run_service(
            cycle_interval_seconds=0.01,
            max_cycles=2,
        )
    )

    assert result == 2
    assert len(received_batches) == 2


def test_run_service_does_not_start_bi_worker_when_disabled(monkeypatch):
    import asyncio

    received_batches = []
    collector_calls = []

    async def fake_listener(on_mint, **kwargs):
        await asyncio.Event().wait()

    def fake_pipeline(listener_tokens=None):
        received_batches.append(listener_tokens or [])

    def fake_collect():
        collector_calls.append(True)
        return {"status": "OK"}

    monkeypatch.setattr(
        main.listener,
        "resolve_websocket_endpoint",
        lambda **kwargs: "wss://example.invalid",
    )
    monkeypatch.setattr(main.listener, "run_listener", fake_listener)
    monkeypatch.setattr(
        main.settings, "SOLANA_RPC_URL", "https://rpc.example.invalid"
    )
    monkeypatch.setattr(
        main.settings, "SOLANA_WS_URL", "wss://example.invalid"
    )
    monkeypatch.setattr(
        main.settings, "BI_MARKET_DATA_ENABLED", False
    )
    monkeypatch.setattr(
        main.bi_market_data,
        "collect_pending_market_data",
        fake_collect,
    )
    monkeypatch.setattr(main, "main", fake_pipeline)

    result = asyncio.run(
        main.run_service(
            cycle_interval_seconds=0.001,
            max_cycles=2,
        )
    )

    assert result == 2
    assert len(received_batches) == 2
    assert collector_calls == []



def test_run_service_bi_collections_never_overlap(monkeypatch):
    import asyncio
    import threading

    received_batches = []
    collector_started = threading.Event()
    release_collector = threading.Event()
    collector_finished = threading.Event()
    lock = threading.Lock()

    state = {
        "calls": 0,
        "active": 0,
        "max_active": 0,
    }

    async def fake_listener(on_mint, **kwargs):
        await asyncio.Event().wait()

    def fake_pipeline(listener_tokens=None):
        received_batches.append(listener_tokens or [])

        if len(received_batches) == 2:
            assert collector_started.wait(timeout=1), (
                "La recolección BI no comenzó durante el segundo ciclo."
            )

        if len(received_batches) == 3:
            release_collector.set()

    def fake_collect():
        with lock:
            state["calls"] += 1
            state["active"] += 1
            state["max_active"] = max(
                state["max_active"],
                state["active"],
            )
            collector_started.set()

        try:
            assert release_collector.wait(timeout=2), (
                "El pipeline no liberó la recolección BI."
            )
            return {
                "status": "OK",
                "tokens_checked": 1,
                "requests_used": 1,
                "candles_added": 1,
            }
        finally:
            with lock:
                state["active"] -= 1
                collector_finished.set()

    monkeypatch.setattr(
        main.listener,
        "resolve_websocket_endpoint",
        lambda **kwargs: "wss://example.invalid",
    )
    monkeypatch.setattr(main.listener, "run_listener", fake_listener)
    monkeypatch.setattr(
        main.settings, "SOLANA_RPC_URL", "https://rpc.example.invalid"
    )
    monkeypatch.setattr(
        main.settings, "SOLANA_WS_URL", "wss://example.invalid"
    )
    monkeypatch.setattr(
        main.settings, "BI_MARKET_DATA_ENABLED", True
    )
    monkeypatch.setattr(
        main.settings, "BI_MARKET_DATA_INTERVAL_SECONDS", 0.001
    )
    monkeypatch.setattr(
        main.bi_market_data,
        "collect_pending_market_data",
        fake_collect,
    )
    monkeypatch.setattr(main, "main", fake_pipeline)

    result = asyncio.run(
        main.run_service(
            cycle_interval_seconds=0.005,
            max_cycles=3,
        )
    )

    assert result == 3
    assert len(received_batches) == 3
    assert collector_started.is_set()
    assert collector_finished.is_set()
    assert state["calls"] == 1
    assert state["active"] == 0
    assert state["max_active"] == 1


@pytest.mark.parametrize(
    "invalid_interval",
    [
        0,
        -1,
        float("nan"),
        float("inf"),
        True,
        "invalid",
    ],
)
def test_run_service_rejects_invalid_bi_interval(
    monkeypatch,
    invalid_interval,
):
    import asyncio

    monkeypatch.setattr(
        main.settings,
        "BI_MARKET_DATA_INTERVAL_SECONDS",
        invalid_interval,
    )
    monkeypatch.setattr(
        main.settings,
        "SOLANA_RPC_URL",
        "",
    )

    def unexpected_listener_start(**kwargs):
        raise AssertionError(
            "El Listener no debe iniciarse con un intervalo BI inválido."
        )

    monkeypatch.setattr(
        main.listener,
        "resolve_websocket_endpoint",
        unexpected_listener_start,
    )

    with pytest.raises(
        ValueError,
        match="bi_market_data_interval_seconds",
    ):
        asyncio.run(main.run_service(max_cycles=1))

def test_run_service_requires_rpc_configuration(monkeypatch):
    import asyncio
    monkeypatch.setattr(main.settings, "GAT_LISTENER_ENABLED", True)

    listener_started = []

    async def fake_listener(**kwargs):
        listener_started.append(True)

    monkeypatch.setattr(
        main.settings,
        "SOLANA_RPC_URL",
        "",
    )

    monkeypatch.setattr(
        main.listener,
        "run_listener",
        fake_listener,
    )

    try:
        asyncio.run(main.run_service(max_cycles=1))
    except RuntimeError as exc:
        assert "SOLANA_RPC_URL" in str(exc)
    else:
        raise AssertionError("Expected missing RPC configuration error")

    assert listener_started == []




def test_pipeline_records_paper_trader_as_disabled(monkeypatch):
    logged_cycles = []
    _stub_grok_director(monkeypatch)

    for name in (
        "scout", "filter_agent", "analyst", "opportunity_ranker",
        "risk", "executor"
    ):
        monkeypatch.setattr(
            getattr(main, name),
            "main",
            lambda *args, **kwargs: None,
        )

    monkeypatch.setattr(
        main.paper_trader,
        "main",
        lambda **kwargs: {
            "status": "DISABLED",
            "live_execution": False,
            "orders_submitted": 0,
        },
    )

    monkeypatch.setattr(
        main.logger,
        "main",
        lambda cycle=None: logged_cycles.append(cycle),
    )

    result = main.main()

    paper_state = next(
        item for item in result["agents"]
        if item["agent"] == "PAPER_TRADER"
    )

    assert result["pipeline_status"] == "COMPLETED"
    assert paper_state["status"] == "DISABLED"
    assert len(result["agents"]) == 8
    assert logged_cycles[0]["cycle_id"] == result["cycle_id"]


def test_run_service_skips_listener_when_disabled(monkeypatch):
    import asyncio

    monkeypatch.setattr(main.settings, "GAT_LISTENER_ENABLED", False)
    monkeypatch.setattr(main.settings, "BI_MARKET_DATA_ENABLED", False)

    listener_calls = []
    received_batches = []

    async def forbidden_listener(**kwargs):
        listener_calls.append(kwargs)
        raise AssertionError("Listener no debe iniciarse")

    def fake_pipeline(listener_tokens=None):
        received_batches.append(listener_tokens)

    monkeypatch.setattr(main.listener, "run_listener", forbidden_listener)
    monkeypatch.setattr(main, "main", fake_pipeline)

    result = asyncio.run(main.run_service(max_cycles=1))

    assert result == 1
    assert listener_calls == []
    assert received_batches == [[]]



def test_pipeline_stops_when_ranker_fails_before_risk(monkeypatch):
    calls = []
    _stub_grok_director(monkeypatch, calls=calls)

    for name in ("scout", "filter_agent", "analyst", "risk", "executor", "paper_trader"):
        monkeypatch.setattr(
            getattr(main, name),
            "main",
            lambda name=name, **kwargs: calls.append(name),
        )

    def fail_ranker(**kwargs):
        calls.append("opportunity_ranker")
        raise RuntimeError("Simulated ranker failure")

    monkeypatch.setattr(main.opportunity_ranker, "main", fail_ranker)
    logged = []
    monkeypatch.setattr(
        main.logger,
        "main",
        lambda cycle=None: logged.append(cycle),
    )

    with pytest.raises(RuntimeError, match="Simulated ranker failure"):
        main.main()

    assert calls == [
        "scout", "filter_agent", "analyst", "grok_director",
        "opportunity_ranker", "paper_trader",
    ]
    assert logged[0]["failed_agent"] == "OPPORTUNITY_RANKER"
    assert logged[0]["agents"][4]["status"] == "FAILED"
    assert logged[0]["agents"][5]["status"] == "PENDING"
    assert logged[0]["agents"][7]["status"] == "COMPLETED"
    assert logged[0]["paper_management_mode"] == "EXITS_ONLY"




def test_pipeline_fails_closed_when_grok_director_is_unavailable(monkeypatch):
    calls = []
    for name in ("scout", "filter_agent", "analyst", "opportunity_ranker", "risk", "executor", "paper_trader"):
        monkeypatch.setattr(
            getattr(main, name),
            "main",
            lambda name=name, **kwargs: calls.append(name),
        )

    _stub_grok_director(monkeypatch, calls=calls, status="REQUEST_ERROR")
    logged = []
    monkeypatch.setattr(
        main.logger,
        "main",
        lambda cycle=None: logged.append(cycle),
    )

    cycle = main.main()

    assert calls == [
        "scout", "filter_agent", "analyst", "grok_director", "paper_trader",
    ]
    assert cycle["pipeline_status"] == "DEGRADED"
    assert cycle["new_entries_allowed"] is False
    assert cycle["failed_agent"] == "GROK_DIRECTOR"
    assert cycle["agents"][3]["status"] == "FAILED"
    assert all(
        item["status"] == "SKIPPED_GROK_UNAVAILABLE"
        for item in cycle["agents"][4:7]
    )
    assert cycle["agents"][7]["status"] == "COMPLETED"
    assert cycle["paper_management_mode"] == "EXITS_ONLY"
    assert logged[0]["cycle_id"] == cycle["cycle_id"]


def test_default_settings_keep_grok_paper_and_live_safe():
    assert main.settings.GAT_GROK_DIRECTOR_ENABLED is False
    assert main.settings.PAPER_TRADING_ENABLED is False
    assert main.settings.LIVE_TRADING_ENABLED is False


def test_grok_disabled_is_a_defined_no_entry_cycle(monkeypatch):
    for name in ("scout", "filter_agent", "analyst"):
        monkeypatch.setattr(
            getattr(main, name), "main", lambda **kwargs: None
        )

    monkeypatch.setattr(main.settings, "GAT_GROK_DIRECTOR_ENABLED", False)
    monkeypatch.setattr(
        main.GrokDirector,
        "run_cycle",
        lambda cycle_id=None, scout_evaluations_offset=0: {
            "status": "DISABLED",
            "cycle_id": cycle_id,
            "error_type": "DIRECTOR_DISABLED",
        },
    )

    paper_calls = []
    monkeypatch.setattr(
        main.paper_trader,
        "main",
        lambda **kwargs: paper_calls.append(kwargs) or {"status": "DISABLED"},
    )
    logged = []
    monkeypatch.setattr(main.logger, "main", lambda cycle=None: logged.append(cycle))

    cycle = main.main()

    assert cycle["pipeline_status"] == "DEGRADED"
    assert cycle["new_entries_allowed"] is False
    assert cycle["grok_director"]["status"] == "UNAVAILABLE"
    assert paper_calls[0]["manage_exits_only"] is True
    assert paper_calls[0]["grok_result"] is None
    assert logged[0]["cycle_id"] == cycle["cycle_id"]


def test_run_service_wallet_worker_is_non_blocking(monkeypatch):
    import asyncio
    import threading
    import time

    received = []
    started = threading.Event()
    finished = threading.Event()
    overlap = []

    async def fake_listener(on_mint, **kwargs):
        await asyncio.Event().wait()

    def fake_pipeline(listener_tokens=None):
        received.append(True)
        if len(received) == 2:
            overlap.append(started.is_set() and not finished.is_set())

    def collect():
        started.set()
        time.sleep(0.08)
        finished.set()
        return {"status": "COMPLETED", "requests_used": 1}

    monkeypatch.setattr(main.listener, "resolve_websocket_endpoint",
                        lambda **kwargs: "wss://example.invalid")
    monkeypatch.setattr(main.listener, "run_listener", fake_listener)
    monkeypatch.setattr(main.settings, "SOLANA_RPC_URL", "https://rpc.example.invalid")
    monkeypatch.setattr(main.settings, "SOLANA_WS_URL", "wss://example.invalid")
    monkeypatch.setattr(main.settings, "GAT_WALLET_INTELLIGENCE_ENABLED", True)
    monkeypatch.setattr(main.settings, "GAT_WALLET_INTELLIGENCE_QUOTA_CONFIRMED", True)
    monkeypatch.setattr(main, "build_preflight_report", lambda: {
        "activation_allowed": True, "activation_blocker": None,
    })
    monkeypatch.setattr(main.settings, "BI_MARKET_DATA_ENABLED", False)
    monkeypatch.setattr(main.settings, "GAT_WALLET_INTELLIGENCE_INTERVAL_SECONDS", 0.001)
    monkeypatch.setattr(main.wallet_intelligence, "collect_pending_wallet_intelligence", collect)
    monkeypatch.setattr(main, "main", fake_pipeline)

    assert asyncio.run(main.run_service(cycle_interval_seconds=0.01, max_cycles=2)) == 2
    assert len(received) == 2
    assert overlap == [True]
    assert finished.is_set()


def test_run_service_does_not_start_wallet_worker_when_disabled(monkeypatch):
    import asyncio

    calls = []

    async def fake_listener(on_mint, **kwargs):
        await asyncio.Event().wait()

    monkeypatch.setattr(main.listener, "resolve_websocket_endpoint",
                        lambda **kwargs: "wss://example.invalid")
    monkeypatch.setattr(main.listener, "run_listener", fake_listener)
    monkeypatch.setattr(main.settings, "SOLANA_RPC_URL", "https://rpc.example.invalid")
    monkeypatch.setattr(main.settings, "SOLANA_WS_URL", "wss://example.invalid")
    monkeypatch.setattr(main.settings, "GAT_WALLET_INTELLIGENCE_ENABLED", False)
    monkeypatch.setattr(main.settings, "BI_MARKET_DATA_ENABLED", False)
    monkeypatch.setattr(
        main.wallet_intelligence, "collect_pending_wallet_intelligence",
        lambda: calls.append(True),
    )
    monkeypatch.setattr(main, "main", lambda listener_tokens=None: None)

    assert asyncio.run(main.run_service(cycle_interval_seconds=0.001, max_cycles=2)) == 2
    assert calls == []



def test_run_service_blocks_wallet_worker_when_quota_is_not_confirmed(
    monkeypatch,
):
    import asyncio

    calls = []
    monkeypatch.setattr(main.settings, "GAT_LISTENER_ENABLED", False)
    monkeypatch.setattr(main.settings, "GAT_WALLET_INTELLIGENCE_ENABLED", True)
    monkeypatch.setattr(
        main.settings, "GAT_WALLET_INTELLIGENCE_QUOTA_CONFIRMED", False
    )
    monkeypatch.setattr(main.settings, "BI_MARKET_DATA_ENABLED", False)
    monkeypatch.setattr(main, "build_preflight_report", lambda: {
        "activation_allowed": False,
        "activation_blocker": "HELIUS_QUOTA_NOT_CONFIRMED",
    })
    monkeypatch.setattr(
        main.wallet_intelligence, "collect_pending_wallet_intelligence",
        lambda: calls.append(True),
    )
    monkeypatch.setattr(main, "main", lambda listener_tokens=None: None)

    result = asyncio.run(
        main.run_service(cycle_interval_seconds=0.001, max_cycles=2)
    )

    assert result == 2
    assert calls == []
