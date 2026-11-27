import json
from datetime import datetime, timezone
from pathlib import Path


DATA_DIR = Path("data")
OUTPUT = DATA_DIR / "gat_history.jsonl"

AGENT_FILES = {
    "SCOUT": DATA_DIR / "scout_candidates.json",
    "FILTER": DATA_DIR / "filter_results.json",
    "ANALYST": DATA_DIR / "analyst_results.json",
    "RISK": DATA_DIR / "risk_results.json",
    "EXECUTOR": DATA_DIR / "execution_results.json",
}


def inspect_agent_file(agent, path):
    if not path.exists():
        return {
            "agent": agent,
            "status": "MISSING",
            "record_count": None,
            "modified_at": None,
        }

    modified_at = datetime.fromtimestamp(
        path.stat().st_mtime,
        timezone.utc,
    ).isoformat()

    try:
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
            "modified_at": modified_at,
        }


def create_log_entry():
    agents = [
        inspect_agent_file(agent, path)
        for agent, path in AGENT_FILES.items()
    ]

    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "pipeline": "SCOUT -> FILTER -> ANALYST -> RISK -> EXECUTOR",
        "agents": agents,
        "live_trading_enabled": False,
        "orders_submitted": 0,
    }


def main():
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    entry = create_log_entry()

    with OUTPUT.open("a", encoding="utf-8") as file:
        file.write(json.dumps(entry, ensure_ascii=False) + "\n")

    print("LOGGER completed")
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
