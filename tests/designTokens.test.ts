import { readdirSync, readFileSync } from "node:fs";
import { test } from "node:test";
import assert from "node:assert/strict";
// @ts-expect-error: a plain ESM script, measured here as it is run.
import { css, measure, readTokens } from "../scripts/design_tokens.mjs";

const markdown = readFileSync(new URL("../DESIGN.md", import.meta.url), "utf8");
const tokens = readTokens(markdown);

test("every colour gate in DESIGN.md passes in both themes", () => {
  for (const theme of ["light", "dark"]) {
    const failing = measure(tokens, theme).filter(
      (row: { pass: boolean }) => !row.pass,
    );
    assert.deepEqual(failing, [], `${theme} gates fail`);
  }
});

test("DESIGN.md's readable tables state the same colours as its token block", () => {
  const rows = [
    ...markdown.matchAll(
      /^\| [^|]+ \| `--([a-z-]+)` \| `(#[0-9a-f]{6})`[^|]*\| `(#[0-9a-f]{6})`/gm,
    ),
  ];
  assert.ok(rows.length >= 15);
  for (const [, name, light, dark] of rows) {
    assert.equal(tokens.themes.light[name], light, `--${name} light`);
    assert.equal(tokens.themes.dark[name], dark, `--${name} dark`);
  }
  const owners = [
    ...markdown.matchAll(
      /^\| ([A-Z][a-z]+) \([^)]*\) \| `(#[0-9a-f]{6})` \| `(#[0-9a-f]{6})` \|/gm,
    ),
  ];
  assert.equal(owners.length, tokens.owners.order.length);
  for (const [, label, light, dark] of owners) {
    const name = label.toLowerCase();
    assert.equal(tokens.owners.light[name], light, `${name} light`);
    assert.equal(tokens.owners.dark[name], dark, `${name} dark`);
  }
});

test("web/src/tokens.css is what DESIGN.md's block generates", () => {
  const generated = readFileSync(
    new URL("../web/src/tokens.css", import.meta.url),
    "utf8",
  );
  assert.equal(generated, css(tokens));
});

test("no stylesheet or component spells a colour outside the tokens", () => {
  const root = new URL("../web/src/", import.meta.url);
  const files = readdirSync(root, { recursive: true, encoding: "utf8" }).filter(
    (name) =>
      /\.(css|tsx?)$/.test(name) &&
      name !== "tokens.css" &&
      !name.endsWith(".test.ts"),
  );
  const found = files.flatMap((name) => {
    const text = readFileSync(new URL(name, root), "utf8").replace(
      /\/\*[\s\S]*?\*\//g,
      "",
    );
    return [
      ...text.matchAll(
        /(?<![\w&-])#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?(?:[0-9a-fA-F]{2})?\b/g,
      ),
    ]
      .filter((m) => !/^#\d+$/.test(m[0]) || /[a-f]/i.test(m[0]))
      .map((m) => `${name}: ${m[0]}`);
  });
  assert.deepEqual(found, []);
});
