"""Independent hard limits for adaptive PAPER policies."""

import math

HARD_LIMITS = {
    "risk_per_trade_pct": 2.0,
    "daily_loss_limit_pct": 5.0,
    "max_total_exposure_pct": 35.0,
    "max_open_positions": 5,
}

POLICY_KEYS = tuple(HARD_LIMITS)


def validate_policy(policy):
    if not isinstance(policy, dict):
        raise ValueError("La política debe ser un objeto.")

    if set(policy) != set(POLICY_KEYS):
        raise ValueError("La política contiene claves ausentes o no permitidas.")

    for key, ceiling in HARD_LIMITS.items():
        value = policy[key]

        if isinstance(value, bool):
            raise ValueError(f"{key}: valor booleano no permitido.")

        if not isinstance(value, (int, float)):
            raise ValueError(f"{key}: debe ser numérico.")

        if not math.isfinite(value):
            raise ValueError(f"{key}: valor no finito.")

        if value <= 0 or value > ceiling:
            raise ValueError(
                f"{key}: debe estar entre 0 y {ceiling}."
            )

        if key == "max_open_positions" and not isinstance(value, int):
            raise ValueError("max_open_positions debe ser entero.")

    return dict(policy)


def enforce_policy(policy):
    """Fail-closed validation; returns a detached validated policy."""
    return validate_policy(policy)
