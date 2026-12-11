import datetime as dt
import hashlib
import json
import os

import pytest

from agents.llm.decision_journal import (
    DecisionJournalError,
    GENESIS_HASH,
    append_decision,
    read_journal,
    verify_journal,
)


def make_result(action="NO_CHANGE"):
    decision = {
        "schema_version": 1.0,
        "action": action,
        "summary": "Decisión de prueba.",
        "rationale": "Evaluación controlada.",
        "confidence": 0.85,
        "evidence": [],
        "policy_changes": [],
        "strategy_changes": [],
        "required_validation": [],
    }

    if action == "PROPOSE_POLICY":
        decision["evidence"] = [
            {
                "source_type": "BACKTEST",
                "source_id": "simulation.json",
                "observed_at": "2026-12-08T10:00:00Z",
                "claim": "Simulación comparable.",
            },
            {
                "source_type": "BI_METRIC",
                "source_id": "coverage.json",
                "observed_at": "2026-12-08T10:00:00Z",
                "claim": "Cobertura reconstruible.",
            },
        ]
        decision["policy_changes"] = [
            {
                "parameter": "risk_per_trade_pct",
                "value": 1.2,
            }
        ]
        decision["required_validation"] = [
            "BACKTEST",
            "SHADOW",
            "PAPER_COMPARISON",
        ]

    return {
        "response_id": "resp-test-001",
        "model": "grok-test",
        "active_version": "baseline-v1",
        "active_strategy_version": 0,
        "activation_allowed": False,
        "decision": decision,
    }


def test_append_and_verify_hash_chain(tmp_path):
    path = tmp_path / "grok_decisions.jsonl"

    first = append_decision(path, make_result())
    second = append_decision(path, make_result("PROPOSE_POLICY"))

    assert first["sequence"] == 1
    assert first["previous_hash"] == GENESIS_HASH
    assert second["sequence"] == 2
    assert second["previous_hash"] == first["record_hash"]

    report = verify_journal(path)
    assert report["valid"] is True
    assert report["record_count"] == 2
    assert report["last_hash"] == second["record_hash"]

    records = read_journal(path)
    assert len(records) == 2
    assert records[1]["decision"]["action"] == "PROPOSE_POLICY"
    assert records[1]["activation_allowed"] is False


def test_reject_invalid_action_without_creating_file(tmp_path):
    path = tmp_path / "journal.jsonl"
    result = make_result()
    result["decision"]["action"] = "EXECUTE_ORDER"

    with pytest.raises(DecisionJournalError):
        append_decision(path, result)

    assert not path.exists()


def test_reject_proposal_without_mandatory_validation(tmp_path):
    path = tmp_path / "journal.jsonl"
    result = make_result("PROPOSE_POLICY")
    result["decision"]["required_validation"] = ["BACKTEST"]

    with pytest.raises(DecisionJournalError, match="requisitos"):
        append_decision(path, result)

    assert not path.exists()


def test_reject_activation_authority(tmp_path):
    path = tmp_path / "journal.jsonl"
    result = make_result()
    result["activation_allowed"] = True

    with pytest.raises(DecisionJournalError, match="activación"):
        append_decision(path, result)

    assert not path.exists()


def test_reject_secret_fields(tmp_path):
    path = tmp_path / "journal.jsonl"
    result = make_result()
    result["decision"]["api_key"] = "must-not-be-recorded"

    with pytest.raises(DecisionJournalError):
        append_decision(path, result)

    assert not path.exists()


def test_reject_naive_timestamp(tmp_path):
    path = tmp_path / "journal.jsonl"

    with pytest.raises(DecisionJournalError, match="zona horaria"):
        append_decision(
            path,
            make_result(),
            recorded_at=dt.datetime(2026, 12, 9, 12, 0, 0),
        )

    assert not path.exists()


def test_detect_tampered_record(tmp_path):
    path = tmp_path / "journal.jsonl"
    append_decision(path, make_result())

    content = path.read_text(encoding="utf-8")
    tampered = content.replace(
        "Decisión de prueba.",
        "Decisión alterada.",
        1,
    )
    path.write_text(tampered, encoding="utf-8")

    with pytest.raises(DecisionJournalError, match="Integridad"):
        verify_journal(path)


def test_detect_incomplete_last_record(tmp_path):
    path = tmp_path / "journal.jsonl"
    append_decision(path, make_result())

    with path.open("ab") as file:
        file.write(b'{"partial":')

    with pytest.raises(DecisionJournalError, match="incompleto"):
        verify_journal(path)


def test_journal_permissions_are_restricted(tmp_path):
    path = tmp_path / "journal.jsonl"
    append_decision(path, make_result())

    assert os.stat(path).st_mode & 0o777 == 0o600


def test_empty_journal_is_valid(tmp_path):
    path = tmp_path / "not_created.jsonl"

    report = verify_journal(path)

    assert report["valid"] is True
    assert report["record_count"] == 0
    assert report["last_hash"] == GENESIS_HASH
    assert not path.exists()


def test_journal_accepts_strategy_proposal_and_strategy_version(tmp_path):
    path = tmp_path / "journal.jsonl"
    result = make_result()

    result["decision"].update({
        "action": "PROPOSE_STRATEGY",
        "evidence": [
            {
                "source_type": "BACKTEST",
                "source_id": "simulation.json",
                "observed_at": "2026-12-08T10:00:00Z",
                "claim": "Backtest verificable.",
            },
            {
                "source_type": "BI_METRIC",
                "source_id": "coverage.json",
                "observed_at": "2026-12-08T10:00:00Z",
                "claim": "Cobertura verificable.",
            },
        ],
        "policy_changes": [],
        "strategy_changes": [{
            "path": "analyst.weights.scout_score",
            "proposed_value": 35.0,
        }],
        "required_validation": [
            "BACKTEST",
            "SHADOW",
            "PAPER_COMPARISON",
            "ROBUSTNESS",
        ],
    })

    record = append_decision(path, result)

    assert record["active_strategy_version"] == 0
    assert record["decision"]["action"] == "PROPOSE_STRATEGY"
    assert verify_journal(path)["record_count"] == 1


def test_journal_rejects_strategy_parameter_outside_catalog(tmp_path):
    path = tmp_path / "journal.jsonl"
    result = make_result()

    result["decision"].update({
        "action": "PROPOSE_STRATEGY",
        "evidence": [{
            "source_type": "BACKTEST",
            "source_id": "simulation.json",
            "observed_at": "2026-12-08T10:00:00Z",
            "claim": "Backtest.",
        }],
        "strategy_changes": [{
            "path": "risk_per_trade_pct",
            "proposed_value": 1.5,
        }],
        "required_validation": [
            "BACKTEST",
            "SHADOW",
            "PAPER_COMPARISON",
            "ROBUSTNESS",
        ],
    })

    with pytest.raises(DecisionJournalError, match="no autorizada"):
        append_decision(path, result)

    assert not path.exists()


def test_journal_rejects_strategy_proposal_without_robustness(tmp_path):
    path = tmp_path / "journal.jsonl"
    result = make_result()

    result["decision"].update({
        "action": "PROPOSE_STRATEGY",
        "evidence": [{
            "source_type": "BACKTEST",
            "source_id": "simulation.json",
            "observed_at": "2026-12-08T10:00:00Z",
            "claim": "Backtest.",
        }],
        "strategy_changes": [{
            "path": "analyst.weights.scout_score",
            "proposed_value": 35.0,
        }],
        "required_validation": [
            "BACKTEST",
            "SHADOW",
            "PAPER_COMPARISON",
        ],
    })

    with pytest.raises(DecisionJournalError, match="todos los gates"):
        append_decision(path, result)

    assert not path.exists()


def test_legacy_journal_record_keeps_its_original_hash_valid(tmp_path):
    path = tmp_path / "legacy_journal.jsonl"

    legacy_decision = {
        "schema_version": 1.0,
        "action": "NO_CHANGE",
        "summary": "Decisión histórica.",
        "rationale": "Registro previo a PROPOSE_STRATEGY.",
        "confidence": 0.9,
        "evidence": [],
        "policy_changes": [],
        "required_validation": [],
    }

    record = {
        "journal_schema_version": 1,
        "sequence": 1,
        "recorded_at": "2026-12-08T10:00:00.000000Z",
        "previous_hash": "0" * 64,
        "response_id": "legacy-response",
        "model": "grok-test",
        "active_version": "baseline-v1",
        "activation_allowed": False,
        "decision": legacy_decision,
    }

    canonical = json.dumps(
        record,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")

    record["record_hash"] = hashlib.sha256(canonical).hexdigest()

    path.write_text(
        json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    result = verify_journal(path)

    assert result["valid"] is True
    assert result["record_count"] == 1
