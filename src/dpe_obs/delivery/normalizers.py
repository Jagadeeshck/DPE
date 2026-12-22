"""Normalizers from CI/CD webhook payloads to ``DeliveryEvent`` (requirement 19.3).

A normalizer reads only the payload fields it needs. It never reads a tenant from the payload.
"""
from __future__ import annotations

from datetime import timedelta
from typing import Any, Callable, Mapping

from dpe_obs.delivery.models import DeliveryEvent, environment_type_for, parse_time


class NormalizeError(ValueError):
    """The payload is not a usable event for this source."""


def _dig(node: Any, *path: str) -> Any:
    for part in path:
        if not isinstance(node, dict):
            return None
        node = node.get(part)
    return node


def _text(value: Any) -> str | None:
    if value is None or isinstance(value, (dict, list)):
        return None
    text = str(value).strip()
    return text or None


def _require(value: Any, what: str) -> str:
    text = _text(value)
    if text is None:
        raise NormalizeError(f"payload has no {what}")
    return text


def _duration(started: Any, finished: Any) -> float | None:
    if started is None or finished is None:
        return None
    seconds = (finished - started).total_seconds()
    return seconds if seconds >= 0 else None


def _event(**fields: Any) -> DeliveryEvent:
    try:
        return DeliveryEvent(**fields)
    except ValueError as exc:
        raise NormalizeError("payload fields are not valid") from exc


# -- GitHub Actions ---------------------------------------------------------------------------------------------

_GITHUB_CONCLUSIONS = {"success": "succeeded", "failure": "failed", "timed_out": "failed",
                       "startup_failure": "failed", "cancelled": "cancelled", "skipped": "cancelled",
                       "neutral": "succeeded"}
_GITHUB_DEPLOY_STATES = {"success": "succeeded", "failure": "failed", "error": "failed", "inactive": "cancelled",
                         "in_progress": "running", "queued": "running", "pending": "running"}


def normalize_github(payload: dict[str, Any], headers: Mapping[str, str] | None = None) -> list[DeliveryEvent]:
    repository = _text(_dig(payload, "repository", "full_name"))
    if isinstance(payload.get("workflow_run"), dict):
        run = payload["workflow_run"]
        started, finished = parse_time(run.get("run_started_at")), parse_time(run.get("updated_at"))
        completed = run.get("status") == "completed"
        status = _GITHUB_CONCLUSIONS.get(str(run.get("conclusion")), "failed") if completed else "running"
        return [_event(
            source="github", kind="pipeline", run_id=_require(run.get("id"), "workflow run id"),
            project_id=_require(repository, "repository"), status=status, pipeline=_text(run.get("name")),
            branch=_text(run.get("head_branch")), commit=_text(run.get("head_sha")),
            commit_time=parse_time(_dig(run, "head_commit", "timestamp")), started_at=started,
            finished_at=finished if completed else None,
            duration_seconds=_duration(started, finished) if completed else None,
            error=_text(run.get("conclusion")) if status == "failed" else None,
        )]
    if isinstance(payload.get("deployment_status"), dict) and isinstance(payload.get("deployment"), dict):
        deployment, state = payload["deployment"], payload["deployment_status"]
        environment = _text(state.get("environment")) or _text(deployment.get("environment"))
        status = _GITHUB_DEPLOY_STATES.get(str(state.get("state")), "running")
        started, stamp = parse_time(deployment.get("created_at")), parse_time(state.get("created_at"))
        finished = stamp if status != "running" else None
        return [_event(
            source="github", kind="deployment", run_id=_require(deployment.get("id"), "deployment id"),
            project_id=_require(repository, "repository"), environment_id=environment,
            environment_type=environment_type_for(environment), status=status, branch=_text(deployment.get("ref")),
            commit=_text(deployment.get("sha")), started_at=started, finished_at=finished,
            duration_seconds=_duration(started, finished),
            error=_text(state.get("description")) if status == "failed" else None,
        )]
    raise NormalizeError("payload is not a GitHub workflow_run or deployment_status event")


# -- GitLab CI --------------------------------------------------------------------------------------------------

_GITLAB_STATUS = {"success": "succeeded", "passed": "succeeded", "failed": "failed", "canceled": "cancelled",
                  "cancelled": "cancelled", "skipped": "cancelled"}


def normalize_gitlab(payload: dict[str, Any], headers: Mapping[str, str] | None = None) -> list[DeliveryEvent]:
    attrs = payload.get("object_attributes")
    if payload.get("object_kind") != "pipeline" or not isinstance(attrs, dict):
        raise NormalizeError("payload is not a GitLab pipeline event")
    status = _GITLAB_STATUS.get(str(attrs.get("status")), "running")
    builds = [b for b in payload.get("builds") or [] if isinstance(b, dict)]
    failed = next((b for b in builds if b.get("status") == "failed"), None)
    environment = next((_text(_dig(b, "environment", "name")) for b in builds if _dig(b, "environment", "name")), None)
    started, finished = parse_time(attrs.get("created_at")), parse_time(attrs.get("finished_at"))
    finished = finished if status != "running" else None
    duration = attrs.get("duration")
    return [_event(
        source="gitlab", kind="deployment" if environment else "pipeline",
        run_id=_require(attrs.get("id"), "pipeline id"),
        project_id=_require(_dig(payload, "project", "path_with_namespace"), "project"), environment_id=environment,
        environment_type=environment_type_for(environment), status=status, branch=_text(attrs.get("ref")),
        commit=_text(attrs.get("sha")), commit_time=parse_time(_dig(payload, "commit", "timestamp")),
        started_at=started, finished_at=finished,
        duration_seconds=float(duration) if isinstance(duration, (int, float)) and duration >= 0
        else _duration(started, finished),
        failure_step=_text(failed.get("name")) if failed else None,
        error=_text(failed.get("failure_reason")) if failed else None,
    )]


# -- Jenkins (Notification plugin JSON) ------------------------------------------------------------------------

_JENKINS_STATUS = {"SUCCESS": "succeeded", "FAILURE": "failed", "UNSTABLE": "failed", "ABORTED": "cancelled",
                   "NOT_BUILT": "cancelled"}


def normalize_jenkins(payload: dict[str, Any], headers: Mapping[str, str] | None = None) -> list[DeliveryEvent]:
    build = payload.get("build")
    if not isinstance(build, dict):
        raise NormalizeError("payload is not a Jenkins notification")
    done = str(build.get("phase")) in ("COMPLETED", "FINALIZED")
    status = _JENKINS_STATUS.get(str(build.get("status")), "failed") if done else "running"
    started = parse_time(build.get("timestamp"))
    duration_ms = build.get("duration")
    duration = float(duration_ms) / 1000.0 if isinstance(duration_ms, (int, float)) and duration_ms >= 0 else None
    finished = None
    if done and started is not None and duration is not None:
        finished = started + timedelta(seconds=duration)
    environment = _text(payload.get("environment"))
    return [_event(
        source="jenkins", kind="deployment" if environment else "pipeline",
        run_id=_require(build.get("number"), "build number"), project_id=_require(payload.get("name"), "job name"),
        environment_id=environment, environment_type=environment_type_for(environment), status=status,
        pipeline=_text(payload.get("name")), branch=_text(_dig(build, "scm", "branch")),
        commit=_text(_dig(build, "scm", "commit")), started_at=started, finished_at=finished,
        duration_seconds=duration, error=_text(build.get("status")) if status == "failed" else None,
    )]


# -- Azure DevOps -----------------------------------------------------------------------------------------------

_AZURE_RESULTS = {"succeeded": "succeeded", "partiallysucceeded": "failed", "failed": "failed",
                  "canceled": "cancelled", "cancelled": "cancelled"}


def normalize_azuredevops(payload: dict[str, Any], headers: Mapping[str, str] | None = None) -> list[DeliveryEvent]:
    resource = payload.get("resource")
    if payload.get("eventType") != "build.complete" or not isinstance(resource, dict):
        raise NormalizeError("payload is not an Azure DevOps build.complete event")
    status = _AZURE_RESULTS.get(str(resource.get("result")).lower(), "failed")
    started, finished = parse_time(resource.get("startTime")), parse_time(resource.get("finishTime"))
    project = _text(_dig(resource, "repository", "name")) or _text(_dig(resource, "project", "name"))
    return [_event(
        source="azuredevops", kind="pipeline", run_id=_require(resource.get("id"), "build id"),
        project_id=_require(project, "project"), status=status, pipeline=_text(_dig(resource, "definition", "name")),
        branch=_text(resource.get("sourceBranch")), commit=_text(resource.get("sourceVersion")), started_at=started,
        finished_at=finished, duration_seconds=_duration(started, finished),
        error=_text(resource.get("result")) if status == "failed" else None,
    )]


Normalizer = Callable[[dict[str, Any], Mapping[str, str] | None], list[DeliveryEvent]]
NORMALIZERS: dict[str, Normalizer] = {
    "github": normalize_github,
    "gitlab": normalize_gitlab,
    "jenkins": normalize_jenkins,
    "azuredevops": normalize_azuredevops,
}
