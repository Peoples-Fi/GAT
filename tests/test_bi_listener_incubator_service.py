import asyncio
from types import SimpleNamespace

import pytest

from ops import bi_listener_incubator_service as service


def valid_settings(**overrides):
    values = {
        "GAT_LISTENER_ENABLED": True,
        "BI_LISTENER_INCUBATOR_ENABLED": True,
        "GAT_LISTENER_FEEDS_PIPELINE": False,
        "SOLANA_RPC_URL": "https://rpc.example.invalid",
        "SOLANA_WS_URL": "",
        "BI_LISTENER_INCUBATOR_INTERVAL_SECONDS": 0.01,
        "GAT_LISTENER_EVENT_QUEUE_SIZE": 20,
        "GAT_LISTENER_WORKER_COUNT": 2,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class FakeListener:
    def __init__(self, stop_event=None, callback_record=None):
        self.stop_event = stop_event
        self.callback_record = callback_record
        self.resolved = False
        self.kwargs = None

    def resolve_websocket_endpoint(self, **kwargs):
        self.resolved = True
        return "wss://rpc.example.invalid"

    async def run_listener(self, **kwargs):
        self.kwargs = kwargs
        if self.callback_record is not None:
            await kwargs["on_mint"](self.callback_record)
            if self.stop_event is not None:
                self.stop_event.set()
                await asyncio.sleep(0.01)
                return
        if self.stop_event is not None:
            await self.stop_event.wait()


class FakeIncubator:
    def __init__(self, stop_event=None):
        self.stop_event = stop_event
        self.registered = []
        self.collections = 0

    def register_launch(self, record):
        self.registered.append(record)
        return {"status": "REGISTERED"}

    def collect_due_from_scout(self):
        self.collections += 1
        if self.stop_event is not None:
            self.stop_event.set()
        return {
            "status": "COMPLETED",
            "launches_checked": 1,
            "checkpoints_saved": 1,
        }


def test_service_fails_closed_on_unsafe_or_missing_configuration():
    for overrides in (
        {"GAT_LISTENER_ENABLED": False},
        {"BI_LISTENER_INCUBATOR_ENABLED": False},
        {"GAT_LISTENER_FEEDS_PIPELINE": True},
        {"SOLANA_RPC_URL": ""},
    ):
        with pytest.raises(RuntimeError):
            asyncio.run(
                service.run_service(settings_module=valid_settings(**overrides))
            )


def test_listener_callback_registers_launch_without_pipeline():
    async def scenario():
        stop_event = asyncio.Event()
        record = {"event_type": "MINT_INITIALIZATION", "mint": "MINT"}
        listener = FakeListener(stop_event, record)
        incubator = FakeIncubator()
        await asyncio.wait_for(
            service.run_service(
                settings_module=valid_settings(),
                listener_module=listener,
                incubator_module=incubator,
                stop_event=stop_event,
            ),
            timeout=1,
        )
        assert listener.resolved is True
        assert listener.kwargs["queue_size"] == 20
        assert incubator.registered == [record]

    asyncio.run(scenario())


def test_checkpoint_worker_runs_and_stops_cleanly():
    async def scenario():
        stop_event = asyncio.Event()
        listener = FakeListener(stop_event)
        incubator = FakeIncubator(stop_event)
        await asyncio.wait_for(
            service.run_service(
                settings_module=valid_settings(),
                listener_module=listener,
                incubator_module=incubator,
                stop_event=stop_event,
            ),
            timeout=1,
        )
        assert incubator.collections == 1

    asyncio.run(scenario())


def test_unexpected_listener_exit_fails_service():
    class ExitingListener(FakeListener):
        async def run_listener(self, **kwargs):
            return None

    with pytest.raises(RuntimeError, match="terminó inesperadamente"):
        asyncio.run(
            service.run_service(
                settings_module=valid_settings(),
                listener_module=ExitingListener(),
                incubator_module=FakeIncubator(),
            )
        )


def test_service_cancellation_cleans_up_workers():
    async def scenario():
        stop_event = asyncio.Event()
        listener = FakeListener(stop_event)
        incubator = FakeIncubator()
        task = asyncio.create_task(
            service.run_service(
                settings_module=valid_settings(),
                listener_module=listener,
                incubator_module=incubator,
                stop_event=stop_event,
            )
        )
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())



def test_service_rejects_trading_enabled_environment(monkeypatch):
    monkeypatch.setenv("GAT_PAPER_TRADING_ENABLED", "true")
    with pytest.raises(RuntimeError, match="GAT_PAPER_TRADING_ENABLED"):
        service._validate_configuration(valid_settings())
