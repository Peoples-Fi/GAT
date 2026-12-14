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
from agents import listener_incubator
from agents import bi_market_data
from agents import bi_outcome_labels
from agents import bi_filter_metrics
from agents import bi_signal_model
from agents import bi_grok_value
from agents import bi_wallet_intelligence
from agents import wallet_intelligence
from agents import opportunity_ranker
from agents.llm.director import GrokDirector
from config import settings
from ops.wallet_intelligence_preflight import build_preflight_report


def main(listener_tokens=None):
    """Run one cycle; open-position management is independent of Grok."""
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
        print(f"\\n[{names.index(name) + 1}/8] Starting {name}...")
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
            if isinstance(result, dict):
                cycle["paper_trader"] = result
            state = agent_states["PAPER_TRADER"]
            state["status"] = (
                "DISABLED"
                if isinstance(result, dict) and result.get("status") == "DISABLED"
                else "COMPLETED"
            )
        except Exception as paper_error:
            agent_states["PAPER_TRADER"]["status"] = "FAILED"
            cycle["paper_management_error"] = type(paper_error).__name__
            print(
                "[PAPER] Independent exit management failed: "
                f"{type(paper_error).__name__}"
            )

    def refresh_bi_outcome_labels():
        try:
            cycle["bi_outcome_labels"] = bi_outcome_labels.main()
        except Exception as label_error:
            cycle["bi_outcome_labels"] = {
                "status": "ERROR",
                "error_type": type(label_error).__name__,
            }
            print(
                "[BI][RUG_LABELS] Refresh failed: "
                f"{type(label_error).__name__}"
            )
        try:
            cycle["bi_filter_metrics"] = bi_filter_metrics.main()
        except Exception as metrics_error:
            cycle["bi_filter_metrics"] = {
                "status": "ERROR",
                "error_type": type(metrics_error).__name__,
            }
            print(
                "[BI][FILTER_METRICS] Refresh failed: "
                f"{type(metrics_error).__name__}"
            )
        try:
            cycle["bi_signal_model"] = bi_signal_model.main()
        except Exception as model_error:
            cycle["bi_signal_model"] = {
                "status": "ERROR",
                "error_type": type(model_error).__name__,
                "promotion_eligible": False,
            }
            print(
                "[BI][SIGNAL_MODEL] Offline training failed: "
                f"{type(model_error).__name__}"
            )
        try:
            cycle["bi_grok_value"] = bi_grok_value.main()
        except Exception as value_error:
            cycle["bi_grok_value"] = {
                "status": "ERROR",
                "error_type": type(value_error).__name__,
                "recommendation": "OFFLINE_ONLY_REVIEW_REQUIRED",
            }
            print(
                "[BI][GROK_VALUE] Monthly review failed: "
                f"{type(value_error).__name__}"
            )

    try:
        run_stage(
            "SCOUT",
            scout.main,
            **({"listener_tokens": listener_tokens} if listener_tokens is not None else {}),
        )
        run_stage("FILTER", filter_agent.main)
        run_stage("ANALYST", analyst.main)

        grok_result = None
        grok_error = None
        try:
            grok_state = agent_states["GROK_DIRECTOR"]
            grok_state["status"] = "RUNNING"
            print("\\n[4/8] Starting GROK_DIRECTOR...")
            grok_result = GrokDirector.run_cycle(
                cycle_id=cycle["cycle_id"],
                scout_evaluations_offset=scout_event_offset,
            )
            if (
                not isinstance(grok_result, dict)
                or grok_result.get("status") != "COMPLETED"
                or grok_result.get("cycle_id") != cycle["cycle_id"]
                or not isinstance(grok_result.get("portfolio_directive"), dict)
                or not isinstance(grok_result.get("candidates"), list)
                or len(grok_result["candidates"]) != grok_result.get("candidate_count")
            ):
                grok_error = (
                    grok_result.get("error_type", "GROK_INCOMPLETE")
                    if isinstance(grok_result, dict)
                    else "GROK_INVALID_RESPONSE"
                )
            else:
                grok_state["status"] = "COMPLETED"
                cycle["grok_director"] = {
                    "status": "COMPLETED",
                    "candidate_count": grok_result["candidate_count"],
                    "requests_made": grok_result.get("requests_made", 0),
                    "portfolio_directive": grok_result["portfolio_directive"],
                    "usage": grok_result.get("usage", {}),
                }
        except Exception as error:
            grok_error = type(error).__name__
            grok_result = None

        if grok_error is not None:
            agent_states["GROK_DIRECTOR"]["status"] = "FAILED"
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
                rank_summary if isinstance(rank_summary, dict)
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
                paper_result if isinstance(paper_result, dict) else {}
            )
            cycle["new_entries_allowed"] = bool(
                isinstance(paper_result, dict)
                and paper_result.get("status") == "ACTIVE"
                and grok_result.get("status") == "COMPLETED"
            )
            cycle["pipeline_status"] = "COMPLETED"

    except Exception as error:
        cycle["pipeline_status"] = "FAILED"
        cycle["failed_agent"] = next(
            (
                item["agent"] for item in cycle["agents"]
                if item["status"] == "RUNNING"
            ),
            "UNKNOWN",
        )
        cycle["error"] = f"{type(error).__name__}: {error}"
        agent_states[cycle["failed_agent"]]["status"] = "FAILED"
        print(f"\\nPIPELINE FAILED: {cycle['failed_agent']}")
        if not paper_attempted:
            manage_open_positions_only("UPSTREAM_PIPELINE_FAILURE")
        refresh_bi_outcome_labels()
        try:
            print("\\n[LOGGER] Persisting failed/degraded cycle...")
            logger.main(cycle)
        except Exception as logger_error:
            print(f"LOGGER ALSO FAILED: {type(logger_error).__name__}")
        raise

    refresh_bi_outcome_labels()
    print("\\n[LOGGER] Persisting cycle...")
    logger.main(cycle)
    print("\\n" + "=" * 60)
    print(f"GAT | PIPELINE {cycle['pipeline_status']}")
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

    New mint events trigger an early pipeline cycle after a short batching
    window. A periodic cycle also runs when no new mint events arrive.
    The bounded event queue applies backpressure instead of dropping events.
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

        # Listener events are incubated only: no full pipeline, no Grok,
        # no RISK/EXECUTOR/PAPER decision is triggered by this callback.
        if not settings.GAT_LISTENER_INCUBATOR_ENABLED:
            return
        await asyncio.to_thread(incubator.register, record)

    listener_task = None
    incubator_task = None
    incubator = listener_incubator.ListenerIncubator()

    if listener_enabled:
        if settings.GAT_LISTENER_INCUBATOR_ENABLED:
            incubator_task = asyncio.create_task(
                incubator.run(),
                name="gat-listener-incubator",
            )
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
    wallet_intelligence_worker_task = None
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
        if incubator_task is not None:
            incubator_task.cancel()
            await asyncio.gather(
                incubator_task,
                return_exceptions=True,
            )
            print("[LISTENER][INCUBATOR] Background worker shutdown complete.")

        if wallet_intelligence_worker_task is not None:
            wallet_intelligence_worker_task.cancel()
            await asyncio.gather(
                wallet_intelligence_worker_task,
                return_exceptions=True,
            )
            print("[WALLET] Background worker shutdown complete.")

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
