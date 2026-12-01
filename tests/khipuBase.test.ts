import { readdirSync, readFileSync } from "node:fs";
import { test } from "node:test";
import assert from "node:assert/strict";
// @ts-expect-error: a plain ESM script, measured here as it is run.
import { khipuBase, khipuPort } from "../scripts/khipu_base.mjs";

const config = (ports: string) =>
  `operator_root = "/absolute/private/path"\ntailnet_origins = []\n\n[ports]\n${ports}\n\n[profiles]\noida = "stub"\n`;
const reading =
  (text: string, seen: string[] = []) =>
  (path: string) => {
    seen.push(path);
    return text;
  };

test("an explicit base wins and loses its trailing slash", () => {
  const read = () => {
    throw new Error("the config is not read when a base is given");
  };
  assert.equal(
    khipuBase("http://127.0.0.1:5388/", { env: {}, read }),
    "http://127.0.0.1:5388",
  );
});

test("without a base, the Khipu port comes from the config's [ports] table", () => {
  const seen: string[] = [];
  const read = reading(
    config("khipu = 5388  # experiments\noida = 8965"),
    seen,
  );
  assert.equal(
    khipuBase(undefined, { env: {}, read }),
    "http://127.0.0.1:5388",
  );
  assert.match(seen[0], /scripts\/stack\.toml$/);
  const named: string[] = [];
  khipuBase(undefined, {
    env: { KHIPU_CONFIG: "/absolute/other.toml" },
    read: reading(config("khipu = 5188"), named),
  });
  assert.deepEqual(named, ["/absolute/other.toml"]);
});

test("only [ports] khipu counts, and nothing found refuses", () => {
  assert.equal(khipuPort(config("oida = 8965\nkhipu = 5388")), 5388);
  assert.equal(khipuPort("khipu = 5288\n[profiles]\nkhipu = 5288\n"), null);
  assert.equal(khipuPort(config("khipu = 99999")), null);
  const missing = () => {
    throw Object.assign(new Error("absent"), { code: "ENOENT" });
  };
  assert.throws(
    () => khipuBase(undefined, { env: {}, read: missing }),
    /first argument/,
  );
  assert.throws(
    () =>
      khipuBase(undefined, { env: {}, read: reading(config("oida = 8965")) }),
    /\[ports\] khipu/,
  );
});

test("no browser check keeps a fixed default port", () => {
  const scripts = new URL("../scripts/", import.meta.url);
  const checks = readdirSync(scripts).filter(
    (name) =>
      name.endsWith("_browser_checks.mjs") || name === "style_snapshot.mjs",
  );
  assert.ok(checks.length >= 8);
  for (const name of checks) {
    const text = readFileSync(new URL(name, scripts), "utf8");
    assert.match(text, /baseOrExit\(/, name);
    assert.doesNotMatch(text, /\?\?\s*"http:\/\/127\.0\.0\.1:|5288/, name);
  }
});
