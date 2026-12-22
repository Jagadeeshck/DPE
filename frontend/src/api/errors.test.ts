import { describe, expect, it } from "vitest";
import { ApiError } from "./client";
import { describeError, ERROR_MESSAGES } from "./errors";
describe("describeError", () => {
  it.each([
    "governance_blocked",
    "approval_required",
    "approvals_incomplete",
    "standing_approval_prohibited",
    "ticket_invalid",
    "ticket_unverified",
  ])("maps %s to a human message", (code) => {
    const text = describeError(new ApiError(409, code));
    expect(text).toBe(ERROR_MESSAGES[code]);
    expect(text).not.toBe(code);
    expect(text.length).toBeGreaterThan(30);
  });
  it("falls back to code and server message", () => {
    expect(describeError(new ApiError(500, "weird", "boom"))).toBe("weird: boom");
    expect(describeError(new ApiError(500, "weird"))).toBe("weird");
    expect(describeError(new Error("x"))).toBe("Request failed.");
  });
});
