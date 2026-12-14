import pytest

from agents.listener import resolve_websocket_endpoint


def test_explicit_websocket_endpoint_takes_precedence():
    result = resolve_websocket_endpoint(
        rpc_url="https://rpc.example.com",
        ws_url="wss://ws.example.com/solana",
    )
    assert result == "wss://ws.example.com/solana"


def test_derives_wss_from_https_rpc():
    result = resolve_websocket_endpoint(
        rpc_url="https://rpc.example.com/path?api-key=secret",
        ws_url="",
    )
    assert result == "wss://rpc.example.com/path?api-key=secret"


def test_derives_ws_from_http_rpc():
    result = resolve_websocket_endpoint(
        rpc_url="http://localhost:8899",
        ws_url="",
    )
    assert result == "ws://localhost:8899"


def test_rejects_missing_endpoints():
    with pytest.raises(ValueError):
        resolve_websocket_endpoint(rpc_url="", ws_url="")


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://rpc.example.com",
        "ftp://rpc.example.com",
        "wss:///missing-host",
        "wss://rpc.example.com:99999",
        "wss://rpc.example.com/#fragment",
    ],
)
def test_rejects_invalid_explicit_websocket_endpoints(endpoint):
    with pytest.raises(ValueError):
        resolve_websocket_endpoint(
            rpc_url="https://rpc.example.com",
            ws_url=endpoint,
        )


def test_rejects_invalid_rpc_scheme_when_deriving():
    with pytest.raises(ValueError):
        resolve_websocket_endpoint(
            rpc_url="ftp://rpc.example.com",
            ws_url="",
        )


from agents.listener import (
    TOKEN_2022_PROGRAM,
    TOKEN_PROGRAM,
    build_logs_subscribe_request,
)


def test_build_logs_subscribe_request_for_spl_token():
    request = build_logs_subscribe_request(TOKEN_PROGRAM, 1)

    assert request["jsonrpc"] == "2.0"
    assert request["id"] == 1
    assert request["method"] == "logsSubscribe"
    assert request["params"][0] == {"mentions": [TOKEN_PROGRAM]}
    assert request["params"][1] == {"commitment": "processed"}


def test_build_logs_subscribe_request_for_token_2022():
    request = build_logs_subscribe_request(TOKEN_2022_PROGRAM, 2)

    assert request["id"] == 2
    assert request["params"][0] == {"mentions": [TOKEN_2022_PROGRAM]}


def test_build_logs_subscribe_request_rejects_unknown_program():
    with pytest.raises(ValueError):
        build_logs_subscribe_request("UNKNOWN_PROGRAM", 1)


def test_build_logs_subscribe_request_rejects_invalid_request_id():
    for invalid_id in (0, -1, "1", True):
        with pytest.raises(ValueError):
            build_logs_subscribe_request(TOKEN_PROGRAM, invalid_id)


def test_build_logs_subscribe_request_rejects_invalid_commitment():
    with pytest.raises(ValueError):
        build_logs_subscribe_request(
            TOKEN_PROGRAM,
            1,
            commitment="recent",
        )


from agents.listener import parse_mint_initialization_notification


def make_mint_notification(program_id, subscription_id, logs, err=None):
    return {
        "jsonrpc": "2.0",
        "method": "logsNotification",
        "params": {
            "subscription": subscription_id,
            "result": {
                "context": {"slot": 12345},
                "value": {
                    "signature": "TEST_SIGNATURE",
                    "err": err,
                    "logs": logs,
                },
            },
        },
    }


def test_parse_mint_initialization_notification():
    message = make_mint_notification(
        TOKEN_PROGRAM,
        10,
        [
            f"Program {TOKEN_PROGRAM} invoke [1]",
            "Program log: Instruction: InitializeMint",
            f"Program {TOKEN_PROGRAM} success",
        ],
    )

    event = parse_mint_initialization_notification(
        message,
        {10: TOKEN_PROGRAM},
    )

    assert event == {
        "event_type": "MINT_INITIALIZATION",
        "program_id": TOKEN_PROGRAM,
        "signature": "TEST_SIGNATURE",
        "slot": 12345,
        "instructions": ("InitializeMint",),
        "launchpad_program_id": None,
        "launchpad_verified": False,
    }


def test_parse_initialize_mint2_from_token_2022():
    message = make_mint_notification(
        TOKEN_2022_PROGRAM,
        20,
        [
            f"Program {TOKEN_2022_PROGRAM} invoke [1]",
            "Program log: Instruction: InitializeMint2",
            f"Program {TOKEN_2022_PROGRAM} success",
        ],
    )

    event = parse_mint_initialization_notification(
        message,
        {20: TOKEN_2022_PROGRAM},
    )

    assert event is not None
    assert event["program_id"] == TOKEN_2022_PROGRAM
    assert event["instructions"] == ("InitializeMint2",)


def test_parse_ignores_instruction_from_nested_program():
    nested_program = "NestedProgram111111111111111111111111111111"

    message = make_mint_notification(
        TOKEN_PROGRAM,
        10,
        [
            f"Program {TOKEN_PROGRAM} invoke [1]",
            f"Program {nested_program} invoke [2]",
            "Program log: Instruction: InitializeMint",
            f"Program {nested_program} success",
            f"Program {TOKEN_PROGRAM} success",
        ],
    )

    assert parse_mint_initialization_notification(
        message,
        {10: TOKEN_PROGRAM},
    ) is None


def test_parse_ignores_failed_transaction():
    message = make_mint_notification(
        TOKEN_PROGRAM,
        10,
        [
            f"Program {TOKEN_PROGRAM} invoke [1]",
            "Program log: Instruction: InitializeMint",
            f"Program {TOKEN_PROGRAM} failed: custom program error",
        ],
        err={"InstructionError": [0, "Custom"]},
    )

    assert parse_mint_initialization_notification(
        message,
        {10: TOKEN_PROGRAM},
    ) is None


def test_parse_ignores_non_mint_instruction():
    message = make_mint_notification(
        TOKEN_PROGRAM,
        10,
        [
            f"Program {TOKEN_PROGRAM} invoke [1]",
            "Program log: Instruction: Transfer",
            f"Program {TOKEN_PROGRAM} success",
        ],
    )

    assert parse_mint_initialization_notification(
        message,
        {10: TOKEN_PROGRAM},
    ) is None


def test_parse_rejects_unknown_subscription():
    message = make_mint_notification(
        TOKEN_PROGRAM,
        99,
        [
            f"Program {TOKEN_PROGRAM} invoke [1]",
            "Program log: Instruction: InitializeMint",
            f"Program {TOKEN_PROGRAM} success",
        ],
    )

    assert parse_mint_initialization_notification(
        message,
        {10: TOKEN_PROGRAM},
    ) is None


def test_parse_rejects_malformed_notification():
    assert parse_mint_initialization_notification(
        {"method": "logsNotification", "params": {}},
        {10: TOKEN_PROGRAM},
    ) is None

    assert parse_mint_initialization_notification(
        None,
        {10: TOKEN_PROGRAM},
    ) is None


from agents.listener import (
    extract_mint_initializations,
    fetch_mint_initializations,
)


def make_parsed_transaction(
    signature="TEST_SIGNATURE",
    program_id=TOKEN_PROGRAM,
    instruction_type="initializeMint",
    mint="MINT_ADDRESS",
    inner=False,
    err=None,
):
    instruction = {
        "program": "spl-token",
        "programId": program_id,
        "parsed": {
            "type": instruction_type,
            "info": {
                "mint": mint,
                "decimals": 9,
                "mintAuthority": "MINT_AUTHORITY",
                "freezeAuthority": None,
            },
        },
    }

    message_instructions = [] if inner else [instruction]
    inner_instructions = (
        [{"index": 0, "instructions": [instruction]}] if inner else []
    )

    return {
        "slot": 12345,
        "transaction": {
            "signatures": [signature],
            "message": {"instructions": message_instructions},
        },
        "meta": {
            "err": err,
            "innerInstructions": inner_instructions,
        },
    }


def make_mint_event(program_id=TOKEN_PROGRAM):
    return {
        "event_type": "MINT_INITIALIZATION",
        "program_id": program_id,
        "signature": "TEST_SIGNATURE",
        "slot": 12345,
        "instructions": ("InitializeMint",),
    }


def test_extract_mint_initializations():
    result = extract_mint_initializations(
        make_mint_event(),
        make_parsed_transaction(),
    )

    assert len(result) == 1
    assert result[0]["mint"] == "MINT_ADDRESS"
    assert result[0]["program_id"] == TOKEN_PROGRAM
    assert result[0]["decimals"] == 9
    assert result[0]["commitment"] == "confirmed"


def test_extract_initialize_mint2_token_2022():
    event = make_mint_event(TOKEN_2022_PROGRAM)
    transaction = make_parsed_transaction(
        program_id=TOKEN_2022_PROGRAM,
        instruction_type="initializeMint2",
    )

    result = extract_mint_initializations(event, transaction)

    assert len(result) == 1
    assert result[0]["mint"] == "MINT_ADDRESS"
    assert result[0]["instruction"] == "initializeMint2"


def test_extract_mint_from_inner_instruction():
    transaction = make_parsed_transaction(inner=True)

    result = extract_mint_initializations(
        make_mint_event(),
        transaction,
    )

    assert len(result) == 1
    assert result[0]["mint"] == "MINT_ADDRESS"


def test_extract_rejects_signature_or_program_mismatch():
    event = make_mint_event()

    wrong_signature = make_parsed_transaction(signature="OTHER_SIGNATURE")
    wrong_program = make_parsed_transaction(program_id=TOKEN_2022_PROGRAM)

    assert extract_mint_initializations(event, wrong_signature) == []
    assert extract_mint_initializations(event, wrong_program) == []


def test_extract_rejects_failed_transaction():
    transaction = make_parsed_transaction(err={"InstructionError": [0, "Custom"]})

    assert extract_mint_initializations(
        make_mint_event(),
        transaction,
    ) == []


def test_extract_ignores_unparsed_or_unrelated_instructions():
    transaction = make_parsed_transaction()
    transaction["transaction"]["message"]["instructions"] = [
        {
            "programId": TOKEN_PROGRAM,
            "parsed": {
                "type": "transfer",
                "info": {"mint": "NOT_A_MINT"},
            },
        },
        {
            "programId": TOKEN_PROGRAM,
            "parsed": {
                "type": "initializeMint",
                "info": {"mint": ""},
            },
        },
        {
            "programId": TOKEN_PROGRAM,
            "accounts": ["MINT_ADDRESS"],
        },
    ]

    assert extract_mint_initializations(
        make_mint_event(),
        transaction,
    ) == []


def test_fetch_returns_none_when_rpc_has_not_indexed_transaction(monkeypatch):
    import requests
    from agents import solana_rpc

    solana_rpc.reset_shared_state()

    class FakeResponse:
        def raise_for_status(self):
            pass

        def json(self):
            return {"jsonrpc": "2.0", "id": 1, "result": None}

    captured = {}

    def fake_post(url, json, timeout):
        captured["url"] = url
        captured["json"] = json
        captured["timeout"] = timeout
        return FakeResponse()

    monkeypatch.setattr(requests, "post", fake_post)

    result = fetch_mint_initializations(
        make_mint_event(),
        rpc_url="https://rpc.example.com",
    )

    assert result is None
    assert solana_rpc.get_shared_stats()["requests_by_module"]["listener"] == 1
    assert captured["json"]["method"] == "getTransaction"
    assert captured["json"]["params"][1]["encoding"] == "jsonParsed"
    assert captured["json"]["params"][1]["commitment"] == "confirmed"
    assert captured["json"]["params"][1]["maxSupportedTransactionVersion"] == 1


def test_fetch_decodes_rpc_transaction(monkeypatch):
    import requests

    class FakeResponse:
        def raise_for_status(self):
            pass

        def json(self):
            return {
                "jsonrpc": "2.0",
                "id": 1,
                "result": make_parsed_transaction(),
            }

    monkeypatch.setattr(
        requests,
        "post",
        lambda *args, **kwargs: FakeResponse(),
    )

    result = fetch_mint_initializations(
        make_mint_event(),
        rpc_url="https://rpc.example.com",
    )

    assert len(result) == 1
    assert result[0]["mint"] == "MINT_ADDRESS"


def test_fetch_rejects_invalid_event():
    with pytest.raises(ValueError):
        fetch_mint_initializations(
            {"signature": "", "program_id": TOKEN_PROGRAM},
            rpc_url="https://rpc.example.com",
        )


import asyncio

from agents.listener import (
    MintEventDeduplicator,
    fetch_mint_initializations_with_retry,
)


def test_mint_event_deduplicator_accepts_first_event():
    deduplicator = MintEventDeduplicator()

    assert deduplicator.add(make_mint_event()) is True
    assert len(deduplicator) == 1


def test_mint_event_deduplicator_rejects_duplicate():
    deduplicator = MintEventDeduplicator()
    event = make_mint_event()

    assert deduplicator.add(event) is True
    assert deduplicator.add(event) is False
    assert len(deduplicator) == 1


def test_mint_event_deduplicator_distinguishes_programs():
    deduplicator = MintEventDeduplicator()

    assert deduplicator.add(make_mint_event(TOKEN_PROGRAM)) is True
    assert deduplicator.add(make_mint_event(TOKEN_2022_PROGRAM)) is True
    assert len(deduplicator) == 2


def test_mint_event_deduplicator_evicts_oldest_entry():
    deduplicator = MintEventDeduplicator(max_entries=2)

    first = make_mint_event()
    second = {
        **make_mint_event(),
        "signature": "SECOND_SIGNATURE",
    }
    third = {
        **make_mint_event(),
        "signature": "THIRD_SIGNATURE",
    }

    assert deduplicator.add(first) is True
    assert deduplicator.add(second) is True
    assert deduplicator.add(third) is True
    assert len(deduplicator) == 2

    # The first entry was evicted and can be admitted again.
    assert deduplicator.add(first) is True


def test_mint_event_deduplicator_rejects_invalid_events():
    deduplicator = MintEventDeduplicator()

    assert deduplicator.add(None) is False
    assert deduplicator.add({}) is False
    assert deduplicator.add({
        "signature": "BAD_PROGRAM",
        "program_id": "UNKNOWN",
    }) is False
    assert len(deduplicator) == 0


def test_mint_event_deduplicator_validates_capacity():
    for invalid in (0, -1, True, 1.5):
        with pytest.raises(ValueError):
            MintEventDeduplicator(max_entries=invalid)


def test_fetch_mint_initializations_with_retry_succeeds_after_none(monkeypatch):
    calls = []

    def fake_fetcher(event, rpc_url=None, timeout=10):
        calls.append(1)
        if len(calls) < 3:
            return None
        return [{"mint": "MINT_ADDRESS"}]

    async def no_wait(_delay):
        pass

    monkeypatch.setattr("asyncio.sleep", no_wait)

    result = asyncio.run(
        fetch_mint_initializations_with_retry(
            make_mint_event(),
            max_attempts=3,
            initial_delay=0,
            fetcher=fake_fetcher,
        )
    )

    assert result == [{"mint": "MINT_ADDRESS"}]
    assert len(calls) == 3


def test_fetch_mint_initializations_with_retry_returns_none_after_limit(monkeypatch):
    calls = []

    def fake_fetcher(event, rpc_url=None, timeout=10):
        calls.append(1)
        return None

    async def no_wait(_delay):
        pass

    monkeypatch.setattr("asyncio.sleep", no_wait)

    result = asyncio.run(
        fetch_mint_initializations_with_retry(
            make_mint_event(),
            max_attempts=2,
            initial_delay=0,
            fetcher=fake_fetcher,
        )
    )

    assert result is None
    assert len(calls) == 2


def test_fetch_mint_initializations_with_retry_propagates_errors():
    def failing_fetcher(event, rpc_url=None, timeout=10):
        raise RuntimeError("RPC error")

    with pytest.raises(RuntimeError, match="RPC error"):
        asyncio.run(
            fetch_mint_initializations_with_retry(
                make_mint_event(),
                max_attempts=3,
                initial_delay=0,
                fetcher=failing_fetcher,
            )
        )


def test_fetch_mint_initializations_with_retry_validates_attempts():
    for invalid in (0, -1, 11, True, 1.5):
        with pytest.raises(ValueError):
            asyncio.run(
                fetch_mint_initializations_with_retry(
                    make_mint_event(),
                    max_attempts=invalid,
                    fetcher=lambda *args, **kwargs: None,
                )
            )


def test_fetch_mint_initializations_with_retry_validates_delay():
    for invalid in (-1, float("inf"), float("nan"), True):
        with pytest.raises(ValueError):
            asyncio.run(
                fetch_mint_initializations_with_retry(
                    make_mint_event(),
                    initial_delay=invalid,
                    fetcher=lambda *args, **kwargs: None,
                )
            )


from agents.listener import run_listener


def make_listener_event(signature="TEST_SIGNATURE"):
    return {
        "event_type": "MINT_INITIALIZATION",
        "program_id": TOKEN_PROGRAM,
        "signature": signature,
        "slot": 12345,
        "instructions": ("InitializeMint",),
    }


def test_run_listener_processes_events(monkeypatch):
    events = [
        make_listener_event("SIG_1"),
        make_listener_event("SIG_2"),
    ]
    delivered = []

    async def fake_notifications(**kwargs):
        for event in events:
            yield event

    async def fake_fetch(event, **kwargs):
        return [{"mint": f"MINT_{event['signature']}"}]

    monkeypatch.setattr(
        "agents.listener.iter_reconnecting_log_notifications",
        fake_notifications,
    )
    monkeypatch.setattr(
        "agents.listener.fetch_mint_initializations_with_retry",
        fake_fetch,
    )

    stats = asyncio.run(
        run_listener(
            on_mint=lambda record: delivered.append(record),
            queue_size=1,
            worker_count=2,
        )
    )

    assert len(delivered) == 2
    assert stats["received"] == 2
    assert stats["queued"] == 2
    assert stats["resolved"] == 2
    assert stats["mint_records"] == 2
    assert stats["duplicates"] == 0


def test_run_listener_deduplicates_before_queueing(monkeypatch):
    event = make_listener_event("SAME_SIGNATURE")
    delivered = []

    async def fake_notifications(**kwargs):
        yield event
        yield event

    async def fake_fetch(event, **kwargs):
        return [{"mint": "MINT_ONCE"}]

    monkeypatch.setattr(
        "agents.listener.iter_reconnecting_log_notifications",
        fake_notifications,
    )
    monkeypatch.setattr(
        "agents.listener.fetch_mint_initializations_with_retry",
        fake_fetch,
    )

    stats = asyncio.run(
        run_listener(
            on_mint=lambda record: delivered.append(record),
            queue_size=1,
            worker_count=1,
        )
    )

    assert len(delivered) == 1
    assert stats["received"] == 2
    assert stats["queued"] == 1
    assert stats["duplicates"] == 1
    assert stats["mint_records"] == 1


def test_run_listener_counts_unavailable_transactions(monkeypatch):
    async def fake_notifications(**kwargs):
        yield make_listener_event()

    async def fake_fetch(event, **kwargs):
        return None

    monkeypatch.setattr(
        "agents.listener.iter_reconnecting_log_notifications",
        fake_notifications,
    )
    monkeypatch.setattr(
        "agents.listener.fetch_mint_initializations_with_retry",
        fake_fetch,
    )

    stats = asyncio.run(
        run_listener(
            on_mint=lambda record: None,
            worker_count=1,
        )
    )

    assert stats["unavailable"] == 1
    assert stats["mint_records"] == 0


def test_run_listener_supports_async_callback(monkeypatch):
    delivered = []

    async def fake_notifications(**kwargs):
        yield make_listener_event()

    async def fake_fetch(event, **kwargs):
        return [{"mint": "ASYNC_MINT"}]

    async def callback(record):
        delivered.append(record["mint"])

    monkeypatch.setattr(
        "agents.listener.iter_reconnecting_log_notifications",
        fake_notifications,
    )
    monkeypatch.setattr(
        "agents.listener.fetch_mint_initializations_with_retry",
        fake_fetch,
    )

    stats = asyncio.run(
        run_listener(
            on_mint=callback,
            worker_count=1,
        )
    )

    assert delivered == ["ASYNC_MINT"]
    assert stats["mint_records"] == 1


def test_run_listener_validates_configuration():
    async def callback(record):
        pass

    for kwargs in (
        {"queue_size": 0},
        {"queue_size": True},
        {"worker_count": 0},
        {"worker_count": 33},
        {"worker_count": True},
    ):
        with pytest.raises(ValueError):
            asyncio.run(run_listener(callback, **kwargs))


def test_run_listener_rejects_invalid_callback():
    with pytest.raises(ValueError):
        asyncio.run(run_listener(None))


def test_listener_reconnects_after_network_error(monkeypatch):
    import asyncio
    from agents.listener import iter_reconnecting_log_notifications

    calls = []
    delays = []

    async def fake_notifications(**kwargs):
        calls.append(1)

        if len(calls) == 1:
            raise OSError("temporary network failure")

        yield make_listener_event("RECONNECTED")

    async def fake_sleep(delay):
        delays.append(delay)

    monkeypatch.setattr(
        "agents.listener.iter_log_notifications",
        fake_notifications,
    )

    async def collect():
        events = []
        async for event in iter_reconnecting_log_notifications(
                initial_delay=1,
                max_delay=8,
                sleep_func=fake_sleep,
        ):
            events.append(event)
            break
        return events

    events = asyncio.run(collect())

    assert len(calls) == 2
    assert delays == [1]
    assert events[0]["signature"] == "RECONNECTED"


def test_listener_reconnect_uses_exponential_backoff(monkeypatch):
    import asyncio
    from agents.listener import iter_reconnecting_log_notifications

    calls = []
    delays = []

    async def fake_notifications(**kwargs):
        calls.append(1)

        if len(calls) <= 3:
            raise OSError("temporary failure")

        yield make_listener_event("RECOVERED")

    async def fake_sleep(delay):
        delays.append(delay)

    monkeypatch.setattr(
        "agents.listener.iter_log_notifications",
        fake_notifications,
    )

    async def collect():
        events = []
        async for event in iter_reconnecting_log_notifications(
                initial_delay=1,
                max_delay=2,
                sleep_func=fake_sleep,
        ):
            events.append(event)
            break
        return events

    events = asyncio.run(collect())

    assert len(events) == 1
    assert delays == [1, 2, 2]


def test_listener_reconnect_backoff_saturates_after_thousands_of_failures(
    monkeypatch,
):
    import asyncio
    import math
    from agents.listener import iter_reconnecting_log_notifications

    calls = []
    delays = []
    failures_before_recovery = 2048

    async def fake_notifications(**kwargs):
        calls.append(1)
        if len(calls) <= failures_before_recovery:
            raise OSError("HTTP 429: rate limited")
        yield make_listener_event("RECOVERED_AFTER_RATE_LIMIT")

    async def fake_sleep(delay):
        delays.append(delay)

    monkeypatch.setattr(
        "agents.listener.iter_log_notifications",
        fake_notifications,
    )

    async def collect():
        async for event in iter_reconnecting_log_notifications(
            initial_delay=1.0,
            max_delay=30.0,
            sleep_func=fake_sleep,
        ):
            return event

    event = asyncio.run(collect())

    assert event["signature"] == "RECOVERED_AFTER_RATE_LIMIT"
    assert len(calls) == failures_before_recovery + 1
    assert len(delays) == failures_before_recovery
    assert all(math.isfinite(delay) for delay in delays)
    assert all(0 < delay <= 30.0 for delay in delays)
    assert delays[-5:] == [30.0] * 5


def test_listener_reconnect_respects_max_attempts(monkeypatch):
    import asyncio
    from agents.listener import iter_reconnecting_log_notifications

    calls = []

    async def fake_notifications(**kwargs):
        calls.append(1)
        raise OSError("network unavailable")
        yield

    async def fake_sleep(delay):
        pass

    monkeypatch.setattr(
        "agents.listener.iter_log_notifications",
        fake_notifications,
    )

    async def collect():
        return [
            event
            async for event in iter_reconnecting_log_notifications(
                max_attempts=2,
                sleep_func=fake_sleep,
            )
        ]

    with pytest.raises(OSError):
        asyncio.run(collect())

    assert len(calls) == 3


def test_listener_reconnect_does_not_swallow_unexpected_errors(monkeypatch):
    import asyncio
    from agents.listener import iter_reconnecting_log_notifications

    async def fake_notifications(**kwargs):
        raise RuntimeError("unexpected programming error")
        yield

    monkeypatch.setattr(
        "agents.listener.iter_log_notifications",
        fake_notifications,
    )

    async def collect():
        return [
            event
            async for event in iter_reconnecting_log_notifications()
        ]

    with pytest.raises(RuntimeError, match="unexpected programming error"):
        asyncio.run(collect())


def test_listener_reconnect_validates_configuration():
    import asyncio
    from agents.listener import iter_reconnecting_log_notifications

    invalid_configs = (
        {"initial_delay": 0},
        {"initial_delay": True},
        {"max_delay": 0.5, "initial_delay": 1},
        {"max_attempts": -1},
        {"max_attempts": True},
        {"sleep_func": "invalid"},
    )

    for config in invalid_configs:
        async def collect():
            return [
                event
                async for event in iter_reconnecting_log_notifications(
                    **config
                )
            ]

        with pytest.raises(ValueError):
            asyncio.run(collect())

def test_run_listener_cancellation_does_not_deadlock_full_queue(
    monkeypatch,
):
    import asyncio

    async def scenario():
        fetch_started = asyncio.Event()
        third_event_yielded = asyncio.Event()
        hold = asyncio.Event()

        async def fake_notifications(**kwargs):
            yield make_listener_event("CANCEL_SIG_1")
            yield make_listener_event("CANCEL_SIG_2")

            third_event_yielded.set()
            yield make_listener_event("CANCEL_SIG_3")

            await hold.wait()

        async def fake_fetch(event, **kwargs):
            if event["signature"] == "CANCEL_SIG_1":
                fetch_started.set()
                await hold.wait()

            return []

        monkeypatch.setattr(
            "agents.listener.iter_reconnecting_log_notifications",
            fake_notifications,
        )
        monkeypatch.setattr(
            "agents.listener.fetch_mint_initializations_with_retry",
            fake_fetch,
        )

        task = asyncio.create_task(
            run_listener(
                on_mint=lambda record: None,
                queue_size=1,
                worker_count=1,
            )
        )

        await asyncio.wait_for(fetch_started.wait(), timeout=2)
        await asyncio.wait_for(third_event_yielded.wait(), timeout=2)

        # El primer evento está siendo procesado; el segundo ocupa
        # la cola y el productor intenta insertar el tercero.
        await asyncio.sleep(0.05)

        task.cancel()

        try:
            await asyncio.wait_for(task, timeout=2)
        except asyncio.CancelledError:
            return

        raise AssertionError(
            "run_listener debía propagar la cancelación."
        )

    asyncio.run(scenario())

def test_listener_reconnects_after_normal_connection_closure(monkeypatch):
    import asyncio
    from agents.listener import iter_reconnecting_log_notifications

    calls = []
    delays = []

    async def fake_notifications(**kwargs):
        calls.append(1)

        if len(calls) == 1:
            return

        yield make_listener_event("NORMAL_RECONNECT")

    async def fake_sleep(delay):
        delays.append(delay)

    monkeypatch.setattr(
        "agents.listener.iter_log_notifications",
        fake_notifications,
    )

    async def collect():
        events = []
        async for event in iter_reconnecting_log_notifications(
                initial_delay=1,
                max_delay=8,
                sleep_func=fake_sleep,
        ):
            events.append(event)
            break
        return events

    events = asyncio.run(collect())

    assert len(calls) == 2
    assert delays == [1]
    assert len(events) == 1
    assert events[0]["signature"] == "NORMAL_RECONNECT"


def test_listener_normal_closure_respects_max_attempts(monkeypatch):
    import asyncio
    from agents.listener import iter_reconnecting_log_notifications

    calls = []
    delays = []

    async def fake_notifications(**kwargs):
        calls.append(1)
        if False:
            yield None

    async def fake_sleep(delay):
        delays.append(delay)

    monkeypatch.setattr(
        "agents.listener.iter_log_notifications",
        fake_notifications,
    )

    async def collect():
        return [
            event
            async for event in iter_reconnecting_log_notifications(
                initial_delay=1,
                max_delay=8,
                max_attempts=2,
                sleep_func=fake_sleep,
            )
        ]

    with pytest.raises(ConnectionError, match="cerró la conexión"):
        asyncio.run(collect())

    assert len(calls) == 3
    assert delays == [1, 2]



def test_fetch_classifies_connection_timeout_as_transient(monkeypatch):
    import requests
    from agents.listener import TransientRPCError

    def fail_post(*args, **kwargs):
        raise requests.Timeout("temporary timeout")

    monkeypatch.setattr(requests, "post", fail_post)

    with pytest.raises(TransientRPCError):
        fetch_mint_initializations(
            make_mint_event(),
            rpc_url="https://rpc.example.com",
        )


def test_retry_recovers_from_transient_rpc_errors(monkeypatch):
    from agents.listener import TransientRPCError

    calls = []

    def flaky_fetcher(event, rpc_url=None, timeout=10):
        calls.append(1)
        if len(calls) < 3:
            raise TransientRPCError("temporary RPC failure")
        return [{"mint": "RECOVERED_MINT"}]

    async def no_wait(_delay):
        pass

    monkeypatch.setattr("asyncio.sleep", no_wait)

    result = asyncio.run(
        fetch_mint_initializations_with_retry(
            make_mint_event(),
            max_attempts=3,
            initial_delay=0,
            fetcher=flaky_fetcher,
        )
    )

    assert result == [{"mint": "RECOVERED_MINT"}]
    assert len(calls) == 3


def test_listener_survives_exhausted_transient_rpc_error(monkeypatch):
    from agents.listener import TransientRPCError

    events = [
        make_listener_event("RPC_TEMPORARY_FAILURE"),
        make_listener_event("RPC_RECOVERY_EVENT"),
    ]
    delivered = []

    async def fake_notifications(**kwargs):
        for event in events:
            yield event

    async def fake_fetch(event, **kwargs):
        if event["signature"] == "RPC_TEMPORARY_FAILURE":
            raise TransientRPCError("temporary RPC outage")
        return [{"mint": "RECOVERED_MINT"}]

    monkeypatch.setattr(
        "agents.listener.iter_reconnecting_log_notifications",
        fake_notifications,
    )
    monkeypatch.setattr(
        "agents.listener.fetch_mint_initializations_with_retry",
        fake_fetch,
    )

    stats = asyncio.run(
        run_listener(
            on_mint=lambda record: delivered.append(record),
            worker_count=1,
        )
    )

    assert delivered == [{"mint": "RECOVERED_MINT"}]
    assert stats["unavailable"] == 1
    assert stats["resolved"] == 1
    assert stats["mint_records"] == 1



@pytest.mark.parametrize("status", [408, 429, 503])
def test_fetch_classifies_transient_http_statuses(monkeypatch, status):
    import requests
    from types import SimpleNamespace
    from agents.listener import TransientRPCError

    def fail_post(*args, **kwargs):
        raise requests.HTTPError(
            response=SimpleNamespace(status_code=status)
        )

    monkeypatch.setattr(requests, "post", fail_post)

    with pytest.raises(TransientRPCError):
        fetch_mint_initializations(
            make_mint_event(),
            rpc_url="https://rpc.example.com",
        )


def test_fetch_classifies_permanent_http_status_as_runtime_error(monkeypatch):
    import requests
    from types import SimpleNamespace
    from agents.listener import TransientRPCError

    def fail_post(*args, **kwargs):
        raise requests.HTTPError(
            response=SimpleNamespace(status_code=400)
        )

    monkeypatch.setattr(requests, "post", fail_post)

    with pytest.raises(RuntimeError) as exc:
        fetch_mint_initializations(
            make_mint_event(),
            rpc_url="https://rpc.example.com",
        )

    assert not isinstance(exc.value, TransientRPCError)

def test_fetch_classifies_unclassified_request_exception_as_transient(monkeypatch):
    import requests
    from agents.listener import TransientRPCError

    def fail_post(*args, **kwargs):
        raise requests.RequestException("temporary transport failure")

    monkeypatch.setattr(requests, "post", fail_post)

    with pytest.raises(TransientRPCError):
        fetch_mint_initializations(
            make_mint_event(),
            rpc_url="https://rpc.example.com",
        )


def test_parse_marks_only_known_launchpad_creations_as_incubator_events(
    monkeypatch,
):
    from config import settings

    pump_program = "KnownPumpLaunchpadProgram11111111111111111111"
    monkeypatch.setattr(
        settings,
        "GAT_LISTENER_KNOWN_LAUNCHPAD_PROGRAM_IDS",
        (pump_program,),
    )
    message = make_mint_notification(
        TOKEN_PROGRAM,
        10,
        [
            f"Program {pump_program} invoke [1]",
            "Program log: Instruction: Create",
            f"Program {TOKEN_PROGRAM} invoke [2]",
            "Program log: Instruction: InitializeMint",
            f"Program {TOKEN_PROGRAM} success",
            f"Program {pump_program} success",
        ],
    )

    event = parse_mint_initialization_notification(
        message,
        {10: TOKEN_PROGRAM},
    )

    assert event["launchpad_program_id"] == pump_program
    assert event["launchpad_verified"] is True


def test_parse_does_not_attribute_unknown_or_unrelated_program_to_launchpad(
    monkeypatch,
):
    from config import settings

    monkeypatch.setattr(
        settings,
        "GAT_LISTENER_KNOWN_LAUNCHPAD_PROGRAM_IDS",
        ("KnownPumpLaunchpadProgram",),
    )
    unknown_program = "OtherLaunchpadProgram111111111111111111111111"
    message = make_mint_notification(
        TOKEN_PROGRAM,
        10,
        [
            f"Program {unknown_program} invoke [1]",
            "Program log: Instruction: Create",
            f"Program {TOKEN_PROGRAM} invoke [2]",
            "Program log: Instruction: InitializeMint",
            f"Program {TOKEN_PROGRAM} success",
            f"Program {unknown_program} success",
        ],
    )

    event = parse_mint_initialization_notification(
        message,
        {10: TOKEN_PROGRAM},
    )

    assert event["launchpad_program_id"] is None
    assert event["launchpad_verified"] is False
