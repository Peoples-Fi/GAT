"""Reproducción histórica de decisiones SCOUT y ANALYST.

Este módulo NO es un backtest financiero.
No ejecuta FILTER, RISK, EXECUTOR ni PAPER_TRADER.
No genera métricas financieras ni aprueba challengers.
"""
import argparse
import hashlib
import json
import math
import os
import stat
import tempfile

from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from agents import analyst, scout, strategy_lab


DEFAULT_SCOUT_EVENTS_PATH = Path(scout.SCOUT_EVALUATIONS_FILE)
DEFAULT_STRATEGY_LAB_PATH = Path(strategy_lab.DEFAULT_STRATEGY_LAB_FILE)
DEFAULT_OUTPUT_PATH = (
    DEFAULT_STRATEGY_LAB_PATH.parent / "strategy_replay_report.json"
)

REQUIRED_MARKET_FIELDS = {
    "age_hours": "age_hours",
    "liquidity": "liquidity_usd",
    "volume_1h": "volume_1h_usd",
    "market_cap": "market_cap_usd",
    "price_change_1h": "price_change_1h_pct",
    "buys_1h": "buys_1h",
    "sells_1h": "sells_1h",
}


class StrategyReplayError(ValueError):
    """Datos o condiciones insuficientes para reproducir decisiones."""


def _finite_number(value):
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
    ):
        return None
    return float(value)


def _parse_timestamp(value):
    if not isinstance(value, str) or not value.strip():
        return None

    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None

    if parsed.tzinfo is None:
        return None

    return parsed.astimezone(timezone.utc)


def _sha256_bytes(raw):
    return hashlib.sha256(raw).hexdigest()


def _profile_digest(profile):
    canonical = json.dumps(
        profile,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def load_scout_snapshots(path=None):
    """Carga eventos SCOUT y consolida snapshots idénticos por mint/pool/hora."""
    source = Path(path or DEFAULT_SCOUT_EVENTS_PATH)

    if not source.is_file():
        raise StrategyReplayError(
            f"No existe el archivo de evaluaciones SCOUT: {source}"
        )

    raw = source.read_bytes()

    try:
        content = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise StrategyReplayError(
            "El archivo de evaluaciones SCOUT no es UTF-8 válido."
        ) from exc

    unique = {}
    conflicting_keys = set()

    diagnostics = {
        "source_path": str(source),
        "source_sha256": _sha256_bytes(raw),
        "total_lines": 0,
        "source_event_count": 0,
        "invalid_json_lines": 0,
        "ignored_event_types": 0,
        "ignored_non_solana_events": 0,
        "incomplete_snapshot_records": 0,
        "duplicate_event_records": 0,
        "conflicting_snapshot_records": 0,
        "conflicting_snapshot_groups": 0,
        "source_strategy_version_counts": {},
    }

    version_counts = Counter()

    for line in content.splitlines():
        if not line.strip():
            continue

        diagnostics["total_lines"] += 1

        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            diagnostics["invalid_json_lines"] += 1
            continue

        if not isinstance(item, dict):
            diagnostics["incomplete_snapshot_records"] += 1
            continue

        if item.get("event_type") != "SCOUT_STRATEGY_EVALUATION":
            diagnostics["ignored_event_types"] += 1
            continue

        diagnostics["source_event_count"] += 1

        version = item.get("strategy_version")
        if version is None:
            version_counts["UNVERSIONED"] += 1
        elif (
            isinstance(version, int)
            and not isinstance(version, bool)
            and version >= 0
        ):
            version_counts[str(version)] += 1
        else:
            version_counts["INVALID"] += 1

        chain = item.get("chain")
        if chain not in (None, "solana"):
            diagnostics["ignored_non_solana_events"] += 1
            continue

        mint = item.get("mint")
        pair = item.get("pair_address")
        observed = _parse_timestamp(item.get("observed_at"))

        if (
            not isinstance(mint, str)
            or not mint.strip()
            or not isinstance(pair, str)
            or not pair.strip()
            or observed is None
        ):
            diagnostics["incomplete_snapshot_records"] += 1
            continue

        metrics = {}
        invalid_metrics = False

        for target, source_field in REQUIRED_MARKET_FIELDS.items():
            number = _finite_number(item.get(source_field))
            if number is None:
                invalid_metrics = True
                break
            metrics[target] = number

        if invalid_metrics:
            diagnostics["incomplete_snapshot_records"] += 1
            continue

        for field in (
            "age_hours",
            "liquidity",
            "volume_1h",
            "market_cap",
            "buys_1h",
            "sells_1h",
        ):
            if metrics[field] < 0:
                invalid_metrics = True
                break

        if invalid_metrics:
            diagnostics["incomplete_snapshot_records"] += 1
            continue

        observed_at = observed.isoformat()
        mint = mint.strip()
        pair = pair.strip()
        key = (mint, pair, observed_at)

        snapshot_id = hashlib.sha256(
            "\0".join(key).encode("utf-8")
        ).hexdigest()

        snapshot = {
            "snapshot_id": snapshot_id,
            "mint": mint,
            "pair_address": pair,
            "observed_at": observed_at,
            "symbol": item.get("symbol"),
            "metrics": metrics,
        }

        if key in conflicting_keys:
            diagnostics["conflicting_snapshot_records"] += 1
            continue

        previous = unique.get(key)

        if previous is None:
            unique[key] = snapshot
            continue

        if previous["metrics"] != metrics:
            unique.pop(key, None)
            conflicting_keys.add(key)
            diagnostics["conflicting_snapshot_records"] += 1
            diagnostics["conflicting_snapshot_groups"] += 1
        else:
            diagnostics["duplicate_event_records"] += 1

    diagnostics["source_strategy_version_counts"] = dict(version_counts)
    diagnostics["unique_snapshots"] = len(unique)
    diagnostics["usable_snapshot_count"] = len(unique)

    snapshots = sorted(
        unique.values(),
        key=lambda item: (
            item["observed_at"],
            item["mint"],
            item["pair_address"],
        ),
    )

    if not snapshots:
        raise StrategyReplayError(
            "No hay snapshots completos y consistentes para reproducir."
        )

    return snapshots, diagnostics


def _evaluate_profile(snapshots, profile, role):
    output = []
    scout_profile = profile["scout"]

    for snapshot in snapshots:
        metrics = snapshot["metrics"]

        for strategy_name, rules in scout_profile["strategies"].items():
            status, scout_reasons = scout.evaluate(
                metrics,
                rules,
                scout_profile["watchlist"],
            )

            scout_score = scout.calculate_score(
                metrics,
                scout_profile,
            )

            candidate = {
                "strategy": strategy_name,
                "score": scout_score,
                "liquidity": metrics["liquidity"],
                "volume_1h": metrics["volume_1h"],
                "market_cap": metrics["market_cap"],
                "age_hours": metrics["age_hours"],
            }

            opportunity_score, analyst_reasons = (
                analyst.calculate_opportunity(
                    candidate,
                    profile,
                )
            )

            opportunity_class = analyst.classify_opportunity(
                opportunity_score,
                profile,
            )

            output.append({
                "profile_role": role,
                "snapshot_id": snapshot["snapshot_id"],
                "mint": snapshot["mint"],
                "symbol": snapshot["symbol"],
                "pair_address": snapshot["pair_address"],
                "observed_at": snapshot["observed_at"],
                "strategy": strategy_name,
                "scout_status": status,
                "scout_score": scout_score,
                "scout_reasons": scout_reasons,
                "opportunity_score": opportunity_score,
                "opportunity_class": opportunity_class,
                "analyst_reasons": analyst_reasons,
            })

    return output


def _mean(values):
    if not values:
        return None
    return math.fsum(values) / len(values)


def _profile_summary(results, strategies):
    summary = {}

    for strategy_name in strategies:
        rows = [
            item for item in results
            if item["strategy"] == strategy_name
        ]

        scout_statuses = Counter(
            item["scout_status"] for item in rows
        )
        analyst_classes = Counter(
            item["opportunity_class"] for item in rows
        )

        scout_scores = [
            item["scout_score"]
            for item in rows
            if item["scout_score"] is not None
        ]
        opportunity_scores = [
            item["opportunity_score"]
            for item in rows
            if item["opportunity_score"] is not None
        ]

        summary[strategy_name] = {
            "snapshot_count": len(rows),
            "scout_status_counts": dict(scout_statuses),
            "analyst_class_counts": dict(analyst_classes),
            "mean_scout_score": _mean(scout_scores),
            "mean_opportunity_score": _mean(opportunity_scores),
        }

    return summary


def _paired_comparison(baseline_rows, challenger_rows, strategies):
    baseline_by_key = {
        (item["snapshot_id"], item["strategy"]): item
        for item in baseline_rows
    }
    challenger_by_key = {
        (item["snapshot_id"], item["strategy"]): item
        for item in challenger_rows
    }

    paired = []

    for strategy_name in strategies:
        keys = sorted(
            key for key in baseline_by_key
            if key[1] == strategy_name
            and key in challenger_by_key
        )

        scout_transitions = Counter()
        analyst_transitions = Counter()
        scout_score_deltas = []
        opportunity_score_deltas = []

        for key in keys:
            base = baseline_by_key[key]
            challenger = challenger_by_key[key]

            scout_transitions[
                f'{base["scout_status"]}->{challenger["scout_status"]}'
            ] += 1

            analyst_transitions[
                f'{base["opportunity_class"]}->{challenger["opportunity_class"]}'
            ] += 1

            if (
                base["scout_score"] is not None
                and challenger["scout_score"] is not None
            ):
                scout_score_deltas.append(
                    challenger["scout_score"] - base["scout_score"]
                )

            if (
                base["opportunity_score"] is not None
                and challenger["opportunity_score"] is not None
            ):
                opportunity_score_deltas.append(
                    challenger["opportunity_score"]
                    - base["opportunity_score"]
                )

        paired.append({
            "strategy": strategy_name,
            "paired_snapshot_count": len(keys),
            "scout_status_transitions": dict(scout_transitions),
            "analyst_class_transitions": dict(analyst_transitions),
            "scout_status_changed_count": sum(
                count for transition, count in scout_transitions.items()
                if transition.split("->", 1)[0]
                != transition.split("->", 1)[1]
            ),
            "analyst_class_changed_count": sum(
                count for transition, count in analyst_transitions.items()
                if transition.split("->", 1)[0]
                != transition.split("->", 1)[1]
            ),
            "mean_scout_score_delta": _mean(scout_score_deltas),
            "mean_opportunity_score_delta": _mean(
                opportunity_score_deltas
            ),
        })

    return paired


def build_profile_replay(
    snapshots,
    baseline_profile,
    challenger_profile,
    *,
    baseline_version,
    challenger_id,
    source_metadata=None,
):
    """Compara dos perfiles sobre exactamente los mismos snapshots."""
    baseline_profile = strategy_lab.validate_profile(baseline_profile)
    challenger_profile = strategy_lab.validate_profile(challenger_profile)

    if not isinstance(snapshots, list) or not snapshots:
        raise StrategyReplayError("La muestra de snapshots está vacía.")

    if (
        isinstance(baseline_version, bool)
        or not isinstance(baseline_version, int)
        or baseline_version < 0
    ):
        raise StrategyReplayError("baseline_version inválida.")

    if not isinstance(challenger_id, str) or not challenger_id.strip():
        raise StrategyReplayError("challenger_id inválido.")

    strategies = list(baseline_profile["scout"]["strategies"])

    if strategies != list(challenger_profile["scout"]["strategies"]):
        raise StrategyReplayError(
            "Los perfiles no contienen el mismo catálogo de estrategias."
        )

    baseline_results = _evaluate_profile(
        snapshots,
        baseline_profile,
        "BASELINE",
    )
    challenger_results = _evaluate_profile(
        snapshots,
        challenger_profile,
        "CHALLENGER",
    )

    baseline_hash = _profile_digest(baseline_profile)
    challenger_hash = _profile_digest(challenger_profile)

    metadata = source_metadata or {}
    replay_identity = {
        "source_sha256": metadata.get("source_sha256"),
        "baseline_version": baseline_version,
        "baseline_profile_sha256": baseline_hash,
        "challenger_id": challenger_id,
        "challenger_profile_sha256": challenger_hash,
    }

    replay_id = hashlib.sha256(
        json.dumps(
            replay_identity,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()

    return {
        "schema_version": 1,
        "mode": "STRATEGY_DECISION_REPLAY_ONLY",
        "replay_id": replay_id,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "baseline": {
            "version": baseline_version,
            "profile_sha256": baseline_hash,
            "summary": _profile_summary(
                baseline_results,
                strategies,
            ),
        },
        "challenger": {
            "challenger_id": challenger_id,
            "base_version": baseline_version,
            "profile_sha256": challenger_hash,
            "summary": _profile_summary(
                challenger_results,
                strategies,
            ),
        },
        "sample": {
            "unique_snapshot_count": len(snapshots),
            "candidate_evaluations_per_profile": (
                len(baseline_results)
            ),
            "source": metadata,
        },
        "paired_comparison": _paired_comparison(
            baseline_results,
            challenger_results,
            strategies,
        ),
        "results": {
            "baseline": baseline_results,
            "challenger": challenger_results,
        },
        "performance_backtest": False,
        "financial_results_available": False,
        "promotion_eligible": False,
        "live_execution": False,
        "orders_submitted": 0,
        "limitations": [
            "El replay compara únicamente decisiones de SCOUT y ANALYST.",
            "No simula entradas, salidas, posiciones ni operaciones.",
            "No calcula PnL, expectancy, win rate financiero ni drawdown.",
            "No evalúa FILTER ni modifica sus decisiones de seguridad.",
            "No evalúa RISK, EXECUTOR ni PAPER_TRADER.",
            "Los eventos históricos sin strategy_version se utilizan "
            "solo como observaciones de mercado; no se les atribuye "
            "retroactivamente una versión estratégica.",
            "El resultado no puede aprobar ni promover challengers.",
        ],
    }


def _write_report_atomic(path, report):
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)

    raw = json.dumps(
        report,
        ensure_ascii=False,
        indent=2,
        allow_nan=False,
    )

    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.name}.",
        suffix=".tmp",
        dir=str(destination.parent),
    )
    temporary = Path(temporary_name)

    try:
        os.fchmod(fd, 0o600)

        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(raw)
            file.flush()
            os.fsync(file.fileno())

        os.replace(temporary, destination)

    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def replay_challenger(
    challenger_id,
    *,
    scout_events_path=None,
    strategy_lab_path=None,
    output_path=None,
):
    """Genera un artefacto de replay sin modificar Strategy Lab."""
    lab_path = Path(strategy_lab_path or DEFAULT_STRATEGY_LAB_PATH)
    source_path = Path(scout_events_path or DEFAULT_SCOUT_EVENTS_PATH)
    destination = Path(output_path or DEFAULT_OUTPUT_PATH)

    document = strategy_lab.load_strategy_lab(lab_path)

    if not isinstance(document, dict):
        raise StrategyReplayError("Strategy Lab contiene un documento inválido.")

    challenger = next(
        (
            item for item in document.get("challengers", [])
            if item.get("challenger_id") == challenger_id
        ),
        None,
    )

    if challenger is None:
        raise StrategyReplayError("Challenger no encontrado.")

    if challenger.get("status") != "PENDING":
        raise StrategyReplayError(
            "Solo se permite reproducir challengers PENDING."
        )

    active_version = document.get("active_version")
    if challenger.get("base_version") != active_version:
        raise StrategyReplayError(
            "El challenger tiene un baseline obsoleto."
        )

    snapshots, metadata = load_scout_snapshots(source_path)

    report = build_profile_replay(
        snapshots,
        document["active_profile"],
        challenger["profile"],
        baseline_version=active_version,
        challenger_id=challenger_id,
        source_metadata=metadata,
    )

    report["artifact_path"] = str(destination)
    _write_report_atomic(destination, report)

    return report


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Reproducción de decisiones SCOUT y ANALYST."
    )
    parser.add_argument("--challenger-id", required=True)
    parser.add_argument("--scout-events")
    parser.add_argument("--strategy-lab")
    parser.add_argument("--output")

    args = parser.parse_args(argv)

    report = replay_challenger(
        args.challenger_id,
        scout_events_path=args.scout_events,
        strategy_lab_path=args.strategy_lab,
        output_path=args.output,
    )

    print("STRATEGY REPLAY COMPLETED")
    print("Replay ID:", report["replay_id"])
    print("Snapshots:", report["sample"]["unique_snapshot_count"])
    print("Performance backtest:", report["performance_backtest"])
    print("Promotion eligible:", report["promotion_eligible"])
    print("Artifact:", report["artifact_path"])


if __name__ == "__main__":
    main()
