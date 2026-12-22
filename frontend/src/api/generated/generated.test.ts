import { describe, expect, it } from "vitest";
import { generateApi } from "../../../scripts/generate-api.mjs";
import operationsOnDisk from "./operations.ts?raw";
import schemaOnDisk from "./schema.ts?raw";

describe("generated API client", () => {
  it("is up to date with docs/contracts/rest-api-v1.yaml (run `npm run generate:api`)", async () => {
    const files = await generateApi();
    expect(schemaOnDisk, "schema.ts is stale").toBe(files["schema.ts"]);
    expect(operationsOnDisk, "operations.ts is stale").toBe(files["operations.ts"]);
  });
});
