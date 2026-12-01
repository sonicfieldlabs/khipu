import test from "node:test";
import assert from "node:assert/strict";
import { JSDOM } from "jsdom";
import React, { act } from "react";
import { createRoot } from "react-dom/client";

const dom = new JSDOM("<div id='root'></div>", {
  url: "http://localhost/settings",
  pretendToBeVisual: true,
});

Object.assign(globalThis, {
  React,
  window: dom.window,
  document: dom.window.document,
  location: dom.window.location,
  localStorage: dom.window.localStorage,
  getComputedStyle: dom.window.getComputedStyle,
  Event: dom.window.Event,
  CustomEvent: dom.window.CustomEvent,
  IS_REACT_ACT_ENVIRONMENT: true,
  matchMedia: () => ({
    matches: false,
    addEventListener() {},
    removeEventListener() {},
  }),
});
const { default: SettingsPage } = await import("../web/src/SettingsPage");

test("Settings chooses Light, Dark or System and says what the build and runtime are", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (input) => {
    const path = String(input);
    const value = path.endsWith("/runtime.json")
      ? {
          dashboard: true,
          intake: false,
          workspace_mode: "workspace",
          owner_controls: true,
          ingress: "loopback",
          workspace: {
            id: "ws_fixture",
            slug: "testing",
            name: "Testing",
            kind: "testing",
            generation: "3b83994aaaaa",
          },
          identity: {
            source_version: "0.5.0",
            source_sha256: "ec913f84" + "0".repeat(56),
            source_files: 111,
            distribution_versions: { akousma: "0.8.3" },
          },
        }
      : path.endsWith("/build-info.json")
        ? {
            commit: "51bab03" + "0".repeat(33),
            dirty: false,
            built_at: "",
            inputs_sha256: "a".repeat(64),
          }
        : path.endsWith("/build-status.json")
          ? { status: "verified", files: 12, assets_sha256: "b".repeat(64) }
          : {};
    // The Station sharing panel's own routes answer as an unavailable owner would.
    const station = path.includes("/api/owner/station/");
    return new Response(
      JSON.stringify(station ? { detail: "Station unavailable" } : value),
      {
        status: station ? 503 : 200,
        headers: { "Content-Type": "application/json" },
      },
    );
  };
  const root = createRoot(document.getElementById("root")!);
  try {
    await act(async () => root.render(<SettingsPage />));
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    const radios = [
      ...document.querySelectorAll<HTMLButtonElement>('[role="radio"]'),
    ];
    assert.deepEqual(
      radios.map((r) => [r.textContent, r.getAttribute("aria-checked")]),
      [
        ["Light", "false"],
        ["Dark", "false"],
        ["System", "true"],
      ],
    );
    await act(async () => radios[1].click());
    assert.equal(localStorage.getItem("khipu.theme"), "dark");
    assert.equal(document.documentElement.getAttribute("data-theme"), "dark");
    assert.equal(radios[1].getAttribute("aria-checked"), "true");
    await act(async () => radios[2].click());
    assert.equal(localStorage.getItem("khipu.theme"), null);
    assert.equal(document.documentElement.hasAttribute("data-theme"), false);
    const text = document.body.textContent!;
    assert.match(text, /Cached, unavailable and approved are distinct states/);
    assert.match(text, /51bab03/);
    assert.match(text, /111 files/);
    assert.match(text, /akousma/);
    assert.match(text, /Station sharing/);
    assert.match(text, /Bytes verified · 12 files/);
    assert.match(text, /aaaaaaaaaaaa/);
    assert.match(text, /does not establish which bytes this browser loaded/);
  } finally {
    await act(async () => root.unmount());
    globalThis.fetch = originalFetch;
  }
});

test("Settings reports mismatched and legacy unrecorded assets without a verification claim", async () => {
  const originalFetch = globalThis.fetch;
  try {
    for (const status of ["mismatch", "unrecorded"]) {
      globalThis.fetch = async (input) => {
        const path = String(input);
        const value = path.endsWith("/build-status.json")
          ? { status }
          : path.endsWith("/build-info.json")
            ? { commit: "legacy", dirty: true, built_at: "" }
            : { detail: "Station unavailable" };
        return new Response(JSON.stringify(value), {
          status: path.includes("/api/owner/station/") ? 503 : 200,
          headers: { "Content-Type": "application/json" },
        });
      };
      const root = createRoot(document.getElementById("root")!);
      try {
        await act(async () => root.render(<SettingsPage />));
        await act(async () => {
          await new Promise((resolve) => setTimeout(resolve, 20));
        });
        assert.doesNotMatch(document.body.textContent!, /Bytes verified/);
        assert.match(
          document.body.textContent!,
          status === "mismatch"
            ? /Byte mismatch · rebuild and reload/
            : /Not verified/,
        );
      } finally {
        await act(async () => root.unmount());
      }
    }
  } finally {
    globalThis.fetch = originalFetch;
  }
});
