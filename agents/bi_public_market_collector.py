"""Helius-independent, read-only DEX Screener market collector.

Discovers Solana tokens from DEX Screener public feeds and records one
continuous, immutable-pool 24-hour market series per mint. This module does
not import GAT settings, use RPC, or access Helius credentials.
"""
from __future__ import annotations

import fcntl
import json
import logging
import math
import os
import re
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests


LOGGER = logging.getLogger("gat.bi_public_market_collector")

DEX_BASE_URL = "https://api.dexscreener.com"
DISCOVERY_FEEDS = (
    ("/token-profiles/latest/v1", "DEXSCREENER_TOKEN_PROFILE", 60),
    ("/community-takeovers/latest/v1", "DEXSCREENER_COMMUNITY_TAKEOVER", 60),
    ("/token-boosts/latest/v1", "DEXSCREENER_TOKEN_BOOST_LATEST", 60),
    ("/token-boosts/top/v1", "DEXSCREENER_TOKEN_BOOST_TOP", 300),
)
BASE58_ADDRESS = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")
STATE_SCHEMA_VERSION = 1


class PublicMarketProviderError(RuntimeError):
    """Public market-data provider returned an unusable response."""


class PublicMarketRateLimit(PublicMarketProviderError):
    """Provider asked the collector to slow down."""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if result.tzinfo is None:
        return None
    return result.astimezone(timezone.utc)


def _finite(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


def _env_float(name: str, default: float, minimum: float, maximum: float) -> float:
    try:
        value = float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        value = default
    if not math.isfinite(value):
        value = default
    return max(minimum, min(maximum, value))


def _new_state() -> dict[str, Any]:
    return {
        "schema_version": STATE_SCHEMA_VERSION,
        "updated_at": _iso(_utc_now()),
        "feed_last_polled_at": {},
        "cooldown_until": None,
        "launches": {},
    }


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    temporary = Path(temp_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(
                payload, handle, ensure_ascii=False, indent=2, allow_nan=False
            )
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _append_jsonl(path: Path, rows: list[dict[str, Any]]) -> int:
    if not rows:
        return 0
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(path.name + ".lock")
    lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        os.fchmod(lock_fd, 0o600)
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        fd = os.open(path, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as handle:
                fd = -1
                written = 0
                for row in rows:
                    encoded = json.dumps(
                        row, ensure_ascii=False, separators=(",", ":"),
                        allow_nan=False,
                    )
                    handle.write(encoded + "\n")
                    written += 1
                handle.flush()
                os.fsync(handle.fileno())
                return written
        finally:
            if fd >= 0:
                os.close(fd)
    finally:
        fcntl.flock(lock_fd, fcntl.LOCK_UN)
        os.close(lock_fd)


class PublicMarketCollector:
    """Persistent collector for public Solana market data; no RPC dependency."""

    def __init__(
        self,
        data_dir: str | Path | None = None,
        *,
        session: Any = requests,
        now_fn=_utc_now,
    ) -> None:
        self.data_dir = Path(
            data_dir
            or os.getenv("GAT_PUBLIC_MARKET_DATA_DIR")
            or (Path(__file__).resolve().parents[1] / "data")
        )
        self.registry_file = self.data_dir / "bi_public_market_registry.json"
        self.observations_file = (
            self.data_dir / "bi_public_market_observations.jsonl"
        )
        self.discoveries_file = (
            self.data_dir / "bi_public_market_discoveries.jsonl"
        )
        self.session = session
        self.now_fn = now_fn

        self.discovery_interval = _env_int(
            "GAT_PUBLIC_MARKET_DISCOVERY_INTERVAL_SECONDS", 60, 60, 3600
        )
        self.snapshot_interval = _env_int(
            "GAT_PUBLIC_MARKET_SNAPSHOT_INTERVAL_SECONDS", 60, 60, 900
        )
        self.max_tracked_mints = _env_int(
            "GAT_PUBLIC_MARKET_MAX_TRACKED_MINTS", 60, 1, 300
        )
        self.max_total_mints = _env_int(
            "GAT_PUBLIC_MARKET_MAX_TOTAL_MINTS", 180, 1, 1000
        )
        self.max_new_mints_per_poll = _env_int(
            "GAT_PUBLIC_MARKET_MAX_NEW_MINTS_PER_POLL", 10, 1, 100
        )
        self.batch_size = _env_int(
            "GAT_PUBLIC_MARKET_BATCH_SIZE", 30, 1, 30
        )
        self.max_batch_requests_per_poll = _env_int(
            "GAT_PUBLIC_MARKET_MAX_BATCH_REQUESTS_PER_POLL", 3, 1, 10
        )
        self.max_api_requests_per_poll = _env_int(
            "GAT_PUBLIC_MARKET_MAX_API_REQUESTS_PER_POLL", 8, 1, 20
        )
        self.timeout = _env_float(
            "GAT_PUBLIC_MARKET_HTTP_TIMEOUT_SECONDS", 12.0, 3.0, 60.0
        )
        self.loop_sleep = _env_float(
            "GAT_PUBLIC_MARKET_LOOP_SLEEP_SECONDS", 5.0, 1.0, 30.0
        )
        self.coverage_max_gap = _env_int(
            "GAT_PUBLIC_MARKET_COVERAGE_MAX_GAP_SECONDS", 3600, 300, 7200
        )
        self.max_initial_attempts = _env_int(
            "GAT_PUBLIC_MARKET_MAX_INITIAL_ATTEMPTS", 60, 1, 240
        )
        self.max_retry_after = _env_int(
            "GAT_PUBLIC_MARKET_MAX_RETRY_AFTER_SECONDS", 900, 60, 3600
        )

        self.requests_this_poll = 0
        self.state = self._load_state()

    def _load_state(self) -> dict[str, Any]:
        if not self.registry_file.exists():
            return _new_state()
        try:
            state = json.loads(self.registry_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(
                f"Registry BI pública ilegible: {type(exc).__name__}"
            ) from None
        if (
            not isinstance(state, dict)
            or state.get("schema_version") != STATE_SCHEMA_VERSION
            or not isinstance(state.get("launches"), dict)
            or not isinstance(state.get("feed_last_polled_at"), dict)
        ):
            raise ValueError("Registry BI pública con esquema incompatible.")
        for mint, record in state["launches"].items():
            if (
                not isinstance(mint, str)
                or not BASE58_ADDRESS.fullmatch(mint)
                or not isinstance(record, dict)
                or record.get("mint") != mint
                or record.get("status") not in {
                    "PENDING_INITIAL_SNAPSHOT", "TRACKING",
                    "WINDOW_COMPLETE", "WINDOW_INCOMPLETE",
                    "NO_VALID_BASELINE",
                }
            ):
                raise ValueError("Registro de mint inválido en BI pública.")
        return state

    def _save_state(self) -> None:
        self.state["updated_at"] = _iso(self.now_fn())
        _atomic_json(self.registry_file, self.state)

    def _get_json(self, url: str) -> Any:
        if self.requests_this_poll >= self.max_api_requests_per_poll:
            raise PublicMarketProviderError("PUBLIC_MARKET_REQUEST_BUDGET_EXHAUSTED")
        self.requests_this_poll += 1
        try:
            response = self.session.get(
                url,
                timeout=self.timeout,
                headers={
                    "Accept": "application/json",
                    "User-Agent": "GAT-Public-Market-Collector/1.0",
                },
            )
        except requests.RequestException as exc:
            raise PublicMarketProviderError(
                f"DEX Screener transport error: {type(exc).__name__}"
            ) from None

        status = int(getattr(response, "status_code", 0))
        if status == 429:
            headers = getattr(response, "headers", {}) or {}
            retry = _finite(headers.get("Retry-After"))
            wait = int(retry) if retry is not None else 60
            wait = max(60, min(wait, self.max_retry_after))
            raise PublicMarketRateLimit(f"DEX Screener HTTP 429; cooldown={wait}")
        if status >= 500:
            raise PublicMarketProviderError(f"DEX Screener HTTP {status}")
        if status >= 400:
            raise PublicMarketProviderError(f"DEX Screener HTTP {status}")
        try:
            payload = response.json()
        except (ValueError, TypeError):
            raise PublicMarketProviderError("DEX Screener invalid JSON") from None
        if not isinstance(payload, (dict, list)):
            raise PublicMarketProviderError("DEX Screener invalid response schema")
        return payload

    @staticmethod
    def _feed_items(payload: Any) -> list[dict[str, Any]]:
        if isinstance(payload, list):
            return [item for item in payload if isinstance(item, dict)]
        if isinstance(payload, dict):
            for key in ("data", "tokens", "results"):
                value = payload.get(key)
                if isinstance(value, list):
                    return [item for item in value if isinstance(item, dict)]
            if isinstance(payload.get("tokenAddress"), str):
                return [payload]
        return []

    def _active_count(self) -> int:
        return sum(
            record.get("status") in {
                "PENDING_INITIAL_SNAPSHOT", "TRACKING"
            }
            for record in self.state["launches"].values()
        )

    def _discover(self, now: datetime) -> dict[str, int]:
        candidates: dict[str, set[str]] = {}
        feed_count = 0
        sources_added = 0
        launches = self.state["launches"]
        for endpoint, source, interval in DISCOVERY_FEEDS:
            last = _parse_time(self.state["feed_last_polled_at"].get(source))
            if last is not None and (now - last).total_seconds() < interval:
                continue
            self.state["feed_last_polled_at"][source] = _iso(now)
            try:
                payload = self._get_json(DEX_BASE_URL + endpoint)
            except PublicMarketRateLimit:
                raise
            except PublicMarketProviderError as exc:
                LOGGER.warning("Discovery feed failed; source=%s error=%s", source, exc)
                continue
            feed_count += 1
            for item in self._feed_items(payload):
                if str(item.get("chainId", "")).lower() != "solana":
                    continue
                mint = item.get("tokenAddress")
                if not isinstance(mint, str) or not BASE58_ADDRESS.fullmatch(mint):
                    continue
                candidates.setdefault(mint, set()).add(source)

        enrolled_now = 0
        for mint, sources in candidates.items():
            record = launches.get(mint)
            is_new = record is None
            if is_new:
                if (
                    enrolled_now >= self.max_new_mints_per_poll
                    or len(launches) >= self.max_total_mints
                    or self._active_count() >= self.max_tracked_mints
                ):
                    continue
                record = {
                    "schema_version": 1,
                    "mint": mint,
                    "status": "PENDING_INITIAL_SNAPSHOT",
                    "first_discovered_at": _iso(now),
                    "first_market_observation_at": None,
                    "window_end_at": None,
                    "pair_address": None,
                    "pair_created_at": None,
                    "discovery_sources": [],
                    "initial_attempts": 0,
                    "snapshot_count": 0,
                    "missing_snapshot_count": 0,
                    "last_observed_at": None,
                    "next_snapshot_at": _iso(now),
                    "last_status": "DISCOVERED",
                }
                launches[mint] = record
                enrolled_now += 1

            new_sources = sorted(sources - set(record.get("discovery_sources", [])))
            if new_sources:
                record["discovery_sources"] = sorted(
                    set(record.get("discovery_sources", [])) | set(new_sources)
                )
                for new_source in new_sources:
                    event = {
                        "schema_version": 1,
                        "event_type": "SCOUT_STRATEGY_EVALUATION",
                        "mint": mint,
                        "observed_at": _iso(now),
                        "discovery_sources": [new_source],
                        "collector": "DEXSCREENER_PUBLIC_MARKET",
                        "public_market_only": True,
                    }
                    _append_jsonl(self.discoveries_file, [event])
                    sources_added += 1

        self._save_state()
        return {
            "feeds_polled": feed_count,
            "new_mints": enrolled_now,
            "discovery_events_added": sources_added,
        }

    @staticmethod
    def _pair_mint(pair: dict[str, Any]) -> str | None:
        base = pair.get("baseToken")
        if not isinstance(base, dict):
            return None
        address = base.get("address")
        return address if isinstance(address, str) else None

    @staticmethod
    def _pair_liquidity(pair: dict[str, Any]) -> float:
        liquidity = pair.get("liquidity")
        value = _finite(liquidity.get("usd")) if isinstance(liquidity, dict) else None
        return value if value is not None and value > 0 else -1.0

    def _select_pair(
        self, mint: str, pairs: list[dict[str, Any]], existing_pair: str | None
    ) -> dict[str, Any] | None:
        eligible = [
            pair for pair in pairs
            if self._pair_mint(pair) == mint
            and isinstance(pair.get("pairAddress"), str)
            and pair.get("pairAddress").strip()
        ]
        if existing_pair:
            return next(
                (pair for pair in eligible if pair.get("pairAddress") == existing_pair),
                None,
            )
        eligible = [
            pair for pair in eligible
            if _finite(pair.get("priceUsd")) is not None
            and self._pair_liquidity(pair) > 0
        ]
        if not eligible:
            return None
        return max(
            eligible,
            key=lambda pair: (
                self._pair_liquidity(pair),
                _finite(pair.get("pairCreatedAt")) or 0,
                str(pair.get("pairAddress")),
            ),
        )

    def _snapshot_from_pair(
        self, mint: str, pair: dict[str, Any], observed_at: datetime
    ) -> dict[str, Any] | None:
        price = _finite(pair.get("priceUsd"))
        liquidity_block = pair.get("liquidity")
        liquidity = (
            _finite(liquidity_block.get("usd"))
            if isinstance(liquidity_block, dict) else None
        )
        if price is None or liquidity is None or price < 0 or liquidity < 0:
            return None

        txns = pair.get("txns")
        h1 = txns.get("h1") if isinstance(txns, dict) else None
        volume = pair.get("volume")
        volume_h1 = volume.get("h1") if isinstance(volume, dict) else None
        price_change = pair.get("priceChange")
        price_change_h1 = (
            price_change.get("h1")
            if isinstance(price_change, dict) else None
        )

        pair_created_ms = _finite(pair.get("pairCreatedAt"))
        pair_created_at = None
        age_hours = None
        if pair_created_ms is not None and pair_created_ms > 0:
            pair_created_seconds = (
                pair_created_ms / 1000.0
                if pair_created_ms > 100_000_000_000
                else pair_created_ms
            )
            pair_created_at = datetime.fromtimestamp(
                pair_created_seconds, timezone.utc
            )
            age_hours = max(
                0.0, (observed_at - pair_created_at).total_seconds() / 3600.0
            )

        base = pair.get("baseToken")
        quote = pair.get("quoteToken")
        return {
            "schema_version": 1,
            "source": "dexscreener",
            "provider": "dexscreener",
            "collection_mode": "PUBLIC_MARKET_ONLY",
            "chain": "solana",
            "mint": mint,
            "pair_address": pair.get("pairAddress"),
            "dex": pair.get("dexId"),
            "name": base.get("name") if isinstance(base, dict) else None,
            "symbol": base.get("symbol") if isinstance(base, dict) else None,
            "quote_token_address": (
                quote.get("address") if isinstance(quote, dict) else None
            ),
            "observed_at": _iso(observed_at),
            "source_observed_at": _iso(observed_at),
            "price_observed_at": None,
            "price_timestamp_quality": "CLIENT_RECEIVED_AT; PROVIDER_TIME_UNAVAILABLE",
            "price_usd": price,
            "liquidity_usd": liquidity,
            "market_cap_usd": _finite(pair.get("marketCap"))
                if _finite(pair.get("marketCap")) is not None
                else _finite(pair.get("fdv")),
            "volume_1h_usd": _finite(volume_h1),
            "age_hours": age_hours,
            "buys_1h": _finite(h1.get("buys")) if isinstance(h1, dict) else None,
            "sells_1h": _finite(h1.get("sells")) if isinstance(h1, dict) else None,
            "price_change_1h_pct": _finite(price_change_h1),
            "pair_created_at": _iso(pair_created_at) if pair_created_at else None,
        }

    def _finish_expired_windows(self, now: datetime) -> int:
        """Close only windows whose persisted same-pool observations cover every gap."""
        due = {}
        for mint, record in self.state["launches"].items():
            if record.get("status") != "TRACKING":
                continue
            window_end = _parse_time(record.get("window_end_at"))
            first_at = _parse_time(record.get("first_market_observation_at"))
            if window_end is None or first_at is None or now < window_end:
                continue
            pair = record.get("pair_address")
            if isinstance(pair, str) and pair.strip():
                due[mint] = {
                    "record": record,
                    "first_at": first_at,
                    "window_end": window_end,
                    "pair": pair,
                    "timestamps": set(),
                    "readable": False,
                }

        if not due:
            return 0

        try:
            with self.observations_file.open("r", encoding="utf-8") as handle:
                for line in handle:
                    if not line.strip():
                        continue
                    try:
                        item = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(item, dict):
                        continue
                    target = due.get(item.get("mint"))
                    if target is None or item.get("pair_address") != target["pair"]:
                        continue
                    observed_at = _parse_time(item.get("observed_at"))
                    if observed_at is None:
                        continue
                    if target["first_at"] <= observed_at <= target["window_end"]:
                        target["timestamps"].add(observed_at)
            for target in due.values():
                target["readable"] = True
        except OSError:
            LOGGER.error("Could not read public observations; closing windows as incomplete.")

        changed = 0
        for target in due.values():
            timestamps = sorted(target["timestamps"])
            complete = target["readable"] and len(timestamps) >= 4
            if complete:
                complete = timestamps[0] == target["first_at"]
            if complete:
                complete = (
                    (target["window_end"] - timestamps[-1]).total_seconds()
                    <= self.coverage_max_gap
                )
            if complete:
                complete = all(
                    (right - left).total_seconds() <= self.coverage_max_gap
                    for left, right in zip(timestamps, timestamps[1:])
                )
            status = "WINDOW_COMPLETE" if complete else "WINDOW_INCOMPLETE"
            target["record"]["status"] = status
            target["record"]["last_status"] = status
            target["record"]["verified_observation_count"] = len(timestamps)
            changed += 1
        return changed

    def _collect_snapshots(self, now: datetime) -> dict[str, int]:
        launches = self.state["launches"]
        due = []
        for mint, record in launches.items():
            status = record.get("status")
            next_at = _parse_time(record.get("next_snapshot_at"))
            if status in {"PENDING_INITIAL_SNAPSHOT", "TRACKING"} and (
                next_at is None or next_at <= now
            ):
                due.append(mint)

        batches = [
            due[index:index + self.batch_size]
            for index in range(0, len(due), self.batch_size)
        ][:self.max_batch_requests_per_poll]

        requests_used = 0
        snapshots_added = 0
        missing = 0
        for batch in batches:
            encoded_mints = ",".join(batch)
            url = f"{DEX_BASE_URL}/tokens/v1/solana/{encoded_mints}"
            try:
                payload = self._get_json(url)
            except PublicMarketRateLimit:
                raise
            except PublicMarketProviderError as exc:
                LOGGER.warning("Snapshot batch failed; count=%s error=%s", len(batch), exc)
                for mint in batch:
                    record = launches[mint]
                    record["missing_snapshot_count"] = int(
                        record.get("missing_snapshot_count", 0)
                    ) + 1
                    record["last_status"] = "PROVIDER_ERROR"
                    if record.get("status") == "PENDING_INITIAL_SNAPSHOT":
                        record["initial_attempts"] = int(
                            record.get("initial_attempts", 0)
                        ) + 1
                        if record["initial_attempts"] >= self.max_initial_attempts:
                            record["status"] = "NO_VALID_BASELINE"
                    record["next_snapshot_at"] = _iso(
                        now + timedelta(seconds=self.snapshot_interval)
                    )
                requests_used += 1
                continue

            requests_used += 1
            if not isinstance(payload, list):
                LOGGER.warning("Snapshot batch returned non-list schema.")
                continue

            pairs_by_mint: dict[str, list[dict[str, Any]]] = {}
            for pair in payload:
                if not isinstance(pair, dict):
                    continue
                mint = self._pair_mint(pair)
                if mint in batch:
                    pairs_by_mint.setdefault(mint, []).append(pair)

            for mint in batch:
                record = launches[mint]
                existing_pair = record.get("pair_address")
                pair = self._select_pair(
                    mint, pairs_by_mint.get(mint, []), existing_pair
                )

                if pair is None:
                    record["missing_snapshot_count"] = int(
                        record.get("missing_snapshot_count", 0)
                    ) + 1
                    record["last_status"] = (
                        "PAIR_NOT_RETURNED" if existing_pair else "NO_ELIGIBLE_PAIR"
                    )
                    if record.get("status") == "PENDING_INITIAL_SNAPSHOT":
                        record["initial_attempts"] = int(
                            record.get("initial_attempts", 0)
                        ) + 1
                        if record["initial_attempts"] >= self.max_initial_attempts:
                            record["status"] = "NO_VALID_BASELINE"
                    record["next_snapshot_at"] = _iso(
                        now + timedelta(seconds=self.snapshot_interval)
                    )
                    missing += 1
                    continue

                snapshot = self._snapshot_from_pair(mint, pair, now)
                if snapshot is None:
                    record["missing_snapshot_count"] = int(
                        record.get("missing_snapshot_count", 0)
                    ) + 1
                    record["last_status"] = "INCOMPLETE_MARKET_METRICS"
                    record["next_snapshot_at"] = _iso(
                        now + timedelta(seconds=self.snapshot_interval)
                    )
                    missing += 1
                    continue

                if record.get("status") == "PENDING_INITIAL_SNAPSHOT":
                    if snapshot["price_usd"] <= 0 or snapshot["liquidity_usd"] <= 0:
                        record["initial_attempts"] = int(
                            record.get("initial_attempts", 0)
                        ) + 1
                        record["last_status"] = "INVALID_INITIAL_METRICS"
                        if record["initial_attempts"] >= self.max_initial_attempts:
                            record["status"] = "NO_VALID_BASELINE"
                        record["next_snapshot_at"] = _iso(
                            now + timedelta(seconds=self.snapshot_interval)
                        )
                        missing += 1
                        continue
                    record["pair_address"] = snapshot["pair_address"]
                    record["pair_created_at"] = snapshot["pair_created_at"]
                    record["first_market_observation_at"] = snapshot["observed_at"]
                    record["window_end_at"] = _iso(
                        now + timedelta(hours=24)
                    )
                    record["status"] = "TRACKING"

                last_observed = _parse_time(record.get("last_observed_at"))
                if last_observed is not None and now <= last_observed:
                    record["last_status"] = "DUPLICATE_OR_NON_MONOTONIC_TIMESTAMP"
                    record["next_snapshot_at"] = _iso(
                        now + timedelta(seconds=self.snapshot_interval)
                    )
                    continue

                _append_jsonl(self.observations_file, [snapshot])
                record["last_observed_at"] = snapshot["observed_at"]
                record["snapshot_count"] = int(record.get("snapshot_count", 0)) + 1
                record["last_status"] = "SNAPSHOT_SAVED"
                record["next_snapshot_at"] = _iso(
                    now + timedelta(seconds=self.snapshot_interval)
                )
                snapshots_added += 1

        return {
            "snapshot_requests": requests_used,
            "snapshots_added": snapshots_added,
            "snapshots_missing": missing,
        }

    def run_once(self) -> dict[str, Any]:
        now = self.now_fn().astimezone(timezone.utc)
        self.requests_this_poll = 0
        cooldown = _parse_time(self.state.get("cooldown_until"))
        if cooldown is not None and now < cooldown:
            return {
                "status": "COOLDOWN",
                "retry_at": _iso(cooldown),
                "requests_used": 0,
            }

        try:
            discovery = self._discover(now)
            self._finish_expired_windows(now)
            snapshot = self._collect_snapshots(now)
        except PublicMarketRateLimit as exc:
            message = str(exc)
            wait = 60
            match = re.search(r"cooldown=(\d+)", message)
            if match:
                wait = min(self.max_retry_after, max(60, int(match.group(1))))
            self.state["cooldown_until"] = _iso(
                now + timedelta(seconds=wait)
            )
            self._save_state()
            LOGGER.warning("Provider rate limit; cooldown_seconds=%s", wait)
            return {
                "status": "RATE_LIMITED",
                "cooldown_seconds": wait,
                "requests_used": self.requests_this_poll,
            }

        self.state["cooldown_until"] = None
        self._save_state()
        return {
            "status": "COMPLETED",
            "discovery": discovery,
            "snapshot": snapshot,
            "tracked_mints": self._active_count(),
            "total_mints": len(self.state["launches"]),
            "requests_used": self.requests_this_poll,
        }

    def run_forever(self, stop_event) -> None:
        LOGGER.info(
            "Public market collector started; provider=DEXSCREENER "
            "helius=DISABLED rpc=DISABLED trading=DISABLED"
        )
        while not stop_event.is_set():
            try:
                result = self.run_once()
                LOGGER.info(
                    "Collector poll: status=%s active=%s total=%s requests=%s "
                    "snapshots_added=%s snapshots_missing=%s",
                    result.get("status"),
                    result.get("tracked_mints", self._active_count()),
                    result.get("total_mints", len(self.state["launches"])),
                    result.get("requests_used", 0),
                    result.get("snapshot", {}).get("snapshots_added", 0),
                    result.get("snapshot", {}).get("snapshots_missing", 0),
                )
            except Exception:
                LOGGER.exception("Unhandled public market collector error.")
            stop_event.wait(self.loop_sleep)


def main() -> None:
    import signal
    import threading

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    stop_event = threading.Event()

    def request_stop(signum, _frame):
        LOGGER.info("Stop signal received; collector will exit cleanly.")
        stop_event.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)

    PublicMarketCollector().run_forever(stop_event)


if __name__ == "__main__":
    main()
