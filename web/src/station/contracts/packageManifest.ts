/** Package envelope validation shared by the browser and local server. */
export const CONTRACT = "telar/station-package/v1";
export class PackageError extends Error {}
export interface ManifestFile {
  path: string;
  sha256: string;
  bytes: number;
}

export interface Manifest {
  contract: typeof CONTRACT;
  created_at: string;
  producer: { system?: string; version?: string; source_sha256?: string };
  workspace: { name?: string; slug?: string; kind?: string } | null;
  session: {
    key: string;
    kind: string;
    id: string;
    status?: string;
    started_at?: string;
    ended_at?: string;
  };
  audience: string;
  sharing: { audio?: { generated?: boolean; input_excerpts?: boolean } };
  counts: Record<string, number>;
  files: ManifestFile[];
  cannot_establish: string[];
}

const object = (v: unknown): v is Record<string, unknown> =>
  typeof v === "object" && v !== null && !Array.isArray(v);
const text = (v: unknown): v is string =>
  typeof v === "string" && v.length > 0 && v.length <= 400;
export function validateManifest(value: unknown): Manifest {
  if (!object(value) || value.contract !== CONTRACT)
    throw new PackageError("Not a Station package");
  const s = value.session;
  if (
    !object(s) ||
    ![
      "run",
      "loop",
      "chain",
      "swarm",
      "attention",
      "discovery",
      "session",
    ].includes(String(s.kind)) ||
    !text(s.id) ||
    s.key !== `${s.kind}:${s.id}`
  )
    throw new PackageError("Invalid package session");
  if (!object(value.producer) || !text(value.producer.system))
    throw new PackageError("Invalid package producer");
  if (value.workspace !== null && !object(value.workspace))
    throw new PackageError("Invalid package workspace");
  for (const [container, keys] of [
    [s, ["key", "id", "status", "started_at", "ended_at"]],
    [value.producer, ["system", "version", "source_sha256"]],
    [value.workspace ?? {}, ["name", "slug", "kind", "id"]],
  ] as [Record<string, unknown>, string[]][]) {
    for (const key of keys)
      if (container[key] !== undefined && !text(container[key]))
        throw new PackageError("Invalid package display field");
  }
  if (
    !text(value.created_at) ||
    !Number.isFinite(Date.parse(value.created_at)) ||
    value.audience !== "local"
  )
    throw new PackageError("Invalid package date or audience");
  if (
    !object(value.sharing) ||
    Object.values(value.sharing).some(
      (v) =>
        !object(v) ||
        Object.values(v).some((flag) => typeof flag !== "boolean"),
    )
  )
    throw new PackageError("Invalid package sharing");
  if (
    !object(value.counts) ||
    Object.values(value.counts).some(
      (n) => !Number.isSafeInteger(n) || (n as number) < 0,
    )
  )
    throw new PackageError("Invalid package counts");
  if (
    !Array.isArray(value.cannot_establish) ||
    value.cannot_establish.some((v) => typeof v !== "string")
  )
    throw new PackageError("Invalid package limitations");
  if (
    !Array.isArray(value.files) ||
    value.files.length < 3 ||
    value.files.length > 10000
  )
    throw new PackageError("Invalid package file list");
  const seen = new Set<string>();
  let total = 0;
  for (const row of value.files) {
    if (
      !object(row) ||
      typeof row.path !== "string" ||
      !/^(?:(?:timeline|content|audio)\.json|audio\/[0-9a-f]{64}\.(?:wav|flac|mp3|ogg))$/.test(
        row.path,
      ) ||
      typeof row.sha256 !== "string" ||
      !/^[0-9a-f]{64}$/.test(row.sha256) ||
      !Number.isSafeInteger(row.bytes) ||
      (row.bytes as number) < 0 ||
      (row.bytes as number) >
        (row.path.endsWith(".json") ? 32 : 64) * 1024 * 1024 ||
      seen.has(row.path)
    )
      throw new PackageError("Invalid or duplicate package file");
    if (row.path.startsWith("audio/") && row.path.slice(6, 70) !== row.sha256)
      throw new PackageError("Audio filename disagrees with digest");
    seen.add(row.path);
    total += row.bytes as number;
  }
  if (
    ["timeline.json", "content.json", "audio.json"].some(
      (path) => !seen.has(path),
    ) ||
    total > 608 * 1024 * 1024
  )
    throw new PackageError("Missing indexes or excessive package size");
  return value as unknown as Manifest;
}
