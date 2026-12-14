import json
from datetime import datetime, timezone
from pathlib import Path

from config import settings


DATA_DIR = Path(settings.DATA_DIR)
OUTPUT = DATA_DIR / "gat_history.jsonl"
DECISIONS_OUTPUT = DATA_DIR / "pipeline_decisions.jsonl"
SCOUT_EVALUATIONS_FILE = DATA_DIR / "scout_evaluations.jsonl"
PAPER_OUTPUT = settings.PAPER_OUTPUT_FILE

AGENT_FILES = {
    "SCOUT": DATA_DIR / "scout_candidates.json",
    "FILTER": DATA_DIR / "filter_results.json",
    "ANALYST": DATA_DIR / "analyst_results.json",
    "OPPORTUNITY_RANKER": DATA_DIR / "opportunity_rankings.json",
    "RISK": DATA_DIR / "risk_results.json",
    "EXECUTOR": DATA_DIR / "execution_results.json",
}


def inspect_agent_file(agent, path):
    try:
        if not path.exists():
            return {
                "agent": agent,
                "status": "MISSING",
                "record_count": None,
                "modified_at": None,
            }

        stat = path.stat()
        modified_at = datetime.fromtimestamp(
            stat.st_mtime,
            timezone.utc,
        ).isoformat()

        with path.open("r", encoding="utf-8") as file:
            data = json.load(file)

        if not isinstance(data, list):
            raise ValueError("Expected a JSON list")

        return {
            "agent": agent,
            "status": "OK",
            "record_count": len(data),
            "modified_at": modified_at,
        }

    except (json.JSONDecodeError, ValueError):
        return {
            "agent": agent,
            "status": "INVALID",
            "record_count": None,
            "modified_at": modified_at if "modified_at" in locals() else None,
        }
    except OSError:
        return {
            "agent": agent,
            "status": "ERROR",
            "record_count": None,
            "modified_at": None,
        }



def inspect_paper_file(path=None, enabled=None):
    """Inspecciona el resumen PAPER sin tratarlo como una lista de agentes."""
    path = Path(PAPER_OUTPUT if path is None else path)

    if enabled is None:
        enabled = settings.PAPER_TRADING_ENABLED

    if not enabled:
        return {
            "agent": "PAPER_TRADER",
            "status": "DISABLED",
            "record_count": None,
            "modified_at": None,
        }

    try:
        if not path.exists():
            return {
                "agent": "PAPER_TRADER",
                "status": "MISSING",
                "record_count": None,
                "modified_at": None,
            }

        modified_at = datetime.fromtimestamp(
            path.stat().st_mtime,
            timezone.utc,
        ).isoformat()

        with path.open("r", encoding="utf-8") as file:
            data = json.load(file)

        if not isinstance(data, dict):
            raise ValueError("Expected a PAPER summary object")

        required = (
            "status",
            "cash_balance",
            "equity",
            "realized_pnl",
            "unrealized_pnl",
            "open_positions",
        )

        if data.get("status") != "ACTIVE":
            raise ValueError("PAPER summary status is invalid")

        if any(field not in data for field in required):
            raise ValueError("PAPER summary is missing required fields")

        entries = data.get("entries_opened", [])
        exits = data.get("exits_closed", [])

        if not isinstance(entries, list) or not isinstance(exits, list):
            raise ValueError("PAPER entry/exit summary is invalid")

        return {
            "agent": "PAPER_TRADER",
            "status": "OK",
            "record_count": len(entries) + len(exits),
            "modified_at": modified_at,
            "cash_balance": data["cash_balance"],
            "equity": data["equity"],
            "realized_pnl": data["realized_pnl"],
            "unrealized_pnl": data["unrealized_pnl"],
            "open_positions": data["open_positions"],
        }

    except (json.JSONDecodeError, ValueError, TypeError):
        return {
            "agent": "PAPER_TRADER",
            "status": "INVALID",
            "record_count": None,
            "modified_at": (
                modified_at if "modified_at" in locals() else None
            ),
        }

    except OSError:
        return {
            "agent": "PAPER_TRADER",
            "status": "ERROR",
            "record_count": None,
            "modified_at": None,
        }


def create_log_entry(cycle=None):
    cycle = cycle or {}

    agents = [
        inspect_agent_file(agent, path)
        for agent, path in AGENT_FILES.items()
    ]
    agents.append(inspect_paper_file())

    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "cycle_id": cycle.get("cycle_id"),
        "pipeline_status": cycle.get("pipeline_status", "COMPLETED"),
        "failed_agent": cycle.get("failed_agent"),
        "error": cycle.get("error"),
        "agent_runs": cycle.get("agents", []),
        "pipeline": (
            "SCOUT -> FILTER -> ANALYST -> OPPORTUNITY_RANKER -> "
            "RISK -> EXECUTOR -> PAPER_TRADER"
        ),
        "paper_trading_enabled": settings.PAPER_TRADING_ENABLED,
        "agents": agents,
        "live_trading_enabled": False,
        "orders_submitted": 0,
    }



def _safe_json_value(value):
    import math

    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {
            str(key): _safe_json_value(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_safe_json_value(item) for item in value]
    if value is None or isinstance(value, (str, int, bool)):
        return value
    return str(value)


def _read_scout_events_since_offset(offset):
    path = Path(SCOUT_EVALUATIONS_FILE)
    if not path.exists():
        return []

    raw = path.read_bytes()
    if not isinstance(offset, int) or offset < 0 or offset > len(raw):
        offset = 0

    events = []
    for line in raw[offset:].splitlines():
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        if isinstance(item, dict):
            events.append(item)

    return events


def _decision_status(agent, item):
    if agent == "ANALYST":
        return (
            "SECURITY_APPROVED"
            if item.get("security_approved") is True
            else "SECURITY_BLOCKED"
        )
    if agent == "OPPORTUNITY_RANKER":
        return item.get("decision", "UNKNOWN")
    if agent == "RISK":
        return item.get("risk_status", "UNKNOWN")
    if agent == "EXECUTOR":
        return item.get("execution_status", "UNKNOWN")
    return item.get("status", "UNKNOWN")


def _canonical_market_data(item):
    source = item.get("market_data")
    if not isinstance(source, dict):
        source = item

    def pick(*keys):
        for key in keys:
            value = source.get(key)
            if value is not None:
                return value
            value = item.get(key)
            if value is not None:
                return value
        return None

    return {
        "price_usd": pick("price_usd"),
        "price_observed_at": pick(
            "price_observed_at", "observed_at"
        ),
        "price_timestamp_quality": pick("price_timestamp_quality"),
        "market_observed_at": pick("market_observed_at"),
        "liquidity_usd": pick("liquidity_usd", "liquidity"),
        "volume_1h_usd": pick("volume_1h_usd", "volume_1h"),
        "market_cap_usd": pick("market_cap_usd", "market_cap"),
        "price_change_1h_pct": pick(
            "price_change_1h_pct", "price_change_1h"
        ),
        "age_hours": pick("age_hours"),
    }


def _valid_strategy_version(value):
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or value < 0
    ):
        return None
    return value


def _pipeline_identity(item):
    mint = item.get("mint")
    if not isinstance(mint, str) or not mint:
        return (None, None, None)

    strategy = item.get("strategy")
    if not isinstance(strategy, str) or not strategy.strip():
        strategy = None

    version = _valid_strategy_version(
        item.get("strategy_version")
    )

    return (mint, strategy, version)


def _build_pipeline_decision(
    agent,
    item,
    cycle,
    inherited_market=None,
    upstream_statuses=None,
    first_market=None,
):
    market = _canonical_market_data(item)

    # Los agentes posteriores no siempre vuelven a copiar los campos
    # de precio. Completar únicamente campos ausentes con datos upstream.
    inherited_market = inherited_market or {}
    for key, value in inherited_market.items():
        if market.get(key) is None and value is not None:
            market[key] = value

    first_market = first_market or {}

    reasons = []
    for key in ("reasons", "analysis_reasons", "filter_reasons"):
        value = item.get(key)
        if isinstance(value, (list, tuple)):
            reasons.extend(str(reason) for reason in value if reason)
        elif isinstance(value, str) and value:
            reasons.append(value)

    single_reason = item.get("reason")
    if isinstance(single_reason, str) and single_reason:
        reasons.append(single_reason)

    score = item.get(
        "score",
        item.get("opportunity_score", item.get("scout_score")),
    )

    return _safe_json_value({
        "schema_version": 1,
        "event_type": "PIPELINE_DECISION",
        "cycle_id": cycle["cycle_id"],
        "pipeline_started_at": cycle["started_at"],
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "agent": agent,
        "mint": item.get("mint"),
        "symbol": item.get("symbol"),
        "name": item.get("name"),
        "strategy": item.get("strategy"),
        "strategies": (
            item.get("strategies")
            if isinstance(item.get("strategies"), (list, tuple))
            else (
                [item.get("strategy")]
                if isinstance(item.get("strategy"), str)
                and item.get("strategy")
                else []
            )
        ),
        "strategy_version": _valid_strategy_version(
            item.get("strategy_version")
        ),
        "decision_status": _decision_status(agent, item),
        "reasons": reasons,
        "analysis_reasons": item.get("analysis_reasons", []),
        "filter_reasons": item.get("filter_reasons", []),
        "score": score,
        "opportunity_class": item.get("opportunity_class"),
        "opportunity_rank": item.get("rank"),
        "rank_score": item.get("rank_score"),
        "rank_decision": item.get("decision"),
        "data_quality_score": item.get("data_quality_score"),
        "security_classification": item.get("security_classification"),
        "filter_status": item.get("filter_status"),
        "security_approved": item.get("security_approved"),
        "security_assessment": item.get("security_assessment"),
        "reason_codes": item.get(
            "reason_codes",
            (
                item.get("security_assessment", {}).get("reason_codes", [])
                if isinstance(item.get("security_assessment"), dict)
                else []
            ),
        ),
        "filter_severity": (
            item.get("security_assessment", {}).get("severity")
            if isinstance(item.get("security_assessment"), dict)
            else None
        ),
        "verification_gap_codes": (
            item.get("security_assessment", {}).get("verification_gap_codes", [])
            if isinstance(item.get("security_assessment"), dict)
            else []
        ),
        "security_conditional": item.get("security_conditional"),
        "risk_multiplier": item.get("risk_multiplier"),
        "effective_risk_per_trade_pct": item.get(
            "effective_risk_per_trade_pct"
        ),
        "discovery_sources": item.get("discovery_sources", []),
        "grok_discovery": item.get("grok_discovery"),
        "risk_status": item.get("risk_status"),
        "simulation_allowed": item.get("simulation_allowed"),
        "execution_status": item.get("execution_status"),
        "simulation_approved": item.get("simulation_approved"),
        "checks": item.get("checks"),
        "market_data": market,
        "first_market_price_usd": first_market.get(
            "first_market_price_usd"
        ),
        "first_market_liquidity_usd": first_market.get(
            "first_market_liquidity_usd"
        ),
        "first_market_price_observed_at": first_market.get(
            "first_market_price_observed_at"
        ),
        "first_market_price_timestamp_quality": first_market.get(
            "first_market_price_timestamp_quality"
        ),
        "first_market_pair_address": first_market.get(
            "first_market_pair_address"
        ),
        "first_market_observation_at": first_market.get(
            "first_market_observation_at"
        ),
        "first_market_price_context": first_market.get(
            "first_market_price_context"
        ),
        "upstream_statuses": upstream_statuses or {},
        "source_event_type": item.get("event_type"),
        "live_execution": False,
        "orders_submitted": 0,
    })


def append_pipeline_decisions(cycle):
    """Archiva solo decisiones de agentes completados en el ciclo actual."""
    if not isinstance(cycle, dict):
        return 0

    cycle_id = cycle.get("cycle_id")
    started_at = cycle.get("started_at")

    if (
        not isinstance(cycle_id, str)
        or not cycle_id.strip()
        or not isinstance(started_at, str)
        or not started_at.strip()
    ):
        return 0

    agent_status = {
        item.get("agent"): item.get("status")
        for item in cycle.get("agents", [])
        if isinstance(item, dict)
    }

    records = []

    # Eventos SCOUT creados después del offset tomado al iniciar el ciclo.
    if agent_status.get("SCOUT") == "COMPLETED":
        records.extend(
            ("SCOUT", item)
            for item in _read_scout_events_since_offset(
                cycle.get("scout_evaluations_offset", 0)
            )
        )

    # Resultados JSON de las etapas posteriores: se leen solo si
    # la etapa terminó en este ciclo, evitando usar archivos obsoletos.
    for agent in (
        "FILTER", "ANALYST", "OPPORTUNITY_RANKER", "RISK", "EXECUTOR"
    ):
        if agent_status.get(agent) != "COMPLETED":
            continue

        path = AGENT_FILES.get(agent)
        if path is None:
            continue

        try:
            with Path(path).open("r", encoding="utf-8") as file:
                data = json.load(file)
        except (OSError, json.JSONDecodeError):
            continue

        if isinstance(data, list):
            records.extend(
                (agent, item)
                for item in data
                if isinstance(item, dict)
            )

    if not records:
        return 0

    # Identificar las variantes SCOUT existentes en este ciclo.
    # Una etapa posterior sin metadatos solo se asocia cuando existe
    # exactamente una variante posible para ese mint.
    scout_keys_by_mint = {}

    for agent, item in records:
        if agent != "SCOUT":
            continue

        identity = _pipeline_identity(item)
        if identity[0] is None:
            continue

        scout_keys_by_mint.setdefault(
            identity[0], set()
        ).add(identity)

    def record_identity(agent, item):
        direct = _pipeline_identity(item)

        if agent == "SCOUT" or direct[0] is None:
            return direct

        raw_version = item.get("strategy_version")

        # Una versión inválida nunca debe asociarse por aproximación.
        if (
            raw_version is not None
            and _valid_strategy_version(raw_version) is None
        ):
            return direct

        strategy = item.get("strategy")
        if not isinstance(strategy, str) or not strategy.strip():
            strategy = None

        matches = []
        for candidate_key in scout_keys_by_mint.get(direct[0], set()):
            if strategy is not None and candidate_key[1] != strategy:
                continue

            if (
                raw_version is not None
                and candidate_key[2] != raw_version
            ):
                continue

            matches.append(candidate_key)

        if len(matches) == 1:
            return matches[0]

        # Ambiguo: mantener identidad propia y no mezclar variantes.
        return direct

    market_by_identity = {}
    first_market_by_identity = {}
    upstream_by_identity = {}

    # Contexto independiente por mint + estrategia + versión.
    for agent, item in records:
        identity = record_identity(agent, item)
        if identity[0] is None:
            continue

        current_market = _canonical_market_data(item)
        inherited = market_by_identity.setdefault(identity, {})

        for key, value in current_market.items():
            if value is not None:
                inherited[key] = value

        if agent == "SCOUT":
            first_market_by_identity[identity] = {
                "first_market_price_usd": item.get(
                    "first_market_price_usd"
                ),
                "first_market_liquidity_usd": item.get(
                    "first_market_liquidity_usd"
                ),
                "first_market_price_observed_at": item.get(
                    "first_market_price_observed_at"
                ),
                "first_market_price_timestamp_quality": item.get(
                    "first_market_price_timestamp_quality"
                ),
                "first_market_pair_address": item.get(
                    "first_market_pair_address"
                ),
                "first_market_observation_at": item.get(
                    "first_market_observation_at"
                ),
                "first_market_price_context": item.get(
                    "first_market_price_context"
                ),
            }

        upstream_by_identity.setdefault(identity, {})[agent] = (
            _decision_status(agent, item)
        )

    output = Path(DECISIONS_OUTPUT)
    output.parent.mkdir(parents=True, exist_ok=True)

    count = 0
    with output.open("a", encoding="utf-8") as file:
        for agent, item in records:
            mint = item.get("mint")
            if not isinstance(mint, str) or not mint:
                continue

            order = (
                "SCOUT", "FILTER", "ANALYST",
                "OPPORTUNITY_RANKER", "RISK", "EXECUTOR",
            )
            index = order.index(agent) if agent in order else 0
            identity = record_identity(agent, item)

            prior = {
                key: value
                for key, value in upstream_by_identity.get(
                    identity, {}
                ).items()
                if key in order and order.index(key) < index
            }

            decision = _build_pipeline_decision(
                agent,
                item,
                cycle,
                inherited_market=market_by_identity.get(identity),
                upstream_statuses=prior,
                first_market=first_market_by_identity.get(identity),
            )

            file.write(json.dumps(
                decision,
                ensure_ascii=False,
                separators=(",", ":"),
                allow_nan=False,
            ))
            file.write("\n")
            count += 1

        file.flush()

    return count



def main(cycle=None):
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    decision_count = 0
    try:
        decision_count = append_pipeline_decisions(cycle)
    except Exception as exc:
        # El journal BI no debe interrumpir el LOGGER operativo.
        print(
            "[DECISION JOURNAL WARNING] "
            f"No se pudo archivar el ciclo: {type(exc).__name__}"
        )

    entry = create_log_entry(cycle)
    entry["decision_records_appended"] = decision_count

    with OUTPUT.open("a", encoding="utf-8") as file:
        file.write(json.dumps(entry, ensure_ascii=False) + "\n")

    print("LOGGER completed")
    print(f"Pipeline status: {entry['pipeline_status']}")
    print(f"Failed agent: {entry['failed_agent']}")
    print(f"Agents recorded: {len(entry['agents'])}")

    for agent in entry["agents"]:
        print(
            f"{agent['agent']}: "
            f"{agent['status']} | "
            f"Records: {agent['record_count']}"
        )

    print(f"History saved to: {OUTPUT}")
    print("Trading execution: DISABLED")


if __name__ == "__main__":
    main()
