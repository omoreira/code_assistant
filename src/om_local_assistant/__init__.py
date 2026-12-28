"""Local, rule-following project assistant.

* :mod:`om_local_assistant.continuity_spine` — rules, R0 plan, the loop;
* :mod:`om_local_assistant.runtime_reasoning` — R1/R2/R3 routing + model calls;
* :mod:`om_local_assistant.tools` — read-only tools, tmp workspace writes.
"""

from om_local_assistant.continuity_spine import (
    AssistantResult,
    Plan,
    ProjectAssistant,
    render,
)
from om_local_assistant.runtime_reasoning import Citation, Route, route, validate_citations

__all__ = [
    "AssistantResult",
    "Citation",
    "Plan",
    "ProjectAssistant",
    "Route",
    "render",
    "route",
    "validate_citations",
]
