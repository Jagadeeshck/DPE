"""Scheduled drift detection: refresh-only runs, findings, production incidents, and the cron subset."""

from __future__ import annotations
from datetime import datetime, timedelta, timezone
import pytest
from gov_fakes import RecordingNotifier
from gov_helpers import put_profile, setup_project
from dpe.secrets import Redactor
from dpe.tenancy import Role, TenantContext
from dpe_api.governance.drift import DriftResult, DriftService, due, next_after, validate_cron
from dpe_api.governance.models import GovernanceProfile
from dpe_api.governance.profiles import validate_profile
from dpe_store import InMemoryRepository
from dpe_store.models import EnvironmentType, IncidentState, RunAction

UTC = timezone.utc
NOW = datetime(2030, 6, 15, 12, 0, tzinfo=UTC)


class RefreshOnlyRunner:
    """Exposes only the refresh-only plan; any other call raises."""

    def __init__(self, has_diff: bool = True, fail: bool = False) -> None:
        self.has_diff, self.fail, self.calls = has_diff, fail, []

    def refresh_only_plan(self, environment) -> DriftResult:
        self.calls.append(environment.id)
        if self.fail:
            raise RuntimeError("plan failed")
        return DriftResult(self.has_diff, {"changed": ["aws_s3_bucket.data"]} if self.has_diff else {})

    def apply(self, *args, **kwargs):
        raise AssertionError("drift detection must never apply")

    destroy = apply


def _tenant(env_types=(EnvironmentType.production, EnvironmentType.development)):
    repo = InMemoryRepository()
    tenant = repo.platform.tenants.create("t")
    tenant_repo = repo.for_tenant(TenantContext(tenant.id, "admin-user", Role.admin))
    project = tenant_repo.projects.create("p")
    envs = [tenant_repo.environments.create(project.id, f"e{i}", t) for i, t in enumerate(env_types)]
    return tenant_repo, envs


def _clock(value: datetime):
    return lambda: value


def test_production_drift_opens_exactly_one_incident_and_notifies() -> None:
    tenant_repo, (prod, dev) = _tenant()
    notifier, runner = RecordingNotifier(), RefreshOnlyRunner()
    finding = DriftService(_clock(NOW)).run_for_environment(tenant_repo, prod, runner, notifier)
    assert finding is not None and finding.environment_id == prod.id and finding.summary["changed"]
    incidents = tenant_repo.incidents.list()
    assert len(incidents) == 1
    incident = incidents[0]
    assert (incident.severity, incident.source_ref, incident.resource_id, incident.state) == (
        "high",
        f"drift:{finding.id}",
        prod.id,
        IncidentState.open,
    )
    assert [event for event, _ in notifier.events] == ["drift.detected"]
    assert notifier.events[0][1]["incident_id"] == incident.id and notifier.events[0][1]["finding_id"] == finding.id
    assert [f.id for f in tenant_repo.drift_findings.list(prod.id)] == [finding.id]


def test_non_production_drift_records_a_finding_only() -> None:
    tenant_repo, (prod, dev) = _tenant()
    notifier = RecordingNotifier()
    finding = DriftService(_clock(NOW)).run_for_environment(tenant_repo, dev, RefreshOnlyRunner(), notifier)
    assert finding is not None and tenant_repo.incidents.list() == [] and notifier.events == []


def test_no_diff_and_failed_runner_record_no_finding() -> None:
    tenant_repo, (prod, dev) = _tenant()
    service = DriftService(_clock(NOW))
    assert service.run_for_environment(tenant_repo, prod, RefreshOnlyRunner(has_diff=False)) is None
    assert service.run_for_environment(tenant_repo, prod, RefreshOnlyRunner(fail=True)) is None
    assert tenant_repo.drift_findings.list() == [] and tenant_repo.incidents.list() == []
    actions = [e.action for e in tenant_repo.audit.list("environment", prod.id) if e.action.startswith("drift.")]
    assert actions == ["drift.checked", "drift.check_failed"]


def test_drift_never_creates_an_apply_or_destroy_run() -> None:
    tenant_repo, (prod, dev) = _tenant()
    for env in (prod, dev):
        tenant_repo.governance_profiles.set(env.id, drift_schedule="*/5 * * * *", required_approvals=1)
    service = DriftService(_clock(NOW))
    service.run_due(tenant_repo, RefreshOnlyRunner(), RecordingNotifier())
    service.run_for_environment(tenant_repo, prod, RefreshOnlyRunner())
    assert not any(r.action in (RunAction.apply, RunAction.destroy) for r in tenant_repo.runs.list())
    assert tenant_repo.runs.list() == []


def test_a_failing_notifier_does_not_undo_the_finding() -> None:
    class Broken:
        def notify(self, event, payload):
            raise RuntimeError("channel down")

    tenant_repo, (prod, dev) = _tenant()
    assert DriftService(_clock(NOW)).run_for_environment(tenant_repo, prod, RefreshOnlyRunner(), Broken())
    assert len(tenant_repo.incidents.list()) == 1
    assert "notification.failed" in [e.action for e in tenant_repo.audit.list("environment", prod.id)]


def test_run_due_checks_only_environments_with_a_due_schedule() -> None:
    tenant_repo, (prod, dev) = _tenant()
    tenant_repo.governance_profiles.set(prod.id, drift_schedule="0 * * * *", required_approvals=1)
    runner, notifier = RefreshOnlyRunner(), RecordingNotifier()
    assert len(DriftService(_clock(NOW)).run_due(tenant_repo, runner, notifier)) == 1
    assert runner.calls == [prod.id]  # dev has no schedule
    # not due again within the same hour, due at the next full hour
    assert DriftService(_clock(NOW + timedelta(minutes=30))).run_due(tenant_repo, runner, notifier) == []
    assert len(DriftService(_clock(NOW + timedelta(minutes=61))).run_due(tenant_repo, runner, notifier)) == 1
    assert runner.calls == [prod.id, prod.id]
    # a tenant default schedule applies to environments without their own profile
    tenant_repo.governance_profiles.set(None, drift_schedule="0 0 * * *")
    DriftService(_clock(NOW + timedelta(days=1))).run_due(tenant_repo, runner, notifier)
    assert dev.id in runner.calls


def test_persistent_production_drift_reuses_the_open_incident() -> None:
    tenant_repo, (prod, dev) = _tenant()
    notifier = RecordingNotifier()
    for offset in range(3):
        DriftService(_clock(NOW + timedelta(days=offset))).run_for_environment(
            tenant_repo, prod, RefreshOnlyRunner(), notifier
        )
    assert len(tenant_repo.drift_findings.list(prod.id)) == 3 and len(tenant_repo.incidents.list()) == 1
    assert len({payload["incident_id"] for _, payload in notifier.events}) == 1 and len(notifier.events) == 3
    # a resolved incident is not reused: new drift opens a new one
    tenant_repo.incidents.set_state(tenant_repo.incidents.list()[0].id, IncidentState.resolved)
    DriftService(_clock(NOW + timedelta(days=4))).run_for_environment(tenant_repo, prod, RefreshOnlyRunner(), notifier)
    assert len(tenant_repo.incidents.list()) == 2


def test_the_stored_finding_summary_is_redacted() -> None:
    secret = "tfstate-secret-value-42"
    redactor = Redactor()
    redactor.add_known(secret)

    class LeakyRunner(RefreshOnlyRunner):
        def refresh_only_plan(self, environment) -> DriftResult:
            return DriftResult(True, {"changed": [f"endpoint={secret}"], "password": "plain-text-password"})

    tenant_repo, (prod, dev) = _tenant()
    finding = DriftService(_clock(NOW), redactor).run_for_environment(tenant_repo, prod, LeakyRunner())
    stored = tenant_repo.drift_findings.list(prod.id)[0]
    assert (
        finding is not None and secret not in str(stored.summary) and "plain-text-password" not in str(stored.summary)
    )


def test_a_failed_check_does_not_delay_the_retry() -> None:
    tenant_repo, (prod, dev) = _tenant()
    tenant_repo.governance_profiles.set(prod.id, drift_schedule="0 * * * *", required_approvals=1)
    assert DriftService(_clock(NOW)).run_due(tenant_repo, RefreshOnlyRunner(fail=True)) == []
    runner = RefreshOnlyRunner()
    assert len(DriftService(_clock(NOW + timedelta(minutes=5))).run_due(tenant_repo, runner)) == 1
    assert runner.calls == [prod.id]


def test_a_stored_invalid_schedule_is_skipped() -> None:
    tenant_repo, (prod, dev) = _tenant()
    tenant_repo.governance_profiles.set(prod.id, drift_schedule="not a cron", required_approvals=1)
    runner = RefreshOnlyRunner()
    assert DriftService(_clock(NOW)).run_due(tenant_repo, runner) == [] and runner.calls == []


# Cron subset ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "expr", ["* * * * *", "*/15 * * * *", "0 3 * * 1-5", "0,30 8-18 1,15 * *", "5 4 * 1,6 0", "0 0 * * 7"]
)
def test_valid_cron_expressions(expr) -> None:
    validate_cron(expr)


@pytest.mark.parametrize(
    "expr",
    [
        "",
        "* * * *",
        "* * * * * *",
        "60 * * * *",
        "* 24 * * *",
        "* * 0 * *",
        "* * * 13 *",
        "*/0 * * * *",
        "5-1 * * * *",
        "a * * * *",
        "1-2-3 * * * *",
        "@daily",
        "? * * * *",
        "*/x * * * *",
        "1,,2 * * * *",
        "-1 * * * *",
    ],
)
def test_invalid_cron_expressions(expr) -> None:
    with pytest.raises(ValueError):
        validate_cron(expr)


def test_next_after_examples() -> None:
    assert next_after("*/15 * * * *", NOW) == datetime(2030, 6, 15, 12, 15, tzinfo=UTC)
    assert next_after("0 3 * * *", NOW) == datetime(2030, 6, 16, 3, 0, tzinfo=UTC)
    # 2030-06-15 is a Saturday; Monday to Friday at 09:30 next fires on Monday the 17th
    assert next_after("30 9 * * 1-5", NOW) == datetime(2030, 6, 17, 9, 30, tzinfo=UTC)
    assert next_after("0 0 1 1 *", NOW) == datetime(2031, 1, 1, tzinfo=UTC)
    assert next_after("0 0 30 2 *", NOW) is None
    # day of month and day of week both restricted: either matches
    assert next_after("0 0 20 * 1", NOW) == datetime(2030, 6, 17, tzinfo=UTC)
    assert next_after("0 0 * * 7", NOW) == datetime(2030, 6, 16, tzinfo=UTC)


def test_due_examples() -> None:
    assert due("0 * * * *", None, NOW)
    assert due("0 * * * *", NOW - timedelta(minutes=61), NOW)
    assert not due("0 * * * *", NOW, NOW + timedelta(minutes=59))
    assert due("0 * * * *", NOW, NOW + timedelta(minutes=60))
    assert not due("0 0 30 2 *", NOW - timedelta(days=1), NOW)


def test_profile_validation_rejects_an_invalid_drift_schedule() -> None:
    validate_profile(GovernanceProfile(drift_schedule="0 2 * * *"), EnvironmentType.development)
    with pytest.raises(ValueError):
        validate_profile(GovernanceProfile(drift_schedule="every day"), EnvironmentType.development)


def test_profile_route_returns_422_for_an_invalid_drift_schedule(world) -> None:
    env = setup_project(world)["envs"]["env"]
    assert put_profile(world, env, required_approvals=1, drift_schedule="every day").status_code == 422
    resp = put_profile(world, env, required_approvals=1, drift_schedule="0 2 * * *")
    assert resp.status_code == 200 and resp.json()["drift_schedule"] == "0 2 * * *"
