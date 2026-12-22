import { scoped } from "./api";
import { harnessName } from "./ListeningAccounts";
import type { HarnessRole, HarnessTarget, Options } from "./khipuSettings";
import {
  decisionSettings,
  externalFor,
  initial,
  initialDecision,
} from "./khipuSettings";

export const harnessApi = scoped(
  "/api/owner/harnesses/",
  "Direct operation unavailable",
);
export type DirectId = "codex" | "antigravity";
export type Choice<R extends HarnessRole = HarnessRole> = {
  target: HarnessTarget<R>;
  effort: string;
};
export type Offer<R extends HarnessRole = HarnessRole> = {
  capability: {
    target: HarnessTarget<R>;
    qualification?: string;
    verified?: boolean;
  };
  efforts: string[];
  default_effort: string | null;
};
export type Discovery = {
  version: string;
  models: Offer<"listening">[];
  text_models: {
    reasoning: Offer<"reasoning">[];
    decision: Offer<"decision">[];
  };
};
export type Allowance = {
  harness_id: DirectId;
  provider: string;
  tokens_per_turn: number;
  deadline_seconds: number;
  remaining: { calls: number; audio_ms: number; tokens: number } | null;
  slots: number;
  held_tokens: number;
  unknown: number;
};
export type Job = {
  operation: string;
  requested: HarnessTarget;
  status: string;
  effective_model?: string;
  effort?: string;
  task?: string;
  audio_ms: number;
  tokens?: number;
  updated: number;
  remembered: boolean;
};
export type Usage = { allowances: Allowance[]; jobs: Job[] };
export const keyOf = (target: HarnessTarget) =>
  JSON.stringify([
    target.harness_id,
    target.transport,
    target.provider_id,
    target.model_id,
    target.role,
    target.deployment_id,
  ]);
export function budgetProblem(a?: Allowance, turns = 1, audioMs = 0) {
  if (!a?.remaining) return "Subscription limits unavailable";
  if (a.unknown)
    return "Unconfirmed submission. Review its receipt before continuing.";
  if (!a.slots) return "All provider slots are held";
  if (a.remaining.calls < turns) return "Insufficient calls remaining";
  if (a.remaining.tokens < a.tokens_per_turn * turns)
    return "Insufficient tokens for the reservation";
  if (a.remaining.audio_ms < audioMs)
    return "Insufficient audio time remaining";
  return "";
}
export const roleLabel = (pin: HarnessTarget, effort?: string | null) =>
  [harnessName(pin.harness_id), pin.model_id, effort && effort + " effort"]
    .filter(Boolean)
    .join(" · ");

export function directRoles(o?: Partial<Options> | null) {
  if (!o) return [];
  return [
    o.reasoning_harness &&
      "Inquiry · " + roleLabel(o.reasoning_harness, o.reasoning_effort),
    o.decision_harness &&
      "Decision · " + roleLabel(o.decision_harness, o.decision_effort),
  ].filter((s): s is string => !!s);
}
export function runSteps(config: {
  target: string;
  options: unknown;
  chain: unknown;
  loop: unknown;
  swarm: unknown;
}): Options[] {
  const steps = (v: unknown) =>
    Array.isArray((v as { steps?: unknown })?.steps)
      ? (v as { steps: Options[] }).steps
      : [];
  if (config.target === "quick") return [config.options as Options];
  if (config.target === "swarm")
    return Array.isArray(config.swarm) ? config.swarm.flatMap(steps) : [];
  if (config.target === "chain" || config.target === "loop")
    return steps(config[config.target]);
  return [];
}
export function directProblem(o: Options) {
  if (!o?.reasoning_harness && !o?.decision_harness) return "";
  const a = externalFor(o.source, o.source).external;
  if (!a?.text || !a.speech || !a.memory)
    return "Grant text, memory and speech for this source";
  if (o.decision_harness && !o.decision?.allow_external_text)
    return "Permit external decision text";
  if (
    o.reasoning_harness &&
    (!o.reasoning_effort || !validQuestion(o.question))
  )
    return "Choose an inquiry effort and a question without paths or URLs";
  if (o.decision_harness && !o.decision_effort)
    return "Choose a decision effort";
  return "";
}
export const validQuestion = (text: string) =>
  !!text?.trim() && text.trim().length <= 1800 && !/data:|[/\\]/i.test(text);
export function changeRole(
  o: Options,
  role: "reasoning" | "decision",
  choice: Choice | null,
  base: Partial<Options> = initial,
): Options {
  // A changed destination needs new text permissions even when the source stays the same.
  const { source } = grantText(o, false);
  if (role === "reasoning") {
    if (choice && choice.target.role !== "reasoning")
      throw Error("Choose a reasoning model");
    return {
      ...o,
      source,
      decision: o.decision_harness
        ? { ...o.decision, allow_external_text: false }
        : o.decision,
      reasoning: !!choice || !!base.reasoning,
      reasoning_harness: choice?.target as
        HarnessTarget<"reasoning"> | undefined,
      reasoning_effort: choice?.effort,
      provider_id:
        choice?.target.provider_id ?? base.provider_id ?? initial.provider_id,
      model_id: choice?.target.model_id ?? base.model_id ?? null,
      reasoning_context: choice
        ? o.reasoning_context.includes("memory")
          ? "memory"
          : "record"
        : (base.reasoning_context ?? initial.reasoning_context),
      reasoning_sound: choice
        ? true
        : (base.reasoning_sound ?? initial.reasoning_sound),
    };
  }
  if (choice && choice.target.role !== "decision")
    throw Error("Choose a decision model");
  const decision = choice
    ? decisionSettings({
        ...o.decision,
        enabled: true,
        provider_id: choice.target.provider_id,
        model_id: choice.target.model_id,
        allow_external_text: false,
        fallback: "stop",
        fallback_provider_id: null,
        fallback_model_id: null,
        revision: null,
        limits: { ...o.decision?.limits, max_cost_usd: null },
      })
    : decisionSettings(base.decision ?? initialDecision);
  return {
    ...o,
    source,
    decision,
    decision_harness: choice?.target as HarnessTarget<"decision"> | undefined,
    decision_effort: choice?.effort,
  };
}

export function grantText(o: Options, enabled: boolean): Options {
  const { kind, ref } = o.source;
  const { external: current, allow_external_audio } = externalFor(
    o.source,
    o.source,
  );
  // Text consent must never complete a partial audio grant.
  const audio = !!(allow_external_audio && current?.speech);
  return {
    ...o,
    source: {
      ...o.source,
      allow_external_audio: audio,
      external:
        enabled || audio || current?.web
          ? {
              kind,
              ref,
              ...current,
              speech: enabled || audio,
              text: enabled,
              memory: enabled,
            }
          : null,
    },
    decision: o.decision_harness
      ? { ...o.decision, allow_external_text: enabled }
      : o.decision,
  };
}

export async function readWav(file: File) {
  if (!file.size || file.size > 12_000_000)
    throw Error("Choose a WAV up to 12 MB.");
  const raw = await file.arrayBuffer(),
    view = new DataView(raw),
    bytes = new Uint8Array(raw);
  const tag = (i: number) => String.fromCharCode(...bytes.subarray(i, i + 4));
  let rate = 0,
    channels = 0,
    frames = 0;
  if (tag(0) === "RIFF" && tag(8) === "WAVE") {
    for (let i = 12; i + 8 <= bytes.length;) {
      const size = view.getUint32(i + 4, true);
      const start = i + 8;
      if (start + size > bytes.length) break;
      if (
        tag(i) === "fmt " &&
        size >= 16 &&
        view.getUint16(start, true) === 1 &&
        view.getUint16(start + 14, true) === 16
      ) {
        channels = view.getUint16(start + 2, true);
        rate = view.getUint32(start + 4, true);
      }
      if (tag(i) === "data") {
        frames = size / (2 * channels);
        break;
      }
      i = start + size + (size % 2);
    }
  }
  if (
    ![1, 2].includes(channels) ||
    rate < 8000 ||
    rate > 48000 ||
    !Number.isInteger(frames) ||
    frames <= 0 ||
    frames > rate * 60
  )
    throw Error(
      "Choose a 16-bit PCM WAV, mono or stereo, 8–48 kHz, up to 60 seconds.",
    );
  const hash = Array.from(
    new Uint8Array(await crypto.subtle.digest("SHA-256", raw)),
    (b) => b.toString(16).padStart(2, "0"),
  ).join("");
  const chunks: string[] = [];
  for (let i = 0; i < bytes.length; i += 24576)
    chunks.push(btoa(String.fromCharCode(...bytes.subarray(i, i + 24576))));
  return {
    hash,
    base64: chunks.join(""),
    ms: Math.ceil((frames * 1000) / rate),
    channels,
    rate,
  };
}

export function changeToOwner(o: Options, base?: Partial<Options>) {
  if (o.reasoning_harness) o = changeRole(o, "reasoning", null, base);
  if (o.decision_harness) o = changeRole(o, "decision", null, base);
  return o;
}
