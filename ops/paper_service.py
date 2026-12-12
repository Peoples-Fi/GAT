"""Resumable seven-day GAT PAPER supervisor."""

from __future__ import annotations

import asyncio
import os
import signal
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

from ops import paper_session


LOG_FILE = Path(
    os.getenv(
        "GAT_PAPER_SERVICE_LOG_FILE",
        "/var/log/gat/paper-7day.log",
    )
)
DURATION_SECONDS = paper_session.DURATION_SECONDS
CHECKPOINT_INTERVAL_SECONDS = 15.0
SHUTDOWN_TIMEOUT_SECONDS = 25 * 60


class Tee:
    """Forward output to the original stream and the private session log."""

    def __init__(self, *streams):
        self.streams = streams

    @property
    def encoding(self):
        return getattr(self.streams[0], "encoding", "utf-8")

    @property
    def errors(self):
        return getattr(self.streams[0], "errors", "strict")

    def write(self, value):
        for stream in self.streams:
            stream.write(value)
        return len(value)

    def writelines(self, lines):
        for line in lines:
            self.write(line)

    def flush(self):
        for stream in self.streams:
            stream.flush()

    def isatty(self):
        return False

    def fileno(self):
        return self.streams[0].fileno()

    def writable(self):
        return True


def _utc_now():
    return datetime.now(timezone.utc)


def _validate_interval(value):
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or value <= 0
    ):
        raise ValueError("checkpoint_interval debe ser positivo.")


async def supervise(
    run_service_func=None,
    *,
    progress_file=None,
    checkpoint_interval=CHECKPOINT_INTERVAL_SECONDS,
    stop_event=None,
    install_signal_handlers=True,
    monotonic_func=None,
    utc_now_func=None,
):
    """Run GAT, checkpoint active time and preserve progress on interruption."""

    _validate_interval(checkpoint_interval)

    if run_service_func is None:
        from main import run_service
        run_service_func = run_service

    if not callable(run_service_func):
        raise ValueError("run_service_func debe ser invocable.")

    if monotonic_func is None:
        monotonic_func = time.monotonic

    if utc_now_func is None:
        utc_now_func = _utc_now

    if stop_event is None:
        stop_event = asyncio.Event()

    progress = paper_session.load_progress(progress_file)

    if progress["status"] in {"COMPLETED", "FAILED"}:
        raise paper_session.ProgressError(
            "La sesión PAPER no admite otra ejecución."
        )

    progress = paper_session.begin_run(
        progress,
        started_at=utc_now_func(),
    )
    paper_session.save_progress(progress, progress_file)

    active = progress["active_run"]
    base_completed = float(active["base_completed_seconds"])
    remaining = DURATION_SECONDS - base_completed

    if remaining <= 0:
        raise paper_session.ProgressError(
            "No queda tiempo de observación PAPER pendiente."
        )

    run_started = monotonic_func()
    loop = asyncio.get_running_loop()

    stop_reason = {"signal": None}
    installed_signals = []

    def request_stop(signum):
        if stop_reason["signal"] is None:
            stop_reason["signal"] = signum.name
            print(f"[PAPER_SERVICE] Señal recibida: {signum.name}")
            stop_event.set()

    if install_signal_handlers:
        for signum in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(signum, request_stop, signum)
            installed_signals.append(signum)

    print("=" * 64)
    print("GAT | PAPER TRADING SUPERVISOR")
    print(f"Inicio UTC: {active['started_at']}")
    print(f"Tiempo previo acumulado: {base_completed:.3f}s")
    print(f"Tiempo pendiente: {remaining:.3f}s")
    print(f"Duración objetivo: {DURATION_SECONDS}s")
    print("PAPER: ENABLED")
    print("LIVE: DISABLED")
    print("=" * 64)

    service_task = asyncio.create_task(
        run_service_func(),
        name="gat-continuous-service",
    )
    timer_task = asyncio.create_task(
        asyncio.sleep(remaining),
        name="gat-seven-day-deadline",
    )
    signal_task = asyncio.create_task(
        stop_event.wait(),
        name="gat-stop-signal",
    )

    session_result = None

    def persist_checkpoint():
        # Cuando vence el temporizador, el objetivo de duración ya se
        # alcanzó. Evitar una diferencia de microsegundos del reloj
        # monotónico que impida marcar la sesión como COMPLETED.
        if session_result == "COMPLETED_7_DAYS_GRACEFUL":
            elapsed = remaining
        else:
            elapsed = min(
                remaining,
                max(0.0, monotonic_func() - run_started),
            )

        updated = paper_session.checkpoint_run(
            progress,
            elapsed,
            checkpoint_at=utc_now_func(),
        )
        paper_session.save_progress(updated, progress_file)
        return updated, elapsed

    try:
        while True:
            done, _ = await asyncio.wait(
                {service_task, timer_task, signal_task},
                timeout=checkpoint_interval,
                return_when=asyncio.FIRST_COMPLETED,
            )

            progress, _ = persist_checkpoint()

            if service_task in done:
                try:
                    service_task.result()
                except BaseException as exc:
                    session_result = (
                        f"SERVICE_ERROR:{type(exc).__name__}"
                    )
                    print(
                        f"[PAPER_SESSION_RESULT] {session_result} "
                        f"error={exc!r}"
                    )
                    traceback.print_exception(
                        type(exc),
                        exc,
                        exc.__traceback__,
                    )
                else:
                    session_result = "SERVICE_RETURNED_EARLY"
                    print(
                        "[PAPER_SESSION_RESULT] "
                        "SERVICE_RETURNED_EARLY"
                    )
                break

            if timer_task in done:
                session_result = "COMPLETED_7_DAYS_GRACEFUL"
                print("[PAPER_SERVICE] Se alcanzaron las 168 horas.")
                break

            if signal_task in done:
                reason = stop_reason["signal"] or "REQUESTED"
                session_result = f"INTERRUPTED_BY_{reason}"
                break

        # Un solo camino de salida: detener el pipeline y esperar su cierre.
        if not service_task.done():
            print(
                "[PAPER_SERVICE] Solicitando apagado ordenado del pipeline."
            )
            service_task.cancel()

            try:
                await asyncio.wait_for(
                    service_task,
                    timeout=SHUTDOWN_TIMEOUT_SECONDS,
                )
            except asyncio.CancelledError:
                print("[PAPER_SERVICE] Listener y pipeline cerrados.")
            except asyncio.TimeoutError:
                session_result = "SHUTDOWN_TIMEOUT"
                print("[PAPER_SESSION_RESULT] SHUTDOWN_TIMEOUT")
            except BaseException as exc:
                session_result = (
                    f"SHUTDOWN_ERROR:{type(exc).__name__}"
                )
                print(
                    f"[PAPER_SESSION_RESULT] {session_result} "
                    f"error={exc!r}"
                )
                traceback.print_exception(
                    type(exc),
                    exc,
                    exc.__traceback__,
                )

        # Incluir el tiempo empleado en el apagado ordenado.
        progress, elapsed = persist_checkpoint()

        progress = paper_session.finish_run(
            progress,
            elapsed,
            session_result,
            ended_at=utc_now_func(),
        )
        paper_session.save_progress(progress, progress_file)

        print(
            f"[PAPER_SESSION_RESULT] {session_result}"
        )
        print(
            f"[ELAPSED_SECONDS] "
            f"{progress['completed_seconds']:.3f}"
        )
        print(f"[END_UTC] {progress['updated_at']}")

        if session_result == "COMPLETED_7_DAYS_GRACEFUL":
            print("[PAPER_SESSION_RESULT] COMPLETED_7_DAYS_GRACEFUL")
            return 0

        if session_result.startswith("INTERRUPTED_BY_"):
            return 2

        return 1

    except BaseException:
        # El último checkpoint persistido permite recuperar el tiempo
        # confirmado en el siguiente arranque.
        if not service_task.done():
            service_task.cancel()
            await asyncio.gather(
                service_task,
                return_exceptions=True,
            )
        raise

    finally:
        for task in (timer_task, signal_task):
            if not task.done():
                task.cancel()

        await asyncio.gather(
            timer_task,
            signal_task,
            return_exceptions=True,
        )

        for signum in installed_signals:
            loop.remove_signal_handler(signum)


def _open_private_log(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT
    flags |= getattr(os, "O_NOFOLLOW", 0)

    fd = os.open(path, flags, 0o600)

    try:
        os.fchmod(fd, 0o600)
        return os.fdopen(
            fd,
            "a",
            encoding="utf-8",
            buffering=1,
        )
    except BaseException:
        os.close(fd)
        raise


def main():
    log_handle = _open_private_log(LOG_FILE)

    original_stdout = sys.stdout
    original_stderr = sys.stderr

    tee_stdout = Tee(original_stdout, log_handle)
    tee_stderr = Tee(original_stderr, log_handle)

    sys.stdout = tee_stdout
    sys.stderr = tee_stderr

    exit_code = 1

    try:
        exit_code = asyncio.run(supervise())

    except BaseException as exc:
        print(
            f"[PAPER_SESSION_RESULT] SUPERVISOR_FAILURE "
            f"error_type={type(exc).__name__} "
            f"error={exc!r}"
        )
        traceback.print_exception(
            type(exc),
            exc,
            exc.__traceback__,
        )
        exit_code = 1

    finally:
        flush_error = None

        try:
            tee_stdout.flush()
            tee_stderr.flush()
            log_handle.flush()
            os.fsync(log_handle.fileno())
        except BaseException as exc:
            flush_error = exc

        # Fundamental: restaurar los streams originales ANTES de cerrar
        # el archivo usado por Tee. Evita flush sobre un archivo cerrado
        # durante la finalización del intérprete.
        sys.stdout = original_stdout
        sys.stderr = original_stderr

        try:
            log_handle.close()
        except BaseException as exc:
            if flush_error is None:
                flush_error = exc

        if flush_error is not None:
            try:
                original_stderr.write(
                    "[PAPER_SERVICE] Error cerrando el registro: "
                    f"{type(flush_error).__name__}\n"
                )
                original_stderr.flush()
            except Exception:
                pass
            exit_code = 1

    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
