import json
import subprocess
from datetime import datetime, timezone

from agents import bi_market_data as market


MINT = "So11111111111111111111111111111111111111112"
POOL = "TestPool111111111111111111111111111111111111"


class FakeResponse:
    def __init__(self, status_code, payload=None, headers=None):
        self.status_code = status_code
        self._payload = payload or {}
        self.headers = headers or {}

    def json(self):
        return self._payload


def gecko_payload(rows):
    return {
        "data": {
            "attributes": {
                "ohlcv_list": rows,
            }
        }
    }


def test_gecko_normalizes_and_sorts_ohlcv():
    rows = [
        [1733400300, 2, 3, 1.5, 2.5, 100],
        [1733400000, 1, 2, 0.5, 1.5, 50],
    ]

    candles = market._normalize_gecko_rows(
        rows, MINT, POOL, "minute", 5
    )

    assert len(candles) == 2
    assert candles[0]["timestamp"] == 1733400000
    assert candles[0]["open"] == 1
    assert candles[0]["close"] == 1.5
    assert candles[0]["volume_usd"] == 50
    assert candles[0]["source"] == "geckoterminal"
    assert candles[0]["mint"] == MINT


def test_gecko_rejects_invalid_candles():
    rows = [
        [1733400000, 1, 2, 0.5, 1.5, 10],
        [1733400300, 0, 2, 0.5, 1.5, 10],
        [1733400600, 1, 0.5, 0.75, 1.5, 10],
        ["bad", 1, 2, 0.5, 1.5, 10],
        [1733400900, 1, 2, 0.5, 1.5, float("nan")],
    ]

    candles = market._normalize_gecko_rows(
        rows, MINT, POOL, "minute", 5
    )

    assert len(candles) == 1


def test_gecko_fetch_uses_token_orientation_and_usd_currency(
    monkeypatch,
):
    captured = {}

    def fake_get(url, params):
        captured["url"] = url
        captured["params"] = dict(params)
        return gecko_payload([
            [1733400000, 0.001, 0.002, 0.0009, 0.0015, 250],
        ])

    monkeypatch.setattr(market, "_gecko_get_json", fake_get)

    candles = market.fetch_gecko_ohlcv(
        MINT,
        POOL,
        from_timestamp=1733399000,
        to_timestamp=1733401000,
        max_pages=1,
    )

    assert len(candles) == 1
    assert captured["params"]["token"] == MINT
    assert captured["params"]["currency"] == "usd"
    assert captured["params"]["aggregate"] == 5
    assert captured["url"].endswith(
        f"/networks/solana/pools/{POOL}/ohlcv/minute"
    )


def test_gecko_paginates_back_until_start_is_covered(monkeypatch):
    calls = []

    def fake_get(url, params):
        calls.append(dict(params))
        if len(calls) == 1:
            return gecko_payload([
                [300, 3, 4, 2, 3.5, 30],
                [200, 2, 3, 1, 2.5, 20],
            ])
        return gecko_payload([
            [100, 1, 2, 0.5, 1.5, 10],
            [50, 1, 2, 0.5, 1, 5],
        ])

    monkeypatch.setattr(market, "_gecko_get_json", fake_get)

    candles = market.fetch_gecko_ohlcv(
        MINT,
        POOL,
        from_timestamp=100,
        to_timestamp=400,
        limit=2,
        max_pages=3,
    )

    assert len(calls) == 2
    assert calls[1]["before_timestamp"] == 199
    assert [item["timestamp"] for item in candles] == [100, 200, 300]


def test_gecko_retries_http_429(monkeypatch):
    responses = [
        FakeResponse(429, headers={"Retry-After": "0"}),
        FakeResponse(200, gecko_payload([
            [1733400000, 1, 2, 0.5, 1.5, 10],
        ])),
    ]
    calls = []

    def fake_get(*args, **kwargs):
        calls.append(kwargs)
        return responses.pop(0)

    monkeypatch.setattr(market, "_respect_gecko_rate_limit", lambda: None)
    monkeypatch.setattr(market.requests, "get", fake_get)
    monkeypatch.setattr(market.time, "sleep", lambda _: None)
    monkeypatch.setattr(market, "GECKO_MAX_RETRIES", 1)

    payload = market._gecko_get_json("https://example.invalid", {})

    assert len(calls) == 2
    assert payload["data"]["attributes"]["ohlcv_list"]


def test_append_candles_allows_final_version_after_provisional(tmp_path):
    output = tmp_path / "market_ohlcv.jsonl"
    timestamp = 1796391900

    provisional = market._normalize_gecko_rows(
        [[timestamp, 1.0, 1.2, 0.9, 1.1, 100.0]],
        MINT, POOL, "minute", 5,
    )[0]
    provisional["source_observed_at"] = datetime.fromtimestamp(
        timestamp + 299, timezone.utc
    ).isoformat()

    final = dict(provisional)
    final["close"] = 1.15
    final["source_observed_at"] = datetime.fromtimestamp(
        timestamp + 301, timezone.utc
    ).isoformat()

    assert market.append_candles([provisional], output) == 1
    assert market.append_candles([final], output) == 1
    assert market.append_candles([final], output) == 0

    rows = [
        json.loads(line)
        for line in output.read_text(encoding="utf-8").splitlines()
    ]
    assert len(rows) == 2
    assert rows[0]["source_observed_at"] == provisional["source_observed_at"]
    assert rows[1]["source_observed_at"] == final["source_observed_at"]

    key = market._backfill_entry_key(MINT, POOL, "minute", 5)
    assert market._load_valid_ohlcv_timestamps(output)[key] == {timestamp}


def test_existing_tracking_reconciles_and_recovers_first_missing_candle(
    tmp_path, monkeypatch
):
    history_file = tmp_path / "scout_history.json"
    output_file = tmp_path / "market_ohlcv.jsonl"
    state_file = tmp_path / "bi_backfill_state.json"

    first_contact = 1796391750
    first_candle = 1796391900
    now_epoch = first_contact + 3600
    expires_at = first_contact + int(
        market.settings.PAPER_MAX_HOLD_HOURS * 3600
    )

    history_record = {
        "first_seen_at": datetime.fromtimestamp(
            first_contact, timezone.utc
        ).isoformat(),
        "first_market_observation_at": datetime.fromtimestamp(
            first_contact, timezone.utc
        ).isoformat(),
        "first_market_pair_address": POOL,
    }
    history_file.write_text(
        json.dumps({MINT: history_record}),
        encoding="utf-8",
    )

    key = market._backfill_entry_key(MINT, POOL, "minute", 5)
    timestamps = [first_candle + offset * 300 for offset in range(7)]
    rows = []

    for timestamp in timestamps:
        candle = market._normalize_gecko_rows(
            [[timestamp, 1.0, 1.2, 0.9, 1.1, 100.0]],
            MINT, POOL, "minute", 5,
        )[0]
        observed_offset = (
            221 if timestamp == first_candle + 1200 else 301
        )
        candle["source_observed_at"] = datetime.fromtimestamp(
            timestamp + observed_offset, timezone.utc
        ).isoformat()
        rows.append(candle)

    output_file.write_text(
        "".join(json.dumps(row) + "\n" for row in rows),
        encoding="utf-8",
    )

    state = {
        "version": market.BACKFILL_STATE_VERSION,
        "entries": {
            key: {
                "mint": MINT,
                "pool_address": POOL,
                "timeframe": "minute",
                "aggregate": 5,
                "status": "COMPLETED",
                "next_cursor": None,
            }
        },
        "tracking": {
            key: {
                "mint": MINT,
                "pool_address": POOL,
                "timeframe": "minute",
                "aggregate": 5,
                "status": "ACTIVE",
                "backfill_status": "COMPLETED",
                "first_market_observation_at": history_record[
                    "first_market_observation_at"
                ],
                "start_timestamp": first_candle,
                "expires_at": expires_at,
                "next_timestamp": first_candle + 2100,
                "last_observed_timestamp": first_candle + 1800,
                "last_queried_at": None,
                "candles_received_total": 6,
                "candles_added_total": 6,
                "missing_intervals_total": 0,
            }
        },
    }
    market.save_backfill_state(state, state_file)

    eligible = [(
        MINT, history_record, POOL, "FIRST_MARKET_OBSERVATION"
    )]

    loaded = market.load_backfill_state(state_file)
    created = market._ensure_tracking_entries(
        eligible,
        loaded,
        output_file,
        now_epoch,
        state_path=state_file,
    )
    assert created == set()

    reconciled = market.load_backfill_state(state_file)["tracking"][key]
    assert reconciled["next_timestamp"] == first_candle + 1200
    assert reconciled["missing_intervals_total"] == 1

    final_candle = market._normalize_gecko_rows(
        [[first_candle + 1200, 1.0, 1.3, 0.9, 1.2, 110.0]],
        MINT, POOL, "minute", 5,
    )[0]
    final_candle["source_observed_at"] = datetime.fromtimestamp(
        now_epoch, timezone.utc
    ).isoformat()

    def fake_fetch(**kwargs):
        assert kwargs["from_timestamp"] == first_candle + 1200
        kwargs["request_budget"]["used"] += 1
        return _backfill_page(
            [final_candle],
            oldest_timestamp=first_candle + 1200,
        )

    monkeypatch.setattr(market, "fetch_gecko_ohlcv", fake_fetch)

    results = market._collect_tracking_market_data(
        state=market.load_backfill_state(state_file),
        budget={"max_requests": 2, "used": 0},
        output_path=output_file,
        current_epoch=now_epoch,
        state_path=state_file,
    )

    assert results[0]["candles_added"] == 1

    final_state = market.load_backfill_state(state_file)
    tracking = final_state["tracking"][key]
    assert tracking["missing_intervals_total"] == 0
    assert tracking["last_observed_timestamp"] == first_candle + 1800
    assert tracking["next_timestamp"] == first_candle + 2100

    saved = [
        json.loads(line)
        for line in output_file.read_text(encoding="utf-8").splitlines()
    ]
    target_rows = [
        row for row in saved
        if row["timestamp"] == first_candle + 1200
    ]
    assert len(target_rows) == 2
    assert sum(
        row["source_observed_at"] == final_candle["source_observed_at"]
        for row in target_rows
    ) == 1


def test_append_candles_is_idempotent(tmp_path):
    output = tmp_path / "market_ohlcv.jsonl"
    rows = market._normalize_gecko_rows(
        [[1733400000, 1, 2, 0.5, 1.5, 10]],
        MINT,
        POOL,
        "minute",
        5,
    )

    assert market.append_candles(rows, output) == 1
    assert market.append_candles(rows, output) == 0

    saved = [
        json.loads(line)
        for line in output.read_text(encoding="utf-8").splitlines()
    ]
    assert len(saved) == 1


def test_gmgn_disabled_by_default_does_not_start_cli(monkeypatch):
    monkeypatch.setattr(market, "GMGN_ENABLED", False)

    def should_not_run(*args, **kwargs):
        raise AssertionError("GMGN CLI should not run")

    monkeypatch.setattr(market.subprocess, "run", should_not_run)

    result = market.fetch_gmgn_kline(MINT)

    assert result["status"] == "DISABLED"
    assert result["candles"] == []


def test_gmgn_requires_api_key(monkeypatch):
    monkeypatch.setattr(market, "GMGN_ENABLED", True)
    monkeypatch.setattr(market, "GMGN_API_KEY", "")

    result = market.fetch_gmgn_kline(MINT)

    assert result["status"] == "NOT_CONFIGURED"
    assert result["candles"] == []


def test_gmgn_kline_uses_read_only_cli_and_normalizes_output(
    monkeypatch,
):
    monkeypatch.setattr(market, "GMGN_ENABLED", True)
    monkeypatch.setattr(market, "GMGN_API_KEY", "test-key")

    commands = []

    monkeypatch.setattr(
        market.shutil,
        "which",
        lambda executable: "/usr/local/bin/gmgn-cli",
    )

    class Completed:
        returncode = 0
        stdout = json.dumps({
            "list": [{
                "time": 1733400000,
                "open": "0.001",
                "high": "0.002",
                "low": "0.0009",
                "close": "0.0015",
                "volume": "100000",
                "amount": "250",
            }]
        })
        stderr = ""

    def fake_run(command, **kwargs):
        commands.append(command)
        return Completed()

    monkeypatch.setattr(market.subprocess, "run", fake_run)

    result = market.fetch_gmgn_kline(
        MINT,
        resolution="5m",
        from_timestamp=1733399000,
        to_timestamp=1733401000,
    )

    assert result["status"] == "OK"
    assert result["candles"][0]["volume_usd"] == 250
    assert result["candles"][0]["volume_token"] == 100000
    assert commands[0][1:4] == ["market", "kline", "--chain"]
    assert "swap" not in commands[0]
    assert "--address" in commands[0]


def test_gmgn_rejects_invalid_candle_prices():
    candles = market._normalize_gmgn_rows(
        [{
            "time": 1733400000,
            "open": "0",
            "high": "2",
            "low": "0.5",
            "close": "1",
            "volume": "100",
            "amount": "20",
        }],
        MINT,
        "5m",
    )

    assert candles == []


def test_collect_gecko_reports_no_data_without_corrupting_file(
    tmp_path, monkeypatch
):
    output = tmp_path / "market_ohlcv.jsonl"

    monkeypatch.setattr(
        market, "fetch_gecko_ohlcv", lambda **kwargs: []
    )

    result = market.collect_gecko_ohlcv(
        MINT,
        POOL,
        output_path=output,
    )

    assert result["status"] == "NO_DATA"
    assert result["candles_added"] == 0
    assert not output.exists()



def test_gecko_request_budget_counts_real_retries(monkeypatch):
    responses = [
        FakeResponse(429, headers={"Retry-After": "0"}),
        FakeResponse(200, gecko_payload([])),
    ]
    calls = []

    def fake_get(*args, **kwargs):
        calls.append(True)
        return responses.pop(0)

    monkeypatch.setattr(
        market, "_respect_gecko_rate_limit", lambda: None
    )
    monkeypatch.setattr(market.requests, "get", fake_get)
    monkeypatch.setattr(market.time, "sleep", lambda _: None)
    monkeypatch.setattr(market, "GECKO_MAX_RETRIES", 2)

    budget = {"max_requests": 1, "used": 0}

    try:
        market._gecko_get_json(
            "https://example.invalid",
            {},
            request_budget=budget,
        )
    except market.MarketDataProviderError as exc:
        assert "BI_REQUEST_BUDGET_EXHAUSTED" in str(exc)
    else:
        raise AssertionError("Expected request budget exhaustion")

    assert len(calls) == 1
    assert budget["used"] == 1


def test_collect_pending_market_data_uses_saved_pool_and_budget(
    tmp_path, monkeypatch
):
    history_file = tmp_path / "scout_history.json"
    output_file = tmp_path / "market_ohlcv.jsonl"

    history_file.write_text(json.dumps({
        MINT: {
            "first_seen_at": "2026-12-01T00:00:00+00:00",
            "first_market_observation_at": (
                "2026-12-01T00:05:00+00:00"
            ),
            "first_market_pair_address": "FirstPoolAddress",
            "last_pair_address": POOL,
        },
        "MissingPoolMint": {
            "first_seen_at": "2026-12-01T00:00:00+00:00",
        },
    }), encoding="utf-8")

    monkeypatch.setattr(
        market.settings, "BI_MARKET_DATA_ENABLED", True
    )

    captured = {}

    candles = market._normalize_gecko_rows(
        [[1796083500, 1, 2, 0.5, 1.5, 10]],
        MINT,
        "FirstPoolAddress",
        "minute",
        5,
    )

    def fake_fetch(**kwargs):
        captured.update(kwargs)
        kwargs["request_budget"]["used"] += 1
        return _backfill_page(
            candles,
            oldest_timestamp=1796083500,
            reached_start=True,
        )

    monkeypatch.setattr(market, "fetch_gecko_ohlcv", fake_fetch)

    result = market.collect_pending_market_data(
        history_path=history_file,
        output_path=output_file,
        max_requests=2,
        now=datetime(2026, 12, 1, tzinfo=timezone.utc),
    )

    assert result["requests_used"] == 1
    assert result["candles_added"] == 1
    assert captured["mint"] == MINT
    assert captured["pool_address"] == "FirstPoolAddress"
    assert captured["max_pages"] == 1
    assert captured["timeframe"] == "minute"
    assert captured["aggregate"] == 5

    statuses = {
        item["mint"]: item["status"]
        for item in result["tokens"]
    }
    assert statuses[MINT] == "OK"

    first_result = next(
        item for item in result["tokens"] if item["mint"] == MINT
    )
    assert first_result["pool_source"] == "FIRST_MARKET_OBSERVATION"
    assert first_result["pool_address"] == "FirstPoolAddress"
    assert statuses["MissingPoolMint"] == "MISSING_POOL_ADDRESS"
    assert output_file.exists()



def test_collect_pending_market_data_prioritizes_newest_and_reports_partial(
    tmp_path, monkeypatch
):
    history_file = tmp_path / "scout_history.json"
    output_file = tmp_path / "market_ohlcv.jsonl"

    history = {}

    for index in range(4):
        mint = f"HistoricalMint{index}"
        pool = f"HistoricalPool{index}"
        observed_at = (
            f"2026-11-{20 + index:02d}T12:00:00+00:00"
        )
        history[mint] = {
            "first_seen_at": observed_at,
            "first_market_observation_at": observed_at,
            "first_market_pair_address": pool,
        }

    newest_mint = "NewestDiscoveryMint"
    newest_pool = "NewestDiscoveryPool"
    newest_at = "2026-12-04T13:42:32.816199+00:00"

    # Se inserta al final para demostrar que no depende del orden del dict.
    history[newest_mint] = {
        "first_seen_at": "2026-12-04T13:42:32+00:00",
        "first_market_observation_at": newest_at,
        "first_market_pair_address": newest_pool,
    }

    history_file.write_text(
        json.dumps(history),
        encoding="utf-8",
    )

    monkeypatch.setattr(
        market.settings, "BI_MARKET_DATA_ENABLED", True
    )

    calls = []

    def fake_fetch(**kwargs):
        calls.append(kwargs["mint"])
        kwargs["request_budget"]["used"] += 1
        return _backfill_page([], provider_exhausted=True)

    monkeypatch.setattr(market, "fetch_gecko_ohlcv", fake_fetch)

    result = market.collect_pending_market_data(
        history_path=history_file,
        output_path=output_file,
        max_requests=2,
        now=datetime(2026, 12, 4, 13, 50, tzinfo=timezone.utc),
    )

    assert calls[0] == newest_mint
    assert len(calls) == 2
    assert result["requests_used"] == 2
    assert result["tokens_with_pool"] == 5
    assert result["status"] == "PARTIAL"
    assert any(
        item["status"] == "BUDGET_EXHAUSTED"
        for item in result["tokens"]
    )



def test_schedule_backfill_orders_recent_discoveries_before_old_history():
    newest_at = "2026-12-04T13:42:32.816199+00:00"
    older_at = "2026-11-27T09:09:05.722867+00:00"

    htlv = "HtVL2iHmUJmminnSyxmLbsyZfmgrofSaZJEJgCxmpump"
    hf7 = "Hf7ahv1PbgxZBkg6p4cSGWxb19zBF2tnFSokUKFzpump"
    suzy = "HLXa8TgMpY2Q3FCHDRHuYteAgF12H2aeSeweSr72pump"

    eligible = [
        (
            "OlderHistoricalMint",
            {
                "first_seen_at": older_at,
                "first_market_observation_at": older_at,
            },
            "OlderPool",
            "FIRST_MARKET_OBSERVATION",
        ),
        (
            htlv,
            {
                "first_seen_at": newest_at,
                "first_market_observation_at": newest_at,
            },
            "NewestPoolA",
            "FIRST_MARKET_OBSERVATION",
        ),
        (
            hf7,
            {
                "first_seen_at": newest_at,
                "first_market_observation_at": newest_at,
            },
            "NewestPoolB",
            "FIRST_MARKET_OBSERVATION",
        ),
        (
            suzy,
            {
                "first_seen_at": newest_at,
                "first_market_observation_at": newest_at,
            },
            "SuzyPool",
            "FIRST_MARKET_OBSERVATION",
        ),
    ]

    state = {
        "version": market.BACKFILL_STATE_VERSION,
        "entries": {},
    }

    scheduled = market._schedule_backfill_eligible(
        eligible,
        state,
    )

    ordered_mints = [
        item[0][0]
        for item in scheduled
    ]

    assert ordered_mints == [
        htlv,
        hf7,
        suzy,
        "OlderHistoricalMint",
    ]
    assert scheduled[0][2] is True
    assert ordered_mints.index(suzy) + 1 == 3


def test_collect_pending_market_data_rotates_historical_backfills_fairly(
    tmp_path, monkeypatch
):
    history_file = tmp_path / "scout_history.json"
    output_file = tmp_path / "market_ohlcv.jsonl"
    state_file = tmp_path / "bi_backfill_state.json"

    history = {}
    initial_state = {
        "version": market.BACKFILL_STATE_VERSION,
        "entries": {},
    }

    for index in range(4):
        mint = f"HistoricalRotationMint{index}"
        pool = f"HistoricalRotationPool{index}"
        observed_at = "2026-11-27T09:00:00+00:00"

        history[mint] = {
            "first_seen_at": observed_at,
            "first_market_observation_at": observed_at,
            "first_market_pair_address": pool,
        }

        key = market._backfill_entry_key(
            mint, pool, "minute", 5
        )
        initial_state["entries"][key] = {
            "mint": mint,
            "pool_address": pool,
            "timeframe": "minute",
            "aggregate": 5,
            "status": "IN_PROGRESS",
            "next_cursor": 2500,
        }

    history_file.write_text(
        json.dumps(history),
        encoding="utf-8",
    )
    market.save_backfill_state(initial_state, state_file)

    monkeypatch.setattr(
        market.settings, "BI_MARKET_DATA_ENABLED", True
    )

    calls = []

    def fake_fetch(**kwargs):
        calls.append(kwargs["mint"])
        kwargs["request_budget"]["used"] += 1
        return _backfill_page(
            [],
            oldest_timestamp=2000,
            next_cursor=1999,
            has_more=True,
        )

    monkeypatch.setattr(market, "fetch_gecko_ohlcv", fake_fetch)

    now = datetime.fromtimestamp(3000, timezone.utc)

    first = market.collect_pending_market_data(
        history_path=history_file,
        output_path=output_file,
        max_requests=2,
        now=now,
        state_path=state_file,
    )
    first_batch = list(calls)

    calls.clear()

    second = market.collect_pending_market_data(
        history_path=history_file,
        output_path=output_file,
        max_requests=2,
        now=now,
        state_path=state_file,
    )
    second_batch = list(calls)

    assert first["requests_used"] == 2
    assert second["requests_used"] == 2
    assert len(first_batch) == 2
    assert len(second_batch) == 2
    assert set(first_batch).isdisjoint(set(second_batch))





def test_tracking_ignores_provisional_latest_candle_and_counts_prior_gaps(
    tmp_path,
):
    history_file = tmp_path / "scout_history.json"
    output_file = tmp_path / "market_ohlcv.jsonl"
    state_file = tmp_path / "bi_backfill_state.json"

    first_contact = int(datetime(
        2026, 12, 4, 13, 42, 32, tzinfo=timezone.utc
    ).timestamp())

    first_candle = (
        (first_contact + 299) // 300
    ) * 300

    history_record = {
        "first_seen_at": datetime.fromtimestamp(
            first_contact, timezone.utc
        ).isoformat(),
        "first_market_observation_at": datetime.fromtimestamp(
            first_contact, timezone.utc
        ).isoformat(),
        "first_market_pair_address": POOL,
    }

    history_file.write_text(
        json.dumps({MINT: history_record}),
        encoding="utf-8",
    )

    key = market._backfill_entry_key(
        MINT, POOL, "minute", 5
    )

    market.save_backfill_state({
        "version": market.BACKFILL_STATE_VERSION,
        "entries": {
            key: {
                "mint": MINT,
                "pool_address": POOL,
                "timeframe": "minute",
                "aggregate": 5,
                "status": "COMPLETED",
                "next_cursor": None,
            }
        },
    }, state_file)

    # Existe un hueco real a las 13:50.
    # Las velas de 13:45, 13:55 y 14:00 son válidas.
    # La vela de 14:05 fue observada antes de su cierre.
    timestamps = (
        first_candle,
        first_candle + 600,
        first_candle + 900,
        first_candle + 1200,
    )

    rows = []

    for timestamp in timestamps:
        candles = market._normalize_gecko_rows(
            [[
                timestamp,
                1.0,
                1.2,
                0.9,
                1.1,
                100.0,
            ]],
            MINT,
            POOL,
            "minute",
            5,
        )

        candle = candles[0]

        observed_offset = (
            221
            if timestamp == first_candle + 1200
            else 301
        )

        candle["source_observed_at"] = datetime.fromtimestamp(
            timestamp + observed_offset,
            timezone.utc,
        ).isoformat()

        rows.append(candle)

    output_file.write_text(
        "".join(
            json.dumps(item) + "\n"
            for item in rows
        ),
        encoding="utf-8",
    )

    key_timestamps = market._load_valid_ohlcv_timestamps(
        output_file
    )[key]

    assert key_timestamps == {
        first_candle,
        first_candle + 600,
        first_candle + 900,
    }

    latest = market._load_latest_ohlcv_timestamps(output_file)
    assert latest[key] == first_candle + 900

    state = market.load_backfill_state(state_file)

    eligible = [(
        MINT,
        history_record,
        POOL,
        "FIRST_MARKET_OBSERVATION",
    )]

    created = market._ensure_tracking_entries(
        eligible,
        state,
        output_file,
        first_contact + 3600,
        state_path=state_file,
    )

    assert created == {key}

    saved_state = market.load_backfill_state(state_file)
    tracking = saved_state["tracking"][key]

    # Debe comenzar por el primer hueco real (13:50).
    # La consulta también podrá recuperar la vela provisional de las 14:05.
    assert tracking["last_observed_timestamp"] == (
        first_candle + 900
    )
    assert tracking["next_timestamp"] == (
        first_candle + 300
    )

    # La única ausencia histórica real fue la vela de las 13:50.
    assert tracking["missing_intervals_total"] == 1

    # El registro provisional original sigue preservado sin alteraciones.
    preserved = [
        json.loads(line)
        for line in output_file.read_text(
            encoding="utf-8"
        ).splitlines()
    ]
    provisional = next(
        item for item in preserved
        if item["timestamp"] == first_candle + 1200
    )
    assert provisional["source_observed_at"] == (
        datetime.fromtimestamp(
            first_candle + 1200 + 221,
            timezone.utc,
        ).isoformat()
    )


def test_completed_backfill_starts_independent_24h_tracking(
    tmp_path, monkeypatch
):
    history_file = tmp_path / "scout_history.json"
    output_file = tmp_path / "market_ohlcv.jsonl"
    state_file = tmp_path / "bi_backfill_state.json"

    first_contact = 1796391750
    first_candle = 1796391900
    now_epoch = first_contact + 3600

    history_file.write_text(
        json.dumps({
            MINT: {
                "first_seen_at": datetime.fromtimestamp(
                    first_contact, timezone.utc
                ).isoformat(),
                "first_market_observation_at": datetime.fromtimestamp(
                    first_contact, timezone.utc
                ).isoformat(),
                "first_market_pair_address": POOL,
            }
        }),
        encoding="utf-8",
    )

    key = market._backfill_entry_key(
        MINT, POOL, "minute", 5
    )

    market.save_backfill_state({
        "version": market.BACKFILL_STATE_VERSION,
        "entries": {
            key: {
                "mint": MINT,
                "pool_address": POOL,
                "timeframe": "minute",
                "aggregate": 5,
                "status": "COMPLETED",
                "next_cursor": None,
            },
        },
    }, state_file)

    prior = market._normalize_gecko_rows(
        [[first_candle, 1, 2, 0.5, 1.5, 10]],
        MINT,
        POOL,
        "minute",
        5,
    )[0]
    prior["source_observed_at"] = datetime.fromtimestamp(
        first_candle + 360,
        timezone.utc,
    ).isoformat()

    output_file.write_text(
        json.dumps(prior) + "\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(
        market.settings, "BI_MARKET_DATA_ENABLED", True
    )

    captured = {}

    def fake_fetch(**kwargs):
        captured.update(kwargs)
        kwargs["request_budget"]["used"] += 1

        rows = [
            [
                first_candle + 300,
                1.5, 1.8, 1.4, 1.7, 20,
            ],
            [
                first_candle + 600,
                1.7, 1.9, 1.6, 1.8, 25,
            ],
        ]

        candles = market._normalize_gecko_rows(
            rows, MINT, POOL, "minute", 5
        )

        for candle in candles:
            candle["source_observed_at"] = datetime.fromtimestamp(
                now_epoch,
                timezone.utc,
            ).isoformat()

        return _backfill_page(
            candles,
            oldest_timestamp=first_candle + 300,
            reached_start=True,
        )

    monkeypatch.setattr(
        market,
        "fetch_gecko_ohlcv",
        fake_fetch,
    )

    now = datetime.fromtimestamp(
        now_epoch,
        timezone.utc,
    )

    result = market.collect_pending_market_data(
        history_path=history_file,
        output_path=output_file,
        max_requests=3,
        now=now,
        state_path=state_file,
    )

    expected_start = first_candle + 300
    expected_end = (
        (now_epoch // 300) * 300
    ) - 300

    assert captured["mint"] == MINT
    assert captured["pool_address"] == POOL
    assert captured["from_timestamp"] == expected_start
    assert captured["to_timestamp"] == expected_end
    assert captured["aggregate"] == 5
    assert captured["max_pages"] == 1

    assert result["requests_used"] == 1
    assert result["requests_limit"] == 3
    assert result["candles_added"] == 2

    state = market.load_backfill_state(state_file)
    tracking = state["tracking"][key]

    assert tracking["status"] == "ACTIVE"
    assert tracking["start_timestamp"] == (
        (first_contact + 299) // 300
    ) * 300
    assert tracking["expires_at"] == (
        first_contact
        + int(market.settings.PAPER_MAX_HOLD_HOURS * 3600)
    )
    assert tracking["last_observed_timestamp"] == (
        first_candle + 600
    )
    assert tracking["next_timestamp"] == first_candle + 900
    assert tracking["candles_received_total"] == 2
    assert tracking["candles_added_total"] == 2
    assert tracking["missing_intervals_total"] == 0

    saved = [
        json.loads(line)
        for line in output_file.read_text(
            encoding="utf-8"
        ).splitlines()
    ]
    assert len(saved) == 3


def test_tracking_expires_after_24h_without_provider_request(
    tmp_path, monkeypatch
):
    history_file = tmp_path / "scout_history.json"
    output_file = tmp_path / "market_ohlcv.jsonl"
    state_file = tmp_path / "bi_backfill_state.json"

    first_contact = 1796391750
    expires_at = first_contact + int(
        market.settings.PAPER_MAX_HOLD_HOURS * 3600
    )
    now = datetime.fromtimestamp(
        expires_at + 1,
        timezone.utc,
    )

    history_file.write_text(
        json.dumps({
            MINT: {
                "first_seen_at": datetime.fromtimestamp(
                    first_contact, timezone.utc
                ).isoformat(),
                "first_market_observation_at": datetime.fromtimestamp(
                    first_contact, timezone.utc
                ).isoformat(),
                "first_market_pair_address": POOL,
            }
        }),
        encoding="utf-8",
    )

    key = market._backfill_entry_key(
        MINT, POOL, "minute", 5
    )

    market.save_backfill_state({
        "version": market.BACKFILL_STATE_VERSION,
        "entries": {
            key: {
                "mint": MINT,
                "pool_address": POOL,
                "timeframe": "minute",
                "aggregate": 5,
                "status": "COMPLETED",
                "next_cursor": None,
            },
        },
    }, state_file)

    monkeypatch.setattr(
        market.settings, "BI_MARKET_DATA_ENABLED", True
    )

    def should_not_fetch(**kwargs):
        raise AssertionError(
            "No deben realizarse solicitudes después de 24 horas."
        )

    monkeypatch.setattr(
        market,
        "fetch_gecko_ohlcv",
        should_not_fetch,
    )

    result = market.collect_pending_market_data(
        history_path=history_file,
        output_path=output_file,
        max_requests=4,
        now=now,
        state_path=state_file,
    )

    assert result["requests_used"] == 0

    state = market.load_backfill_state(state_file)
    tracking = state["tracking"][key]

    assert tracking["status"] == "EXPIRED"
    assert tracking["expiration_reason"] == (
        "WINDOW_ELAPSED_BEFORE_TRACKING"
    )
    assert tracking["expires_at"] == expires_at


def test_existing_active_tracking_expires_without_provider_request(
    tmp_path, monkeypatch
):
    history_file = tmp_path / "scout_history.json"
    output_file = tmp_path / "market_ohlcv.jsonl"
    state_file = tmp_path / "bi_backfill_state.json"

    first_contact = 1796391750
    start_timestamp = (
        (first_contact + 299) // 300
    ) * 300
    expires_at = first_contact + int(
        market.settings.PAPER_MAX_HOLD_HOURS * 3600
    )
    now = datetime.fromtimestamp(
        expires_at + 1,
        timezone.utc,
    )

    history_record = {
        "first_seen_at": datetime.fromtimestamp(
            first_contact, timezone.utc
        ).isoformat(),
        "first_market_observation_at": datetime.fromtimestamp(
            first_contact, timezone.utc
        ).isoformat(),
        "first_market_pair_address": POOL,
    }

    history_file.write_text(
        json.dumps({MINT: history_record}),
        encoding="utf-8",
    )

    key = market._backfill_entry_key(
        MINT, POOL, "minute", 5
    )

    tracking = {
        "mint": MINT,
        "pool_address": POOL,
        "timeframe": "minute",
        "aggregate": 5,
        "status": "ACTIVE",
        "backfill_status": "COMPLETED",
        "start_timestamp": start_timestamp,
        "expires_at": expires_at,
        "next_timestamp": start_timestamp,
        "last_observed_timestamp": None,
        "last_queried_at": None,
        "candles_received_total": 0,
        "candles_added_total": 0,
        "missing_intervals_total": 0,
    }

    market.save_backfill_state({
        "version": market.BACKFILL_STATE_VERSION,
        "entries": {
            key: {
                "mint": MINT,
                "pool_address": POOL,
                "timeframe": "minute",
                "aggregate": 5,
                "status": "COMPLETED",
                "next_cursor": None,
            },
        },
        "tracking": {
            key: tracking,
        },
    }, state_file)

    monkeypatch.setattr(
        market.settings, "BI_MARKET_DATA_ENABLED", True
    )

    def should_not_fetch(**kwargs):
        raise AssertionError(
            "No deben realizarse solicitudes después del vencimiento."
        )

    monkeypatch.setattr(
        market, "fetch_gecko_ohlcv", should_not_fetch
    )

    result = market.collect_pending_market_data(
        history_path=history_file,
        output_path=output_file,
        max_requests=4,
        now=now,
        state_path=state_file,
    )

    assert result["requests_used"] == 0

    saved = market.load_backfill_state(state_file)
    expired = saved["tracking"][key]

    assert expired["status"] == "EXPIRED"
    assert expired["expiration_reason"] == "WINDOW_ELAPSED"


def test_expired_tracking_is_never_reactivated(
    tmp_path, monkeypatch
):
    history_file = tmp_path / "scout_history.json"
    output_file = tmp_path / "market_ohlcv.jsonl"
    state_file = tmp_path / "bi_backfill_state.json"

    first_contact = 1796391750
    start_timestamp = (
        (first_contact + 299) // 300
    ) * 300
    expires_at = first_contact + int(
        market.settings.PAPER_MAX_HOLD_HOURS * 3600
    )
    now = datetime.fromtimestamp(
        expires_at + 1,
        timezone.utc,
    )

    history_record = {
        "first_seen_at": datetime.fromtimestamp(
            first_contact, timezone.utc
        ).isoformat(),
        "first_market_observation_at": datetime.fromtimestamp(
            first_contact, timezone.utc
        ).isoformat(),
        "first_market_pair_address": POOL,
    }

    history_file.write_text(
        json.dumps({MINT: history_record}),
        encoding="utf-8",
    )

    key = market._backfill_entry_key(
        MINT, POOL, "minute", 5
    )

    tracking = {
        "mint": MINT,
        "pool_address": POOL,
        "timeframe": "minute",
        "aggregate": 5,
        "status": "EXPIRED",
        "expiration_reason": "WINDOW_ELAPSED",
        "backfill_status": "COMPLETED",
        "start_timestamp": start_timestamp,
        "expires_at": expires_at,
        "next_timestamp": start_timestamp,
        "last_observed_timestamp": None,
        "last_queried_at": None,
        "candles_received_total": 0,
        "candles_added_total": 0,
        "missing_intervals_total": 0,
    }

    market.save_backfill_state({
        "version": market.BACKFILL_STATE_VERSION,
        "entries": {
            key: {
                "mint": MINT,
                "pool_address": POOL,
                "timeframe": "minute",
                "aggregate": 5,
                "status": "COMPLETED",
                "next_cursor": None,
            },
        },
        "tracking": {
            key: tracking,
        },
    }, state_file)

    monkeypatch.setattr(
        market.settings, "BI_MARKET_DATA_ENABLED", True
    )

    def should_not_fetch(**kwargs):
        raise AssertionError(
            "Un tracking EXPIRED no debe reactivarse ni consultar."
        )

    monkeypatch.setattr(
        market, "fetch_gecko_ohlcv", should_not_fetch
    )

    result = market.collect_pending_market_data(
        history_path=history_file,
        output_path=output_file,
        max_requests=4,
        now=now,
        state_path=state_file,
    )

    assert result["requests_used"] == 0

    saved = market.load_backfill_state(state_file)
    terminal = saved["tracking"][key]

    assert terminal["status"] == "EXPIRED"
    assert terminal["expiration_reason"] == "WINDOW_ELAPSED"


def test_backfill_budget_exhaustion_does_not_reference_missing_index(
    tmp_path, monkeypatch
):
    history_file = tmp_path / "scout_history.json"
    output_file = tmp_path / "market_ohlcv.jsonl"

    first_seen = "2026-12-04T13:00:00+00:00"
    history_file.write_text(
        json.dumps({
            "BudgetMintA": {
                "first_seen_at": first_seen,
                "first_market_observation_at": first_seen,
                "first_market_pair_address": "BudgetPoolA",
            },
            "BudgetMintB": {
                "first_seen_at": first_seen,
                "first_market_observation_at": first_seen,
                "first_market_pair_address": "BudgetPoolB",
            },
        }),
        encoding="utf-8",
    )

    monkeypatch.setattr(
        market.settings, "BI_MARKET_DATA_ENABLED", True
    )

    calls = []

    def fake_fetch(**kwargs):
        calls.append(kwargs["mint"])
        kwargs["request_budget"]["used"] += 1
        raise market.MarketDataProviderError(
            "BI_REQUEST_BUDGET_EXHAUSTED"
        )

    monkeypatch.setattr(
        market,
        "fetch_gecko_ohlcv",
        fake_fetch,
    )

    result = market.collect_pending_market_data(
        history_path=history_file,
        output_path=output_file,
        max_requests=1,
        now=datetime(2026, 12, 4, 14, 0, tzinfo=timezone.utc),
    )

    assert len(calls) == 1
    assert result["requests_used"] == 1
    assert result["status"] == "PARTIAL"
    assert any(
        item["status"] == "BUDGET_EXHAUSTED"
        for item in result["tokens"]
    )



def test_collect_pending_market_data_disabled_does_not_fetch(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(
        market.settings, "BI_MARKET_DATA_ENABLED", False
    )

    def should_not_fetch(**kwargs):
        raise AssertionError("Provider must not be called")

    monkeypatch.setattr(
        market, "fetch_gecko_ohlcv", should_not_fetch
    )

    result = market.collect_pending_market_data(
        history_path=tmp_path / "missing.json",
        output_path=tmp_path / "output.jsonl",
    )

    assert result["status"] == "DISABLED"
    assert result["requests_used"] == 0


def test_collect_pending_market_data_falls_back_to_last_pool(
    tmp_path, monkeypatch
):
    history_file = tmp_path / "scout_history.json"
    output_file = tmp_path / "market_ohlcv.jsonl"

    history_file.write_text(json.dumps({
        MINT: {
            "first_seen_at": "2026-12-01T00:00:00+00:00",
            "first_market_observation_at": (
                "2026-12-01T00:05:00+00:00"
            ),
            "last_pair_address": POOL,
        },
    }), encoding="utf-8")

    monkeypatch.setattr(
        market.settings, "BI_MARKET_DATA_ENABLED", True
    )

    captured = {}

    def fake_fetch(**kwargs):
        captured.update(kwargs)
        kwargs["request_budget"]["used"] += 1
        return _backfill_page(
            [],
            provider_exhausted=True,
        )

    monkeypatch.setattr(market, "fetch_gecko_ohlcv", fake_fetch)

    result = market.collect_pending_market_data(
        history_path=history_file,
        output_path=output_file,
        max_requests=2,
        now=datetime(2026, 12, 1, tzinfo=timezone.utc),
    )

    assert captured["pool_address"] == POOL

    token_result = next(
        item for item in result["tokens"] if item["mint"] == MINT
    )

    assert token_result["status"] == "NO_DATA"
    assert token_result["pool_source"] == (
        "LAST_MARKET_OBSERVATION_FALLBACK"
    )
    assert result["requests_used"] == 1


def test_backfill_state_missing_file_returns_empty_versioned_state(tmp_path):
    path = tmp_path / "bi_backfill_state.json"
    state = market.load_backfill_state(path)

    assert state == {
        "version": market.BACKFILL_STATE_VERSION,
        "entries": {},
    }
    assert not path.exists()


def test_backfill_state_round_trip(tmp_path):
    path = tmp_path / "bi_backfill_state.json"
    entry = {
        "mint": MINT,
        "pool_address": POOL,
        "timeframe": "minute",
        "aggregate": 5,
        "status": "IN_PROGRESS",
        "next_cursor": 1733400000,
    }
    key = market._backfill_entry_key(MINT, POOL, "minute", 5)
    state = {
        "version": market.BACKFILL_STATE_VERSION,
        "entries": {key: entry},
    }

    assert market.save_backfill_state(state, path) == path
    assert market.load_backfill_state(path) == state


def test_backfill_state_corrupt_file_raises_without_reset(tmp_path):
    path = tmp_path / "bi_backfill_state.json"
    path.write_text("{invalid json", encoding="utf-8")

    try:
        market.load_backfill_state(path)
    except ValueError as exc:
        assert "No se puede cargar" in str(exc)
    else:
        raise AssertionError("El estado corrupto debió rechazarse.")

    assert path.read_text(encoding="utf-8") == "{invalid json"


def test_backfill_state_rejects_inconsistent_entry_identity(tmp_path):
    state = {
        "version": market.BACKFILL_STATE_VERSION,
        "entries": {
            "wrong-key": {
                "mint": MINT,
                "pool_address": POOL,
                "timeframe": "minute",
                "aggregate": 5,
                "status": "PENDING",
                "next_cursor": None,
            }
        },
    }

    try:
        market.save_backfill_state(
            state, tmp_path / "bi_backfill_state.json"
        )
    except ValueError as exc:
        assert "Identidad" in str(exc)
    else:
        raise AssertionError("La identidad inconsistente debió rechazarse.")


def test_backfill_state_atomic_failure_preserves_original_file(
    tmp_path, monkeypatch
):
    path = tmp_path / "bi_backfill_state.json"
    original = {
        "version": market.BACKFILL_STATE_VERSION,
        "entries": {},
    }
    market.save_backfill_state(original, path)

    def fail_replace(source, destination):
        raise OSError("simulated replace failure")

    monkeypatch.setattr(market.os, "replace", fail_replace)

    try:
        market.save_backfill_state(original, path)
    except OSError as exc:
        assert "simulated" in str(exc)
    else:
        raise AssertionError("La escritura debió fallar.")

    assert market.load_backfill_state(path) == original
    assert list(tmp_path.glob(".bi_backfill_state.json.*.tmp")) == []


def test_gecko_pagination_metadata_exposes_next_cursor(
    monkeypatch,
):
    calls = []

    def fake_get(url, params):
        calls.append(dict(params))
        return gecko_payload([
            [300, 3, 4, 2, 3.5, 30],
            [200, 2, 3, 1, 2.5, 20],
        ])

    monkeypatch.setattr(market, "_gecko_get_json", fake_get)

    result = market.fetch_gecko_ohlcv(
        MINT,
        POOL,
        from_timestamp=100,
        to_timestamp=400,
        limit=2,
        max_pages=1,
        return_metadata=True,
    )

    assert len(result["candles"]) == 2
    assert len(calls) == 1
    assert result["pagination"] == {
        "pages_fetched": 1,
        "oldest_timestamp": 200,
        "next_cursor": 199,
        "reached_start": False,
        "provider_exhausted": False,
        "has_more": True,
        "pagination_error": False,
        "stop_reason": "PAGE_LIMIT",
    }


def test_gecko_pagination_metadata_detects_reached_start(
    monkeypatch,
):
    monkeypatch.setattr(
        market,
        "_gecko_get_json",
        lambda url, params: gecko_payload([
            [200, 2, 3, 1, 2.5, 20],
            [100, 1, 2, 0.5, 1.5, 10],
        ]),
    )

    result = market.fetch_gecko_ohlcv(
        MINT,
        POOL,
        from_timestamp=100,
        to_timestamp=300,
        limit=2,
        max_pages=3,
        return_metadata=True,
    )

    metadata = result["pagination"]
    assert metadata["reached_start"] is True
    assert metadata["has_more"] is False
    assert metadata["next_cursor"] is None
    assert metadata["stop_reason"] == "START_REACHED"


def test_gecko_pagination_metadata_detects_provider_exhaustion(
    monkeypatch,
):
    monkeypatch.setattr(
        market,
        "_gecko_get_json",
        lambda url, params: gecko_payload([
            [300, 3, 4, 2, 3.5, 30],
        ]),
    )

    result = market.fetch_gecko_ohlcv(
        MINT,
        POOL,
        from_timestamp=100,
        to_timestamp=400,
        limit=2,
        max_pages=3,
        return_metadata=True,
    )

    metadata = result["pagination"]
    assert metadata["provider_exhausted"] is True
    assert metadata["reached_start"] is False
    assert metadata["has_more"] is False
    assert metadata["next_cursor"] is None
    assert metadata["stop_reason"] == "PROVIDER_EXHAUSTED"


def test_gecko_pagination_metadata_detects_empty_page(
    monkeypatch,
):
    monkeypatch.setattr(
        market,
        "_gecko_get_json",
        lambda url, params: gecko_payload([]),
    )

    result = market.fetch_gecko_ohlcv(
        MINT,
        POOL,
        from_timestamp=100,
        to_timestamp=400,
        max_pages=2,
        return_metadata=True,
    )

    metadata = result["pagination"]
    assert result["candles"] == []
    assert metadata["pages_fetched"] == 1
    assert metadata["provider_exhausted"] is True
    assert metadata["has_more"] is False
    assert metadata["stop_reason"] == "EMPTY_PAGE"


def test_gecko_default_return_type_remains_list(monkeypatch):
    monkeypatch.setattr(
        market,
        "_gecko_get_json",
        lambda url, params: gecko_payload([
            [300, 3, 4, 2, 3.5, 30],
        ]),
    )

    result = market.fetch_gecko_ohlcv(
        MINT,
        POOL,
        from_timestamp=100,
        to_timestamp=400,
        max_pages=1,
    )

    assert isinstance(result, list)
    assert len(result) == 1


def _backfill_page(
    candles,
    *,
    oldest_timestamp=None,
    next_cursor=None,
    reached_start=False,
    provider_exhausted=False,
    has_more=False,
):
    if reached_start:
        reason = "START_REACHED"
    elif provider_exhausted:
        reason = "PROVIDER_EXHAUSTED"
    elif has_more:
        reason = "PAGE_LIMIT"
    else:
        reason = "EMPTY_PAGE"

    return {
        "candles": candles,
        "pagination": {
            "pages_fetched": 1,
            "oldest_timestamp": oldest_timestamp,
            "next_cursor": next_cursor,
            "reached_start": reached_start,
            "provider_exhausted": provider_exhausted,
            "has_more": has_more,
            "pagination_error": False,
            "stop_reason": reason,
        },
    }


def test_collect_pending_market_data_resumes_cursor_between_cycles(
    tmp_path, monkeypatch
):
    history_file = tmp_path / "scout_history.json"
    output_file = tmp_path / "market_ohlcv.jsonl"
    state_file = tmp_path / "bi_backfill_state.json"

    start_at = datetime.fromtimestamp(1000, timezone.utc).isoformat()
    history_file.write_text(json.dumps({
        MINT: {
            "first_seen_at": start_at,
            "first_market_observation_at": start_at,
            "first_market_pair_address": POOL,
        },
    }), encoding="utf-8")

    monkeypatch.setattr(
        market.settings, "BI_MARKET_DATA_ENABLED", True
    )

    calls = []

    def fake_fetch(**kwargs):
        calls.append(kwargs["to_timestamp"])
        kwargs["request_budget"]["used"] += 1

        if len(calls) == 1:
            candles = market._normalize_gecko_rows(
                [[1500, 1, 2, 0.5, 1.5, 10]],
                MINT,
                POOL,
                "minute",
                5,
            )
            return _backfill_page(
                candles,
                oldest_timestamp=1500,
                next_cursor=1499,
                has_more=True,
            )

        candles = market._normalize_gecko_rows(
            [[1000, 1, 2, 0.5, 1.5, 10]],
            MINT,
            POOL,
            "minute",
            5,
        )
        return _backfill_page(
            candles,
            oldest_timestamp=1000,
            reached_start=True,
        )

    monkeypatch.setattr(market, "fetch_gecko_ohlcv", fake_fetch)

    now = datetime.fromtimestamp(2000, timezone.utc)

    first = market.collect_pending_market_data(
        history_path=history_file,
        output_path=output_file,
        max_requests=2,
        now=now,
    )

    assert first["requests_used"] == 1
    assert first["tokens"][0]["backfill_status"] == "IN_PROGRESS"

    state = market.load_backfill_state(state_file)
    key = market._backfill_entry_key(MINT, POOL, "minute", 5)
    assert state["entries"][key]["next_cursor"] == 1499

    second = market.collect_pending_market_data(
        history_path=history_file,
        output_path=output_file,
        max_requests=2,
        now=now,
    )

    assert calls == [2000, 1499]
    assert second["tokens"][0]["backfill_status"] == "COMPLETED"

    state = market.load_backfill_state(state_file)
    assert state["entries"][key]["status"] == "COMPLETED"
    assert state["entries"][key]["next_cursor"] is None

    saved = [
        json.loads(line)
        for line in output_file.read_text(encoding="utf-8").splitlines()
    ]
    assert len(saved) == 2


def test_collect_pending_market_data_append_failure_preserves_cursor(
    tmp_path, monkeypatch
):
    history_file = tmp_path / "scout_history.json"
    output_file = tmp_path / "market_ohlcv.jsonl"
    state_file = tmp_path / "bi_backfill_state.json"

    start_at = datetime.fromtimestamp(1000, timezone.utc).isoformat()
    history_file.write_text(json.dumps({
        MINT: {
            "first_seen_at": start_at,
            "first_market_observation_at": start_at,
            "first_market_pair_address": POOL,
        },
    }), encoding="utf-8")

    key = market._backfill_entry_key(MINT, POOL, "minute", 5)
    initial_state = {
        "version": market.BACKFILL_STATE_VERSION,
        "entries": {
            key: {
                "mint": MINT,
                "pool_address": POOL,
                "timeframe": "minute",
                "aggregate": 5,
                "status": "IN_PROGRESS",
                "next_cursor": 1800,
            },
        },
    }
    market.save_backfill_state(initial_state, state_file)

    monkeypatch.setattr(
        market.settings, "BI_MARKET_DATA_ENABLED", True
    )

    captured = {}

    def fake_fetch(**kwargs):
        captured.update(kwargs)
        kwargs["request_budget"]["used"] += 1
        candles = market._normalize_gecko_rows(
            [[1500, 1, 2, 0.5, 1.5, 10]],
            MINT,
            POOL,
            "minute",
            5,
        )
        return _backfill_page(
            candles,
            oldest_timestamp=1500,
            next_cursor=1499,
            has_more=True,
        )

    def fail_append(candles, path=None):
        raise OSError("simulated candle write failure")

    monkeypatch.setattr(market, "fetch_gecko_ohlcv", fake_fetch)
    monkeypatch.setattr(market, "append_candles", fail_append)

    result = market.collect_pending_market_data(
        history_path=history_file,
        output_path=output_file,
        max_requests=2,
        now=datetime.fromtimestamp(2000, timezone.utc),
    )

    assert captured["to_timestamp"] == 1800
    assert result["tokens"][0]["status"] == "ERROR"

    state = market.load_backfill_state(state_file)
    assert state["entries"][key]["status"] == "PROVIDER_ERROR"
    assert state["entries"][key]["next_cursor"] == 1800


def test_collect_pending_market_data_uses_separate_state_for_changed_pool(
    tmp_path, monkeypatch
):
    history_file = tmp_path / "scout_history.json"
    output_file = tmp_path / "market_ohlcv.jsonl"
    state_file = tmp_path / "bi_backfill_state.json"

    start_at = datetime.fromtimestamp(1000, timezone.utc).isoformat()

    def write_history(pool):
        history_file.write_text(json.dumps({
            MINT: {
                "first_seen_at": start_at,
                "first_market_observation_at": start_at,
                "first_market_pair_address": pool,
            },
        }), encoding="utf-8")

    write_history("PoolA")

    monkeypatch.setattr(
        market.settings, "BI_MARKET_DATA_ENABLED", True
    )

    seen_calls = []

    def fake_fetch(**kwargs):
        seen_calls.append((
            kwargs["pool_address"],
            kwargs["from_timestamp"],
            kwargs["to_timestamp"],
        ))
        kwargs["request_budget"]["used"] += 1
        return _backfill_page(
            [],
            provider_exhausted=True,
        )

    monkeypatch.setattr(market, "fetch_gecko_ohlcv", fake_fetch)

    now = datetime.fromtimestamp(2000, timezone.utc)

    market.collect_pending_market_data(
        history_path=history_file,
        output_path=output_file,
        max_requests=2,
        now=now,
    )

    write_history("PoolB")

    market.collect_pending_market_data(
        history_path=history_file,
        output_path=output_file,
        max_requests=2,
        now=now,
    )

    # Dos llamadas de backfill independientes y una de seguimiento
    # del pool original, que conserva la identidad del primer contacto.
    assert seen_calls == [
        ("PoolA", 1000, 2000),
        ("PoolB", 1000, 2000),
        ("PoolA", 1200, 1500),
    ]

    state = market.load_backfill_state(state_file)
    assert len(state["entries"]) == 2
    assert (
        market._backfill_entry_key(MINT, "PoolA", "minute", 5)
        in state["entries"]
    )
    assert (
        market._backfill_entry_key(MINT, "PoolB", "minute", 5)
        in state["entries"]
    )

    # El seguimiento del primer contacto permanece separado para ambos pools.
    assert (
        market._backfill_entry_key(MINT, "PoolA", "minute", 5)
        in state["tracking"]
    )
    assert (
        market._backfill_entry_key(MINT, "PoolB", "minute", 5)
        in state["tracking"]
    )


def test_append_candles_rejects_missing_or_blank_pool(tmp_path):
    output = tmp_path / "market_ohlcv.jsonl"

    valid = market._normalize_gecko_rows(
        [[1733400000, 1, 2, 0.5, 1.5, 10]],
        MINT,
        POOL,
        "minute",
        5,
    )[0]

    missing_pool = dict(valid)
    missing_pool.pop("pool_address")

    blank_pool = dict(valid)
    blank_pool["pool_address"] = "   "

    assert market.append_candles(
        [missing_pool, blank_pool], output
    ) == 0
    assert not output.exists()


def test_append_candles_keeps_different_pools_independent(tmp_path):
    output = tmp_path / "market_ohlcv.jsonl"

    pool_a = market._normalize_gecko_rows(
        [[1733400000, 1, 2, 0.5, 1.5, 10]],
        MINT,
        "PoolA",
        "minute",
        5,
    )
    pool_b = market._normalize_gecko_rows(
        [[1733400000, 1, 2, 0.5, 1.5, 10]],
        MINT,
        "PoolB",
        "minute",
        5,
    )

    assert market.append_candles(pool_a + pool_b, output) == 2

    saved = [
        json.loads(line)
        for line in output.read_text(encoding="utf-8").splitlines()
    ]
    assert len(saved) == 2
    assert {row["pool_address"] for row in saved} == {
        "PoolA",
        "PoolB",
    }


def test_provider_exhausted_backfill_is_not_repeated_but_tracking_continues(
    tmp_path, monkeypatch
):
    history_file = tmp_path / "scout_history.json"
    output_file = tmp_path / "market_ohlcv.jsonl"
    state_file = tmp_path / "bi_backfill_state.json"

    start_at = datetime.fromtimestamp(1000, timezone.utc).isoformat()
    history_file.write_text(json.dumps({
        MINT: {
            "first_seen_at": start_at,
            "first_market_observation_at": start_at,
            "first_market_pair_address": POOL,
        },
    }), encoding="utf-8")

    monkeypatch.setattr(
        market.settings, "BI_MARKET_DATA_ENABLED", True
    )

    calls = []

    def fake_fetch(**kwargs):
        calls.append({
            "pool": kwargs["pool_address"],
            "from": kwargs["from_timestamp"],
            "to": kwargs["to_timestamp"],
        })
        kwargs["request_budget"]["used"] += 1
        return _backfill_page([], provider_exhausted=True)

    monkeypatch.setattr(market, "fetch_gecko_ohlcv", fake_fetch)

    now = datetime.fromtimestamp(2000, timezone.utc)

    first = market.collect_pending_market_data(
        history_path=history_file,
        output_path=output_file,
        max_requests=2,
        now=now,
    )

    key = market._backfill_entry_key(MINT, POOL, "minute", 5)
    state = market.load_backfill_state(state_file)

    assert first["tokens"][0]["backfill_status"] == "PROVIDER_EXHAUSTED"
    assert state["entries"][key]["status"] == "PROVIDER_EXHAUSTED"
    assert state["entries"][key]["next_cursor"] is None
    assert calls == [{
        "pool": POOL,
        "from": 1000,
        "to": 2000,
    }]

    second = market.collect_pending_market_data(
        history_path=history_file,
        output_path=output_file,
        max_requests=2,
        now=now,
    )

    # El backfill terminal no vuelve a consultarse.
    assert second["tokens"][0]["status"] == "PROVIDER_EXHAUSTED"
    assert second["tokens"][0]["backfill_status"] == "PROVIDER_EXHAUSTED"

    # La segunda petición corresponde al seguimiento de velas posteriores.
    assert calls == [
        {"pool": POOL, "from": 1000, "to": 2000},
        {"pool": POOL, "from": 1200, "to": 1500},
    ]
    assert second["requests_used"] == 1
    assert second["status"] == "OK"
    assert second["tokens"][1]["status"] == "NO_DATA"

    state = market.load_backfill_state(state_file)
    assert state["entries"][key]["status"] == "PROVIDER_EXHAUSTED"
    assert state["entries"][key]["next_cursor"] is None

    tracking = state["tracking"][key]
    assert tracking["status"] == "ACTIVE"
    assert tracking["last_queried_at"] == 2000
    assert tracking["next_timestamp"] == 1200

def test_gecko_includes_empty_intervals_and_marks_zero_volume(
    monkeypatch,
):
    calls = []
    timestamp = 1733400000

    def fake_get(url, params):
        calls.append(dict(params))
        return {
            "data": {
                "attributes": {
                    "ohlcv_list": [
                        [timestamp, 1.0, 1.0, 1.0, 1.0, 0.0],
                    ]
                }
            }
        }

    monkeypatch.setattr(market, "_gecko_get_json", fake_get)

    candles = market.fetch_gecko_ohlcv(
        MINT,
        POOL,
        from_timestamp=timestamp,
        to_timestamp=timestamp,
        max_pages=1,
        include_empty_intervals=True,
    )

    assert len(calls) == 1
    assert calls[0]["include_empty_intervals"] is True
    assert len(candles) == 1
    assert candles[0]["volume_usd"] == 0.0
    assert candles[0]["has_market_activity"] is False
    assert candles[0]["is_empty_interval"] is True


def _single_mint_backfill_fixture(tmp_path):
    history_file = tmp_path / "scout_history.json"
    output_file = tmp_path / "market_ohlcv.jsonl"
    state_file = tmp_path / "bi_backfill_state.json"
    observed_at = datetime.fromtimestamp(1000, timezone.utc).isoformat()
    history_file.write_text(json.dumps({
        MINT: {
            "first_seen_at": observed_at,
            "first_market_observation_at": observed_at,
            "first_market_pair_address": POOL,
        },
    }), encoding="utf-8")
    return history_file, output_file, state_file


def test_backfill_persists_provider_error_and_preserves_cursor(
    tmp_path, monkeypatch
):
    history_file, output_file, state_file = _single_mint_backfill_fixture(
        tmp_path
    )
    monkeypatch.setattr(
        market.settings, "BI_MARKET_DATA_ENABLED", True
    )

    def fail_fetch(**kwargs):
        raise market.MarketDataProviderError("GeckoTerminal HTTP 429")

    monkeypatch.setattr(market, "fetch_gecko_ohlcv", fail_fetch)

    result = market.collect_pending_market_data(
        history_path=history_file,
        output_path=output_file,
        max_requests=2,
        now=datetime.fromtimestamp(2000, timezone.utc),
        state_path=state_file,
    )

    key = market._backfill_entry_key(MINT, POOL, "minute", 5)
    entry = market.load_backfill_state(state_file)["entries"][key]

    assert result["tokens"][0]["backfill_status"] == "PROVIDER_ERROR"
    assert entry["status"] == "PROVIDER_ERROR"
    assert entry["next_cursor"] == 2000
    assert entry["last_error"] == (
        "MarketDataProviderError: GeckoTerminal HTTP 429"
    )
    assert datetime.fromisoformat(entry["last_error_at"]).tzinfo is not None


def test_backfill_persists_transport_or_os_error_details(
    tmp_path, monkeypatch
):
    history_file, output_file, state_file = _single_mint_backfill_fixture(
        tmp_path
    )
    monkeypatch.setattr(
        market.settings, "BI_MARKET_DATA_ENABLED", True
    )

    def fail_fetch(**kwargs):
        raise OSError("simulated local write failure")

    monkeypatch.setattr(market, "fetch_gecko_ohlcv", fail_fetch)

    market.collect_pending_market_data(
        history_path=history_file,
        output_path=output_file,
        max_requests=2,
        now=datetime.fromtimestamp(2000, timezone.utc),
        state_path=state_file,
    )

    key = market._backfill_entry_key(MINT, POOL, "minute", 5)
    entry = market.load_backfill_state(state_file)["entries"][key]

    assert entry["status"] == "PROVIDER_ERROR"
    assert entry["next_cursor"] == 2000
    assert entry["last_error"].startswith("OSError:")
    assert "simulated local write failure" in entry["last_error"]


def test_backfill_persists_invalid_pagination_metadata(
    tmp_path, monkeypatch
):
    history_file, output_file, state_file = _single_mint_backfill_fixture(
        tmp_path
    )
    monkeypatch.setattr(
        market.settings, "BI_MARKET_DATA_ENABLED", True
    )

    def invalid_page(**kwargs):
        return {
            "candles": [],
            "pagination": {
                "reached_start": "false",
                "provider_exhausted": False,
                "has_more": None,
                "pagination_error": True,
                "stop_reason": "INVALID_CURSOR",
            },
        }

    monkeypatch.setattr(market, "fetch_gecko_ohlcv", invalid_page)

    market.collect_pending_market_data(
        history_path=history_file,
        output_path=output_file,
        max_requests=2,
        now=datetime.fromtimestamp(2000, timezone.utc),
        state_path=state_file,
    )

    key = market._backfill_entry_key(MINT, POOL, "minute", 5)
    entry = market.load_backfill_state(state_file)["entries"][key]

    assert entry["status"] == "PROVIDER_ERROR"
    assert entry["next_cursor"] == 2000
    assert "Invalid pagination metadata" in entry["last_error"]
    assert "INVALID_CURSOR" in entry["last_error"]


def test_backfill_clears_stale_error_after_valid_empty_page(
    tmp_path, monkeypatch
):
    history_file, output_file, state_file = _single_mint_backfill_fixture(
        tmp_path
    )
    key = market._backfill_entry_key(MINT, POOL, "minute", 5)
    market.save_backfill_state({
        "version": market.BACKFILL_STATE_VERSION,
        "entries": {
            key: {
                "mint": MINT,
                "pool_address": POOL,
                "timeframe": "minute",
                "aggregate": 5,
                "status": "PROVIDER_ERROR",
                "next_cursor": 2000,
                "last_error": "MarketDataProviderError: old HTTP 429",
                "last_error_at": "2026-12-18T00:00:00+00:00",
            },
        },
    }, state_file)
    monkeypatch.setattr(
        market.settings, "BI_MARKET_DATA_ENABLED", True
    )

    def empty_page(**kwargs):
        kwargs["request_budget"]["used"] += 1
        return _backfill_page([], provider_exhausted=True)

    monkeypatch.setattr(market, "fetch_gecko_ohlcv", empty_page)

    market.collect_pending_market_data(
        history_path=history_file,
        output_path=output_file,
        max_requests=2,
        now=datetime.fromtimestamp(2000, timezone.utc),
        state_path=state_file,
    )

    entry = market.load_backfill_state(state_file)["entries"][key]
    assert entry["status"] == "PROVIDER_EXHAUSTED"
    assert entry["next_cursor"] is None
    assert "last_error" not in entry
    assert "last_error_at" not in entry


def test_backfill_persists_real_gecko_http_400(
    tmp_path, monkeypatch
):
    history_file, output_file, state_file = _single_mint_backfill_fixture(
        tmp_path
    )
    monkeypatch.setattr(
        market.settings, "BI_MARKET_DATA_ENABLED", True
    )
    monkeypatch.setattr(
        market, "_respect_gecko_rate_limit", lambda: None
    )
    monkeypatch.setattr(market.time, "sleep", lambda _: None)
    monkeypatch.setattr(market, "GECKO_MAX_RETRIES", 0)
    monkeypatch.setattr(
        market.requests, "get",
        lambda *args, **kwargs: FakeResponse(400),
    )

    market.collect_pending_market_data(
        history_path=history_file,
        output_path=output_file,
        max_requests=2,
        now=datetime.fromtimestamp(2000, timezone.utc),
        state_path=state_file,
    )

    key = market._backfill_entry_key(MINT, POOL, "minute", 5)
    entry = market.load_backfill_state(state_file)["entries"][key]
    assert entry["status"] == "PROVIDER_ERROR"
    assert entry["last_error"] == (
        "MarketDataProviderError: GeckoTerminal HTTP 400"
    )


def test_backfill_persists_real_gecko_transport_failure(
    tmp_path, monkeypatch
):
    history_file, output_file, state_file = _single_mint_backfill_fixture(
        tmp_path
    )
    monkeypatch.setattr(
        market.settings, "BI_MARKET_DATA_ENABLED", True
    )
    monkeypatch.setattr(
        market, "_respect_gecko_rate_limit", lambda: None
    )
    monkeypatch.setattr(market.time, "sleep", lambda _: None)
    monkeypatch.setattr(market, "GECKO_MAX_RETRIES", 0)

    def fail_request(*args, **kwargs):
        raise market.requests.ConnectionError("simulated network outage")

    monkeypatch.setattr(market.requests, "get", fail_request)

    market.collect_pending_market_data(
        history_path=history_file,
        output_path=output_file,
        max_requests=2,
        now=datetime.fromtimestamp(2000, timezone.utc),
        state_path=state_file,
    )

    key = market._backfill_entry_key(MINT, POOL, "minute", 5)
    entry = market.load_backfill_state(state_file)["entries"][key]
    assert entry["status"] == "PROVIDER_ERROR"
    assert entry["last_error"] == (
        "MarketDataProviderError: GeckoTerminal transport failure"
    )
