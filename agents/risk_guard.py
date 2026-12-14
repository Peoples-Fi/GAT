"""Independent hard limits for adaptive PAPER policies.

FILTER thresholds may only become stricter than the configured GAT baseline.
Risk ceilings are one-sided and can never be increased by an adaptive policy.
"""

import math

from config import settings


RISK_CEILINGS = {
    "risk_per_trade_pct": settings.MAX_RISK_PER_TRADE_PCT,
    "daily_loss_limit_pct": settings.MAX_DAILY_LOSS_PCT,
    "max_total_exposure_pct": settings.MAX_TOTAL_EXPOSURE_PCT,
    "max_open_positions": settings.MAX_OPEN_POSITIONS,
}

# FILTER bounds deliberately prevent weakening the local baseline:
# - concentration caps may only decrease;
# - critical concentration threshold may only decrease;
# - minimum LP lock and pool liquidity may only increase.
FILTER_RANGES = {
    "max_top_holder_pct": (5.0, settings.MAX_TOP_HOLDER_PCT),
    "max_top10_holders_pct": (30.0, settings.MAX_TOP10_HOLDERS_PCT),
    "critical_top10_pct": (60.0, settings.CRITICAL_TOP10_PCT),
    "min_lp_locked_pct": (settings.MIN_LP_LOCKED_PCT, 90.0),
    "min_meaningful_pool_usd": (settings.MIN_MEANINGFUL_POOL_USD, 5000.0),
}

HARD_LIMITS = {
    **RISK_CEILINGS,
    **{key: bounds[1] for key, bounds in FILTER_RANGES.items()},
}
POLICY_KEYS = tuple(HARD_LIMITS)


def validate_policy(policy):
    if not isinstance(policy, dict):
        raise ValueError("La política debe ser un objeto.")

    if set(policy) != set(POLICY_KEYS):
        raise ValueError("La política contiene claves ausentes o no permitidas.")

    for key, value in policy.items():
        if isinstance(value, bool):
            raise ValueError(f"{key}: valor booleano no permitido.")
        if not isinstance(value, (int, float)):
            raise ValueError(f"{key}: debe ser numérico.")
        if not math.isfinite(value):
            raise ValueError(f"{key}: valor no finito.")

        if key in RISK_CEILINGS:
            maximum = RISK_CEILINGS[key]
            if not 0 < value <= maximum:
                raise ValueError(
                    f"{key}: debe ser mayor que 0 y no superar {maximum}."
                )
        else:
            minimum, maximum = FILTER_RANGES[key]
            if not minimum <= value <= maximum:
                raise ValueError(
                    f"{key}: debe estar entre {minimum} y {maximum}; "
                    "FILTER no puede relajar el baseline local."
                )

        if key == "max_open_positions" and not isinstance(value, int):
            raise ValueError("max_open_positions debe ser entero.")

    if policy["critical_top10_pct"] <= policy["max_top10_holders_pct"]:
        raise ValueError(
            "critical_top10_pct debe superar max_top10_holders_pct."
        )

    return dict(policy)


def enforce_policy(policy):
    """Fail-closed validation; returns a detached validated policy."""
    return validate_policy(policy)
