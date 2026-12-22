from __future__ import annotations

from dpe.config import DPEConfigError, validate_config
from dpe_agents.base import BaseAgent
from dpe_agents.models import AgentResult, GeneratedConfig


class ValidationAgent(BaseAgent):
    name = "validation"
    permissions = frozenset({"read", "validate"})
    description = "Validates generated DPE configs only; never applies infrastructure."

    def run(self, context: dict) -> AgentResult:
        generated: GeneratedConfig = context["generated_config"]
        try:
            validate_config(generated.config)
            return AgentResult({"valid": True, "errors": []}, "Configuration valid")
        except DPEConfigError as exc:
            return AgentResult({"valid": False, "errors": exc.errors}, "Configuration invalid")
