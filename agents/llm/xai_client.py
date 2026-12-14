"""Controlled client for the xAI Responses API.

This module does not execute local function calls or trading operations.
Tool calls are returned to the caller for explicit authorization.
"""

import copy
import json
import math
import re
from datetime import date
from urllib.parse import urlsplit

import requests

from config import settings


class XAIClientError(RuntimeError):
    """Base exception for the xAI adapter."""


class XAIClientDisabled(XAIClientError):
    """The LLM integration is disabled."""


class XAIConfigurationError(XAIClientError):
    """The local xAI configuration is invalid."""


class XAIRequestError(XAIClientError):
    """The request could not be completed."""


class XAIAPIError(XAIClientError):
    """The xAI API returned an HTTP or response error."""

    def __init__(self, message, status_code=None):
        super().__init__(message)
        self.status_code = status_code


class XAIResponseError(XAIClientError):
    """The xAI response did not match the expected contract."""


def build_json_schema_format(name, schema, strict=True):
    """Build the Responses API JSON Schema output format."""
    if not isinstance(name, str) or not re.fullmatch(
        r"[A-Za-z0-9_-]{1,64}", name
    ):
        raise ValueError("Nombre de JSON Schema inválido.")

    if not isinstance(schema, dict) or not schema:
        raise ValueError("JSON Schema debe ser un objeto no vacío.")

    if not isinstance(strict, bool):
        raise ValueError("strict debe ser booleano.")

    try:
        copied_schema = json.loads(
            json.dumps(schema, ensure_ascii=False, allow_nan=False)
        )
    except (TypeError, ValueError):
        raise ValueError("JSON Schema no es serializable.") from None

    return {
        "type": "json_schema",
        "name": name,
        "schema": copied_schema,
        "strict": strict,
    }


class XAIResponsesClient:
    """Small, fail-closed client for POST /v1/responses."""

    def __init__(
        self,
        *,
        enabled=None,
        api_key=None,
        base_url=None,
        model=None,
        timeout_seconds=None,
        max_output_tokens=None,
        max_input_chars=None,
        tools_enabled=None,
        max_tool_calls=None,
        store_responses=None,
        session=None,
    ):
        self.enabled = (
            settings.GAT_LLM_ENABLED if enabled is None else enabled
        )
        self.api_key = (
            settings.XAI_API_KEY if api_key is None else api_key
        )
        self.base_url = (
            settings.XAI_BASE_URL if base_url is None else base_url
        )
        self.model = settings.XAI_MODEL if model is None else model
        self.timeout_seconds = (
            settings.GAT_LLM_TIMEOUT_SECONDS
            if timeout_seconds is None
            else timeout_seconds
        )
        self.max_output_tokens = (
            settings.GAT_LLM_MAX_OUTPUT_TOKENS
            if max_output_tokens is None
            else max_output_tokens
        )
        self.max_input_chars = (
            settings.GAT_LLM_MAX_INPUT_CHARS
            if max_input_chars is None
            else max_input_chars
        )
        self.tools_enabled = (
            settings.GAT_LLM_TOOLS_ENABLED
            if tools_enabled is None
            else tools_enabled
        )
        self.max_tool_calls = (
            settings.GAT_LLM_MAX_TOOL_CALLS
            if max_tool_calls is None
            else max_tool_calls
        )
        self.store_responses = (
            settings.GAT_LLM_STORE_RESPONSES
            if store_responses is None
            else store_responses
        )
        self.session = requests.Session() if session is None else session

        self._validate_configuration()

    def _validate_configuration(self):
        if not isinstance(self.enabled, bool):
            raise XAIConfigurationError("GAT_LLM_ENABLED inválido.")

        if not isinstance(self.tools_enabled, bool):
            raise XAIConfigurationError("GAT_LLM_TOOLS_ENABLED inválido.")

        if not isinstance(self.store_responses, bool):
            raise XAIConfigurationError("GAT_LLM_STORE_RESPONSES inválido.")

        if not isinstance(self.api_key, str):
            raise XAIConfigurationError("XAI_API_KEY inválida.")

        self.api_key = self.api_key.strip()

        if "\n" in self.api_key or "\r" in self.api_key:
            raise XAIConfigurationError("XAI_API_KEY contiene caracteres inválidos.")

        if not isinstance(self.model, str) or not self.model.strip():
            raise XAIConfigurationError("XAI_MODEL está vacío.")

        if not isinstance(self.base_url, str):
            raise XAIConfigurationError("XAI_BASE_URL inválida.")

        self.base_url = self.base_url.strip().rstrip("/")
        parsed = urlsplit(self.base_url)

        if (
            parsed.scheme != "https"
            or not parsed.netloc
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise XAIConfigurationError(
                "XAI_BASE_URL debe ser una URL HTTPS válida."
            )

        if (
            isinstance(self.timeout_seconds, bool)
            or not isinstance(self.timeout_seconds, (int, float))
            or not math.isfinite(self.timeout_seconds)
            or self.timeout_seconds <= 0
        ):
            raise XAIConfigurationError("Timeout xAI inválido.")

        if (
            isinstance(self.max_output_tokens, bool)
            or not isinstance(self.max_output_tokens, int)
            or not 1 <= self.max_output_tokens <= 8192
        ):
            raise XAIConfigurationError("Límite de output tokens inválido.")

        if (
            isinstance(self.max_input_chars, bool)
            or not isinstance(self.max_input_chars, int)
            or self.max_input_chars < 1
        ):
            raise XAIConfigurationError("Límite de entrada inválido.")

        if (
            isinstance(self.max_tool_calls, bool)
            or not isinstance(self.max_tool_calls, int)
            or not 1 <= self.max_tool_calls <= 10
        ):
            raise XAIConfigurationError("Límite de llamadas a herramientas inválido.")

    @staticmethod
    def _serialize(value, label):
        try:
            return json.dumps(
                value,
                ensure_ascii=False,
                allow_nan=False,
                separators=(",", ":"),
            )
        except (TypeError, ValueError):
            raise ValueError(f"{label} no es JSON válido.") from None

    def _validate_input(self, value):
        if isinstance(value, str):
            if not value.strip():
                raise ValueError("input no puede estar vacío.")
        elif isinstance(value, list):
            if not value:
                raise ValueError("input no puede ser una lista vacía.")
        else:
            raise ValueError("input debe ser texto o una lista de elementos.")

        serialized = self._serialize(value, "input")

        if len(serialized) > self.max_input_chars:
            raise ValueError(
                f"input supera el límite de {self.max_input_chars} caracteres."
            )

        return copy.deepcopy(value)

    def _validate_tools(self, tools):
        if not self.tools_enabled:
            raise XAIConfigurationError(
                "Las herramientas Grok están desactivadas."
            )

        if not isinstance(tools, list) or not tools:
            raise ValueError("tools debe ser una lista no vacía.")

        if len(tools) > 10:
            raise ValueError("Se permiten como máximo 10 definiciones de herramientas.")

        validated = []
        names = set()

        for tool in tools:
            if not isinstance(tool, dict):
                raise ValueError("Definición de herramienta inválida.")

            tool_type = tool.get("type")

            if tool_type == "web_search":
                if set(tool) != {"type"}:
                    raise ValueError("Definición web_search no permitida.")
                validated.append({"type": "web_search"})
                continue

            if tool_type == "x_search":
                allowed = {
                    "type",
                    "allowed_x_handles",
                    "excluded_x_handles",
                    "from_date",
                    "to_date",
                    "enable_image_understanding",
                    "enable_video_understanding",
                }
                if set(tool) - allowed:
                    raise ValueError("La herramienta x_search contiene campos no permitidos.")

                if (
                    "allowed_x_handles" in tool
                    and "excluded_x_handles" in tool
                ):
                    raise ValueError(
                        "x_search no permite allowed_x_handles y excluded_x_handles juntos."
                    )

                for field in ("allowed_x_handles", "excluded_x_handles"):
                    if field not in tool:
                        continue
                    handles = tool[field]
                    if (
                        not isinstance(handles, list)
                        or len(handles) > 20
                        or len(set(handles)) != len(handles)
                        or not all(
                            isinstance(handle, str)
                            and re.fullmatch(r"[A-Za-z0-9_]{1,15}", handle)
                            for handle in handles
                        )
                    ):
                        raise ValueError(f"{field} contiene handles inválidos.")

                parsed_dates = {}
                for field in ("from_date", "to_date"):
                    if field not in tool:
                        continue
                    raw_date = tool[field]
                    if not isinstance(raw_date, str):
                        raise ValueError(f"{field} debe usar YYYY-MM-DD.")
                    try:
                        parsed = date.fromisoformat(raw_date)
                    except ValueError:
                        raise ValueError(f"{field} debe usar una fecha válida YYYY-MM-DD.") from None
                    if parsed.isoformat() != raw_date:
                        raise ValueError(f"{field} debe usar YYYY-MM-DD.")
                    parsed_dates[field] = parsed

                if (
                    "from_date" in parsed_dates
                    and "to_date" in parsed_dates
                    and parsed_dates["from_date"] >= parsed_dates["to_date"]
                ):
                    raise ValueError("to_date debe ser posterior a from_date.")

                # Media understanding se mantiene desactivado para evitar
                # costes adicionales por procesamiento de imágenes y vídeo.
                for field in (
                    "enable_image_understanding",
                    "enable_video_understanding",
                ):
                    if field in tool:
                        if not isinstance(tool[field], bool):
                            raise ValueError(f"{field} debe ser booleano.")
                        if tool[field] is True:
                            raise ValueError(f"{field} debe permanecer desactivado.")

                validated.append(copy.deepcopy(tool))
                continue

            if tool_type != "function":
                raise ValueError(
                    "Solo se permiten herramientas function, web_search y x_search."
                )

            allowed = {
                "type", "name", "description", "parameters", "strict"
            }
            if set(tool) - allowed:
                raise ValueError("La herramienta contiene campos no permitidos.")

            name = tool.get("name")
            description = tool.get("description")
            parameters = tool.get("parameters")

            if not isinstance(name, str) or not re.fullmatch(
                r"[A-Za-z0-9_-]{1,64}", name
            ):
                raise ValueError("Nombre de función inválido.")

            if name in names:
                raise ValueError("Los nombres de funciones deben ser únicos.")
            names.add(name)

            if not isinstance(description, str) or not description.strip():
                raise ValueError("La función requiere una descripción.")

            if (
                not isinstance(parameters, dict)
                or parameters.get("type") != "object"
                or not isinstance(parameters.get("properties"), dict)
            ):
                raise ValueError(
                    "parameters debe definir un JSON Schema de tipo object."
                )

            required = parameters.get("required", [])
            if (
                not isinstance(required, list)
                or not all(isinstance(item, str) for item in required)
                or not set(required).issubset(parameters["properties"])
            ):
                raise ValueError("required no coincide con properties.")

            if "strict" in tool and not isinstance(tool["strict"], bool):
                raise ValueError("strict debe ser booleano.")

            validated.append(self._serialize(tool, "tool") and copy.deepcopy(tool))

        return validated

    @staticmethod
    def _validate_tool_choice(tool_choice, tools):
        if isinstance(tool_choice, str):
            if tool_choice not in {"auto", "none", "required"}:
                raise ValueError("tool_choice no permitido.")
            return tool_choice

        if isinstance(tool_choice, dict):
            if (
                tool_choice.get("type") != "function"
                or not isinstance(tool_choice.get("name"), str)
                or set(tool_choice) != {"type", "name"}
            ):
                raise ValueError("tool_choice de función inválido.")

            function_names = {
                item["name"]
                for item in tools
                if item.get("type") == "function"
            }
            if tool_choice["name"] not in function_names:
                raise ValueError("tool_choice referencia una función no declarada.")

            return copy.deepcopy(tool_choice)

        raise ValueError("tool_choice inválido.")

    @staticmethod
    def _extract_output(payload):
        output = payload.get("output")

        if not isinstance(output, list):
            raise XAIResponseError("La respuesta xAI no contiene output válido.")

        text_parts = []
        function_calls = []

        for item in output:
            if not isinstance(item, dict):
                continue

            item_type = item.get("type")

            if item_type == "message":
                contents = item.get("content", [])
                if not isinstance(contents, list):
                    continue

                for content in contents:
                    if (
                        isinstance(content, dict)
                        and content.get("type") == "output_text"
                        and isinstance(content.get("text"), str)
                    ):
                        text_parts.append(content["text"])

            elif item_type == "function_call":
                name = item.get("name")
                arguments = item.get("arguments")

                if not isinstance(name, str) or not name:
                    raise XAIResponseError("Function call sin nombre válido.")

                if isinstance(arguments, str):
                    try:
                        arguments = json.loads(arguments)
                    except json.JSONDecodeError:
                        raise XAIResponseError(
                            "Argumentos de function call no son JSON válido."
                        ) from None

                if not isinstance(arguments, dict):
                    raise XAIResponseError(
                        "Los argumentos de function call deben ser un objeto JSON."
                    )

                function_calls.append({
                    "call_id": item.get("call_id"),
                    "name": name,
                    "arguments": arguments,
                })

        return "\n".join(text_parts).strip(), function_calls

    @staticmethod
    def _extract_streamed_response(response):
        """Consume xAI Responses SSE until the terminal completed event."""
        if not callable(getattr(response, "iter_lines", None)):
            raise XAIResponseError("La respuesta streaming xAI no admite SSE.")

        completed = None
        for raw_line in response.iter_lines(decode_unicode=True):
            if raw_line is None:
                continue
            if isinstance(raw_line, bytes):
                raw_line = raw_line.decode("utf-8", errors="replace")

            line = raw_line.strip()
            if not line or line.startswith(":") or not line.startswith("data:"):
                continue

            raw_data = line[5:].strip()
            if not raw_data or raw_data == "[DONE]":
                continue

            try:
                event = json.loads(raw_data)
            except json.JSONDecodeError:
                raise XAIResponseError(
                    "xAI devolvió un evento SSE que no es JSON válido."
                ) from None

            if not isinstance(event, dict):
                raise XAIResponseError("xAI devolvió un evento SSE inválido.")

            event_type = event.get("type")
            if event_type == "response.completed":
                completed = event.get("response")
                break

            if event_type == "response.incomplete":
                response_data = event.get("response")
                status = (
                    response_data.get("status")
                    if isinstance(response_data, dict)
                    else "incomplete"
                )
                raise XAIResponseError(
                    f"Respuesta xAI no completada: {status!r}."
                )

            if event_type in {"response.failed", "response.error", "error"}:
                error = event.get("error")
                if not isinstance(error, dict):
                    response_data = event.get("response")
                    error = (
                        response_data.get("error")
                        if isinstance(response_data, dict)
                        else None
                    )
                message = (
                    error.get("message")
                    if isinstance(error, dict)
                    else None
                )
                if not isinstance(message, str) or not message.strip():
                    message = "xAI informó un error durante el streaming."
                raise XAIAPIError(message[:500])

        if not isinstance(completed, dict):
            raise XAIResponseError(
                "El stream xAI terminó sin response.completed."
            )
        return completed

    def create_response(
        self,
        input,
        *,
        instructions=None,
        previous_response_id=None,
        max_output_tokens=None,
        tools=None,
        tool_choice=None,
        response_format=None,
        store=None,
        max_turns=None,
        parallel_tool_calls=None,
        stream=False,
        reasoning_effort=None,
    ):
        """Create one response. No retries and no automatic tool execution."""
        if not self.enabled:
            raise XAIClientDisabled("La integración Grok está desactivada.")

        if not self.api_key:
            raise XAIConfigurationError("Falta XAI_API_KEY.")

        if not isinstance(stream, bool):
            raise ValueError("stream debe ser booleano.")
        if reasoning_effort is not None and reasoning_effort not in {
            "low", "medium", "high", "xhigh"
        }:
            raise ValueError("reasoning_effort no permitido.")

        validated_input = self._validate_input(input)

        if instructions is not None and (
            not isinstance(instructions, str) or not instructions.strip()
        ):
            raise ValueError("instructions debe ser texto no vacío.")

        if previous_response_id is not None and (
            not isinstance(previous_response_id, str)
            or not previous_response_id.strip()
        ):
            raise ValueError("previous_response_id inválido.")

        if max_output_tokens is None:
            max_output_tokens = self.max_output_tokens

        if (
            isinstance(max_output_tokens, bool)
            or not isinstance(max_output_tokens, int)
            or not 1 <= max_output_tokens <= self.max_output_tokens
        ):
            raise ValueError(
                "max_output_tokens supera el límite configurado o es inválido."
            )

        if max_turns is not None and (
            isinstance(max_turns, bool)
            or not isinstance(max_turns, int)
            or not 1 <= max_turns <= 2
        ):
            raise ValueError("max_turns debe estar entre 1 y 2.")

        if (
            parallel_tool_calls is not None
            and not isinstance(parallel_tool_calls, bool)
        ):
            raise ValueError("parallel_tool_calls debe ser booleano.")

        if store is None:
            store = self.store_responses

        if not isinstance(store, bool):
            raise ValueError("store debe ser booleano.")

        if previous_response_id is not None and not store:
            raise ValueError(
                "previous_response_id requiere store=true. "
                "La memoria local de GAT es independiente."
            )

        payload = {
            "model": self.model,
            "input": validated_input,
            "max_output_tokens": max_output_tokens,
            "store": store,
        }

        if stream:
            payload["stream"] = True

        if reasoning_effort is not None:
            payload["reasoning"] = {"effort": reasoning_effort}

        if max_turns is not None:
            payload["max_turns"] = max_turns

        if parallel_tool_calls is not None:
            payload["parallel_tool_calls"] = parallel_tool_calls

        if instructions is not None:
            payload["instructions"] = instructions.strip()

        if previous_response_id is not None:
            payload["previous_response_id"] = previous_response_id.strip()

        validated_tools = None
        if tools is not None:
            validated_tools = self._validate_tools(tools)
            payload["tools"] = validated_tools

            has_function_tools = any(
                tool.get("type") == "function"
                for tool in validated_tools
            )
            has_server_search = any(
                tool.get("type") in {"x_search", "web_search"}
                for tool in validated_tools
            )

            if has_function_tools:
                payload["max_tool_calls"] = self.max_tool_calls

            if has_server_search:
                if max_turns is None:
                    raise ValueError(
                        "Las herramientas de búsqueda requieren max_turns explícito."
                    )
                if parallel_tool_calls is True:
                    raise ValueError(
                        "Las herramientas de búsqueda requieren parallel_tool_calls=false."
                    )
                payload["parallel_tool_calls"] = False

        if tool_choice is not None:
            if validated_tools is None:
                raise ValueError("tool_choice requiere tools.")
            payload["tool_choice"] = self._validate_tool_choice(
                tool_choice, validated_tools
            )

        if response_format is not None:
            if (
                not isinstance(response_format, dict)
                or response_format.get("type") != "json_schema"
                or not isinstance(response_format.get("name"), str)
                or not isinstance(response_format.get("schema"), dict)
                or not isinstance(response_format.get("strict"), bool)
            ):
                raise ValueError("response_format JSON Schema inválido.")

            self._serialize(response_format, "response_format")
            payload["text"] = {"format": copy.deepcopy(response_format)}

        response = None
        try:
            response = self.session.post(
                f"{self.base_url}/responses",
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
                timeout=self.timeout_seconds,
                stream=stream,
            )

            if response.status_code >= 400:
                try:
                    error_data = response.json()
                except (ValueError, json.JSONDecodeError):
                    error_data = {}
                if not isinstance(error_data, dict):
                    error_data = {}
                error = error_data.get("error", error_data)
                message = (
                    error.get("message", "Error API xAI.")
                    if isinstance(error, dict)
                    else "Error API xAI."
                )
                if not isinstance(message, str):
                    message = "Error API xAI."
                raise XAIAPIError(message[:500], status_code=response.status_code)

            data = (
                self._extract_streamed_response(response)
                if stream
                else response.json()
            )
        except requests.Timeout:
            # No se reintenta: xAI pudo haber procesado la solicitud.
            raise XAIRequestError(
                "Timeout de xAI. No se reintentó para evitar solicitudes duplicadas."
            ) from None
        except requests.RequestException as exc:
            raise XAIRequestError(
                f"Error de transporte xAI: {type(exc).__name__}"
            ) from None
        except (ValueError, json.JSONDecodeError):
            raise XAIResponseError("xAI devolvió una respuesta que no es JSON.") from None
        finally:
            if stream and response is not None:
                close = getattr(response, "close", None)
                if callable(close):
                    close()

        if not isinstance(data, dict):
            raise XAIResponseError("El cuerpo de respuesta xAI no es un objeto.")

        if not isinstance(data, dict):
            raise XAIResponseError("El cuerpo de respuesta xAI no es un objeto.")

        if data.get("error"):
            raise XAIAPIError("xAI informó un error en la respuesta.")

        if data.get("status") != "completed":
            raise XAIResponseError(
                f"Respuesta xAI no completada: {data.get('status')!r}."
            )

        response_id = data.get("id")
        if not isinstance(response_id, str) or not response_id:
            raise XAIResponseError("La respuesta xAI no contiene un id válido.")

        text, function_calls = self._extract_output(data)

        if not text and not function_calls:
            raise XAIResponseError("La respuesta xAI no contiene texto ni function calls.")

        usage = data.get("usage")
        if not isinstance(usage, dict):
            usage = {}

        return {
            "id": response_id,
            "model": data.get("model", self.model),
            "status": data["status"],
            "text": text,
            "function_calls": function_calls,
            "usage": copy.deepcopy(usage),
            "raw": data,
        }
