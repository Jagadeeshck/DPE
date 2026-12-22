from __future__ import annotations

import copy

from dpe.config import validate_config
from dpe_agents.base import BaseAgent
from dpe_agents.models import AgentResult, GeneratedConfig, PlatformBlueprint


class IaCAgent(BaseAgent):
    name = "iac"
    permissions = frozenset({"read", "generate"})
    description = "Generates DPE config from blueprint using secret references."

    def run(self, context: dict) -> AgentResult:
        blueprint: PlatformBlueprint = context["blueprint"]
        enabled = {c.name: c.enabled for c in blueprint.components}

        config = {
            "cloud_provider": blueprint.cloud_provider,
            "data_platforms": {
                "kafka": enabled.get("kafka", False),
                "rdbms": enabled.get("rdbms", False),
                "elasticsearch": enabled.get("elasticsearch", False),
                "object_storage": enabled.get("object_storage", False),
                "spark": enabled.get("spark", False),
            },
            "configuration_management": "ansible",
            "observability": {"backend": blueprint.observability_backend},
        }
        if blueprint.cloud_provider == "aws":
            config["aws"] = {"rdbms_password": {"value_from_env": "DPE_RDBMS_PASSWORD"}}
        validate_config(config)

        redacted = copy.deepcopy(config)
        return AgentResult(GeneratedConfig(config=config, redacted_config=redacted), "IaC config generated")
