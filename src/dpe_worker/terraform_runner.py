"""Terraform job runner: pre-run checks, render, isolated work directory, init/validate/plan|apply|destroy.

Every Terraform process gets only ``TF_IN_AUTOMATION``, ``TF_INPUT`` and the job's credentials as environment. The
runner never runs ``terraform apply`` itself on its own initiative: it executes the action of a job that the control
plane queued after ``can_apply``. ``build_commands(..., refresh_only=True)`` produces drift commands and never an
apply or destroy (state-backend.md invariant 12).
"""
from __future__ import annotations

import json
import os
import re
import shutil
from collections import deque
from pathlib import Path
from typing import Any, Callable

from dpe.secrets import REDACTED, Redactor, SecretResolver
from dpe.tenancy import TenantContext
from dpe_providers.registry import ProviderRegistry
from dpe_state import ModePolicy, work_dir
from dpe_store.protocol import Repository
from dpe_worker.credentials import CredentialIssuer
from dpe_worker.identity import IdentityVerifier
from dpe_worker.logs import RunLogger
from dpe_worker.models import INTERNAL_ERROR, TERRAFORM_FAILED, VALIDATION_FAILED, Job, JobResult
from dpe_worker.preflight import BackendFactory, PreflightFailure, run_preflight
from dpe_worker.process import ProcessExecutor, ProcessSpec
from dpe_worker.queue import JobQueue

_RETRYABLE = re.compile(
    r"throttl|rate exceeded|rate limit|too ?many ?requests|requestlimitexceeded|timed? ?out|timeout|"
    r"connection (?:reset|refused|closed)|temporarily unavailable|service unavailable|"
    r"error acquiring the state lock|state lock|i/o timeout|no such host|tls handshake|try again", re.I)
_TAIL_LINES = 200
_CHANGING_STEPS = frozenset({"apply", "destroy"})  # once one of these starts, Terraform may have changed the account
_IGNORE = shutil.ignore_patterns(".terraform", "*.tfstate", "*.tfstate.*", ".terraform.lock.hcl", "tfplan")

Command = tuple[str, list[str]]


def build_commands(action: str, *, refresh_only: bool = False) -> list[Command]:
    """Named Terraform argument lists for ``action``. ``refresh_only`` yields ``plan -refresh-only`` only."""
    prepare: list[Command] = [("init", ["init", "-input=false"]), ("validate", ["validate"])]
    if refresh_only or action == "plan":
        args = ["plan", "-input=false"] + (["-refresh-only"] if refresh_only else [])
        return prepare + [("plan", args)]
    if action == "apply":
        return prepare + [("apply", ["apply", "-input=false", "-auto-approve"])]
    if action == "destroy":
        return prepare + [("destroy", ["destroy", "-input=false", "-auto-approve"])]
    raise ValueError(f"unknown job action '{action}'")


def backend_file(block: dict[str, Any]) -> dict[str, Any]:
    """Turn a ``StateBackend.init_config`` block into the content of ``backend.tf.json``.

    The block's ``backend`` key names the Terraform backend type. The ``remote`` backend takes the workspace under
    ``workspaces.name``.
    """
    rest = {k: v for k, v in block.items() if k != "backend"}
    kind = block["backend"]
    if kind == "remote":
        rest["workspaces"] = {"name": rest.pop("workspace")}
    return {"terraform": {"backend": {kind: rest}}}


def classify_retryable(text: str) -> bool:
    """True when Terraform output looks like a network, throttling or lock-contention failure."""
    return _RETRYABLE.search(text) is not None


class TerraformJobRunner:
    """Implements ``JobRunner``. The queue is polled for cancellation."""

    def __init__(self, repository: Repository, registry: ProviderRegistry, executor: ProcessExecutor,
                 issuer: CredentialIssuer, backend_factory: BackendFactory, mode_policy: ModePolicy,
                 queue: JobQueue, work_root: str, terraform_bin: str = "terraform",
                 terraform_root: str | Path | None = None, keep_work_dir: bool = False,
                 identity_verifier: IdentityVerifier | None = None) -> None:
        self._repository = repository
        self._registry = registry
        self._executor = executor
        self._issuer = issuer
        self._backend_factory = backend_factory
        self._mode_policy = mode_policy
        self._queue = queue
        self._work_root = work_root
        # The child env has no PATH, so a bare name must be resolved to an absolute path here.
        self._terraform_bin = shutil.which(terraform_bin) or terraform_bin
        self._terraform_root = Path(terraform_root) if terraform_root else Path(__file__).resolve().parents[2]
        self._keep_work_dir = keep_work_dir
        self._identity_verifier = identity_verifier

    def run(self, job: Job, ctx: TenantContext, secrets: SecretResolver) -> JobResult:
        tenant_repo = self._repository.for_tenant(ctx)
        logger = RunLogger(tenant_repo, job.run_id)
        run = tenant_repo.runs.get(job.run_id)
        blueprint = tenant_repo.blueprints.get(run.blueprint_id) if run is not None else None
        if run is None or blueprint is None:
            return JobResult(False, VALIDATION_FAILED, False, message="run or blueprint not found")
        try:
            outcome = run_preflight(job, ctx, tenant_repo, secrets, self._issuer, self._backend_factory,
                                    self._mode_policy, self._identity_verifier)
        except PreflightFailure as failure:
            logger.log("error", f"pre-run check failed: {failure.code}", code=failure.code, detail=failure.message)
            return JobResult(False, failure.code, failure.retryable, message=failure.message)

        redactor = Redactor().fork(outcome.credentials.secret_values())
        logger = RunLogger(tenant_repo, job.run_id, redactor)
        try:
            adapter = self._registry.get(outcome.account.provider_id)
            artifacts = adapter.render(blueprint, outcome.render_ctx)
            backend_block = outcome.backend.init_config(outcome.render_ctx)
            path = work_dir(ctx.tenant_id, run.project_id, run.environment_id, run.id, root=self._work_root)
            exec_dir = self._prepare(path, artifacts.module_path, artifacts.tfvars, backend_block)
        except (ValueError, KeyError, OSError) as exc:
            logger.log("error", "could not prepare the run", error=type(exc).__name__, detail=str(exc))
            return JobResult(False, VALIDATION_FAILED, False, message=redactor.scrub_text(str(exc)))
        try:
            return self._execute(job, exec_dir, outcome.credentials.env, logger, redactor, run.outputs)
        except OSError as exc:
            logger.log("error", "could not start terraform", error=type(exc).__name__)
            return JobResult(False, INTERNAL_ERROR, False, message=f"could not start terraform ({type(exc).__name__})")
        finally:
            if not self._keep_work_dir:
                shutil.rmtree(path, ignore_errors=True)

    def _prepare(self, path: str, module_path: str, tfvars: dict[str, Any], backend_block: dict[str, Any]) -> str:
        """Create the 0700 work directory, copy the provider's Terraform tree and write tfvars and backend files."""
        module = Path(module_path)
        if module.is_absolute() or ".." in module.parts or len(module.parts) < 3:
            raise ValueError("module path is not a relative provider module path")
        root = Path(path)
        root.mkdir(parents=True, mode=0o700, exist_ok=True)
        os.chmod(root, 0o700)
        source_tree = self._terraform_root / module.parts[0] / module.parts[1]
        if not source_tree.is_dir():
            raise ValueError("provider Terraform directory not found")
        shutil.copytree(source_tree, root / module.parts[0] / module.parts[1], ignore=_IGNORE, dirs_exist_ok=True)
        exec_dir = root / module
        (exec_dir / "terraform.auto.tfvars.json").write_text(json.dumps(tfvars, indent=2), encoding="utf-8")
        (exec_dir / "backend.tf.json").write_text(json.dumps(backend_file(backend_block), indent=2), encoding="utf-8")
        return str(exec_dir)

    def _execute(self, job: Job, exec_dir: str, credentials: Any, logger: RunLogger, redactor: Redactor,
                 existing_outputs: dict[str, Any] | None = None) -> JobResult:
        env_base = {"TF_IN_AUTOMATION": "1", "TF_INPUT": "0", **credentials}
        cancel: Callable[[], bool] = lambda: self._cancel_requested(job)  # noqa: E731
        for name, args in build_commands(job.action):
            tail: deque[str] = deque(maxlen=_TAIL_LINES)

            def on_line(line: str, _tail: deque[str] = tail) -> None:
                _tail.append(line)
                logger.log("info", line, step=name)

            logger.log("info", f"terraform {name} started", step=name)
            result = self._executor.run(ProcessSpec([self._terraform_bin, *args], exec_dir, env_base), on_line, cancel)
            if result.cancelled:
                logger.log("warning", f"terraform {name} cancelled", step=name)
                return JobResult(False, cancelled=True, message="cancelled")
            if result.returncode != 0:
                text = "\n".join(tail)
                retryable = name != "validate" and classify_retryable(text)
                code = VALIDATION_FAILED if name == "validate" else TERRAFORM_FAILED
                logger.log("error", f"terraform {name} failed", step=name, exit_code=result.returncode,
                           retryable=retryable)
                return JobResult(False, code, retryable, message=redactor.scrub_text(f"terraform {name} failed"),
                                 change_started=name in _CHANGING_STEPS)
        outputs = self._outputs(exec_dir, env_base, redactor, cancel) if job.action == "apply" else {}
        logger.log("info", f"{job.action} completed")
        # The API stored values on the run (a plan's cost_estimate): the terminal transition replaces outputs.
        return JobResult(True, outputs={**(existing_outputs or {}), **outputs}, message="ok")

    def _outputs(self, exec_dir: str, env: dict[str, str], redactor: Redactor,
                 cancel: Callable[[], bool]) -> dict[str, Any]:
        lines: list[str] = []
        result = self._executor.run(ProcessSpec([self._terraform_bin, "output", "-json"], exec_dir, env),
                                    lines.append, cancel)
        if result.returncode != 0:
            return {}
        try:
            raw = json.loads("\n".join(lines))
        except ValueError:
            return {}
        outputs: dict[str, Any] = {}
        for name, item in (raw.items() if isinstance(raw, dict) else []):
            sensitive = isinstance(item, dict) and item.get("sensitive") is True
            value = item.get("value") if isinstance(item, dict) else item
            outputs[str(name)] = REDACTED if sensitive else redactor.scrub(value)
        return redactor.scrub(outputs)

    def _cancel_requested(self, job: Job) -> bool:
        current = self._queue.get(job.id)
        return current is not None and current.cancel_requested
