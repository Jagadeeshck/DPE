"""Scanner report importers (requirement 19.6): SARIF, CycloneDX, SPDX, Trivy-style image JSON and gitleaks JSON.

Secret scanners contribute only the rule, the location and a generic title. The matched secret text is never
read into a ``SecurityFinding``.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from dpe_obs.delivery.models import SecurityFinding

MAX_BODY_BYTES = 10_000_000
MAX_FINDINGS = 10_000
FORMATS = ("sarif", "cyclonedx", "spdx", "trivy", "gitleaks")


class FindingImportError(ValueError):
    """The report is too large, not JSON, or not a supported format."""


@dataclass
class ImportResult:
    format: str
    findings: list[SecurityFinding] = field(default_factory=list)
    components: int = 0


def detect_format(document: Any) -> str | None:
    if isinstance(document, list):
        if document and all(isinstance(i, dict) and "RuleID" in i for i in document):
            return "gitleaks"
        return None
    if not isinstance(document, dict):
        return None
    if isinstance(document.get("runs"), list) and ("sarif" in str(document.get("$schema", "")).lower()
                                                   or document.get("version") == "2.1.0"):
        return "sarif"
    if document.get("bomFormat") == "CycloneDX":
        return "cyclonedx"
    if "spdxVersion" in document:
        return "spdx"
    if isinstance(document.get("Results"), list) or "ArtifactName" in document:
        return "trivy"
    return None


def _severity(value: Any) -> str:
    text = str(value or "").strip().lower()
    if text in ("critical", "high", "medium", "low", "info"):
        return text
    return {"error": "high", "warning": "medium", "note": "low", "moderate": "medium"}.get(text, "info")


def _score_severity(score: Any) -> str | None:
    try:
        value = float(score)
    except (TypeError, ValueError):
        return None
    if value >= 9.0:
        return "critical"
    if value >= 7.0:
        return "high"
    if value >= 4.0:
        return "medium"
    return "low" if value > 0 else "info"


def _dicts(value: Any) -> list[dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _import_sarif(doc: dict[str, Any], make: Any, kind: str | None) -> ImportResult:
    result = ImportResult(format="sarif")
    for run in _dicts(doc.get("runs")):
        tool = str((run.get("tool") or {}).get("driver", {}).get("name") or "sarif")
        for item in _dicts(run.get("results")):
            location = None
            places = _dicts(item.get("locations"))
            if places:
                physical = places[0].get("physicalLocation") or {}
                uri = (physical.get("artifactLocation") or {}).get("uri")
                line = (physical.get("region") or {}).get("startLine")
                location = f"{uri}:{line}" if uri and line else uri
            severity = _score_severity((item.get("properties") or {}).get("security-severity")) \
                or _severity(item.get("level") or "warning")
            rule = str(item.get("ruleId") or "unknown")
            title = str((item.get("message") or {}).get("text") or rule)
            result.findings.append(make(tool, kind or "sast", rule, severity, title, location))
    return result


def _import_cyclonedx(doc: dict[str, Any], make: Any, kind: str | None) -> ImportResult:
    result = ImportResult(format="cyclonedx", components=len(_dicts(doc.get("components"))))
    for vuln in _dicts(doc.get("vulnerabilities")):
        ratings = _dicts(vuln.get("ratings"))
        severity = _severity(ratings[0].get("severity")) if ratings else "info"
        affects = _dicts(vuln.get("affects"))
        location = str(affects[0].get("ref")) if affects and affects[0].get("ref") else None
        rule = str(vuln.get("id") or "unknown")
        tool = str((vuln.get("source") or {}).get("name") or "cyclonedx")
        result.findings.append(make(tool, kind or "dependency", rule, severity,
                                    str(vuln.get("description") or rule)[:200], location))
    return result


def _import_spdx(doc: dict[str, Any]) -> ImportResult:
    return ImportResult(format="spdx", components=len(_dicts(doc.get("packages"))))


def _import_trivy(doc: dict[str, Any], make: Any, kind: str | None) -> ImportResult:
    result = ImportResult(format="trivy")
    for entry in _dicts(doc.get("Results")):
        target = str(entry.get("Target") or "") or None
        for vuln in _dicts(entry.get("Vulnerabilities")):
            rule = str(vuln.get("VulnerabilityID") or "unknown")
            package = f"{vuln.get('PkgName')}@{vuln.get('InstalledVersion')}" if vuln.get("PkgName") else target
            result.findings.append(make("trivy", kind or "container", rule, _severity(vuln.get("Severity")),
                                        str(vuln.get("Title") or rule), package))
        for item in _dicts(entry.get("Misconfigurations")):
            rule = str(item.get("ID") or "unknown")
            result.findings.append(make("trivy", kind or "iac", rule, _severity(item.get("Severity")),
                                        str(item.get("Title") or rule), target))
        for item in _dicts(entry.get("Secrets")):
            rule = str(item.get("RuleID") or "unknown")
            line = item.get("StartLine")
            result.findings.append(make("trivy", "secret", rule, _severity(item.get("Severity") or "high"),
                                        str(item.get("Title") or rule), f"{target}:{line}" if line else target))
    return result


def _import_gitleaks(doc: list[dict[str, Any]], make: Any, kind: str | None) -> ImportResult:
    result = ImportResult(format="gitleaks")
    for item in doc:
        rule = str(item.get("RuleID") or "unknown")
        file, line = item.get("File"), item.get("StartLine")
        location = f"{file}:{line}" if file and line else (str(file) if file else None)
        # Secret, Match and Fingerprint are deliberately not read.
        result.findings.append(make("gitleaks", "secret", rule, "high", str(item.get("Description") or rule), location))
    return result


def import_findings(raw: bytes | str | dict[str, Any] | list[Any], *, project_id: str, observed_at: datetime,
                    environment_id: str | None = None, resource_id: str | None = None,
                    kind: str | None = None) -> ImportResult:
    """Parse a scanner report. Raises ``FindingImportError`` for oversized, malformed or unsupported input."""
    if isinstance(raw, (bytes, str)):
        if len(raw) > MAX_BODY_BYTES:
            raise FindingImportError("report is too large")
        try:
            document = json.loads(raw)
        except ValueError as exc:
            raise FindingImportError("report is not valid JSON") from exc
    else:
        document = raw
    detected = detect_format(document)
    if detected is None:
        raise FindingImportError("report format is not supported")
    if kind is not None and kind not in ("sast", "dependency", "container", "iac", "secret"):
        raise FindingImportError("unknown finding kind")

    def make(tool: str, finding_kind: str, rule: str, severity: str, title: str, location: str | None) -> Any:
        return SecurityFinding(tool=tool[:100], kind=finding_kind, rule_id=rule[:200], severity=severity,
                               title=title, location=location, project_id=project_id,
                               environment_id=environment_id, resource_id=resource_id, observed_at=observed_at)

    try:
        if detected == "sarif":
            result = _import_sarif(document, make, kind)
        elif detected == "cyclonedx":
            result = _import_cyclonedx(document, make, kind)
        elif detected == "spdx":
            result = _import_spdx(document)
        elif detected == "trivy":
            result = _import_trivy(document, make, kind)
        else:
            result = _import_gitleaks(document, make, kind)
    except (ValueError, AttributeError, TypeError) as exc:
        raise FindingImportError("report could not be read") from exc
    if len(result.findings) > MAX_FINDINGS:
        raise FindingImportError("report has too many findings")
    return result


__all__ = ["FORMATS", "FindingImportError", "ImportResult", "detect_format", "import_findings"]
