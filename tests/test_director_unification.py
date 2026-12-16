import re

from agents.llm import director, director_cycle, grok_director


def test_legacy_grok_director_path_is_an_identity_preserving_alias():
    assert grok_director is director_cycle


def test_public_director_module_exports_operational_cycle_director():
    assert director.GrokCycleDirector is director_cycle.GrokCycleDirector


def test_run_cycle_uses_the_unified_director_entrypoint(monkeypatch):
    calls = {}

    class StubCycleDirector:
        def run(self, *, cycle_id, scout_evaluations_offset):
            calls["args"] = (cycle_id, scout_evaluations_offset)
            return {"status": "TESTED"}

    monkeypatch.setattr(director, 'GrokCycleDirector', StubCycleDirector)
    result = director.GrokDirector.run_cycle("cycle-4", 123)

    assert result == {"status": "TESTED"}
    assert calls["args"] == ("cycle-4", 123)

def test_director_prompt_rule_numbers_are_unique_and_sequential():
    numbers = [int(value) for value in re.findall(
        r"(?m)^\s*(\d+)\.", director.SYSTEM_INSTRUCTIONS
    )]
    assert numbers == list(range(1, 15))
