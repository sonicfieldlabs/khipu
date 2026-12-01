/**
 * Station packages (`telar/station-package/v1`): one execution Khipu wrote to disk, with the
 * content and audio the Station would have been shown at export time. Khipu serves its
 * workspace's packages read-only (`routes.packages`, `routes.packageFiles`); this module
 * trusts none of it. Indexes are checked before replay; audio is checked on demand before
 * playback. Invalid indexes refuse the package, while a changed audio file refuses that sound.
 * Nothing here reaches Khipu's owners.
 */
import {
  ALIAS,
  gate,
  validatePeaks,
  type AudioBackend,
  type Peaks,
} from "../audio/playback.ts";
import {
  ContentStore,
  type ContentItem,
  type ContentRef,
} from "../content/content.ts";
import type { Timeline } from "../contracts/types.ts";
import { validateTimeline } from "../contracts/validate.ts";
import { readContentAnswer, referenceKey } from "../contracts/content.ts";
import { bounded, deadline, routes, type Fetch } from "./khipu.ts";

import {
  validateManifest,
  PackageError,
  type Manifest,
  type ManifestFile,
} from "../contracts/packageManifest.ts";
export {
  validateManifest,
  PackageError,
  CONTRACT,
} from "../contracts/packageManifest.ts";
export type { Manifest, ManifestFile } from "../contracts/packageManifest.ts";
const JSON_BYTES = 32 * 1024 * 1024;
const AUDIO_BYTES = 128 * 1024 * 1024;
const NAME = /^[A-Za-z0-9._-]{1,160}$/;
const AUDIO_TYPES: Record<string, string> = {
  wav: "audio/wav",
  flac: "audio/flac",
  mp3: "audio/mpeg",
  ogg: "audio/ogg",
};

export interface PackageRow {
  name: string;
  session?: { key?: string; kind?: string; started_at?: string };
  created_at?: string;
  counts?: Record<string, number>;
  /** Khipu's listing state (`awaiting_verification`, `verified`, `invalid`) and its reason. */
  state?: string;
  reason?: string;
}

/** The listing's name for `read`: the index is Khipu's package listing, not a package file. */
const INDEX = "index.json";

export interface AudioRow {
  alias: string;
  role: "output" | "input";
  /** For an input excerpt, the records Khipu found it attached to when it wrote the package. */
  records: string[];
  file: string;
  sha256: string;
  bytes: number;
  peaks: Peaks;
}

export interface OpenedPackage {
  name: string;
  manifest: Manifest;
  timeline: Timeline;
  content: ContentStore;
  audio: Map<string, AudioRow>;
  backend: AudioBackend;
  /** Audio rows the package names but does not hold, with Khipu's reason. */
  omitted: { alias?: string; reason: string }[];
}

const isObject = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

const hex = (buffer: ArrayBuffer) =>
  [...new Uint8Array(buffer)]
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");

export async function sha256(bytes: Uint8Array): Promise<string> {
  return hex(
    await crypto.subtle.digest("SHA-256", bytes as Uint8Array<ArrayBuffer>),
  );
}

async function read(
  path: string,
  limit: number,
  fetchImpl: Fetch,
  signal?: AbortSignal,
): Promise<Uint8Array> {
  const requestSignal = deadline(signal);
  let response: Response;
  try {
    response = await fetchImpl(
      path === INDEX ? routes.packages : `${routes.packageFiles}${path}`,
      {
        cache: "no-store",
        credentials: "same-origin",
        redirect: "error",
        signal: requestSignal,
      },
    );
  } catch (error) {
    if (signal?.aborted) throw error;
    throw new PackageError("Khipu's packages are not reachable.");
  }
  if (!response.ok)
    throw new PackageError(
      `${path.split("/").slice(1).join("/") || path} is not in the package (${response.status})`,
    );
  try {
    return await bounded(response, limit, requestSignal);
  } catch (error) {
    if (signal?.aborted) throw error;
    throw new PackageError(
      `${path} could not be read within the package size or time limit`,
    );
  }
}

/** Refuse unless the bytes are exactly the ones the manifest lists. */
export async function verified(
  bytes: Uint8Array,
  row: ManifestFile,
): Promise<Uint8Array> {
  if (bytes.byteLength !== row.bytes)
    throw new PackageError(
      `${row.path} does not match the manifest: ${bytes.byteLength} bytes, the manifest says ${row.bytes}`,
    );
  if ((await sha256(bytes)) !== row.sha256)
    throw new PackageError(
      `${row.path} does not match the manifest: its SHA-256 differs`,
    );
  return bytes;
}

const parse = (bytes: Uint8Array, path: string): unknown => {
  try {
    return JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes));
  } catch {
    throw new PackageError(`${path} is not readable JSON`);
  }
};

function contentItems(
  value: unknown,
): { ref: ContentRef; item: ContentItem }[] {
  if (
    !isObject(value) ||
    value.contract !== "telar/station-content/v1" ||
    value.audience !== "local" ||
    !Array.isArray(value.items)
  )
    throw new PackageError("content.json holds no items");
  const seen = new Set<string>();
  return value.items.map((raw, index) => {
    const answer = readContentAnswer(raw, "reject");
    if (!answer.ok && answer.problem === "shape")
      throw new PackageError(
        `content.json item ${index} is not a content answer`,
      );
    if (!answer.ok) throw new PackageError("Invalid or undisclosed content");
    const key = referenceKey(answer.ref);
    if (seen.has(key)) throw new PackageError("Duplicate content reference");
    seen.add(key);
    return { ref: answer.ref, item: answer.item };
  });
}

function peaksOf(value: unknown): Peaks {
  if (!isObject(value) || value.state !== "derived") {
    const reason =
      isObject(value) && typeof value.reason === "string"
        ? value.reason
        : "No peaks in this package";
    return { state: "unavailable", reason };
  }
  return validatePeaks(value);
}

function audioRows(value: unknown, files: Map<string, ManifestFile>) {
  const audio = new Map<string, AudioRow>();
  const omitted: OpenedPackage["omitted"] = [];
  if (
    !isObject(value) ||
    typeof value.requested !== "boolean" ||
    !Array.isArray(value.items)
  )
    throw new PackageError("audio.json holds no items");
  const aliases = new Set<string>();
  for (const raw of value.items) {
    if (!isObject(raw))
      throw new PackageError("audio.json holds an unreadable row");
    const alias = typeof raw.alias === "string" ? raw.alias : undefined;
    if (
      !["included", "not_included", "unavailable"].includes(
        String(raw.state),
      ) ||
      (raw.alias !== undefined &&
        (!alias || !ALIAS.test(alias) || aliases.has(alias)))
    )
      throw new PackageError("Invalid or duplicate audio entry");
    if (alias) aliases.add(alias);
    if (raw.state !== "included") {
      omitted.push({
        alias,
        reason:
          typeof raw.reason === "string"
            ? raw.reason
            : String(raw.state ?? "not included"),
      });
      continue;
    }
    if (
      raw.records !== undefined &&
      (!Array.isArray(raw.records) ||
        raw.records.some((r) => typeof r !== "string"))
    )
      throw new PackageError("Invalid audio record references");
    const listed =
      typeof raw.file === "string" ? files.get(raw.file) : undefined;
    if (
      !["input", "output"].includes(String(raw.role)) ||
      !alias ||
      !ALIAS.test(alias) ||
      !listed ||
      !listed.path.startsWith("audio/") ||
      listed.sha256 !== raw.sha256 ||
      listed.bytes !== raw.bytes
    )
      throw new PackageError(
        `audio.json names a sound the manifest does not vouch for${alias ? ` (${alias})` : ""}`,
      );
    audio.set(alias, {
      alias,
      role: raw.role === "input" ? "input" : "output",
      records: Array.isArray(raw.records)
        ? raw.records.filter((r): r is string => typeof r === "string")
        : [],
      file: listed.path,
      sha256: listed.sha256,
      bytes: listed.bytes,
      peaks: peaksOf(raw.peaks),
    });
  }
  const used = new Set([...audio.values()].map((row) => row.file));
  if (
    [...files.keys()].some(
      (path) => path.startsWith("audio/") && !used.has(path),
    )
  )
    throw new PackageError("Unreferenced package audio");
  return { audio, omitted };
}

export async function listPackages(
  fetchImpl: Fetch = routes.fetch,
  signal?: AbortSignal,
): Promise<PackageRow[]> {
  const value = parse(
    await read(INDEX, 1024 * 1024, fetchImpl, signal),
    "the package listing",
  );
  if (!isObject(value) || !Array.isArray(value.packages))
    throw new PackageError("The package index is unreadable");
  return value.packages.filter((row): row is PackageRow => {
    if (!isObject(row) || typeof row.name !== "string" || !NAME.test(row.name))
      return false;
    if (row.created_at !== undefined && typeof row.created_at !== "string")
      return false;
    if (
      (row.state !== undefined && typeof row.state !== "string") ||
      (row.reason !== undefined && typeof row.reason !== "string")
    )
      return false;
    if (
      row.session !== undefined &&
      (!isObject(row.session) ||
        ["key", "kind", "started_at"].some(
          (key) =>
            row.session &&
            (row.session as Record<string, unknown>)[key] !== undefined &&
            typeof (row.session as Record<string, unknown>)[key] !== "string",
        ))
    )
      return false;
    return (
      row.counts === undefined ||
      (isObject(row.counts) &&
        Object.values(row.counts).every(
          (v) => Number.isSafeInteger(v) && (v as number) >= 0,
        ))
    );
  });
}

export async function openPackage(
  name: string,
  fetchImpl: Fetch = routes.fetch,
  signal?: AbortSignal,
): Promise<OpenedPackage> {
  if (!NAME.test(name)) throw new PackageError("Not a package name");
  const manifest = validateManifest(
    parse(
      await read(`${name}/manifest.json`, 1024 * 1024, fetchImpl, signal),
      "manifest.json",
    ),
  );
  const files = new Map(manifest.files.map((row) => [row.path, row]));
  const json = async (path: string) =>
    parse(
      await verified(
        await read(`${name}/${path}`, JSON_BYTES, fetchImpl, signal),
        files.get(path)!,
      ),
      path,
    );

  const timeline = validateTimeline(await json("timeline.json"));
  if (
    timeline.session.key !== manifest.session.key ||
    timeline.session.kind !== manifest.session.kind ||
    timeline.session.id !== manifest.session.id
  )
    throw new PackageError(
      "timeline.json is not the session the manifest names",
    );
  const content = new ContentStore(undefined, "Not in this package");
  const items = contentItems(await json("content.json"));
  for (const { ref, item } of items) content.prime(ref, item);
  const { audio, omitted } = files.has("audio.json")
    ? audioRows(await json("audio.json"), files)
    : { audio: new Map<string, AudioRow>(), omitted: [] };

  const actualCounts: Record<string, number> = {
    events: timeline.events.length,
    content: items.length,
    content_shared: items.filter(({ item }) => item.state === "shared").length,
    audio_included: audio.size,
    audio_bytes: [...audio.values()].reduce((sum, row) => sum + row.bytes, 0),
  };
  for (const [key, count] of Object.entries(actualCounts))
    if (manifest.counts[key] !== undefined && manifest.counts[key] !== count)
      throw new PackageError("Package counts disagree with its indexes");
  const backend: AudioBackend = {
    id: `package:${name}`,
    has: (alias) => audio.has(alias),
    async peaks(alias) {
      return (
        audio.get(alias)?.peaks ?? {
          state: "unavailable",
          reason: "Not in this package",
        }
      );
    },
    async audio(alias, audioSignal) {
      if (!gate.enabled) throw new Error("Enable playback first");
      const row = audio.get(alias);
      if (!row) throw new PackageError("This sound is not in the package");
      const bytes = await verified(
        await read(`${name}/${row.file}`, AUDIO_BYTES, fetchImpl, audioSignal),
        files.get(row.file)!,
      );
      const type =
        AUDIO_TYPES[row.file.slice(row.file.lastIndexOf(".") + 1)] ??
        "application/octet-stream";
      return new Blob([bytes as Uint8Array<ArrayBuffer>], { type });
    },
  };
  return { name, manifest, timeline, content, audio, backend, omitted };
}

/** Record id → the input excerpt the package holds for it, as audio.json names it. */
export function packageInputs(pkg: OpenedPackage): Map<string, string> {
  const inputs = new Map<string, string>();
  for (const row of pkg.audio.values())
    if (row.role === "input")
      for (const record of row.records) inputs.set(record, row.alias);
  return inputs;
}

/** The provenance line: who wrote it, from what, when, and that it is a copy. */
export function packageProvenance(pkg: OpenedPackage): string {
  const m = pkg.manifest;
  const producer = [m.producer.system ?? "unknown producer", m.producer.version]
    .filter(Boolean)
    .join(" ");
  const workspace = m.workspace?.name ? ` (${m.workspace.name})` : "";
  return `Package written by ${producer}${workspace} at ${m.created_at} · ${m.session.key} · timeline and indexes verified against manifest (SHA-256); audio verified on playback · a copy: content as it was shared then`;
}
