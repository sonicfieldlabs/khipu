import { test } from "node:test";
import assert from "node:assert/strict";
import {
  configurationValue,
  draftContract,
  readDraft,
  writeDraft,
} from "../web/src/draftStorage.ts";
import {
  setWorkspaceContext,
  workspaceMutationHeaders,
} from "../web/src/workspaceContext.ts";

test("multipart mutations carry the active Khipu workspace generation", () => {
  setWorkspaceContext({
    id: "ws_0123456789abcdef01234567",
    slug: "testing",
    name: "Testing",
    kind: "testing",
    generation: "generation-1",
  });
  assert.deepEqual(workspaceMutationHeaders(), {
    "X-Khipu-Workspace": "ws_0123456789abcdef01234567",
    "X-Khipu-Generation": "generation-1",
  });
  setWorkspaceContext(null);
  assert.deepEqual(workspaceMutationHeaders(), {});
});
test("legacy program drafts migrate together and exclude live grants", () => {
  setWorkspaceContext({
    id: "ws_0123456789abcdef01234567",
    slug: "testing",
    name: "Testing",
    kind: "testing",
    generation: "g1",
  });
  const data = new Map<string, string>([
    [
      "centaur-chain-v1",
      JSON.stringify([
        {
          options: {
            source: {
              kind: "microphone",
              ref: "session",
              permission_ref: "grant",
            },
            playback_enabled: true,
          },
        },
      ]),
    ],
    ["centaur-swarm-v1", "[]"],
  ]);
  const storage = {
    getItem: (k: string) => data.get(k) ?? null,
    setItem: (k: string, v: string) => data.set(k, v),
  } as unknown as Storage;
  assert.deepEqual(JSON.parse(readDraft("telar-chain-v1", storage)), [
    { options: { source: { kind: "microphone", ref: "" } } },
  ]);
  writeDraft(
    "telar-loop-window-v1",
    '{"mode":"range","minimum":2,"maximum":4}',
    storage,
  );
  assert.equal(
    JSON.parse(readDraft("telar-loop-window-v1", storage)).minimum,
    2,
  );
  assert.deepEqual(JSON.parse(readDraft("telar-swarm-v1", storage)), []);
  assert.throws(() => writeDraft("unknown", "{}", storage));
});
test("legacy drafts migrate once into Testing while Manual remains blank", () => {
  const data = new Map<string, string>([
    ["centaur-chain-v1", '[{"name":"legacy"}]'],
  ]);
  const storage = {
    getItem: (k: string) => data.get(k) ?? null,
    setItem: (k: string, v: string) => data.set(k, v),
  } as unknown as Storage;
  setWorkspaceContext({
    id: "ws_aaaaaaaaaaaaaaaaaaaaaaaa",
    slug: "testing",
    name: "Testing",
    kind: "testing",
    generation: "g1",
  });
  assert.equal(
    JSON.parse(readDraft("telar-chain-v1", storage))[0].name,
    "legacy",
  );
  assert.ok(data.has("telar:legacy-backup:v1:centaur-chain-v1"));
  setWorkspaceContext({
    id: "ws_bbbbbbbbbbbbbbbbbbbbbbbb",
    slug: "manual",
    name: "Manual",
    kind: "manual",
    generation: "g2",
  });
  assert.equal(readDraft("telar-chain-v1", storage), "null");
});
test("workspace-scoped legacy aggregate is copied into Khipu storage and retained", () => {
  const id = "ws_cccccccccccccccccccccccc";
  setWorkspaceContext({
    id,
    slug: "project",
    name: "Project",
    kind: "project",
    generation: "g3",
  });
  const formerKey = `centaur:${id}:v1:configuration-drafts`;
  const data = new Map<string, string>([
    [
      formerKey,
      JSON.stringify({
        contract: draftContract,
        drafts: { "centaur-chain-v1": [{ name: "former" }] },
      }),
    ],
  ]);
  const storage = {
    getItem: (k: string) => data.get(k) ?? null,
    setItem: (k: string, v: string) => data.set(k, v),
  } as unknown as Storage;
  assert.equal(
    JSON.parse(readDraft("telar-chain-v1", storage))[0].name,
    "former",
  );
  assert.ok(data.has(`telar:${id}:v1:configuration-drafts`));
  assert.ok(data.has(formerKey));
});
test("retention permission is excluded without replacing aperture intent", () => {
  assert.deepEqual(
    configurationValue({
      aperture: {
        mode: "beyond",
        views: ["complex_stft"],
        retention: { permission_ref: "grant", expires_at: 999999 },
      },
    }),
    { aperture: { mode: "beyond", views: [] } },
  );
});
