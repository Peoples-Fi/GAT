
from types import SimpleNamespace

import pytest
import requests

from agents import filter as filter_agent
from agents import solana_rpc


SECRET = "SECRET_TOKEN_FOR_TESTS"
RPC_URL = f"https://rpc.example.test/?api-key={SECRET}"


class FakeResponse:
    def __init__(self, status_code=200, data=None, headers=None):
        self.status_code = status_code
        self._data = data
        self.headers = headers or {}

    def json(self):
        if isinstance(self._data, Exception):
            raise self._data
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(
                f"HTTP {self.status_code}"
            )


@pytest.fixture
def rpc_setup(monkeypatch):
    monkeypatch.setattr(filter_agent, "SOLANA_RPC", RPC_URL)
    monkeypatch.setattr(filter_agent, "RPC_MAX_ATTEMPTS", 4)
    monkeypatch.setattr(filter_agent, "RPC_MAX_HTTP_REQUESTS", 20)
    monkeypatch.setattr(filter_agent, "RPC_MIN_INTERVAL_SECONDS", 0.5)
    monkeypatch.setattr(filter_agent, "RPC_MAX_RETRY_WAIT", 20)

    monkeypatch.setattr(filter_agent, "_rpc_http_requests", 0)
    monkeypatch.setattr(filter_agent, "_rpc_budget_exhausted", False)
    monkeypatch.setattr(filter_agent, "_last_rpc_request_time", 0.0)
    monkeypatch.setattr(filter_agent, "_last_rpc_errors", {})
    solana_rpc.reset_shared_state()

    waits = []
    clock = [filter_agent.time.monotonic()]

    def fake_sleep(seconds):
        waits.append(seconds)
        clock[0] += seconds

    monkeypatch.setattr(
        filter_agent.time,
        "monotonic",
        lambda: clock[0],
    )
    monkeypatch.setattr(
        filter_agent.time,
        "sleep",
        fake_sleep,
    )
    return waits


def install_responses(monkeypatch, responses):
    calls = []

    def fake_request(method, url, **kwargs):
        calls.append((method, url, kwargs))
        item = responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(
        filter_agent.requests,
        "request",
        fake_request,
    )
    return calls


def success_response(value=123):
    return FakeResponse(
        200,
        {
            "jsonrpc": "2.0",
            "id": 1,
            "result": value,
        },
    )


def test_rpc_retries_429_then_succeeds(monkeypatch, rpc_setup):
    responses = [
        FakeResponse(429, {}, {"Retry-After": "3"}),
        success_response({"value": 123}),
    ]
    calls = install_responses(monkeypatch, responses)

    result = filter_agent.rpc_call("getBalance", ["wallet"])

    assert result == {"value": 123}
    assert len(calls) == 2
    assert filter_agent._rpc_http_requests == 2
    assert rpc_setup == [3.0]
    assert solana_rpc.get_shared_stats()["requests_by_module"]["filter"] == 2
    assert filter_agent._last_rpc_errors["getBalance"] is None


def test_rpc_http_400_does_not_retry(monkeypatch, rpc_setup):
    calls = install_responses(
        monkeypatch,
        [FakeResponse(400, {"error": "bad request"})],
    )

    result = filter_agent.rpc_call("getBalance", ["wallet"])

    assert result is None
    assert len(calls) == 1
    assert filter_agent._rpc_http_requests == 1
    assert "400" in filter_agent._last_rpc_errors["getBalance"]


def test_rpc_429_is_limited_to_max_attempts(monkeypatch, rpc_setup):
    responses = [
        FakeResponse(429, {}, {})
        for _ in range(filter_agent.RPC_MAX_ATTEMPTS)
    ]
    calls = install_responses(monkeypatch, responses)

    result = filter_agent.rpc_call("getBalance", ["wallet"])

    assert result is None
    assert len(calls) == filter_agent.RPC_MAX_ATTEMPTS
    assert (
        filter_agent._rpc_http_requests
        == filter_agent.RPC_MAX_ATTEMPTS
    )


def test_rpc_budget_stops_additional_http_requests(
    monkeypatch,
    rpc_setup,
):
    monkeypatch.setattr(
        filter_agent,
        "RPC_MAX_HTTP_REQUESTS",
        1,
    )
    calls = install_responses(
        monkeypatch,
        [FakeResponse(429, {}, {})],
    )

    result = filter_agent.rpc_call("getBalance", ["wallet"])

    assert result is None
    assert len(calls) == 1
    assert filter_agent._rpc_http_requests == 1
    assert filter_agent._rpc_budget_exhausted is True
    assert "budget exhausted" in (
        filter_agent._last_rpc_errors["getBalance"].lower()
    )


def test_rpc_retries_transient_transport_error_without_leaking_url(
    monkeypatch,
    rpc_setup,
    capsys,
):
    monkeypatch.setattr(filter_agent, "RPC_MAX_ATTEMPTS", 1)

    calls = install_responses(
        monkeypatch,
        [
            requests.ConnectionError(
                f"connection failed: {RPC_URL}"
            )
        ],
    )

    result = filter_agent.rpc_call("getBalance", ["wallet"])

    output = capsys.readouterr().out

    assert result is None
    assert len(calls) == 1
    assert SECRET not in output
    assert RPC_URL not in output
    assert "transport failure" in (
        filter_agent._last_rpc_errors["getBalance"].lower()
    )


def test_rpc_retries_retryable_json_rpc_error(
    monkeypatch,
    rpc_setup,
):
    responses = [
        FakeResponse(
            200,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "error": {
                    "code": -32005,
                    "message": "Too many requests",
                },
            },
        ),
        success_response({"value": 456}),
    ]
    calls = install_responses(monkeypatch, responses)

    result = filter_agent.rpc_call("getBalance", ["wallet"])

    assert result == {"value": 456}
    assert len(calls) == 2
    assert filter_agent._rpc_http_requests == 2


def test_rpc_invalid_json_is_not_retried(monkeypatch, rpc_setup):
    calls = install_responses(
        monkeypatch,
        [FakeResponse(200, ValueError("invalid json"))],
    )

    result = filter_agent.rpc_call("getBalance", ["wallet"])

    assert result is None
    assert len(calls) == 1
    assert "invalid JSON" in filter_agent._last_rpc_errors["getBalance"]


def test_rugcheck_keeps_independent_http_retry_policy(
    monkeypatch,
    rpc_setup,
):
    url = "https://api.rugcheck.xyz/v1/tokens/test/report"
    responses = [
        FakeResponse(429, {}, {}),
        FakeResponse(200, {"score": 10}),
    ]
    calls = install_responses(monkeypatch, responses)

    result = filter_agent.request_json("GET", url)

    assert result == {"score": 10}
    assert len(calls) == 2
    # RugCheck no consume el presupuesto HTTP de Solana.
    assert filter_agent._rpc_http_requests == 0
