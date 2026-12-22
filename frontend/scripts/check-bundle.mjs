// Fails when the main JS chunk in dist/assets exceeds 300 kB gzipped.
// Stand-in for the Lighthouse paint budget (Lighthouse CI is tracked as WS10 follow-up).
import { readdirSync, readFileSync } from "node:fs";
import { gzipSync } from "node:zlib";
import { join } from "node:path";
const LIMIT = 300 * 1024;
const dir = new URL("../dist/assets", import.meta.url).pathname;
let files;
try {
  files = readdirSync(dir).filter((f) => f.endsWith(".js"));
} catch {
  console.error("dist/assets not found. Run npm run build first.");
  process.exit(1);
}
let failed = false;
for (const f of files) {
  const size = gzipSync(readFileSync(join(dir, f))).length;
  console.log(`${f}: ${(size / 1024).toFixed(1)} kB gzipped`);
  if (size > LIMIT) failed = true;
}
if (failed) {
  console.error("A JS chunk exceeds 300 kB gzipped.");
  process.exit(1);
}
