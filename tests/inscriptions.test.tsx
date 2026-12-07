import "./station-dom-first.ts";
import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { JSDOM } from "jsdom";
import { test } from "node:test";
import assert from "node:assert/strict";
import { InscriptionHistory } from "../web/src/InscriptionHistory";
import { InscriptionsPanel } from "../web/src/InscriptionsPanel";
import { ownerScope, bytesBase64 } from "../web/src/inscriptions";
import { readHistoryRoute } from "../web/src/historyState";

test("completed response labels survive selector edits before and after execution", async () => {
  for (const kind of ["work", "account", "no_response"]) {
    const dom = new JSDOM("<div id='root'></div>", {
      url: "http://localhost/stack/inscriptions",
      pretendToBeVisual: true,
    });
    Object.assign(globalThis, {
      React,
      window: dom.window,
      document: dom.window.document,
      location: dom.window.location,
      Event: dom.window.Event,
      IS_REACT_ACT_ENVIRONMENT: true,
    });
    const original = globalThis.fetch;
    let pending: ((response: Response) => void) | null = null;
    let submitted: Record<string, unknown> | null = null;
    globalThis.fetch = async (input, options) => {
      const url = String(input);
      if (url.endsWith("/inscriptions/execute")) {
        submitted = JSON.parse(String(options?.body));
        return await new Promise<Response>((resolve) => {
          pending = resolve;
        });
      }
      const value = url.endsWith("/inscriptions/capabilities")
        ? {
            workspace_ref: "fixture:workspace",
            actor_ref: "fixture:owner",
            max_source_bytes: 1048576,
            conventions: {},
          }
        : url.endsWith("/inscriptions/providers")
          ? {
              providers: [
                {
                  id: "fixture",
                  name: "Fixture",
                  enabled: true,
                  available: true,
                  authenticated: true,
                  capabilities: ["text"],
                  locality: "local",
                },
              ],
            }
          : url.endsWith("/models")
            ? {
                models: [
                  {
                    id: "fixture-model",
                    name: "Fixture model",
                    capabilities: ["text"],
                    context_window: null,
                    metadata: {},
                  },
                ],
              }
            : {
                scope_path: [],
                active_adoptions: [],
                state: { generation: 0, applications: [], events: [] },
              };
      return new Response(JSON.stringify(value));
    };
    const root = createRoot(document.getElementById("root")!);
    const settle = async () => {
      for (let n = 0; n < 12; n++)
        await new Promise<void>((resolve) => setImmediate(resolve));
    };
    // The file is read and hashed asynchronously; a loaded runner can need more turns than
    // `settle` gives, so wait (bounded) for the state a step depends on.
    const waitFor = async (ready: () => boolean, what: string) => {
      const deadline = Date.now() + 5000;
      while (!ready() && Date.now() < deadline) {
        await act(async () => {
          await settle();
        });
      }
      assert.ok(ready(), what);
    };
    const select = async (name: string, value: string) => {
      const node = [...document.querySelectorAll("label")]
        .find((label) => label.textContent?.trim().startsWith(name))
        ?.querySelector("select");
      assert.ok(node, name);
      await act(async () => {
        node.value = value;
        node.dispatchEvent(new Event("change", { bubbles: true }));
        await settle();
      });
    };
    try {
      await act(async () => {
        root.render(<InscriptionsPanel />);
        await settle();
      });
      await select("Provider", "fixture");
      await select("Model", "fixture-model");
      const file =
        document.querySelector<HTMLInputElement>('input[type="file"]')!;
      Object.defineProperty(file, "files", {
        configurable: true,
        value: [new File(["fixture inscription"], "fixture.txt")],
      });
      await act(async () => {
        file.dispatchEvent(new Event("change", { bubbles: true }));
        await settle();
      });
      const initial = kind === "account" ? "listen" : "sound";
      const next = initial === "sound" ? "listen" : "sound";
      await select("Operation", initial);
      const executeButton = () =>
        [...document.querySelectorAll("button")].find((button) =>
          ["Compose textual work", "Read inscription"].includes(
            button.textContent ?? "",
          ),
        );
      await waitFor(
        () => executeButton()?.disabled === false,
        "the execute button is enabled once the source is read",
      );
      const execute = executeButton()!;
      assert.equal(execute.disabled, false);
      await act(async () => {
        execute.click();
        await settle();
      });
      await waitFor(() => pending !== null, "the execution request is sent");
      assert.ok(pending);
      assert.equal(
        (submitted as unknown as Record<string, unknown>).intent,
        initial,
      );
      await select("Operation", next);
      await act(async () => {
        pending!(
          new Response(
            JSON.stringify({
              text: kind === "no_response" ? null : "fixture output",
              persistence: "not_retained",
              record: { outputs: kind === "no_response" ? [] : [{ kind }] },
              execution: {
                status: kind === "no_response" ? "no_response" : "completed",
                record_ref: "fixture:record",
                operation_ref: "fixture:operation",
                applications: [],
                provider_called: true,
              },
            }),
          ),
        );
        await settle();
      });
      const expected =
        kind === "work"
          ? "Finished textual work"
          : kind === "account"
            ? "Listening account"
            : "Explicit non-response";
      assert.equal(
        document.querySelector("#inscription-result")?.textContent,
        expected,
      );
      await select("Operation", initial);
      assert.equal(
        document.querySelector("#inscription-result")?.textContent,
        expected,
      );
    } finally {
      await act(async () => root.unmount());
      globalThis.fetch = original;
      dom.window.close();
    }
  }
});

test("inscription bytes, scopes and links preserve independent identities", () => {
  const bytes = new TextEncoder().encode("glyph ▧\r\n    hum\r\n");
  assert.deepEqual(
    new Uint8Array(Buffer.from(bytesBase64(bytes), "base64")),
    bytes,
  );
  assert.deepEqual(
    ownerScope(
      {
        workspace_ref: "ws",
        actor_ref: "owner",
        max_source_bytes: 1,
        conventions: {},
      },
      "study",
    ),
    [
      { kind: "workspace", ref: "ws" },
      { kind: "workflow", ref: "study" },
    ],
  );
  const link = readHistoryRoute("?view=inscriptions&inscription=akm_1");
  assert.equal(link.view, "inscriptions");
  assert.equal(link.record, "akm_1");
  assert.ok(
    readHistoryRoute("?view=inscriptions&inscription=bad%2Fpath").problem,
  );
});

test("retained source and work render literally, and returns prepare without executing", async () => {
  const dom = new JSDOM("<div id='root'></div>", {
    url: "http://localhost/history?view=inscriptions",
    pretendToBeVisual: true,
  });
  Object.assign(globalThis, {
    React,
    window: dom.window,
    document: dom.window.document,
    location: dom.window.location,
    Event: dom.window.Event,
    IS_REACT_ACT_ENVIRONMENT: true,
  });
  const original = globalThis.fetch;
  const calls: string[] = [];
  const record = {
    akousma_id: "akm_fixture",
    created_at: "2026-10-12T00:00:00Z",
    extensions: {
      earworm_representation: {
        operation_ref: "opr_fixture",
        accesses: [
          {
            role: "subject",
            representation_ref: "source",
            received_representation_ref: "source",
            coverage: { kind: "full" },
          },
        ],
        outputs: [{ kind: "work", representation_ref: "work" }],
        representations: [],
        relations: [],
      },
    },
  };
  const artifact = (identity: string, text: string) => ({
    available: true,
    text,
    representation: {
      representation_id: identity,
      form: "text",
      source_class: "authored_work",
      artifact: {
        sha256: "a".repeat(64),
        byte_count: new TextEncoder().encode(text).length,
      },
      convention: {},
      preservation: {},
      origin: {},
    },
  });
  globalThis.fetch = async (input) => {
    const path = String(input);
    calls.push(path);
    const value = path.endsWith("/revisit")
      ? {
          status: "prepared_not_executed",
          request: { source_ref: "work", remember: false },
        }
      : path.endsWith("/akm_fixture")
        ? {
            primary_representation_ref: "source",
            record,
            artifacts: [
              artifact("source", "  source\r\n"),
              artifact("work", "<script>window.fixture=true</script>\n"),
            ],
            outputs: record.extensions.earworm_representation.outputs,
            relations: [],
            return_basis: null,
            memory_parents: [],
          }
        : { records: [record] };
    return new Response(JSON.stringify(value));
  };
  const root = createRoot(document.getElementById("root")!);
  const settle = async () => {
    for (let i = 0; i < 40; i++) await Promise.resolve();
  };
  try {
    await act(async () => {
      root.render(<InscriptionHistory selected="akm_fixture" />);
      await settle();
    });
    assert.ok(document.body.textContent?.includes("Original source"));
    assert.equal(document.querySelector("script"), null);
    assert.ok(
      [...document.querySelectorAll("pre")].some(
        (node) => node.textContent === "  source\r\n",
      ),
    );
    const prepare = [...document.querySelectorAll("button")].find(
      (node) => node.textContent === "Prepare independent return",
    );
    assert.ok(prepare);
    await act(async () => {
      prepare!.click();
      await settle();
    });
    assert.ok(document.body.textContent?.includes("prepared_not_executed"));
    assert.ok(calls.some((path) => path.endsWith("/revisit")));
    assert.ok(
      calls.every(
        (path) => !path.endsWith("/execute") && !path.includes("audio"),
      ),
    );
    assert.equal(document.querySelectorAll("audio").length, 0);
  } finally {
    await act(async () => root.unmount());
    globalThis.fetch = original;
    dom.window.close();
  }
});
