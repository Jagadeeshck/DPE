import { ApiError } from "./client";
/** Human messages for contract conflict and validation codes. */
export const ERROR_MESSAGES: Record<string, string> = {
  governance_blocked:
    "Governance blocks this change: a freeze, change window, predecessor or policy condition is not met. Open the change request to see the unmet conditions.",
  approval_required: "An approved approval of the matching type is required before this can be applied.",
  approvals_incomplete: "Not enough distinct approvers have approved yet. Ask another approver to review the plan.",
  standing_approval_prohibited:
    "Standing approvals are not allowed for this environment. Production environments forbid them by default.",
  plan_stale: "The plan is out of date because the blueprint changed. Create a new plan and request approval again.",
  ticket_invalid:
    "The change ticket is not valid. It must be approved or scheduled, inside its planned window, and linked to this change request. Fix the ticket in ServiceNow or attach a valid ticket number.",
  ticket_unverified:
    "The ticket system could not be reached, so the ticket is unverified. Retry later or use break-glass if this is an emergency.",
  external_write_prohibited: "Writing to external production platforms is not allowed by this environment's profile.",
  separation_of_duties: "Separation of duties: the requester cannot decide on their own request.",
  tenant_suspended: "Your tenant is suspended. The console is read-only.",
  plugin_rejected: "The plugin was rejected: it is unsigned or its signature is not valid. Only signed connector plugins can be installed.",
  forbidden: "Your role does not allow this action.",
  not_found: "That item does not exist.",
};
/** Message for any thrown value. Falls back to the code and server message, never to raw bodies. */
export function describeError(e: unknown): string {
  if (e instanceof ApiError) {
    const known = ERROR_MESSAGES[e.code];
    if (known) return known;
    return e.message && e.message !== e.code ? `${e.code}: ${e.message}` : e.code;
  }
  return "Request failed.";
}
