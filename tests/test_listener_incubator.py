from datetime import datetime, timedelta, timezone

from agents import listener_incubator
from config import settings


BASE = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
MINT = "So11111111111111111111111111111111111111112"
LAUNCHPAD = "KnownPumpLaunchpadProgram"


def _event(**overrides):
    value = {
        "event_type": "MINT_INITIALIZATION",
        "mint": MINT,
        "signature": "IncubatorSignature",
        "slot": 123,
        "launchpad_program_id": LAUNCHPAD,
        "launchpad_verified": True,
        "creator_address": None,
    }
    value.update(overrides)
    return value


def _configure(monkeypatch):
    monkeypatch.setattr(settings, "GAT_LISTENER_INCUBATOR_ENABLED", True)
    monkeypatch.setattr(
        settings,
        "GAT_LISTENER_KNOWN_LAUNCHPAD_PROGRAM_IDS",
        (LAUNCHPAD,),
    )


def test_register_accepts_only_known_verified_launchpad_mints(
    tmp_path, monkeypatch
):
    _configure(monkeypatch)
    worker = listener_incubator.ListenerIncubator(
        state_path=tmp_path / "state.json",
        observations_path=tmp_path / "observations.jsonl",
    )

    queued = worker.register(_event(), now=BASE)
    unknown = worker.register(
        _event(
            mint="EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
            launchpad_program_id="UnknownLaunchpad",
        ),
        now=BASE,
    )
    unverified = worker.register(
        _event(
            mint="Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",
            launchpad_verified=False,
        ),
        now=BASE,
    )

    assert queued["status"] == "QUEUED"
    assert queued["execution_eligible"] is False
    assert unknown["status"] == "UNKNOWN_LAUNCHPAD"
    assert unverified["status"] == "UNKNOWN_LAUNCHPAD"


def test_rechecks_mint_at_5_15_30_and_60_minutes_without_grok_or_paper(
    tmp_path, monkeypatch
):
    _configure(monkeypatch)
    worker = listener_incubator.ListenerIncubator(
        state_path=tmp_path / "state.json",
        observations_path=tmp_path / "observations.jsonl",
        max_batch_size=5,
    )
    queued = worker.register(_event(), now=BASE)
    assert queued["scheduled_horizons_minutes"] == [5, 15, 30, 60]

    pair = {
        "chainId": "solana",
        "baseToken": {"address": MINT},
        "pairAddress": "IncubatorPool",
        "priceUsd": "0.01",
    }
    calls = []
    monkeypatch.setattr(
        listener_incubator.scout,
        "fetch_pairs",
        lambda mints: calls.append(list(mints)) or [pair],
    )
    monkeypatch.setattr(
        listener_incubator.scout,
        "select_best_pair",
        lambda mint, pairs: pairs[0] if mint == MINT else None,
    )
    monkeypatch.setattr(
        listener_incubator.scout,
        "extract_metrics",
        lambda selected: {
            "price_usd": 0.01,
            "liquidity": 25000.0,
            "market_cap": 120000.0,
            "volume_1h": 60000.0,
            "age_hours": 0.1,
            "buys_1h": 35,
            "sells_1h": 12,
            "price_change_1h": 5.0,
        },
    )

    totals = []
    for minute in (5, 15, 30, 60):
        result = worker.process_due(now=BASE + timedelta(minutes=minute))
        totals.append(result)

    assert [item["mints_checked"] for item in totals] == [1, 1, 1, 1]
    assert [item["observations_written"] for item in totals] == [1, 1, 1, 1]
    assert all(item["grok_calls"] == 0 for item in totals)
    assert all(item["pipeline_cycles"] == 0 for item in totals)
    assert all(item["paper_orders_submitted"] == 0 for item in totals)
    assert calls == [[MINT], [MINT], [MINT], [MINT]]

    observations = [
        __import__("json").loads(line)
        for line in (tmp_path / "observations.jsonl").read_text(
            encoding="utf-8"
        ).splitlines()
    ]
    assert [item["scheduled_horizon_minutes"] for item in observations] == [
        5, 15, 30, 60
    ]
    assert all(item["execution_eligible"] is False for item in observations)
    assert all(item["grok_called"] is False for item in observations)
    assert all(item["full_pipeline_called"] is False for item in observations)
    assert all(item["paper_orders_submitted"] == 0 for item in observations)

    import json
    state = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
    record = state["records"][MINT]
    assert record["completed"] is True
    assert record["horizon_status"] == {
        "5": "OBSERVED",
        "15": "OBSERVED",
        "30": "OBSERVED",
        "60": "OBSERVED",
    }


def test_incubator_rejects_duplicate_and_bounds_pending_queue(tmp_path, monkeypatch):
    _configure(monkeypatch)
    worker = listener_incubator.ListenerIncubator(
        state_path=tmp_path / "state.json",
        observations_path=tmp_path / "observations.jsonl",
        max_pending=1,
    )
    assert worker.register(_event(), now=BASE)["status"] == "QUEUED"
    assert worker.register(_event(), now=BASE)["status"] == "DUPLICATE_MINT"

    second_mint = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
    result = worker.register(
        _event(mint=second_mint, signature="SecondSignature"),
        now=BASE,
    )
    assert result["status"] == "QUEUE_FULL"


def test_incubator_never_registers_when_disabled(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "GAT_LISTENER_INCUBATOR_ENABLED", False)
    worker = listener_incubator.ListenerIncubator(
        state_path=tmp_path / "state.json",
        observations_path=tmp_path / "observations.jsonl",
    )
    result = worker.register(_event(), now=BASE)
    assert result["status"] == "DISABLED"
    assert result["queued"] is False
    assert not (tmp_path / "state.json").exists()
