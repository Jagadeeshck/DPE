const sources = import.meta.glob<string>(["../**/*.{ts,tsx,css}", "!../**/*.test.{ts,tsx}", "!../test/**"], {
  query: "?raw",
  import: "default",
  eager: true,
});

describe("design tokens only", () => {
  it("scans the source tree", () => {
    expect(Object.keys(sources).length).toBeGreaterThan(10);
  });

  it("has no literal hex colors in source styles or components", () => {
    const offenders = Object.entries(sources)
      .filter(([, text]) => /#[0-9a-fA-F]{3,8}\b/.test(text.replace(/href="#[\w-]+"/g, "")))
      .map(([file]) => file);
    expect(offenders).toEqual([]);
  });
});
