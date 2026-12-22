import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import test from "node:test";
import { configurationValue } from "../web/src/draftStorage";
import {
  budgetProblem,
  changeRole,
  changeToOwner,
  directProblem,
  directRoles,
  grantText,
  keyOf,
  readWav,
  runSteps,
  validQuestion,
  type Allowance,
  type Choice,
} from "../web/src/harness";
import { initial, type Options } from "../web/src/khipuSettings";
import { reducer } from "../web/src/KhipuContext";
import { agentOverrides } from "../web/src/modelRoles";

const source = { ...initial.source, ref: "lib_first" };
const inquiry: Choice<"reasoning"> = {
  target: {
    role: "reasoning",
    harness_id: "codex",
    provider_id: "openai",
    transport: "codex_app_server",
    model_id: "reader",
    deployment_id: "one",
  },
  effort: "medium",
};
const decision: Choice<"decision"> = {
  target: {
    role: "decision",
    harness_id: "antigravity",
    provider_id: "google",
    transport: "antigravity_acp",
    model_id: "decider",
    deployment_id: "two",
  },
  effort: "high",
};
const local: Options = { ...initial, source };
const mixed = changeRole(
  changeRole(local, "reasoning", inquiry),
  "decision",
  decision,
);

test("a later swarm step can change roles and effort independently", () => {
  const changed = changeRole(mixed, "reasoning", {
    ...inquiry,
    effort: "high",
  });
  assert.deepEqual(
    agentOverrides(
      [{ name: "Three", steps: [mixed, changed, changed] }],
      mixed,
    ),
    [{ name: "Three", fields: ["reasoning"] }],
  );
  assert.deepEqual(
    agentOverrides([{ name: "Two", steps: [local, mixed] }], local),
    [{ name: "Two", fields: ["reasoning", "router"] }],
  );
});

test("a direct role is bound to the deployment and requires a fresh source grant", () => {
  assert.notEqual(
    keyOf(inquiry.target),
    keyOf({ ...inquiry.target, deployment_id: "another" }),
  );
  assert.throws(() => changeRole(local, "decision", inquiry));
  assert.match(directProblem(mixed), /Grant/);
  const allowed = grantText(mixed, true);
  assert.equal(directProblem(allowed), "");
  assert.equal(allowed.source.allow_external_audio, false);
  assert.equal(allowed.source.external?.web, undefined);
  assert.match(
    directProblem({
      ...allowed,
      source: { ...allowed.source, ref: "lib_second" },
    }),
    /Grant/,
  );
  const changed = changeRole(allowed, "reasoning", {
    ...inquiry,
    effort: "high",
  });
  assert.equal(changed.decision.allow_external_text, false);
  assert.equal(changed.source.external, null);
  assert.match(directProblem(changed), /Grant/);
  assert.equal(grantText(allowed, false).source.external, null);
  assert.equal(directRoles(changeToOwner(allowed)).length, 0);
  assert.equal(changeToOwner(allowed).source.external, null);
  assert.equal(changeToOwner(allowed).provider_id, initial.provider_id);
  assert.equal(changeToOwner(allowed).decision.enabled, false);
  assert.equal(initial.source.external, undefined);
});

test("text cannot complete an incomplete audio permission or grant web access", () => {
  const external = { kind: source.kind, ref: source.ref, speech: false };
  const partial = {
    ...mixed,
    source: { ...source, allow_external_audio: true, external },
  };
  const allowed = grantText(partial, true);
  assert.equal(allowed.source.allow_external_audio, false);
  assert.equal(allowed.source.external?.speech, true);
  const separate = grantText(
    {
      ...partial,
      source: {
        ...partial.source,
        external: { ...external, speech: true, web: true },
      },
    },
    true,
  );
  const off = changeToOwner(separate);
  assert.equal(off.source.allow_external_audio, true);
  assert.equal(off.source.external?.speech, true);
  assert.equal(off.source.external?.web, true);
  assert.equal(off.source.external?.text, false);
});

test("direct overrides stay separate from Oída defaults through routing hydration and source changes", () => {
  const state: Parameters<typeof reducer>[0] = {
    options: local,
    choices: {},
    swarm: false,
    details: null,
    dirtyReasoning: false,
    dirtyDecision: [],
    decisionLoaded: false,
    generationMode: "prompt",
    files: [],
  };
  const active = reducer(state, {
    type: "options",
    value: grantText(mixed, true),
  });
  const restored = reducer(active, {
    type: "hydrateDecision",
    value: {
      ...local.decision,
      provider_id: "rules",
      limits: { ...local.decision.limits, max_steps: 7 },
    },
  });
  assert.equal(restored.options.decision.provider_id, "google");
  assert.equal(restored.options.decision.limits.max_steps, 12);
  assert.equal(restored.dirtyReasoning, false);
  assert.deepEqual(restored.dirtyDecision, []);
  const changed = reducer(restored, {
    type: "options",
    value: (o) => ({ ...o, source: { ...o.source, ref: "lib_second" } }),
  });
  assert.equal(changed.options.source.external, null);
  const back = changeToOwner(changed.options, changed.ownerDefaults);
  assert.equal(back.decision.provider_id, "rules");
  assert.equal(back.decision.limits.max_steps, 7);
  assert.equal(back.reasoning, local.reasoning);
});

test("drafts retain four independent target selections without reusable permission", () => {
  const both = grantText(mixed, true);
  const config = configurationValue({
    options: both,
    chain: { steps: [local, both] },
    loop: { steps: [both] },
    swarm: [{ steps: [both] }, { steps: [local, both] }],
  });
  for (const [target, count] of [
    ["quick", 1],
    ["chain", 1],
    ["loop", 1],
    ["swarm", 2],
    ["discovery", 0],
  ] as const) {
    const rows = runSteps({ ...config, target }).filter(
      (o) => directRoles(o).length,
    );
    assert.equal(rows.length, count);
    for (const step of rows) {
      assert.equal(step.reasoning_effort, "medium");
      assert.equal(step.decision_effort, "high");
      assert.equal(step.source.external, undefined);
      assert.equal(step.decision.allow_external_text, undefined);
      assert.match(directProblem(step), /Grant/);
    }
  }
});

test("direct listening checks the whole sequence against remaining station limits", () => {
  const a: Allowance = {
    harness_id: "codex",
    provider: "openai",
    tokens_per_turn: 500,
    deadline_seconds: 100,
    slots: 1,
    held_tokens: 0,
    unknown: 0,
    remaining: { calls: 2, audio_ms: 4000, tokens: 1000 },
  };
  assert.equal(budgetProblem(a, 2, 4000), "");
  assert.match(budgetProblem(a, 3), /calls/);
  assert.match(budgetProblem(a, 2, 4001), /audio/);
  assert.match(budgetProblem({ ...a, tokens_per_turn: 501 }, 2), /tokens/);
  assert.match(budgetProblem({ ...a, slots: 0 }), /slots/);
  assert.match(budgetProblem({ ...a, unknown: 1 }), /Unconfirmed/);
  assert.match(budgetProblem({ ...a, remaining: null }), /unavailable/);
  assert.equal(validQuestion("Compare the accounts"), true);
  for (const v of [
    "  ",
    "/file.wav",
    "https://example.invalid",
    "data:audio",
    "x".repeat(1801),
  ])
    assert.equal(validQuestion(v), false);
});

test("WAV preparation binds every byte including the final chunk and rejects unsuitable clips", async () => {
  const pcm = Buffer.alloc(44 + 32000);
  pcm.write("RIFF");
  pcm.writeUInt32LE(pcm.length - 8, 4);
  pcm.write("WAVEfmt ", 8);
  pcm.writeUInt32LE(16, 16);
  pcm.writeUInt16LE(1, 20);
  pcm.writeUInt16LE(1, 22);
  pcm.writeUInt32LE(8000, 24);
  pcm.writeUInt32LE(16000, 28);
  pcm.writeUInt16LE(2, 32);
  pcm.writeUInt16LE(16, 34);
  pcm.write("data", 36);
  pcm.writeUInt32LE(32000, 40);
  pcm[pcm.length - 1] = 11;
  const read = () => readWav(new File([pcm], "unused.wav"));
  const clip = await read();
  assert.equal(clip.ms, 2000);
  assert.equal(clip.hash, createHash("sha256").update(pcm).digest("hex"));
  assert.deepEqual(Buffer.from(clip.base64, "base64"), pcm);
  pcm.writeUInt16LE(32, 34);
  await assert.rejects(read(), /16-bit/);
  pcm.writeUInt16LE(16, 34);
  pcm.writeUInt32LE(32001, 40);
  await assert.rejects(read(), /16-bit/);
  await assert.rejects(readWav(new File([], "empty.wav")), /12 MB/);
});
