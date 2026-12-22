"""Blueprint validation: schema rules plus the Provider_Contract, collecting every error (task 5.4).

Versioning is done by the repository (``blueprints.create_version``): versions are environment scoped,
numbered ``max + 1`` and never updated.
"""
from __future__ import annotations

import functools
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from dpe.secrets import Redactor
from dpe.tenancy import TenantContext
from dpe_api.dependencies import get_redactor, get_repository
from dpe_api.guards import Permission, check_body_tenant, not_found, require
from dpe_providers import default_registry
from dpe_providers.contract import ComponentSpec
from dpe_providers.registry import ProviderRegistry, UnknownProviderError

router = APIRouter(prefix="/v1")


@dataclass(frozen=True)
class BlueprintError:
    message: str
    index: int | None = None
    component: str | None = None
    provider_id: str | None = None
    field: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {k: v for k, v in (("message", self.message), ("index", self.index), ("component", self.component),
                                  ("provider_id", self.provider_id), ("field", self.field)) if v is not None}


@functools.lru_cache(maxsize=1)
def get_provider_registry() -> ProviderRegistry:
    return default_registry()


def _component_type(component: Mapping[str, Any]) -> Any:
    return component.get("type", component.get("component_type"))


def _schema_errors(index: int, component: Any) -> list[BlueprintError]:
    if not isinstance(component, Mapping):
        return [BlueprintError(f"component {index}: must be an object", index)]
    ctype = _component_type(component)
    label = ctype if isinstance(ctype, str) and ctype else None
    errors: list[BlueprintError] = []

    def err(message: str, field: str | None = None) -> None:
        errors.append(BlueprintError(f"component {index}: {message}", index, label, None, field))

    if not isinstance(ctype, str) or not ctype:
        err("'type' is required and must be a non-empty string", "type")
    if "mode" in component and not isinstance(component["mode"], str):
        err("'mode' must be a string", "mode")
    if "settings" in component and not isinstance(component["settings"], Mapping):
        err("'settings' must be an object", "settings")
    if "public" in component and not isinstance(component["public"], bool):
        err("'public' must be true or false", "public")
    if "name" in component and not isinstance(component["name"], str):
        err("'name' must be a string", "name")
    return errors


def validate_blueprint(components: Any, constraints: Any, provider_id: str | None = None,
                       registry: ProviderRegistry | None = None) -> list[BlueprintError]:
    """Return every schema and contract error. An empty list means the blueprint is valid.

    The contract pass runs only when ``provider_id`` is given. A component that fails the schema pass is
    not handed to the adapter."""
    errors: list[BlueprintError] = []
    if not isinstance(components, Sequence) or isinstance(components, (str, bytes)):
        errors.append(BlueprintError("components must be a list"))
        components = []
    if not isinstance(constraints, Mapping):
        errors.append(BlueprintError("constraints must be an object", field="constraints"))
    valid: list[tuple[int, Mapping[str, Any]]] = []
    for index, component in enumerate(components):
        found = _schema_errors(index, component)
        errors.extend(found)
        if not found:
            valid.append((index, component))
    if provider_id is None:
        return errors
    try:
        adapter = (registry or get_provider_registry()).get(provider_id)
    except UnknownProviderError:
        errors.append(BlueprintError(f"unknown provider '{provider_id}'", provider_id=provider_id))
        return errors
    seen: set[str] = set()
    for index, component in valid:
        spec = ComponentSpec.from_dict(component)
        for problem in adapter.validate(spec):
            errors.append(BlueprintError(problem.message, index, problem.component, problem.provider_id,
                                         problem.field))
        if spec.component_type in seen:
            errors.append(BlueprintError(f"provider '{provider_id}': duplicate component '{spec.component_type}'",
                                         index, spec.component_type, provider_id))
        seen.add(spec.component_type)
    return errors


def resolve_provider_id(tenant_repo: Any, project_id: str, requested: str | None) -> str | None:
    """The request's provider_id, else the project's. The environment's bound account is not consulted."""
    if requested:
        return requested
    project = tenant_repo.projects.get(project_id)
    return project.provider_id if project is not None else None


def error_payloads(errors: list[BlueprintError], redactor: Redactor) -> list[dict[str, Any]]:
    out = []
    for error in errors:
        body = error.as_dict()
        body["message"] = redactor.redact_text(error.message)
        out.append(body)
    return out


class BlueprintCheckRequest(BaseModel):
    project_id: str
    environment_id: str
    components: list[Any]
    constraints: dict[str, Any] = {}
    provider_id: str | None = None
    tenant_id: str | None = None


@router.post("/blueprints/validate")
def validate_blueprint_route(payload: BlueprintCheckRequest, ctx: TenantContext = Depends(require(Permission.write)),
                             repo=Depends(get_repository), redactor: Redactor = Depends(get_redactor),
                             registry: ProviderRegistry = Depends(get_provider_registry)) -> dict[str, Any]:
    check_body_tenant(ctx, payload.tenant_id)
    tenant_repo = repo.for_tenant(ctx)
    environment = tenant_repo.environments.get(payload.environment_id)
    if (tenant_repo.projects.get(payload.project_id) is None or environment is None
            or environment.project_id != payload.project_id):
        raise not_found()
    provider_id = resolve_provider_id(tenant_repo, payload.project_id, payload.provider_id)
    errors = validate_blueprint(payload.components, payload.constraints, provider_id, registry)
    return {"valid": not errors, "errors": error_payloads(errors, redactor)}
