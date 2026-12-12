import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from agents.llm import grok_scout


MINT = "So11111111111111111111111111111111111111112"
X_URL = "https://x.com/example/status/123"
WEB_URL = "https://example.org/solana-token"


class FakeClient:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.calls = []

    def create_response(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.response


def make_response(
    *,
    source="x_search",
    mint=MINT,
    evidence_url=X_URL,
    citations=None,
    usage=None,
    text=None,
    function_calls=None,
):
    if text is None:
        text = json.dumps({
            "candidates": [{
                "mint": mint,
                "symbol": "SOLTEST",
                "name": "Solana Test Token",
                "summary": "Señal reciente de actividad.",
                "confidence": "medium",
                "evidence_urls": [evidence_url],
            }]
        })

    if usage is None:
        usage = {
            "input_tokens": 100,
            "output_tokens": 50,
            "server_side_tool_usage_details": (
                {
                    "x_search_calls": 1,
                    "x_posts_fetched": 20,
                    "x_users_fetched": 2,
                }
                if source == "x_search"
                else {"web_search_calls": 1}
            ),
        }

    if citations is None:
        citations = [evidence_url]

    return {
        "id": "resp_test",
        "text": text,
        "function_calls": function_calls or [],
        "usage": usage,
        "raw": {"citations": citations, "output": []},
    }


@pytest.fixture
def config(monkeypatch):
    monkeypatch.setattr(
        grok_scout.settings, "GAT_LLM_ENABLED", True
    )
    monkeypatch.setattr(
        grok_scout.settings, "XAI_API_KEY", "test-secret"
    )


def test_grok_scout_disabled_never_calls_client(tmp_path):
    client = FakeClient()
    scout = grok_scout.GrokScout(
        client=client,
        enabled=False,
        usage_path=tmp_path / "usage.json",
    )

    result = scout.discover()

    assert result["status"] == "DISABLED"
    assert client.calls == []
    assert not (tmp_path / "usage.json").exists()


def test_x_search_returns_only_cited_valid_mints(tmp_path, config):
    client = FakeClient(
        response=make_response()
    )
    path = tmp_path / "usage.json"
    scout = grok_scout.GrokScout(
        client=client,
        enabled=True,
        source="x_search",
        usage_path=path,
    )

    result = scout.discover(
        now=datetime(2026, 12, 10, 12, tzinfo=timezone.utc)
    )

    assert result["status"] == "COMPLETED"
    assert result["candidates"][0]["mint"] == MINT
    assert result["candidates"][0]["sources"] == ["GROK_X_SEARCH"]

    call = client.calls[0]
    assert "narrativas emergentes" in call["input"].lower()
    assert "diversidad de autores/fuentes" in call["input"].lower()
    assert "launchpads" in call["input"].lower()
    assert "mint" in call["input"].lower()
    assert "Fecha UTC de referencia: 2026-12-10" in call["input"]
    assert call["max_turns"] == 1
    assert call["parallel_tool_calls"] is False
    assert call["store"] is False
    assert call["tools"][0]["type"] == "x_search"
    assert call["tools"][0]["enable_image_understanding"] is False
    assert call["tools"][0]["enable_video_understanding"] is False

    assert result["usage"]["x_posts_fetched"] == 20
    assert result["usage"]["x_users_fetched"] == 2
    assert result["usage"]["tool_cost_estimate_usd"] == pytest.approx(0.12)
    assert result["usage"]["tool_cost_estimate_excludes_model_tokens"] is True

    state = json.loads(path.read_text(encoding="utf-8"))
    assert state["days"]["2026-12-10"]["requests"] == 1
    assert state["days"]["2026-12-10"]["last_status"] == "COMPLETED"


def test_one_request_per_utc_day_is_enforced(tmp_path, config):
    client = FakeClient(response=make_response())
    scout = grok_scout.GrokScout(
        client=client,
        enabled=True,
        usage_path=tmp_path / "usage.json",
    )
    now = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)

    first = scout.discover(now=now)
    second = scout.discover(now=now)

    assert first["status"] == "COMPLETED"
    assert second["status"] == "DAILY_BUDGET_EXHAUSTED"
    assert len(client.calls) == 1


def test_daily_budget_resets_on_next_utc_day(tmp_path, config):
    client = FakeClient(response=make_response())
    scout = grok_scout.GrokScout(
        client=client,
        enabled=True,
        usage_path=tmp_path / "usage.json",
    )

    first = scout.discover(
        now=datetime(2026, 12, 10, 23, 59, tzinfo=timezone.utc)
    )
    second = scout.discover(
        now=datetime(2026, 12, 11, 0, 1, tzinfo=timezone.utc)
    )

    assert first["status"] == "COMPLETED"
    assert second["status"] == "COMPLETED"
    assert len(client.calls) == 2


def test_web_search_uses_one_web_tool_and_tracks_cost(tmp_path, config):
    response = make_response(
        source="web_search",
        evidence_url=WEB_URL,
    )
    client = FakeClient(response=response)
    scout = grok_scout.GrokScout(
        client=client,
        enabled=True,
        source="web_search",
        usage_path=tmp_path / "usage.json",
    )

    result = scout.discover(
        now=datetime(2026, 12, 10, 12, tzinfo=timezone.utc)
    )

    assert result["status"] == "COMPLETED"
    assert result["candidates"][0]["sources"] == ["GROK_WEB_SEARCH"]
    assert client.calls[0]["tools"] == [{"type": "web_search"}]
    assert result["usage"]["web_search_calls"] == 1
    assert result["usage"]["tool_cost_estimate_usd"] == pytest.approx(0.005)


def test_uncited_candidate_is_rejected(tmp_path, config):
    client = FakeClient(
        response=make_response(
            citations=["https://x.com/other/status/99"],
            evidence_url=X_URL,
        )
    )
    scout = grok_scout.GrokScout(
        client=client,
        enabled=True,
        usage_path=tmp_path / "usage.json",
    )

    result = scout.discover(
        now=datetime(2026, 12, 10, 12, tzinfo=timezone.utc)
    )

    assert result["status"] == "COMPLETED"
    assert result["candidates"] == []


def test_invalid_mint_is_rejected(tmp_path, config):
    client = FakeClient(
        response=make_response(mint="not-a-solana-address")
    )
    scout = grok_scout.GrokScout(
        client=client,
        enabled=True,
        usage_path=tmp_path / "usage.json",
    )

    result = scout.discover(
        now=datetime(2026, 12, 10, 12, tzinfo=timezone.utc)
    )

    assert result["candidates"] == []


def test_x_search_rejects_non_x_citations(tmp_path, config):
    client = FakeClient(
        response=make_response(
            evidence_url=WEB_URL,
            citations=[WEB_URL],
        )
    )
    scout = grok_scout.GrokScout(
        client=client,
        enabled=True,
        source="x_search",
        usage_path=tmp_path / "usage.json",
    )

    result = scout.discover(
        now=datetime(2026, 12, 10, 12, tzinfo=timezone.utc)
    )

    assert result["candidates"] == []


def test_missing_usage_fails_closed_and_consumes_daily_slot(
    tmp_path, config
):
    response = make_response(usage={})
    client = FakeClient(response=response)
    scout = grok_scout.GrokScout(
        client=client,
        enabled=True,
        usage_path=tmp_path / "usage.json",
    )
    now = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)

    first = scout.discover(now=now)
    second = scout.discover(now=now)

    assert first["status"] == "USAGE_UNAVAILABLE"
    assert first["candidates"] == []
    assert second["status"] == "DAILY_BUDGET_EXHAUSTED"
    assert len(client.calls) == 1


def test_request_error_still_consumes_daily_slot(tmp_path, config):
    client = FakeClient(error=TimeoutError("simulated"))
    scout = grok_scout.GrokScout(
        client=client,
        enabled=True,
        usage_path=tmp_path / "usage.json",
    )
    now = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)

    first = scout.discover(now=now)
    second = scout.discover(now=now)

    assert first["status"] == "REQUEST_ERROR"
    assert first["error_type"] == "TimeoutError"
    assert second["status"] == "DAILY_BUDGET_EXHAUSTED"
    assert len(client.calls) == 1


def test_unexpected_function_calls_are_rejected(tmp_path, config):
    client = FakeClient(
        response=make_response(
            function_calls=[{
                "name": "local_action",
                "arguments": {},
            }]
        )
    )
    scout = grok_scout.GrokScout(
        client=client,
        enabled=True,
        usage_path=tmp_path / "usage.json",
    )

    result = scout.discover(
        now=datetime(2026, 12, 10, 12, tzinfo=timezone.utc)
    )

    assert result["status"] == "UNEXPECTED_FUNCTION_CALL"
    assert result["candidates"] == []


def test_invalid_source_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="source"):
        grok_scout.GrokScout(
            enabled=True,
            source="unknown",
            usage_path=tmp_path / "usage.json",
        )


def test_corrupt_budget_file_fails_closed(tmp_path, config):
    path = tmp_path / "usage.json"
    path.write_text("{broken", encoding="utf-8")

    client = FakeClient(response=make_response())
    scout = grok_scout.GrokScout(
        client=client,
        enabled=True,
        usage_path=path,
    )

    with pytest.raises(grok_scout.GrokScoutError):
        scout.discover(
            now=datetime(2026, 12, 10, 12, tzinfo=timezone.utc)
        )

    assert client.calls == []
