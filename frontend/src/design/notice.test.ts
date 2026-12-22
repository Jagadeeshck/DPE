import py from "../../../src/dpe/notice.py?raw";
import { FIRST_YEAR, OWNER, notice } from "./notice";

describe("notice", () => {
  it("matches the exact text for the first year", () => {
    expect(notice(2026)).toBe("Copyright (c) 2026 KJC InfoTech Limited. All rights reserved. Proprietary software.");
  });

  it("uses a range after the first year", () => {
    expect(notice(2028)).toBe("Copyright (c) 2026-2028 KJC InfoTech Limited. All rights reserved. Proprietary software.");
  });

  it("rejects years before the first year", () => {
    expect(() => notice(FIRST_YEAR - 1)).toThrow();
  });

  it("keeps the format of src/dpe/notice.py", () => {
    expect(py).toContain('OWNER = "KJC InfoTech Limited"');
    expect(py).toContain(`FIRST_YEAR = ${FIRST_YEAR}`);
    expect(py).toContain('f"Copyright (c) {_year_text(year)} {OWNER}. All rights reserved. Proprietary software."');
    expect(OWNER).toBe("KJC InfoTech Limited");
  });
});
