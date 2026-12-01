import { scoped } from "./api";

export const inscriptionApi = scoped(
  "/api/owner",
  "Inscription owner unavailable",
);
export type Scope = { kind: string; ref: string }[];
export type InscriptionCapabilities = {
  workspace_ref: string;
  actor_ref: string;
  max_source_bytes: number;
  conventions: Record<string, string>;
  max_context_bytes?: number;
  max_prompt_bytes?: number;
  token_budget?: string;
  supported_scopes?: string[];
  supported_controls?: string[];
};
export type ProfileDocument = {
  document_id: string;
  revision_ref: string;
  representation_ref: string;
  sha256: string;
  byte_count: number;
  terms_ref: string;
};
export type Adoption = {
  adoption_ref: string;
  revision_ref: string;
  document_sha256: string;
  authority_ref: string;
  scope_path: Scope;
};
export type ProfileState = {
  scope_path: Scope;
  active_adoptions: Adoption[];
  state: {
    generation: number;
    applications: Record<string, unknown>[];
    events: Record<string, unknown>[];
  };
};
export type Artifact = {
  representation: {
    representation_id: string;
    form: string;
    source_class: string;
    media_type?: string;
    terms?: { ref: string };
    artifact: { sha256: string; byte_count: number };
    convention: Record<string, unknown>;
    preservation: Record<string, unknown>;
    origin: Record<string, unknown>;
  };
  text: string | null;
  available: boolean;
};
export type RevisionDetail = {
  document: ProfileDocument;
  text: string;
  profile: unknown;
};
export type RecordPage = {
  records: InscriptionRecord[];
  next_cursor?: string | null;
};
export type ByteRange = { start: number; end: number };

export function parseByteRanges(ranges: string): ByteRange[] | null {
  if (!ranges.trim()) return null;
  let last = 0;
  return ranges.split(",").map((item): ByteRange => {
    const match = /^(\d+):(\d+)$/.exec(item.trim());
    if (!match)
      throw new Error(
        "Use ordered start:end byte ranges, separated by commas.",
      );
    const start = Number(match[1]),
      end = Number(match[2]);
    if (
      !Number.isSafeInteger(start) ||
      !Number.isSafeInteger(end) ||
      start < last ||
      start >= end
    )
      throw new Error(
        "Ranges must be ordered, non-overlapping and within the original bytes.",
      );
    last = end;
    return { start, end };
  });
}
export function selectBytes(text: string, ranges: string) {
  const bytes = new TextEncoder().encode(text);
  const selection = parseByteRanges(ranges);
  if (!selection) return { selection: null, text, byteCount: bytes.length };
  const textParts = selection.map(({ start, end }) => {
    if (end > bytes.length)
      throw new Error("A range is outside the original bytes.");
    return new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(
      bytes.subarray(start, end),
    );
  });
  return {
    selection,
    text: textParts.join(""),
    byteCount: selection.reduce(
      (count, item) => count + item.end - item.start,
      0,
    ),
  };
}
export type InscriptionRecord = {
  akousma_id: string;
  created_at: string;
  extensions: {
    earworm_representation: {
      operation_ref: string;
      representations: unknown[];
      accesses: {
        role: string;
        representation_ref: string;
        received_representation_ref: string;
        coverage: unknown;
      }[];
      outputs: { kind: string; representation_ref: string }[];
      binding_refs?: unknown[];
    };
    "oida.representation_execution"?: Record<string, unknown>;
  };
};
export type InscriptionDetail = {
  primary_representation_ref: string;
  record: InscriptionRecord;
  artifacts: Artifact[];
  outputs: { kind: string; representation_ref: string }[];
  relations: unknown[];
  return_basis: unknown;
  memory_parents: string[];
};

export const ownerScope = (
  caps: InscriptionCapabilities,
  workflow = "",
): Scope => [
  { kind: "workspace", ref: caps.workspace_ref },
  ...(workflow ? [{ kind: "workflow", ref: workflow }] : []),
];

export function bytesBase64(bytes: Uint8Array) {
  let binary = "";
  for (let index = 0; index < bytes.length; index += 8192)
    binary += String.fromCharCode(...bytes.subarray(index, index + 8192));
  return btoa(binary);
}

export async function sourceFile(file: File, maxBytes: number) {
  if (file.size > maxBytes)
    throw new Error("Source exceeds the owner's one MiB limit");
  const bytes = new Uint8Array(await file.arrayBuffer());
  const hash = await crypto.subtle.digest("SHA-256", bytes);
  const sha256 = [...new Uint8Array(hash)]
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
  return {
    material_base64: bytesBase64(bytes),
    byte_count: bytes.length,
    sha256,
    name: file.name,
    text: (() => {
      try {
        return new TextDecoder("utf-8", {
          fatal: true,
          ignoreBOM: true,
        }).decode(bytes);
      } catch {
        return null;
      }
    })(),
  };
}

export const inspectionUrl = (record: string) =>
  "/history?view=inscriptions&inscription=" + encodeURIComponent(record);
