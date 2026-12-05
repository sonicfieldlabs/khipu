import { useStackVisible } from "./useKhipuFeed";
import { usePrivateRead } from "./usePrivateRead";
import { useEffect, useState } from "react";
import { useKhipu } from "./KhipuContext";
import { request } from "./api";
import {
  apertureModes,
  apertureViews,
  newAperture,
  validateAperture,
} from "./aperture";
const labels = ["Centaur", "Human reference", "Beyond the human reference"];
export function ApertureControl() {
  const { options, setOptions } = useKhipu();
  return (
    <fieldset className="listening-options aperture-control">
      <legend>Acoustics · Shared</legend>
      <div
        className="aperture-modes"
        role="group"
        aria-label="Requested aperture"
      >
        {apertureModes.map((mode, i) => (
          <button
            type="button"
            key={mode}
            aria-pressed={options.aperture?.mode === mode}
            onClick={() =>
              setOptions((o) => ({
                ...o,
                aperture: validateAperture({
                  ...newAperture(mode),
                  ...o.aperture,
                  mode,
                }),
              }))
            }
          >
            {labels[i]}
          </button>
        ))}
      </div>
      {options.aperture ? (
        <button
          type="button"
          onClick={() =>
            setOptions((o) => {
              const { aperture: _request, ...rest } = o;
              return rest;
            })
          }
        >
          Clear aperture request
        </button>
      ) : (
        <small>No aperture request · existing route</small>
      )}
    </fieldset>
  );
}
type ApertureLimit = {
  kind: string;
  name: string;
  status: string;
  reason: string;
  // Present only when a receipt recorded them.
  sample_rate_hz?: number;
  nyquist_hz?: number;
  channels?: number;
  duration_s?: number;
  sample_count?: number;
  encoding?: string;
  model?: string;
  input_sha256?: string;
  weights_sha256?: string;
  revision?: string | null;
  revision_basis?: string;
  transducer?: string;
  calibration?: string;
  filters?: string;
};

/**
 * Render whatever a register actually recorded, and nothing it did not.
 *
 * Every numeric field is optional here on purpose: the resolver omits a value
 * the receipt does not carry, so an absent rate reads as absent rather than as
 * a default that looks like a measurement.
 */
function AchievedLimit({ limit }: { limit: ApertureLimit }) {
  const fields: [string, string | number | undefined][] = [
    ["Rate", limit.sample_rate_hz ? `${limit.sample_rate_hz} Hz` : undefined],
    ["Nyquist", limit.nyquist_hz ? `${limit.nyquist_hz} Hz` : undefined],
    ["Channels", limit.channels ?? undefined],
    ["Duration", limit.duration_s ? `${limit.duration_s} s` : undefined],
    ["Samples", limit.sample_count ?? undefined],
    ["Encoding", limit.encoding],
    ["Model", limit.model],
    ["Input digest", limit.input_sha256?.slice(0, 16)],
    ["Weights", limit.weights_sha256?.slice(0, 16)],
    [
      "Revision",
      limit.revision ?? (limit.revision_basis ? "unknown" : undefined),
    ],
    ["Calibration", limit.calibration],
    ["Transducer", limit.transducer],
  ].filter(
    (entry): entry is [string, string | number] =>
      entry[1] !== undefined && entry[1] !== null && entry[1] !== "",
  );

  if (!fields.length) {
    return (
      <span className="source-detail">
        Nothing recorded for this register in this operation
      </span>
    );
  }
  return (
    <span>
      {fields.map(([label, value], index) => (
        <span key={label}>
          {index > 0 && " · "}
          <strong>{label}:</strong> {String(value)}
        </span>
      ))}
    </span>
  );
}

type OperationEvidence = {
  contract: string;
  identifier: string;
  source: Record<string, unknown> | null;
  requested_settings: Record<string, unknown> | null;
  achieved_limits: ApertureLimit[];
  evidence_priority: { canonical: string[]; derived_views: string[] };
  spectral_views: Record<string, unknown>[];
  spectral_generation?: {
    model: string;
    synthesis: Record<string, unknown> | null;
    status: string;
    normalization: string;
    loss_bounds: string;
  } | null;
};

type Preview = {
  achieved_limits?: ApertureLimit[];
  evidence_priority?: { canonical: string[]; derived_views: string[] };
  snapshot: { captured_at: string };
  admission: { status: string; reason: string };
  time_scales?: { sample_period_s: number; admitted_window_s: number };
  limits: { kind: string; status: string; declared: unknown; reason: string }[];
};
type Catalog = {
  snapshot: {
    capabilities: {
      retained_views?: Record<string, { status: string; reason?: string }>;
    };
  };
};
export function AcousticsPanel() {
  const { options, setOptions } = useKhipu();
  const visible = useStackVisible();
  const catalogRead = usePrivateRead<Catalog>({
    key: "acoustics:catalog",
    load: (signal) =>
      request<Catalog>("/api/owner/acoustics/catalog", { signal }),
  });
  const catalog = catalogRead.value;
  const [preview, setPreview] = useState<Preview | null>(null);
  const [error, setError] = useState("");
  const [retentionHours, setRetentionHours] = useState(24);
  const [inspectId, setInspectId] = useState("");
  const [operationEvidence, setOperationEvidence] =
    useState<OperationEvidence | null>(null);
  const [opLoading, setOpLoading] = useState(false);
  const [opError, setOpError] = useState("");

  const loadOperation = async (id: string) => {
    if (!id.trim()) return;
    setOpLoading(true);
    setOpError("");
    try {
      const data = await request<OperationEvidence>(
        `/api/owner/acoustics/operation/${encodeURIComponent(id.trim())}`,
      );
      setOperationEvidence(data);
    } catch (e: unknown) {
      setOpError(
        e instanceof Error ? e.message : "Failed to load operation acoustics",
      );
      setOperationEvidence(null);
    } finally {
      setOpLoading(false);
    }
  };
  useEffect(() => {
    const abort = new AbortController();
    setPreview(null);
    setError("");
    if (!visible) return;
    const timer = setTimeout(() => {
      if (options.aperture)
        request<Preview>("/api/owner/acoustics/preview", {
          body: {
            aperture: validateAperture(options.aperture),
            source: options.source,
          },
          signal: abort.signal,
        })
          .then(setPreview)
          .catch((e) => {
            if (!abort.signal.aborted) setError(e.message);
          });
    }, 180);
    return () => {
      clearTimeout(timer);
      abort.abort();
    };
  }, [options.aperture, options.source, visible]);
  return (
    <article className="source-card">
      <ApertureControl />
      <p>
        Centaur gathers what these routes support, with each limit named.
        Capture, sampled representation, model input and human access are
        separate registers. Oliveros’s <em>quantum listening</em> is a figure
        for attention here, not a physical measurement.
      </p>
      {(error || catalogRead.error) && (
        <p role="status">
          Capability preview unavailable: {error || catalogRead.error?.message}
        </p>
      )}
      {preview && (
        <p role="status">
          {preview.admission.status}: {preview.admission.reason} · provisional
          snapshot{" "}
          <time dateTime={preview.snapshot.captured_at}>
            {new Date(preview.snapshot.captured_at).toLocaleTimeString()}
          </time>
        </p>
      )}
      {/* Operation Evidence Inspector */}
      <div className="operation-evidence-lookup">
        <h4 className="acoustics-box-title">
          Inspect Operation or Auditum Evidence
        </h4>
        <div className="acoustics-inline">
          <input
            type="text"
            placeholder="Enter Run ID or Record ID (e.g. ak:...)"
            value={inspectId}
            onChange={(e) => setInspectId(e.target.value)}
            className="acoustics-lookup-field"
          />
          <button
            type="button"
            disabled={opLoading || !inspectId.trim()}
            onClick={() => loadOperation(inspectId)}
          >
            {opLoading ? "Inspecting..." : "Inspect Operation Evidence"}
          </button>
          {operationEvidence && (
            <button
              type="button"
              onClick={() => {
                setOperationEvidence(null);
                setInspectId("");
              }}
            >
              Clear
            </button>
          )}
        </div>
        {opError && (
          <p role="alert" className="acoustics-error">
            {opError}
          </p>
        )}
        {operationEvidence && (
          <p className="acoustics-box-line">
            Inspecting achieved evidence for:{" "}
            <code>{operationEvidence.identifier}</code>
          </p>
        )}
      </div>

      {/* Spectral Evidence Priority Banner */}
      <div className="spectral-evidence-priority-card">
        <div className="acoustics-inline">
          <span className="status-chip">CANONICAL EVIDENCE</span>
          <span className="acoustics-strong">
            Numeric Arrays, Units, Scale Coordinates &amp; Hashes
          </span>
        </div>
        <p className="acoustics-box-line">
          Numeric arrays, coordinate scales (Hz, s), and SHA-256 hashes are{" "}
          <strong>canonical evidence</strong>. SVGs, waterfall canvases,
          spectrogram color maps, and browser charts are{" "}
          <strong>derived visual projections</strong>.
        </p>
      </div>

      {/* Spectral Generation Inspection */}
      {operationEvidence?.spectral_generation && (
        <div className="spectral-generation-box">
          <h4 className="acoustics-box-title">
            Spectral Generation &amp; Synthesis Parameters
          </h4>
          <p className="acoustics-box-line">
            Model: <code>{operationEvidence.spectral_generation.model}</code> ·
            Status:{" "}
            <strong>{operationEvidence.spectral_generation.status}</strong>
          </p>
          <p className="acoustics-box-line">
            Normalization:{" "}
            <code>{operationEvidence.spectral_generation.normalization}</code> ·
            Loss bounds:{" "}
            <code>{operationEvidence.spectral_generation.loss_bounds}</code>
          </p>
          <small>
            Inspection evaluates harmonic modes and loss bounds rather than
            treating generated audio as an uninspected whole.
          </small>
        </div>
      )}

      {/* Four Explicit Aperture Registers: Requested vs Achieved */}
      <h3>Four Aperture Limits: Requested Settings vs Achieved Evidence</h3>
      <div className="table-wrap">
        <table>
          <caption>
            Four-Fold Aperture Registers (Physical, Representation, Model,
            Perceptual)
          </caption>
          <thead>
            <tr>
              <th>Aperture Register</th>
              <th>Requested Setting</th>
              <th>Achieved Operation Evidence</th>
              <th>Status &amp; Rationale</th>
            </tr>
          </thead>
          <tbody>
            {(
              operationEvidence?.achieved_limits ??
              preview?.achieved_limits ??
              []
            ).map((reg: ApertureLimit) => (
              <tr key={reg.kind}>
                <th>{reg.name || reg.kind.replaceAll("_", " ")}</th>
                <td data-label="Requested">
                  {reg.kind === "physical_capture" &&
                    (options.source.kind === "microphone"
                      ? "Mac microphone"
                      : `${options.source.kind} source`)}
                  {reg.kind === "representation" &&
                    `${options.source.seconds ?? 10} s requested window`}
                  {reg.kind === "analysis_model" &&
                    (options.aperture
                      ? labels[apertureModes.indexOf(options.aperture.mode)]
                      : "Standard route")}
                  {reg.kind === "perceptual_access" &&
                    "Operator session monitor"}
                </td>
                <td data-label="Achieved Evidence">
                  <AchievedLimit limit={reg} />
                </td>
                <td data-label="Status & Rationale">
                  <span className={`status-badge status-${reg.status}`}>
                    {reg.status}
                  </span>{" "}
                  · {reg.reason}
                </td>
              </tr>
            ))}
            {!operationEvidence && !preview?.achieved_limits?.length && (
              <tr>
                <td colSpan={4}>
                  No operation is selected. Achieved evidence comes from an
                  operation&rsquo;s own receipts; a request has none.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      <h3>Time scales</h3>
      <div
        className="acoustic-ruler"
        aria-label="Logarithmic context ruler: equal distances represent powers of ten seconds"
      >
        {["1 µs", "1 ms", "1 s", "1,000 s", "12 days", "32 years"].map((t) => (
          <span key={t}>{t}</span>
        ))}
      </div>
      <div
        className="acoustic-window-mark"
        aria-label="Requested window on the context ruler"
      >
        <span
          style={{
            left: `${Math.max(0, Math.min(90, ((Math.log10(options.source.seconds || 10) + 6) / 15) * 100))}%`,
          }}
        >
          ↑ Window · {options.source.seconds ?? 10} s requested
        </span>
      </div>
      {preview?.time_scales && (
        <>
          <div
            className="acoustic-window-mark"
            aria-label="Declared sample period on the context ruler"
          >
            <span
              style={{
                left: `${Math.max(0, ((Math.log10(preview.time_scales.sample_period_s) + 6) / 15) * 100)}%`,
              }}
            >
              ↑ Sample ·{" "}
              {(preview.time_scales.sample_period_s * 1e6).toPrecision(4)} µs
              declared
            </span>
          </div>
          <div
            className="acoustic-window-mark"
            aria-label="Available excerpt on the context ruler"
          >
            <span
              style={{
                left: `${Math.max(0, ((Math.log10(preview.time_scales.admitted_window_s) + 6) / 15) * 100)}%`,
              }}
            >
              ↑ Excerpt · {preview.time_scales.admitted_window_s.toFixed(2)} s
              available
            </span>
          </div>
        </>
      )}
      <p>
        {preview?.time_scales
          ? `File sample period: ${(preview.time_scales.sample_period_s * 1e6).toPrecision(4)} µs; available window: ${preview.time_scales.admitted_window_s.toFixed(3)} s. Grain and survey transforms are planned until execution.`
          : "Sample period, grain and survey support: undetermined until execution."}{" "}
        Requested listening window: {options.source.seconds ?? 10} s; Mac input
        ring: at most 20 s. Loop span is bounded by its program budget; archive
        scales on this ruler are context only.
      </p>
      <p>
        Levels: dBFS. <small>SPL needs calibration Khipu does not have.</small>
      </p>
      <fieldset className="listening-options">
        <legend>Views to keep · requested</legend>
        <p>
          Selecting a view permits keeping the analyzed audio and its selected
          derivatives until the deadline below. Record-only memory and
          temporary-only signals cannot keep views.
        </p>
        <label>
          Audio and derivative retention (hours)
          <input
            type="number"
            min="1"
            max="168"
            value={retentionHours}
            onChange={(e) => {
              const hours = Math.min(
                168,
                Math.max(1, Number(e.target.value) || 1),
              );
              setRetentionHours(hours);
              setOptions((o) =>
                o.aperture?.views.length
                  ? {
                      ...o,
                      aperture: {
                        ...o.aperture,
                        retention: {
                          derivatives_permitted: true,
                          expires_at: Date.now() / 1000 + hours * 3600,
                          permission_ref: "station:explicit-views-selection",
                        },
                      },
                    }
                  : o,
              );
            }}
          />
        </label>
        {options.aperture?.retention && (
          <small>
            Requested expiry:{" "}
            {new Date(
              options.aperture.retention.expires_at * 1000,
            ).toLocaleString()}
          </small>
        )}
        {apertureViews.map((v) => {
          const capability = catalog?.snapshot.capabilities.retained_views?.[v];
          const available = capability?.status === "available";
          return (
            <label key={v}>
              <input
                type="checkbox"
                checked={options.aperture?.views.includes(v) ?? false}
                disabled={
                  !options.aperture || !available || options.memory === "record"
                }
                onChange={(e) =>
                  setOptions((o) => ({
                    ...o,
                    aperture: o.aperture
                      ? validateAperture({
                          ...o.aperture,
                          retention: e.target.checked
                            ? (o.aperture.retention ?? {
                                derivatives_permitted: true,
                                expires_at:
                                  Date.now() / 1000 + retentionHours * 3600,
                                permission_ref:
                                  "station:explicit-views-selection",
                              })
                            : o.aperture.views.length > 1
                              ? o.aperture.retention
                              : undefined,
                          views: e.target.checked
                            ? [...o.aperture.views, v]
                            : o.aperture.views.filter((x) => x !== v),
                        })
                      : undefined,
                  }))
                }
              />
              {v} ·{" "}
              {available
                ? "available"
                : `unavailable: ${capability?.reason ?? "owner has not declared retained-view support"}`}
            </label>
          );
        })}
      </fieldset>
      <p>
        CPU spectral generation has separate sample-rate and component controls
        in Generation. GERM checks their Nyquist limits. Playback requires a
        temporary session opt-in; digital listen-back does not grant hardware
        playback.
      </p>
    </article>
  );
}
