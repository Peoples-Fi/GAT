from datetime import datetime, timedelta, timezone

from agents import bi_listener_incubator
from config import settings


BASE = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
PROGRAM_ID = next(iter(settings.BI_LAUNCHPAD_PROGRAMS))


def mint_record(program_ids):
    return {
        "event_type": "MINT_INITIALIZATION",
        "mint": "MINT_ADDRESS",
        "transaction_program_ids": program_ids,
        "signature": "SIGNATURE",
        "slot": 123,
        "fee_payer_candidate": "FEE_PAYER",
    }


def test_register_only_allowlisted_launchpad_and_schedule_checkpoints(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "BI_LISTENER_INCUBATOR_ENABLED", True)
    state_path = tmp_path / "incubator.json"

    ignored = bi_listener_incubator.register_launch(
        mint_record(["UNKNOWN_PROGRAM"]), now=BASE, state_path=state_path
    )
    assert ignored["status"] == "IGNORED_NOT_ALLOWLISTED"

    result = bi_listener_incubator.register_launch(
        mint_record([PROGRAM_ID]), now=BASE, state_path=state_path
    )
    assert result["status"] == "REGISTERED"

    state = bi_listener_incubator._read_state(state_path)
    launch = state["launches"]["MINT_ADDRESS"]
    assert list(launch["checkpoints"]) == ["5m", "15m", "30m", "60m"]
    assert all(
        item["status"] == "PENDING"
        for item in launch["checkpoints"].values()
    )
    assert launch["fee_payer_candidate"] == "FEE_PAYER"

    due = bi_listener_incubator.get_due_launches(
        now=BASE + timedelta(minutes=5), state_path=state_path
    )
    overdue_all = bi_listener_incubator.get_due_launches(
        now=BASE + timedelta(minutes=70), state_path=state_path
    )
    # A single poll selects only one checkpoint per mint; one price point
    # cannot be copied into several scheduled timestamps.
    assert [item["checkpoint"] for item in overdue_all] == ["5m"]
    assert [(item["checkpoint"], item["mint"]) for item in due] == [
        ("5m", "MINT_ADDRESS")
    ]


def test_registration_is_disabled_by_default_flag(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "BI_LISTENER_INCUBATOR_ENABLED", False)
    result = bi_listener_incubator.register_launch(
        mint_record([PROGRAM_ID]), now=BASE,
        state_path=tmp_path / "incubator.json",
    )
    assert result["status"] == "DISABLED"


def test_checkpoint_persists_snapshot_and_retries_boundedly(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "BI_LISTENER_INCUBATOR_ENABLED", True)
    state_path = tmp_path / "incubator.json"
    bi_listener_incubator.register_launch(
        mint_record([PROGRAM_ID]), now=BASE, state_path=state_path
    )

    metrics = {
        "market_observed_at": (BASE + timedelta(minutes=5)).isoformat(),
        "price_usd": 0.01,
        "liquidity": 10000,
        "market_cap": 50000,
        "volume_1h": 1000,
        "price_change_1h": 10,
        "buys_1h": 25,
        "sells_1h": 8,
        "price_timestamp_quality": "PROVIDER",
        "price_observed_at": (BASE + timedelta(minutes=5)).isoformat(),
    }
    result = bi_listener_incubator.record_checkpoint(
        "MINT_ADDRESS", 5, metrics,
        now=BASE + timedelta(minutes=5), state_path=state_path,
    )
    assert result["status"] == "COMPLETED"

    state = bi_listener_incubator._read_state(state_path)
    snapshot = state["launches"]["MINT_ADDRESS"]["checkpoints"]["5m"]["snapshot"]
    assert snapshot["price_usd"] == 0.01
    assert snapshot["unique_buyer_count"] is None
    assert snapshot["clustered_buy_groups"] is None
    assert snapshot["live_execution"] is False

    for attempt in range(bi_listener_incubator.MAX_RETRIES_PER_CHECKPOINT):
        retry = bi_listener_incubator.record_retry(
            "MINT_ADDRESS", 15, now=BASE + timedelta(minutes=15 + attempt),
            state_path=state_path,
        )
    assert retry["status"] == "INSUFFICIENT_DATA"
