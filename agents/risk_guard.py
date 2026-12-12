"""Independent hard limits for adaptive PAPER policies.

Risk limits are one-sided ceilings. FILTER thresholds use explicit ranges so
Grok can tune sensitivity without disabling deterministic security checks.
"""

import math

from config import settings


RISK_CEILINGS = {
    "risk_per_trade_pct": settings.MAX_RISK_PER_TRADE_PCT,
    "daily_loss_limit_pct": settings.MAX_DAILY_LOSS_PCT,
    "max_total_exposure_pct": settings.MAX_TOTAL_EXPOSURE_PCT,
    "max_open_positions": settings.MAX_OPEN_POSITIONS,
}

FILTER_RANGES = {
    "max_top_holder_pct": (5.0, 25.0),
    "max_top10_holders_pct": (30.0, 60.0),
    "critical_top10_pct": (60.0, 80.0),
    "min_lp_locked_pct": (25.0, 80.0),
    "min_meaningful_pool_usd": (500.0, 5000.0),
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
                raise ValueError(f"{key}: debe ser mayor que 0 y no superar {maximum}.")
        else:
            minimum, maximum = FILTER_RANGES[key]
            if not minimum <= value <= maximum:
                raise ValueError(
                    f"{key}: debe estar entre {minimum} y {maximum}."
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
