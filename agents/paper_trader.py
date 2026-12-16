
"""Independent, persistent Solana paper-trading engine.

This module never submits real transactions or orders.
All fills are estimates based on configurable commission and slippage.
"""

import copy
import json
import math
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from config import settings
from agents import adaptive_policy


INPUT = settings.EXECUTOR_OUTPUT
STATE_FILE = settings.PAPER_STATE_FILE
OUTPUT_FILE = settings.PAPER_OUTPUT_FILE
POLICY_FILE = settings.ADAPTIVE_POLICY_FILE

INITIAL_CAPITAL = float(settings.PAPER_INITIAL_CAPITAL)
RISK_PER_TRADE_PCT = float(settings.MAX_RISK_PER_TRADE_PCT)
DAILY_LOSS_LIMIT_PCT = float(settings.MAX_DAILY_LOSS_PCT)
MAX_TOTAL_EXPOSURE_PCT = float(settings.MAX_TOTAL_EXPOSURE_PCT)
MAX_OPEN_POSITIONS = int(settings.MAX_OPEN_POSITIONS)

COMMISSION_RATE = float(settings.PAPER_COMMISSION_RATE)
SLIPPAGE_BPS = float(settings.PAPER_SLIPPAGE_BPS)
STOP_LOSS_PCT = float(settings.PAPER_STOP_LOSS_PCT)
TAKE_PROFIT_PCT = float(settings.PAPER_TAKE_PROFIT_PCT)
MAX_HOLD_HOURS = float(settings.PAPER_MAX_HOLD_HOURS)
MAX_PRICE_AGE_SECONDS = float(settings.PAPER_MAX_PRICE_AGE_SECONDS)
REENTRY_COOLDOWN_SECONDS = int(settings.PAPER_REENTRY_COOLDOWN_SECONDS)
MIN_POSITION_USD = float(settings.PAPER_MIN_POSITION_USD)
INVALID_QUOTE_WRITE_OFF_CYCLES = int(settings.PAPER_INVALID_QUOTE_WRITE_OFF_CYCLES)
LIQUIDITY_COLLAPSE_RATIO = float(settings.PAPER_LIQUIDITY_COLLAPSE_RATIO)
LIQUIDITY_IMPACT_BPS = float(settings.PAPER_LIQUIDITY_IMPACT_BPS)
PESSIMISTIC_EXTRA_SLIPPAGE_BPS = float(settings.PAPER_PESSIMISTIC_EXTRA_SLIPPAGE_BPS)
PESSIMISTIC_MAX_SLIPPAGE_BPS = float(settings.PAPER_PESSIMISTIC_MAX_SLIPPAGE_BPS)

SCHEMA_VERSION = 3


def _utc_now(value=None):
    if value is None:
        return datetime.now(timezone.utc)

    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValueError("now debe ser un datetime con zona horaria.")

    return value.astimezone(timezone.utc)


def _parse_timestamp(value):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(
                value.replace("Z", "+00:00")
            )
        except ValueError:
            return None
    else:
        return None

    if parsed.tzinfo is None:
        return None

    return parsed.astimezone(timezone.utc)


def _finite_number(value):
    if isinstance(value, bool):
        return None

    try:
        number = float(value)
    except (TypeError, ValueError):
        return None

    return number if math.isfinite(number) else None


def _validate_grok_portfolio_directive(directive):
    """Validate Grok's cycle-level capital directive against hard ceilings."""
    if not isinstance(directive, dict):
        return None

    posture = directive.get("capital_posture")
    risk_multiplier = _finite_number(
        directive.get("risk_budget_multiplier")
    )
    max_positions = directive.get("max_open_positions")
    exposure_pct = _finite_number(
        directive.get("max_total_exposure_pct")
    )
    daily_loss_pct = _finite_number(
        directive.get("max_daily_loss_pct")
    )

    if (
        posture not in {
            "CAPITAL_PRESERVATION", "DEFENSIVE", "BALANCED", "AGGRESSIVE"
        }
        or risk_multiplier is None
        or not 0 <= risk_multiplier <= 1
        or isinstance(max_positions, bool)
        or not isinstance(max_positions, int)
        or not 0 <= max_positions <= MAX_OPEN_POSITIONS
        or exposure_pct is None
        or not 0 <= exposure_pct <= MAX_TOTAL_EXPOSURE_PCT
        or daily_loss_pct is None
        or not 0 <= daily_loss_pct <= DAILY_LOSS_LIMIT_PCT
    ):
        return None

    return {
        "capital_posture": posture,
        "risk_budget_multiplier": risk_multiplier,
        "max_open_positions": max_positions,
        "max_total_exposure_pct": exposure_pct,
        "max_daily_loss_pct": daily_loss_pct,
    }


def _grok_portfolio_controls_from_candidate(candidate):
    """Read cycle-level Grok controls even when this token is WATCH/REJECT."""
    if (
        not isinstance(candidate, dict)
        or candidate.get("grok_status") != "COMPLETED"
    ):
        return None

    directive = candidate.get("grok_portfolio_directive")
    if not isinstance(directive, dict):
        directive = {
            "capital_posture": candidate.get("grok_capital_posture"),
            "risk_budget_multiplier": candidate.get(
                "grok_risk_budget_multiplier"
            ),
            "max_open_positions": candidate.get("grok_max_open_positions"),
            "max_total_exposure_pct": candidate.get(
                "grok_max_total_exposure_pct"
            ),
            "max_daily_loss_pct": candidate.get("grok_max_daily_loss_pct"),
        }

    return _validate_grok_portfolio_directive(directive)


def _grok_capital_controls(candidate):
    """Validate per-token execution authority and its associated Grok controls."""
    if (
        not isinstance(candidate, dict)
        or candidate.get("grok_status") != "COMPLETED"
        or candidate.get("grok_decision") != "APPROVE"
    ):
        return None

    return _grok_portfolio_controls_from_candidate(candidate)


def _validate_configuration():
    values = (
        INITIAL_CAPITAL,
        COMMISSION_RATE,
        SLIPPAGE_BPS,
        STOP_LOSS_PCT,
        TAKE_PROFIT_PCT,
        MAX_HOLD_HOURS,
        MAX_PRICE_AGE_SECONDS,
        MIN_POSITION_USD,
    )

    if not all(math.isfinite(value) for value in values):
        raise ValueError("Configuración PAPER contiene valores no finitos.")

    if INITIAL_CAPITAL <= 0:
        raise ValueError("INITIAL_CAPITAL debe ser positivo.")

    if not 0 <= COMMISSION_RATE < 1:
        raise ValueError("COMMISSION_RATE fuera de rango.")

    if not 0 <= SLIPPAGE_BPS < 10000:
        raise ValueError("SLIPPAGE_BPS fuera de rango.")

    if not 0 < STOP_LOSS_PCT < 100:
        raise ValueError("STOP_LOSS_PCT debe estar entre 0 y 100.")

    if TAKE_PROFIT_PCT <= 0:
        raise ValueError("TAKE_PROFIT_PCT debe ser positivo.")

    if MAX_HOLD_HOURS <= 0 or MAX_PRICE_AGE_SECONDS <= 0:
        raise ValueError("Los límites temporales PAPER deben ser positivos.")

    if REENTRY_COOLDOWN_SECONDS < 0 or MIN_POSITION_USD <= 0:
        raise ValueError("Cooldown o posición mínima PAPER inválidos.")

    # Los valores históricos v2 se validan para que la migración
    # pueda comprobar exactamente la configuración de origen.
    adaptive_policy.validate_policy(adaptive_policy.BASELINE_POLICY)


def _configuration_snapshot():
    """Parámetros contables y operativos congelados de la cuenta."""
    return {
        "initial_capital": INITIAL_CAPITAL,
        "commission_rate": COMMISSION_RATE,
        "slippage_bps": SLIPPAGE_BPS,
        "stop_loss_pct": STOP_LOSS_PCT,
        "take_profit_pct": TAKE_PROFIT_PCT,
        "max_hold_hours": MAX_HOLD_HOURS,
        "max_price_age_seconds": MAX_PRICE_AGE_SECONDS,
        "reentry_cooldown_seconds": REENTRY_COOLDOWN_SECONDS,
        "min_position_usd": MIN_POSITION_USD,
    }


def _legacy_v2_configuration_snapshot():
    """Configuración completa que utilizaban las cuentas de esquema v2."""
    return {
        "initial_capital": INITIAL_CAPITAL,
        "risk_per_trade_pct": RISK_PER_TRADE_PCT,
        "daily_loss_limit_pct": DAILY_LOSS_LIMIT_PCT,
        "max_total_exposure_pct": MAX_TOTAL_EXPOSURE_PCT,
        "max_open_positions": MAX_OPEN_POSITIONS,
        "commission_rate": COMMISSION_RATE,
        "slippage_bps": SLIPPAGE_BPS,
        "stop_loss_pct": STOP_LOSS_PCT,
        "take_profit_pct": TAKE_PROFIT_PCT,
        "max_hold_hours": MAX_HOLD_HOURS,
        "max_price_age_seconds": MAX_PRICE_AGE_SECONDS,
        "reentry_cooldown_seconds": REENTRY_COOLDOWN_SECONDS,
        "min_position_usd": MIN_POSITION_USD,
    }



MAX_EQUITY_HISTORY_RECORDS = 20000


def create_initial_state(now=None):
    """Create a fresh account. Existing persisted accounts are never reset."""
    now = _utc_now(now)

    return {
        "schema_version": SCHEMA_VERSION,
        "configuration": _configuration_snapshot(),
        "initial_capital": INITIAL_CAPITAL,
        "equity_history": [],
        "cash_balance": INITIAL_CAPITAL,
        "realized_pnl": 0.0,
        "positions": {},
        "trade_history": [],
        "last_closed_at": {},
        "utc_day": now.date().isoformat(),
        "day_start_equity": INITIAL_CAPITAL,
        "daily_loss_locked": False,
        "peak_equity": INITIAL_CAPITAL,
        "max_drawdown_pct": 0.0,
        "cycle_count": 0,
        "last_policy_version": 0,
        "last_updated_at": now.isoformat(),
    }


def validate_state(state):
    if not isinstance(state, dict):
        raise ValueError("Estado PAPER inválido.")

    schema = state.get("schema_version")
    if schema == 2:
        raise ValueError(
            "Estado PAPER v2: requiere migración explícita; "
            "no se migró automáticamente."
        )
    if isinstance(schema, bool) or schema != SCHEMA_VERSION:
        raise ValueError("Versión de estado PAPER no compatible.")

    if state.get("configuration") != _configuration_snapshot():
        raise ValueError(
            "La configuración PAPER cambió desde la creación "
            "de la cuenta; requiere migración explícita."
        )

    if not isinstance(state.get("equity_history"), list):
        raise ValueError("equity_history debe ser una lista.")

    for field in ("positions", "last_closed_at"):
        if not isinstance(state.get(field), dict):
            raise ValueError(f"Estado PAPER inválido: {field}.")

    if not isinstance(state.get("trade_history"), list):
        raise ValueError("trade_history debe ser una lista.")

    for field in (
        "initial_capital",
        "cash_balance",
        "realized_pnl",
        "day_start_equity",
        "peak_equity",
    ):
        if _finite_number(state.get(field)) is None:
            raise ValueError(f"Estado PAPER inválido: {field}.")

    last_version = state.get("last_policy_version")
    if (
        isinstance(last_version, bool)
        or not isinstance(last_version, int)
        or last_version < 0
    ):
        raise ValueError("last_policy_version inválido.")

    legacy_policy_keys = {
        "risk_per_trade_pct", "daily_loss_limit_pct",
        "max_total_exposure_pct", "max_open_positions",
    }
    legacy_snapshot_keys = legacy_policy_keys | {
        "stop_loss_pct", "take_profit_pct", "max_hold_hours",
    }
    expanded_snapshot_keys = set(adaptive_policy.BASELINE_POLICY) | {
        "stop_loss_pct", "take_profit_pct", "max_hold_hours",
    }
    expected_snapshot_keys = expanded_snapshot_keys | {
        "risk_multiplier",
        "effective_risk_per_trade_pct",
    }

    for mint, position in state["positions"].items():
        if not isinstance(mint, str) or not isinstance(position, dict):
            raise ValueError("Registro de posición PAPER inválido.")

        version = position.get("policy_version")
        if isinstance(version, bool) or not isinstance(version, int) or version < 0:
            raise ValueError("policy_version de posición inválido.")

        snapshot = position.get("policy_snapshot")
        if not isinstance(snapshot, dict):
            raise ValueError("Snapshot de política de posición inválido.")

        snapshot_keys = set(snapshot)
        pre_filter_snapshot_keys = legacy_snapshot_keys | {
            "risk_multiplier", "effective_risk_per_trade_pct",
        }
        if snapshot_keys in (
            legacy_snapshot_keys,
            expanded_snapshot_keys,
            pre_filter_snapshot_keys,
        ):
            # Compatibilidad con posiciones abiertas antes de los umbrales FILTER
            # y/o antes del multiplicador de riesgo.
            for key, value in adaptive_policy.BASELINE_POLICY.items():
                snapshot.setdefault(key, value)
            snapshot.setdefault("risk_multiplier", 1.0)
            snapshot.setdefault(
                "effective_risk_per_trade_pct",
                snapshot["risk_per_trade_pct"],
            )
            position.setdefault("risk_multiplier", 1.0)
            snapshot_keys = set(snapshot)

        if snapshot_keys != expected_snapshot_keys:
            raise ValueError("Snapshot de política de posición inválido.")

        multiplier = _finite_number(snapshot.get("risk_multiplier"))
        effective_risk = _finite_number(
            snapshot.get("effective_risk_per_trade_pct")
        )
        configured_risk = _finite_number(snapshot.get("risk_per_trade_pct"))
        if multiplier is None or not 0 < multiplier <= 1:
            raise ValueError("Multiplicador de riesgo del snapshot inválido.")
        if (
            effective_risk is None
            or configured_risk is None
            or effective_risk <= 0
            or effective_risk > configured_risk + 1e-9
            or abs(effective_risk - configured_risk * multiplier) > 1e-9
        ):
            raise ValueError("Riesgo efectivo del snapshot inválido.")

        adaptive_policy.validate_policy({
            key: snapshot[key] for key in adaptive_policy.BASELINE_POLICY
        })

        stop = _finite_number(snapshot.get("stop_loss_pct"))
        target = _finite_number(snapshot.get("take_profit_pct"))
        hold = _finite_number(snapshot.get("max_hold_hours"))

        if stop is None or not 0 < stop < 100:
            raise ValueError("Stop-loss del snapshot inválido.")
        if target is None or target <= 0:
            raise ValueError("Take-profit del snapshot inválido.")
        if hold is None or hold <= 0:
            raise ValueError("Duración máxima del snapshot inválida.")

        position.setdefault("invalid_quote_cycles", 0)
        invalid_cycles = position["invalid_quote_cycles"]
        if isinstance(invalid_cycles, bool) or not isinstance(invalid_cycles, int) or invalid_cycles < 0:
            raise ValueError("invalid_quote_cycles de posición inválido.")
        position.setdefault("last_liquidity_usd", None)

    return state



def load_state(path=None, now=None):
    path = Path(STATE_FILE if path is None else path)

    if not path.exists():
        return create_initial_state(now)

    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(
            f"No se puede cargar el estado PAPER: {type(exc).__name__}"
        ) from None

    return validate_state(state)


def _atomic_write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    fd, name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=str(path.parent),
    )

    temporary = Path(name)

    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())

        os.replace(temporary, path)

    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def save_state(state, path=None):
    validate_state(state)
    destination = STATE_FILE if path is None else path
    _atomic_write_json(destination, state)



def migrate_state_v2_to_v3(state):
    """Transforma un estado v2 en memoria; no escribe ningún archivo."""
    _validate_configuration()

    if not isinstance(state, dict) or state.get("schema_version") != 2:
        raise ValueError("La migración requiere un estado PAPER v2.")

    if state.get("configuration") != _legacy_v2_configuration_snapshot():
        raise ValueError(
            "La configuración v2 no coincide con la cuenta actual; "
            "migración abortada."
        )

    if state.get("positions") != {}:
        raise ValueError(
            "Migración v2→v3 bloqueada: existen posiciones abiertas."
        )

    migrated = copy.deepcopy(state)
    migrated["schema_version"] = 3
    migrated["configuration"] = _configuration_snapshot()
    migrated["last_policy_version"] = 0

    validate_state(migrated)
    return migrated


def migrate_state_file_v2_to_v3(path=None, backup_path=None):
    """Migra un archivo solo bajo invocación explícita y con respaldo exclusivo."""
    target = Path(STATE_FILE if path is None else path)

    backup = (
        Path(backup_path)
        if backup_path is not None
        else target.with_name(target.name + ".v2.bak")
    )

    # Comprobar primero el respaldo: una migración repetida debe
    # informar del respaldo existente, aunque el estado ya sea v3.
    if backup.exists():
        raise FileExistsError(
            f"Respaldo ya existente; no se sobrescribió: {backup}"
        )

    if backup.resolve() == target.resolve():
        raise ValueError("El respaldo no puede ser el mismo archivo de estado.")

    if not target.exists():
        raise FileNotFoundError(f"Estado PAPER no encontrado: {target}")

    try:
        original_bytes = target.read_bytes()
        original_state = json.loads(original_bytes.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(
            f"No se puede leer el estado para migrar: {type(exc).__name__}"
        ) from None

    migrated = migrate_state_v2_to_v3(original_state)

    try:
        fd = os.open(str(backup), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise FileExistsError(
            f"Respaldo ya existente; no se sobrescribió: {backup}"
        ) from None

    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(original_bytes)
            handle.flush()
            os.fsync(handle.fileno())
    except Exception:
        backup.unlink(missing_ok=True)
        raise

    _atomic_write_json(target, migrated)

    return {
        "state": migrated,
        "backup_path": str(backup),
    }


def _normalize_quote(quote, now):
    if not isinstance(quote, dict):
        return None

    price = _finite_number(quote.get("price_usd"))
    observed_at = _parse_timestamp(
        quote.get("price_observed_at")
    )

    # Only provider-issued quote timestamps are valid trading marks.
    if quote.get("price_timestamp_quality") != "PROVIDER":
        return None

    if price is None or price <= 0 or observed_at is None:
        return None

    age = (now - observed_at).total_seconds()

    # Rechazar datos demasiado antiguos y relojes futuros anómalos.
    if age < -5 or age > MAX_PRICE_AGE_SECONDS:
        return None

    liquidity = _finite_number(quote.get("liquidity_usd", quote.get("liquidity")))
    return {
        "price_usd": price,
        "price_observed_at": observed_at.isoformat(),
        "price_timestamp_quality": "PROVIDER",
        "liquidity_usd": liquidity,
    }


def _effective_slippage_bps(notional_usd, liquidity_usd, *, pessimistic=False):
    """Estimate impact from trade size as a fraction of pool liquidity."""
    notional = _finite_number(notional_usd)
    liquidity = _finite_number(liquidity_usd)
    if notional is None or notional < 0:
        raise ValueError("Notional PAPER inválido.")
    impact_bps = (
        LIQUIDITY_IMPACT_BPS
        if liquidity is None or liquidity <= 0
        else min(LIQUIDITY_IMPACT_BPS, LIQUIDITY_IMPACT_BPS * notional / liquidity)
    )
    total = SLIPPAGE_BPS + impact_bps
    if pessimistic:
        total = min(total + PESSIMISTIC_EXTRA_SLIPPAGE_BPS, PESSIMISTIC_MAX_SLIPPAGE_BPS)
    return max(0.0, min(total, 9999.0))


def _account_metrics(state):
    cash = float(state["cash_balance"])
    exposure = 0.0
    net_liquidation = 0.0
    pessimistic_liquidation = 0.0
    unrealized = 0.0
    pessimistic_unrealized = 0.0

    for position in state["positions"].values():
        quantity = float(position["quantity"])
        price = float(position["last_price"])
        cost_basis = float(position["cost_basis_usd"])
        notional = float(position.get("notional_usd", cost_basis))
        liquidity = position.get("last_liquidity_usd")
        if liquidity is None:
            liquidity = position.get("liquidity_at_entry")
        nominal = _effective_slippage_bps(notional, liquidity) / 10000.0
        pessimistic = _effective_slippage_bps(notional, liquidity, pessimistic=True) / 10000.0
        nominal_fill = price * (1.0 - nominal)
        pessimistic_fill = price * (1.0 - pessimistic)
        nominal_value = quantity * nominal_fill * (1.0 - COMMISSION_RATE)
        pessimistic_value = quantity * pessimistic_fill * (1.0 - COMMISSION_RATE)

        exposure += quantity * price
        net_liquidation += nominal_value
        pessimistic_liquidation += pessimistic_value
        unrealized += nominal_value - cost_basis
        pessimistic_unrealized += pessimistic_value - cost_basis

    equity = cash + net_liquidation

    return {
        "cash_balance": cash,
        "equity": equity,
        "pessimistic_equity": cash + pessimistic_liquidation,
        "market_exposure_usd": exposure,
        "unrealized_pnl": unrealized,
        "pessimistic_unrealized_pnl": pessimistic_unrealized,
        "realized_pnl": float(state["realized_pnl"]),
        "pessimistic_realized_pnl": sum(
            float(item.get("pessimistic_realized_pnl_usd", item.get("realized_pnl_usd", 0.0)))
            for item in state.get("trade_history", [])
            if isinstance(item, dict)
            and _finite_number(
                item.get("pessimistic_realized_pnl_usd", item.get("realized_pnl_usd", 0.0))
            ) is not None
        ),
        "pessimistic_total_pnl": (
            sum(
                float(item.get("pessimistic_realized_pnl_usd", item.get("realized_pnl_usd", 0.0)))
                for item in state.get("trade_history", [])
                if isinstance(item, dict)
                and _finite_number(
                    item.get("pessimistic_realized_pnl_usd", item.get("realized_pnl_usd", 0.0))
                ) is not None
            )
            + pessimistic_unrealized
        ),
    }


def _daily_drawdown(state, equity):
    starting = float(state["day_start_equity"])

    if starting <= 0:
        return 0.0

    return max(0.0, (starting - equity) / starting * 100.0)


def _refresh_drawdown_state(state, daily_loss_limit_pct=None):
    if daily_loss_limit_pct is None:
        daily_loss_limit_pct = DAILY_LOSS_LIMIT_PCT

    metrics = _account_metrics(state)
    equity = metrics["equity"]

    if state["utc_day"] != datetime.now(timezone.utc).date().isoformat():
        # La fecha se ajusta en process_cycle usando el reloj inyectado.
        pass

    peak = max(float(state["peak_equity"]), equity)
    state["peak_equity"] = peak

    drawdown = (
        max(0.0, (peak - equity) / peak * 100.0)
        if peak > 0
        else 0.0
    )

    state["max_drawdown_pct"] = max(
        float(state["max_drawdown_pct"]),
        drawdown,
    )

    daily_drawdown = _daily_drawdown(state, equity)

    if daily_drawdown >= daily_loss_limit_pct:
        state["daily_loss_locked"] = True

    return {
        **metrics,
        "daily_drawdown_pct": daily_drawdown,
        "max_drawdown_pct": state["max_drawdown_pct"],
        "daily_loss_locked": state["daily_loss_locked"],
    }



def _close_position(state, mint, price, reason, now, quote=None):
    position = state["positions"].pop(mint)
    quantity = float(position["quantity"])
    cost_basis = float(position["cost_basis_usd"])
    notional = float(position.get("notional_usd", cost_basis))
    liquidity = quote.get("liquidity_usd") if isinstance(quote, dict) else None
    if liquidity is None:
        liquidity = position.get("last_liquidity_usd")
    if liquidity is None:
        liquidity = position.get("liquidity_at_entry")

    nominal_slippage_bps = _effective_slippage_bps(notional, liquidity)
    pessimistic_slippage_bps = _effective_slippage_bps(
        notional, liquidity, pessimistic=True
    )
    exit_fill = price * (1.0 - nominal_slippage_bps / 10000.0)
    pessimistic_exit_fill = price * (1.0 - pessimistic_slippage_bps / 10000.0)
    gross_proceeds = quantity * exit_fill
    exit_fee = gross_proceeds * COMMISSION_RATE
    net_proceeds = gross_proceeds - exit_fee
    pessimistic_proceeds = quantity * pessimistic_exit_fill * (1.0 - COMMISSION_RATE)
    realized = net_proceeds - cost_basis
    pessimistic_realized = pessimistic_proceeds - cost_basis

    state["cash_balance"] += net_proceeds
    state["realized_pnl"] += realized

    closed_at = now.isoformat()
    state["last_closed_at"][mint] = closed_at

    trade = {
        "trade_id": position["trade_id"],
        "mint": mint,
        "symbol": position.get("symbol"),
        "strategy": position.get("strategy"),
        "opened_at": position["opened_at"],
        "closed_at": closed_at,
        "entry_reference_price": position["reference_entry_price"],
        "entry_fill_price": position["entry_fill_price"],
        "exit_reference_price": price,
        "exit_fill_price": exit_fill,
        "quantity": quantity,
        "notional_usd": position["notional_usd"],
        "entry_fee_usd": position["entry_fee_usd"],
        "exit_fee_usd": exit_fee,
        "total_fees_usd": (
            position["entry_fee_usd"] + exit_fee
        ),
        "gross_pnl_usd": (
            gross_proceeds - position["notional_usd"]
        ),
        "realized_pnl_usd": realized,
        "pessimistic_realized_pnl_usd": pessimistic_realized,
        "pessimistic_exit_fill_price": pessimistic_exit_fill,
        "nominal_slippage_bps": nominal_slippage_bps,
        "pessimistic_slippage_bps": pessimistic_slippage_bps,
        "return_pct": (
            realized / cost_basis * 100.0
            if cost_basis > 0
            else 0.0
        ),
        "exit_reason": reason,
        "policy_version": position["policy_version"],
        "risk_budget_usd": position.get("risk_budget_usd"),
        "estimated_stop_loss_usd": position.get("estimated_stop_loss_usd"),
        "grok_cycle_id": position.get("grok_cycle_id"),
        "grok_assessed_at": position.get("grok_assessed_at"),
        "grok_decision": position.get("grok_decision"),
        "grok_score": position.get("grok_score"),
        "grok_security_assessment": position.get("grok_security_assessment"),
        "opportunity_score": position.get("opportunity_score"),
        "filter_status": position.get("filter_status"),
        "risk_status": position.get("risk_status"),
        "risk_multiplier": position.get("risk_multiplier", 1.0),
        "effective_risk_per_trade_pct": position["policy_snapshot"].get(
            "effective_risk_per_trade_pct",
            position["policy_snapshot"].get("risk_per_trade_pct"),
        ),
        "policy_snapshot": copy.deepcopy(position["policy_snapshot"]),
        "live_execution": False,
        "order_submitted": False,
    }

    state["trade_history"].append(trade)
    return trade


def process_cycle(
    candidates,
    state=None,
    quotes=None,
    now=None,
    policy_path=None,
    *,
    require_grok=True,
    portfolio_directive=None,
    grok_context=None,
    cycle_id=None,
):
    """Mark positions, close exit conditions, and open approved paper entries.

    Returns (updated_state, cycle_summary).
    This pure processing function performs no network calls.
    """
    _validate_configuration()

    now = _utc_now(now)

    if not isinstance(candidates, list):
        raise ValueError("execution candidates debe ser una lista.")

    policy_document = adaptive_policy.load_policy(
        POLICY_FILE if policy_path is None else policy_path
    )
    active_policy = copy.deepcopy(policy_document["active_policy"])
    policy_version = policy_document["active_version"]

    # Baseline technical ceilings are immutable; Grok may only tighten them.
    active_policy["risk_per_trade_pct"] = min(
        float(active_policy["risk_per_trade_pct"]),
        RISK_PER_TRADE_PCT,
    )
    active_policy["daily_loss_limit_pct"] = min(
        float(active_policy["daily_loss_limit_pct"]),
        DAILY_LOSS_LIMIT_PCT,
    )
    active_policy["max_total_exposure_pct"] = min(
        float(active_policy["max_total_exposure_pct"]),
        MAX_TOTAL_EXPOSURE_PCT,
    )
    active_policy["max_open_positions"] = min(
        int(active_policy["max_open_positions"]),
        MAX_OPEN_POSITIONS,
    )

    valid_grok_directives = []
    if require_grok:
        if portfolio_directive is not None:
            validated_directive = _validate_grok_portfolio_directive(
                portfolio_directive
            )
            if validated_directive is None:
                raise ValueError(
                    "GROK DIRECTOR devolvió una directiva global de capital inválida."
                )
            valid_grok_directives.append(validated_directive)
        else:
            # Compatibility for isolated engine tests/replays. Operational
            # PAPER always receives the current-cycle directive explicitly.
            valid_grok_directives = [
                controls
                for candidate in candidates
                if (
                    controls := _grok_portfolio_controls_from_candidate(candidate)
                ) is not None
            ]

    if valid_grok_directives:
        posture_priority = {
            "CAPITAL_PRESERVATION": 0,
            "DEFENSIVE": 1,
            "BALANCED": 2,
            "AGGRESSIVE": 3,
        }
        effective_grok_directive = {
            "capital_posture": min(
                valid_grok_directives,
                key=lambda item: posture_priority[item["capital_posture"]],
            )["capital_posture"],
            "risk_budget_multiplier": min(
                item["risk_budget_multiplier"] for item in valid_grok_directives
            ),
            "max_open_positions": min(
                item["max_open_positions"] for item in valid_grok_directives
            ),
            "max_total_exposure_pct": min(
                item["max_total_exposure_pct"] for item in valid_grok_directives
            ),
            "max_daily_loss_pct": min(
                item["max_daily_loss_pct"] for item in valid_grok_directives
            ),
        }
        active_policy["daily_loss_limit_pct"] = min(
            active_policy["daily_loss_limit_pct"],
            effective_grok_directive["max_daily_loss_pct"],
        )
        active_policy["max_total_exposure_pct"] = min(
            active_policy["max_total_exposure_pct"],
            effective_grok_directive["max_total_exposure_pct"],
        )
        active_policy["max_open_positions"] = min(
            active_policy["max_open_positions"],
            effective_grok_directive["max_open_positions"],
        )
    else:
        effective_grok_directive = None

    if state is None:
        state = create_initial_state(now)
    else:
        validate_state(state)
        state = copy.deepcopy(state)

    state["last_policy_version"] = policy_version

    raw_quotes = dict(quotes or {})

    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue

        mint = candidate.get("mint")
        market_data = candidate.get("market_data")

        if (
            isinstance(mint, str)
            and mint.strip()
            and isinstance(market_data, dict)
            and mint not in raw_quotes
        ):
            raw_quotes[mint] = market_data

    fresh_quotes = {}

    for mint, quote in raw_quotes.items():
        normalized = _normalize_quote(quote, now)
        if normalized is not None:
            fresh_quotes[mint] = normalized

    exits = []

    # Las salidas abiertas se administran de forma determinista y sin Grok.
    for mint, position in list(state["positions"].items()):
        quote = fresh_quotes.get(mint)
        opened_at = _parse_timestamp(position["opened_at"])
        max_hold_reached = (
            opened_at is not None
            and (now - opened_at).total_seconds()
            >= float(position["policy_snapshot"]["max_hold_hours"]) * 3600
        )

        if quote is None:
            position["invalid_quote_cycles"] = int(position.get("invalid_quote_cycles", 0)) + 1
            if position["invalid_quote_cycles"] >= INVALID_QUOTE_WRITE_OFF_CYCLES:
                exits.append(_close_position(
                    state, mint, 0.0, "RUG_WRITE_OFF_NO_VALID_QUOTE", now,
                ))
            elif max_hold_reached:
                exits.append(_close_position(
                    state, mint, float(position["last_price"]),
                    "MAX_HOLD_TIME_STALE_QUOTE", now,
                ))
            continue

        position["invalid_quote_cycles"] = 0
        position["last_price"] = quote["price_usd"]
        position["price_observed_at"] = quote["price_observed_at"]
        if quote.get("liquidity_usd") is not None:
            position["last_liquidity_usd"] = quote["liquidity_usd"]

        entry_liquidity = _finite_number(position.get("liquidity_at_entry"))
        current_liquidity = _finite_number(quote.get("liquidity_usd"))
        if (
            entry_liquidity is not None and entry_liquidity > 0
            and current_liquidity is not None
            and current_liquidity <= entry_liquidity * LIQUIDITY_COLLAPSE_RATIO
        ):
            exits.append(_close_position(
                state, mint, 0.0, "RUG_WRITE_OFF_LIQUIDITY_COLLAPSE",
                now, quote=quote,
            ))
            continue

        price = quote["price_usd"]
        reason = None
        if price <= float(position["stop_loss_price"]):
            reason = "STOP_LOSS"
        elif price >= float(position["take_profit_price"]):
            reason = "TAKE_PROFIT"
        elif max_hold_reached:
            reason = "MAX_HOLD_TIME"

        if reason is not None:
            exits.append(_close_position(
                state, mint, price, reason, now, quote=quote
            ))

    # Reinicio del límite diario al cambiar el día UTC.
    current_day = now.date().isoformat()

    if state["utc_day"] != current_day:
        current_equity = _account_metrics(state)["equity"]
        state["utc_day"] = current_day
        state["day_start_equity"] = current_equity
        state["daily_loss_locked"] = False

    _refresh_drawdown_state(state, active_policy["daily_loss_limit_pct"])

    # No abrir posiciones nuevas si alguna posición existente
    # carece de una cotización suficientemente reciente.
    stale_open_positions = set()

    for open_mint, position in state["positions"].items():
        observed = _parse_timestamp(
            position.get("price_observed_at")
        )
        age = (
            (now - observed).total_seconds()
            if observed is not None
            else None
        )

        if (
            age is None
            or age < -5
            or age > MAX_PRICE_AGE_SECONDS
        ):
            stale_open_positions.add(open_mint)

    entries = []
    decisions = []
    seen_mints = set()

    fee = COMMISSION_RATE
    stop_rate = STOP_LOSS_PCT / 100.0

    for candidate in candidates:
        if not isinstance(candidate, dict):
            decisions.append({
                "status": "BLOCKED",
                "reason": "INVALID_CANDIDATE",
            })
            continue

        mint = candidate.get("mint")

        def block(reason):
            decisions.append({
                "mint": mint,
                "status": "BLOCKED",
                "reason": reason,
            })

        if not isinstance(mint, str) or not mint or mint != mint.strip():
            block("INVALID_MINT")
            continue

        if mint in seen_mints:
            block("DUPLICATE_CANDIDATE")
            continue

        seen_mints.add(mint)

        if (
            candidate.get("execution_status") != "SIMULATION_APPROVED"
            or candidate.get("simulation_approved") is not True
            or candidate.get("live_execution") is not False
            or candidate.get("order_submitted") is not False
        ):
            block("EXECUTOR_APPROVAL_REQUIRED")
            continue

        if require_grok:
            grok_capital_controls = _grok_capital_controls(candidate)
            if grok_capital_controls is None:
                block("GROK_CAPITAL_DIRECTIVE_REQUIRED")
                continue
            if (
                grok_capital_controls["max_open_positions"] == 0
                or grok_capital_controls["max_total_exposure_pct"] == 0
                or grok_capital_controls["max_daily_loss_pct"] == 0
                or grok_capital_controls["risk_budget_multiplier"] == 0
            ):
                block("GROK_CAPITAL_PRESERVATION_LOCK")
                continue

        raw_risk_multiplier = candidate.get("risk_multiplier", 1.0)
        if isinstance(raw_risk_multiplier, bool):
            block("INVALID_RISK_MULTIPLIER")
            continue
        try:
            risk_multiplier = float(raw_risk_multiplier)
        except (TypeError, ValueError):
            block("INVALID_RISK_MULTIPLIER")
            continue

        if (
            not math.isfinite(risk_multiplier)
            or risk_multiplier <= 0
            or risk_multiplier > 1.0
        ):
            block("INVALID_RISK_MULTIPLIER")
            continue

        if (
            candidate.get("security_conditional") is True
            and risk_multiplier > 0.5
        ):
            block("CONDITIONAL_RISK_MULTIPLIER_REQUIRED")
            continue

        quote = fresh_quotes.get(mint)

        if quote is None:
            block("PRICE_MISSING_INVALID_OR_STALE")
            continue

        if mint in state["positions"]:
            block("POSITION_ALREADY_OPEN")
            continue

        if stale_open_positions:
            block("OPEN_POSITION_PRICE_STALE")
            continue

        last_closed = _parse_timestamp(
            state["last_closed_at"].get(mint)
        )

        if (
            last_closed is not None
            and (now - last_closed).total_seconds()
            < REENTRY_COOLDOWN_SECONDS
        ):
            block("REENTRY_COOLDOWN")
            continue

        if state["daily_loss_locked"]:
            block("DAILY_LOSS_LIMIT")
            continue

        if len(state["positions"]) >= active_policy["max_open_positions"]:
            block("MAX_OPEN_POSITIONS")
            continue

        account = _account_metrics(state)
        equity = account["equity"]

        if equity <= 0 or account["cash_balance"] <= 0:
            block("INSUFFICIENT_EQUITY_OR_CASH")
            continue

        max_exposure = equity * active_policy["max_total_exposure_pct"] / 100.0
        available_exposure = max(
            0.0,
            max_exposure - account["market_exposure_usd"],
        )

        effective_risk_per_trade_pct = (
            active_policy["risk_per_trade_pct"] * risk_multiplier
        )
        risk_budget = equity * effective_risk_per_trade_pct / 100.0

        liquidity = quote.get("liquidity_usd")
        maximum_possible_notional = min(
            account["cash_balance"] / (1.0 + fee),
            available_exposure,
        )
        conservative_slippage_bps = _effective_slippage_bps(
            maximum_possible_notional, liquidity
        )
        stop_loss_fraction = (
            (1.0 + fee)
            - (1.0 - stop_rate)
            * (1.0 - conservative_slippage_bps / 10000.0)
            * (1.0 - fee)
        )
        if stop_loss_fraction <= 0:
            block("INVALID_LIQUIDITY_IMPACT_RISK")
            continue

        notional_by_risk = risk_budget / stop_loss_fraction
        notional_by_cash = account["cash_balance"] / (1.0 + fee)
        notional = min(
            notional_by_risk,
            notional_by_cash,
            available_exposure,
        )

        if notional < MIN_POSITION_USD:
            block("POSITION_BELOW_MINIMUM_OR_LIMIT")
            continue

        price = quote["price_usd"]
        liquidity = quote.get("liquidity_usd")
        if liquidity is None or liquidity <= 0:
            block("LIQUIDITY_MISSING_OR_INVALID")
            continue
        entry_slippage_bps = _effective_slippage_bps(notional, liquidity)
        exit_slippage_bps = _effective_slippage_bps(notional, liquidity)
        stop_loss_fraction = (
            (1.0 + fee)
            - (1.0 - stop_rate)
            * (1.0 - exit_slippage_bps / 10000.0)
            * (1.0 - fee)
        )
        if stop_loss_fraction <= 0:
            block("INVALID_LIQUIDITY_IMPACT_RISK")
            continue
        entry_fill = price * (1.0 + entry_slippage_bps / 10000.0)
        quantity = notional / entry_fill

        entry_fee = notional * fee
        cost_basis = notional + entry_fee

        if cost_basis > account["cash_balance"] + 1e-9:
            block("INSUFFICIENT_CASH")
            continue

        market_data = candidate.get("market_data")
        market_data = market_data if isinstance(market_data, dict) else {}

        policy_snapshot = {
            **copy.deepcopy(active_policy),
            "risk_multiplier": risk_multiplier,
            "effective_risk_per_trade_pct": effective_risk_per_trade_pct,
            "stop_loss_pct": STOP_LOSS_PCT,
            "take_profit_pct": TAKE_PROFIT_PCT,
            "max_hold_hours": MAX_HOLD_HOURS,
        }

        position = {
            "trade_id": str(uuid4()),
            "policy_version": policy_version,
            "policy_snapshot": policy_snapshot,
            "grok_cycle_id": (
                grok_context.get("cycle_id")
                if isinstance(grok_context, dict)
                else cycle_id
            ),
            "grok_assessed_at": (
                grok_context.get("assessed_at")
                if isinstance(grok_context, dict)
                else None
            ),
            "grok_decision": candidate.get("grok_decision"),
            "grok_score": _finite_number(candidate.get("grok_score")),
            "grok_security_assessment": candidate.get(
                "grok_security_assessment"
            ),
            "opportunity_score": _finite_number(
                candidate.get("opportunity_score")
            ),
            "filter_status": candidate.get("filter_status"),
            "risk_status": candidate.get("risk_status"),
            "mint": mint,
            "symbol": candidate.get("symbol"),
            "strategy": candidate.get("strategy"),
            "opened_at": now.isoformat(),
            "price_observed_at": quote["price_observed_at"],
            "reference_entry_price": price,
            "entry_fill_price": entry_fill,
            "last_price": price,
            "last_liquidity_usd": liquidity,
            "invalid_quote_cycles": 0,
            "entry_slippage_bps": entry_slippage_bps,
            "quantity": quantity,
            "notional_usd": notional,
            "entry_fee_usd": entry_fee,
            "cost_basis_usd": cost_basis,
            "risk_budget_usd": risk_budget,
            "risk_multiplier": risk_multiplier,
            "effective_risk_per_trade_pct": effective_risk_per_trade_pct,
            "estimated_stop_loss_usd": (
                notional * stop_loss_fraction
            ),
            "stop_loss_price": (
                entry_fill * (1.0 - stop_rate)
            ),
            "take_profit_price": (
                entry_fill * (1.0 + TAKE_PROFIT_PCT / 100.0)
            ),
            "market_cap_at_entry": market_data.get("market_cap"),
            "liquidity_at_entry": (
                liquidity
                if liquidity is not None
                else market_data.get("liquidity")
            ),
            "live_execution": False,
        }

        state["cash_balance"] -= cost_basis
        state["positions"][mint] = position

        entries.append({
            "mint": mint,
            "trade_id": position["trade_id"],
            "policy_version": policy_version,
            "notional_usd": notional,
            "quantity": quantity,
            "entry_reference_price": price,
            "entry_fill_price": entry_fill,
            "entry_fee_usd": entry_fee,
            "risk_budget_usd": risk_budget,
            "risk_multiplier": risk_multiplier,
            "effective_risk_per_trade_pct": effective_risk_per_trade_pct,
            "estimated_stop_loss_usd": (
                position["estimated_stop_loss_usd"]
            ),
        })

        decisions.append({
            "mint": mint,
            "status": "OPENED",
            "reason": None,
        })

        _refresh_drawdown_state(state, active_policy["daily_loss_limit_pct"])

    state["cycle_count"] += 1
    state["last_updated_at"] = now.isoformat()

    account = _account_metrics(state)
    daily_drawdown = _daily_drawdown(
        state,
        account["equity"],
    )

    if daily_drawdown >= active_policy["daily_loss_limit_pct"]:
        state["daily_loss_locked"] = True

    peak = max(float(state["peak_equity"]), account["equity"])
    state["peak_equity"] = peak

    current_drawdown = (
        max(0.0, (peak - account["equity"]) / peak * 100.0)
        if peak > 0
        else 0.0
    )

    state["max_drawdown_pct"] = max(
        float(state["max_drawdown_pct"]),
        current_drawdown,
    )

    stale_positions = []

    for mint, position in state["positions"].items():
        observed = _parse_timestamp(position["price_observed_at"])
        age = (
            (now - observed).total_seconds()
            if observed is not None
            else None
        )

        if age is None or age > MAX_PRICE_AGE_SECONDS:
            stale_positions.append(mint)

    # Historial persistente de equity: una fotografía por ciclo.
    state["equity_history"].append({
        "timestamp": now.isoformat(),
        "cash_balance": account["cash_balance"],
        "equity": account["equity"],
        "realized_pnl": account["realized_pnl"],
        "unrealized_pnl": account["unrealized_pnl"],
        "market_exposure_usd": account["market_exposure_usd"],
        "open_positions": len(state["positions"]),
        "daily_drawdown_pct": daily_drawdown,
        "max_drawdown_pct": state["max_drawdown_pct"],
    })

    if len(state["equity_history"]) > MAX_EQUITY_HISTORY_RECORDS:
        state["equity_history"] = state["equity_history"][
            -MAX_EQUITY_HISTORY_RECORDS:
        ]

    summary = {
        "status": "ACTIVE",
        "timestamp": now.isoformat(),
        "policy_version": policy_version,
        "active_policy": copy.deepcopy(active_policy),
        "grok_portfolio_directive": copy.deepcopy(effective_grok_directive),
        "grok_portfolio_controls_applied": effective_grok_directive is not None,
        "cycle_count": state["cycle_count"],
        **account,
        "daily_drawdown_pct": daily_drawdown,
        "daily_loss_locked": state["daily_loss_locked"],
        "max_drawdown_pct": state["max_drawdown_pct"],
        "open_positions": len(state["positions"]),
        "entries_opened": entries,
        "exits_closed": exits,
        "decisions": decisions,
        "stale_positions": stale_positions,
        "live_execution": False,
        "orders_submitted": 0,
    }

    return state, summary


def _collect_quotes(candidates, state, now):
    """Use current pipeline quotes; refresh missing/stale held-token prices."""
    raw_quotes = {}
    mints_to_refresh = set()

    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue

        mint = candidate.get("mint")
        market_data = candidate.get("market_data")

        if not isinstance(mint, str) or not isinstance(market_data, dict):
            continue

        normalized = _normalize_quote(market_data, now)

        if normalized is not None:
            raw_quotes[mint] = normalized
        else:
            mints_to_refresh.add(mint)

    for mint in state["positions"]:
        # A persisted mark is never treated as a fresh market quote.
        # Reuse a current-cycle candidate quote if one exists; otherwise
        # request an independent refresh for every open position.
        if mint not in raw_quotes:
            mints_to_refresh.add(mint)

    if not mints_to_refresh:
        return raw_quotes

    try:
        from agents import scout

        pairs = scout.fetch_pairs(sorted(mints_to_refresh))

        for mint in mints_to_refresh:
            pair = scout.select_best_pair(mint, pairs)

            if pair is None:
                continue

            metrics = scout.extract_metrics(pair)

            normalized = _normalize_quote({
                "price_usd": metrics.get("price_usd"),
                "price_observed_at": metrics.get("price_observed_at"),
                "price_timestamp_quality": metrics.get("price_timestamp_quality"),
                "liquidity_usd": metrics.get("liquidity"),
            }, now)

            if normalized is not None:
                raw_quotes[mint] = normalized

    except Exception as exc:
        # Nunca se inventa un precio si falla el proveedor.
        print(
            "[PAPER] No se pudieron actualizar algunas cotizaciones:",
            type(exc).__name__,
        )

    return raw_quotes


def main(*, cycle_id=None, grok_result=None, manage_exits_only=False):
    """Run PAPER entries with Grok; manage existing positions without Grok."""
    if not settings.PAPER_TRADING_ENABLED:
        print("PAPER_TRADER: DISABLED")
        print("Live execution: DISABLED")
        return {
            "status": "DISABLED",
            "live_execution": False,
            "orders_submitted": 0,
        }

    _validate_configuration()

    if manage_exits_only:
        now = datetime.now(timezone.utc)
        state = load_state(now=now)
        quotes = _collect_quotes([], state, now)
        updated_state, summary = process_cycle(
            [],
            state=state,
            quotes=quotes,
            now=now,
            require_grok=False,
        )
        summary.update({
            "entry_mode": "EXITS_ONLY",
            "new_entries_allowed": False,
            "grok_status": "UNAVAILABLE",
            "grok_cycle_id": cycle_id,
        })
        save_state(updated_state)
        _atomic_write_json(OUTPUT_FILE, summary)
        print(
            "[PAPER] Exits-only cycle completed: "
            f"{len(summary['exits_closed'])} exits, "
            f"{summary['open_positions']} positions remain."
        )
        print("Live execution: DISABLED")
        print("Orders submitted: 0")
        return summary

    input_path = Path(INPUT)

    if not input_path.exists():
        raise FileNotFoundError(
            f"Required EXECUTOR output not found: {input_path}"
        )

    try:
        candidates = json.loads(
            input_path.read_text(encoding="utf-8")
        )
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(
            f"EXECUTOR output cannot be read: {type(exc).__name__}"
        ) from None

    if not isinstance(candidates, list):
        raise ValueError("EXECUTOR output must be a JSON list.")

    if not all(isinstance(item, dict) for item in candidates):
        raise ValueError("Every EXECUTOR result must be an object.")

    if (
        not isinstance(cycle_id, str)
        or not cycle_id.strip()
        or not isinstance(grok_result, dict)
        or grok_result.get("status") != "COMPLETED"
        or grok_result.get("cycle_id") != cycle_id
    ):
        raise RuntimeError(
            "PAPER requiere la respuesta COMPLETED de GROK DIRECTOR "
            "correspondiente al mismo ciclo."
        )

    portfolio_controls = _validate_grok_portfolio_directive(
        grok_result.get("portfolio_directive")
    )
    if portfolio_controls is None:
        raise RuntimeError(
            "PAPER requiere una directiva global de capital válida de GROK DIRECTOR."
        )

    now = datetime.now(timezone.utc)
    state = load_state(now=now)
    quotes = _collect_quotes(candidates, state, now)

    updated_state, summary = process_cycle(
        candidates,
        state=state,
        quotes=quotes,
        now=now,
        portfolio_directive=portfolio_controls,
        grok_context=grok_result,
        cycle_id=cycle_id,
    )
    summary["grok_cycle_id"] = cycle_id
    summary["grok_assessed_at"] = grok_result.get("assessed_at")
    summary["grok_model"] = grok_result.get("model")

    # State is the source of truth and is persisted atomically first.
    save_state(updated_state)
    _atomic_write_json(OUTPUT_FILE, summary)

    print("PAPER_TRADER completed")
    print(f"Cash balance: ${summary['cash_balance']:.4f}")
    print(f"Equity: ${summary['equity']:.4f}")
    print(f"Open positions: {summary['open_positions']}")
    print(f"Realized PnL: ${summary['realized_pnl']:.4f}")
    print(f"Unrealized PnL: ${summary['unrealized_pnl']:.4f}")
    print(f"Daily loss lock: {summary['daily_loss_locked']}")
    print("Live execution: DISABLED")
    print("Orders submitted: 0")

    return summary
