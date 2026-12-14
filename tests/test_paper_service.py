import asyncio
import stat
import sys

from ops import paper_service, paper_session


PRIOR_SECONDS = 4222.315


def make_progress(path):
    progress = paper_session.create_progress(
        completed_seconds=PRIOR_SECONDS,
    )
    paper_session.save_progress(progress, path)
    return progress


def test_supervisor_preserves_time_when_interrupted(tmp_path):
    async def scenario():
        path = tmp_path / "progress.json"
        make_progress(path)

        stop_event = asyncio.Event()

        async def fake_service():
            await asyncio.Event().wait()

        async def request_stop():
            await asyncio.sleep(0.05)
            stop_event.set()

        stop_task = asyncio.create_task(request_stop())

        try:
            result = await paper_service.supervise(
                fake_service,
                progress_file=path,
                checkpoint_interval=0.01,
                stop_event=stop_event,
                install_signal_handlers=False,
            )
        finally:
            await stop_task

        return result, paper_session.load_progress(path)

    result, progress = asyncio.run(scenario())

    assert result == 2
    assert progress["status"] == "PAUSED"
    assert progress["active_run"] is None
    assert progress["completed_seconds"] > PRIOR_SECONDS
    assert len(progress["run_history"]) == 1
    assert progress["run_history"][0]["result"] == (
        "INTERRUPTED_BY_REQUESTED"
    )


def test_supervisor_recovers_unclean_checkpoint_before_new_run(tmp_path):
    async def scenario():
        path = tmp_path / "progress.json"

        progress = make_progress(path)
        progress = paper_session.begin_run(progress)
        progress = paper_session.checkpoint_run(progress, 30)
        paper_session.save_progress(progress, path)

        async def fake_service():
            return 94

        result = await paper_service.supervise(
            fake_service,
            progress_file=path,
            checkpoint_interval=0.01,
            install_signal_handlers=False,
        )

        return result, paper_session.load_progress(path)

    result, progress = asyncio.run(scenario())

    assert result == 1
    assert progress["status"] == "PAUSED"
    assert progress["active_run"] is None
    assert progress["completed_seconds"] >= PRIOR_SECONDS + 30
    assert len(progress["run_history"]) == 2
    assert progress["run_history"][0]["result"] == (
        "RECOVERED_AFTER_UNCLEAN_EXIT"
    )
    assert progress["run_history"][1]["result"] == (
        "SERVICE_RETURNED_EARLY"
    )


def test_supervisor_records_service_exception_and_remains_recoverable(
    tmp_path,
):
    async def scenario():
        path = tmp_path / "progress.json"
        make_progress(path)

        async def failing_service():
            raise RuntimeError("simulated listener failure")

        result = await paper_service.supervise(
            failing_service,
            progress_file=path,
            checkpoint_interval=0.01,
            install_signal_handlers=False,
        )

        return result, paper_session.load_progress(path)

    result, progress = asyncio.run(scenario())

    assert result == 1
    assert progress["status"] == "PAUSED"
    assert progress["active_run"] is None
    assert progress["run_history"][-1]["result"] == (
        "SERVICE_ERROR:RuntimeError"
    )


def test_supervisor_completes_exact_deadline_without_monotonic_drift(
    tmp_path,
    monkeypatch,
):
    import asyncio

    async def immediate_sleep(_delay):
        return None

    monkeypatch.setattr(paper_service.asyncio, "sleep", immediate_sleep)

    async def scenario():
        path = tmp_path / "progress.json"

        starting = paper_session.DURATION_SECONDS - 0.01
        progress = paper_session.create_progress(
            completed_seconds=starting,
        )
        paper_session.save_progress(progress, path)

        async def fake_service():
            await asyncio.Event().wait()

        result = await paper_service.supervise(
            fake_service,
            progress_file=path,
            checkpoint_interval=0.01,
            install_signal_handlers=False,
            monotonic_func=lambda: 100.0,
        )

        return result, paper_session.load_progress(path)

    result, progress = asyncio.run(scenario())

    assert result == 0
    assert progress["status"] == "COMPLETED"
    assert progress["completed_seconds"] == paper_session.DURATION_SECONDS
    assert progress["active_run"] is None


def test_supervisor_rejects_invalid_checkpoint_interval(tmp_path):
    path = tmp_path / "progress.json"
    make_progress(path)

    async def scenario():
        async def fake_service():
            await asyncio.Event().wait()

        await paper_service.supervise(
            fake_service,
            progress_file=path,
            checkpoint_interval=0,
            install_signal_handlers=False,
        )

    with pytest.raises(ValueError):
        asyncio.run(scenario())


def test_main_restores_original_streams_before_closing_log(
    tmp_path,
    monkeypatch,
):
    log_path = tmp_path / "paper.log"
    original_stdout = sys.stdout
    original_stderr = sys.stderr

    async def fake_supervise():
        print("SUPERVISOR_TEST_OUTPUT")
        return 0

    monkeypatch.setattr(paper_service, "LOG_FILE", log_path)
    monkeypatch.setattr(paper_service, "supervise", fake_supervise)

    result = paper_service.main()

    assert result == 0
    assert sys.stdout is original_stdout
    assert sys.stderr is original_stderr
    assert "SUPERVISOR_TEST_OUTPUT" in log_path.read_text(
        encoding="utf-8"
    )
    assert stat.S_IMODE(log_path.stat().st_mode) == 0o600


# pytest se importa explícitamente para mantener las pruebas independientes.
import pytest
