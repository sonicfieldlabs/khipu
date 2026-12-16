import { useEffect, useState, useMemo } from "react";
import { soundLabel } from "./AudioLibrary";
import { AcousticSearch } from "./AcousticSearch";
import { usePrivateAction, usePrivateRead } from "./usePrivateRead";
import { openStackSection } from "./stackSections";
import {
  api,
  type Props,
  type Catalog,
  type Group,
  type Offer,
  type OnMemory,
} from "./analysisApi";
import { Evaluation } from "./AnalysisEvaluation";
import { ProcessForm } from "./ProcessingForm";
import { Audition } from "./AnalysisAudition";

function locationAsset() {
  const id = new URLSearchParams(location.search).get("asset") || "";
  return /^(library:[a-f0-9]{64}|record:[A-Za-z0-9._:-]{1,140})$/.test(id)
    ? id
    : "";
}
function choose(key: string) {
  openStackSection("analysis", "?asset=library:" + key);
}

export default function AnalysisPanel({ library, onMemoryChange }: Props) {
  const [asset, setAsset] = useState(locationAsset);
  const [review, setReview] = useState(location.search);
  useEffect(() => {
    const change = () => {
      if (location.pathname === "/stack/analysis") {
        setAsset(locationAsset());
        setReview(location.search);
      }
    };
    window.addEventListener("popstate", change);
    return () => window.removeEventListener("popstate", change);
  }, []);
  const catalog = usePrivateRead<Catalog>({
    key: "analysis-catalog",
    interval: 30000,
    load: (signal) => api("/catalog", { signal }),
  });
  const [filter, setFilter] = useState("");
  const sound = useMemo(
    () => library.items.find((s) => "library:" + s.key === asset),
    [asset, library.items],
  );
  const choices = useMemo(() => {
    const text = filter.trim().toLowerCase(),
      rows = [];
    for (const item of library.items) {
      if (item === sound) continue;
      if (
        !text ||
        [item.title, item.sound_id, item.retained?.kind, item.retained?.role]
          .join(" ")
          .toLowerCase()
          .includes(text)
      )
        rows.push(item);
      if (rows.length >= 100) break;
    }
    return sound ? [sound, ...rows] : rows;
  }, [filter, library.items, sound]);
  const key = asset.startsWith("library:") ? asset.slice(8) : "";
  const offer = usePrivateRead<Offer>({
    key: "processing-source:" + key,
    enabled: !!key,
    load: (signal) => api("/sources/" + key, { signal }),
  });
  const [job, setJob] = useState("");
  const jobs = usePrivateRead<{ jobs: Group[] }>({
    key: "processing-jobs",
    interval: 5000,
    load: (signal) => api("/processing", { signal }),
  });
  const seeds = asset ? [{ id: asset, title: sound?.title ?? asset }] : [];
  return (
    <div className="listening-console">
      <div className="jukebox-toolbar">
        {library.items.length > 100 && (
          <label>
            Find a Library sound
            <input
              type="search"
              placeholder="Title, sound ID, material or role"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
            />
            <small>Showing up to 100 matches and the selected source</small>
          </label>
        )}
        <label>
          Analysis source
          <select
            value={asset}
            onChange={(e) =>
              openStackSection(
                "analysis",
                e.target.value
                  ? "?asset=" + encodeURIComponent(e.target.value)
                  : "",
              )
            }
          >
            <option value="">Choose a retained sound</option>
            {asset && !sound && <option value={asset}>{asset}</option>}
            {choices.map((s) => (
              <option value={"library:" + s.key} key={s.key}>
                {soundLabel(s)}
              </option>
            ))}
          </select>
        </label>
        <button
          type="button"
          onClick={() => {
            library.refresh();
            void catalog.refresh().catch(() => {});
            void jobs.refresh().catch(() => {});
          }}
        >
          Refresh
        </button>
      </div>
      {catalog.error && <p role="alert">{catalog.error.message}</p>}
      {offer.error && <p role="alert">{offer.error.message}</p>}
      {asset.startsWith("record:") && (
        <p>
          Evaluation uses the eligible retained recording. Choose a Library
          sound for processing.
        </p>
      )}
      {offer.value && (
        <p className="break">
          {sound?.retained?.kind} · {offer.value.duration.toFixed(3)} s ·
          SHA-256 {offer.value.sha256}
        </p>
      )}
      {asset && catalog.value && (
        <Evaluation
          key={asset}
          catalog={catalog.value}
          asset={asset}
          sounds={choices}
        />
      )}
      {key && offer.value && catalog.value && (
        <ProcessForm
          key={key + offer.value.sha256 + review}
          source={offer.value}
          catalog={catalog.value}
          onRequest={setJob}
          onUpdate={() => {
            void jobs.refresh().catch(() => {});
            library.refresh();
          }}
          onMemoryChange={onMemoryChange}
        />
      )}
      <section>
        <h3>Processing history</h3>
        <label>
          Recover a request
          <select value={job} onChange={(e) => setJob(e.target.value)}>
            <option value="">Select a request</option>
            {job && !jobs.value?.jobs.some((j) => j.id === job) && (
              <option value={job}>{job}</option>
            )}
            {jobs.value?.jobs.map((j: any) => (
              <option value={j.id} key={j.id}>
                {j.operation} · {j.status} · {j.id}
              </option>
            ))}
          </select>
        </label>
        {jobs.error && <p role="alert">{jobs.error.message}</p>}
        {job && (
          <Receipt
            key={job}
            id={job}
            onMemoryChange={onMemoryChange}
            refresh={library.refresh}
          />
        )}
      </section>
      <AcousticSearch key={asset} analysis seeds={seeds} onSound={choose} />
    </div>
  );
}

function Receipt({
  id,
  onMemoryChange,
  refresh,
}: {
  id: string;
  onMemoryChange: OnMemory;
  refresh: () => void;
}) {
  const retained = usePrivateRead<Group>({
    key: "processing:" + id,
    interval: (g) =>
      g && ["done", "failed", "refused", "cancelled"].includes(g.status)
        ? 20000
        : 2000,
    load: (signal) => api("/processing/" + id, { signal }),
  });
  const action = usePrivateAction();
  const group = retained.value;
  const [role, setRole] = useState("");
  const output =
    group?.outputs.find((o) => o.role === role) ?? group?.outputs[0];
  const [parent, setParent] = useState<string>();
  useEffect(() => {
    if (group?.status === "done") refresh();
  }, [group?.status]);
  return (
    <article>
      <p className="break">
        {id} · {group?.status ?? "Checking request…"}
      </p>
      {(retained.error || action.error) && (
        <p role="alert">{action.error || retained.error?.message}</p>
      )}
      <button
        type="button"
        onClick={() => void retained.refresh().catch(() => {})}
      >
        Check receipt
      </button>
      {group?.status === "running" && (
        <button
          type="button"
          disabled={action.busy}
          onClick={() =>
            void action.run(async (signal) => {
              await api("/processing/" + id + "/cancel", { body: {}, signal });
              signal.throwIfAborted();
              await retained.refresh();
            })
          }
        >
          Cancel processing
        </button>
      )}
      {group?.status === "needs_review" && (
        <p>
          Waiting for a verified owner receipt. This request will not be
          resubmitted.
        </p>
      )}
      {group?.status === "done" && output && (
        <>
          <h4>
            {group.request.operation} ·{" "}
            {group.request.model === "mock"
              ? "Simulated processing"
              : group.request.model}
          </h4>
          <label>
            Output role
            <select
              value={output.role}
              onChange={(e) => setRole(e.target.value)}
            >
              {group.outputs.map((o) => (
                <option value={o.role} key={o.key}>
                  {o.role}
                </option>
              ))}
            </select>
          </label>
          <div
            style={{
              display: "grid",
              gap: "1rem",
              gridTemplateColumns:
                "repeat(auto-fit,minmax(min(100%,20rem),1fr))",
            }}
          >
            <Audition
              source={group.original}
              label="Original interval"
              start={group.request.start}
              seconds={group.request.seconds}
              onMemoryChange={(rid) => {
                setParent(rid ?? undefined);
                onMemoryChange(rid);
              }}
            />
            <Audition
              key={output.key}
              source={output}
              label={output.role}
              seconds={output.duration}
              onMemoryChange={onMemoryChange}
              parent={parent ?? group.request.source_record_id}
            />
          </div>
          <p className="break">Output SHA-256 {output.sha256}</p>
          <button type="button" onClick={() => choose(output.key)}>
            Use derivative for analysis and retrieval
          </button>
          <button type="button" onClick={() => choose(group.original.key)}>
            Return to original
          </button>
        </>
      )}
      {group && (
        <details>
          <summary>Inspect request, lineage and time map</summary>
          <pre>{JSON.stringify(group, null, 2)}</pre>
        </details>
      )}
    </article>
  );
}
