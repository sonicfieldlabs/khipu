import { useEffect, useState } from "react";
import { age, loadAudio, loadBundle } from "./bundle";
import type { Bundle, Manifest, Projection } from "./bundle";
import { download, RecordDialog } from "./RecordDialog";
function Audio({ manifest }: { manifest: Manifest }) {
  const [src, setSrc] = useState("");
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const changed = (event: Event) => {
      if ((event as CustomEvent).detail.enabled && error)
        setAttempt((value) => value + 1);
    };
    window.addEventListener("khipu-playback-change", changed);
    return () => window.removeEventListener("khipu-playback-change", changed);
  }, [error]);
  useEffect(() => {
    setError("");
    setSrc("");
    const controller = new AbortController();
    let url = "";
    loadAudio(manifest, controller.signal)
      .then((blob) => {
        if (!controller.signal.aborted) {
          url = URL.createObjectURL(blob);
          setSrc(url);
        }
      })
      .catch((e) => {
        if (!controller.signal.aborted) setError(String(e.message));
      });
    return () => {
      controller.abort();
      if (url) URL.revokeObjectURL(url);
    };
  }, [manifest, attempt]);
  return error ? (
    <p role="alert">Audio unavailable. {error}</p>
  ) : src ? (
    <audio
      controls
      preload="metadata"
      src={src}
      aria-label="Synthetic pulse audio"
    />
  ) : (
    <p role="status">Checking audio…</p>
  );
}
function SnapshotNote({ bundle, now }: { bundle: Bundle; now: number }) {
  return (
    <div className="snapshot-note">
      <strong>Cached snapshot</strong>
      <span>
        <time dateTime={bundle.snapshot.source_time}>
          {new Date(bundle.snapshot.source_time).toLocaleString()}
        </time>{" "}
        · {age(bundle.snapshot.source_time, now)}
        <br />
        <small>
          Expires {new Date(bundle.manifest.expires_at).toLocaleDateString()}.
          Source time and expiry travel with the record.
        </small>
      </span>
    </div>
  );
}
export function CachedPage() {
  const [bundle, setBundle] = useState<Bundle | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [record, setRecord] = useState<Projection | null>(null);
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const tick = () => {
      if (
        typeof document === "undefined" ||
        document.visibilityState !== "hidden"
      )
        setNow(Date.now());
    };
    const timer = setInterval(tick, 30_000);
    if (typeof document !== "undefined")
      document.addEventListener("visibilitychange", tick);
    return () => {
      clearInterval(timer);
      if (typeof document !== "undefined")
        document.removeEventListener("visibilitychange", tick);
    };
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    setBundle(null);
    setError("");
    setRecord(null);
    loadBundle(controller.signal)
      .then((value) => {
        if (!controller.signal.aborted) setBundle(value);
      })
      .catch((e) => {
        if (!controller.signal.aborted) setError(e.message);
      });
    return () => controller.abort();
  }, [attempt]);
  const expired = bundle && Date.parse(bundle.manifest.expires_at) <= now;
  if (error || expired)
    return (
      <section aria-label="Public demonstration">
        <section className="state-panel">
          <h1>Cached view unavailable.</h1>
          <p role="alert">
            {expired ? "This cached snapshot has expired." : error}
          </p>
          <p>No cached data is being presented as current observation.</p>
          <button onClick={() => setAttempt((x) => x + 1)}>
            Retry snapshot
          </button>
        </section>
      </section>
    );
  if (!bundle)
    return (
      <section aria-label="Public demonstration">
        <p className="loading" role="status">
          Checking the cached snapshot…
        </p>
      </section>
    );
  const retained = bundle.snapshot.records[0];
  return (
    <section className="history-page" aria-label="Public demonstration">
      <h2>Synthetic pulse · public demonstration</h2>
      <p>
        A cached deterministic stub pass. No model inference or human hearing is
        claimed.
      </p>
      <SnapshotNote bundle={bundle} now={now} />
      <ol className="history-chain">
        <li>Source</li>
        <li>Listening routes</li>
        <li>Memory</li>
        <li>Sound lineage</li>
      </ol>
      <section className="history-stage">
        <h3>Source</h3>
        <p>
          Synthetic pulse · 4 seconds · 16 kHz mono · sampled representation 0–8
          kHz.
        </p>
        <Audio manifest={bundle.manifest} />
      </section>
      <section className="history-stage">
        <h3>Listening routes</h3>
        <p>Oída deterministic stub · no model</p>
        <p className="break mono">{bundle.snapshot.run.ref}</p>
        <p>{bundle.snapshot.run.gateway_contract}</p>
      </section>
      <section className="history-stage">
        <h3>Memory</h3>
        <p>{retained.summary || "No summary approved."}</p>
        <p className="break mono">{retained.akousma_id}</p>
        <button onClick={() => setRecord(retained)}>Open record</button>
      </section>
      <section className="history-stage">
        <h3>Sound lineage</h3>
        <p>
          No generated sound or sound influence was included in this public
          snapshot.
        </p>
      </section>
      <div className="actions">
        <button
          onClick={() => download("listening-snapshot.json", bundle.snapshot)}
        >
          Download demonstration snapshot
        </button>
        <button
          onClick={() => download("snapshot-manifest.json", bundle.manifest)}
        >
          Download manifest
        </button>
      </div>
      {record && (
        <RecordDialog record={record} onClose={() => setRecord(null)} />
      )}
    </section>
  );
}
