import json

import pytest

from agents.llm.grok_director import GrokCycleDirector, GrokDirectorError


MINT = "So11111111111111111111111111111111111111112"


class FakeClient:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    def create_response(self, **kwargs):
        self.calls.append(kwargs)
        return {
            "id": "burst-response-001",
            "text": json.dumps(self.payload),
            "function_calls": [],
            "usage": {"input_tokens": 120, "output_tokens": 40},
        }


def payload(action="BUY", target=0.01):
    return {
        "action": action,
        "target_sol": target,
        "confidence": "high",
        "rationale": "Momentum and liquidity remain valid.",
        "invalidation": "Stop if liquidity or momentum deteriorates.",
    }


def make_director(tmp_path, client):
    return GrokCycleDirector(
        client=client,
        enabled=True,
        usage_path=tmp_path / "usage.json",
        history_path=tmp_path / "history.jsonl",
        output_path=tmp_path / "output.json",
        max_requests_per_day=20,
    )


def test_grok_returns_one_structured_burst_decision(tmp_path):
    client = FakeClient(payload())
    director = make_director(tmp_path, client)

    result = director.decide_burst_operation(
        "cycle-1", MINT,
        {"cash_sol": 0.2, "token_quantity": 0.0, "operation_count": 0},
    )

    assert result["status"] == "COMPLETED"
    assert result["action"] == "BUY"
    assert result["target_sol"] == pytest.approx(0.01)
    assert result["live_execution"] is False
    assert result["order_submitted"] is False
    assert client.calls[0]["reasoning_effort"] == "high"
    assert client.calls[0]["stream"] is True
    assert client.calls[0]["store"] is False
    assert client.calls[0]["response_format"]["name"] == "gat_grok_burst_operation"


@pytest.mark.parametrize("bad", [
    {"action": "BUY", "target_sol": 0, "confidence": "high",
     "rationale": "x", "invalidation": ""},
    {"action": "BUY", "target_sol": True, "confidence": "high",
     "rationale": "x", "invalidation": ""},
    {"action": "SHORT", "target_sol": None, "confidence": "high",
     "rationale": "x", "invalidation": ""},
    {"action": "HOLD", "target_sol": 0.1, "confidence": "high",
     "rationale": "x", "invalidation": ""},
])
def test_grok_invalid_burst_output_fails_closed(tmp_path, bad):
    director = make_director(tmp_path, FakeClient(bad))
    with pytest.raises(GrokDirectorError):
        director.decide_burst_operation(
            "cycle-1", MINT, {"cash_sol": 0.2}
        )


def test_grok_budget_exhaustion_fails_closed(tmp_path):
    director = GrokCycleDirector(
        client=FakeClient(payload()),
        enabled=True,
        usage_path=tmp_path / "usage.json",
        max_requests_per_day=1,
    )
    assert director.decide_burst_operation(
        "cycle-1", MINT, {"cash_sol": 0.2}
    )["status"] == "COMPLETED"
    with pytest.raises(GrokDirectorError, match="budget exhausted"):
        director.decide_burst_operation(
            "cycle-1", MINT, {"cash_sol": 0.2}
        )


def test_grok_rejects_invalid_mint_and_missing_context(tmp_path):
    director = make_director(tmp_path, FakeClient(payload()))
    with pytest.raises(GrokDirectorError, match="mint"):
        director.decide_burst_operation("cycle-1", "bad-mint", {})
    with pytest.raises(GrokDirectorError, match="context"):
        director.decide_burst_operation("cycle-1", MINT, None)
