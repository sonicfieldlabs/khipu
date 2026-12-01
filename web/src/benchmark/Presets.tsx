import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import { benchmarkApi } from "./useBenchmark";

export type Preset = {
  id: string;
  name: string;
  version: string;
  sha256: string;
  configuration: {
    deployment: string;
    exercises: string[];
    conditions: string[];
    seed: number;
    include_spontaneous: boolean;
    max_attempts: number;
  };
};

/** Both entry points resolve the catalogue on the owner, never copy recipe settings. */
export default function Presets({ created }: { created?: () => void }) {
  const [open, setOpen] = useState(false);
  const [rows, setRows] = useState<Preset[]>([]);
  const [selected, setSelected] = useState("");
  const [preview, setPreview] = useState<{ sha256: string } | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [epoch, setEpoch] = useState(0);
  const action = useRef<AbortController | null>(null);
  const blocked = useRef(false);
  useEffect(() => {
    if (!open || document.visibilityState === "hidden") return;
    const controller = new AbortController();
    void benchmarkApi<{ presets: Preset[] }>("/presets", {
      signal: controller.signal,
    })
      .then((r) => {
        if (!controller.signal.aborted) setRows(r.presets);
      })
      .catch((e) => {
        if (!controller.signal.aborted) setError(e.message);
      });
    return () => controller.abort();
  }, [open, epoch]);
  useEffect(() => {
    const clear = () => {
      action.current?.abort();
      setBusy(false);
      setSelected("");
      setRows([]);
      setPreview(null);
      setMessage("");
      setError("");
      setOpen(false);
    };
    const workspace = () => {
      blocked.current = true;
      clear();
    };
    const visibility = () => {
      if (document.visibilityState === "hidden") clear();
      else setEpoch((n) => n + 1);
    };
    window.addEventListener("khipu-workspace-change", workspace);
    document.addEventListener("visibilitychange", visibility);
    return () => {
      action.current?.abort();
      window.removeEventListener("khipu-workspace-change", workspace);
      document.removeEventListener("visibilitychange", visibility);
    };
  }, []);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || blocked.current || document.visibilityState === "hidden")
      return;
    action.current?.abort();
    const controller = new AbortController();
    action.current = controller;
    const data = new FormData(event.currentTarget);
    const body = {
      preset_id: selected,
      name: data.get("name"),
      slug: data.get("slug"),
      description: data.get("description"),
    };
    setBusy(true);
    setError("");
    try {
      if (preview) {
        await benchmarkApi("/templates", {
          body: { ...body, expected: preview.sha256 },
          signal: controller.signal,
        });
        if (controller.signal.aborted) return;
        setPreview(null);
        setMessage(
          "Project workspace created. Open it through the workspace controls, then preview its preset in Eval Runs.",
        );
        created?.();
      } else {
        const value = await benchmarkApi<{ sha256: string }>(
          "/templates/preview",
          { body, signal: controller.signal },
        );
        if (!controller.signal.aborted) setPreview(value);
      }
    } catch (e) {
      if (!controller.signal.aborted) setError((e as Error).message);
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  return (
    <details
      open={open}
      onToggle={(e) => setOpen(e.currentTarget.open)}
      className="eval-presets"
    >
      <summary>
        {created ? "Eval workspace templates" : "Eval exercise presets"}
      </summary>
      <p>
        Four versioned exercises using synthetic conformance files. Preview,
        freeze and start explicitly in Eval; live models remain unqualified.
      </p>
      <label>
        Exercise preset
        <select
          value={selected}
          disabled={busy}
          onChange={(e) => {
            setSelected(e.target.value);
            setPreview(null);
            setMessage("");
          }}
        >
          <option value="">Choose exercise</option>
          {rows.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name} · v{p.version}
            </option>
          ))}
        </select>
      </label>
      {selected && !created && (
        <p>
          <a href={`/eval?view=runs&preset=${encodeURIComponent(selected)}`}>
            Configure in Eval Runs
          </a>
        </p>
      )}
      {selected && created && (
        <form
          onSubmit={(e) => void submit(e)}
          onChange={() => setPreview(null)}
        >
          <fieldset disabled={busy}>
            <legend>New project workspace</legend>
            <label>
              Name
              <input name="name" required maxLength={120} />
            </label>
            <label>
              Slug
              <input
                name="slug"
                required
                pattern="[a-z0-9][a-z0-9-]{1,47}"
                maxLength={48}
              />
            </label>
            <label>
              Description
              <textarea name="description" maxLength={1000} />
            </label>
            <button>
              {preview ? "Create Eval workspace" : "Preview workspace template"}
            </button>
          </fieldset>
        </form>
      )}
      {preview && (
        <details open>
          <summary>Exact workspace and preset</summary>
          <pre>{JSON.stringify(preview, null, 2)}</pre>
        </details>
      )}
      {message && <p role="status">{message}</p>}
      {error && <p role="alert">{error}</p>}
    </details>
  );
}
