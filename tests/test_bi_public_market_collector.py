import json
from datetime import datetime, timedelta, timezone

from agents.bi_public_market_collector import (
    PublicMarketCollector,
    PublicMarketRateLimit,
)


MINT = "So11111111111111111111111111111111111111112"
OTHER_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
BASE = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)


class FakeResponse:
    def __init__(self, payload, status_code=200, headers=None):
        self.payload = payload
        self.status_code = status_code
        self.headers = headers or {}

    def json(self):
        return self.payload


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if not self.responses:
            raise AssertionError(f"Unexpected request: {url}")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def pair(mint=MINT, pair_address="POOL_A", liquidity=10000):
    return {
        "chainId": "solana",
        "dexId": "raydium",
        "pairAddress": pair_address,
        "baseToken": {
            "address": mint,
            "name": "Test Token",
            "symbol": "TEST",
        },
        "quoteToken": {"address": "So11111111111111111111111111111111111111112"},
        "priceUsd": "0.001",
        "liquidity": {"usd": liquidity},
        "marketCap": 50000,
        "fdv": 55000,
        "volume": {"h1": 1200},
        "txns": {"h1": {"buys": 12, "sells": 4}},
        "priceChange": {"h1": 3.5},
        "pairCreatedAt": int(BASE.timestamp() * 1000),
    }


def discovery_responses(mint=MINT):
    return [
        FakeResponse([{
            "chainId": "solana",
            "tokenAddress": mint,
        }, {
            "chainId": "ethereum",
            "tokenAddress": "0x" + "a" * 40,
        }]),
        FakeResponse([]),
        FakeResponse([]),
        FakeResponse([]),
    ]


def test_discovers_solana_token_and_saves_first_market_snapshot(tmp_path):
    session = FakeSession(
        discovery_responses()
        + [FakeResponse([pair()])]
    )
    collector = PublicMarketCollector(
        tmp_path, session=session, now_fn=lambda: BASE
    )

    result = collector.run_once()

    assert result["status"] == "COMPLETED"
    assert result["discovery"]["new_mints"] == 1
    assert result["snapshot"]["snapshots_added"] == 1
    assert len(session.calls) == 5

    registry = json.loads(
        (tmp_path / "bi_public_market_registry.json").read_text()
    )
    record = registry["launches"][MINT]
    assert record["status"] == "TRACKING"
    assert record["pair_address"] == "POOL_A"
    assert record["snapshot_count"] == 1

    observations = [
        json.loads(line)
        for line in (tmp_path / "bi_public_market_observations.jsonl")
        .read_text().splitlines()
    ]
    assert len(observations) == 1
    assert observations[0]["source"] == "dexscreener"
    assert observations[0]["collection_mode"] == "PUBLIC_MARKET_ONLY"
    assert observations[0]["price_usd"] == 0.001
    assert observations[0]["liquidity_usd"] == 10000.0
    assert observations[0]["buys_1h"] == 12.0
    assert observations[0]["sells_1h"] == 4.0
    assert observations[0]["price_timestamp_quality"].startswith(
        "CLIENT_RECEIVED_AT"
    )

    discoveries = [
        json.loads(line)
        for line in (tmp_path / "bi_public_market_discoveries.jsonl")
        .read_text().splitlines()
    ]
    assert discoveries[0]["event_type"] == "SCOUT_STRATEGY_EVALUATION"
    assert discoveries[0]["mint"] == MINT
    assert discoveries[0]["discovery_sources"] == [
        "DEXSCREENER_TOKEN_PROFILE"
    ]


def test_initial_pair_is_locked_and_never_switches(tmp_path):
    session = FakeSession(
        discovery_responses()
        + [FakeResponse([pair(pair_address="ORIGINAL_POOL")])]
        + [
            FakeResponse([]),
            FakeResponse([]),
            FakeResponse([]),
            FakeResponse([pair(pair_address="MIGRATED_POOL")]),
        ]
    )
    now = [BASE]
    collector = PublicMarketCollector(
        tmp_path, session=session, now_fn=lambda: now[0]
    )

    collector.run_once()
    now[0] = BASE + timedelta(seconds=60)
    result = collector.run_once()

    registry = json.loads(
        (tmp_path / "bi_public_market_registry.json").read_text()
    )
    record = registry["launches"][MINT]

    assert result["snapshot"]["snapshots_added"] == 0
    assert record["pair_address"] == "ORIGINAL_POOL"
    assert record["snapshot_count"] == 1
    assert record["missing_snapshot_count"] == 1
    assert record["last_status"] == "PAIR_NOT_RETURNED"


def test_http_429_sets_persistent_cooldown_without_retry(tmp_path):
    session = FakeSession([
        FakeResponse({}, status_code=429, headers={"Retry-After": "120"})
    ])
    now = [BASE]
    collector = PublicMarketCollector(
        tmp_path, session=session, now_fn=lambda: now[0]
    )

    first = collector.run_once()
    assert first["status"] == "RATE_LIMITED"
    assert first["cooldown_seconds"] == 120
    assert len(session.calls) == 1

    now[0] = BASE + timedelta(seconds=30)
    second = collector.run_once()
    assert second["status"] == "COOLDOWN"
    assert len(session.calls) == 1


def test_expired_window_is_marked_complete_only_with_recent_coverage(tmp_path):
    registry = {
        "schema_version": 1,
        "updated_at": BASE.isoformat(),
        "feed_last_polled_at": {
            "DEXSCREENER_TOKEN_PROFILE": BASE.isoformat(),
            "DEXSCREENER_COMMUNITY_TAKEOVER": BASE.isoformat(),
            "DEXSCREENER_TOKEN_BOOST_LATEST": BASE.isoformat(),
            "DEXSCREENER_TOKEN_BOOST_TOP": BASE.isoformat(),
        },
        "cooldown_until": None,
        "launches": {
            MINT: {
                "schema_version": 1,
                "mint": MINT,
                "status": "TRACKING",
                "first_discovered_at": (BASE - timedelta(hours=24)).isoformat(),
                "first_market_observation_at": (
                    BASE - timedelta(hours=24)
                ).isoformat(),
                "window_end_at": BASE.isoformat(),
                "pair_address": "POOL_A",
                "pair_created_at": None,
                "discovery_sources": ["DEXSCREENER_TOKEN_PROFILE"],
                "initial_attempts": 0,
                "snapshot_count": 100,
                "missing_snapshot_count": 0,
                "last_observed_at": (
                    BASE - timedelta(minutes=2)
                ).isoformat(),
                "next_snapshot_at": BASE.isoformat(),
                "last_status": "SNAPSHOT_SAVED",
            }
        },
    }
    (tmp_path / "bi_public_market_registry.json").write_text(
        json.dumps(registry)
    )
    first_at = BASE - timedelta(hours=24)
    sample_times = [
        first_at + timedelta(hours=hour) for hour in range(24)
    ] + [BASE - timedelta(minutes=2)]
    observations = [
        {
            "mint": MINT,
            "pair_address": "POOL_A",
            "observed_at": observed_at.isoformat(),
        }
        for observed_at in sample_times
    ]
    (tmp_path / "bi_public_market_observations.jsonl").write_text(
        "".join(json.dumps(row) + "\\n" for row in observations)
    )
    session = FakeSession([])
    collector = PublicMarketCollector(
        tmp_path, session=session, now_fn=lambda: BASE
    )

    collector.run_once()

    saved = json.loads(
        (tmp_path / "bi_public_market_registry.json").read_text()
    )
    assert saved["launches"][MINT]["status"] == "WINDOW_COMPLETE"
    assert not session.calls


def test_expired_window_rejects_large_internal_observation_gap(tmp_path):
    registry = {
        "schema_version": 1,
        "updated_at": BASE.isoformat(),
        "feed_last_polled_at": {
            "DEXSCREENER_TOKEN_PROFILE": BASE.isoformat(),
            "DEXSCREENER_COMMUNITY_TAKEOVER": BASE.isoformat(),
            "DEXSCREENER_TOKEN_BOOST_LATEST": BASE.isoformat(),
            "DEXSCREENER_TOKEN_BOOST_TOP": BASE.isoformat(),
        },
        "cooldown_until": None,
        "launches": {
            MINT: {
                "schema_version": 1,
                "mint": MINT,
                "status": "TRACKING",
                "first_discovered_at": (BASE - timedelta(hours=24)).isoformat(),
                "first_market_observation_at": (
                    BASE - timedelta(hours=24)
                ).isoformat(),
                "window_end_at": BASE.isoformat(),
                "pair_address": "POOL_A",
                "pair_created_at": None,
                "discovery_sources": ["DEXSCREENER_TOKEN_PROFILE"],
                "initial_attempts": 0,
                "snapshot_count": 5,
                "missing_snapshot_count": 0,
                "last_observed_at": (
                    BASE - timedelta(minutes=2)
                ).isoformat(),
                "next_snapshot_at": BASE.isoformat(),
                "last_status": "SNAPSHOT_SAVED",
            }
        },
    }
    (tmp_path / "bi_public_market_registry.json").write_text(json.dumps(registry))
    sample_times = [
        BASE - timedelta(hours=24),
        BASE - timedelta(hours=18),
        BASE - timedelta(hours=12),
        BASE - timedelta(hours=6),
        BASE - timedelta(minutes=2),
    ]
    observations = [
        {"mint": MINT, "pair_address": "POOL_A", "observed_at": at.isoformat()}
        for at in sample_times
    ]
    (tmp_path / "bi_public_market_observations.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in observations)
    )
    collector = PublicMarketCollector(
        tmp_path, session=FakeSession([]), now_fn=lambda: BASE
    )

    collector.run_once()

    saved = json.loads((tmp_path / "bi_public_market_registry.json").read_text())
    assert saved["launches"][MINT]["status"] == "WINDOW_INCOMPLETE"
    assert saved["launches"][MINT]["verified_observation_count"] == 5


def test_invalid_registry_fails_closed(tmp_path):
    (tmp_path / "bi_public_market_registry.json").write_text(
        json.dumps({"schema_version": 999, "launches": {}})
    )
    try:
        PublicMarketCollector(tmp_path, session=FakeSession([]))
    except ValueError as exc:
        assert "incompatible" in str(exc)
    else:
        raise AssertionError("Invalid registry must fail closed")


def test_collector_does_not_require_or_import_helius_settings(tmp_path):
    source = (
        __import__("inspect")
        .getsource(__import__(
            "agents.bi_public_market_collector",
            fromlist=["PublicMarketCollector"],
        ))
    )
    assert "from config import settings" not in source
    assert "SOLANA_RPC_URL" not in source
    assert "HELIUS_API_KEY" not in source
