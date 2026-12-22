"""Build outcome labels for the Helius-independent public market dataset.

This is an offline operation. It reads the public collector's market snapshots,
reuses GAT's existing label definitions, and writes a separate report so the
historical production dataset is never overwritten.
"""
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from agents.bi_outcome_labels import _atomic_json, build_report


def _read_jsonl(path: Path) -> list[dict]:
    rows = []
    if not path.exists():
        return rows
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                raise ValueError(
                    f"JSONL inválido en {path.name}, línea {line_number}"
                ) from None
            if not isinstance(row, dict):
                raise ValueError(
                    f"Registro no-objeto en {path.name}, línea {line_number}"
                )
            rows.append(row)
    return rows


def main() -> dict:
    data_dir = Path(
        os.getenv("GAT_PUBLIC_MARKET_DATA_DIR")
        or (Path(__file__).resolve().parents[1] / "data")
    )
    observations_path = data_dir / "bi_public_market_observations.jsonl"
    discoveries_path = data_dir / "bi_public_market_discoveries.jsonl"
    output_path = data_dir / "bi_public_market_outcome_labels.json"

    observations = _read_jsonl(observations_path)
    discoveries = _read_jsonl(discoveries_path)

    report = build_report(
        observations,
        discoveries,
        now=datetime.now(timezone.utc),
    )
    _atomic_json(output_path, report)

    summary = report.get("summary", {})
    statuses = summary.get("status_counts", {})
    result = {
        "status": "COMPLETED",
        "observations": len(observations),
        "discovery_events": len(discoveries),
        "mints_observed": summary.get("mints_observed", 0),
        "mints_labeled": summary.get("mints_labeled", 0),
        "rug_mints": summary.get("rug_mints", 0),
        "status_counts": statuses,
        "output": str(output_path),
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result


if __name__ == "__main__":
    main()
