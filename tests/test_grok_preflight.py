from types import SimpleNamespace

import pytest

from ops import grok_preflight


def test_preflight_requires_all_grok_flags(monkeypatch):
    monkeypatch.setattr(grok_preflight.settings, "GAT_LLM_ENABLED", True)
    monkeypatch.setattr(grok_preflight.settings, "GAT_GROK_SCOUT_ENABLED", False)
    monkeypatch.setattr(grok_preflight.settings, "GAT_LLM_TOOLS_ENABLED", True)
    monkeypatch.setattr(grok_preflight.settings, "XAI_API_KEY", "configured")

    with pytest.raises(RuntimeError, match="GAT_GROK_SCOUT_ENABLED"):
        grok_preflight.run_preflight(client=object())


def test_preflight_validates_live_response_without_tools(monkeypatch):
    monkeypatch.setattr(grok_preflight.settings, "GAT_LLM_ENABLED", True)
    monkeypatch.setattr(grok_preflight.settings, "GAT_GROK_SCOUT_ENABLED", True)
    monkeypatch.setattr(grok_preflight.settings, "GAT_LLM_TOOLS_ENABLED", True)
    monkeypatch.setattr(grok_preflight.settings, "XAI_API_KEY", "configured")
    monkeypatch.setattr(grok_preflight.settings, "XAI_MODEL", "grok-test")

    class FakeClient:
        def __init__(self):
            self.kwargs = None

        def create_response(self, **kwargs):
            self.kwargs = kwargs
            return {"text": "GAT_XAI_READY"}

    client = FakeClient()
    result = grok_preflight.run_preflight(client=client)

    assert result["status"] == "CONNECTED"
    assert result["model"] == "grok-test"
    assert result["store"] is False
    assert result["tools_used"] is False
    assert client.kwargs["store"] is False
    assert client.kwargs["max_output_tokens"] == grok_preflight.settings.GAT_LLM_MAX_OUTPUT_TOKENS


def test_preflight_accepts_any_nonempty_completed_response(monkeypatch):
    monkeypatch.setattr(grok_preflight.settings, "GAT_LLM_ENABLED", True)
    monkeypatch.setattr(grok_preflight.settings, "GAT_GROK_SCOUT_ENABLED", True)
    monkeypatch.setattr(grok_preflight.settings, "GAT_LLM_TOOLS_ENABLED", True)
    monkeypatch.setattr(grok_preflight.settings, "XAI_API_KEY", "configured")

    class FakeClient:
        def create_response(self, **kwargs):
            return {
                "text": "He recibido la solicitud de diagnóstico.",
                "function_calls": [],
            }

    result = grok_preflight.run_preflight(client=FakeClient())
    assert result["status"] == "CONNECTED"


def test_preflight_rejects_empty_response_text(monkeypatch):
    monkeypatch.setattr(grok_preflight.settings, "GAT_LLM_ENABLED", True)
    monkeypatch.setattr(grok_preflight.settings, "GAT_GROK_SCOUT_ENABLED", True)
    monkeypatch.setattr(grok_preflight.settings, "GAT_LLM_TOOLS_ENABLED", True)
    monkeypatch.setattr(grok_preflight.settings, "XAI_API_KEY", "configured")

    class FakeClient:
        def create_response(self, **kwargs):
            return {"text": "   ", "function_calls": []}

    with pytest.raises(RuntimeError, match="texto vacío"):
        grok_preflight.run_preflight(client=FakeClient())


def test_preflight_rejects_unexpected_tool_calls(monkeypatch):
    monkeypatch.setattr(grok_preflight.settings, "GAT_LLM_ENABLED", True)
    monkeypatch.setattr(grok_preflight.settings, "GAT_GROK_SCOUT_ENABLED", True)
    monkeypatch.setattr(grok_preflight.settings, "GAT_LLM_TOOLS_ENABLED", True)
    monkeypatch.setattr(grok_preflight.settings, "XAI_API_KEY", "configured")

    class FakeClient:
        def create_response(self, **kwargs):
            return {
                "text": "Conectado.",
                "function_calls": [{"name": "unexpected"}],
            }

    with pytest.raises(RuntimeError, match="llamadas a herramientas"):
        grok_preflight.run_preflight(client=FakeClient())


def test_preflight_rejects_missing_api_key(monkeypatch):
    monkeypatch.setattr(grok_preflight.settings, "GAT_LLM_ENABLED", True)
    monkeypatch.setattr(grok_preflight.settings, "GAT_GROK_SCOUT_ENABLED", True)
    monkeypatch.setattr(grok_preflight.settings, "GAT_LLM_TOOLS_ENABLED", True)
    monkeypatch.setattr(grok_preflight.settings, "XAI_API_KEY", "")

    with pytest.raises(RuntimeError, match="XAI_API_KEY"):
        grok_preflight.run_preflight(client=SimpleNamespace())
