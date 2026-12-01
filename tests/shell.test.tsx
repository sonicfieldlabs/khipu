import React from "react";
import assert from "node:assert/strict";
import { test } from "node:test";
import { renderToStaticMarkup } from "react-dom/server";
import { JSDOM } from "jsdom";
import { Rail, railGroups, WorkspaceChip } from "../web/src/Shell";
import type { Runtime } from "../web/src/runtime";

Object.assign(globalThis, { React });

const owner: Runtime = {
  dashboard: true,
  owner_controls: true,
  intake: false,
  ingress: "loopback",
  workspace: {
    id: "ws_fixture",
    slug: "testing",
    name: "Testing",
    kind: "testing",
    generation: "9dc716abeccd497f",
  },
  workspace_mode: "workspace",
} as Runtime;

const rail = (runtime: Runtime | null, path: string, section = "") =>
  new JSDOM(
    renderToStaticMarkup(
      <Rail runtime={runtime} path={path} stackSection={section} />,
    ),
  ).window.document;

test("the rail has DESIGN.md's six groups, Listen first, and Connections and Settings under System", () => {
  const groups = railGroups(true);
  assert.deepEqual(
    groups.map((g) => g.label),
    ["Listen", "Run", "Stack", "Observe", "Records", "System"],
  );
  assert.deepEqual(
    groups[0].items.map((i) => [i.label, i.href]),
    [
      ["Now", "/now"],
      ["Sessions", "/sessions"],
      ["Line", "/line"],
    ],
  );
  assert.ok(groups[2].items.some((i) => i.label === "Sources"));
  assert.deepEqual(
    groups.at(-1)!.items.map((i) => i.label),
    ["Workspaces", "Connections", "Settings"],
  );
  // Khipu opens at Now: the bare address marks it.
  assert.deepEqual(
    [...rail(owner, "").querySelectorAll("a[aria-current]")].map(
      (a) => a.textContent,
    ),
    ["Now"],
  );
  const swarm = groups[1].items.find((i) => i.label === "Swarm")!;
  assert.equal(swarm.href, "/stack/quick-setup?target=swarm");
});

test("the current page is marked page, and so is the Stack section on view", () => {
  let doc = rail(owner, "/monitor");
  const current = [...doc.querySelectorAll("a[aria-current]")];
  assert.deepEqual(
    current.map((a) => [a.textContent, a.getAttribute("aria-current")]),
    [["Monitor", "page"]],
  );
  doc = rail(owner, "/stack/memory", "memory");
  assert.deepEqual(
    [...doc.querySelectorAll("a[aria-current]")].map((a) => a.textContent),
    ["Memory"],
  );
  assert.equal(
    doc.querySelector('a[aria-current="page"]')!.getAttribute("href"),
    "/stack/memory",
  );
  // Away from Stack, no section is marked even if one was last in view.
  doc = rail(owner, "/history", "memory");
  assert.deepEqual(
    [...doc.querySelectorAll("a[aria-current]")].map((a) => a.textContent),
    ["History"],
  );
});

test("without owner controls the rail offers History alone and no workspace chip", () => {
  const doc = rail({ ...owner, owner_controls: false }, "/history");
  assert.deepEqual(
    [...doc.querySelectorAll(".rail-nav a")].map((a) => a.textContent),
    ["History"],
  );
  assert.equal(doc.querySelector(".workspace-chip"), null);
});

test("the workspace chip names the workspace, its ingress and its short generation", () => {
  const html = renderToStaticMarkup(<WorkspaceChip runtime={owner} />);
  assert.match(html, /href="\/workspaces"/);
  assert.match(html, /Testing/);
  assert.match(html, /loopback · 9dc716ab/);
});
