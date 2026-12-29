import { chmodSync, existsSync } from "node:fs";
import { resolve } from "node:path";

const cliPath = resolve(import.meta.dirname, "..", "dist", "cli.js");
if (existsSync(cliPath)) {
  chmodSync(cliPath, 0o755);
}
