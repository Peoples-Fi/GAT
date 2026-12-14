import pytest

from agents.llm import prompt_library


def test_all_registered_grokbots_prompts_are_available_and_nonempty():
    names = prompt_library.available_prompts()

    assert len(names) == 13
    assert len(set(names)) == len(names)

    for name in names:
        content = prompt_library.load_prompt(name)
        assert content
        assert "GAT" in content


def test_compose_prompts_preserves_requested_order():
    content = prompt_library.compose_prompts(
        "risk_controller",
        "strategy_lab",
    )

    assert content.index("MÓDULO GAT: risk_controller") < content.index(
        "MÓDULO GAT: strategy_lab"
    )
    assert "\n\n### MÓDULO GAT: strategy_lab\n" in content


@pytest.mark.parametrize("name", ["../README.md", "/etc/passwd", "", None])
def test_unknown_or_arbitrary_prompt_path_is_rejected(name):
    with pytest.raises(prompt_library.PromptLibraryError):
        prompt_library.load_prompt(name)


def test_duplicate_prompt_names_are_rejected():
    with pytest.raises(prompt_library.PromptLibraryError, match="duplicados"):
        prompt_library.compose_prompts(
            "risk_controller",
            "risk_controller",
        )


def test_empty_prompt_composition_is_rejected():
    with pytest.raises(prompt_library.PromptLibraryError):
        prompt_library.compose_prompts()
