import "./station-dom-first.ts";
import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { JSDOM } from "jsdom";
import { test } from "node:test";
import assert from "node:assert/strict";
import { InscriptionHistory } from "../web/src/InscriptionHistory";
import { InscriptionsPanel } from "../web/src/InscriptionsPanel";
import { ListeningProfilesPanel } from "../web/src/ListeningProfilesPanel";
import { selectBytes } from "../web/src/inscriptions";

test("explicit selections preserve BOM, whitespace and complete UTF-8 boundaries", () => {
  const text = "\ufeffhum\r\n    ▧\r\n";
  assert.equal(selectBytes(text, "").byteCount, Buffer.byteLength(text));
  assert.equal(selectBytes(text, "0:3,8:15").text, "\ufeff    ▧");
  for (const ranges of [
    "1:3",
    "0:100",
    "4:8,0:3",
    "0:8,7:10",
    "2:2",
    "0:3,4",
    "0:9007199254740992",
  ])
    assert.throws(() => selectBytes(text, ranges));
});

const settle = async () => {
  for (let i = 0; i < 14; i++)
    await new Promise<void>((resolve) => setImmediate(resolve));
};
function mounted(path: string) {
  const dom = new JSDOM("<div id='root'></div>", {
    url: "http://localhost" + path,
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
  const root = createRoot(document.getElementById("root")!);
  const label = (name: string) => {
    const node = [...document.querySelectorAll("label")].find((value) =>
      value.textContent?.trim().startsWith(name),
    );
    assert.ok(node, name);
    return node;
  };
  const change = async (name: string, value: string) => {
    const node = label(name).querySelector(
      "select,input,textarea",
    ) as HTMLInputElement;
    assert.ok(node, name);
    await act(async () => {
      if (node instanceof dom.window.HTMLSelectElement) {
        node.value = value;
        node.dispatchEvent(new Event("change", { bubbles: true }));
      } else {
        const prototype =
          node instanceof dom.window.HTMLTextAreaElement
            ? dom.window.HTMLTextAreaElement.prototype
            : dom.window.HTMLInputElement.prototype;
        Object.getOwnPropertyDescriptor(prototype, "value")!.set!.call(
          node,
          value,
        );
        node.dispatchEvent(new Event("input", { bubbles: true }));
      }
      await settle();
    });
  };
  const click = async (name: string) => {
    const node = [...document.querySelectorAll("button")].find(
      (value) => value.textContent?.trim() === name,
    );
    assert.ok(node, name);
    assert.equal(node.disabled, false, name);
    await act(async () => {
      node.click();
      await settle();
    });
  };
  return {
    dom,
    root,
    change,
    click,
    label,
    close: async () => {
      await act(async () => root.unmount());
      dom.window.close();
    },
  };
}
const row = (id: string) => ({
  akousma_id: id,
  created_at: "2026-10-13T00:00:00Z",
  extensions: {
    earworm_representation: {
      operation_ref: "operation:" + id,
      representations: [],
      accesses: [
        {
          role: "subject",
          representation_ref: "original",
          received_representation_ref: "original",
          coverage: { kind: "full" },
        },
      ],
      outputs: [
        { kind: "work", representation_ref: "work" },
        { kind: "account", representation_ref: "account" },
      ],
    },
  },
});
const artifact = (identity: string, text: string) => ({
  available: true,
  text,
  representation: {
    representation_id: identity,
    form: "text",
    source_class: "authored_work",
    terms: { ref: "fixture:retained-source-terms" },
    artifact: { sha256: "a".repeat(64), byte_count: Buffer.byteLength(text) },
    convention: {},
    origin: {},
    preservation: {},
  },
});
const detail = (id: string) => ({
  record: row(id),
  primary_representation_ref: "original",
  outputs: row(id).extensions.earworm_representation.outputs,
  artifacts: [
    artifact("original", "hum\r\n    hum\r\n"),
    artifact("work", "WORK_CANARY"),
    artifact("account", "ACCOUNT_CANARY"),
  ],
  relations: [],
  return_basis: null,
  memory_parents: [],
});
const json = (value: unknown) => new Response(JSON.stringify(value));

test("History and Station traverse an empty continuation page and suppress late selections", async () => {
  for (const station of [false, true]) {
    const view = mounted(station ? "/station" : "/history?view=inscriptions");
    const original = globalThis.fetch;
    const base = station
      ? "/api/station/v2/inscriptions"
      : "/api/owner/history/inscriptions";
    const pending: {
      resolve: (value: Response) => void;
      signal?: AbortSignal | null;
    }[] = [];
    const calls: string[] = [];
    globalThis.fetch = async (input, options) => {
      const url = new URL(String(input), location.origin);
      calls.push(url.pathname + url.search);
      if (url.pathname === base) {
        const cursor = url.searchParams.get("cursor");
        return json(
          cursor === "C".repeat(43)
            ? {
                records: [row("oldest"), row("new-selection")],
                next_cursor: null,
              }
            : cursor
              ? { records: [], next_cursor: "C".repeat(43) }
              : { records: [row("newest")], next_cursor: "B".repeat(43) },
        );
      }
      return new Promise((resolve) =>
        pending.push({ resolve, signal: options?.signal }),
      );
    };
    try {
      await act(async () => {
        view.root.render(<InscriptionHistory station={station} />);
        await settle();
      });
      await view.click("Older records");
      assert.match(
        document.body.textContent ?? "",
        /Continue to older records/,
      );
      await view.click("Older records");
      assert.ok(document.body.textContent?.includes("oldest"));
      const records = [
        ...document.querySelectorAll<HTMLButtonElement>(
          ".inscription-records button",
        ),
      ];
      await act(async () => {
        records[0].click();
        await settle();
      });
      await act(async () => {
        records[1].click();
        await settle();
      });
      assert.equal(pending[0].signal?.aborted, true);
      await act(async () => {
        pending[1].resolve(json(detail("new-selection")));
        await settle();
      });
      await act(async () => {
        pending[0].resolve(
          json({
            ...detail("oldest"),
            artifacts: [artifact("original", "LATE_PRIVATE_CANARY")],
          }),
        );
        await settle();
      });
      assert.ok(!document.body.textContent?.includes("LATE_PRIVATE_CANARY"));
      assert.ok(
        calls.some((value) => value.includes("cursor=" + "C".repeat(43))),
      );
    } finally {
      await view.close();
      globalThis.fetch = original;
    }
  }
});

function ownerFixture() {
  const calls: { path: string; body: Record<string, unknown> | null }[] = [];
  const adoption = {
    adoption_ref: "adopted:1",
    revision_ref: "revision:1",
    document_sha256: "b".repeat(64),
    authority_ref: "authority:1",
    scope_path: [{ kind: "workspace", ref: "fixture:workspace" }],
  };
  globalThis.fetch = async (input, options) => {
    const path = new URL(String(input), location.origin).pathname;
    const body = options?.body ? JSON.parse(String(options.body)) : null;
    calls.push({ path, body });
    if (path.endsWith("/capabilities"))
      return json({
        workspace_ref: "fixture:workspace",
        actor_ref: "owner:fixture",
        max_source_bytes: 1048576,
        max_context_bytes: 65536,
        max_prompt_bytes: 131072,
        conventions: { text: "utf8" },
      });
    if (path.endsWith("/providers"))
      return json({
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
      });
    if (path.endsWith("/models"))
      return json({
        models: [
          {
            id: "fixture-model",
            name: "Fixture model",
            capabilities: ["text"],
            context_window: null,
            metadata: {},
          },
        ],
      });
    if (path.endsWith("/listening-profiles"))
      return json({
        active_adoptions: [adoption],
        scope_path: adoption.scope_path,
        state: { generation: 5, applications: [], events: [] },
      });
    if (path.includes("/revisions/"))
      return json({
        document: {
          document_id: "LISTENING.md",
          revision_ref: "revision:1",
          representation_ref: "file:1",
          sha256: adoption.document_sha256,
          byte_count: 12,
          terms_ref: "terms:1",
        },
        text: "listen\n    .",
        profile: { controls: [] },
      });
    if (path.endsWith("/revisit"))
      return json({
        status: "prepared_not_executed",
        request: {
          source_ref: body.representation_ref,
          intent: "relisten",
          remember: false,
          context_inputs: body.account_refs.map((ref: string) => ({
            representation_ref: ref,
            role: "account",
          })),
          return_to: {
            previous_operation_ref: "operation:prior",
            kind:
              body.representation_ref === "original"
                ? "original"
                : "descendant",
            context_basis: body.context_basis,
          },
        },
      });
    if (path.includes("/history/inscriptions/")) return json(detail("prior"));
    if (path.endsWith("/execute"))
      return json({
        text: "finished account",
        persistence: "not_retained",
        record: { outputs: [{ kind: "account" }] },
        execution: {
          record_ref: "new",
          operation_ref: "new-operation",
          status: "completed",
          provider_called: true,
          applications: [],
        },
      });
    return json({});
  };
  return calls;
}

test("a return exposes exact source, selected accounts, adopted ranges and inspected generation", async () => {
  const view = mounted("/stack/inscriptions?return=prior&source=work"),
    original = globalThis.fetch;
  const calls = ownerFixture();
  try {
    await act(async () => {
      view.root.render(<InscriptionsPanel />);
      await settle();
    });
    await view.change("Provider", "fixture");
    await view.change("Model", "fixture-model");
    await view.change("Retained return source", "original");
    await view.change("Return context", "informed");
    await act(async () => {
      view
        .label("Supply prior account")
        .querySelector<HTMLInputElement>("input")!
        .click();
      await settle();
    });
    await view.change("Account account byte ranges", "0:7");
    await view.click("Prepare exact return");
    assert.equal(
      (
        view
          .label("Source terms reference")
          .querySelector("input") as HTMLInputElement
      ).value,
      "fixture:retained-source-terms",
    );
    assert.ok(document.body.textContent?.includes("a".repeat(64)));
    await view.change("Source byte ranges", "0:5");
    await view.change("File scope", "workflow");
    await view.change("Workflow reference", "research:study");
    await view.change("Authority reference", "authority:1");
    await view.change("Adopted adopted:1 byte ranges", "0:7");
    assert.ok(document.body.textContent?.includes("b".repeat(64)));
    await view.click("Read inscription");
    const request = calls.find((value) =>
      value.path.endsWith("/execute"),
    )!.body!;
    assert.equal(request.source_ref, "original");
    assert.equal(request.expected_profile_generation, 5);
    assert.deepEqual(request.selection, [{ start: 0, end: 5 }]);
    assert.deepEqual(request.context_inputs, [
      {
        representation_ref: "account",
        role: "account",
        selection: [{ start: 0, end: 7 }],
      },
    ]);
    assert.deepEqual(request.context_selections, {
      "adopted:1": [{ start: 0, end: 7 }],
    });
    assert.equal(
      (request.return_to as Record<string, string>).context_basis,
      "informed",
    );
    assert.deepEqual(request.scope_path, [
      { kind: "workspace", ref: "fixture:workspace" },
      { kind: "workflow", ref: "research:study" },
    ]);
  } finally {
    await view.close();
    globalThis.fetch = original;
  }
});

test("the editable draft is compared with the current adopted bytes", async () => {
  const view = mounted("/stack/listening-md"),
    original = globalThis.fetch;
  ownerFixture();
  try {
    await act(async () => {
      view.root.render(<ListeningProfilesPanel />);
      await settle();
    });
    assert.match(
      document.body.textContent ?? "",
      /draft differs from the adopted file/,
    );
    const textarea = [...document.querySelectorAll("textarea")].find(
      (node) => node.rows === 14,
    );
    assert.ok(textarea);
    await act(async () => {
      Object.getOwnPropertyDescriptor(
        view.dom.window.HTMLTextAreaElement.prototype,
        "value",
      )!.set!.call(textarea, "listen\n    .");
      textarea.dispatchEvent(new Event("input", { bubbles: true }));
      await settle();
    });
    assert.match(document.body.textContent ?? "", /identical UTF-8 bytes/);
  } finally {
    await view.close();
    globalThis.fetch = original;
  }
});
