from __future__ import annotations

from dpe.tenancy import Role, TenantContext, TenantStatus
from dpe_store import InMemoryRepository


def tamper_audit(repo, tenant_id: str, seq: int, action: str) -> None:
    """Rewrite one stored audit event behind the repository's back, as an attacker with owner access would."""
    if isinstance(repo, InMemoryRepository):
        chain = repo._data.audit[tenant_id]
        chain[seq - 1] = chain[seq - 1].model_copy(update={"action": action})
        return
    from sqlalchemy import text

    with repo.engine.begin() as conn:
        # The append-only trigger also stops the owner, so the attacker switches it off inside one transaction.
        conn.execute(text("ALTER TABLE audit_events DISABLE TRIGGER audit_events_append_only"))
        conn.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": tenant_id})
        conn.execute(text("UPDATE audit_events SET action = :a WHERE tenant_id = :t AND seq = :s"),
                     {"a": action, "t": tenant_id, "s": seq})
        conn.execute(text("ALTER TABLE audit_events ENABLE TRIGGER audit_events_append_only"))


def make_ctx(repo, name: str, role: Role = Role.admin) -> TenantContext:
    tenant = repo.platform.tenants.create(name)
    return TenantContext(tenant_id=tenant.id, user_id=f"user-{name}", role=role, tenant_status=TenantStatus.active)
