// Capture declared inputs before TypeScript/Vite, then seal each reader's bytes.
import { execFileSync } from "node:child_process";
import { existsSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const python = existsSync(".venv/bin/python") ? ".venv/bin/python" : "python3";
execFileSync(python, ["scripts/check_toolchain.py"], { stdio: "inherit" });
const scratch = mkdtempSync(join(tmpdir(), "khipu-build-"));
const snapshot = join(scratch, "inputs.json");
const identity = (mode, ...args) =>
  execFileSync(
    python,
    ["src/khipu/build_identity.py", mode, "--snapshot", snapshot, ...args],
    { stdio: "inherit" },
  );
const artifactOnly = process.argv.includes("--artifact-only");
try {
  identity("capture");
  execFileSync("node_modules/.bin/tsc", ["--noEmit"], { stdio: "inherit" });
  if (!artifactOnly)
    execFileSync("node_modules/.bin/vite", ["build"], { stdio: "inherit" });
  execFileSync(
    "node_modules/.bin/vite",
    ["build", "--config", "vite.artifact.config.ts"],
    { stdio: "inherit" },
  );
  identity("seal", ...(artifactOnly ? ["--reader", "dist-artifact"] : []));
  identity("verify", ...(artifactOnly ? ["--reader", "dist-artifact"] : []));
} finally {
  rmSync(scratch, { recursive: true, force: true });
}
