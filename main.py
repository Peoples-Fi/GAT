import asyncio
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from agents import scout
from agents import filter as filter_agent
from agents import analyst
from agents import risk
from agents import executor
from agents import paper_trader
from agents import logger
from agents import listener
from agents import bi_market_data
from agents import bi_outcome_labels
from agents import bi_filter_metrics
from agents import bi_wallet_intelligence
from agents import bi_model_trainer
from agents import bi_discovery_reweighting
from agents import bi_listener_incubator
from agents import bi_postmortem
from agents import bi_grok_permanence
from agents import wallet_intelligence
from agents import opportunity_ranker
from agents.llm.director import GrokDirector
from config import settings
from ops.wallet_intelligence_preflight import build_preflight_report



def _refresh_phase1_measurements():
    """Refresh observational BI artifacts without changing pipeline decisions."""
    results = {}
    try:
        results["outcome_labels"] = bi_outcome_labels.main()
    except Exception as exc:
        results["outcome_labels"] = {
            "status": "ERROR",
            "error_type": type(exc).__name__,
        }
        print(f"[BI][OUTCOME_LABELS] Refresh failed: {type(exc).__name__}")

    try:
        results["filter_metrics"] = bi_filter_metrics.main()
    except Exception as exc:
        results["filter_metrics"] = {
            "status": "ERROR",
            "error_type": type(exc).__name__,
        }
        print(f"[BI][FILTER_METRICS] Refresh failed: {type(exc).__name__}")

    try:
        results["model_training"] = bi_model_trainer.main()
    except Exception as exc:
        results["model_training"] = {
            "status": "ERROR",
            "error_type": type(exc).__name__,
        }
        print(f"[BI][MODEL] Refresh failed: {type(exc).__name__}")

    try:
        results["discovery_reweighting"] = bi_discovery_reweighting.main()
    except Exception as exc:
        results["discovery_reweighting"] = {
            "status": "ERROR",
            "error_type": type(exc).__name__,
        }
        print(f"[BI][DISCOVERY_REVIEW] Refresh failed: {type(exc).__name__}")

    return results


def _refresh_phase3_measurements():
    """Refresh closed-trade and Grok-value BI without touching operational policy."""
    results = {}
    try:
        results["paper_postmortem"] = bi_postmortem.main()
    except Exception as exc:
        results["paper_postmortem"] = {
            "status": "ERROR",
            "error_type": type(exc).__name__,
        }
        print(f"[BI][POSTMORTEM] Refresh failed: {type(exc).__name__}")

    try:
        results["grok_permanence"] = bi_grok_permanence.main()
    except Exception as exc:
        results["grok_permanence"] = {
            "status": "ERROR",
            "error_type": type(exc).__name__,
        }
        print(f"[BI][GROK_PERMANENCE] Refresh failed: {type(exc).__name__}")

    return results


def main(listener_tokens=None):
    """Run one cycle; open PAPER positions remain manageable without Grok."""
    started_at = datetime.now(timezone.utc).isoformat()

    try:
        scout_event_path = Path(scout.SCOUT_EVALUATIONS_FILE)
        scout_event_offset = (
            scout_event_path.stat().st_size if scout_event_path.exists() else 0
        )
    except OSError:
        scout_event_offset = 0

    names = (
        "SCOUT", "FILTER", "ANALYST", "GROK_DIRECTOR",
        "OPPORTUNITY_RANKER", "RISK", "EXECUTOR", "PAPER_TRADER",
    )
    cycle = {
        "cycle_id": str(uuid4()),
        "started_at": started_at,
        "scout_evaluations_offset": scout_event_offset,
        "pipeline_status": "RUNNING",
        "failed_agent": None,
        "error": None,
        "new_entries_allowed": False,
        "agents": [{"agent": name, "status": "PENDING"} for name in names],
    }
    agent_states = {item["agent"]: item for item in cycle["agents"]}
    paper_attempted = False

    print("=" * 60)
    print("GAT | GROK AUTONOMOUS TRADER")
    print(f"Cycle ID: {cycle['cycle_id']}")
    print("Trading execution: DISABLED")
    print("=" * 60)

    def run_stage(name, function, *args, **kwargs):
        state = agent_states[name]
        state["status"] = "RUNNING"
        print(f"\n[{names.index(name) + 1}/8] Starting {name}...")
        result = function(*args, **kwargs)
        if (
            name == "PAPER_TRADER"
            and isinstance(result, dict)
            and result.get("status") == "DISABLED"
        ):
            state["status"] = "DISABLED"
        else:
            state["status"] = "COMPLETED"
        return result

    def manage_open_positions_only(reason):
        """Run deterministic exits with fresh quotes and categorically no entries."""
        nonlocal paper_attempted
        paper_attempted = True
        cycle["new_entries_allowed"] = False
        cycle["paper_management_mode"] = "EXITS_ONLY"
        cycle["paper_management_reason"] = reason

        try:
            result = paper_trader.main(
                cycle_id=cycle["cycle_id"],
                grok_result=None,
                manage_exits_only=True,
            )
        except Exception as paper_error:
            agent_states["PAPER_TRADER"]["status"] = "FAILED"
            cycle["paper_management_error"] = type(paper_error).__name__
            print(
                "[PAPER] Independent exit management failed: "
                f"{type(paper_error).__name__}"
            )
            return

        cycle["paper_trader"] = (
            result if isinstance(result, dict) else {"status": "UNKNOWN"}
        )
        agent_states["PAPER_TRADER"]["status"] = (
            "DISABLED"
            if isinstance(result, dict) and result.get("status") == "DISABLED"
            else "COMPLETED"
        )

    try:
        run_stage(
            "SCOUT",
            scout.main,
            **({"listener_tokens": listener_tokens} if listener_tokens is not None else {}),
        )
        run_stage("FILTER", filter_agent.main)
        run_stage("ANALYST", analyst.main)

        grok_state = agent_states["GROK_DIRECTOR"]
        grok_state["status"] = "RUNNING"
        print("\n[4/8] Starting GROK_DIRECTOR...")
        grok_result = None
        grok_error = None

        try:
            candidate_result = GrokDirector.run_cycle(
                cycle_id=cycle["cycle_id"],
                scout_evaluations_offset=scout_event_offset,
            )
            valid_result = (
                isinstance(candidate_result, dict)
                and candidate_result.get("status") == "COMPLETED"
                and candidate_result.get("cycle_id") == cycle["cycle_id"]
                and isinstance(candidate_result.get("portfolio_directive"), dict)
                and isinstance(candidate_result.get("candidates"), list)
                and len(candidate_result["candidates"])
                == candidate_result.get("candidate_count")
            )
            if valid_result:
                grok_result = candidate_result
                grok_state["status"] = "COMPLETED"
                cycle["grok_director"] = {
                    "status": "COMPLETED",
                    "candidate_count": candidate_result["candidate_count"],
                    "requests_made": candidate_result.get("requests_made", 0),
                    "portfolio_directive": candidate_result["portfolio_directive"],
                    "usage": candidate_result.get("usage", {}),
                    "usage_cost_usd": candidate_result.get("usage_cost_usd"),
                    "cost_reporting_status": candidate_result.get("cost_reporting_status"),
                    "prefilter": candidate_result.get("prefilter"),
                }
            else:
                grok_error = (
                    candidate_result.get("error_type", candidate_result.get("status", "GROK_INCOMPLETE"))
                    if isinstance(candidate_result, dict)
                    else "GROK_INVALID_RESPONSE"
                )
        except Exception as error:
            grok_error = type(error).__name__

        if grok_error is not None:
            grok_state["status"] = "FAILED"
            cycle["failed_agent"] = "GROK_DIRECTOR"
            cycle["error"] = f"GROK_UNAVAILABLE: {grok_error}"
            cycle["grok_director"] = {
                "status": "UNAVAILABLE",
                "error_type": grok_error,
                "new_entries_allowed": False,
            }
            for name in ("OPPORTUNITY_RANKER", "RISK", "EXECUTOR"):
                agent_states[name]["status"] = "SKIPPED_GROK_UNAVAILABLE"

            print(
                "[GAT] Grok unavailable: no new entries. "
                "Existing PAPER positions will still be managed."
            )
            manage_open_positions_only("GROK_UNAVAILABLE")
            cycle["pipeline_status"] = "DEGRADED"
        else:
            rank_summary = run_stage(
                "OPPORTUNITY_RANKER",
                opportunity_ranker.main,
                cycle_id=cycle["cycle_id"],
            )
            cycle["opportunity_ranker"] = (
                rank_summary
                if isinstance(rank_summary, dict)
                else {"status": "COMPLETED"}
            )
            run_stage("RISK", risk.main)
            run_stage("EXECUTOR", executor.main)

            paper_attempted = True
            paper_result = run_stage(
                "PAPER_TRADER",
                paper_trader.main,
                cycle_id=cycle["cycle_id"],
                grok_result=grok_result,
            )
            cycle["paper_trader"] = (
                paper_result if isinstance(paper_result, dict) else {"status": "UNKNOWN"}
            )
            cycle["new_entries_allowed"] = bool(
                isinstance(paper_result, dict)
                and paper_result.get("status") == "ACTIVE"
                and grok_result.get("status") == "COMPLETED"
                and paper_result.get("entries_opened")
            )
            cycle["pipeline_status"] = "COMPLETED"

    except Exception as error:
        failed_name = next(
            (
                item["agent"] for item in cycle["agents"]
                if item["status"] == "RUNNING"
            ),
            "UNKNOWN",
        )
        cycle["pipeline_status"] = "FAILED"
        cycle["failed_agent"] = failed_name
        cycle["error"] = f"{type(error).__name__}: {error}"
        agent_states[failed_name]["status"] = "FAILED"
        print(f"\nPIPELINE FAILED: {failed_name}")

        if not paper_attempted:
            manage_open_positions_only("UPSTREAM_PIPELINE_FAILURE")

        try:
            logger.main(cycle)
        except Exception as logger_error:
            print(f"LOGGER ALSO FAILED: {type(logger_error).__name__}")
        cycle["phase1_measurements"] = _refresh_phase1_measurements()
        cycle["phase3_measurements"] = _refresh_phase3_measurements()
        raise

    print("\n[LOGGER] Persisting cycle...")
    logger.main(cycle)
    cycle["phase1_measurements"] = _refresh_phase1_measurements()
    cycle["phase3_measurements"] = _refresh_phase3_measurements()
    print("\n" + "=" * 60)
    print(f"GAT | PIPELINE {cycle['pipeline_status']}")
    if cycle["pipeline_status"] == "DEGRADED":
        print("New entries: DISABLED")
    print(f"Cycle ID: {cycle['cycle_id']}")
    print("Trading execution: DISABLED")
    print("=" * 60)
    return cycle


async def run_service(
    cycle_interval_seconds=None,
    batch_window_seconds=None,
    event_queue_size=None,
    max_batch_size=None,
    max_cycles=None,
):
    """Run the pipeline while the Solana Listener remains connected.

    When configured, new mint events trigger an early pipeline cycle after
    a short batching window. Otherwise Listener events are observation-only
    and the pipeline runs on its periodic schedule. The bounded event queue
    applies backpressure only when events are forwarded to the pipeline.
    """
    import asyncio
    import math

    cycle_interval_seconds = (
        settings.GAT_CYCLE_INTERVAL_SECONDS
        if cycle_interval_seconds is None
        else cycle_interval_seconds
    )

    batch_window_seconds = (
        settings.GAT_LISTENER_BATCH_WINDOW_SECONDS
        if batch_window_seconds is None
        else batch_window_seconds
    )

    bi_market_data_interval_seconds = (
        settings.BI_MARKET_DATA_INTERVAL_SECONDS
    )
    wallet_intelligence_interval_seconds = (
        settings.GAT_WALLET_INTELLIGENCE_INTERVAL_SECONDS
    )

    event_queue_size = (
        settings.GAT_LISTENER_EVENT_QUEUE_SIZE
        if event_queue_size is None
        else event_queue_size
    )

    max_batch_size = (
        settings.GAT_LISTENER_MAX_BATCH_SIZE
        if max_batch_size is None
        else max_batch_size
    )

    worker_count = settings.GAT_LISTENER_WORKER_COUNT
    listener_enabled = settings.GAT_LISTENER_ENABLED
    listener_feeds_pipeline = settings.GAT_LISTENER_FEEDS_PIPELINE

    for name, value in (
        ("cycle_interval_seconds", cycle_interval_seconds),
        ("batch_window_seconds", batch_window_seconds),
        (
            "bi_market_data_interval_seconds",
            bi_market_data_interval_seconds,
        ),
        (
            "wallet_intelligence_interval_seconds",
            wallet_intelligence_interval_seconds,
        ),
    ):
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or value <= 0
        ):
            raise ValueError(f"{name} debe ser un número positivo.")

    for name, value in (
        ("event_queue_size", event_queue_size),
        ("max_batch_size", max_batch_size),
        ("worker_count", worker_count),
    ):
        if (
            not isinstance(value, int)
            or isinstance(value, bool)
            or value < 1
        ):
            raise ValueError(f"{name} debe ser un entero positivo.")

    if max_cycles is not None and (
        not isinstance(max_cycles, int)
        or isinstance(max_cycles, bool)
        or max_cycles < 1
    ):
        raise ValueError("max_cycles debe ser un entero positivo.")

    if listener_enabled:
        if not settings.SOLANA_RPC_URL:
            raise RuntimeError(
                "SOLANA_RPC_URL no está configurada. "
                "El Listener necesita RPC para resolver los mints."
            )

        # Solo validar el endpoint cuando el Listener esté habilitado.
        listener.resolve_websocket_endpoint(
            rpc_url=settings.SOLANA_RPC_URL,
            ws_url=settings.SOLANA_WS_URL or None,
        )

    event_queue = asyncio.Queue(maxsize=event_queue_size)

    async def on_mint(record):
        if not isinstance(record, dict):
            return

        mint = record.get("mint")

        if not isinstance(mint, str) or not mint.strip():
            return

        # Registro separado y observacional; un fallo BI nunca bloquea SCOUT
        # ni descarta el evento del pipeline.
        if (
            listener_enabled
            and settings.BI_LISTENER_INCUBATOR_ENABLED
        ):
            try:
                await asyncio.to_thread(
                    bi_listener_incubator.register_launch, record
                )
            except Exception as exc:
                print(
                    "[BI][INCUBATOR] Registration failed; "
                    f"error_type={type(exc).__name__}"
                )

        # In observation-only mode, the incubator owns the event. Do not
        # enqueue it, wake the pipeline, or apply queue backpressure.
        if not listener_feeds_pipeline:
            return

        # Si la cola está llena, esperamos. No descartamos el evento.
        await event_queue.put(record)

    listener_task = None

    if listener_enabled:
        listener_task = asyncio.create_task(
            listener.run_listener(
                on_mint=on_mint,
                rpc_url=settings.SOLANA_RPC_URL,
                ws_url=settings.SOLANA_WS_URL or None,
                queue_size=event_queue_size,
                worker_count=worker_count,
            ),
            name="gat-continuous-solana-listener",
        )

    def ensure_listener_running():
        if listener_task is None:
            return

        if not listener_task.done():
            return

        if listener_task.cancelled():
            raise RuntimeError("El Listener fue cancelado inesperadamente.")

        error = listener_task.exception()

        if error is not None:
            raise RuntimeError(
                "El Listener terminó debido a un error."
            ) from error

        raise RuntimeError(
            "El Listener terminó inesperadamente."
        )

    async def execute_cycle(batch):
        # El pipeline síncrono se ejecuta en un hilo para no bloquear
        # la recepción de eventos WebSocket.
        pipeline_task = asyncio.create_task(
            asyncio.to_thread(main, listener_tokens=batch)
        )

        try:
            await asyncio.shield(pipeline_task)
        except asyncio.CancelledError:
            # Evita dejar un ciclo de escritura ejecutándose en segundo plano.
            await pipeline_task
            raise

    async def run_bi_market_data_worker():
        """Recolecta OHLCV fuera del pipeline y sin solapar consultas."""
        while True:
            await asyncio.sleep(bi_market_data_interval_seconds)

            collection_task = asyncio.create_task(
                asyncio.to_thread(
                    bi_market_data.collect_pending_market_data
                ),
                name="gat-bi-market-data-collection",
            )

            try:
                result = await asyncio.shield(collection_task)

            except asyncio.CancelledError:
                # asyncio.to_thread no detiene el hilo al cancelar su tarea.
                # Esperamos su terminación para evitar escrituras pendientes.
                try:
                    await collection_task
                except Exception:
                    pass
                raise

            except Exception as exc:
                # No imprimir mensajes del proveedor ni posibles URLs internas.
                print(
                    "[BI] Collection failed; "
                    f"error_type={type(exc).__name__}"
                )
                continue

            if not isinstance(result, dict):
                print("[BI] Collection returned an invalid result.")
                continue

            print(
                "[BI] Collection completed: "
                f"status={result.get('status', 'UNKNOWN')}, "
                f"tokens_checked={result.get('tokens_checked', 0)}, "
                f"requests_used={result.get('requests_used', 0)}, "
                f"candles_added={result.get('candles_added', 0)}"
            )

            # Wallet signal evaluation is local/read-only and runs only after
            # a wallet report exists; it never blocks the main pipeline.
            if Path(settings.WALLET_INTELLIGENCE_OUTPUT).exists():
                wallet_evaluation_task = asyncio.create_task(
                    asyncio.to_thread(
                        bi_wallet_intelligence.generate_wallet_signal_report
                    ),
                    name="gat-bi-wallet-signal-evaluation",
                )
                try:
                    wallet_bi = await asyncio.shield(wallet_evaluation_task)
                except asyncio.CancelledError:
                    # Wait for the non-cancellable thread before shutdown.
                    try:
                        await wallet_evaluation_task
                    except Exception:
                        pass
                    raise
                except Exception as exc:
                    print(
                        "[BI][WALLET] Evaluation failed; "
                        f"error_type={type(exc).__name__}"
                    )
                else:
                    if isinstance(wallet_bi, dict):
                        summary = wallet_bi.get("summary", {})
                        print(
                            "[BI][WALLET] Signal evaluation: "
                            f"status={wallet_bi.get('status', 'UNKNOWN')}, "
                            f"tokens={summary.get('tokens_total', 0)}, "
                            f"with_market_anchor="
                            f"{summary.get('tokens_with_market_anchor', 0)}"
                        )

    bi_worker_task = None
    incubator_worker_task = None
    wallet_intelligence_worker_task = None

    async def run_listener_incubator_worker():
        """Collect incubator checkpoints without launching a GAT pipeline cycle."""
        interval = settings.BI_LISTENER_INCUBATOR_INTERVAL_SECONDS
        while True:
            await asyncio.sleep(interval)
            collection_task = asyncio.create_task(
                asyncio.to_thread(
                    bi_listener_incubator.collect_due_from_scout
                ),
                name="gat-bi-listener-incubator-collection",
            )
            try:
                result = await asyncio.shield(collection_task)
            except asyncio.CancelledError:
                try:
                    await collection_task
                except Exception:
                    pass
                raise
            except Exception as exc:
                print(
                    "[BI][INCUBATOR] Collection failed; "
                    f"error_type={type(exc).__name__}"
                )
                continue
            if isinstance(result, dict):
                print(
                    "[BI][INCUBATOR] Collection completed: "
                    f"status={result.get('status', 'UNKNOWN')}, "
                    f"checkpoints_saved={result.get('checkpoints_saved', 0)}, "
                    f"requests_estimate={result.get('requests_used_estimate', 0)}"
                )
    wallet_worker_activation_checked = False
    completed_cycles = 0

    async def run_wallet_intelligence_worker():
        """Collect wallet evidence independently from the trading pipeline."""
        while True:
            collection_task = asyncio.create_task(
                asyncio.to_thread(
                    wallet_intelligence.collect_pending_wallet_intelligence
                ),
                name="gat-wallet-intelligence-collection",
            )
            try:
                result = await asyncio.shield(collection_task)
            except asyncio.CancelledError:
                try:
                    await collection_task
                except Exception:
                    pass
                raise
            except Exception as exc:
                print(
                    "[WALLET] Collection failed; "
                    f"error_type={type(exc).__name__}"
                )
            else:
                if not isinstance(result, dict):
                    print("[WALLET] Collection returned an invalid result.")
                else:
                    print(
                        "[WALLET] Collection completed: "
                        f"status={result.get('status', 'UNKNOWN')}, "
                        f"tokens_checked={result.get('tokens_checked', 0)}, "
                        f"requests_used={result.get('requests_used', 0)}, "
                        f"credits_estimated={result.get('credits_estimated', 0)}"
                    )
            await asyncio.sleep(wallet_intelligence_interval_seconds)
    loop = asyncio.get_running_loop()
    last_cycle_at = loop.time()
    first_cycle = True

    print("=" * 60)
    print("GAT | CONTINUOUS SERVICE")
    print(
        f"Listener: {'ACTIVE' if listener_enabled else 'DISABLED'}"
    )
    if listener_enabled:
        print(
            "Listener pipeline: "
            f"{'CONNECTED' if listener_feeds_pipeline else 'OBSERVATION_ONLY'}"
        )
    print(
        f"Periodic cycle: {cycle_interval_seconds:g} seconds"
    )
    if listener_enabled:
        print(
            f"Listener batch window: {batch_window_seconds:g} seconds"
        )
    else:
        print("Discovery: PERIODIC SCOUT")
    print("Trading execution: DISABLED")
    print("=" * 60)

    try:
        # Dar oportunidad al Listener de iniciar antes del primer ciclo.
        await asyncio.sleep(0)

        while True:
            ensure_listener_running()
            batch = []

            if first_cycle:
                # Primer ciclo inmediato. Se incluyen eventos que hayan
                # llegado durante el arranque.
                first_cycle = False

                while len(batch) < max_batch_size:
                    try:
                        batch.append(event_queue.get_nowait())
                    except asyncio.QueueEmpty:
                        break

            else:
                # Esperar un evento nuevo o el vencimiento del ciclo
                # periódico. Se comprueba el Listener como máximo cada
                # segundo para detectar fallos sin esperar todo el intervalo.
                next_periodic_cycle = (
                    last_cycle_at + cycle_interval_seconds
                )

                if listener_enabled and not listener_feeds_pipeline:
                    # Observation-only Listener: never wait for its events.
                    # Execute this service cycle only at the periodic deadline.
                    remaining = next_periodic_cycle - loop.time()
                    if remaining > 0:
                        await asyncio.sleep(remaining)
                else:
                    while not batch and listener_enabled:
                        ensure_listener_running()

                        remaining = next_periodic_cycle - loop.time()

                        if remaining <= 0:
                            break

                        try:
                            event = await asyncio.wait_for(
                                event_queue.get(),
                                timeout=min(remaining, 1.0),
                            )
                        except asyncio.TimeoutError:
                            continue

                        batch = [event]

                        # Agrupar eventos cercanos para reducir ciclos repetidos.
                        deadline = loop.time() + batch_window_seconds

                        while len(batch) < max_batch_size:
                            ensure_listener_running()

                            remaining_batch = deadline - loop.time()

                            if remaining_batch <= 0:
                                break

                            try:
                                event = await asyncio.wait_for(
                                    event_queue.get(),
                                    timeout=remaining_batch,
                                )
                            except asyncio.TimeoutError:
                                break

                            batch.append(event)

                    if not listener_enabled:
                        remaining = next_periodic_cycle - loop.time()
                        if remaining > 0:
                            await asyncio.sleep(remaining)

            ensure_listener_running()

            print(
                f"\n[SERVICE] Starting pipeline cycle "
                f"{completed_cycles + 1}; "
                f"Listener mints: {len(batch)}"
            )

            await execute_cycle(batch)

            completed_cycles += 1
            last_cycle_at = loop.time()

            # BI es independiente: se inicia después del primer ciclo
            # y nunca se espera desde el pipeline operativo.
            if (
                bi_worker_task is None
                and settings.BI_MARKET_DATA_ENABLED
                and (
                    max_cycles is None
                    or completed_cycles < max_cycles
                )
            ):
                bi_worker_task = asyncio.create_task(
                    run_bi_market_data_worker(),
                    name="gat-bi-market-data-worker",
                )
                print(
                    "[BI] Background worker started: "
                    f"interval={bi_market_data_interval_seconds:g}s"
                )

            # The incubator is an independent, opt-in read-only observer.
            if (
                incubator_worker_task is None
                and listener_enabled
                and settings.BI_LISTENER_INCUBATOR_ENABLED
                and (
                    max_cycles is None
                    or completed_cycles < max_cycles
                )
            ):
                incubator_worker_task = asyncio.create_task(
                    run_listener_incubator_worker(),
                    name="gat-bi-listener-incubator-worker",
                )
                print(
                    "[BI][INCUBATOR] Background worker started: "
                    f"interval={settings.BI_LISTENER_INCUBATOR_INTERVAL_SECONDS:g}s"
                )

            # Wallet research is opt-in and fail-closed behind a local preflight.
            if (
                not wallet_worker_activation_checked
                and settings.GAT_WALLET_INTELLIGENCE_ENABLED
                and (
                    max_cycles is None
                    or completed_cycles < max_cycles
                )
            ):
                wallet_worker_activation_checked = True
                try:
                    wallet_preflight = build_preflight_report()
                except Exception as exc:
                    wallet_preflight = {
                        "activation_allowed": False,
                        "activation_blocker": (
                            f"PREFLIGHT_ERROR_{type(exc).__name__}"
                        ),
                    }

                if wallet_preflight.get("activation_allowed") is True:
                    wallet_intelligence_worker_task = asyncio.create_task(
                        run_wallet_intelligence_worker(),
                        name="gat-wallet-intelligence-worker",
                    )
                    print(
                        "[WALLET] Background worker started: "
                        f"interval={wallet_intelligence_interval_seconds:g}s"
                    )
                else:
                    blocker = (
                        wallet_preflight.get("activation_blocker")
                        or "CONFIGURATION_INVALID"
                    )
                    print(
                        "[WALLET] Background worker blocked: "
                        f"activation_blocker={blocker}"
                    )

            if (
                max_cycles is not None
                and completed_cycles >= max_cycles
            ):
                break

    finally:
        if wallet_intelligence_worker_task is not None:
            wallet_intelligence_worker_task.cancel()
            await asyncio.gather(
                wallet_intelligence_worker_task,
                return_exceptions=True,
            )
            print("[WALLET] Background worker shutdown complete.")

        if incubator_worker_task is not None:
            incubator_worker_task.cancel()
            await asyncio.gather(
                incubator_worker_task,
                return_exceptions=True,
            )
            print("[BI][INCUBATOR] Background worker shutdown complete.")

        if bi_worker_task is not None:
            bi_worker_task.cancel()
            await asyncio.gather(
                bi_worker_task,
                return_exceptions=True,
            )
            print("[BI] Background worker shutdown complete.")

        if listener_task is not None:
            listener_task.cancel()
            await asyncio.gather(
                listener_task,
                return_exceptions=True,
            )
            print("[SERVICE] Listener shutdown complete.")
        else:
            print("[SERVICE] Listener shutdown skipped (disabled).")

    print("[SERVICE] Continuous service stopped.")
    return completed_cycles


if __name__ == "__main__":
    asyncio.run(run_service())
