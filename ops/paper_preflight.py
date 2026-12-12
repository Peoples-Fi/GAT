"""Fail-closed preflight for safely resuming an existing GAT PAPER account."""

import json
import math
import os
import stat
from pathlib import Path
from urllib.parse import urlsplit

from agents import adaptive_policy, executor, listener, paper_trader
from config import settings
from ops import paper_session


ROOT = Path(__file__).resolve().parents[1]


class PreflightError(RuntimeError):
    """PAPER startup validation failed."""


def require(condition, message):
    if not condition:
        raise PreflightError(message)
    print(f"OK | {message}")


def require_private_file(path, label):
    path = Path(path)

    require(path.is_file(), f"{label} presente")
    require(not path.is_symlink(), f"{label} no es enlace simbólico")

    metadata = path.stat()
    require(
        stat.S_IMODE(metadata.st_mode) == 0o600,
        f"{label} tiene permisos 600",
    )
    require(
        metadata.st_uid == os.getuid(),
        f"{label} pertenece al usuario del servicio",
    )


def require_expected_number(name, actual, expected):
    try:
        valid = (
            not isinstance(actual, bool)
            and math.isfinite(float(actual))
            and math.isclose(
                float(actual),
                expected,
                rel_tol=0,
                abs_tol=1e-9,
            )
        )
    except (TypeError, ValueError, OverflowError):
        valid = False

    require(valid, f"{name} = {expected}")


def run_preflight(root=None, check_cwd=True):
    # Resolver ROOT en tiempo de ejecución permite aislar las pruebas
    # y evita conservar una ruta obsoleta como argumento predeterminado.
    root = Path(ROOT if root is None else root).resolve()

    if check_cwd:
        require(
            Path.cwd().resolve() == root,
            "Directorio de trabajo correcto",
        )

    env_file = root / ".env"
    require_private_file(env_file, "Archivo privado .env")

    require(
        settings.PAPER_TRADING_ENABLED is True,
        "PAPER habilitado exclusivamente para este servicio",
    )
    require(
        executor.LIVE_TRADING_ENABLED is False,
        "Trading real desactivado en EXECUTOR",
    )
    require(
        getattr(settings, "LIVE_TRADING_ENABLED", False) is False,
        "Trading real desactivado en settings",
    )

    require(
        bool(settings.SOLANA_RPC_URL),
        "SOLANA_RPC_URL configurado",
    )

    ws_endpoint = listener.resolve_websocket_endpoint(
        rpc_url=settings.SOLANA_RPC_URL,
        ws_url=settings.SOLANA_WS_URL or None,
    )
    require(
        urlsplit(ws_endpoint).scheme == "wss",
        "Endpoint WebSocket seguro validado",
    )

    expected_values = {
        "PAPER_INITIAL_CAPITAL": (
            settings.PAPER_INITIAL_CAPITAL, 40.0
        ),
        "PAPER_COMMISSION_RATE": (
            settings.PAPER_COMMISSION_RATE, 0.003
        ),
        "PAPER_SLIPPAGE_BPS": (
            settings.PAPER_SLIPPAGE_BPS, 100.0
        ),
        "PAPER_STOP_LOSS_PCT": (
            settings.PAPER_STOP_LOSS_PCT, 15.0
        ),
        "PAPER_TAKE_PROFIT_PCT": (
            settings.PAPER_TAKE_PROFIT_PCT, 30.0
        ),
        "PAPER_MAX_HOLD_HOURS": (
            settings.PAPER_MAX_HOLD_HOURS, 24.0
        ),
        "PAPER_MAX_PRICE_AGE_SECONDS": (
            settings.PAPER_MAX_PRICE_AGE_SECONDS, 60.0
        ),
        "PAPER_REENTRY_COOLDOWN_SECONDS": (
            settings.PAPER_REENTRY_COOLDOWN_SECONDS, 3600.0
        ),
        "PAPER_MIN_POSITION_USD": (
            settings.PAPER_MIN_POSITION_USD, 1.0
        ),
        "MAX_RISK_PER_TRADE_PCT": (
            settings.MAX_RISK_PER_TRADE_PCT, 1.0
        ),
        "MAX_DAILY_LOSS_PCT": (
            settings.MAX_DAILY_LOSS_PCT, 3.0
        ),
        "MAX_TOTAL_EXPOSURE_PCT": (
            settings.MAX_TOTAL_EXPOSURE_PCT, 20.0
        ),
    }

    for name, (actual, expected) in expected_values.items():
        require_expected_number(name, actual, expected)

    require(
        settings.MAX_OPEN_POSITIONS == 3,
        "Máximo de 3 posiciones",
    )

    data_dir = Path(settings.DATA_DIR).resolve()
    require(data_dir.is_dir(), "Directorio data/ presente")
    require(os.access(data_dir, os.W_OK), "Directorio data/ escribible")

    try:
        policy_document = adaptive_policy.load_policy(
            settings.ADAPTIVE_POLICY_FILE
        )
    except Exception as exc:
        raise PreflightError(
            "La política adaptativa RISK/FILTER no es válida: "
            f"{type(exc).__name__}"
        ) from None

    require(
        policy_document["active_version"] >= 0,
        "Política adaptativa RISK/FILTER válida",
    )
    print(
        "[POLICY] "
        f"active_version={policy_document['active_version']}; "
        f"pending={'YES' if policy_document['pending'] else 'NO'}"
    )

    state_file = Path(paper_trader.STATE_FILE)
    output_file = Path(paper_trader.OUTPUT_FILE)
    progress_file = Path(paper_session.PROGRESS_FILE)

    require(
        state_file.resolve().parent == data_dir,
        "Estado PAPER dentro del directorio data/",
    )
    require(
        output_file.resolve().parent == data_dir,
        "Resultados PAPER dentro del directorio data/",
    )
    require(
        progress_file.resolve().parent == data_dir,
        "Registro de duración dentro del directorio data/",
    )

    require_private_file(state_file, "Cuenta PAPER existente")
    require_private_file(output_file, "Resultados PAPER existentes")
    require_private_file(progress_file, "Registro de duración PAPER")

    try:
        state = paper_trader.load_state(path=state_file)
    except Exception as exc:
        raise PreflightError(
            "No se pudo validar la cuenta PAPER existente: "
            f"{type(exc).__name__}"
        ) from None

    require(
        state["schema_version"] == paper_trader.SCHEMA_VERSION,
        "Esquema de cuenta PAPER compatible",
    )
    require(
        math.isclose(
            float(state["initial_capital"]),
            40.0,
            rel_tol=0,
            abs_tol=1e-9,
        ),
        "Capital histórico PAPER de $40 preservado",
    )
    require(
        isinstance(state["cycle_count"], int)
        and not isinstance(state["cycle_count"], bool)
        and state["cycle_count"] >= 0,
        "Contador histórico de ciclos válido",
    )

    try:
        output = json.loads(output_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PreflightError(
            "No se pudieron validar los resultados PAPER: "
            f"{type(exc).__name__}"
        ) from None

    require(
        isinstance(output, dict),
        "Resultados PAPER con estructura de objeto",
    )
    require(
        output.get("live_execution") is False,
        "Resultados históricos confirman LIVE desactivado",
    )
    require(
        output.get("orders_submitted") == 0,
        "Resultados históricos confirman cero órdenes reales",
    )
    require(
        output.get("cycle_count") == state["cycle_count"],
        "Contador de resultados coincide con la cuenta",
    )
    require(
        isinstance(output.get("cash_balance"), (int, float))
        and not isinstance(output.get("cash_balance"), bool)
        and math.isclose(
            float(output["cash_balance"]),
            float(state["cash_balance"]),
            rel_tol=0,
            abs_tol=1e-8,
        ),
        "Saldo de resultados coincide con la cuenta",
    )
    require(
        output.get("open_positions") == len(state["positions"]),
        "Posiciones de resultados coinciden con la cuenta",
    )

    try:
        progress = paper_session.load_progress(progress_file)
    except Exception as exc:
        raise PreflightError(
            "No se pudo validar el registro de duración: "
            f"{type(exc).__name__}"
        ) from None

    require(
        progress["status"] not in {"COMPLETED", "FAILED"},
        "Registro de duración permite reanudación",
    )
    require(
        progress["completed_seconds"] < paper_session.DURATION_SECONDS,
        "Queda tiempo de observación PAPER pendiente",
    )
    require(
        progress["target_seconds"] == paper_session.DURATION_SECONDS,
        "Objetivo de observación de 168 horas",
    )

    print("PRECHECK: APROBADO")
    print("PAPER: cuenta existente; no se crea ni reinicia.")
    print("LIVE: DISABLED")
    return True


def main():
    try:
        run_preflight()
    except Exception as exc:
        print(
            f"PRECHECK RECHAZADO | "
            f"{type(exc).__name__}: {exc}"
        )
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
