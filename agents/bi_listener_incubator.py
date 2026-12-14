"""Read-only 5/15/30/60-minute launch incubator for allowlisted programs.

No Grok calls, full pipeline cycles, FILTER/RISK overrides, or orders.
"""
import json
import math
import os
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from config import settings

STATE_FILE = Path(settings.BI_LISTENER_INCUBATOR_FILE)
CHECKPOINTS_MINUTES = (5, 15, 30, 60)
MAX_RETRIES_PER_CHECKPOINT = 6
RETRY_DELAY_SECONDS = 60.0
_STATE_LOCK = threading.RLock()


def _timestamp(value):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def _finite(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _read_state(path=None):
    source = Path(path or STATE_FILE)
    if not source.exists():
        return {"schema_version": 1, "launches": {}}
    with source.open("r", encoding="utf-8") as handle:
        state = json.load(handle)
    if (
        not isinstance(state, dict)
        or state.get("schema_version") != 1
        or not isinstance(state.get("launches"), dict)
    ):
        raise ValueError("Estado del Listener Incubator inválido.")
    for launch in state["launches"].values():
        if (
            not isinstance(launch, dict)
            or not isinstance(launch.get("checkpoints"), dict)
        ):
            raise ValueError("Registro de incubación inválido.")
    return state


def _write_state(state, path=None):
    target = Path(path or STATE_FILE)
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent)
    )
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(
                state, handle, indent=2, ensure_ascii=False, allow_nan=False
            )
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def register_launch(record, *, now=None, state_path=None):
    """Register only a mint created in an explicitly allowlisted program tx."""
    if not settings.BI_LISTENER_INCUBATOR_ENABLED:
        return {"status": "DISABLED"}
    if not isinstance(record, dict) or record.get("event_type") != "MINT_INITIALIZATION":
        return {"status": "INVALID_EVENT"}
    mint = record.get("mint")
    program_ids = record.get("transaction_program_ids")
    if (
        not isinstance(mint, str) or not mint.strip()
        or not isinstance(program_ids, list)
    ):
        return {"status": "MISSING_LAUNCH_EVIDENCE"}
    registry = settings.BI_LAUNCHPAD_PROGRAMS
    matched = [item for item in program_ids if item in registry]
    if not matched:
        return {"status": "IGNORED_NOT_ALLOWLISTED"}
    observed_at = _timestamp(now or datetime.now(timezone.utc))
    if observed_at is None:
        raise ValueError("now debe incluir una zona horaria.")
    mint = mint.strip()
    with _STATE_LOCK:
        state = _read_state(state_path)
        launches = state["launches"]
        if mint in launches:
            return {"status": "ALREADY_REGISTERED", "mint": mint}
        checkpoints = {}
        for minutes in CHECKPOINTS_MINUTES:
            due = observed_at + timedelta(minutes=minutes)
            checkpoints[f"{minutes}m"] = {
                "target_at": due.isoformat(),
                "next_attempt_at": due.isoformat(),
                "status": "PENDING",
                "attempts": 0,
                "snapshot": None,
            }
        launches[mint] = {
            "schema_version": 1,
            "mint": mint,
            "launchpad_program_id": matched[0],
            "launchpad_name": registry[matched[0]],
            "listener_received_at": observed_at.isoformat(),
            "signature": record.get("signature"),
            "slot": record.get("slot"),
            "fee_payer_candidate": record.get("fee_payer_candidate"),
            "mint_authority": record.get("mint_authority"),
            "freeze_authority": record.get("freeze_authority"),
            "checkpoints": checkpoints,
        }
        _write_state(state, state_path)
    return {
        "status": "REGISTERED", "mint": mint,
        "launchpad": registry[matched[0]],
    }


def get_due_launches(*, now=None, limit=None, state_path=None):
    current = _timestamp(now or datetime.now(timezone.utc))
    if current is None:
        raise ValueError("now debe incluir una zona horaria.")
    maximum = (
        settings.BI_LISTENER_INCUBATOR_MAX_TOKENS_PER_POLL
        if limit is None else limit
    )
    if isinstance(maximum, bool) or not isinstance(maximum, int) or maximum < 1:
        raise ValueError("limit debe ser un entero positivo.")
    with _STATE_LOCK:
        state = _read_state(state_path)
    due = []
    for mint, launch in state["launches"].items():
        for name, checkpoint in launch["checkpoints"].items():
            if not isinstance(checkpoint, dict) or checkpoint.get("status") != "PENDING":
                continue
            due_at = _timestamp(checkpoint.get("next_attempt_at"))
            if due_at is not None and due_at <= current:
                due.append({
                    "mint": mint,
                    "checkpoint": name,
                    "checkpoint_minutes": int(name[:-1]),
                    "target_at": checkpoint.get("target_at"),
                    "attempts": checkpoint.get("attempts", 0),
                })
    due.sort(
        key=lambda item: (
            item["target_at"], item["mint"], item["checkpoint_minutes"]
        )
    )
    # One real market observation may satisfy at most one checkpoint for a
    # mint. Never copy a single snapshot into several historical timestamps.
    selected = []
    seen_mints = set()
    for item in due:
        if item["mint"] in seen_mints:
            continue
        selected.append(item)
        seen_mints.add(item["mint"])
        if len(selected) >= maximum:
            break
    return selected


def _wallet_evidence(mint, at):
    """Reuse existing wallet BI only when captured no later than snapshot."""
    report_path = Path(settings.DATA_DIR) / "bi_wallet_signal_report.json"
    empty = {
        "creator_prior_launches": None,
        "unique_trader_wallets": None,
        "shared_funding_groups": None,
        "developer_token_retention_pct": None,
        "unique_buyer_growth": None,
        "clustered_buy_groups": None,
    }
    if not report_path.exists():
        return {"status": "NOT_AVAILABLE", **empty}
    try:
        with report_path.open("r", encoding="utf-8") as handle:
            report = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return {"status": "REPORT_UNREADABLE", **empty}
    tokens = report.get("tokens", []) if isinstance(report, dict) else []
    matches = [
        row for row in tokens
        if isinstance(row, dict) and row.get("mint") == mint
        and _timestamp(row.get("wallet_collection_at")) is not None
        and _timestamp(row.get("wallet_collection_at")) <= at
    ]
    if not matches:
        return {"status": "NO_TIME_ALIGNED_WALLET_SAMPLE", **empty}
    matches.sort(key=lambda row: _timestamp(row["wallet_collection_at"]))
    signals = matches[-1].get("signals", [])
    signals = signals if isinstance(signals, list) else []
    for signal in signals:
        if not isinstance(signal, dict):
            continue
        kind = signal.get("type")
        if kind == "CREATOR_PRIOR_PUMPFUN_LAUNCHES":
            empty["creator_prior_launches"] = signal.get("prior_launches_observed")
        elif isinstance(kind, str) and kind.startswith("PARSED_DEX_"):
            empty["unique_trader_wallets"] = signal.get("unique_trader_wallets")
        elif kind == "SHARED_INCOMING_SOL_FUNDER":
            empty["shared_funding_groups"] = signal.get("shared_funder_count")
    return {
        "status": "PARTIAL_WALLET_EVIDENCE",
        **empty,
        "limitations": [
            "Unique trader count is not a unique-buyer count.",
            "Shared funding does not prove coordinated buying.",
            "Verified developer retention time series is not currently available.",
        ],
    }


def record_checkpoint(
    mint, checkpoint_minutes, metrics, *, now=None, state_path=None
):
    if not isinstance(mint, str) or not mint.strip():
        raise ValueError("mint requerido.")
    if checkpoint_minutes not in CHECKPOINTS_MINUTES:
        raise ValueError("checkpoint_minutes no admitido.")
    if not isinstance(metrics, dict):
        raise ValueError("metrics debe ser un diccionario.")
    observed_at = _timestamp(now or metrics.get("market_observed_at"))
    if observed_at is None:
        raise ValueError("Observación sin timestamp con zona horaria.")
    price = _finite(metrics.get("price_usd"))
    if price is None or price <= 0:
        raise ValueError("Checkpoint sin precio de mercado válido.")
    snapshot = {
        "observed_at": observed_at.isoformat(),
        "provider": "dexscreener",
        "pair_address": metrics.get("pair_address"),
        "dex": metrics.get("dex"),
        "provider_price_observed_at": metrics.get("price_observed_at"),
        "price_timestamp_quality": metrics.get("price_timestamp_quality", "UNKNOWN"),
        "price_usd": _finite(metrics.get("price_usd")),
        "liquidity_usd": _finite(metrics.get("liquidity")),
        "market_cap_usd": _finite(metrics.get("market_cap")),
        "volume_1h_usd": _finite(metrics.get("volume_1h")),
        "price_change_1h_pct": _finite(metrics.get("price_change_1h")),
        "buys_1h": _finite(metrics.get("buys_1h")),
        "sells_1h": _finite(metrics.get("sells_1h")),
        "unique_buyer_count": None,
        "clustered_buy_groups": None,
        "wallet_evidence": _wallet_evidence(mint.strip(), observed_at),
        "live_execution": False,
        "orders_submitted": 0,
    }
    with _STATE_LOCK:
        state = _read_state(state_path)
        launch = state["launches"].get(mint.strip())
        if not isinstance(launch, dict):
            return {"status": "LAUNCH_NOT_FOUND", "mint": mint}
        checkpoint = launch["checkpoints"].get(f"{checkpoint_minutes}m")
        if not isinstance(checkpoint, dict):
            return {"status": "CHECKPOINT_NOT_FOUND", "mint": mint}
        if checkpoint.get("status") == "COMPLETED":
            return {"status": "ALREADY_COMPLETED", "mint": mint}
        checkpoint["status"] = "COMPLETED"
        checkpoint["snapshot"] = snapshot
        checkpoint["completed_at"] = observed_at.isoformat()
        if not launch.get("pool_address") and isinstance(
            snapshot.get("pair_address"), str
        ) and snapshot["pair_address"].strip():
            launch["pool_address"] = snapshot["pair_address"].strip()
        _write_state(state, state_path)
    return {
        "status": "COMPLETED", "mint": mint,
        "checkpoint": f"{checkpoint_minutes}m",
    }


def record_retry(
    mint, checkpoint_minutes, *, now=None,
    reason="MARKET_DATA_UNAVAILABLE", state_path=None,
):
    current = _timestamp(now or datetime.now(timezone.utc))
    if current is None:
        raise ValueError("now debe incluir zona horaria.")
    if checkpoint_minutes not in CHECKPOINTS_MINUTES:
        raise ValueError("checkpoint_minutes no admitido.")
    with _STATE_LOCK:
        state = _read_state(state_path)
        launch = state["launches"].get(mint)
        if not isinstance(launch, dict):
            return {"status": "LAUNCH_NOT_FOUND"}
        checkpoint = launch["checkpoints"].get(f"{checkpoint_minutes}m")
        if not isinstance(checkpoint, dict):
            return {"status": "CHECKPOINT_NOT_FOUND"}
        attempts = int(checkpoint.get("attempts", 0)) + 1
        checkpoint["attempts"] = attempts
        checkpoint["last_error"] = str(reason)[:80]
        if attempts >= MAX_RETRIES_PER_CHECKPOINT:
            checkpoint["status"] = "INSUFFICIENT_DATA"
            checkpoint["completed_at"] = current.isoformat()
        else:
            checkpoint["next_attempt_at"] = (
                current + timedelta(seconds=RETRY_DELAY_SECONDS)
            ).isoformat()
        _write_state(state, state_path)
    return {"status": checkpoint["status"], "attempts": attempts}


def collect_due_from_scout(*, now=None, state_path=None):
    """Collect market snapshots in bounded batches; never runs a GAT cycle."""
    if not settings.BI_LISTENER_INCUBATOR_ENABLED:
        return {
            "status": "DISABLED", "launches_checked": 0,
            "checkpoints_saved": 0,
        }
    from agents import scout
    current = _timestamp(now or datetime.now(timezone.utc))
    if current is None:
        raise ValueError("now debe incluir zona horaria.")
    due = get_due_launches(
        now=current,
        limit=settings.BI_LISTENER_INCUBATOR_MAX_TOKENS_PER_POLL,
        state_path=state_path,
    )
    if not due:
        return {
            "status": "IDLE", "launches_checked": 0,
            "checkpoints_saved": 0,
        }
    mints = sorted({item["mint"] for item in due})
    try:
        pairs = scout.fetch_pairs(mints)
    except Exception as exc:
        for item in due:
            record_retry(
                item["mint"],
                item["checkpoint_minutes"],
                now=current,
                reason=f"PAIR_LOOKUP_{type(exc).__name__}",
                state_path=state_path,
            )
        return {
            "status": "PROVIDER_ERROR",
            "launches_checked": len(mints),
            "checkpoints_due": len(due),
            "checkpoints_saved": 0,
            "error_type": type(exc).__name__,
        }
    saved = 0
    for item in due:
        mint = item["mint"]
        with _STATE_LOCK:
            state = _read_state(state_path)
            launch = state["launches"].get(mint, {})
            anchored_pool = launch.get("pool_address")
        pair = None
        if anchored_pool:
            pair = next(
                (
                    candidate for candidate in pairs
                    if isinstance(candidate, dict)
                    and candidate.get("pairAddress") == anchored_pool
                ),
                None,
            )
        else:
            pair = scout.select_best_pair(mint, pairs)
        if pair is None:
            record_retry(
                mint, item["checkpoint_minutes"], now=current,
                reason="ANCHORED_PAIR_NOT_AVAILABLE" if anchored_pool else "PAIR_NOT_AVAILABLE",
                state_path=state_path,
            )
            continue
        try:
            metrics = scout.extract_metrics(pair)
            metrics["market_observed_at"] = current.isoformat()
            scout.append_market_observation(metrics)
            result = record_checkpoint(
                mint, item["checkpoint_minutes"], metrics,
                now=current, state_path=state_path,
            )
        except Exception as exc:
            record_retry(
                mint, item["checkpoint_minutes"], now=current,
                reason=f"CHECKPOINT_{type(exc).__name__}",
                state_path=state_path,
            )
            continue
        if result.get("status") == "COMPLETED":
            saved += 1
    return {
        "status": "COMPLETED",
        "launches_checked": len(mints),
        "checkpoints_due": len(due),
        "checkpoints_saved": saved,
        "requests_used_estimate": math.ceil(
            len(mints) / max(1, scout.BATCH_SIZE)
        ),
        "mode": "READ_ONLY_NO_GROK_NO_PIPELINE_CYCLE",
    }


def build_summary(state=None, *, state_path=None):
    if state is None:
        with _STATE_LOCK:
            state = _read_state(state_path)
    launches = state.get("launches", {}) if isinstance(state, dict) else {}
    counts = {
        "registered": len(launches),
        "completed_checkpoints": 0,
        "insufficient_checkpoints": 0,
        "pending_checkpoints": 0,
    }
    for launch in launches.values():
        for checkpoint in launch.get("checkpoints", {}).values():
            status = checkpoint.get("status")
            if status == "COMPLETED":
                counts["completed_checkpoints"] += 1
            elif status == "INSUFFICIENT_DATA":
                counts["insufficient_checkpoints"] += 1
            elif status == "PENDING":
                counts["pending_checkpoints"] += 1
    return {
        "status": "COMPLETED", **counts,
        "trading_enabled": False, "grok_calls": 0,
    }
