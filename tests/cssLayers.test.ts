import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

// DESIGN.md §11, U8: every rule is in a cascade layer, in one declared order.
const read = (path: string) =>
  readFileSync(new URL(`../web/src/${path}`, import.meta.url), "utf8");
const topLevel = (css: string) =>
  css
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .split("\n")
    .filter((line) => line && !/^\s/.test(line) && line !== "}");

test("tokens.css declares the layers' order before anything else", () => {
  const first = topLevel(read("tokens.css"))[0];
  assert.equal(
    first,
    "@layer reset, tokens, base, components, views, station;",
  );
});

test("every app stylesheet puts all its rules in a layer", () => {
  for (const [file, layers] of [
    ["style.css", ["reset", "base", "components"]],
    ["observatory.css", ["views"]],
    ["evidence.css", ["views"]],
    ["station/station.css", ["station"]],
  ] as const)
    assert.deepEqual(
      topLevel(read(file)),
      layers.map((layer) => `@layer ${layer} {`),
      file,
    );
});

test("main.tsx imports the tokens and the base sheet before any component", () => {
  const imports = read("main.tsx")
    .split("\n")
    .filter((line) => line.startsWith("import "));
  assert.deepEqual(imports.slice(0, 2), [
    'import "./tokens.css";',
    'import "./style.css";',
  ]);
});
