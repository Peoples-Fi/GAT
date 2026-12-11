import json
import os
import stat
from datetime import datetime, timedelta, timezone

import pytest

from ops.paper_session import (
    DURATION_SECONDS,
    ProgressError,
    begin_run,
    checkpoint_run,
    create_progress,
    finish_run,
    load_progress,
    save_progress,
    validate_progress,
)


BASE = datetime(2026, 12, 3, 8, 0, tzinfo=timezone.utc)


def stamp(seconds=0):
    return BASE + timedelta(seconds=seconds)


def test_create_progress_starts_paused_with_zero_elapsed():
    progress = create_progress(updated_at=BASE)

    assert progress["status"] == "PAUSED"
    assert progress["completed_seconds"] == 0
    assert progress["target_seconds"] == DURATION_SECONDS
    assert progress["active_run"] is None
    assert progress["run_history"] == []


def test_checkpoint_and_finish_preserve_accumulated_time():
    progress = create_progress(updated_at=BASE)
    progress = begin_run(progress, started_at=BASE)
    progress = checkpoint_run(
        progress,
        30,
        checkpoint_at=stamp(30),
    )

    assert progress["completed_seconds"] == 30
    assert progress["status"] == "RUNNING"

    progress = finish_run(
        progress,
        45,
        "INTERRUPTED",
        ended_at=stamp(45),
    )

    assert progress["completed_seconds"] == 45
    assert progress["status"] == "PAUSED"
    assert progress["active_run"] is None
    assert len(progress["run_history"]) == 1
    assert progress["run_history"][0]["elapsed_seconds"] == 45


def test_begin_run_recovers_previous_unclean_checkpoint_without_double_count():
    progress = create_progress(
        completed_seconds=100,
        updated_at=BASE,
    )
    progress = begin_run(progress, started_at=BASE)
    progress = checkpoint_run(
        progress,
        25,
        checkpoint_at=stamp(25),
    )

    recovered = begin_run(
        progress,
        started_at=stamp(100),
    )

    assert recovered["completed_seconds"] == 125
    assert len(recovered["run_history"]) == 1
    assert recovered["run_history"][0]["result"] == (
        "RECOVERED_AFTER_UNCLEAN_EXIT"
    )
    assert recovered["run_history"][0]["elapsed_seconds"] == 25
    assert recovered["active_run"]["base_completed_seconds"] == 125
    assert recovered["active_run"]["elapsed_seconds"] == 0


def test_progress_can_be_seeded_with_prior_session_history():
    prior = {
        "started_at": "2026-12-03T07:00:45+00:00",
        "ended_at": "2026-12-03T08:11:08+00:00",
        "elapsed_seconds": 4222.315,
        "result": "INTERRUPTED_OR_FAILED",
        "source": "systemd_measured_duration",
    }

    progress = create_progress(
        completed_seconds=4222.315,
        run_history=[prior],
        updated_at=stamp(4223),
    )

    assert progress["completed_seconds"] == 4222.315
    assert progress["run_history"][0] == prior
    assert DURATION_SECONDS - progress["completed_seconds"] == pytest.approx(
        600577.685
    )


def test_completed_status_requires_full_duration():
    progress = create_progress(updated_at=BASE)
    progress = begin_run(progress, started_at=BASE)

    with pytest.raises(ProgressError, match="antes de las 168 horas"):
        finish_run(
            progress,
            60,
            "COMPLETED_7_DAYS_GRACEFUL",
            ended_at=stamp(60),
        )


def test_begin_run_at_full_duration_recovers_as_completed():
    progress = create_progress(updated_at=BASE)
    progress = begin_run(progress, started_at=BASE)
    progress = checkpoint_run(
        progress,
        DURATION_SECONDS,
        checkpoint_at=stamp(DURATION_SECONDS),
    )

    recovered = begin_run(
        progress,
        started_at=stamp(DURATION_SECONDS + 60),
    )

    assert recovered["status"] == "COMPLETED"
    assert recovered["completed_seconds"] == DURATION_SECONDS
    assert recovered["active_run"] is None
    assert len(recovered["run_history"]) == 1
    assert recovered["run_history"][0]["result"] == (
        "RECOVERED_AFTER_UNCLEAN_EXIT"
    )


def test_full_duration_can_be_marked_completed():
    progress = create_progress(updated_at=BASE)
    progress = begin_run(progress, started_at=BASE)
    progress = finish_run(
        progress,
        DURATION_SECONDS,
        "COMPLETED_7_DAYS_GRACEFUL",
        ended_at=stamp(DURATION_SECONDS),
    )

    assert progress["status"] == "COMPLETED"
    assert progress["completed_seconds"] == DURATION_SECONDS


@pytest.mark.parametrize(
    "changes",
    [
        {"schema_version": 99},
        {"target_seconds": 10},
        {"completed_seconds": -1},
        {"completed_seconds": DURATION_SECONDS + 1},
        {"completed_seconds": float("nan")},
        {"completed_seconds": True},
        {"status": "UNKNOWN"},
        {"run_history": {}},
    ],
)
def test_validate_progress_rejects_invalid_data(changes):
    progress = create_progress(updated_at=BASE)
    progress.update(changes)

    with pytest.raises(ProgressError):
        validate_progress(progress)


def test_checkpoint_cannot_move_time_backwards():
    progress = create_progress(updated_at=BASE)
    progress = begin_run(progress, started_at=BASE)
    progress = checkpoint_run(
        progress,
        20,
        checkpoint_at=stamp(20),
    )

    with pytest.raises(ProgressError, match="retroceder"):
        checkpoint_run(
            progress,
            10,
            checkpoint_at=stamp(21),
        )


def test_save_and_load_progress_are_atomic_and_private(tmp_path):
    path = tmp_path / "paper_session_progress.json"
    progress = create_progress(updated_at=BASE)

    save_progress(progress, path)
    loaded = load_progress(path)

    assert loaded == progress
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert not list(tmp_path.glob("*.tmp"))


def test_load_progress_rejects_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_progress(tmp_path / "missing.json")


def test_load_progress_rejects_corrupt_json(tmp_path):
    path = tmp_path / "broken.json"
    path.write_text("{broken", encoding="utf-8")

    with pytest.raises(ProgressError, match="JSONDecodeError"):
        load_progress(path)
