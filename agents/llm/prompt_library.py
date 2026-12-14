"""Local, versioned prompt pack adapted for GAT.

Prompt assets are read-only instructions. They cannot grant tool access,
approve candidates, change policy, or execute trades.
"""

from pathlib import Path


PROMPT_DIR = Path(__file__).resolve().parent / "prompts"

PROMPT_FILES = {
    "memecoin_discovery": "memecoin_discovery.md",
    "developer_forensics": "developer_forensics.md",
    "launchpad_market": "launchpad_market.md",
    "social_narrative": "social_narrative.md",
    "wallet_intelligence": "wallet_intelligence.md",
    "token_safety": "token_safety.md",
    "market_analyst": "market_analyst.md",
    "risk_controller": "risk_controller.md",
    "strategy_lab": "strategy_lab.md",
    "paper_review": "paper_review.md",
    "morning_brief": "morning_brief.md",
    "nightly_postmortem": "nightly_postmortem.md",
    "weekly_tune": "weekly_tune.md",
}


class PromptLibraryError(ValueError):
    """A local GAT prompt is missing or invalid."""


def available_prompts():
    """Return the stable prompt identifiers in registry order."""
    return tuple(PROMPT_FILES)


def load_prompt(name):
    """Load one approved local prompt; arbitrary paths are never accepted."""
    if not isinstance(name, str) or name not in PROMPT_FILES:
        raise PromptLibraryError(f"Prompt GAT desconocido: {name!r}")

    path = PROMPT_DIR / PROMPT_FILES[name]
    try:
        content = path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise PromptLibraryError(
            f"No se pudo leer el prompt GAT {name}: {type(exc).__name__}"
        ) from None

    if not content:
        raise PromptLibraryError(f"El prompt GAT {name} está vacío.")

    return content


def compose_prompts(*names):
    """Compose named prompts in caller-specified order, without duplicates."""
    if not names:
        raise PromptLibraryError("Se requiere al menos un prompt GAT.")

    if len(set(names)) != len(names):
        raise PromptLibraryError("No se permiten prompts duplicados.")

    sections = []
    for name in names:
        sections.append(f"### MÓDULO GAT: {name}\n{load_prompt(name)}")

    return "\n\n".join(sections)
