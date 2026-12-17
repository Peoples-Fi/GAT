"""Dedicated read-only Solana launch incubator service.

This entrypoint intentionally does not import main.py or any trading agent.
It connects the on-chain Listener directly to the BI launch registry and
collects scheduled market checkpoints only.
"""
import asyncio
import logging
import math
import os


LOGGER = logging.getLogger("gat.bi_listener_incubator_service")


def _validate_configuration(settings):
    enabled_values = {"1", "true", "yes", "on"}
    for variable in (
        "LIVE_TRADING_ENABLED",
        "GAT_LIVE_TRADING_ENABLED",
        "PAPER_TRADING_ENABLED",
        "GAT_PAPER_TRADING_ENABLED",
    ):
        if os.getenv(variable, "false").strip().lower() in enabled_values:
            raise RuntimeError(
                f"{variable} debe permanecer deshabilitado en el incubador."
            )
    if settings.GAT_LISTENER_ENABLED is not True:
        raise RuntimeError("GAT_LISTENER_ENABLED debe estar habilitado.")
    if settings.BI_LISTENER_INCUBATOR_ENABLED is not True:
        raise RuntimeError(
            "GAT_BI_LISTENER_INCUBATOR_ENABLED debe estar habilitado."
        )
    if settings.GAT_LISTENER_FEEDS_PIPELINE is not False:
        raise RuntimeError(
            "El servicio aislado requiere GAT_LISTENER_FEEDS_PIPELINE=false."
        )
    if not isinstance(settings.SOLANA_RPC_URL, str) or not settings.SOLANA_RPC_URL.strip():
        raise RuntimeError("SOLANA_RPC_URL no está configurada.")
    interval = settings.BI_LISTENER_INCUBATOR_INTERVAL_SECONDS
    if (
        isinstance(interval, bool)
        or not isinstance(interval, (int, float))
        or not math.isfinite(interval)
        or interval <= 0
    ):
        raise RuntimeError("El intervalo de incubación debe ser positivo.")
    return interval


async def _collect_worker(incubator, interval, stop_event=None):
    while True:
        if stop_event is None:
            await asyncio.sleep(interval)
        else:
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=interval)
                return
            except asyncio.TimeoutError:
                pass

        collection = asyncio.create_task(
            asyncio.to_thread(incubator.collect_due_from_scout),
            name="gat-bi-incubator-checkpoint-collection",
        )
        try:
            result = await asyncio.shield(collection)
        except asyncio.CancelledError:
            # to_thread cannot stop its worker thread; wait for the bounded
            # provider call to finish before allowing process shutdown.
            try:
                await collection
            except Exception:
                pass
            raise
        except Exception as exc:
            LOGGER.error(
                "Checkpoint collection failed; error_type=%s",
                type(exc).__name__,
            )
            continue

        if isinstance(result, dict):
            LOGGER.info(
                "Checkpoint collection: status=%s launches=%s saved=%s",
                result.get("status", "UNKNOWN"),
                result.get("launches_checked", 0),
                result.get("checkpoints_saved", 0),
            )
        else:
            LOGGER.error("Checkpoint collection returned an invalid result.")


async def run_service(
    *,
    settings_module=None,
    listener_module=None,
    incubator_module=None,
    stop_event=None,
):
    """Run the isolated Listener and checkpoint collector until stopped.

    Dependency injection is provided for deterministic tests. Production
    defaults import only settings, the Listener, and the BI incubator.
    """
    if settings_module is None:
        from config import settings as settings_module
    if listener_module is None:
        from agents import listener as listener_module
    if incubator_module is None:
        from agents import bi_listener_incubator as incubator_module

    interval = _validate_configuration(settings_module)
    listener_module.resolve_websocket_endpoint(
        rpc_url=settings_module.SOLANA_RPC_URL,
        ws_url=settings_module.SOLANA_WS_URL or None,
    )

    async def on_mint(record):
        try:
            result = await asyncio.to_thread(
                incubator_module.register_launch, record
            )
        except Exception as exc:
            LOGGER.error(
                "Launch registration failed; error_type=%s",
                type(exc).__name__,
            )
            return
        if isinstance(result, dict):
            LOGGER.info(
                "Launch registration: status=%s",
                result.get("status", "UNKNOWN"),
            )

    listener_task = asyncio.create_task(
        listener_module.run_listener(
            on_mint=on_mint,
            rpc_url=settings_module.SOLANA_RPC_URL,
            ws_url=settings_module.SOLANA_WS_URL or None,
            queue_size=settings_module.GAT_LISTENER_EVENT_QUEUE_SIZE,
            worker_count=settings_module.GAT_LISTENER_WORKER_COUNT,
        ),
        name="gat-bi-incubator-listener",
    )
    collector_task = asyncio.create_task(
        _collect_worker(incubator_module, interval, stop_event),
        name="gat-bi-incubator-collector",
    )
    stop_task = (
        asyncio.create_task(stop_event.wait(), name="gat-bi-incubator-stop")
        if stop_event is not None else None
    )

    LOGGER.info(
        "Read-only incubator started; pipeline=DISABLED grok=DISABLED trading=DISABLED"
    )

    try:
        watched = {listener_task, collector_task}
        if stop_task is not None:
            watched.add(stop_task)
        done, _ = await asyncio.wait(
            watched,
            return_when=asyncio.FIRST_COMPLETED,
        )
        if stop_task is not None and (stop_task in done or stop_event.is_set()):
            return
        for task in done:
            if task is stop_task:
                continue
            if task.cancelled():
                raise RuntimeError("Un trabajador del incubador fue cancelado.")
            error = task.exception()
            if error is not None:
                raise RuntimeError(
                    "Un trabajador del incubador terminó con error."
                ) from error
        raise RuntimeError("Un trabajador del incubador terminó inesperadamente.")
    finally:
        for task in (stop_task, collector_task, listener_task):
            if task is not None and not task.done():
                task.cancel()
        await asyncio.gather(
            *(task for task in (stop_task, collector_task, listener_task) if task is not None),
            return_exceptions=True,
        )
        LOGGER.info("Read-only incubator stopped.")


def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    asyncio.run(run_service())


if __name__ == "__main__":
    main()
