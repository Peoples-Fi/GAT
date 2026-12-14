import json
import multiprocessing
import threading
import time
from datetime import datetime, timezone

import pytest

from agents import solana_rpc
from agents import lp_verifier
from agents import filter as filter_agent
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


def _helius_budget_process_worker(path, barrier, results, credit_limit):
    solana_rpc.settings.HELIUS_RPC_MONTHLY_CREDIT_LIMIT = credit_limit
    barrier.wait(timeout=15)
    try:
        solana_rpc._reserve_helius_credits(
            "getProgramAccounts",
            "filter",
            10,
            now=datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc),
            budget_path=path,
        )
        results.put("RESERVED")
    except RuntimeError as exc:
        results.put(str(exc))


def test_helius_cost_estimator_prices_common_and_expensive_methods():
    assert solana_rpc._estimate_helius_credits(
        "getAccountInfo", {"json": {"method": "getAccountInfo"}}
    ) == 1
    assert solana_rpc._estimate_helius_credits(
        "getProgramAccounts", {"json": {"method": "getProgramAccounts"}}
    ) == 10
    assert solana_rpc._estimate_helius_credits(
        "unknownMethod", {"json": {"method": "unknownMethod"}}
    ) == 100
    assert solana_rpc._estimate_helius_credits(
        "getTransactionsForAddress",
        {"json": {"params": ["address", {"limit": 250}]}},
    ) == 30


def test_helius_credit_period_uses_configured_billing_cycle_day(monkeypatch):
    monkeypatch.setattr(settings, "HELIUS_RPC_CREDIT_CYCLE_START_DAY", 15)

    before_reset = datetime(2026, 12, 14, 23, 59, tzinfo=timezone.utc)
    on_reset = datetime(2026, 12, 15, 0, 0, tzinfo=timezone.utc)
    assert solana_rpc._current_helius_period_start(before_reset).isoformat() == "2026-11-15"
    assert solana_rpc._current_helius_period_start(on_reset).isoformat() == "2026-12-15"


def test_helius_monthly_budget_reserves_and_reports_credits(tmp_path, monkeypatch):
    path = tmp_path / "helius_budget.json"
    monkeypatch.setattr(settings, "HELIUS_RPC_MONTHLY_CREDIT_LIMIT", 100)

    first = solana_rpc._reserve_helius_credits(
        "getAccountInfo", "filter", 1,
        now=datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc),
        budget_path=path,
    )
    second = solana_rpc._reserve_helius_credits(
        "getProgramAccounts", "filter", 10,
        now=datetime(2026, 12, 12, 12, 1, tzinfo=timezone.utc),
        budget_path=path,
    )

    assert first["credits_reserved"] == 1
    assert first["credits_remaining"] == 99
    assert second["credits_reserved"] == 11
    assert second["credits_remaining"] == 89

    report = solana_rpc.get_helius_monthly_budget(
        now=datetime(2026, 12, 12, 12, 2, tzinfo=timezone.utc),
        budget_path=path,
    )
    assert report["status"] == "CURRENT_BILLING_PERIOD"
    assert report["credits_by_method"] == {
        "getAccountInfo": 1,
        "getProgramAccounts": 10,
    }
    assert report["requests_by_module"] == {"filter": 2}


def test_helius_monthly_budget_blocks_before_network_request(tmp_path, monkeypatch):
    path = tmp_path / "helius_budget.json"
    monkeypatch.setattr(settings, "HELIUS_RPC_MONTHLY_CREDIT_LIMIT", 10)
    monkeypatch.setattr(settings, "HELIUS_RPC_MONTHLY_BUDGET_FILE", path)
    now = datetime.now(timezone.utc)
    solana_rpc._reserve_helius_credits(
        "getProgramAccounts", "filter", 10, now=now, budget_path=path
    )
    calls = []

    with pytest.raises(RuntimeError, match="HELIUS_MONTHLY_CREDIT_BUDGET_EXHAUSTED"):
        solana_rpc.request_with_shared_limit(
            lambda url, **kwargs: calls.append(url) or FakeResponse(),
            "https://mainnet.helius-rpc.com/?api-key=redacted",
            json={"method": "getAccountInfo"},
            module="filter",
            min_interval_seconds=0,
        )

    assert calls == []


def test_helius_monthly_budget_ignores_non_helius_and_paid_wallet_endpoint(
    tmp_path, monkeypatch
):
    path = tmp_path / "helius_budget.json"
    monkeypatch.setattr(settings, "HELIUS_RPC_MONTHLY_CREDIT_LIMIT", 100)
    monkeypatch.setattr(settings, "HELIUS_RPC_MONTHLY_BUDGET_FILE", path)

    solana_rpc.request_with_shared_limit(
        lambda url, **kwargs: FakeResponse(),
        "https://rpc.example.test/",
        json={"method": "getAccountInfo"},
        module="filter",
        min_interval_seconds=0,
    )
    solana_rpc.request_with_shared_limit(
        lambda url, **kwargs: FakeResponse(),
        "https://mainnet.helius-rpc.com/?api-key=paid-plan-key",
        json={"method": "getTransfersByAddress"},
        module="wallet_intelligence",
        min_interval_seconds=0,
    )

    assert not path.exists()


@pytest.mark.parametrize("month", ["2026-13", "202612", "bad"])
def test_helius_monthly_budget_rejects_noncanonical_month(
    tmp_path, monkeypatch, month
):
    path = tmp_path / "helius_budget.json"
    monkeypatch.setattr(settings, "HELIUS_RPC_MONTHLY_CREDIT_LIMIT", 100)
    path.write_text(json.dumps({
        "schema_version": 1,
        "period_start": month,
        "credits_reserved": 0,
        "requests_reserved": 0,
        "credits_by_method": {},
        "requests_by_module": {},
    }), encoding="utf-8")

    with pytest.raises(RuntimeError, match="HELIUS_MONTHLY_BUDGET_INVALID"):
        solana_rpc._reserve_helius_credits(
            "getAccountInfo", "filter", 1,
            now=datetime(2026, 12, 12, tzinfo=timezone.utc),
            budget_path=path,
        )


def test_helius_monthly_budget_resets_only_from_valid_previous_month(
    tmp_path, monkeypatch
):
    path = tmp_path / "helius_budget.json"
    monkeypatch.setattr(settings, "HELIUS_RPC_MONTHLY_CREDIT_LIMIT", 100)
    path.write_text(json.dumps({
        "schema_version": 1,
        "period_start": "2026-11-01",
        "credits_reserved": 90,
        "requests_reserved": 9,
        "credits_by_method": {"getProgramAccounts": 90},
        "requests_by_module": {"filter": 9},
    }), encoding="utf-8")

    result = solana_rpc._reserve_helius_credits(
        "getAccountInfo", "listener", 1,
        now=datetime(2026, 12, 1, tzinfo=timezone.utc),
        budget_path=path,
    )
    assert result["credits_reserved"] == 1
    stored = json.loads(path.read_text(encoding="utf-8"))
    assert stored["period_start"] == "2026-12-01"
    assert stored["credits_by_method"] == {"getAccountInfo": 1}


def test_helius_monthly_budget_rejects_future_month(tmp_path, monkeypatch):
    path = tmp_path / "helius_budget.json"
    monkeypatch.setattr(settings, "HELIUS_RPC_MONTHLY_CREDIT_LIMIT", 100)
    path.write_text(json.dumps({
        "schema_version": 1,
        "period_start": "2027-01-01",
        "credits_reserved": 1,
        "requests_reserved": 1,
        "credits_by_method": {"getAccountInfo": 1},
        "requests_by_module": {"filter": 1},
    }), encoding="utf-8")

    with pytest.raises(RuntimeError, match="HELIUS_MONTHLY_BUDGET_FROM_FUTURE"):
        solana_rpc._reserve_helius_credits(
            "getAccountInfo", "filter", 1,
            now=datetime(2026, 12, 12, tzinfo=timezone.utc),
            budget_path=path,
        )


def test_helius_monthly_budget_serializes_processes(tmp_path):
    if "fork" not in multiprocessing.get_all_start_methods():
        pytest.skip("cross-process flock test requires POSIX fork")

    context = multiprocessing.get_context("fork")
    workers = 6
    path = tmp_path / "helius_budget.json"
    barrier = context.Barrier(workers + 1)
    results = context.Queue()
    processes = [
        context.Process(
            target=_helius_budget_process_worker,
            args=(str(path), barrier, results, 30),
        )
        for _ in range(workers)
    ]

    try:
        for process in processes:
            process.start()
        barrier.wait(timeout=15)
        for process in processes:
            process.join(timeout=15)
        assert all(not process.is_alive() for process in processes)
        assert all(process.exitcode == 0 for process in processes)
        outcomes = [results.get(timeout=3) for _ in processes]
    finally:
        for process in processes:
            if process.is_alive():
                process.terminate()
                process.join(timeout=5)
        results.close()

    assert outcomes.count("RESERVED") == 3
    assert outcomes.count("HELIUS_MONTHLY_CREDIT_BUDGET_EXHAUSTED") == 3
    stored = json.loads(path.read_text(encoding="utf-8"))
    assert stored["credits_reserved"] == 30
    assert stored["requests_reserved"] == 3


def test_filter_fails_closed_when_helius_monthly_budget_is_exhausted(
    monkeypatch, tmp_path
):
    budget_path = tmp_path / "helius_budget.json"
    now = datetime.now(timezone.utc)
    period_start = solana_rpc._current_helius_period_start(now).isoformat()
    monkeypatch.setattr(settings, "HELIUS_RPC_MONTHLY_CREDIT_LIMIT", 1)
    monkeypatch.setattr(settings, "HELIUS_RPC_MONTHLY_BUDGET_FILE", budget_path)
    monkeypatch.setattr(
        filter_agent,
        "SOLANA_RPC",
        "https://mainnet.helius-rpc.com/?api-key=redacted",
    )
    monkeypatch.setattr(filter_agent, "_rpc_http_requests", 0)
    monkeypatch.setattr(filter_agent, "_rpc_budget_exhausted", False)
    monkeypatch.setattr(filter_agent, "_last_rpc_errors", {})

    budget_path.write_text(json.dumps({
        "schema_version": 1,
        "period_start": period_start,
        "credits_reserved": 1,
        "requests_reserved": 1,
        "credits_by_method": {"getAccountInfo": 1},
        "requests_by_module": {"filter": 1},
    }), encoding="utf-8")

    def forbidden_request(*args, **kwargs):
        raise AssertionError("no HTTP request should be sent after budget exhaustion")

    monkeypatch.setattr(filter_agent.requests, "request", forbidden_request)

    result = filter_agent.rpc_call("getAccountInfo", ["address"])

    assert result is None
    assert "Helius monthly credit budget blocked" in (
        filter_agent._last_rpc_errors["getAccountInfo"]
    )


def test_helius_preflight_reports_safe_configuration_without_network(
    monkeypatch, tmp_path
):
    from ops import helius_rpc_preflight

    secret = "preflight-secret"
    monkeypatch.setattr(settings, "HELIUS_API_KEY", secret)
    monkeypatch.setattr(
        settings, "SOLANA_RPC_URL",
        f"https://mainnet.helius-rpc.com/?api-key={secret}",
    )
    monkeypatch.setattr(
        settings, "HELIUS_RPC_MONTHLY_BUDGET_FILE",
        tmp_path / "helius_budget.json",
    )
    monkeypatch.setattr(settings, "HELIUS_RPC_MONTHLY_CREDIT_LIMIT", 900_000)
    monkeypatch.setattr(settings, "HELIUS_RPC_CREDIT_CYCLE_START_DAY", 1)

    report = helius_rpc_preflight.build_preflight_report(
        now=datetime(2026, 12, 12, tzinfo=timezone.utc)
    )
    serialized = json.dumps(report)

    assert report["api_key_configured"] is True
    assert report["endpoint_is_helius"] is True
    assert report["endpoint_host"] == "mainnet.helius-rpc.com"
    assert report["monthly_budget"]["credits_remaining"] == 900_000
    assert report["network_requests_made"] == 0
    assert report["credentials_printed"] is False
    assert secret not in serialized


def test_helius_preflight_network_check_uses_one_health_request(
    monkeypatch, tmp_path
):
    from ops import helius_rpc_preflight

    secret = "network-probe-secret"
    monkeypatch.setattr(settings, "HELIUS_API_KEY", secret)
    monkeypatch.setattr(
        settings, "SOLANA_RPC_URL",
        f"https://mainnet.helius-rpc.com/?api-key={secret}",
    )
    monkeypatch.setattr(
        settings, "HELIUS_RPC_MONTHLY_BUDGET_FILE",
        tmp_path / "helius_budget.json",
    )
    captured = {}

    def fake_request(callable_, url, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return FakeResponse(payload={"jsonrpc": "2.0", "id": 1, "result": "ok"})

    monkeypatch.setattr(
        helius_rpc_preflight,
        "request_with_shared_limit",
        fake_request,
    )

    result = helius_rpc_preflight.check_network()

    assert result["status"] == "OK"
    assert result["method"] == "getHealth"
    assert result["network_requests_made"] == 1
    assert captured["json"]["method"] == "getHealth"
    assert captured["module"] == "helius_preflight"
    assert secret not in json.dumps(result)


def test_helius_preflight_network_check_blocks_without_key(
    monkeypatch, tmp_path
):
    from ops import helius_rpc_preflight

    monkeypatch.setattr(settings, "HELIUS_API_KEY", "")
    monkeypatch.setattr(settings, "SOLANA_RPC_URL", "")
    monkeypatch.setattr(
        settings, "HELIUS_RPC_MONTHLY_BUDGET_FILE",
        tmp_path / "helius_budget.json",
    )

    def forbidden(*args, **kwargs):
        raise AssertionError("must not call the provider without a key")

    monkeypatch.setattr(
        helius_rpc_preflight,
        "request_with_shared_limit",
        forbidden,
    )

    result = helius_rpc_preflight.check_network()
    assert result["status"] == "BLOCKED_CONFIGURATION"
    assert result["network_requests_made"] == 0


def test_helius_api_key_builds_mainnet_rpc_url_and_overrides_fallback():
    endpoint = settings._build_solana_rpc_url(
        "fresh-key",
        "https://old-provider.example/rpc",
    )

    assert endpoint == (
        "https://mainnet.helius-rpc.com/?api-key=fresh-key"
    )


def test_helius_api_key_preserves_explicit_z2_host_and_appends_key():
    from urllib.parse import parse_qs, urlsplit

    secret = "z2-endpoint-secret"
    endpoint = settings._build_solana_rpc_url(
        secret,
        "https://mainnet.global.z2.helius-rpc.com/",
    )

    parsed = urlsplit(endpoint)
    assert parsed.scheme == "https"
    assert parsed.netloc == "mainnet.global.z2.helius-rpc.com"
    assert parse_qs(parsed.query) == {"api-key": [secret]}


def test_helius_api_key_preserves_matching_z2_query_without_duplication():
    secret = "z2-endpoint-secret"
    endpoint = settings._build_solana_rpc_url(
        secret,
        f"https://mainnet.global.z2.helius-rpc.com/?api-key={secret}",
    )

    from urllib.parse import parse_qs, urlsplit

    assert urlsplit(endpoint).netloc == "mainnet.global.z2.helius-rpc.com"
    assert parse_qs(urlsplit(endpoint).query) == {"api-key": [secret]}


def test_helius_api_key_rejects_mismatched_explicit_endpoint_key():
    with pytest.raises(ValueError, match="no coincide"):
        settings._build_solana_rpc_url(
            "current-secret",
            "https://mainnet.global.z2.helius-rpc.com/?api-key=stale-secret",
        )


def test_helius_api_key_rejects_insecure_explicit_helius_endpoint():
    with pytest.raises(ValueError, match="HTTPS"):
        settings._build_solana_rpc_url(
            "secret",
            "http://mainnet.global.z2.helius-rpc.com/",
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
    fresh_state, monkeypatch, tmp_path
):
    monkeypatch.setattr(
        settings, "HELIUS_RPC_MONTHLY_BUDGET_FILE",
        tmp_path / "helius_budget.json",
    )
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
    fresh_state, monkeypatch, tmp_path
):
    monkeypatch.setattr(
        settings, "HELIUS_RPC_MONTHLY_BUDGET_FILE",
        tmp_path / "helius_budget.json",
    )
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
