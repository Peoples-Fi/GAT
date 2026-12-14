"""Structured decision contract for the GAT Grok Director."""

import math
from datetime import datetime
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from agents.risk_guard import validate_policy
from agents import strategy_lab
from agents.llm.xai_client import build_json_schema_format


SCHEMA_VERSION = "1.0"

ValidationGate = Literal[
    "BACKTEST",
    "COUNTERFACTUAL",
    "SHADOW",
    "PAPER_COMPARISON",
    "ROBUSTNESS",
]

POLICY_PARAMETERS = Literal[
    "risk_per_trade_pct",
    "daily_loss_limit_pct",
    "max_total_exposure_pct",
    "max_open_positions",
    "max_top_holder_pct",
    "max_top10_holders_pct",
    "critical_top10_pct",
    "min_lp_locked_pct",
    "min_meaningful_pool_usd",
]


class Evidence(BaseModel):
    """Traceable evidence supporting a strategic decision."""

    model_config = ConfigDict(extra="forbid", strict=True)

    source_type: Literal[
        "BI_METRIC",
        "MARKET_DATA",
        "SMART_MONEY",
        "NEWS",
        "BACKTEST",
        "PAPER",
    ]
    source_id: str = Field(min_length=1, max_length=200)
    observed_at: str = Field(min_length=1, max_length=40)
    claim: str = Field(min_length=1, max_length=500)

    @field_validator("observed_at")
    @classmethod
    def timestamp_must_include_timezone(cls, value):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            raise ValueError("observed_at debe ser una fecha ISO 8601.") from None

        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError("observed_at requiere zona horaria.")

        return value


class PolicyChange(BaseModel):
    """One proposed change to an explicitly authorized parameter."""

    model_config = ConfigDict(extra="forbid", strict=True)

    parameter: POLICY_PARAMETERS
    proposed_value: int | float

    @field_validator("proposed_value", mode="before")
    @classmethod
    def value_must_be_finite_number(cls, value):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("proposed_value debe ser numérico y no booleano.")

        if not math.isfinite(value):
            raise ValueError("proposed_value debe ser finito.")

        return value


class StrategyChange(BaseModel):
    """Cambio propuesto a una ruta registrada de Strategy Lab."""

    model_config = ConfigDict(extra="forbid", strict=True)

    path: str = Field(min_length=1, max_length=160)
    proposed_value: int | float

    @field_validator("path")
    @classmethod
    def path_must_be_registered(cls, value):
        if value not in strategy_lab.SUPPORTED_STRATEGY_PARAMETER_PATHS:
            raise ValueError("Ruta estratégica no autorizada.")
        return value

    @field_validator("proposed_value", mode="before")
    @classmethod
    def value_must_be_finite_number(cls, value):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("proposed_value debe ser numérico y no booleano.")

        if not math.isfinite(value):
            raise ValueError("proposed_value debe ser finito.")

        return value


class DirectorDecision(BaseModel):
    """Recomendación estructurada sin autoridad para activar o ejecutar."""

    model_config = ConfigDict(extra="forbid", strict=True)

    schema_version: Literal["1.0"]
    action: Literal[
        "NO_CHANGE",
        "PROPOSE_POLICY",
        "PROPOSE_STRATEGY",
        "BLOCK",
    ]
    summary: str = Field(min_length=1, max_length=300)
    rationale: str = Field(min_length=1, max_length=2000)
    confidence: float = Field(ge=0.0, le=1.0)
    evidence: list[Evidence] = Field(max_length=20)
    policy_changes: list[PolicyChange] = Field(max_length=1)
    strategy_changes: list[StrategyChange] = Field(max_length=40)
    required_validation: list[ValidationGate] = Field(max_length=5)

    @model_validator(mode="after")
    def validate_decision_consistency(self):
        policy_parameters = [
            item.parameter for item in self.policy_changes
        ]
        strategy_paths = [
            item.path for item in self.strategy_changes
        ]

        if len(policy_parameters) != len(set(policy_parameters)):
            raise ValueError("Una política no puede repetir parámetros.")

        if len(strategy_paths) != len(set(strategy_paths)):
            raise ValueError("Una estrategia no puede repetir rutas.")

        gates = self.required_validation
        if len(gates) != len(set(gates)):
            raise ValueError("Los requisitos de validación no pueden repetirse.")

        if self.action == "PROPOSE_POLICY":
            if len(self.policy_changes) != 1:
                raise ValueError(
                    "PROPOSE_POLICY debe modificar exactamente un parámetro."
                )

            if self.strategy_changes:
                raise ValueError(
                    "PROPOSE_POLICY no admite cambios estratégicos."
                )

            if not self.evidence:
                raise ValueError("PROPOSE_POLICY requiere evidencia.")

            mandatory = {
                "BACKTEST",
                "SHADOW",
                "PAPER_COMPARISON",
            }

            if not mandatory.issubset(set(gates)):
                raise ValueError(
                    "La propuesta requiere BACKTEST, SHADOW y PAPER_COMPARISON."
                )

        elif self.action == "PROPOSE_STRATEGY":
            if self.policy_changes:
                raise ValueError(
                    "PROPOSE_STRATEGY no puede modificar parámetros de riesgo."
                )

            if not self.strategy_changes:
                raise ValueError(
                    "PROPOSE_STRATEGY requiere cambios estratégicos."
                )

            if not self.evidence:
                raise ValueError("PROPOSE_STRATEGY requiere evidencia.")

            mandatory = {
                "BACKTEST",
                "SHADOW",
                "PAPER_COMPARISON",
                "ROBUSTNESS",
            }

            if not mandatory.issubset(set(gates)):
                raise ValueError(
                    "La estrategia requiere BACKTEST, SHADOW, "
                    "PAPER_COMPARISON y ROBUSTNESS."
                )

        else:
            if self.policy_changes or self.strategy_changes:
                raise ValueError(
                    "Solo las acciones de propuesta pueden incluir cambios."
                )

            if gates:
                raise ValueError(
                    "Los requisitos de validación solo aplican a propuestas."
                )

        return self

DIRECTOR_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "schema_version": {
            "type": "string",
            "enum": ["1.0"],
        },
        "action": {
            "type": "string",
            "enum": ["NO_CHANGE", "PROPOSE_POLICY", "BLOCK"],
        },
        "summary": {
            "type": "string",
            "minLength": 1,
            "maxLength": 300,
        },
        "rationale": {
            "type": "string",
            "minLength": 1,
            "maxLength": 2000,
        },
        "confidence": {
            "type": "number",
            "minimum": 0,
            "maximum": 1,
        },
        "evidence": {
            "type": "array",
            "maxItems": 20,
            "items": {
                "type": "object",
                "properties": {
                    "source_type": {
                        "type": "string",
                        "enum": [
                            "BI_METRIC",
                            "MARKET_DATA",
                            "SMART_MONEY",
                            "NEWS",
                            "BACKTEST",
                            "PAPER",
                        ],
                    },
                    "source_id": {"type": "string", "minLength": 1, "maxLength": 200},
                    "observed_at": {"type": "string", "format": "date-time"},
                    "claim": {"type": "string", "minLength": 1, "maxLength": 500},
                },
                "required": [
                    "source_type", "source_id", "observed_at", "claim",
                ],
                "additionalProperties": False,
            },
        },
        "policy_changes": {
            "type": "array",
            "maxItems": 9,
            "items": {
                "type": "object",
                "properties": {
                    "parameter": {
                        "type": "string",
                        "enum": [
                            "risk_per_trade_pct",
                            "daily_loss_limit_pct",
                            "max_total_exposure_pct",
                            "max_open_positions",
                            "max_top_holder_pct",
                            "max_top10_holders_pct",
                            "critical_top10_pct",
                            "min_lp_locked_pct",
                            "min_meaningful_pool_usd",
                        ],
                    },
                    "proposed_value": {"type": "number"},
                },
                "required": ["parameter", "proposed_value"],
                "additionalProperties": False,
            },
        },
        "required_validation": {
            "type": "array",
            "maxItems": 5,
            "items": {
                "type": "string",
                "enum": [
                    "BACKTEST",
                    "COUNTERFACTUAL",
                    "SHADOW",
                    "PAPER_COMPARISON",
                    "ROBUSTNESS",
                ],
            },
        },
    },
    "required": [
        "schema_version",
        "action",
        "summary",
        "rationale",
        "confidence",
        "evidence",
        "policy_changes",
        "required_validation",
    ],
    "additionalProperties": False,
}

# Extensión del esquema JSON para propuestas estratégicas.
DIRECTOR_JSON_SCHEMA["properties"]["action"]["enum"] = [
    "NO_CHANGE",
    "PROPOSE_POLICY",
    "PROPOSE_STRATEGY",
    "BLOCK",
]

DIRECTOR_JSON_SCHEMA["properties"]["strategy_changes"] = {
    "type": "array",
    "maxItems": 40,
    "items": {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "enum": list(strategy_lab.SUPPORTED_STRATEGY_PARAMETER_PATHS),
            },
            "proposed_value": {"type": "number"},
        },
        "required": ["path", "proposed_value"],
        "additionalProperties": False,
    },
}

if "strategy_changes" not in DIRECTOR_JSON_SCHEMA["required"]:
    DIRECTOR_JSON_SCHEMA["required"].append("strategy_changes")



def director_response_format():
    """Return the strict JSON Schema format expected by the xAI adapter."""
    return build_json_schema_format(
        "gat_director_decision",
        DIRECTOR_JSON_SCHEMA,
        strict=True,
    )


def validate_director_decision(
    payload,
    active_policy,
    active_strategy_profile=None,
):
    """Valida cambios de riesgo o estrategia sin activar ninguno."""
    decision = DirectorDecision.model_validate(payload)
    current_policy = validate_policy(dict(active_policy))

    proposed_policy = None
    proposed_strategy_profile = None

    if decision.action == "PROPOSE_POLICY":
        candidate = dict(current_policy)

        for change in decision.policy_changes:
            candidate[change.parameter] = change.proposed_value

        proposed_policy = validate_policy(candidate)

    elif decision.action == "PROPOSE_STRATEGY":
        if active_strategy_profile is None:
            raise ValueError(
                "PROPOSE_STRATEGY requiere el perfil activo de Strategy Lab."
            )

        changes = {
            item.path: item.proposed_value
            for item in decision.strategy_changes
        }

        proposed_strategy_profile = strategy_lab.apply_strategy_changes(
            active_strategy_profile,
            changes,
        )

    return {
        "decision": decision,
        "active_policy": current_policy,
        "proposed_policy": proposed_policy,
        "active_strategy_profile": active_strategy_profile,
        "proposed_strategy_profile": proposed_strategy_profile,
        "activation_allowed": False,
    }
