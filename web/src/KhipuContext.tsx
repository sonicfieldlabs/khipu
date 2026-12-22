import { circuitSettings } from "./circuit";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useReducer,
  useRef,
  useState,
} from "react";
import type { Dispatch, ReactNode, SetStateAction } from "react";
import {
  decisionSettings,
  initial,
  normalizeSourceModel,
  type Options,
  type Source,
  type RetentionMode,
} from "./khipuSettings";
import type { SituatedSettings } from "./ReasoningPanel";
import { request } from "./api";
import { readBounded } from "./bundle";
import { useCatalog } from "./catalog";
import {
  assertResponseWorkspace,
  workspaceMutationHeaders,
  workspaceRequestSignal,
} from "./workspaceContext";
export type KhipuFile = {
  id: string;
  name: string;
  url: string;
  enabled: boolean;
  state: string;
  error?: string;
  path?: string;
};
type Choice = Pick<Source, "ref" | "label" | "mode" | "start_seconds">;
const kinds: Source["kind"][] = [
  "file",
  "radio",
  "cosmic",
  "microphone",
  "library",
];
const reasoningKeys = [
  "reasoning",
  "provider_id",
  "model_id",
  "reasoning_sound",
  "reasoning_context",
  "generation_model",
  "duration",
] as const;
const resolve = <T,>(value: SetStateAction<T>, current: T): T =>
  typeof value === "function" ? (value as (v: T) => T)(current) : value;
function ownerReasoning(config: SituatedSettings): Partial<Options> {
  return {
    reasoning: config.enabled,
    provider_id: config.provider_id,
    model_id: config.model_id,

    reasoning_sound: config.context.sound,
    reasoning_context: config.context.memories
      ? config.context.web
        ? "memory_web"
        : "memory"
      : config.context.web
        ? "web"
        : "record",
  };
}
function withReasoning(options: Options, config: SituatedSettings): Options {
  return {
    ...options,
    ...(!options.reasoning_harness && ownerReasoning(config)),
    generation_model: config.rules
      .generation_model as Options["generation_model"],
    duration: config.rules.generation_seconds,
  };
}
function configured(state: State): SituatedSettings | null {
  if (!state.details) return null;
  const o = state.options.reasoning_harness
    ? {
        ...state.options,
        ...state.ownerDefaults,
        decision: state.options.decision,
      }
    : state.options;
  return {
    ...state.details,
    enabled: o.reasoning,
    provider_id: o.provider_id,
    model_id: o.model_id,
    rules: {
      ...state.details.rules,
      generation_model: o.generation_model,
      generation_seconds: o.duration,
    },
    context: {
      sound: o.reasoning_sound,
      memories: o.reasoning_context.includes("memory"),
      web: o.reasoning_context.includes("web"),
    },
  };
}
type State = {
  options: Options;
  ownerDefaults?: Partial<Options>;
  choices: Partial<Record<Source["kind"], Choice>>;
  swarm: boolean;
  details: SituatedSettings | null;
  dirtyReasoning: boolean;
  dirtyDecision: string[];
  decisionLoaded: boolean;
  generationMode: Exclude<Options["generation"], "off">;
  files: KhipuFile[];
};
const signatureOf = (value: SituatedSettings | null) =>
  JSON.stringify(value ? { ...value, _revision: undefined } : null);
type Action =
  | { type: "hydrateDecision"; value: Options["decision"]; force?: boolean }
  | { type: "ack"; submitted: string; value: SituatedSettings }
  | { type: "reload"; value: SituatedSettings }
  | { type: "options"; value: SetStateAction<Options> }
  | { type: "choice"; kind: Source["kind"]; value: Partial<Choice> }
  | { type: "mode"; value: number }
  | { type: "reasoning"; value: SetStateAction<SituatedSettings | null> }
  | { type: "hydrate"; value: SituatedSettings }
  | { type: "files"; value: SetStateAction<KhipuFile[]> };
function changed(state: State, options: Options): State {
  const next = {
    ...initial,
    ...options,
    source: normalizeSourceModel({ ...initial.source, ...options.source }),
    decision: decisionSettings(options.decision ?? initial.decision),
    ...(options.circuit ? { circuit: circuitSettings(options.circuit) } : {}),
  };
  // A role override is a run choice. Never autosave it as an Oída provider.
  const ownerDefaults = { ...state.ownerDefaults };
  if (next.reasoning_harness && !state.options.reasoning_harness) {
    const {
      reasoning,
      provider_id,
      model_id,
      reasoning_sound,
      reasoning_context,
    } = state.options;
    Object.assign(ownerDefaults, {
      reasoning,
      provider_id,
      model_id,
      reasoning_sound,
      reasoning_context,
    });
  }
  if (next.decision_harness && !state.options.decision_harness)
    ownerDefaults.decision = state.options.decision;
  if (
    next.source.external &&
    (next.source.external.kind !== next.source.kind ||
      next.source.external.ref !== next.source.ref)
  )
    next.source = {
      ...next.source,
      external: null,
      allow_external_audio: false,
    };
  if (!next.source.ref.startsWith("folder:")) delete next.source.folder_sweep;
  if (next.source.kind === "radio" && next.source.ref.startsWith("radio_")) {
    if (next.retention_mode === "preserve") {
      next.retention_mode = "temp_buffer";
    }
    if (next.aperture) next.aperture = { ...next.aperture, views: [] };
  }
  if (next.aperture) next.source.aperture = next.aperture;
  else delete next.source.aperture;
  const mode: RetentionMode =
    next.retention_mode ||
    (next.memory === "record_audio" ? "preserve" : "do_not_preserve");
  next.retention_mode = mode;
  next.memory = mode === "do_not_preserve" ? "record" : "record_audio";
  next.source.retain_library_audio = mode === "preserve";
  next.source.retention_mode = mode;
  next.source.buffer_ttl_seconds = next.buffer_ttl_seconds ?? null;
  return {
    ...state,
    options: next,
    ownerDefaults,
    dirtyDecision:
      next.decision_harness || state.options.decision_harness
        ? state.dirtyDecision
        : [
            ...new Set([
              ...state.dirtyDecision,
              ...Object.keys(next.decision).filter(
                (key) =>
                  key !== "limits" &&
                  JSON.stringify(
                    next.decision[key as keyof Options["decision"]],
                  ) !==
                    JSON.stringify(
                      state.options.decision[key as keyof Options["decision"]],
                    ),
              ),
              ...Object.keys(next.decision.limits)
                .filter(
                  (key) =>
                    next.decision.limits[
                      key as keyof typeof next.decision.limits
                    ] !==
                    state.options.decision.limits[
                      key as keyof typeof next.decision.limits
                    ],
                )
                .map((key) => `limits.${key}`),
            ]),
          ],
    choices: {
      ...state.choices,
      [next.source.kind]: {
        ref: next.source.ref,
        label: next.source.label,
        mode: next.source.mode,
        start_seconds: next.source.start_seconds,
      },
    },
    // Choosing another signal leaves Swarm; filling an empty one (the library's default,
    // chosen once its list arrives) does not, so /stack/quick-setup?target=swarm holds.
    swarm:
      next.source.kind !== state.options.source.kind ||
      (!!state.options.source.ref &&
        next.source.ref !== state.options.source.ref)
        ? false
        : state.swarm,
    dirtyReasoning:
      state.dirtyReasoning ||
      reasoningKeys.some(
        (k) =>
          next[k] !== state.options[k] &&
          (k === "duration" ||
            k === "generation_model" ||
            (!next.reasoning_harness && !state.options.reasoning_harness)),
      ),
    generationMode:
      next.generation === "off" ? state.generationMode : next.generation,
  };
}
export function reducer(state: State, action: Action): State {
  if (action.type === "hydrateDecision") {
    if (state.options.decision_harness) {
      const base = state.ownerDefaults?.decision ?? initial.decision;
      const loaded = reducer(
        {
          ...state,
          options: { ...state.options, decision_harness: null, decision: base },
        },
        action,
      );
      return {
        ...state,
        decisionLoaded: true,
        ownerDefaults: {
          ...state.ownerDefaults,
          decision: loaded.options.decision,
        },
      };
    }
    const decision = {
      ...decisionSettings(action.value),
      enabled: state.options.decision.enabled,
    };
    for (const key of action.force ? [] : state.dirtyDecision) {
      if (key.startsWith("limits.")) {
        const field = key.slice(7) as keyof typeof decision.limits;
        decision.limits = {
          ...decision.limits,
          [field]: state.options.decision.limits[field],
        };
        continue;
      }
      Object.assign(decision, {
        [key]: state.options.decision[key as keyof Options["decision"]],
      });
    }
    // Provider changes bind an explicit default/null model to that provider.
    if (!action.force && state.dirtyDecision.includes("provider_id"))
      decision.model_id = state.options.decision.model_id;
    return {
      ...state,
      dirtyDecision: action.force ? [] : state.dirtyDecision,
      decisionLoaded: true,
      options: { ...state.options, decision },
    };
  }
  if (
    action.type === "reload" ||
    (action.type === "ack" &&
      signatureOf(configured(state)) === action.submitted)
  )
    return {
      ...state,
      details: action.value,
      options: withReasoning(state.options, action.value),
      ownerDefaults: {
        ...state.ownerDefaults,
        ...ownerReasoning(action.value),
      },
      dirtyReasoning: false,
    };
  if (action.type === "ack") return state;
  if (action.type === "options")
    return changed(state, resolve(action.value, state.options));
  if (action.type === "files")
    return { ...state, files: resolve(action.value, state.files) };
  if (action.type === "hydrate")
    return {
      ...state,
      details:
        state.dirtyReasoning && state.details ? state.details : action.value,
      ownerDefaults: state.dirtyReasoning
        ? state.ownerDefaults
        : { ...state.ownerDefaults, ...ownerReasoning(action.value) },
      options: state.dirtyReasoning
        ? state.options
        : withReasoning(state.options, action.value),
    };
  if (action.type === "reasoning") {
    const config = resolve(action.value, configured(state));
    return config
      ? {
          ...changed(state, withReasoning(state.options, config)),
          details: config,
          ownerDefaults: { ...state.ownerDefaults, ...ownerReasoning(config) },
          dirtyReasoning: true,
        }
      : state;
  }
  if (action.type === "mode") {
    if (action.value === 5) return { ...state, swarm: true };
    const kind = action.value === 6 ? "simulated" : kinds[action.value];
    if (!kind) return state;
    return {
      ...changed(state, {
        ...state.options,
        source: {
          ...state.options.source,
          kind,
          ref: "",
          label: kind,
          start_seconds: 0,
          ...state.choices[kind],
        },
      }),
      swarm: false,
    };
  }
  const choice = {
    ref: "",
    label: action.kind,
    mode: "live" as const,
    start_seconds: 0,
    ...state.choices[action.kind],
    ...action.value,
  };
  const next = {
    ...state,
    choices: { ...state.choices, [action.kind]: choice },
  };
  return state.options.source.kind === action.kind
    ? changed(next, {
        ...state.options,
        source: { ...state.options.source, ...choice },
      })
    : next;
}
async function reasoningRequest(body?: unknown) {
  return request<SituatedSettings>("/api/owner/reasoning/config", {
    method: body ? "POST" : "GET",
    body,
    limit: 131072,
    fallback: "Reasoning settings could not be saved",
  });
}
function useKhipuState() {
  const [state, dispatch] = useReducer(reducer, {
    options: initial,
    choices: {},
    swarm: false,
    details: null,
    dirtyReasoning: false,
    dirtyDecision: [],
    decisionLoaded: false,
    generationMode: "prompt",
    files: [],
  });
  const [syncStatus, setSyncStatus] = useState("");
  const catalog = useCatalog();
  const hydrateDecision = useCallback(
    (value: Options["decision"], force = false) =>
      dispatch({ type: "hydrateDecision", value, force }),
    [],
  );
  useEffect(() => {
    const controller = new AbortController();
    request<Options["decision"] & { _revision?: string }>(
      "/api/owner/routing/config",
      { signal: controller.signal },
    )
      .then((value) => {
        if (!controller.signal.aborted && !current.current.decisionLoaded)
          hydrateDecision(decisionSettings(value));
      })
      .catch(() => {});
    return () => controller.abort();
  }, [hydrateDecision]);
  const current = useRef(state);
  current.current = state;
  const queued = useRef(Promise.resolve());
  const saved = useRef("");
  const revision = useRef<string | undefined>(undefined);
  const setOptions = useCallback<Dispatch<SetStateAction<Options>>>(
    (value) => dispatch({ type: "options", value }),
    [],
  );
  const setReasoning = useCallback<
    Dispatch<SetStateAction<SituatedSettings | null>>
  >((value) => dispatch({ type: "reasoning", value }), []);
  const hydrateReasoning = useCallback((value: SituatedSettings) => {
    if (!current.current.dirtyReasoning || !current.current.details)
      revision.current = value._revision;
    dispatch({ type: "hydrate", value });
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    request<SituatedSettings>("/api/owner/reasoning/config", {
      signal: controller.signal,
    })
      .then((value) => {
        if (
          !controller.signal.aborted &&
          !current.current.details &&
          value?.rules &&
          value?.context
        )
          hydrateReasoning(value);
      })
      .catch(() => {});
    return () => controller.abort();
  }, [hydrateReasoning]);
  const choose = useCallback(
    (kind: Source["kind"], value: Partial<Choice>) =>
      dispatch({ type: "choice", kind, value }),
    [],
  );
  const setSourceMode = useCallback(
    (value: number) => dispatch({ type: "mode", value }),
    [],
  );
  const setFiles = useCallback<Dispatch<SetStateAction<KhipuFile[]>>>(
    (value) => dispatch({ type: "files", value }),
    [],
  );
  const uploads = useRef(
    new Map<string, { url: string; controller: AbortController }>(),
  );
  const uploadFile = useCallback(
    async (file: File) => {
      if (uploads.current.size >= 12)
        throw Error(
          "Keep up to 12 files in Signals. Remove a file to add more.",
        );
      if (!file.size || file.size > 64 * 1024 * 1024)
        throw Error("Choose a nonempty audio file up to 64 MiB.");
      const id = crypto.randomUUID(),
        url = URL.createObjectURL(file),
        controller = new AbortController();
      uploads.current.set(id, { url, controller });
      setFiles((rows) => [
        ...rows,
        { id, name: file.name, url, enabled: false, state: "Uploading to Mac" },
      ]);
      try {
        const body = new FormData();
        body.append("file", file);
        const response = await fetch("/api/owner/sources/upload", {
          method: "POST",
          body,
          headers: workspaceMutationHeaders(),
          signal: AbortSignal.any([
            controller.signal,
            workspaceRequestSignal(),
            AbortSignal.timeout(120000),
          ]),
        });
        assertResponseWorkspace(response);
        let value: any = null;
        try {
          value = JSON.parse(
            new TextDecoder().decode(
              await readBounded(response, 131072, { allowError: true }),
            ),
          );
        } catch {
          if (response.ok)
            throw Error("Upload returned an unreadable response");
        }
        if (!response.ok)
          throw Error(
            typeof value?.detail === "string" ? value.detail : "Upload failed",
          );
        if (controller.signal.aborted) throw Error("Upload cancelled");
        setFiles((rows) =>
          rows.map((row) =>
            row.id === id
              ? { ...row, path: value.path, enabled: true, state: "Ready" }
              : row,
          ),
        );
        return { id, path: value.path as string };
      } catch (e) {
        if (!controller.signal.aborted)
          setFiles((rows) =>
            rows.map((row) =>
              row.id === id
                ? {
                    ...row,
                    state: "Upload failed",
                    error: (e as Error).message,
                  }
                : row,
            ),
          );
        throw e;
      }
    },
    [setFiles],
  );
  const removeFile = useCallback(
    (id: string) => {
      const file = current.current.files.find((f) => f.id === id);
      if (file?.path === current.current.choices.file?.ref)
        choose("file", { ref: "", label: "Audio file", start_seconds: 0 });
      const owned = uploads.current.get(id);
      if (owned) {
        owned.controller.abort();
        URL.revokeObjectURL(owned.url);
        uploads.current.delete(id);
      }
      setFiles((rows) => rows.filter((row) => row.id !== id));
    },
    [setFiles, choose],
  );
  const stopUploads = useCallback(() => {
    for (const owned of uploads.current.values()) owned.controller.abort();
    setFiles((rows) =>
      rows.map((row) => ({
        ...row,
        enabled: false,
        state: row.path ? row.state : "Upload cancelled",
      })),
    );
  }, [setFiles]);
  useEffect(
    () => () => {
      for (const owned of uploads.current.values()) {
        owned.controller.abort();
        URL.revokeObjectURL(owned.url);
      }
      uploads.current.clear();
    },
    [],
  );
  const flushReasoning = useCallback(() => {
    const task = queued.current
      .catch(() => {})
      .then(async () => {
        const snapshot = current.current,
          config = configured(snapshot);
        if (!config || !snapshot.dirtyReasoning) return;
        const signature = signatureOf(config);
        if (saved.current === signature) return;
        setSyncStatus("Saving reasoning settings…");
        try {
          const result = await reasoningRequest({
            ...config,
            _revision: revision.current,
          });
          revision.current = result._revision;
          dispatch({ type: "ack", submitted: signature, value: result });
          saved.current = signature;
          setSyncStatus("");
          window.dispatchEvent(new Event("situated-settings-changed"));
        } catch (e) {
          setSyncStatus((e as Error).message);
          throw e;
        }
      });
    queued.current = task;
    return task;
  }, []);
  const reloadReasoning = useCallback(async () => {
    await queued.current.catch(() => {});
    const value = await reasoningRequest();
    revision.current = value._revision;
    saved.current = signatureOf(value);
    dispatch({ type: "reload", value });
    setSyncStatus("");
  }, []);
  const config = configured(state),
    signature = signatureOf(config);
  useEffect(() => {
    if (!state.dirtyReasoning || !config) return;
    const timer = setTimeout(() => void flushReasoning().catch(() => {}), 500);
    return () => clearTimeout(timer);
  }, [signature, state.dirtyReasoning, flushReasoning]);
  return {
    ...state,
    catalog,
    sourceMode: state.swarm
      ? 5
      : state.options.source.kind === "simulated"
        ? 6
        : kinds.indexOf(state.options.source.kind),
    reasoning: config,
    setOptions,
    setReasoning,
    hydrateReasoning,
    hydrateDecision,
    choose,
    setSourceMode,
    setFiles,
    uploadFile,
    removeFile,
    stopUploads,
    flushReasoning,
    reloadReasoning,
    syncStatus,
  };
}
const KhipuContext = createContext<ReturnType<typeof useKhipuState> | null>(
  null,
);
export function KhipuProvider({ children }: { children: ReactNode }) {
  const value = useKhipuState();
  return (
    <KhipuContext.Provider value={value}>{children}</KhipuContext.Provider>
  );
}
export function useKhipu() {
  const value = useContext(KhipuContext);
  if (!value) throw Error("Khipu settings provider missing");
  return value;
}

export function useKhipuOption<K extends keyof Options>(
  key: K,
): [Options[K], Dispatch<SetStateAction<Options[K]>>] {
  const { options, setOptions } = useKhipu();
  const set = useCallback<Dispatch<SetStateAction<Options[K]>>>(
    (value) => setOptions((o) => ({ ...o, [key]: resolve(value, o[key]) })),
    [key, setOptions],
  );
  return [options[key], set];
}
