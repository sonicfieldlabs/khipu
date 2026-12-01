// DESIGN.md's colour tokens, read from its one JSON block and measured.
//
// Text tokens must clear WCAG 4.5:1 on every surface they sit on, control boundaries 3:1
// (WCAG 1.4.11), and the owner hues must stay apart in their fixed order under normal vision
// (OKLab ΔE×100 ≥ 15) and simulated protanopia and deuteranopia (Machado, Oliveira and
// Fernandes 2009, severity 1.0; ΔE ≥ 8), and away from the reserved status and action colours.
// These thresholds follow the method the owner hues were chosen by; the numbers are its.
//
// usage: node scripts/design_tokens.mjs [DESIGN.md] [--check | --css]
//   prints the measured tables as Markdown; --check exits 1 when a gate fails;
//   --css prints the tokens layer that web/src/tokens.css holds.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

export function readTokens(markdown) {
  const block = markdown.match(/<!-- tokens:begin -->\s*```json\n([\s\S]*?)\n```\s*<!-- tokens:end -->/);
  if (!block) throw new Error("DESIGN.md has no tokens block");
  return JSON.parse(block[1]);
}

const channel = (hex, i) => {
  const v = parseInt(hex.slice(1 + 2 * i, 3 + 2 * i), 16) / 255;
  return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
};
const linear = (hex) => [0, 1, 2].map((i) => channel(hex, i));
const luminance = (rgb) => 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2];
export const contrast = (a, b) => {
  const [x, y] = [luminance(linear(a)), luminance(linear(b))].sort((p, q) => q - p);
  return (x + 0.05) / (y + 0.05);
};
const MACHADO = {
  protan: [[0.152286, 1.052583, -0.204868], [0.114503, 0.786281, 0.099216], [-0.003882, -0.048116, 1.051998]],
  deutan: [[0.367322, 0.860646, -0.227968], [0.280085, 0.672501, 0.047413], [-0.01182, 0.04294, 0.968881]],
};
const simulate = (rgb, kind) =>
  kind ? MACHADO[kind].map((row) => Math.min(1, Math.max(0, row[0] * rgb[0] + row[1] * rgb[1] + row[2] * rgb[2]))) : rgb;
const oklab = ([r, g, b]) => {
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b);
  const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b);
  const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
  return [0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s, 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s, 0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s];
};
export const deltaE = (a, b, kind) => {
  const [x, y] = [oklab(simulate(linear(a), kind)), oklab(simulate(linear(b), kind))];
  return 100 * Math.hypot(x[0] - y[0], x[1] - y[1], x[2] - y[2]);
};

/** Every gate for one theme: [{ gate, pair, value, need, pass }]. */
export function measure(tokens, theme) {
  const t = tokens.themes[theme];
  const rows = [];
  const add = (gate, pair, value, need) => rows.push({ gate, pair, value: Math.round(value * 100) / 100, need, pass: value >= need });
  for (const text of tokens.gates.text)
    for (const surface of tokens.gates.surfaces) add("text", `${text} on ${surface}`, contrast(t[text], t[surface]), 4.5);
  add("text", "primary-ink on primary", contrast(t["primary-ink"], t.primary), 4.5);
  for (const surface of ["bg", "ctl"]) add("boundary", `edge on ${surface}`, contrast(t.edge, t[surface]), 3);
  const owners = tokens.owners.order.map((name) => [name, tokens.owners[theme][name]]);
  for (let i = 0; i + 1 < owners.length; i++) {
    const [[a, x], [b, y]] = [owners[i], owners[i + 1]];
    add("owner normal", `${a} · ${b}`, deltaE(x, y), 15);
    for (const kind of ["protan", "deutan"]) add(`owner ${kind}`, `${a} · ${b}`, deltaE(x, y, kind), 8);
  }
  for (const [name, hex] of owners) {
    for (const reserved of tokens.gates.reserved) add("owner vs reserved", `${name} · ${reserved}`, deltaE(hex, t[reserved]), 12);
    rows.push({ gate: "owner mark contrast", pair: `${name} on bg`, value: Math.round(contrast(hex, t.bg) * 100) / 100, need: 3, pass: true, relief: contrast(hex, t.bg) < 3 });
  }
  return rows;
}

// Values DESIGN.md states in prose (§2 sizes and overlays, §4 type, §5 control heights), kept here
// beside the colour block so the stylesheet has one generated source.
const STATIC = {
  sans: '"Bricolage Grotesque Variable", -apple-system, BlinkMacSystemFont, Inter, "Segoe UI", sans-serif',
  mono: '"Geist Mono Variable", ui-monospace, "SF Mono", SFMono-Regular, Menlo, monospace',
  "text-micro": "10.5px", "text-meta": "11.5px", "text-sm": "12.5px", "text-row": "13.5px",
  "text-base": "15px", "text-lg": "19px", "text-title": "clamp(26px, 2.4vw, 34px)",
  "radius-s": "7px", radius: "8px", "radius-box": "10px", "radius-overlay": "12px",
  "control-h": "34px", "rail-w": "224px", "inspector-w": "340px",
  "z-rail": "30", "z-runbar": "35", "z-topbar": "40", "z-sheet": "50", "z-dialog": "100", "z-toast": "150", "z-skip": "1000",
};
const THEMED = {
  light: { "shadow-overlay": "0 12px 40px rgb(0 0 0 / 0.18)", backdrop: "rgb(24 24 22 / 0.3)" },
  dark: { "shadow-overlay": "0 14px 40px rgb(0 0 0 / 0.45)", backdrop: "rgb(0 0 0 / 0.56)" },
};

/** One declaration, wrapped at commas as the formatter wraps a value too long for its line. */
function declaration(name, value) {
  const line = `    --${name}: ${value};`;
  if (line.length <= 80) return line;
  const parts = value.split(", ");
  const lines = [];
  let current = "";
  parts.forEach((part, i) => {
    const piece = part + (i < parts.length - 1 ? "," : ";");
    const next = current ? `${current} ${piece}` : piece;
    if (current && 6 + next.length > 80) {
      lines.push(current);
      current = piece;
    } else current = next;
  });
  lines.push(current);
  return [`    --${name}:`, ...lines.map((l) => `      ${l}`)].join("\n");
}

/** The tokens layer, generated from DESIGN.md: light by default, dark by choice or by the system. */
export function css(tokens) {
  const vars = (theme) =>
    [
      ...Object.entries(tokens.themes[theme]),
      ...tokens.owners.order.map((name) => [`owner-${name}`, tokens.owners[theme][name]]),
      ...Object.entries(THEMED[theme]),
    ].map(([k, v]) => `    --${k}: ${v};`);
  const dark = ["    color-scheme: dark;", ...vars("dark")].join("\n");
  return [
    "/* Generated from DESIGN.md §2 by `node scripts/design_tokens.mjs --css`. Do not edit by hand. */",
    "@layer reset, tokens, base, components, views, station;",
    "@layer tokens {",
    "  :root {",
    "    color-scheme: light;",
    ...Object.entries(STATIC).map(([k, v]) => declaration(k, v)),
    ...vars("light"),
    "  }",
    "  @media (max-width: 860px), (pointer: coarse) {",
    "    :root {",
    "      --control-h: 44px;",
    "    }",
    "  }",
    '  :root[data-theme="dark"] {',
    dark,
    "  }",
    "  @media (prefers-color-scheme: dark) {",
    '    :root:not([data-theme="light"]) {',
    dark.replace(/^    /gm, "      "),
    "    }",
    "  }",
    "  /* Print uses the light tokens in every theme (DESIGN.md §10). */",
    "  @media print {",
    '    :root,',
    '    :root[data-theme="dark"],',
    '    :root:not([data-theme="light"]) {',
    "      color-scheme: light;",
    ...vars("light").map((line) => "  " + line),
    "    }",
    "  }",
    "}",
    "",
  ].join("\n");
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const args = process.argv.slice(2);
  const check = args.includes("--check");
  const file = args.find((a) => !a.startsWith("--")) ?? new URL("../DESIGN.md", import.meta.url);
  const tokens = readTokens(readFileSync(file, "utf8"));
  if (args.includes("--css")) {
    process.stdout.write(css(tokens));
    process.exit(0);
  }
  let failed = 0;
  for (const theme of Object.keys(tokens.themes)) {
    const rows = measure(tokens, theme);
    failed += rows.filter((r) => !r.pass).length;
    console.log(`\n### ${theme}\n\n| Gate | Pair | Measured | Need |\n| --- | --- | --- | --- |`);
    for (const r of rows) console.log(`| ${r.gate} | ${r.pair} | ${r.value}${r.pass ? "" : " FAIL"}${r.relief ? " (labels required)" : ""} | ${r.need} |`);
  }
  if (check && failed) {
    console.error(`${failed} gate(s) fail`);
    process.exit(1);
  }
}
