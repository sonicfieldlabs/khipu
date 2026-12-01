import React from "react";
import assert from "node:assert/strict";
import { test } from "node:test";
import { renderToStaticMarkup } from "react-dom/server";
import {
  MonitorDisclosure,
  monitorSnapshot,
} from "../web/src/MonitorDisclosure";

Object.assign(globalThis, { React });

test("partial Monitor names the unavailable sections without reporting an empty system", () => {
  const html = renderToStaticMarkup(
    <MonitorDisclosure
      value={{
        state: "partial",
        unavailable_sections: ["routing_evidence", "usage"],
        reason: "Operational status remains available.",
      }}
    />,
  );
  assert.match(html, /Partial Monitor/);
  assert.match(html, /routing evidence, usage/);
  assert.match(html, /Operational status remains available/);
  assert.match(html, /role="status"/);
});

test("complete Monitor needs no partial warning", () => {
  assert.equal(
    renderToStaticMarkup(
      <MonitorDisclosure
        value={{ state: "complete", unavailable_sections: [], reason: null }}
      />,
    ),
    "",
  );
});

test("paused Monitor discards previously permitted evidence on partial data or failure", () => {
  const previous = {
    disclosure: {
      state: "complete" as const,
      unavailable_sections: [],
      reason: null,
    },
    secret: "PRIVATE_CANARY",
  };
  const partial = {
    disclosure: {
      state: "partial" as const,
      unavailable_sections: ["routing_evidence"],
      reason: "Unavailable",
    },
  };
  assert.equal(monitorSnapshot(previous, partial, true, ""), partial);
  assert.equal(
    monitorSnapshot(previous, null, true, "Permission unavailable"),
    null,
  );
  assert.equal(monitorSnapshot(previous, null, true, ""), null);
});

test("a Monitor that leaves out withheld paths says so without naming unavailable sections", () => {
  const html = renderToStaticMarkup(
    <MonitorDisclosure
      value={{
        state: "partial",
        unavailable_sections: [],
        withheld: { decisions: 14, paths: 12 },
        reason:
          "Oída withholds 14 retained routing decisions, so the 12 attention paths that depend on them are not shown. The rest of the Monitor is complete.",
      }}
    />,
  );
  assert.match(html, /Partial Monitor/);
  assert.match(html, /14 retained routing decisions/);
  assert.doesNotMatch(html, /Unavailable sections/);
});

test("a paused Monitor keeps its view until one of its paths is withheld", () => {
  const disclosure = {
    state: "partial" as const,
    unavailable_sections: [],
    withheld: { decisions: 1, paths: 1 },
    reason: "Withheld",
  };
  const frozen = { disclosure, paths: [{ id: "a" }, { id: "b" }] };
  const same = { disclosure, paths: [{ id: "a" }, { id: "b" }, { id: "c" }] };
  const narrower = { disclosure, paths: [{ id: "a" }] };
  assert.equal(monitorSnapshot(frozen, same, true, ""), frozen);
  assert.equal(monitorSnapshot(frozen, narrower, true, ""), narrower);
  assert.equal(monitorSnapshot(null, narrower, true, ""), null);
  assert.equal(monitorSnapshot(frozen, same, false, ""), same);
});
