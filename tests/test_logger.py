import json

from agents import logger


def test_inspect_valid_agent_file(tmp_path):
    path = tmp_path / "results.json"
    path.write_text('[{"mint": "TEST"}]', encoding="utf-8")

    result = logger.inspect_agent_file("SCOUT", path)

    assert result["status"] == "OK"
    assert result["record_count"] == 1
    assert result["modified_at"] is not None


def test_inspect_missing_file(tmp_path):
    path = tmp_path / "missing.json"

    result = logger.inspect_agent_file("SCOUT", path)

    assert result["status"] == "MISSING"
    assert result["record_count"] is None


def test_inspect_invalid_json(tmp_path):
    path = tmp_path / "invalid.json"
    path.write_text("{invalid", encoding="utf-8")

    result = logger.inspect_agent_file("SCOUT", path)

    assert result["status"] == "INVALID"


def test_inspect_non_list_json(tmp_path):
    path = tmp_path / "invalid.json"
    path.write_text('{"mint": "TEST"}', encoding="utf-8")

    result = logger.inspect_agent_file("SCOUT", path)

    assert result["status"] == "INVALID"


def test_create_log_entry_has_five_agents():
    result = logger.create_log_entry()

    assert len(result["agents"]) == 5
    assert [
        item["agent"] for item in result["agents"]
    ] == ["SCOUT", "FILTER", "ANALYST", "RISK", "EXECUTOR"]


def test_log_entry_has_timestamp():
    result = logger.create_log_entry()

    assert result["timestamp"]


def test_live_trading_is_disabled():
    result = logger.create_log_entry()

    assert result["live_trading_enabled"] is False
    assert result["orders_submitted"] == 0


def test_main_appends_history(tmp_path, monkeypatch):
    output = tmp_path / "gat_history.jsonl"

    monkeypatch.setattr(logger, "OUTPUT", output)
    monkeypatch.setattr(logger, "DATA_DIR", tmp_path)

    logger.main()

    assert output.exists()

    entries = output.read_text(encoding="utf-8").splitlines()
    assert len(entries) == 1

    result = json.loads(entries[0])
    assert result["live_trading_enabled"] is False
    assert len(result["agents"]) == 5
