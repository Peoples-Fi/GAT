import json

from config import settings
from ops import grok_preflight


def test_grok_preflight_blocks_without_key_and_makes_no_request(monkeypatch):
    monkeypatch.setattr(settings, "XAI_API_KEY", "")

    def forbidden_client(**kwargs):
        raise AssertionError("Grok client must not be created without a key")

    monkeypatch.setattr(grok_preflight, "XAIResponsesClient", forbidden_client)

    report = grok_preflight.run_preflight()

    assert report["status"] == "NOT_CONFIGURED"
    assert report["network_requests_made"] == 0
    assert report["tools_enabled"] is False
    assert report["store_responses"] is False


def test_grok_preflight_makes_exactly_one_non_stored_request_without_tools(
    monkeypatch,
):
    secret = "private-xai-secret"
    captured = {"constructor_calls": 0, "request_calls": 0}
    monkeypatch.setattr(settings, "XAI_API_KEY", secret)
    monkeypatch.setattr(settings, "XAI_MODEL", "grok-4.7")
    monkeypatch.setattr(settings, "GAT_LLM_TIMEOUT_SECONDS", 20.0)
    monkeypatch.setattr(settings, "GAT_LLM_MAX_OUTPUT_TOKENS", 256)

    class FakeClient:
        def __init__(self, **kwargs):
            captured["constructor_calls"] += 1
            captured["constructor"] = kwargs

        def create_response(self, prompt, **kwargs):
            captured["request_calls"] += 1
            captured["prompt"] = prompt
            captured["request"] = kwargs
            return {
                "id": "response-id",
                "model": "grok-4.7",
                "status": "completed",
                "text": "GAT connectivity confirmed.",
                "function_calls": [],
                "usage": {"input_tokens": 12, "output_tokens": 6},
            }

    monkeypatch.setattr(grok_preflight, "XAIResponsesClient", FakeClient)

    report = grok_preflight.run_preflight()

    assert report["status"] == "OK"
    assert report["network_requests_made"] == 1
    assert report["tools_enabled"] is False
    assert report["store_responses"] is False
    assert report["output_characters"] > 0
    assert captured["constructor_calls"] == 1
    assert captured["request_calls"] == 1
    assert captured["constructor"]["enabled"] is True
    assert captured["constructor"]["tools_enabled"] is False
    assert captured["constructor"]["store_responses"] is False
    assert captured["request"]["store"] is False
    assert "tools" not in captured["request"]
    assert secret not in json.dumps(report)
    assert secret not in json.dumps(captured["request"])


def test_grok_preflight_reports_only_exception_type(monkeypatch):
    monkeypatch.setattr(settings, "XAI_API_KEY", "private-xai-secret")

    class FailedClient:
        def __init__(self, **kwargs):
            pass

        def create_response(self, prompt, **kwargs):
            raise RuntimeError("request failed with private-xai-secret")

    monkeypatch.setattr(grok_preflight, "XAIResponsesClient", FailedClient)

    report = grok_preflight.run_preflight()

    assert report["status"] == "REQUEST_FAILED"
    assert report["error_type"] == "RuntimeError"
    assert "private-xai-secret" not in json.dumps(report)
