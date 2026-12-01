import { useEffect, useRef, useState } from "react";
import { PlanetaryLens } from "./PlanetaryLens";
import { scoped } from "./api";
import { usePrivateAction, usePrivateRead } from "./usePrivateRead";
import { download } from "./RecordDialog";
import { coordinates } from "./evidenceModel";
import { subscribeTheme, token } from "./theme";
import "./evidence.css";

const read = scoped("/api/owner/evidence", "Evidence unavailable");

export function ApertureMap({ data }: { data: any }) {
  const points = coordinates(data);
  if (!points.length) return null;
  const maximum = Math.max(...points.map((point) => point.frequency));
  const minimum = Math.max(
    1,
    Math.min(...points.map((point) => point.lower || 1)),
  );
  const minLog = Math.log10(minimum);
  const span = Math.max(1, Math.log10(maximum) - minLog);
  const x = (value: number) =>
    65 + ((Math.log10(Math.max(minimum, value)) - minLog) / span) * 636;
  const windows = points.map((point) => point.seconds);
  const minWindow = Math.min(...windows),
    maxWindow = Math.max(...windows);
  const y = (value: number) =>
    380 - ((value - minWindow) / Math.max(1e-9, maxWindow - minWindow)) * 280;
  const ticks = [
    ...new Set(points.flatMap((point) => [point.lower, point.frequency])),
  ]
    .filter((value) => value > 0)
    .sort((a, b) => a - b)
    .slice(0, 8);
  return (
    <figure>
      <div className="evidence-priority-badge derived">
        Derived visual projection · Canonical evidence: numeric array, frequency
        scale, and SHA-256 hash
      </div>
      <svg
        viewBox="0 0 760 440"
        role="img"
        aria-labelledby="aperture-title aperture-desc"
      >
        <title id="aperture-title">
          Retained frequency support and analysis windows
        </title>
        <desc id="aperture-desc">
          {points.length} retained analysis views. Horizontal positions use
          retained hertz; vertical positions use retained window seconds. No
          capture or model support is inferred.
        </desc>
        <rect
          x="65"
          y="60"
          width="636"
          height="340"
          className="evidence-unknown"
        />
        {ticks.map((value) => (
          <g key={value}>
            <path d={`M${x(value)} 60V400`} className="evidence-gridline" />
            <text x={x(value)} y="425" textAnchor="middle">
              {value} Hz
            </text>
          </g>
        ))}
        {points.map((point) => (
          <g key={point.id}>
            <title>
              {point.label}; {point.lower}-{point.frequency} Hz; {point.seconds}
              s
            </title>
            <line
              x1={x(point.lower || minimum)}
              x2={x(point.frequency)}
              y1={y(point.seconds)}
              y2={y(point.seconds)}
              className="evidence-support"
            />
            <circle
              cx={x(point.frequency)}
              cy={y(point.seconds)}
              r="5"
              className="evidence-point"
            />
          </g>
        ))}
      </svg>
      <figcaption>
        Retained analysis support in hertz × window seconds. These marks do not
        establish unknown apparatus, capture, or model limits.
      </figcaption>
    </figure>
  );
}

function Waterfall({
  value,
  onDownload,
  busy,
}: {
  value: any;
  onDownload: () => void;
  busy: boolean;
}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const [theme, setTheme] = useState(0);
  useEffect(() => subscribeTheme(() => setTheme((n) => n + 1)), []);
  useEffect(() => {
    const context = canvas.current?.getContext("2d"),
      rows: number[][] = value.values || [];
    if (!context || !rows.length || !rows.some((row) => row.length)) return;
    context.clearRect(0, 0, 760, 360);
    context.strokeStyle = token("owner-listening");
    const finite = rows.flat().filter(Number.isFinite),
      peak = Math.max(1e-12, ...finite);
    rows.forEach((row, time) => {
      context.beginPath();
      row.forEach((magnitude, frequency) => {
        const x =
          25 + (frequency / Math.max(1, row.length - 1)) * 570 + time * 2;
        const y = 325 - time * 3 - (Math.max(0, magnitude) / peak) * 120;
        if (frequency) context.lineTo(x, y);
        else context.moveTo(x, y);
      });
      context.stroke();
    });
  }, [value, theme]);
  const frequencies = value.frequencies_hz || [],
    times = value.times_s || [];
  if (!value.values?.length || !frequencies.length || !times.length)
    return null;
  return (
    <figure>
      <div className="evidence-priority-badge derived">
        Derived visual projection (Canvas waterfall) · Canonical evidence:
        numeric array ({value.values?.length} × {value.values?.[0]?.length || 0}
        ), {value.units}, SHA-256: <code>{value.sha256}</code>
      </div>
      <canvas
        ref={canvas}
        width="760"
        height="360"
        role="img"
        aria-label={`Spectral projection from ${frequencies[0]} to ${frequencies.at(-1)} hertz and ${times[0]} to ${times.at(-1)} seconds; ${value.units}.`}
      />
      <figcaption>
        {value.units} · channel {value.channel} · {value.reduction}. Frequency{" "}
        {frequencies[0]}–{frequencies.at(-1)} Hz; time {times[0]}–{times.at(-1)}{" "}
        s.
      </figcaption>
      <button disabled={busy} onClick={onDownload}>
        Download plotted values and coordinates
      </button>
    </figure>
  );
}

function SpectralView({
  recordId,
  view,
  expiresAt,
}: {
  recordId: string;
  view: any;
  expiresAt?: number | string;
}) {
  const [loaded, setLoaded] = useState(false);
  const [expired, setExpired] = useState(false);
  const deadline =
    typeof expiresAt === "number"
      ? expiresAt * 1000
      : expiresAt
        ? Date.parse(expiresAt)
        : Infinity;
  const available =
    view.state === "retained" &&
    !expired &&
    (!Number.isFinite(deadline) || Date.now() < deadline);
  const numeric = usePrivateRead<any>({
    key: `spectral-projection:${recordId}:${view.view_id}:${view.sha256 ?? ""}`,
    enabled: loaded && available,
    load: (signal) =>
      read(
        `/${encodeURIComponent(recordId)}/views/${encodeURIComponent(view.view_id)}`,
        { signal },
      ),
  });
  const action = usePrivateAction();
  const value = available ? numeric.value : null;
  const error =
    action.error ||
    numeric.error?.message ||
    (expired
      ? "Derivative retention expired; the numeric view was cleared."
      : "");
  useEffect(() => {
    if (!Number.isFinite(deadline)) {
      setExpired(false);
      return;
    }
    let timer: ReturnType<typeof setTimeout>;
    const check = () => {
      const remaining = deadline - Date.now();
      setExpired(remaining <= 0);
      if (remaining > 0) timer = setTimeout(check, Math.min(remaining, 60000));
    };
    check();
    return () => clearTimeout(timer);
  }, [deadline]);
  async function exportProjection() {
    await action.run(async (signal) => {
      const current = await numeric.refresh();
      signal.throwIfAborted();
      download("spectral-projection.json", current);
    });
  }
  return (
    <article>
      <h4>
        {view.kind} · {view.for}
      </h4>
      <p>
        {view.view_id} · {view.state}
      </p>
      <div className="canonical-array-card">
        <div className="micro-label">Canonical Array Evidence</div>
        <div className="canonical-array-line">
          Shape:{" "}
          <code>{view.shape ? view.shape.join(" × ") : "Unspecified"}</code> ·
          Type: <code>{view.dtype || "complex64"}</code> · SHA-256:{" "}
          <code className="mono break">{view.sha256 || "Pending"}</code>
        </div>
        {view.settings && (
          <div className="canonical-array-detail">
            STFT: FFT={view.settings.fft_length}, Hop={view.settings.hop},
            Scaling={view.settings.scaling}
          </div>
        )}
        {view.synthesis && (
          <div className="canonical-array-detail">
            Synthesis: Partials={view.synthesis.partials || "all"}, Loss bounds=
            {view.synthesis.loss_bounds || "standard"}
          </div>
        )}
      </div>
      {view.state === "retained" && (
        <button
          disabled={!available || numeric.loading || action.busy}
          onClick={() => {
            setLoaded(true);
            if (loaded) void numeric.refresh().catch(() => {});
          }}
        >
          Load numeric projection
        </button>
      )}
      {error && <p role="alert">{error}</p>}
      {value && (
        <Waterfall
          value={value}
          busy={action.busy || numeric.loading}
          onDownload={() => void exportProjection()}
        />
      )}
      <details>
        <summary>View settings, axes and losses</summary>
        <pre>{JSON.stringify(view, null, 2)}</pre>
      </details>
    </article>
  );
}

export function RecordEvidence({
  data,
  refresh,
}: {
  data: any;
  refresh: () => Promise<any>;
}) {
  const action = usePrivateAction();
  async function exportMetadata() {
    await action.run(async (signal) => {
      const current = await refresh();
      signal.throwIfAborted();
      download("retained-evidence.json", current);
    });
  }
  const views = data?.spectral?.views || [],
    retained = views.filter((view: any) => view.state === "retained");
  return (
    <section
      className="evidence-lenses"
      aria-labelledby="record-evidence-title"
    >
      <h3 id="record-evidence-title">Retained acoustic evidence</h3>
      <div className="evidence-chips" aria-label="Evidence states">
        <span>Metadata · {data.access?.metadata || "retained"}</span>
        <span>
          Spectral ·{" "}
          {data.spectral_access?.state ||
            (data.spectral ? "retained" : "unavailable")}
        </span>
        <span>
          Permission · {data.aperture?.decision?.outcome || "unknown"}
        </span>
        <span>
          Claim · {data.aperture?.decision?.claim_status || "undetermined"}
        </span>
      </div>
      {retained.length > 0 && <ApertureMap data={data} />}
      {!retained.length && (
        <p>
          {data.spectral_access?.reason ||
            "No retained spectral views are available."}
        </p>
      )}
      {retained.length > 0 && (
        <div className="evidence-views">
          {retained.map((view: any) => (
            <SpectralView
              key={view.view_id}
              recordId={data.record_id}
              view={view}
              expiresAt={data.expires_at}
            />
          ))}
        </div>
      )}
      {data.planetary?.snapshot && <PlanetaryLens data={data} />}
      <div className="record-aperture-registers">
        <h4>Four aperture limits</h4>
        <p className="source-detail">
          Each limit is declared separately, and a value appears only where this
          record carries it. A container rate is not a capture bandwidth, and a
          request is not achieved evidence.
        </p>
        <dl className="aperture-registers">
          <div>
            <dt>Physical capture</dt>
            <dd>
              {data.source?.kind === "microphone"
                ? "Uncalibrated host input; sound pressure level unknown"
                : "Not recorded for this record"}
            </dd>
          </div>
          <div>
            <dt>Sampled representation</dt>
            <dd>
              {data.spectral?.effective_rate_hz ? (
                <>
                  {data.spectral.effective_rate_hz} Hz · Nyquist bound{" "}
                  {data.spectral.effective_rate_hz / 2} Hz
                </>
              ) : (
                "Not recorded for this record"
              )}
            </dd>
          </div>
          <div>
            <dt>Analysis and model input</dt>
            <dd>
              {data.spectral?.settings?.fft_length ? (
                <>
                  FFT {String(data.spectral.settings.fft_length)} · hop{" "}
                  {String(data.spectral.settings.hop)}
                </>
              ) : (
                "Not recorded for this record"
              )}
            </dd>
          </div>
          <div>
            <dt>Perceptual access</dt>
            <dd>Unaudited; levels are relative to digital full scale</dd>
          </div>
        </dl>
      </div>
      <details>
        <summary>Raw aperture decision payload</summary>
        <pre>
          {JSON.stringify(data.aperture || { state: "undetermined" }, null, 2)}
        </pre>
      </details>
      {action.error && <p role="alert">{action.error}</p>}
      <button disabled={action.busy} onClick={() => void exportMetadata()}>
        Download evidence metadata
      </button>
    </section>
  );
}
