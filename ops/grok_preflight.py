"""One-request, read-only Grok connectivity preflight.

This check does not enable the LLM in the trading pipeline, use tools, persist
responses, or retry an ambiguous request.
"""
from __future__ import annotations

import json

from agents.llm.xai_client import XAIResponsesClient
from config import settings


def run_preflight() -> dict:
    if not settings.XAI_API_KEY:
        return {
            "status": "NOT_CONFIGURED",
            "model": settings.XAI_MODEL,
            "network_requests_made": 0,
            "tools_enabled": False,
            "store_responses": False,
        }

    client = XAIResponsesClient(
        enabled=True,
        api_key=settings.XAI_API_KEY,
        model=settings.XAI_MODEL,
        timeout_seconds=settings.GAT_LLM_TIMEOUT_SECONDS,
        max_output_tokens=min(120, settings.GAT_LLM_MAX_OUTPUT_TOKENS),
        tools_enabled=False,
        store_responses=False,
    )

    try:
        response = client.create_response(
            "GAT Oracle connectivity test. Reply with a brief status.",
            instructions=(
                "You are performing a connectivity check only. "
                "Return a short, ordinary text response. Do not call tools."
            ),
            max_output_tokens=min(120, settings.GAT_LLM_MAX_OUTPUT_TOKENS),
            store=False,
        )
    except Exception as exc:
        return {
            "status": "REQUEST_FAILED",
            "error_type": type(exc).__name__,
            "model": settings.XAI_MODEL,
            "network_requests_made": 1,
            "tools_enabled": False,
            "store_responses": False,
        }

    text = response.get("text") if isinstance(response, dict) else None
    completed = (
        isinstance(response, dict)
        and response.get("status") == "completed"
        and isinstance(text, str)
        and bool(text.strip())
    )
    usage = response.get("usage", {}) if isinstance(response, dict) else {}
    return {
        "status": "OK" if completed else "INVALID_RESPONSE",
        "model": response.get("model", settings.XAI_MODEL)
        if isinstance(response, dict)
        else settings.XAI_MODEL,
        "response_status": response.get("status")
        if isinstance(response, dict)
        else None,
        "output_characters": len(text) if isinstance(text, str) else 0,
        "input_tokens": usage.get("input_tokens")
        if isinstance(usage, dict)
        else None,
        "output_tokens": usage.get("output_tokens")
        if isinstance(usage, dict)
        else None,
        "network_requests_made": 1,
        "tools_enabled": False,
        "store_responses": False,
    }


def main() -> int:
    report = run_preflight()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["status"] == "OK" else 2


if __name__ == "__main__":
    raise SystemExit(main())
