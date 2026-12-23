"""Shared Terraform-backed adapter. Provider packages supply class data and ``check_connection`` only."""

from __future__ import annotations

import re
from typing import Any, ClassVar, Mapping

from dpe_providers.contract import (
    CONTRACT_VERSION,
    Capability,
    ComponentSpec,
    ComponentType,
    ConnectionCheck,
    ConnectionRef,
    RenderContext,
    RenderedArtifacts,
    SecretResolver,
    ValidationError,
)

_SENSITIVE_MARKERS = ("password", "secret", "token", "api_key", "access_key", "private_key", "credential")
_SECRET_VALUE_PATTERNS = (
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)\bbearer\s+[a-z0-9._-]{20,}"),
)
_SETTING_NAME = re.compile(r"^[a-z][a-z0-9_]*\Z")
_ID_PART = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\Z")
_SECRET_REF_FIELDS = ("backend", "name", "scope")
PUBLIC_CAPABLE = frozenset(
    {
        ComponentType.streaming,
        ComponentType.rdbms,
        ComponentType.search,
        ComponentType.object_storage,
        ComponentType.observability,
    }
)


def _secret_ref_parts(value: Any) -> tuple[str, str, str] | None:
    """Return (backend, name, scope) when ``value`` is a SecretRef mapping or object, else None."""
    if isinstance(value, Mapping):
        if set(value) != set(_SECRET_REF_FIELDS):
            return None
        parts = [value[k] for k in _SECRET_REF_FIELDS]
    elif all(hasattr(value, k) for k in _SECRET_REF_FIELDS) and not isinstance(value, (str, bytes)):
        parts = [getattr(value, k) for k in _SECRET_REF_FIELDS]
    else:
        return None
    if not all(isinstance(p, str) and p for p in parts):
        return None
    return parts[0], parts[1], parts[2]


def _is_scalar(value: Any) -> bool:
    return isinstance(value, (str, int, float, bool))


class TerraformAdapter:
    """Implements validate, render and backend_config once. Subclasses set the class data below."""

    provider_id: ClassVar[str]
    contract_version: ClassVar[str] = CONTRACT_VERSION
    terraform_dir: ClassVar[str]  # e.g. "terraform/aws"
    capability_table: ClassVar[Mapping[ComponentType, frozenset[str]]]
    allowed_settings: ClassVar[Mapping[ComponentType, frozenset[str]]]
    region_var: ClassVar[str]  # root variable that receives RenderContext.region

    # ---- contract surface -------------------------------------------------
    def capabilities(self) -> list[Capability]:
        return [Capability(c, frozenset(m)) for c, m in sorted(self.capability_table.items(), key=lambda i: i[0].value)]

    def validate(self, component: ComponentSpec) -> list[ValidationError]:
        errors: list[ValidationError] = []
        ctype = component.component_type
        pid = self.provider_id

        def err(message: str, field: str | None = None) -> None:
            errors.append(ValidationError(pid, str(ctype), message, field))

        try:
            ctype_enum = ComponentType(ctype)
        except ValueError:
            err(f"provider '{pid}' does not support component '{ctype}'")
            return errors
        modes = self.capability_table.get(ctype_enum)
        if modes is None:
            err(f"provider '{pid}' does not support component '{ctype}'")
            return errors
        if component.mode not in modes:
            err(f"provider '{pid}' does not support mode '{component.mode}' for component '{ctype}'", "mode")
        if component.public and ctype_enum not in PUBLIC_CAPABLE:
            err(f"component '{ctype}' on provider '{pid}' cannot be public", "public")
        allowed = self.allowed_settings.get(ctype_enum, frozenset())
        for key, value in component.settings.items():
            self._validate_setting(key, value, allowed, err)
        return errors

    def render(self, blueprint: Any, ctx: RenderContext) -> RenderedArtifacts:
        specs = [ComponentSpec.from_dict(c) for c in getattr(blueprint, "components", [])]
        problems = [e.message for s in specs for e in self.validate(s)]
        seen: set[str] = set()
        for spec in specs:
            if spec.component_type in seen:
                problems.append(f"provider '{self.provider_id}': duplicate component '{spec.component_type}'")
            seen.add(spec.component_type)
        if problems:
            raise ValueError("; ".join(problems))
        tags = self.format_tags(
            {"dpe_tenant": ctx.tenant_id, "dpe_project": ctx.project_id, "dpe_environment": ctx.environment_id}
        )
        tfvars: dict[str, Any] = {
            "dpe_tenant": tags["dpe_tenant"],
            "dpe_project": tags["dpe_project"],
            "dpe_environment": tags["dpe_environment"],
        }
        if ctx.region:
            tfvars[self.region_var] = ctx.region
        for spec in sorted(specs, key=lambda s: s.component_type):
            tfvars.update(self._component_tfvars(spec, ctx))
        components = [{"type": s.component_type, "mode": s.mode} for s in sorted(specs, key=lambda s: s.component_type)]
        return RenderedArtifacts(
            tfvars=dict(sorted(tfvars.items())),
            module_path=f"{self.terraform_dir}/blueprint",
            config_management={"components": components},
            tags=dict(sorted(tags.items())),
        )

    def backend_config(self, ctx: RenderContext) -> dict:
        return self._backend_block(ctx, self.state_key(ctx))

    def check_connection(self, conn: ConnectionRef, resolver: SecretResolver) -> ConnectionCheck:
        raise NotImplementedError

    # ---- hooks ------------------------------------------------------------
    def format_tags(self, tags: dict[str, str]) -> dict[str, str]:
        return dict(tags)

    def _backend_block(self, ctx: RenderContext, key: str) -> dict:
        raise NotImplementedError

    # ---- shared helpers ---------------------------------------------------
    @staticmethod
    def state_key(ctx: RenderContext) -> str:
        for label, part in (
            ("tenant", ctx.tenant_id),
            ("project", ctx.project_id),
            ("environment", ctx.environment_id),
        ):
            if not isinstance(part, str) or not _ID_PART.match(part):
                raise ValueError(f"{label} id is not usable in a state key")
        return f"tenants/{ctx.tenant_id}/projects/{ctx.project_id}/envs/{ctx.environment_id}"

    def _validate_setting(self, key: Any, value: Any, allowed: frozenset[str], err: Any) -> None:
        if not isinstance(key, str) or not _SETTING_NAME.match(key):
            err(f"invalid setting name '{key}'", str(key))
            return
        if _is_sensitive(key):
            if _secret_ref_parts(value) is None:
                err(f"setting '{key}' must be a SecretRef, not a raw value", key)
            elif _secret_tfvar_name(key) not in allowed:
                err(f"unknown setting '{key}'", key)
            return
        if key not in allowed:
            err(f"unknown setting '{key}'", key)
            return
        values = value if isinstance(value, (list, tuple)) else [value]
        if not all(_is_scalar(v) for v in values):
            err(f"setting '{key}' must be a scalar or a list of scalars", key)
            return
        if any(isinstance(v, str) and any(p.search(v) for p in _SECRET_VALUE_PATTERNS) for v in values):
            err(f"setting '{key}' looks like a secret value; pass a SecretRef instead", key)

    def _component_tfvars(self, spec: ComponentSpec, ctx: RenderContext) -> dict[str, Any]:
        prefix = spec.component_type
        out: dict[str, Any] = {f"enable_{prefix}": True, f"{prefix}_mode": spec.mode}
        if ComponentType(prefix) in PUBLIC_CAPABLE:
            out[f"{prefix}_public_access"] = spec.public
        if spec.name:
            out[f"{prefix}_name"] = spec.name
        for key, value in spec.settings.items():
            if _is_sensitive(key):
                name = _secret_ref_parts(value)
                assert name is not None  # validated
                backend, secret_name, scope = name
                if scope != ctx.tenant_id:
                    raise ValueError(f"secret reference for '{key}' is scoped to a different tenant")
                out[f"{prefix}_{_secret_tfvar_name(key)}"] = secret_name
            else:
                out[f"{prefix}_{key}"] = list(value) if isinstance(value, (list, tuple)) else value
        return out


def _is_sensitive(key: str) -> bool:
    return any(m in key for m in _SENSITIVE_MARKERS)


def _secret_tfvar_name(key: str) -> str:
    return key if key.endswith("_secret_ref") else f"{key}_secret_ref"
