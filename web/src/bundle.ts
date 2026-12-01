export type Projection = {
  projection_contract: "akousmata/public-record/v1";
  akousma_id: string;
  created_at: string;
  source_schema_version: string;
  summary?: string;
  subject?: string;
  tags?: string[];
  listener_types?: string[];
  provenance?: Record<string, string>;
  audio?: Record<string, number>;
};
export type Snapshot = {
  contract: "listeningstackweb/snapshot/v1";
  snapshot_id: string;
  source_time: string;
  records: Projection[];
  run: {
    ref: string;
    record_ref: string;
    engine: "stub";
    gateway_contract: string;
  };
  stages: {
    reception: "cached";
    listening: "cached";
    voicing: "unavailable";
    composing: "unavailable";
    condensing: "cached";
  };
};
export type Manifest = {
  contract: "listeningstackweb/cache-manifest/v1";
  snapshot: string;
  sha256: string;
  created_at: string;
  expires_at: string;
  policy_revision: string;
  audio: {
    file: string;
    sha256: string;
    permission: "synthetic-demonstration";
    description: string;
  };
};
export type Bundle = { manifest: Manifest; snapshot: Snapshot };
const RECORD_KEYS = new Set([
  "projection_contract",
  "akousma_id",
  "created_at",
  "source_schema_version",
  "summary",
  "subject",
  "tags",
  "listener_types",
  "provenance",
  "audio",
]);
function keys(value: Record<string, unknown>, allowed: string[]) {
  if (Object.keys(value).some((k) => !allowed.includes(k)))
    throw Error("Unknown projected field");
}
function object(value: unknown): asserts value is Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value))
    throw Error("Invalid object");
}
function date(value: unknown): asserts value is string {
  if (typeof value !== "string" || !Number.isFinite(Date.parse(value)))
    throw Error("Invalid source time");
}
function hash(value: unknown): asserts value is string {
  if (typeof value !== "string" || !/^[a-f0-9]{64}$/.test(value))
    throw Error("Invalid digest");
}
export function projection(value: unknown): Projection {
  object(value);
  if (
    Object.keys(value).some((k) => !RECORD_KEYS.has(k)) ||
    value.projection_contract !== "akousmata/public-record/v1" ||
    typeof value.akousma_id !== "string" ||
    !/^[\w-]{1,128}$/.test(value.akousma_id) ||
    typeof value.source_schema_version !== "string"
  )
    throw Error("Unsupported public record");
  date(value.created_at);
  for (const key of ["summary", "subject"])
    if (value[key] !== undefined && typeof value[key] !== "string")
      throw Error("Invalid record text");
  if (
    value.tags !== undefined &&
    (!Array.isArray(value.tags) ||
      !value.tags.every((v) => typeof v === "string"))
  )
    throw Error("Invalid tags");
  if (
    value.listener_types !== undefined &&
    (!Array.isArray(value.listener_types) ||
      !value.listener_types.every((v) => typeof v === "string"))
  )
    throw Error("Invalid listener types");
  if (value.provenance !== undefined) {
    object(value.provenance);
    if (
      Object.entries(value.provenance).some(
        ([k, v]) =>
          ![
            "originating_app",
            "origin",
            "source_type",
            "consent_status",
          ].includes(k) || typeof v !== "string",
      )
    )
      throw Error("Invalid provenance");
  }
  if (value.audio !== undefined) {
    object(value.audio);
    if (
      Object.entries(value.audio).some(
        ([k, v]) =>
          !["duration_seconds", "sample_rate", "channels"].includes(k) ||
          typeof v !== "number" ||
          !Number.isFinite(v),
      )
    )
      throw Error("Invalid audio metadata");
  }
  return value as Projection;
}
export function parseManifest(value: unknown, now = Date.now()): Manifest {
  object(value);
  object(value.audio);
  keys(value, [
    "contract",
    "snapshot",
    "sha256",
    "created_at",
    "expires_at",
    "policy_revision",
    "audio",
  ]);
  keys(value.audio, ["file", "sha256", "permission", "description"]);
  if (
    value.contract !== "listeningstackweb/cache-manifest/v1" ||
    value.snapshot !== "snapshot.json" ||
    value.audio.file !== "pulse.wav" ||
    value.audio.permission !== "synthetic-demonstration" ||
    typeof value.audio.description !== "string" ||
    typeof value.policy_revision !== "string"
  )
    throw Error("Unsupported snapshot manifest");
  hash(value.sha256);
  hash(value.audio.sha256);
  date(value.created_at);
  date(value.expires_at);
  if (Date.parse(value.expires_at) <= now)
    throw Error("This cached snapshot has expired.");
  if (
    Date.parse(value.created_at) > now + 60_000 ||
    Date.parse(value.expires_at) <= Date.parse(value.created_at)
  )
    throw Error("Invalid snapshot coverage");
  return value as Manifest;
}
export function parseSnapshot(value: unknown): Snapshot {
  object(value);
  object(value.run);
  object(value.stages);
  keys(value, [
    "contract",
    "snapshot_id",
    "source_time",
    "records",
    "run",
    "stages",
  ]);
  keys(value.run, ["ref", "record_ref", "engine", "gateway_contract"]);
  keys(value.stages, [
    "reception",
    "listening",
    "voicing",
    "composing",
    "condensing",
  ]);
  if (
    value.contract !== "listeningstackweb/snapshot/v1" ||
    typeof value.snapshot_id !== "string" ||
    !Array.isArray(value.records) ||
    value.records.length !== 1
  )
    throw Error("Unsupported cached example");
  value.records.forEach(projection);
  date(value.source_time);
  if (
    value.run.engine !== "stub" ||
    typeof value.run.ref !== "string" ||
    !value.run.ref ||
    value.run.record_ref !== (value.records[0] as Projection).akousma_id ||
    value.run.gateway_contract !== "oida/gateway/v0.6"
  )
    throw Error("Unresolved cached run");
  for (const [stage, state] of Object.entries({
    reception: "cached",
    listening: "cached",
    voicing: "unavailable",
    composing: "unavailable",
    condensing: "cached",
  }))
    if (value.stages[stage] !== state) throw Error("Unsupported stage state");
  return value as Snapshot;
}
export async function digest(bytes: Uint8Array): Promise<string> {
  return [
    ...new Uint8Array(
      await crypto.subtle.digest("SHA-256", new Uint8Array(bytes).buffer),
    ),
  ]
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}
export async function readBounded(
  response: Response,
  max: number,
  options: { allowError?: boolean } = {},
): Promise<Uint8Array> {
  if ((!response.ok && !options.allowError) || !response.body)
    throw Error("The requested view is unavailable.");
  const reader = response.body.getReader();
  const chunks: Uint8Array[] = [];
  let size = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      size += value.length;
      if (size > max) throw Error("Response exceeds the supported size.");
      chunks.push(value);
    }
  } finally {
    await reader.cancel();
  }
  const bytes = new Uint8Array(size);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.length;
  }
  return bytes;
}
const decode = (bytes: Uint8Array): unknown =>
  JSON.parse(new TextDecoder().decode(bytes));
export async function loadBundle(signal?: AbortSignal): Promise<Bundle> {
  const manifest = parseManifest(
    decode(
      await readBounded(
        await fetch("./demo/manifest.json", { signal, cache: "no-store" }),
        16_384,
      ),
    ),
  );
  const bytes = await readBounded(
    await fetch("./demo/snapshot.json", { signal, cache: "no-store" }),
    131_072,
  );
  if ((await digest(bytes)) !== manifest.sha256)
    throw Error("Snapshot integrity check failed.");
  return { manifest, snapshot: parseSnapshot(decode(bytes)) };
}
export async function loadAudio(
  manifest: Manifest,
  signal: AbortSignal,
): Promise<Blob> {
  parseManifest(manifest);
  const bytes = await readBounded(
    await fetch("./demo/pulse.wav", { signal, cache: "no-store" }),
    1_048_576,
  );
  if ((await digest(bytes)) !== manifest.audio.sha256)
    throw Error("Audio integrity check failed.");
  return new Blob([new Uint8Array(bytes).buffer], { type: "audio/wav" });
}
export function age(iso: string, now = Date.now()): string {
  const mins = Math.max(0, Math.floor((now - Date.parse(iso)) / 60_000));
  return mins < 60
    ? `${mins} min old`
    : mins < 1440
      ? `${Math.floor(mins / 60)} h old`
      : `${Math.floor(mins / 1440)} days old`;
}
