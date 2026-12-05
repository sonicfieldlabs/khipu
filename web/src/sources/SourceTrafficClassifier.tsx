import type { ListeningSource } from "../listeningSource";

export function SourceTrafficClassifier({
  source,
}: {
  source: ListeningSource | null;
}) {
  if (!source) return null;
  const trafficType =
    source.traffic_type || (source.kind === "cosmic" ? "context" : "audio");
  const sourceType =
    source.source_type ||
    (source.kind === "radio"
      ? "temporary_stream"
      : source.kind === "microphone"
        ? "live_input"
        : source.kind === "library"
          ? "library_asset"
          : source.kind === "cosmic"
            ? "nonacoustic_series"
            : "digital_fixture");
  const phase = source.lifecycle_phase || "stream_opened";

  return (
    <div className="source-traffic-classifier">
      <div className="source-traffic-head">
        <div className="source-traffic-tags">
          <span className="traffic-flag" data-present>
            {trafficType === "audio"
              ? "🔊 AUDIO TRAFFIC"
              : trafficType === "context"
                ? "📜 CONTEXT TRAFFIC"
                : "⚙️ CONTROL TRAFFIC"}
          </span>
          <span className="traffic-flag">
            Type: {sourceType.replace(/_/g, " ")}
          </span>
          {source.territory && (
            <span className="traffic-flag">Territory: {source.territory}</span>
          )}
        </div>
        {source.capture_bound_s && (
          <small className="source-traffic-bound">
            Max Capture Bound: {source.capture_bound_s}s
          </small>
        )}
      </div>

      <div className="lifecycle-steps">
        <span className="lifecycle-label">Lifecycle:</span>
        <span
          className="lifecycle-step"
          aria-current={phase === "candidate_discovered" ? "step" : undefined}
        >
          1. Discover Candidate
        </span>
        <span>→</span>
        <span
          className="lifecycle-step"
          aria-current={phase === "stream_opened" ? "step" : undefined}
        >
          2. Open Stream
        </span>
        <span>→</span>
        <span
          className="lifecycle-step"
          aria-current={phase === "window_captured" ? "step" : undefined}
        >
          3. Capture Window
        </span>
        <span>→</span>
        <span
          className="lifecycle-step"
          aria-current={phase === "bytes_retained" ? "step" : undefined}
        >
          4. Retain Bytes
        </span>
      </div>

      {source.reacquisition_notice && (
        <div className="source-reacquisition">
          ⚠️ {source.reacquisition_notice}
        </div>
      )}
    </div>
  );
}
