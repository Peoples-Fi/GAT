"""One-request live connectivity preflight for the xAI Responses API."""

from time import perf_counter

from config import settings
from agents.llm.xai_client import XAIResponsesClient


EXPECTED = "GAT_XAI_READY"


def run_preflight(client=None):
    """Verify credentials and a minimal real response; never invokes tools."""
    required = (
        ("GAT_LLM_ENABLED", settings.GAT_LLM_ENABLED),
        ("GAT_GROK_SCOUT_ENABLED", settings.GAT_GROK_SCOUT_ENABLED),
        ("GAT_LLM_TOOLS_ENABLED", settings.GAT_LLM_TOOLS_ENABLED),
    )
    disabled = [name for name, enabled in required if enabled is not True]
    if disabled:
        raise RuntimeError(
            "Grok Oracle smoke requiere activar: " + ", ".join(disabled)
        )
    if not settings.XAI_API_KEY:
        raise RuntimeError("Falta XAI_API_KEY en .env.")

    active_client = client or XAIResponsesClient(
        enabled=True,
        api_key=settings.XAI_API_KEY,
        tools_enabled=False,
        store_responses=False,
    )
    started = perf_counter()
    response = active_client.create_response(
        input="Responde exactamente con este texto y nada más: GAT_XAI_READY",
        instructions="Prueba técnica de conectividad. No uses herramientas.",
        max_output_tokens=settings.GAT_LLM_MAX_OUTPUT_TOKENS,
        store=False,
    )
    elapsed_ms = round((perf_counter() - started) * 1000, 2)

    if not isinstance(response, dict) or response.get("text", "").strip() != EXPECTED:
        raise RuntimeError("Grok respondió, pero no superó la validación de contenido.")

    return {
        "status": "CONNECTED",
        "model": settings.XAI_MODEL,
        "latency_ms": elapsed_ms,
        "store": False,
        "tools_used": False,
    }


def main():
    result = run_preflight()
    print("GROK_XAI_PREFLIGHT: PASSED")
    print(f"MODEL: {result['model']}")
    print(f"LATENCY_MS: {result['latency_ms']}")
    print("STORE_RESPONSES: false")
    print("TOOLS_IN_PREFLIGHT: false")


if __name__ == "__main__":
    main()
