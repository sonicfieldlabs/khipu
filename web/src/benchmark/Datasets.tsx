import { useEffect, useRef, useState } from "react";
import { usePrivateRead } from "../usePrivateRead";
import { benchmarkApi } from "./useBenchmark";
import { label, readBenchmarkRoute, type ArtifactSelection } from "./state";
import { PrivateEvidence, useEvalAction } from "./PrivateEvidence";
import CollectionPage, {
  usePage,
  pageParams,
  pagedUrl,
  type PageInfo,
  type PageControl,
} from "./CollectionPage";
import Preparation, { ManifestBatch } from "./Preparation";
import ReferenceAdjudication from "./ReferenceAdjudication";
import Audition from "./Audition";
import Retrospective from "./Retrospective";

export type DatasetItem = {
  id: string;
  exercise: string;
  asset_ids: string[];
  roles: string[];
  label: string;
  label_source: string;
  split: string;
};
export type Dataset = {
  id: string;
  sha256: string;
  body: { name: string; items: DatasetItem[] };
};
export type DatasetSummary = {
  id: string;
  sha256: string;
  body: { name: string; item_count: number; exercises: string[] };
  validation: {
    metadata: "verified";
    source_access: "checked";
    audio_bytes: "not_checked";
  };
};
type Asset = {
  id: string;
  sha256: string;
  body: {
    name: string;
    duration_seconds: number;
    sample_rate: number;
    frames: number;
    parents: string[];
    transform: unknown;
    rights: string;
    source: string;
  };
};
type Listing = {
  audio_page?: PageInfo;
  dataset_page?: PageInfo;
  audio_assets: Asset[];
  datasets: DatasetSummary[];
  audio_assets_unavailable: number;
  datasets_unavailable: number;
};
type Preview = { sha256: string; plan: unknown };
const exercises = [
  "soundscape_to_text",
  "sound_matter",
  "acousmatic_contract",
  "fart",
];
const emptyItem = (): DatasetItem => ({
  id: "item-1",
  exercise: "sound_matter",
  asset_ids: [],
  roles: [],
  label: "undetermined",
  label_source: "",
  split: "pilot",
});

type Navigation = {
  selection?: ArtifactSelection;
  audioPage?: PageControl;
  datasetPage?: PageControl;
};
export default function Datasets(navigation: Navigation = {}) {
  return (
    <PrivateEvidence>
      <DatasetForm navigation={navigation} />
    </PrivateEvidence>
  );
}
function DatasetForm({ navigation }: { navigation: Navigation }) {
  const { run, busy, error, cancel } = useEvalAction();
  const [revision, setRevision] = useState(0);
  const [localSelected, setLocalSelected] = useState(
    () =>
      readBenchmarkRoute(window.location.pathname + window.location.search)
        .artifacts.dataset,
  );
  const selected = navigation.selection?.selected ?? localSelected;
  const setSelected = navigation.selection?.select ?? setLocalSelected;
  const audioPage = usePage(navigation.audioPage);
  const datasetPage = usePage(navigation.datasetPage);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [items, setItems] = useState<DatasetItem[]>([]);
  const [item, setItem] = useState<DatasetItem>(emptyItem);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [exportPreview, setExportPreview] = useState<Preview | null>(null);
  const [message, setMessage] = useState("");
  const [crop, setCrop] = useState({
    asset_id: "",
    start_frame: 0,
    end_frame: 0,
  });
  const refresh = () => {
    audioPage.reset();
    datasetPage.reset();
    setRevision((n) => n + 1);
    setCrop({ asset_id: "", start_frame: 0, end_frame: 0 });
  };
  const file = useRef<HTMLInputElement>(null);
  const listUrl = pagedUrl(
    "/datasets",
    pageParams(audioPage, "asset_"),
    pageParams(datasetPage, "dataset_"),
  );
  const retained = usePrivateRead<{
    listing: Listing;
    dataset: Dataset | null;
  }>({
    key: `eval:datasets:${listUrl}:${audioPage.revision}:${datasetPage.revision}:${revision}:${selected}`,
    load: async (signal) => {
      const [listing, dataset] = await Promise.all([
        benchmarkApi<Listing>(listUrl, { signal, timeout: 25000 }),
        selected
          ? benchmarkApi<Dataset>(`/datasets/${selected}`, {
              signal,
              timeout: 25000,
            })
          : Promise.resolve(null),
      ]);
      return { listing, dataset };
    },
  });
  const listing = retained.value?.listing ?? null;
  // Selector metadata is never a substitute for fully validated selected evidence.
  const dataset = retained.value?.dataset ?? null;
  const readError = retained.error?.message ?? "";
  useEffect(() => {
    if (!retained.value) {
      setPreview(null);
      setExportPreview(null);
    }
  }, [retained.value]);
  useEffect(() => {
    setPreview(null);
  }, [name, description, items, item]);
  useEffect(() => {
    cancel();
    setExportPreview(null);
  }, [selected, cancel]);
  useEffect(() => {
    if (!preview && !exportPreview) return;
    const t = setTimeout(() => {
      setPreview(null);
      setExportPreview(null);
    }, 30000);
    return () => clearTimeout(t);
  }, [preview, exportPreview]);
  const manifest = { name, description, items };
  function edit(patch: Partial<DatasetItem>) {
    setItem((i) => ({ ...i, ...patch }));
  }
  return (
    <section aria-label="Workspace datasets">
      <h2>Workspace audio datasets</h2>
      <p>
        <a href="/eval?view=studies">Design a dataset comparison in Studies</a>
      </p>
      <p>
        Preserve original PCM16 WAV files and freeze exercise membership. File
        provenance is declared by you. Conformance runs use synthetic responses;
        live model execution is pending. Compare dataset runs in Studies.
      </p>
      {(error || readError) && <p role="alert">{error || readError}</p>}
      {message && <p role="status">{message}</p>}
      <p>
        Dataset selectors check metadata and current access. Opening a dataset
        validates its audio bytes.
      </p>
      <Preparation onSaved={() => refresh()} />
      <details className="benchmark-detail" open>
        <summary>1. Add audio</summary>
        <p>
          PCM16 mono/stereo WAV · 8–192 kHz · up to 8 MiB and 120 seconds per
          file. Convert other formats explicitly before upload. No resampling,
          mixing or normalization is applied here.
        </p>
        <form
          className="benchmark-filters"
          onSubmit={(e) => {
            e.preventDefault();
            const form = e.currentTarget;
            const values = new FormData(form);
            const audio = file.current?.files?.[0];
            if (!audio) return;
            void run(async (signal) => {
              if (audio.size > 8 * 1024 * 1024)
                throw new Error("Audio exceeds 8 MiB");
              const bytes = new Uint8Array(await audio.arrayBuffer());
              signal.throwIfAborted();
              let binary = "";
              for (let i = 0; i < bytes.length; i += 8192)
                binary += String.fromCharCode(...bytes.subarray(i, i + 8192));
              await benchmarkApi("/datasets/audio", {
                signal,
                body: {
                  name: String(values.get("name") || audio.name),
                  content_base64: btoa(binary),
                  source: values.get("source"),
                  rights: values.get("rights"),
                  rights_note: values.get("rights_note"),
                  record_ids: String(values.get("records") || "")
                    .split(",")
                    .map((s) => s.trim())
                    .filter(Boolean),
                },
              });
              if (!signal.aborted) {
                form.reset();
                refresh();
                setMessage(
                  "Audio saved with its original bytes and provenance.",
                );
              }
            });
          }}
        >
          <label>
            WAV file
            <input
              ref={file}
              name="audio"
              type="file"
              accept=".wav,audio/wav"
              required
              disabled={busy}
            />
          </label>
          <label>
            Audio name
            <input name="name" maxLength={160} disabled={busy} />
          </label>
          <label>
            Source / recording provenance
            <textarea name="source" required maxLength={2000} disabled={busy} />
          </label>
          <label>
            Rights
            <select name="rights" disabled={busy}>
              <option value="owned">I own the recording</option>
              <option value="licensed">Licensed</option>
              <option value="permission">Permission obtained</option>
              <option value="generated_fixture">Generated test fixture</option>
            </select>
          </label>
          <label>
            Rights details
            <textarea
              name="rights_note"
              required
              maxLength={2000}
              disabled={busy}
            />
          </label>
          <label>
            Linked owner record IDs (optional, comma separated)
            <input name="records" disabled={busy} />
          </label>
          <button disabled={busy}>Save audio</button>
        </form>
      </details>
      <details className="benchmark-detail">
        <summary>Optional: crop an original file</summary>
        <p>
          The original remains retained. Start is inclusive; end is exclusive.
          Frame numbers avoid ambiguous time rounding.
        </p>
        <form
          className="benchmark-filters"
          onSubmit={(e) => {
            e.preventDefault();
            void run(async (signal) => {
              await benchmarkApi("/datasets/crop", { body: crop, signal });
              if (!signal.aborted) {
                refresh();
                setMessage(
                  "Exact frame crop saved with its original source binding.",
                );
              }
            });
          }}
        >
          <label>
            Original file
            <select
              required
              value={crop.asset_id}
              onChange={(e) => {
                const a = listing?.audio_assets.find(
                  (a) => a.id === e.target.value,
                );
                setCrop({
                  asset_id: e.target.value,
                  start_frame: 0,
                  end_frame: a?.body.frames ?? 0,
                });
              }}
            >
              <option value="">Choose original</option>
              {listing?.audio_assets
                .filter((a) => !a.body.parents.length)
                .map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.body.name} · {a.body.sample_rate} Hz · {a.body.frames}{" "}
                    frames
                  </option>
                ))}
            </select>
          </label>
          <label>
            Start frame
            <input
              type="number"
              min={0}
              step={1}
              required
              value={crop.start_frame}
              onChange={(e) =>
                setCrop({ ...crop, start_frame: Number(e.target.value) })
              }
            />
          </label>
          <label>
            End frame
            <input
              type="number"
              min={1}
              step={1}
              required
              value={crop.end_frame}
              onChange={(e) =>
                setCrop({ ...crop, end_frame: Number(e.target.value) })
              }
            />
          </label>
          <button disabled={busy || !crop.asset_id}>Save crop</button>
        </form>
      </details>
      {!!listing &&
        listing.audio_assets_unavailable + listing.datasets_unavailable > 0 && (
          <p role="alert">
            {listing.audio_assets_unavailable} audio files and{" "}
            {listing.datasets_unavailable} datasets are unavailable. Restore
            their sources and owner access to use them.
          </p>
        )}
      <CollectionPage
        title="audio"
        info={listing?.audio_page}
        change={(p) => {
          setCrop({ asset_id: "", start_frame: 0, end_frame: 0 });
          audioPage.set(p);
        }}
        busy={busy}
      />
      <details className="benchmark-detail" open>
        <summary>2. Freeze a dataset revision</summary>
        <p>
          Soundscape-to-Text: 20–30 seconds. Sound Matter: 2–15 seconds.
          Acousmatic Contract: 2–12 seconds. Fart: 2–20 seconds. Acousmatic
          roles and Fart labels are evaluator metadata.
        </p>
        <div className="benchmark-filters">
          <label>
            Dataset name
            <input
              value={name}
              maxLength={160}
              onChange={(e) => setName(e.target.value)}
            />
          </label>
          <label>
            Description
            <textarea
              value={description}
              maxLength={2000}
              onChange={(e) => setDescription(e.target.value)}
            />
          </label>
        </div>
        <form
          className="benchmark-filters"
          onSubmit={(e) => {
            e.preventDefault();
            setItems([...items, item]);
            setItem({ ...emptyItem(), id: `item-${items.length + 2}` });
          }}
        >
          <label>
            Item ID
            <input
              pattern="[A-Za-z0-9_-]{1,80}"
              required
              value={item.id}
              onChange={(e) => edit({ id: e.target.value })}
            />
          </label>
          <label>
            Exercise
            <select
              value={item.exercise}
              onChange={(e) =>
                edit({
                  exercise: e.target.value,
                  asset_ids: [],
                  roles: [],
                  label: "undetermined",
                  label_source: "",
                })
              }
            >
              {exercises.map((x) => (
                <option key={x} value={x}>
                  {label(x)}
                </option>
              ))}
            </select>
          </label>
          <label>
            Split
            <select
              value={item.split}
              onChange={(e) => edit({ split: e.target.value })}
            >
              {["pilot", "development", "held_out"].map((x) => (
                <option key={x}>{x}</option>
              ))}
            </select>
          </label>
          {(item.exercise === "acousmatic_contract"
            ? ["authentic", "constructed", "near_foil"]
            : ["input"]
          ).map((role, index) => (
            <label key={role}>
              {label(role)} audio
              <select
                required
                value={item.asset_ids[index] ?? ""}
                onChange={(e) => {
                  const ids = [...item.asset_ids];
                  ids[index] = e.target.value;
                  edit({
                    asset_ids: ids,
                    roles:
                      item.exercise === "acousmatic_contract"
                        ? ["authentic", "constructed", "near_foil"]
                        : [],
                  });
                }}
              >
                <option value="">Choose audio</option>
                {item.asset_ids[index] &&
                  !listing?.audio_assets.some(
                    (a) => a.id === item.asset_ids[index],
                  ) && (
                    <option value={item.asset_ids[index]}>
                      Selected audio · {item.asset_ids[index].slice(0, 12)}
                    </option>
                  )}
                {listing?.audio_assets.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.body.name} · {a.body.duration_seconds}s ·{" "}
                    {a.id.slice(0, 8)}
                  </option>
                ))}
              </select>
            </label>
          ))}
          {item.exercise === "fart" && (
            <>
              <label>
                Evaluator label
                <select
                  value={item.label}
                  onChange={(e) => edit({ label: e.target.value })}
                >
                  {["undetermined", "target", "foil"].map((x) => (
                    <option key={x}>{x}</option>
                  ))}
                </select>
              </label>
              <label>
                Label provenance
                <textarea
                  value={item.label_source}
                  required={item.label !== "undetermined"}
                  maxLength={2000}
                  onChange={(e) => edit({ label_source: e.target.value })}
                />
              </label>
            </>
          )}
          <button
            disabled={
              busy || items.length >= 16 || items.some((i) => i.id === item.id)
            }
          >
            Add item
          </button>
        </form>
        <ul>
          {items.map((i, n) => (
            <li key={i.id}>
              {i.id} · {label(i.exercise)} · {i.asset_ids.length} clips{" "}
              <button
                disabled={busy}
                onClick={() => setItems(items.filter((_, j) => j !== n))}
              >
                Remove {i.id}
              </button>
            </li>
          ))}
        </ul>
        <button
          disabled={busy || !items.length || !name.trim()}
          onClick={() =>
            void run(async (signal) => {
              setPreview(null);
              const p = await benchmarkApi<Preview>("/datasets/preview", {
                body: manifest,
                signal,
              });
              if (!signal.aborted) setPreview(p);
            })
          }
        >
          Preview dataset
        </button>
        {preview && (
          <section aria-label="Dataset preview">
            <pre>{JSON.stringify(preview.plan, null, 2)}</pre>
            <small className="benchmark-hash">SHA-256: {preview.sha256}</small>
            <button
              disabled={busy}
              onClick={() =>
                void run(async (signal) => {
                  const d = await benchmarkApi<Dataset>("/datasets", {
                    body: { ...manifest, expected: preview.sha256 },
                    signal,
                  });
                  if (!signal.aborted) {
                    setSelected(d.id);
                    setPreview(null);
                    refresh();
                    setMessage(
                      "Dataset frozen. Use its presets or map a retained response below.",
                    );
                  }
                })
              }
            >
              Freeze reviewed dataset
            </button>
          </section>
        )}
      </details>
      <ManifestBatch
        onSaved={(d) => {
          setSelected(d.id);
          refresh();
        }}
      />
      <h3>3. Use a frozen dataset</h3>
      <CollectionPage
        title="datasets"
        info={listing?.dataset_page}
        change={datasetPage.set}
        busy={busy}
      />
      <label>
        Dataset revision
        <select
          value={selected}
          onChange={(e) => {
            setSelected(e.target.value);
          }}
        >
          <option value="">Choose dataset</option>
          {selected && !listing?.datasets.some((d) => d.id === selected) && (
            <option value={selected}>
              {dataset?.body.name ??
                `Selected dataset · ${selected.slice(0, 12)}`}
            </option>
          )}
          {listing?.datasets.map((d) => (
            <option key={d.id} value={d.id}>
              {d.body.name} · {d.id.slice(0, 12)}
            </option>
          ))}
        </select>
      </label>
      {dataset && (
        <section
          key={`${dataset.id}:${dataset.sha256}`}
          aria-label="Selected dataset"
          className="benchmark-detail"
        >
          <h3>{dataset.body.name}</h3>
          <small className="benchmark-hash">{dataset.sha256}</small>
          <div className="benchmark-actions">
            {[...new Set(dataset.body.items.map((i) => i.exercise))].map(
              (x) => (
                <a
                  key={x}
                  href={`/eval?view=runs&preset=${x}-v1&dataset=${dataset.id}`}
                >
                  {label(x)} conformance preset
                </a>
              ),
            )}
          </div>
          <details>
            <summary>Frozen membership and provenance</summary>
            <pre>{JSON.stringify(dataset.body, null, 2)}</pre>
            {dataset.body.items.map((i) => (
              <section key={i.id}>
                <h4>{i.id}</h4>
                {i.asset_ids.map((id, n) => (
                  <div key={id}>
                    <p>
                      {i.roles[n] ?? "Input audio"} · {id.slice(0, 12)}
                    </p>
                    <Audition
                      path={`/audio/datasets/${dataset.id}/${i.id}/${id}?expected=${dataset.sha256}`}
                    />
                  </div>
                ))}
              </section>
            ))}
          </details>
          <DatasetReference dataset={dataset} />
          <ReferenceAdjudication dataset={dataset} />
          <Preparation dataset={dataset} onSaved={() => refresh()} />
          <Retrospective dataset={dataset} />
          <h4>Portable dataset package</h4>
          <p>
            Includes exact audio, transforms, references and reviewed evidence.
            Native campaigns enter this export once an evaluation selects a
            response. Imports remain data-only archives.
          </p>
          <button
            disabled={busy}
            onClick={() =>
              void run(async (signal) => {
                setExportPreview(null);
                const p = await benchmarkApi<Preview>(
                  `/datasets/${dataset.id}/export/preview`,
                  { method: "POST", signal, timeout: 25000 },
                );
                if (!signal.aborted) setExportPreview(p);
              })
            }
          >
            Preview dataset export
          </button>
          {exportPreview && (
            <>
              <pre>{JSON.stringify(exportPreview, null, 2)}</pre>
              <button
                disabled={busy}
                onClick={() =>
                  void run(async (signal) => {
                    await benchmarkApi(
                      `/datasets/${dataset.id}/export?expected=${exportPreview.sha256}`,
                      { method: "POST", signal, timeout: 25000 },
                    );
                    if (!signal.aborted) {
                      setExportPreview(null);
                      setMessage(
                        "Dataset package saved. Open Data to inspect and download it.",
                      );
                    }
                  })
                }
              >
                Save reviewed dataset package
              </button>
            </>
          )}
          <p>
            <a href="/eval?view=data">Open Data packages</a> ·{" "}
            <a href="/eval?view=review">Open review queue</a>
          </p>
        </section>
      )}
    </section>
  );
}

function DatasetReference({ dataset }: { dataset: Dataset }) {
  const { run, busy, error } = useEvalAction();
  const [itemId, setItemId] = useState(dataset.body.items[0].id);
  const [rubrics, setRubrics] = useState<
    { exercise: string; criteria: Record<string, unknown> }[]
  >([]);
  const [saved, setSaved] = useState("");
  const item = dataset.body.items.find((i) => i.id === itemId)!;
  useEffect(() => {
    const c = new AbortController();
    void benchmarkApi<{ rubrics: typeof rubrics }>("/rubrics", {
      signal: c.signal,
    })
      .then((v) => {
        if (!c.signal.aborted) setRubrics(v.rubrics);
      })
      .catch(() => {});
    return () => c.abort();
  }, []);
  const rules = rubrics.find((r) => r.exercise === item.exercise);
  return (
    <details>
      <summary>Curate an evaluator reference</summary>
      <p>
        Add sourced assertions for the criteria you can assess. Blank assertions
        remain unavailable. References do not establish semantic gold and are
        excluded from subject requests.
      </p>
      {error && <p role="alert">{error}</p>}
      {saved && (
        <p role="status">
          Reference saved: {saved}. Select it when preparing a review.
        </p>
      )}
      <label>
        Reference item
        <select value={itemId} onChange={(e) => setItemId(e.target.value)}>
          {dataset.body.items.map((i) => (
            <option key={i.id}>{i.id}</option>
          ))}
        </select>
      </label>
      <form
        key={itemId}
        className="benchmark-filters"
        onSubmit={(e) => {
          e.preventDefault();
          const form = e.currentTarget;
          const f = new FormData(form);
          void run(async (signal) => {
            const assertions = Object.keys(rules?.criteria ?? {})
              .filter((k) => String(f.get(k) || "").trim())
              .map((k) => ({
                id: k,
                criterion: k,
                clip_id: f.get("clip"),
                text: f.get(k),
                basis: f.get("basis"),
                source: f.get("source"),
              }));
            const row = await benchmarkApi<{ id: string }>(
              `/datasets/${dataset.id}/references`,
              {
                body: {
                  item_id: itemId,
                  author: f.get("author"),
                  assertions,
                  idempotency_key: crypto.randomUUID(),
                },
                signal,
              },
            );
            if (!signal.aborted) {
              setSaved(row.id);
              form.reset();
            }
          });
        }}
      >
        <label>
          Reference author
          <input name="author" required maxLength={100} />
        </label>
        <label>
          Reference clip
          <select name="clip">
            {item.asset_ids.map((id, n) => (
              <option key={id} value={id}>
                {item.roles[n] ?? "Input"} · {id.slice(0, 12)}
              </option>
            ))}
          </select>
        </label>
        <label>
          Evidence basis
          <select name="basis">
            {[
              "human_report",
              "source_record",
              "measurement",
              "synthetic_generator",
            ].map((b) => (
              <option key={b}>{b}</option>
            ))}
          </select>
        </label>
        <label>
          Assertion source
          <textarea name="source" required maxLength={2000} />
        </label>
        {Object.keys(rules?.criteria ?? {}).map((k) => (
          <label key={k}>
            {label(k)} assertion
            <textarea name={k} maxLength={2000} />
          </label>
        ))}
        <button disabled={busy || !rules}>Save dataset reference</button>
      </form>
    </details>
  );
}
