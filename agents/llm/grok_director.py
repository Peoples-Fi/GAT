"""Compatibility alias for the unified Grok Director implementation.

New code should import the operational cycle Director from
agents.llm.director. This module remains an identity-preserving alias
for callers that still import agents.llm.grok_director.
"""
import sys

from . import director_cycle as _director_cycle

sys.modules[__name__] = _director_cycle
