// Which Khipu a browser check opens. A base given on the command line wins. Without one, the
// check opens the Khipu port of the supervisor's config: KHIPU_CONFIG when it is set, as for
// scripts/stack.py, otherwise scripts/stack.toml in this checkout. With neither it refuses
// rather than guess a port, because on an operator's computer a fixed default can be the
// Khipu that holds their own listening.
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

// The `khipu` port of the [ports] table. A config that still names it by a former key gets
// the refusal below rather than a guess.
export function khipuPort(text) {
  let inPorts = false;
  let port = null;
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.replace(/#.*$/, "").trim();
    if (line.startsWith("[")) {
      inPorts = /^\[\s*ports\s*\]$/.test(line);
      continue;
    }
    const match = inPorts && line.match(/^khipu\s*=\s*(\d+)$/);
    if (match) port = Number(match[1]);
  }
  return Number.isInteger(port) && port >= 1 && port <= 65535 ? port : null;
}

export function khipuBase(explicit, { env = process.env, read = readFileSync } = {}) {
  if (explicit) return explicit.replace(/\/$/, "");
  const config =
    env.KHIPU_CONFIG || join(dirname(fileURLToPath(import.meta.url)), "stack.toml");
  let port = null;
  try {
    port = khipuPort(read(config, "utf8"));
  } catch {
    port = null;
  }
  if (port === null) {
    throw new Error(
      `No Khipu to open: give its base URL as the first argument, or configure [ports] khipu in ${config}.`,
    );
  }
  return `http://127.0.0.1:${port}`;
}

// For the scripts themselves: the base, or a usage error and exit status 2.
export function baseOrExit(explicit) {
  try {
    return khipuBase(explicit);
  } catch (error) {
    console.error(error.message);
    process.exit(2);
  }
}
