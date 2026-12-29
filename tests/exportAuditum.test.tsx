import "./station-dom-first.ts";
import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { JSDOM } from "jsdom";
import assert from "node:assert/strict";
import { test } from "node:test";
import { setWorkspaceContext } from "../web/src/workspaceContext.ts";

const { ExportAuditum, validateLocalGermUrl } =
  await import("../web/src/ExportAuditum.tsx");

Object.assign(globalThis, { React, IS_REACT_ACT_ENVIRONMENT: true });
const settle = async () => {
  for (let i = 0; i < 40; i++) await Promise.resolve();
};
const workspace = {
  id: "ws_testing",
  slug: "testing",
  name: "Testing",
  kind: "testing" as const,
  generation: "g1",
};
const card = {
  akousma_id: "akm_01TESTEXPORT",
  summary: "Rain on tin roof",
  created_at: "2026-09-30T12:00:00Z",
  source_type: "fixture",
  listener_types: [],
  duration_seconds: 1.5,
  auditum_contract: "fixture",
  origin: "fixture",
  listening_count: 1,
  distinct_listener_count: 1,
};

test("validateLocalGermUrl accepts loopback http URLs and rejects SSRF targets", () => {
  for (const ok of [
    "http://127.0.0.1:5320/auditum/ingest",
    "http://localhost:8866/ingest",
    "http://[::1]:9000/auditum",
  ]) {
    const result = validateLocalGermUrl(ok);
    assert.equal(result.ok, true, ok);
  }
  for (const bad of [
    "",
    "https://127.0.0.1:5320/auditum",
    "http://example.com:5320/auditum",
    "http://127.1:5320/auditum",
    "http://127.0.0.1.evil.test:5320/auditum",
    "http://169.254.169.254:80/latest",
    "http://user:pass@127.0.0.1:5320/auditum",
    "http://127.0.0.1:5320/auditum?next=http://example.com",
    "http://127.0.0.1:5320/auditum#frag",
    "http://127.0.0.1/auditum",
    "http://127.0.0.1:5320/",
    "http://[::ffff:127.0.0.1]:5320/auditum",
    "http://127.0.0.1:5320/../secret",
    "http://127.0.0.1:05320/auditum",
    "http://127.0.0.1:99999/auditum",
  ]) {
    const result = validateLocalGermUrl(bad);
    assert.equal(result.ok, false, bad);
  }
});

test("ExportAuditum supports .auditum download, session weave, and loopback GERM handoff UX", async () => {
  const dom = new JSDOM("<!doctype html><html><body></body></html>", {
    url: "http://127.0.0.1:5188/stack",
  });
  Object.assign(globalThis, {
    window: dom.window,
    document: dom.window.document,
    HTMLElement: dom.window.HTMLElement,
    HTMLDialogElement: dom.window.HTMLDialogElement,
    HTMLInputElement: dom.window.HTMLInputElement,
    HTMLButtonElement: dom.window.HTMLButtonElement,
    Event: dom.window.Event,
    CustomEvent: dom.window.CustomEvent,
  });
  Object.defineProperty(globalThis, "navigator", {
    value: dom.window.navigator,
    configurable: true,
  });
  (dom.window.HTMLDialogElement.prototype as any).showModal = function () {
    this.open = true;
  };
  (dom.window.HTMLDialogElement.prototype as any).close = function () {
    this.open = false;
  };
  const blobs: Blob[] = [];
  const origCreateObjectURL = URL.createObjectURL;
  const origRevokeObjectURL = URL.revokeObjectURL;
  URL.createObjectURL = (blob: Blob) => {
    blobs.push(blob);
    return "blob:test";
  };
  URL.revokeObjectURL = () => {};
  const calls: { url: string; options: RequestInit }[] = [];
  const origFetch = globalThis.fetch;
  let germStatus = 200;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls.push({ url, options: init ?? {} });
    if (url.includes("/api/owner/memory?")) {
      return new Response(
        JSON.stringify({ records: [card], has_more: false }),
        {
          status: 200,
        },
      );
    }
    if (url.endsWith("/api/owner/station/auditum/export")) {
      return new Response("AUDITUM_BYTES", {
        status: 200,
        headers: { "Content-Type": "application/vnd.auditum+zip" },
      });
    }
    if (url.endsWith("/api/owner/station/auditum/session-weave")) {
      return new Response(
        JSON.stringify({ schema: "auditum.collection/1", members: [] }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }
    if (url.endsWith("/api/owner/station/auditum/germ-handoff")) {
      if (germStatus === 503) {
        return new Response(
          JSON.stringify({
            detail:
              "Local GERM service is not reachable at http://127.0.0.1:5320; start GERM locally or download the .auditum file instead.",
          }),
          { status: 503 },
        );
      }
      return new Response(
        JSON.stringify({
          ok: true,
          kind: "encounter",
          mode: "both",
          target_url: "http://127.0.0.1:5320/akousma/auditum/import",
          status_code: 200,
          archive_sha256: "a".repeat(64),
        }),
        { status: 200 },
      );
    }
    return new Response("unexpected", { status: 404 });
  }) as typeof fetch;

  setWorkspaceContext(workspace);
  const host = dom.window.document.createElement("div");
  dom.window.document.body.append(host);
  const root = createRoot(host);
  const click = async (label: string) => {
    const button = [...dom.window.document.querySelectorAll("button")].find(
      (b) => b.textContent?.trim() === label,
    );
    assert.ok(button, `button not found: ${label}`);
    await act(async () => {
      button.click();
      await settle();
    });
  };
  const setGermInput = async (value: string) => {
    const input = dom.window.document.querySelector(
      'input[type="url"]',
    ) as HTMLInputElement;
    assert.ok(input);
    const setter = Object.getOwnPropertyDescriptor(
      dom.window.HTMLInputElement.prototype,
      "value",
    )!.set!;
    await act(async () => {
      setter.call(input, value);
      input.dispatchEvent(new dom.window.Event("input", { bubbles: true }));
      await settle();
    });
  };

  try {
    await act(async () => {
      root.render(<ExportAuditum connected />);
      await settle();
    });
    await click("Export Auditum records");
    await click("Download .auditum");
    assert.equal(await blobs[0].text(), "AUDITUM_BYTES");
    assert.equal(blobs[0].type, "application/vnd.auditum+zip");

    await click("Download session weave");
    assert.match(await blobs[1].text(), /auditum\.collection\/1/);

    // Non-loopback URL is rejected client-side without calling fetch.
    const callsBefore = calls.length;
    await setGermInput("http://example.com:5320/auditum");
    await click("Send to GERM");
    assert.equal(calls.length, callsBefore);
    assert.match(
      dom.window.document.querySelector('[role="alert"]')?.textContent ?? "",
      /loopback/i,
    );

    // Valid loopback URL sends mode + optional in-memory bearer token without persisting it.
    await setGermInput("http://127.0.0.1:5320/akousma/auditum/import");
    const modeSelect = [...dom.window.document.querySelectorAll("select")].find(
      (s) => s.id.endsWith("-germ-mode"),
    )!;
    await act(async () => {
      modeSelect.value = "both";
      modeSelect.dispatchEvent(
        new dom.window.Event("change", { bubbles: true }),
      );
      await settle();
    });
    const tokenInput = dom.window.document.querySelector(
      'input[type="password"]',
    ) as HTMLInputElement;
    const tokenSetter = Object.getOwnPropertyDescriptor(
      dom.window.HTMLInputElement.prototype,
      "value",
    )!.set!;
    await act(async () => {
      tokenSetter.call(tokenInput, "ephemeral-germ-token");
      tokenInput.dispatchEvent(
        new dom.window.Event("input", { bubbles: true }),
      );
      await settle();
    });
    await click("Send to GERM");
    const handoffCall = calls.find((c) =>
      c.url.endsWith("/api/owner/station/auditum/germ-handoff"),
    )!;
    const handoffBody = JSON.parse(String(handoffCall.options.body));
    assert.equal(handoffBody.mode, "both");
    assert.equal(handoffBody.germ_token, "ephemeral-germ-token");
    assert.equal(dom.window.localStorage.length, 0);
    assert.equal(dom.window.sessionStorage.length, 0);
    const statusText =
      dom.window.document.querySelector('[role="status"]')?.textContent ?? "";
    assert.match(statusText, /Sent \.auditum encounter to GERM/);
    assert.match(statusText, /mode both/);
    assert.doesNotMatch(statusText, /ephemeral-germ-token/);

    // Unreachable GERM shows clean alert feedback.
    germStatus = 503;
    await click("Send to GERM");
    assert.match(
      dom.window.document.querySelector('[role="alert"]')?.textContent ?? "",
      /not reachable/i,
    );

    // Closing dialog clears the in-memory token.
    await click("Close");
    await click("Export Auditum records");
    const reopenedToken = dom.window.document.querySelector(
      'input[type="password"]',
    ) as HTMLInputElement;
    assert.equal(reopenedToken.value, "");
  } finally {
    await act(async () => {
      root.unmount();
    });
    globalThis.fetch = origFetch;
    URL.createObjectURL = origCreateObjectURL;
    URL.revokeObjectURL = origRevokeObjectURL;
    setWorkspaceContext(null);
    dom.window.close();
  }
});
