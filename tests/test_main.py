import pytest
import main


@pytest.fixture(autouse=True)
def disable_bi_rug_label_refresh(monkeypatch):
    monkeypatch.setattr(main.settings, "BI_OUTCOME_LABELS_ENABLED", False)
    monkeypatch.setattr(main.settings, "BI_FILTER_METRICS_ENABLED", False)
    monkeypatch.setattr(main.settings, "BI_SIGNAL_MODEL_ENABLED", False)
    monkeypatch.setattr(main.settings, "BI_GROK_VALUE_ENABLED", False)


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
    ]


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
        for agent in cycle["agents"][1:7]
    )
    assert cycle["agents"][7]["status"] == "COMPLETED"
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

def test_run_service_sends_listener_events_to_incubator_not_pipeline(monkeypatch):
    import asyncio

    monkeypatch.setattr(main.settings, "GAT_LISTENER_ENABLED", True)
    monkeypatch.setattr(main.settings, "GAT_LISTENER_INCUBATOR_ENABLED", True)
    monkeypatch.setattr(
        main.settings, "GAT_LISTENER_KNOWN_LAUNCHPAD_PROGRAM_IDS",
        ("KnownLaunchpadProgram",),
    )

    event = {
        "mint": "ContinuousListenerMint123",
        "signature": "ContinuousSignature123",
        "program_id": "TokenProgram",
        "launchpad_program_id": "KnownLaunchpadProgram",
        "launchpad_verified": True,
        "creator_address": "CreatorWalletAddress123456789ABCDEFGH",
    }
    registered = []
    pipeline_batches = []
    listener_stopped = []
    incubator_stopped = []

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

    monkeypatch.setattr(
        main.listener, "resolve_websocket_endpoint",
        lambda **kwargs: "wss://example.invalid",
    )
    monkeypatch.setattr(main.listener, "run_listener", fake_listener)
    monkeypatch.setattr(main.settings, "SOLANA_RPC_URL", "https://rpc.example.invalid")
    monkeypatch.setattr(main.settings, "SOLANA_WS_URL", "wss://example.invalid")
    monkeypatch.setattr(
        main.listener_incubator.ListenerIncubator,
        "register",
        lambda self, record: registered.append(record) or {"status": "QUEUED"},
    )
    monkeypatch.setattr(
        main.listener_incubator.ListenerIncubator,
        "run",
        fake_incubator_run,
    )
    monkeypatch.setattr(
        main, "main",
        lambda listener_tokens=None: pipeline_batches.append(
            listener_tokens or []
        ),
    )

    result = asyncio.run(main.run_service(max_cycles=1))

    assert result == 1
    assert registered == [event]
    assert pipeline_batches == [[]]
    assert listener_stopped == [True]
    assert incubator_stopped == [True]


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
    assert logged[0]["failed_agent"] == "GROK_DIRECTOR"
    assert logged[0]["agents"][3]["status"] == "FAILED"
    assert logged[0]["agents"][4]["status"] == "SKIPPED_GROK_UNAVAILABLE"
    assert logged[0]["agents"][7]["status"] == "COMPLETED"
    assert logged[0]["paper_management_mode"] == "EXITS_ONLY"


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



def test_grok_failure_runs_paper_exits_only_and_skips_new_entries(monkeypatch):
    import main as gat_main

    logged = []
    paper_calls = []

    def grok_down(cycle_id=None, scout_evaluations_offset=0):
        raise RuntimeError("xAI unavailable")

    monkeypatch.setattr(gat_main.GrokDirector, "run_cycle", grok_down)
    for name in ("scout", "filter_agent", "analyst"):
        monkeypatch.setattr(
            getattr(gat_main, name), "main",
            lambda *args, **kwargs: None,
        )
    for name in ("opportunity_ranker", "risk", "executor"):
        monkeypatch.setattr(
            getattr(gat_main, name), "main",
            lambda *args, **kwargs: pytest.fail(
                "No new-entry stage may run after Grok failure"
            ),
        )

    def paper_main(**kwargs):
        paper_calls.append(kwargs)
        return {
            "status": "ACTIVE",
            "entries_opened": [],
            "exits_closed": [{"mint": "ExistingMint", "exit_reason": "STOP_LOSS"}],
            "new_entries_allowed": False,
        }

    monkeypatch.setattr(gat_main.paper_trader, "main", paper_main)
    monkeypatch.setattr(gat_main.logger, "main", lambda cycle: logged.append(cycle))

    cycle = gat_main.main()

    assert cycle["pipeline_status"] == "DEGRADED"
    assert cycle["failed_agent"] == "GROK_DIRECTOR"
    assert cycle["new_entries_allowed"] is False
    assert cycle["paper_trader"]["entries_opened"] == []
    assert len(cycle["paper_trader"]["exits_closed"]) == 1
    assert paper_calls[0]["manage_exits_only"] is True
    assert paper_calls[0]["grok_result"] is None
    assert cycle["agents"][4]["status"] == "SKIPPED_GROK_UNAVAILABLE"
    assert cycle["agents"][5]["status"] == "SKIPPED_GROK_UNAVAILABLE"
    assert cycle["agents"][6]["status"] == "SKIPPED_GROK_UNAVAILABLE"
    assert logged[0]["cycle_id"] == cycle["cycle_id"]


def test_grok_disabled_result_is_degraded_not_pipeline_crash(monkeypatch):
    logged = []
    _stub_grok_director(monkeypatch, status="DISABLED")
    for name in ("scout", "filter_agent", "analyst"):
        monkeypatch.setattr(
            getattr(main, name), "main",
            lambda *args, **kwargs: None,
        )
    for name in ("opportunity_ranker", "risk", "executor"):
        monkeypatch.setattr(
            getattr(main, name), "main",
            lambda *args, **kwargs: pytest.fail(
                "Downstream new-entry stages must be skipped"
            ),
        )
    paper_calls = []
    monkeypatch.setattr(
        main.paper_trader, "main",
        lambda **kwargs: paper_calls.append(kwargs) or {"status": "DISABLED"},
    )
    monkeypatch.setattr(main.logger, "main", lambda cycle: logged.append(cycle))

    cycle = main.main()

    assert cycle["pipeline_status"] == "DEGRADED"
    assert cycle["grok_director"]["status"] == "UNAVAILABLE"
    assert paper_calls[0]["manage_exits_only"] is True
    assert logged[0]["new_entries_allowed"] is False



def test_pipeline_refreshes_bi_rug_labels_without_affecting_execution(
    monkeypatch,
):
    _stub_grok_director(monkeypatch)
    monkeypatch.setattr(
        main.bi_outcome_labels,
        "main",
        lambda: {
            "status": "COMPLETED",
            "mints_observed": 12,
            "mints_labeled": 5,
        },
    )
    monkeypatch.setattr(
        main.bi_filter_metrics,
        "main",
        lambda: {
            "status": "COMPLETED",
            "unique_mints": 12,
            "labeled_mints": 5,
        },
    )
    monkeypatch.setattr(
        main.bi_signal_model,
        "main",
        lambda: {
            "status": "INSUFFICIENT_SAMPLE",
            "independent_mints": 12,
            "promotion_eligible": False,
        },
    )
    monkeypatch.setattr(
        main.bi_grok_value,
        "main",
        lambda: {
            "status": "INSUFFICIENT_SAMPLE",
            "independent_mints": 12,
            "net_grok_value_usd": 0.0,
            "recommendation": "OFFLINE_ONLY_INSUFFICIENT_DATA",
        },
    )
    for name in (
        "scout", "filter_agent", "analyst", "opportunity_ranker",
        "risk", "executor", "paper_trader",
    ):
        monkeypatch.setattr(
            getattr(main, name),
            "main",
            lambda *args, **kwargs: None,
        )
    logged = []
    monkeypatch.setattr(
        main.logger, "main", lambda cycle: logged.append(cycle)
    )

    cycle = main.main()

    assert cycle["bi_outcome_labels"]["status"] == "COMPLETED"
    assert cycle["bi_outcome_labels"]["mints_labeled"] == 5
    assert logged[0]["bi_outcome_labels"] == cycle["bi_outcome_labels"]
    assert cycle["bi_filter_metrics"]["status"] == "COMPLETED"
    assert logged[0]["bi_filter_metrics"] == cycle["bi_filter_metrics"]
    assert cycle["bi_signal_model"]["status"] == "INSUFFICIENT_SAMPLE"
    assert cycle["bi_signal_model"]["promotion_eligible"] is False
    assert logged[0]["bi_signal_model"] == cycle["bi_signal_model"]
    assert cycle["bi_grok_value"]["status"] == "INSUFFICIENT_SAMPLE"
    assert cycle["bi_grok_value"]["recommendation"] == "OFFLINE_ONLY_INSUFFICIENT_DATA"
    assert logged[0]["bi_grok_value"] == cycle["bi_grok_value"]
    assert cycle["new_entries_allowed"] is False
