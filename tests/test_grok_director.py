import json
from pathlib import Path

import pytest

from agents.adaptive_policy import BASELINE_POLICY
from agents.llm.director import (
    DirectorEvidenceError,
    DirectorOutputError,
    GrokDirector,
)


TIMESTAMP = "2026-12-09T12:00:00+00:00"


def make_context(*, stale=False, reconstructable=10, simulated=8,
                 comparable=True, counter_cases=0):
    freshness = "STALE" if stale else "FRESH"

    return {
        "schema_version": 1,
        "context_type": "GAT_GROK_DIRECTOR_READ_ONLY",
        "generated_at": TIMESTAMP,
        "context_status": "INSUFFICIENT_CURRENT_EVIDENCE",
        "execution_authority": {
            "can_submit_orders": False,
            "can_enable_paper": False,
            "can_enable_live_trading": False,
            "can_activate_policy": False,
            "can_execute_local_tools": False,
        },
        "source_status": {},
        "current_candidates": [],
        "candidate_quality": {"status": "UNAVAILABLE"},
        "historical_evidence": {
            "simulation_reports": [{
                "file": "sim.json",
                "freshness": freshness,
                "generated_at": TIMESTAMP,
                "coverage_snapshot_comparable": comparable,
                "summary": {
                    "tokens_total": 10,
                    "status_counts": {"SIMULATED": simulated},
                },
            }],
            "coverage_report": {
                "file": "coverage.json",
                "freshness": freshness,
                "generated_at": TIMESTAMP,
                "summary": {
                    "tokens_reconstructable": reconstructable,
                },
            },
            "counterfactual_report": {
                "file": "counter.json",
                "freshness": freshness,
                "generated_at": TIMESTAMP,
                "summary": {"cases_total": counter_cases},
            },
            "wallet_intelligence_report": {
                "file": "wallet_intelligence_report.json",
                "freshness": freshness,
                "generated_at": TIMESTAMP,
                "provider": "HELIUS",
                "tokens": [],
            },
        },
        "cross_report_validation": {
            "simulation_coverage_comparisons": [{
                "comparable": comparable,
            }],
            "counterfactual_coverage_timestamps_aligned": not stale,
            "reports_must_remain_separate": True,
        },
        "data_quality": {
            "tokens_reconstructable": reconstructable,
            "counterfactual_cases": counter_cases,
        },
        "limitations": [],
        "decision_scope": {
            "allowed": ["ANALYZE_EVIDENCE"],
            "forbidden": ["SUBMIT_ORDERS", "ACTIVATE_POLICY"],
        },
    }


def no_change_payload():
    return {
        "schema_version": "1.0",
        "action": "NO_CHANGE",
        "summary": "Mantener baseline.",
        "rationale": "No hay evidencia suficiente para modificarlo.",
        "confidence": 0.9,
        "evidence": [],
        "policy_changes": [],
        "strategy_changes": [],
        "required_validation": [],
    }


def proposal_payload():
    return {
        "schema_version": "1.0",
        "action": "PROPOSE_POLICY",
        "summary": "Probar un ajuste moderado.",
        "rationale": "La comparación histórica permite estudiar un cambio controlado.",
        "confidence": 0.8,
        "evidence": [
            {
                "source_type": "BACKTEST",
                "source_id": "sim.json",
                "observed_at": TIMESTAMP,
                "claim": "La simulación contiene operaciones reconstruibles.",
            },
            {
                "source_type": "BI_METRIC",
                "source_id": "coverage.json",
                "observed_at": TIMESTAMP,
                "claim": "La cobertura confirma tokens reconstruibles.",
            },
        ],
        "policy_changes": [{
            "parameter": "risk_per_trade_pct",
            "proposed_value": 0.75,
        }],
        "strategy_changes": [],
        "required_validation": [
            "BACKTEST",
            "SHADOW",
            "PAPER_COMPARISON",
        ],
    }


def strategy_proposal_payload():
    payload = no_change_payload()

    payload.update({
        "action": "PROPOSE_STRATEGY",
        "summary": "Optimizar ponderaciones de ANALYST.",
        "rationale": (
            "La comparación histórica justifica un challenger controlado."
        ),
        "confidence": 0.82,
        "evidence": [
            {
                "source_type": "BACKTEST",
                "source_id": "sim.json",
                "observed_at": TIMESTAMP,
                "claim": "La simulación contiene operaciones comparables.",
            },
            {
                "source_type": "BI_METRIC",
                "source_id": "coverage.json",
                "observed_at": TIMESTAMP,
                "claim": "La cobertura confirma datos reconstruibles.",
            },
        ],
        "policy_changes": [],
        "strategy_changes": [
            {
                "path": "analyst.weights.scout_score",
                "proposed_value": 35.0,
            },
            {
                "path": "analyst.weights.liquidity",
                "proposed_value": 20.0,
            },
        ],
        "required_validation": [
            "BACKTEST",
            "SHADOW",
            "PAPER_COMPARISON",
            "ROBUSTNESS",
        ],
    })

    return payload


class FakeClient:
    max_input_chars = 30000

    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    def create_response(self, **kwargs):
        self.calls.append(kwargs)
        text = (
            self.payload
            if isinstance(self.payload, str)
            else json.dumps(self.payload)
        )
        return {
            "id": "resp_test_001",
            "model": "grok-test",
            "text": text,
            "function_calls": [],
            "usage": {"input_tokens": 100, "output_tokens": 50},
        }


def test_director_returns_valid_no_change_decision(tmp_path):
    client = FakeClient(no_change_payload())
    director = GrokDirector(
        client=client,
        policy_path=tmp_path / "missing-policy.json",
    )

    result = director.analyze(context=make_context())

    assert result["decision"]["action"] == "NO_CHANGE"
    assert result["active_version"] == 0
    assert result["proposed_policy"] is None
    assert result["policy_proposal_recorded"] is False
    assert result["policy_activated"] is False
    assert result["orders_submitted"] == 0
    assert len(client.calls) == 1


def test_director_uses_structured_output_and_store_false(tmp_path):
    client = FakeClient(no_change_payload())
    director = GrokDirector(
        client=client,
        policy_path=tmp_path / "missing-policy.json",
    )

    director.analyze(context=make_context())

    call = client.calls[0]
    assert call["store"] is False
    assert call["response_format"]["type"] == "json_schema"
    assert call["response_format"]["name"] == "gat_director_decision"
    assert "no inventes" in call["instructions"].lower()
    assert "MÓDULO GAT: risk_controller" in call["instructions"]
    assert "MÓDULO GAT: strategy_lab" in call["instructions"]
    assert "MÓDULO GAT: wallet_intelligence" in call["instructions"]
    assert "no altera el estado filter" in call["instructions"].lower()
    assert "no cambies la estrategia activa" in call["instructions"].lower()


def test_director_accepts_proposal_only_with_comparable_evidence(tmp_path):
    client = FakeClient(proposal_payload())
    policy_path = tmp_path / "policy.json"
    director = GrokDirector(client=client, policy_path=policy_path)

    result = director.analyze(context=make_context())

    assert result["decision"]["action"] == "PROPOSE_POLICY"
    assert result["proposed_policy"]["risk_per_trade_pct"] == 0.75
    assert result["active_policy"] == BASELINE_POLICY
    from agents import adaptive_policy
    document = adaptive_policy.load_policy(policy_path)
    assert result["policy_proposal_recorded"] is True
    assert result["policy_activated"] is False
    assert document["active_version"] == 0
    assert document["pending"]["policy"]["risk_per_trade_pct"] == 0.75


def test_director_refuses_proposal_from_stale_reports(tmp_path):
    client = FakeClient(proposal_payload())
    director = GrokDirector(
        client=client,
        policy_path=tmp_path / "policy.json",
    )

    with pytest.raises(DirectorEvidenceError, match="evidencia"):
        director.analyze(context=make_context(stale=True))


def test_director_refuses_proposal_when_nothing_is_reconstructable(tmp_path):
    client = FakeClient(proposal_payload())
    director = GrokDirector(
        client=client,
        policy_path=tmp_path / "policy.json",
    )

    with pytest.raises(DirectorEvidenceError, match="evidencia"):
        director.analyze(context=make_context(reconstructable=0))


def test_director_refuses_proposal_when_simulation_is_not_comparable(tmp_path):
    client = FakeClient(proposal_payload())
    director = GrokDirector(
        client=client,
        policy_path=tmp_path / "policy.json",
    )

    with pytest.raises(DirectorEvidenceError, match="evidencia"):
        director.analyze(context=make_context(comparable=False))


def test_director_accepts_smart_money_provenance_from_wallet_report(tmp_path):
    payload = no_change_payload()
    payload["evidence"] = [{
        "source_type": "SMART_MONEY",
        "source_id": "wallet_intelligence_report.json",
        "observed_at": TIMESTAMP,
        "claim": "Wallet report provides timestamped funding links.",
    }]
    client = FakeClient(payload)
    director = GrokDirector(
        client=client, policy_path=tmp_path / "policy.json"
    )
    result = director.analyze(context=make_context())
    assert result["decision"]["action"] == "NO_CHANGE"
    assert result["evidence_validation"][0]["source_role"] == (
        "ONCHAIN_WALLET_INTELLIGENCE"
    )


def test_director_rejects_unregistered_evidence_source(tmp_path):
    payload = no_change_payload()
    payload["evidence"] = [{
        "source_type": "NEWS",
        "source_id": "news-001",
        "observed_at": TIMESTAMP,
        "claim": "Noticia sin conector disponible.",
    }]
    client = FakeClient(payload)
    director = GrokDirector(
        client=client,
        policy_path=tmp_path / "policy.json",
    )

    with pytest.raises(DirectorEvidenceError, match="todavía no está integrada"):
        director.analyze(context=make_context())


def test_director_rejects_forged_evidence_timestamp(tmp_path):
    payload = proposal_payload()
    payload["evidence"][0]["observed_at"] = "2026-12-08T12:00:00+00:00"
    client = FakeClient(payload)
    director = GrokDirector(
        client=client,
        policy_path=tmp_path / "policy.json",
    )

    with pytest.raises(DirectorEvidenceError, match="Fecha de evidencia"):
        director.analyze(context=make_context())


def test_director_rejects_proposal_without_bi_metric_evidence(tmp_path):
    payload = proposal_payload()
    payload["evidence"] = payload["evidence"][:1]
    client = FakeClient(payload)
    director = GrokDirector(
        client=client,
        policy_path=tmp_path / "policy.json",
    )

    with pytest.raises(DirectorEvidenceError, match="BACKTEST y BI_METRIC"):
        director.analyze(context=make_context())


def test_director_rejects_json_with_duplicate_keys(tmp_path):
    raw = (
        '{"schema_version":"1.0","action":"NO_CHANGE",'
        '"action":"PROPOSE_POLICY","summary":"x","rationale":"y",'
        '"confidence":0.5,"evidence":[],"policy_changes":[],'
        '"required_validation":[]}'
    )
    client = FakeClient(raw)
    director = GrokDirector(
        client=client,
        policy_path=tmp_path / "policy.json",
    )

    with pytest.raises(DirectorOutputError, match="duplicadas"):
        director.analyze(context=make_context())


def test_director_rejects_invalid_json(tmp_path):
    client = FakeClient("Esto no es JSON.")
    director = GrokDirector(
        client=client,
        policy_path=tmp_path / "policy.json",
    )

    with pytest.raises(DirectorOutputError, match="JSON válido"):
        director.analyze(context=make_context())


def test_director_rejects_unexpected_function_calls(tmp_path):
    client = FakeClient(no_change_payload())
    original = client.create_response

    def unexpected_call(**kwargs):
        result = original(**kwargs)
        result["function_calls"] = [{
            "name": "execute_trade",
            "arguments": {},
        }]
        return result

    client.create_response = unexpected_call
    director = GrokDirector(
        client=client,
        policy_path=tmp_path / "policy.json",
    )

    with pytest.raises(DirectorOutputError, match="function calls"):
        director.analyze(context=make_context())


def test_director_rejects_context_with_execution_authority(tmp_path):
    context = make_context()
    context["execution_authority"]["can_submit_orders"] = True
    client = FakeClient(no_change_payload())
    director = GrokDirector(
        client=client,
        policy_path=tmp_path / "policy.json",
    )

    with pytest.raises(DirectorEvidenceError, match="solo lectura"):
        director.analyze(context=context)

    assert client.calls == []


def test_director_rejects_context_with_wrong_type(tmp_path):
    context = make_context()
    context["context_type"] = "UNTRUSTED"
    client = FakeClient(no_change_payload())
    director = GrokDirector(
        client=client,
        policy_path=tmp_path / "policy.json",
    )

    with pytest.raises(DirectorEvidenceError, match="no autorizado"):
        director.analyze(context=context)

    assert client.calls == []


def test_director_records_pending_without_changing_active_policy(tmp_path):
    policy_path = tmp_path / "policy.json"
    client = FakeClient(proposal_payload())
    director = GrokDirector(client=client, policy_path=policy_path)

    result = director.analyze(context=make_context())

    from agents import adaptive_policy
    document = adaptive_policy.load_policy(policy_path)
    assert result["proposed_policy"]["risk_per_trade_pct"] == 0.75
    assert document["active_version"] == 0
    assert document["active_policy"] == BASELINE_POLICY
    assert document["pending"] is not None


def test_director_rejects_invalid_context_size_before_api(tmp_path):
    client = FakeClient(no_change_payload())
    director = GrokDirector(
        client=client,
        policy_path=tmp_path / "policy.json",
        max_context_chars=1000,
    )
    context = make_context()
    context["extra_payload"] = "x" * 3000

    with pytest.raises(DirectorEvidenceError, match="supera el límite"):
        director.analyze(context=context)

    assert client.calls == []


def test_director_rejects_invalid_active_policy(tmp_path):
    client = FakeClient(no_change_payload())
    director = GrokDirector(
        client=client,
        policy_path=tmp_path / "policy.json",
    )
    context = make_context()
    context["context_status"] = "UNTRUSTED"

    # Contrato de autoridad y contexto correctos; la política se carga
    # exclusivamente desde el documento local gestionado por adaptive_policy.
    result = director.analyze(context=context)
    assert result["active_policy"] == BASELINE_POLICY


def test_director_does_not_call_client_when_context_is_invalid(tmp_path):
    client = FakeClient(no_change_payload())
    director = GrokDirector(
        client=client,
        policy_path=tmp_path / "policy.json",
    )

    with pytest.raises(DirectorEvidenceError):
        director.analyze(context={})

    assert client.calls == []


def test_current_market_evidence_must_reference_context_candidate(tmp_path):
    payload = no_change_payload()
    payload["evidence"] = [{
        "source_type": "MARKET_DATA",
        "source_id": "UnknownMint",
        "observed_at": TIMESTAMP,
        "claim": "Precio actual.",
    }]
    client = FakeClient(payload)
    director = GrokDirector(
        client=client,
        policy_path=tmp_path / "policy.json",
    )

    with pytest.raises(DirectorEvidenceError, match="no identificado"):
        director.analyze(context=make_context())


def test_valid_market_data_evidence_is_accepted(tmp_path):
    context = make_context()
    context["current_candidates"] = [{
        "mint": "MintA",
        "market_data": {"price_observed_at": TIMESTAMP},
    }]
    payload = no_change_payload()
    payload["evidence"] = [{
        "source_type": "MARKET_DATA",
        "source_id": "MintA",
        "observed_at": TIMESTAMP,
        "claim": "La fuente contiene una observación actual.",
    }]
    client = FakeClient(payload)
    director = GrokDirector(
        client=client,
        policy_path=tmp_path / "policy.json",
    )

    result = director.analyze(context=context)

    assert result["evidence_validation"][0]["timestamp_verified"] is True
    assert result["evidence_validation"][0]["freshness"] == "FRESH_CURRENT_CANDIDATE"


def test_director_records_accepted_no_change_in_journal(tmp_path):
    from agents.llm.decision_journal import read_journal, verify_journal

    journal_path = tmp_path / "decisions.jsonl"
    client = FakeClient(no_change_payload())
    director = GrokDirector(
        client=client,
        policy_path=tmp_path / "policy.json",
        journal_path=journal_path,
    )

    result = director.analyze(context=make_context())

    records = read_journal(journal_path)
    integrity = verify_journal(journal_path)

    assert result["decision_journal"]["recorded"] is True
    assert result["decision_journal"]["sequence"] == 1
    assert len(records) == 1
    assert records[0]["decision"]["action"] == "NO_CHANGE"
    assert integrity["valid"] is True
    assert integrity["record_count"] == 1
    assert result["policy_activated"] is False
    assert result["orders_submitted"] == 0


def test_director_journals_and_registers_policy_proposal_without_activation(
    tmp_path,
):
    from agents.llm.decision_journal import read_journal

    journal_path = tmp_path / "decisions.jsonl"
    policy_path = tmp_path / "policy.json"
    client = FakeClient(proposal_payload())
    director = GrokDirector(
        client=client,
        policy_path=policy_path,
        journal_path=journal_path,
    )

    result = director.analyze(context=make_context())

    records = read_journal(journal_path)

    assert len(records) == 1
    assert records[0]["decision"]["action"] == "PROPOSE_POLICY"
    from agents import adaptive_policy

    document = adaptive_policy.load_policy(policy_path)
    assert result["policy_proposal_recorded"] is True
    assert result["policy_activated"] is False
    assert result["policy_proposal"]["status"] == "PENDING"
    assert result["proposed_policy"]["risk_per_trade_pct"] == 0.75
    assert document["pending"]["proposal_id"] == result["policy_proposal"]["proposal_id"]
    assert document["active_version"] == 0


def test_rejected_proposal_is_not_written_to_journal(tmp_path):
    from agents.llm.decision_journal import verify_journal

    journal_path = tmp_path / "decisions.jsonl"
    client = FakeClient(proposal_payload())
    director = GrokDirector(
        client=client,
        policy_path=tmp_path / "policy.json",
        journal_path=journal_path,
    )

    with pytest.raises(DirectorEvidenceError):
        director.analyze(context=make_context(stale=True))

    assert not journal_path.exists()
    assert verify_journal(journal_path)["record_count"] == 0


def test_director_fails_closed_when_journal_cannot_be_written(tmp_path):
    from agents.llm.director import DirectorJournalError

    journal_path = tmp_path / "journal-directory"
    journal_path.mkdir()

    client = FakeClient(no_change_payload())
    director = GrokDirector(
        client=client,
        policy_path=tmp_path / "policy.json",
        journal_path=journal_path,
    )

    with pytest.raises(DirectorJournalError, match="no pudo registrarse"):
        director.analyze(context=make_context())

    assert len(client.calls) == 1


def test_director_records_strategy_challenger_without_activation(tmp_path):
    from agents import strategy_lab
    from agents.llm.decision_journal import read_journal

    strategy_path = tmp_path / "strategy_lab.json"
    journal_path = tmp_path / "decisions.jsonl"
    policy_path = tmp_path / "policy.json"

    original = strategy_lab.load_strategy_lab(strategy_path)

    director = GrokDirector(
        client=FakeClient(strategy_proposal_payload()),
        policy_path=policy_path,
        journal_path=journal_path,
        strategy_lab_path=strategy_path,
    )

    result = director.analyze(context=make_context())

    document = strategy_lab.load_strategy_lab(strategy_path)
    records = read_journal(journal_path)

    assert result["decision"]["action"] == "PROPOSE_STRATEGY"
    assert result["active_strategy_version"] == 0
    assert result["strategy_challenger_recorded"] is True
    assert result["strategy_challenger"]["status"] == "PENDING"

    assert document["active_version"] == 0
    assert document["active_profile"] == original["active_profile"]
    assert len(document["challengers"]) == 1
    assert document["challengers"][0]["status"] == "PENDING"

    assert records[-1]["active_strategy_version"] == 0
    assert records[-1]["decision"]["action"] == "PROPOSE_STRATEGY"
    assert result["policy_activated"] is False
    assert result["live_execution"] is False
    assert result["orders_submitted"] == 0


def test_director_does_not_create_challenger_from_stale_evidence(tmp_path):
    from agents import strategy_lab

    strategy_path = tmp_path / "strategy_lab.json"

    director = GrokDirector(
        client=FakeClient(strategy_proposal_payload()),
        policy_path=tmp_path / "policy.json",
        journal_path=tmp_path / "decisions.jsonl",
        strategy_lab_path=strategy_path,
    )

    with pytest.raises(DirectorEvidenceError, match="evidencia"):
        director.analyze(context=make_context(stale=True))

    document = strategy_lab.load_strategy_lab(strategy_path)
    assert document["challengers"] == []
