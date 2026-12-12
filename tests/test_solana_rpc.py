import threading
import time

import pytest

from agents import solana_rpc
from agents import lp_verifier
from config import settings


class FakeResponse:
    def __init__(self, status_code=200, headers=None, payload=None):
        self.status_code = status_code
        self.headers = headers or {}
        self.payload = payload

    def json(self):
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


@pytest.fixture
def fresh_state():
    solana_rpc.reset_shared_state()
    yield
    solana_rpc.reset_shared_state()


class FakeClock:
    def __init__(self):
        self.value = 100.0
        self.sleeps = []

    def monotonic(self):
        return self.value

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.value += seconds


def use_fake_clock(monkeypatch):
    clock = FakeClock()
    monkeypatch.setattr(solana_rpc.time, "monotonic", clock.monotonic)
    monkeypatch.setattr(solana_rpc.time, "sleep", clock.sleep)
    return clock


def test_helius_api_key_builds_mainnet_rpc_url_and_overrides_fallback():
    endpoint = settings._build_solana_rpc_url(
        "fresh-key",
        "https://old-provider.example/rpc",
    )

    assert endpoint == (
        "https://mainnet.helius-rpc.com/?api-key=fresh-key"
    )


def test_helius_api_key_is_url_encoded():
    endpoint = settings._build_solana_rpc_url(
        "key+with&reserved=chars",
        "",
    )

    from urllib.parse import parse_qs, urlsplit

    parsed = urlsplit(endpoint)
    assert parsed.scheme == "https"
    assert parsed.netloc == "mainnet.helius-rpc.com"
    assert parse_qs(parsed.query) == {
        "api-key": ["key+with&reserved=chars"]
    }


def test_solana_rpc_uses_fallback_when_helius_key_is_empty():
    assert settings._build_solana_rpc_url(
        "  ",
        "https://custom-rpc.example/rpc",
    ) == "https://custom-rpc.example/rpc"


def test_solana_rpc_is_empty_without_key_or_fallback():
    assert settings._build_solana_rpc_url("", "") == ""


def test_wallet_intelligence_requires_separate_explicit_rpc_endpoint():
    assert settings._wallet_intelligence_rpc_url("") == ""
    assert settings._wallet_intelligence_rpc_url(None) == ""
    assert settings._wallet_intelligence_rpc_url(
        " https://mainnet.helius-rpc.com/?api-key=paid-plan-key "
    ) == "https://mainnet.helius-rpc.com/?api-key=paid-plan-key"


def test_lp_verifier_sanitizes_transport_exceptions_containing_api_key(
    fresh_state, monkeypatch
):
    import requests

    secret = "do-not-log-this-key"
    monkeypatch.setattr(
        lp_verifier,
        "SOLANA_RPC",
        f"https://mainnet.helius-rpc.com/?api-key={secret}",
    )

    def failed_post(url, **kwargs):
        raise requests.ConnectionError(
            f"failed request to {url} with credential {secret}"
        )

    monkeypatch.setattr(lp_verifier.requests, "post", failed_post)

    with pytest.raises(RuntimeError, match="Solana RPC transport failure") as exc:
        lp_verifier.rpc_call("getAccountInfo", ["address"])

    assert secret not in str(exc.value)


def test_lp_verifier_sanitizes_http_error_status_without_echoing_url(
    fresh_state, monkeypatch
):
    secret = "do-not-log-this-key"
    monkeypatch.setattr(
        lp_verifier,
        "SOLANA_RPC",
        f"https://mainnet.helius-rpc.com/?api-key={secret}",
    )

    class FailedResponse:
        status_code = 429

    monkeypatch.setattr(
        lp_verifier,
        "requests",
        type("Requests", (), {
            "post": staticmethod(lambda *args, **kwargs: FailedResponse())
        })(),
    )

    with pytest.raises(RuntimeError, match="HTTP status 429") as exc:
        lp_verifier.rpc_call("getAccountInfo", ["address"])

    assert secret not in str(exc.value)


def test_shared_interval_is_applied_between_modules(
    fresh_state,
    monkeypatch,
):
    clock = use_fake_clock(monkeypatch)
    calls = []

    def fake_request():
        calls.append(True)
        return FakeResponse()

    solana_rpc.request_with_shared_limit(
        fake_request,
        module="filter",
        min_interval_seconds=0.5,
    )
    solana_rpc.request_with_shared_limit(
        fake_request,
        module="listener",
        min_interval_seconds=0.5,
    )

    assert len(calls) == 2
    assert clock.sleeps == pytest.approx([0.5])


def test_http_429_retry_after_pauses_all_modules(
    fresh_state,
    monkeypatch,
):
    clock = use_fake_clock(monkeypatch)
    responses = [
        FakeResponse(429, {"Retry-After": "4"}),
        FakeResponse(200),
    ]

    def fake_request():
        return responses.pop(0)

    first = solana_rpc.request_with_shared_limit(
        fake_request,
        module="filter",
        min_interval_seconds=0,
    )
    second = solana_rpc.request_with_shared_limit(
        fake_request,
        module="listener",
        min_interval_seconds=0,
    )

    assert first.status_code == 429
    assert second.status_code == 200
    assert clock.sleeps == pytest.approx([4.0])


def test_http_429_without_header_uses_safe_cooldown(
    fresh_state,
    monkeypatch,
):
    clock = use_fake_clock(monkeypatch)

    solana_rpc.request_with_shared_limit(
        lambda: FakeResponse(429),
        module="listener",
        min_interval_seconds=0,
    )
    solana_rpc.request_with_shared_limit(
        lambda: FakeResponse(200),
        module="filter",
        min_interval_seconds=0,
    )

    assert clock.sleeps == pytest.approx([
        solana_rpc.DEFAULT_RATE_LIMIT_COOLDOWN_SECONDS
    ])


def test_metrics_are_grouped_by_module(fresh_state):
    solana_rpc.request_with_shared_limit(
        lambda: FakeResponse(),
        module="filter",
        min_interval_seconds=0,
    )
    solana_rpc.request_with_shared_limit(
        lambda: FakeResponse(),
        module="listener",
        min_interval_seconds=0,
    )
    solana_rpc.request_with_shared_limit(
        lambda: FakeResponse(),
        module="filter",
        min_interval_seconds=0,
    )

    stats = solana_rpc.get_shared_stats()

    assert stats["total_requests"] == 3
    assert stats["requests_by_module"] == {
        "filter": 2,
        "listener": 1,
    }


def test_concurrent_callers_are_serialized(fresh_state):
    state_lock = threading.Lock()
    active = 0
    max_active = 0
    starts = []
    barrier = threading.Barrier(3)

    def fake_request():
        nonlocal active, max_active

        with state_lock:
            active += 1
            max_active = max(max_active, active)
            starts.append(time.monotonic())

        time.sleep(0.01)

        with state_lock:
            active -= 1

        return FakeResponse()

    def worker(module):
        barrier.wait()
        solana_rpc.request_with_shared_limit(
            fake_request,
            module=module,
            min_interval_seconds=0.04,
        )

    threads = [
        threading.Thread(target=worker, args=("filter",)),
        threading.Thread(target=worker, args=("listener",)),
    ]

    for thread in threads:
        thread.start()

    barrier.wait()

    for thread in threads:
        thread.join()

    assert max_active == 1
    assert len(starts) == 2
    assert abs(starts[1] - starts[0]) >= 0.035


@pytest.mark.parametrize("value", [-1, True, float("nan"), float("inf")])
def test_invalid_interval_is_rejected(fresh_state, value):
    with pytest.raises(ValueError):
        solana_rpc.request_with_shared_limit(
            lambda: FakeResponse(),
            module="filter",
            min_interval_seconds=value,
        )


def test_non_callable_request_is_rejected(fresh_state):
    with pytest.raises(TypeError):
        solana_rpc.request_with_shared_limit(
            None,
            module="filter",
            min_interval_seconds=0,
        )


def test_429_records_safe_headers_and_jsonrpc_error(fresh_state, capsys):
    response = FakeResponse(
        429,
        headers={
            "Retry-After": "4",
            "X-RateLimit-Limit": "10",
            "X-RateLimit-Remaining": "0",
            "Authorization": "Bearer SECRET_KEY",
            "Set-Cookie": "session=SECRET_COOKIE",
        },
        payload={
            "jsonrpc": "2.0",
            "error": {"code": -32005, "message": "Too many requests"},
        },
    )

    result = solana_rpc.request_with_shared_limit(
        lambda **kwargs: response,
        module="filter",
        min_interval_seconds=0,
        json={"method": "getAccountInfo"},
    )

    assert result is response
    event = solana_rpc.get_shared_stats()["last_rate_limit_event"]
    assert event["module"] == "filter"
    assert event["method"] == "getAccountInfo"
    assert event["http_status"] == 429
    assert event["retry_after_seconds"] == 4.0
    assert event["effective_cooldown_seconds"] == 4.0
    assert event["jsonrpc_error_code"] == -32005
    assert event["jsonrpc_error_class"] == "rate_limit"
    assert event["rate_limit_headers"] == {
        "retry-after": "4",
        "x-ratelimit-limit": "10",
        "x-ratelimit-remaining": "0",
    }

    output = capsys.readouterr().out
    assert "SECRET_KEY" not in output
    assert "SECRET_COOKIE" not in output


def test_retry_after_http_date_is_parsed(fresh_state, monkeypatch):
    from datetime import datetime, timezone
    from email.utils import format_datetime

    now = 1_700_000_000.0
    monkeypatch.setattr(solana_rpc.time, "time", lambda: now)
    retry_at = datetime.fromtimestamp(now + 5, timezone.utc)
    header = format_datetime(retry_at, usegmt=True)

    response = FakeResponse(429, headers={"Retry-After": header})
    solana_rpc.request_with_shared_limit(
        lambda: response,
        module="listener",
        min_interval_seconds=0,
    )

    event = solana_rpc.get_shared_stats()["last_rate_limit_event"]
    assert event["retry_after_seconds"] == pytest.approx(5.0)
    assert event["retry_after_source"] == "provider_header"


def test_status_counts_are_grouped_by_module(fresh_state):
    solana_rpc.request_with_shared_limit(
        lambda: FakeResponse(200),
        module="filter",
        min_interval_seconds=0,
    )
    solana_rpc.request_with_shared_limit(
        lambda: FakeResponse(503),
        module="listener",
        min_interval_seconds=0,
    )

    stats = solana_rpc.get_shared_stats()
    assert stats["status_counts_by_module"] == {
        "filter": {"200": 1},
        "listener": {"503": 1},
    }


def test_lp_verifier_uses_shared_transport(fresh_state, monkeypatch):
    from agents import lp_verifier

    monkeypatch.setattr(
        lp_verifier,
        "SOLANA_RPC",
        "https://rpc.example.test",
    )

    class Response:
        status_code = 200
        headers = {}

        def raise_for_status(self):
            pass

        def json(self):
            return {
                "jsonrpc": "2.0",
                "id": 1,
                "result": {"value": 42},
            }

    captured = {}

    def fake_post(url, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return Response()

    monkeypatch.setattr(lp_verifier.requests, "post", fake_post)

    result = lp_verifier.rpc_call("getBalance", ["wallet"])

    assert result == {"value": 42}
    assert captured["json"]["method"] == "getBalance"
    assert (
        solana_rpc.get_shared_stats()["requests_by_module"]["lp_verifier"]
        == 1
    )
