import json

import pytest
import requests

from agents.llm.xai_client import (
    XAIAPIError,
    XAIClientDisabled,
    XAIConfigurationError,
    XAIRequestError,
    XAIResponseError,
    XAIResponsesClient,
    build_json_schema_format,
)


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self.payload = payload
        self.status_code = status_code

    def json(self):
        return self.payload


class FakeStreamingResponse:
    def __init__(self, events, status_code=200, error_payload=None):
        self.events = events
        self.status_code = status_code
        self.error_payload = error_payload or {}
        self.closed = False

    def iter_lines(self, decode_unicode=True):
        for event in self.events:
            yield "event: " + event.get("type", "message")
            yield "data: " + json.dumps(event)
            yield ""

    def json(self):
        return self.error_payload

    def close(self):
        self.closed = True


class FakeSession:
    def __init__(self, response=None):
        self.response = response or FakeResponse({
            "id": "resp_test_001",
            "model": "grok-4.7",
            "status": "completed",
            "output": [{
                "type": "message",
                "content": [{"type": "output_text", "text": "GAT listo."}],
            }],
            "usage": {"input_tokens": 20, "output_tokens": 10},
        })
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append({"url": url, **kwargs})
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


def make_client(session=None, **overrides):
    config = {
        "enabled": True,
        "api_key": "test-secret",
        "base_url": "https://api.x.ai/v1",
        "model": "grok-4.7",
        "timeout_seconds": 5,
        "max_output_tokens": 900,
        "max_input_chars": 4000,
        "tools_enabled": True,
        "max_tool_calls": 2,
        "store_responses": False,
        "session": session or FakeSession(),
    }
    config.update(overrides)
    return XAIResponsesClient(**config)


def test_client_disabled_by_default_configuration(monkeypatch):
    monkeypatch.setattr("agents.llm.xai_client.settings.GAT_LLM_ENABLED", False)
    client = XAIResponsesClient(api_key="test-secret", session=FakeSession())

    with pytest.raises(XAIClientDisabled):
        client.create_response("Analiza GAT.")


def test_missing_api_key_fails_before_network_request():
    session = FakeSession()
    client = make_client(session=session, api_key="")

    with pytest.raises(XAIConfigurationError, match="XAI_API_KEY"):
        client.create_response("Analiza GAT.")

    assert session.calls == []


def test_create_response_uses_responses_endpoint_and_extracts_text():
    session = FakeSession()
    client = make_client(session=session)

    result = client.create_response(
        "Evalúa el estado de PAPER.",
        instructions="Eres el Grok Director de GAT.",
    )

    call = session.calls[0]
    assert call["url"] == "https://api.x.ai/v1/responses"
    assert call["headers"]["Authorization"] == "Bearer test-secret"
    assert call["json"]["model"] == "grok-4.7"
    assert call["json"]["store"] is False
    assert call["json"]["max_output_tokens"] == 900
    assert call["json"]["instructions"] == "Eres el Grok Director de GAT."
    assert result["id"] == "resp_test_001"
    assert result["text"] == "GAT listo."
    assert result["usage"]["input_tokens"] == 20


def test_streaming_response_waits_for_completed_event_and_preserves_full_payload():
    final_response = {
        "id": "resp_stream_001",
        "model": "grok-4.7",
        "status": "completed",
        "output": [{
            "type": "message",
            "content": [{
                "type": "output_text",
                "text": "Grok Director completó el análisis.",
                "annotations": [],
            }],
        }],
        "usage": {"input_tokens": 120, "output_tokens": 45},
    }
    session = FakeSession(response=FakeStreamingResponse([
        {"type": "response.created", "response": {"status": "in_progress"}},
        {"type": "response.output_text.delta", "delta": "Grok Director"},
        {"type": "response.completed", "response": final_response},
    ]))
    client = make_client(session=session)

    result = client.create_response(
        "Analiza candidatos.",
        tools=[{"type": "web_search"}],
        max_turns=1,
        parallel_tool_calls=False,
        stream=True,
        reasoning_effort="high",
    )

    call = session.calls[0]
    assert call["stream"] is True
    assert call["json"]["stream"] is True
    assert call["json"]["reasoning"] == {"effort": "high"}
    assert result["id"] == "resp_stream_001"
    assert result["status"] == "completed"
    assert result["text"] == "Grok Director completó el análisis."
    assert result["usage"]["input_tokens"] == 120
    assert result["raw"] == final_response
    assert session.response.closed is True


def test_streaming_incomplete_response_fails_closed():
    session = FakeSession(response=FakeStreamingResponse([
        {
            "type": "response.incomplete",
            "response": {"status": "incomplete"},
        },
    ]))
    client = make_client(session=session)

    with pytest.raises(XAIResponseError, match="no completada"):
        client.create_response("Analiza.", stream=True)

    assert session.response.closed is True


def test_stream_ending_without_completed_event_fails_closed():
    session = FakeSession(response=FakeStreamingResponse([
        {"type": "response.created", "response": {"status": "in_progress"}},
        {"type": "response.output_text.delta", "delta": "parcial"},
    ]))
    client = make_client(session=session)

    with pytest.raises(XAIResponseError, match="sin response.completed"):
        client.create_response("Analiza.", stream=True)

    assert session.response.closed is True


def test_stream_timeout_is_not_retried():
    class TimeoutStream(FakeStreamingResponse):
        def iter_lines(self, decode_unicode=True):
            yield "event: response.created"
            yield 'data: {"type":"response.created"}'
            raise requests.Timeout("read timeout")

    session = FakeSession(response=TimeoutStream([]))
    client = make_client(session=session)

    with pytest.raises(XAIRequestError, match="No se reintentó"):
        client.create_response("Analiza.", stream=True)

    assert len(session.calls) == 1
    assert session.response.closed is True


@pytest.mark.parametrize("reasoning_effort", ["none", "maximum", ""])
def test_invalid_reasoning_effort_is_rejected_before_network(reasoning_effort):
    session = FakeSession()
    client = make_client(session=session)

    with pytest.raises(ValueError, match="reasoning_effort"):
        client.create_response(
            "Analiza.",
            reasoning_effort=reasoning_effort,
        )

    assert session.calls == []


def test_input_length_is_checked_before_network_request():
    session = FakeSession()
    client = make_client(session=session, max_input_chars=10)

    with pytest.raises(ValueError, match="supera el límite"):
        client.create_response("Este mensaje supera el límite.")

    assert session.calls == []


def test_output_tokens_cannot_exceed_configured_cap():
    session = FakeSession()
    client = make_client(session=session, max_output_tokens=500)

    with pytest.raises(ValueError, match="max_output_tokens"):
        client.create_response("Prueba", max_output_tokens=501)

    assert session.calls == []


def test_tools_are_disabled_when_not_explicitly_enabled():
    session = FakeSession()
    client = make_client(session=session, tools_enabled=False)

    with pytest.raises(XAIConfigurationError, match="desactivadas"):
        client.create_response(
            "Consulta",
            tools=[{"type": "web_search"}],
        )

    assert session.calls == []


def test_function_calls_are_returned_but_never_executed():
    response = FakeResponse({
        "id": "resp_function_001",
        "model": "grok-4.7",
        "status": "completed",
        "output": [{
            "type": "function_call",
            "call_id": "call_001",
            "name": "get_market_snapshot",
            "arguments": '{"mint":"MintA"}',
        }],
        "usage": {"input_tokens": 30, "output_tokens": 15},
    })
    session = FakeSession(response=response)
    client = make_client(session=session)

    tool = {
        "type": "function",
        "name": "get_market_snapshot",
        "description": "Obtiene una instantánea de mercado.",
        "parameters": {
            "type": "object",
            "properties": {"mint": {"type": "string"}},
            "required": ["mint"],
            "additionalProperties": False,
        },
        "strict": True,
    }

    result = client.create_response(
        "Analiza MintA.",
        tools=[tool],
        tool_choice="auto",
    )

    assert result["text"] == ""
    assert result["function_calls"] == [{
        "call_id": "call_001",
        "name": "get_market_snapshot",
        "arguments": {"mint": "MintA"},
    }]
    assert session.calls[0]["json"]["max_tool_calls"] == 2


def test_invalid_or_unknown_tools_are_rejected():
    client = make_client(session=FakeSession())

    with pytest.raises(ValueError, match="Solo se permiten"):
        client.create_response(
            "Consulta",
            tools=[{"type": "code_execution"}],
        )


def test_function_tool_requires_object_schema():
    client = make_client(session=FakeSession())

    with pytest.raises(ValueError, match="JSON Schema"):
        client.create_response(
            "Consulta",
            tools=[{
                "type": "function",
                "name": "bad_function",
                "description": "Función inválida.",
                "parameters": {"type": "string"},
            }],
        )


def test_native_x_search_and_web_search_are_sent_with_cost_controls():
    session = FakeSession()
    response = FakeResponse({
        "id": "resp_search_001",
        "model": "grok-4.7",
        "status": "completed",
        "output": [{
            "type": "message",
            "content": [{
                "type": "output_text",
                "text": '{"candidates":[]}',
            }],
        }],
        "usage": {
            "input_tokens": 100,
            "output_tokens": 50,
            "server_side_tool_usage_details": {
                "x_search_calls": 1,
                "x_posts_fetched": 12,
                "x_users_fetched": 0,
                "web_search_calls": 1,
            },
        },
    })
    session.response = response
    client = make_client(session=session)

    result = client.create_response(
        "Busca tokens nuevos de Solana.",
        tools=[
            {
                "type": "x_search",
                "from_date": "2026-12-09",
                "to_date": "2026-12-10",
                "enable_image_understanding": False,
                "enable_video_understanding": False,
            },
            {"type": "web_search"},
        ],
        max_turns=2,
        parallel_tool_calls=False,
        store=False,
    )

    payload = session.calls[0]["json"]
    assert payload["max_turns"] == 2
    assert payload["parallel_tool_calls"] is False
    assert "max_tool_calls" not in payload
    assert payload["store"] is False
    assert payload["tools"][0]["type"] == "x_search"
    assert payload["tools"][1] == {"type": "web_search"}
    assert result["usage"]["server_side_tool_usage_details"]["x_posts_fetched"] == 12


def test_server_search_requires_explicit_max_turns():
    session = FakeSession()
    client = make_client(session=session)

    with pytest.raises(ValueError, match="max_turns explícito"):
        client.create_response(
            "Busca tokens.",
            tools=[{"type": "x_search"}],
        )

    assert session.calls == []


def test_server_search_rejects_parallel_calls():
    session = FakeSession()
    client = make_client(session=session)

    with pytest.raises(ValueError, match="parallel_tool_calls=false"):
        client.create_response(
            "Busca tokens.",
            tools=[{"type": "x_search"}],
            max_turns=2,
            parallel_tool_calls=True,
        )

    assert session.calls == []


@pytest.mark.parametrize(
    "tool",
    [
        {"type": "x_search", "from_date": "2026-02-30"},
        {"type": "x_search", "from_date": "2026-12-10", "to_date": "2026-12-09"},
        {"type": "x_search", "enable_image_understanding": True},
        {"type": "x_search", "enable_video_understanding": True},
        {"type": "x_search", "unknown_option": True},
        {"type": "x_search", "allowed_x_handles": ["@invalid"]},
    ],
)
def test_x_search_rejects_invalid_or_expensive_options(tool):
    client = make_client(session=FakeSession())

    with pytest.raises(ValueError):
        client.create_response(
            "Busca tokens.",
            tools=[tool],
            max_turns=1,
            parallel_tool_calls=False,
        )


def test_function_tools_keep_existing_max_tool_calls_contract():
    session = FakeSession(response=FakeResponse({
        "id": "resp_function_002",
        "model": "grok-4.7",
        "status": "completed",
        "output": [{
            "type": "message",
            "content": [{"type": "output_text", "text": "ok"}],
        }],
        "usage": {},
    }))
    client = make_client(session=session)

    tool = {
        "type": "function",
        "name": "local_lookup",
        "description": "Lookup local evidence.",
        "parameters": {
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": False,
        },
        "strict": True,
    }

    client.create_response("Test", tools=[tool])

    payload = session.calls[0]["json"]
    assert payload["max_tool_calls"] == 2
    assert "max_turns" not in payload


def test_json_schema_output_format_is_sent_to_api():
    session = FakeSession()
    client = make_client(session=session)

    schema = {
        "type": "object",
        "properties": {"decision": {"type": "string"}},
        "required": ["decision"],
        "additionalProperties": False,
    }
    output_format = build_json_schema_format(
        "gat_decision",
        schema,
        strict=True,
    )

    client.create_response("Evalúa.", response_format=output_format)

    assert session.calls[0]["json"]["text"]["format"] == output_format


def test_previous_response_requires_storage():
    session = FakeSession()
    client = make_client(session=session, store_responses=False)

    with pytest.raises(ValueError, match="store=true"):
        client.create_response(
            "Continúa.",
            previous_response_id="resp_previous",
        )

    assert session.calls == []


def test_previous_response_can_be_used_with_explicit_storage():
    session = FakeSession()
    client = make_client(session=session, store_responses=True)

    client.create_response(
        "Continúa.",
        previous_response_id="resp_previous",
    )

    assert session.calls[0]["json"]["previous_response_id"] == "resp_previous"
    assert session.calls[0]["json"]["store"] is True


def test_timeout_is_not_retried():
    session = FakeSession(response=requests.Timeout("timeout"))
    client = make_client(session=session)

    with pytest.raises(XAIRequestError, match="No se reintentó"):
        client.create_response("No duplicar.")

    assert len(session.calls) == 1


def test_http_error_is_reported_without_exposing_api_key():
    session = FakeSession(
        response=FakeResponse(
            {"error": {"message": "Rate limit exceeded."}},
            status_code=429,
        )
    )
    client = make_client(session=session)

    with pytest.raises(XAIAPIError) as error:
        client.create_response("Consulta.")

    assert error.value.status_code == 429
    assert "test-secret" not in str(error.value)


def test_incomplete_response_fails_closed():
    session = FakeSession(
        response=FakeResponse({
            "id": "resp_incomplete",
            "status": "incomplete",
            "output": [],
        })
    )
    client = make_client(session=session)

    with pytest.raises(XAIResponseError, match="no completada"):
        client.create_response("Consulta.")


def test_invalid_non_https_base_url_is_rejected():
    with pytest.raises(XAIConfigurationError, match="HTTPS"):
        make_client(base_url="http://api.x.ai/v1")
