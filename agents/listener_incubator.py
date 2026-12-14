"""Read-only incubation queue for verified known-launchpad mints.

This worker does not call Grok, run the full GAT pipeline, or authorize PAPER.
It only records market snapshots at scheduled post-creation horizons.
"""
import asyncio
import fcntl
import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from config import settings
from agents import scout


RECHECK_MINUTES = (5, 15, 30, 60)
_BASE58 = set("123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz")


def _utc(value=None):
    if value is None:
        return datetime.now(timezone.utc)
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValueError("now debe ser un datetime con zona horaria.")
    return value.astimezone(timezone.utc)


def _parse_time(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def _valid_mint(value):
    return (
        isinstance(value, str)
        and 32 <= len(value) <= 44
        and all(char in _BASE58 for char in value)
    )


def _atomic_json(path, payload):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=str(target.parent),
    )
    temporary = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(
                payload,
                handle,
                indent=2,
                ensure_ascii=False,
                allow_nan=False,
            )
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


class ListenerIncubator:
    """Persistent, bounded, read-only re-evaluation queue."""

    def __init__(
        self,
        *,
        state_path=None,
        observations_path=None,
        max_pending=None,
        max_batch_size=None,
    ):
        self.state_path = Path(
            state_path or settings.GAT_LISTENER_INCUBATOR_STATE_FILE
        )
        self.observations_path = Path(
            observations_path or settings.GAT_LISTENER_INCUBATOR_OBSERVATIONS_FILE
        )
        self.max_pending = (
            settings.GAT_LISTENER_INCUBATOR_MAX_PENDING
            if max_pending is None else max_pending
        )
        self.max_batch_size = (
            settings.GAT_LISTENER_INCUBATOR_MAX_BATCH_SIZE
            if max_batch_size is None else max_batch_size
        )
        if (
            isinstance(self.max_pending, bool)
            or not isinstance(self.max_pending, int)
            or self.max_pending < 1
            or isinstance(self.max_batch_size, bool)
            or not isinstance(self.max_batch_size, int)
            or self.max_batch_size < 1
        ):
            raise ValueError("Límites de Listener incubator inválidos.")

    def _lock(self):
        path = self.state_path.with_name(self.state_path.name + ".lock")
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
        os.fchmod(fd, 0o600)
        return fd

    def _read_state(self):
        if not self.state_path.exists():
            return {"schema_version": 1, "records": {}}
        try:
            state = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raise ValueError("El estado de Listener incubator no es legible.") from None
        if (
            not isinstance(state, dict)
            or state.get("schema_version") != 1
            or not isinstance(state.get("records"), dict)
        ):
            raise ValueError("El esquema de Listener incubator no es válido.")
        return state

    def _write_state(self, state):
        _atomic_json(self.state_path, state)

    def register(self, event, *, now=None):
        """Queue a mint only when a known launchpad instruction was verified."""
        if not settings.GAT_LISTENER_INCUBATOR_ENABLED:
            return {"status": "DISABLED", "queued": False}
        if not isinstance(event, dict):
            return {"status": "INVALID_EVENT", "queued": False}

        mint = event.get("mint")
        launchpad = event.get("launchpad_program_id")
        known = set(settings.GAT_LISTENER_KNOWN_LAUNCHPAD_PROGRAM_IDS)
        if not _valid_mint(mint):
            return {"status": "INVALID_MINT", "queued": False}
        if event.get("launchpad_verified") is not True or launchpad not in known:
            return {"status": "UNKNOWN_LAUNCHPAD", "queued": False}

        registered_at = _utc(now)
        creator = event.get("creator_address")
        if not isinstance(creator, str) or not _valid_mint(creator):
            creator = None

        lock_fd = self._lock()
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX)
            state = self._read_state()
            records = state["records"]
            if mint in records:
                return {"status": "DUPLICATE_MINT", "queued": False}
            pending = sum(
                not item.get("completed", False)
                for item in records.values()
                if isinstance(item, dict)
            )
            if pending >= self.max_pending:
                return {"status": "QUEUE_FULL", "queued": False}

            records[mint] = {
                "mint": mint,
                "launchpad_program_id": launchpad,
                "signature": event.get("signature"),
                "slot": event.get("slot"),
                "creator_address": creator,
                "registered_at": registered_at.isoformat(),
                "scheduled_horizons_minutes": list(RECHECK_MINUTES),
                "horizon_status": {
                    str(minutes): "PENDING" for minutes in RECHECK_MINUTES
                },
                "observations_written": [],
                "completed": False,
                "execution_eligible": False,
                "grok_called": False,
                "full_pipeline_called": False,
                "paper_orders_submitted": 0,
            }
            self._write_state(state)
            return {
                "status": "QUEUED",
                "queued": True,
                "mint": mint,
                "scheduled_horizons_minutes": list(RECHECK_MINUTES),
                "execution_eligible": False,
            }
        finally:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
            os.close(lock_fd)

    def process_due(self, *, now=None):
        """Fetch one batched market snapshot for each due mint; no trading calls."""
        current = _utc(now)
        due = []
        lock_fd = self._lock()
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX)
            state = self._read_state()
            records = state["records"]
            for mint, item in records.items():
                if not isinstance(item, dict) or item.get("completed"):
                    continue
                registered = _parse_time(item.get("registered_at"))
                if registered is None:
                    item["completed"] = True
                    item["queue_status"] = "INVALID_REGISTERED_AT"
                    continue

                pending_horizons = [
                    minutes for minutes in RECHECK_MINUTES
                    if item.get("horizon_status", {}).get(str(minutes)) == "PENDING"
                    and registered + timedelta(minutes=minutes) <= current
                ]
                if not pending_horizons:
                    continue

                selected = max(pending_horizons)
                for minutes in pending_horizons:
                    if minutes < selected:
                        item["horizon_status"][str(minutes)] = "MISSED_SCHEDULE"
                item["horizon_status"][str(selected)] = "IN_PROGRESS"
                due.append({
                    "mint": mint,
                    "scheduled_horizon_minutes": selected,
                    "registered_at": registered.isoformat(),
                    "creator_address": item.get("creator_address"),
                    "launchpad_program_id": item.get("launchpad_program_id"),
                })
                if len(due) >= self.max_batch_size:
                    break
            self._write_state(state)
        finally:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
            os.close(lock_fd)

        if not due:
            return {"status": "IDLE", "mints_checked": 0, "observations_written": 0}

        mints = [item["mint"] for item in due]
        try:
            pairs = scout.fetch_pairs(mints)
            if not isinstance(pairs, list):
                pairs = []
        except Exception:
            pairs = []
            fetch_error = True
        else:
            fetch_error = False

        results = []
        for item in due:
            mint = item["mint"]
            pair = scout.select_best_pair(mint, pairs)
            metrics = scout.extract_metrics(pair) if isinstance(pair, dict) else None
            valid = (
                isinstance(metrics, dict)
                and isinstance(metrics.get("price_usd"), (int, float))
                and metrics["price_usd"] > 0
            )
            results.append({
                **item,
                "observed_at": current.isoformat(),
                "status": "OBSERVED" if valid else (
                    "MARKET_DATA_UNAVAILABLE" if not fetch_error
                    else "MARKET_DATA_REQUEST_FAILED"
                ),
                "market_features": {
                    "price_usd": metrics.get("price_usd") if valid else None,
                    "liquidity_usd": metrics.get("liquidity") if valid else None,
                    "market_cap_usd": metrics.get("market_cap") if valid else None,
                    "volume_1h_usd": metrics.get("volume_1h") if valid else None,
                    "age_hours": metrics.get("age_hours") if valid else None,
                    "buys_1h": metrics.get("buys_1h") if valid else None,
                    "sells_1h": metrics.get("sells_1h") if valid else None,
                    "price_change_1h_pct": (
                        metrics.get("price_change_1h") if valid else None
                    ),
                },
                "creator_features": {
                    "creator_address_available": item["creator_address"] is not None,
                    "creator_history_status": "NOT_COLLECTED",
                    "developer_retention_status": "NOT_COLLECTED",
                },
                "buyer_features": {
                    "clustered_buys_status": "NOT_AVAILABLE_FROM_MARKET_FEED",
                    "unique_buyers_status": "NOT_AVAILABLE_FROM_MARKET_FEED",
                },
                "grok_called": False,
                "full_pipeline_called": False,
                "execution_eligible": False,
                "paper_orders_submitted": 0,
            })

        lock_fd = self._lock()
        written = 0
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX)
            state = self._read_state()
            for result in results:
                mint = result["mint"]
                item = state["records"].get(mint)
                if not isinstance(item, dict):
                    continue
                horizon = str(result["scheduled_horizon_minutes"])
                if item["horizon_status"].get(horizon) != "IN_PROGRESS":
                    continue
                item["horizon_status"][horizon] = result["status"]
                item["observations_written"].append(
                    result["scheduled_horizon_minutes"]
                )
                item["last_observed_at"] = current.isoformat()
                if all(
                    item["horizon_status"].get(str(minutes))
                    in {"OBSERVED", "MARKET_DATA_UNAVAILABLE",
                        "MARKET_DATA_REQUEST_FAILED", "MISSED_SCHEDULE"}
                    for minutes in RECHECK_MINUTES
                ):
                    item["completed"] = True
                self._append_observation(result)
                written += 1
            self._write_state(state)
        finally:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
            os.close(lock_fd)

        return {
            "status": "COMPLETED",
            "mints_checked": len(due),
            "observations_written": written,
            "grok_calls": 0,
            "pipeline_cycles": 0,
            "paper_orders_submitted": 0,
        }

    def _append_observation(self, record):
        target = self.observations_path
        target.parent.mkdir(parents=True, exist_ok=True)
        key = (record.get("mint"), record.get("scheduled_horizon_minutes"))
        if target.exists():
            with target.open("r", encoding="utf-8") as handle:
                for line in handle:
                    try:
                        item = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if (
                        item.get("mint"),
                        item.get("scheduled_horizon_minutes"),
                    ) == key:
                        return False

        fd = os.open(target, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as handle:
                fd = -1
                handle.write(json.dumps(
                    record,
                    ensure_ascii=False,
                    separators=(",", ":"),
                    allow_nan=False,
                ) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
        finally:
            if fd >= 0:
                os.close(fd)
        return True

    async def run(self):
        while True:
            await asyncio.sleep(settings.GAT_LISTENER_INCUBATOR_POLL_SECONDS)
            try:
                result = await asyncio.to_thread(self.process_due)
            except Exception as exc:
                print(
                    "[LISTENER][INCUBATOR] Poll failed; "
                    f"error_type={type(exc).__name__}"
                )
                continue
            if result.get("mints_checked", 0):
                print(
                    "[LISTENER][INCUBATOR] Recheck completed: "
                    f"mints={result['mints_checked']}, "
                    f"observations={result['observations_written']}, "
                    "grok_calls=0, pipeline_cycles=0, paper_orders=0"
                )
