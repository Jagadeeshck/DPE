"""SRE operations: SLOs, Alert_Zero grouping, on-call, standing approvals, Night_Shift and handover reports."""

from dpe_obs.sre.alert_zero import AlertCorrelator, fingerprint
from dpe_obs.sre.approvals import StandingApprovalProhibited, authorize_runbook_action, create_standing_approval
from dpe_obs.sre.handover import build_handover, build_handover_content
from dpe_obs.sre.management import AlertRuleSpec, AnomalyJobSpec, CaseSpec, KibanaApi, SreManager
from dpe_obs.sre.memory import InMemorySreRepository
from dpe_obs.sre.models import (
    Alert,
    AlertZeroMetrics,
    ApprovedChangeWindow,
    HandoverContent,
    HandoverReport,
    OnCallResolution,
    OnCallSchedule,
    OnCallShift,
    ResourceInfo,
    Runbook,
    RunbookAction,
    RunbookJob,
    Slo,
    SloStatus,
    StandingApproval,
    StandingApprovalRequest,
    StandingScope,
    TriageRecord,
)
from dpe_obs.sre.nightshift import NightShiftConfig, NightShiftScheduler, is_outside_business_hours
from dpe_obs.sre.oncall import resolve_oncall
from dpe_obs.sre.protocols import (
    AuditSink,
    ChangeWindowSource,
    IncidentAnalyzer,
    IncidentSink,
    Notifier,
    ProfileLookup,
    ResourceLocator,
    WorkerQueue,
)
from dpe_obs.sre.runbooks import RunbookCatalog
from dpe_obs.sre.slo import SloMonitor, compute_slo

__all__ = [
    "Alert",
    "AlertCorrelator",
    "AlertRuleSpec",
    "AlertZeroMetrics",
    "AnomalyJobSpec",
    "ApprovedChangeWindow",
    "AuditSink",
    "CaseSpec",
    "ChangeWindowSource",
    "HandoverContent",
    "HandoverReport",
    "InMemorySreRepository",
    "IncidentAnalyzer",
    "IncidentSink",
    "KibanaApi",
    "NightShiftConfig",
    "NightShiftScheduler",
    "Notifier",
    "OnCallResolution",
    "OnCallSchedule",
    "OnCallShift",
    "ProfileLookup",
    "ResourceInfo",
    "ResourceLocator",
    "Runbook",
    "RunbookAction",
    "RunbookCatalog",
    "RunbookJob",
    "Slo",
    "SloMonitor",
    "SloStatus",
    "SreManager",
    "StandingApproval",
    "StandingApprovalProhibited",
    "StandingApprovalRequest",
    "StandingScope",
    "TriageRecord",
    "WorkerQueue",
    "authorize_runbook_action",
    "build_handover",
    "build_handover_content",
    "compute_slo",
    "create_standing_approval",
    "fingerprint",
    "is_outside_business_hours",
    "resolve_oncall",
]
