"""Governance checks of the control plane (docs/contracts/governance.md)."""
from dpe_api.governance.apply_guard import ApplyDecision, can_apply, check_apply

__all__ = ["ApplyDecision", "can_apply", "check_apply"]
