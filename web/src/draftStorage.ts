/** One bounded store migrates the four legacy draft keys without live permissions. */
export const draftKeys = [
  "telar-chain-v1",
  "telar-loop-window-v1",
  "telar-loop-modulation-v1",
  "telar-swarm-v1",
] as const;
export const draftContract = "centaur/drafts/v1";
import {
  legacyWorkspaceStorageKey,
  workspaceContext,
  workspaceStorageKey,
} from "./workspaceContext.ts";

const formerDraftKeys: Record<string, (typeof draftKeys)[number]> = {
  "centaur-chain-v1": "telar-chain-v1",
  "centaur-loop-window-v1": "telar-loop-window-v1",
  "centaur-loop-modulation-v1": "telar-loop-modulation-v1",
  "centaur-swarm-v1": "telar-swarm-v1",
};

const oldKey = "centaur-configuration-drafts-v1";
const privateKeys = new Set([
  "password",
  "token",
  "api_key",
  "credentials",
  "authorization",
  "playback",
  "playback_enabled",
  "session_id",
  "microphone_session_id",
  "capture_grant",
  "allow_external_audio",
  "allow_external_text",
  "allow_external_speech",
  "allow_external_memory",
  "permission_ref",
  "expires_at",
  "operation_id",
  "request_id",
  "lease_id",
  "audio_bytes",
  "record",
  "records",
]);
export function configurationValue(value: unknown, depth = 0): any {
  if (depth > 24) throw Error("Configuration is too deeply nested");
  if (Array.isArray(value))
    return value.map((v) => configurationValue(v, depth + 1));
  if (value && typeof value === "object") {
    const object = value as Record<string, unknown>;
    const result: Record<string, unknown> = Object.fromEntries(
      Object.entries(object)
        .filter(([k]) => !privateKeys.has(k.toLowerCase()))
        .map(([k, v]) => [k, configurationValue(v, depth + 1)]),
    );
    if (["microphone", "remote"].includes(String(object.kind))) result.ref = "";
    if ("kind" in object && "ref" in object) delete result.external;
    if ("retention" in result) {
      delete result.retention;
      result.views = [];
    }
    return result;
  }
  return value;
}
function read(storage: Storage) {
  const key = workspaceStorageKey("configuration-drafts", "v1");
  if (!key) return { contract: draftContract, drafts: {} };
  const raw = storage.getItem(key);
  if (raw) {
    if (raw.length > 524288) throw Error("Stored configuration is too large");
    const parsed = JSON.parse(raw);
    if (parsed.contract !== draftContract) throw Error("Unknown draft version");
    return parsed;
  }
  const drafts: Record<string, unknown> = {};
  const context = workspaceContext();
  const formerWorkspaceKey = legacyWorkspaceStorageKey(
    "configuration-drafts",
    "v1",
  );
  const formerWorkspace =
    formerWorkspaceKey && storage.getItem(formerWorkspaceKey);
  if (formerWorkspace && formerWorkspace.length <= 524288) {
    const parsed = JSON.parse(formerWorkspace);
    if (parsed.contract === draftContract)
      for (const [name, value] of Object.entries(parsed.drafts || {}))
        drafts[formerDraftKeys[name] ?? name] = configurationValue(value);
  }
  const marker = "telar:legacy-browser-migration:v1";
  let consumedLegacy = false;
  if (context?.kind === "testing" && !storage.getItem(marker)) {
    for (const [formerName, name] of Object.entries(formerDraftKeys)) {
      try {
        const old = storage.getItem(formerName);
        if (old && old.length <= 524288) {
          storage.setItem(`telar:legacy-backup:v1:${formerName}`, old);
          drafts[name] = configurationValue(JSON.parse(old));
        }
      } catch {
        /* An invalid legacy draft is backed up but not imported. */
      }
    }
    const aggregate = storage.getItem(oldKey);
    if (aggregate && aggregate.length <= 524288)
      try {
        const parsed = JSON.parse(aggregate);
        for (const [name, value] of Object.entries(parsed.drafts || {}))
          drafts[formerDraftKeys[name] ?? name] = configurationValue(value);
        storage.setItem(
          "telar:legacy-backup:v1:configuration-drafts",
          aggregate,
        );
      } catch {
        /* Invalid aggregate is not imported. */
      }
    consumedLegacy = true;
  }
  const migrated = { contract: draftContract, drafts };
  write(storage, migrated, key);
  if (consumedLegacy)
    storage.setItem(
      marker,
      JSON.stringify({ workspace_id: context!.id, consumed: true }),
    );
  return migrated;
}
function write(storage: Storage, value: unknown, explicitKey?: string) {
  const key = explicitKey ?? workspaceStorageKey("configuration-drafts", "v1");
  if (!key) throw Error("Workspace context is not ready");
  const raw = JSON.stringify(configurationValue(value));
  if (raw.length > 524288) throw Error("Stored configuration exceeds 512 KiB");
  storage.setItem(key, raw);
}
export function readDraft(name: string, storage = localStorage) {
  return JSON.stringify(read(storage).drafts[name] ?? null);
}
export function writeDraft(name: string, raw: string, storage = localStorage) {
  if (!(draftKeys as readonly string[]).includes(name))
    throw Error("Unknown draft field");
  const current = read(storage);
  current.drafts[name] = configurationValue(JSON.parse(raw));
  write(storage, current);
}
