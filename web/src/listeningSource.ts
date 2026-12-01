export type SourceType =
  | "library_asset"
  | "live_input"
  | "temporary_stream"
  | "digital_fixture"
  | "nonacoustic_series";

export type TrafficType = "audio" | "context" | "control";

export type SourceLifecyclePhase =
  | "candidate_discovered"
  | "stream_opened"
  | "window_captured"
  | "bytes_retained";

export type ListeningSource = {
  kind: "file" | "radio" | "cosmic" | "microphone" | "library" | "simulated";
  ref: string;
  label: string;
  mode?: "live" | "fixture";
  getStartSeconds?: () => number;
  identity?: string;
  territory?: string;
  source_type?: SourceType;
  traffic_type?: TrafficType;
  availability?: "available" | "offline" | "untested";
  capture_bound_s?: number | null;
  effective_retention?: "preserve" | "temp_buffer" | "do_not_preserve";
  lifecycle_phase?: SourceLifecyclePhase;
  reacquisition_notice?: string;
};

export type SourceChange = (source: ListeningSource | null) => void;

export type ListeningControls = {
  model_id: string | null;
  route_preset: string;
  listening_mode: string | null;
};

export function resolveSourceMetadata(
  source: ListeningSource | null,
): ListeningSource | null {
  if (!source) return null;
  const base = { ...source };
  base.identity = base.identity || base.ref;

  switch (base.kind) {
    case "radio":
      return {
        ...base,
        territory: base.territory || "remote_broadcast",
        source_type: "temporary_stream",
        traffic_type: "audio",
        availability: base.availability || "available",
        capture_bound_s: 30,
        effective_retention: base.effective_retention || "temp_buffer",
        lifecycle_phase: base.lifecycle_phase || "stream_opened",
        reacquisition_notice:
          "A public URL is not a capture receipt. Reacquiring the same station later is not same-byte re-listening.",
      };
    case "microphone":
      return {
        ...base,
        territory: "local_host",
        source_type: "live_input",
        traffic_type: "audio",
        availability: "available",
        capture_bound_s: 20,
        effective_retention: "temp_buffer",
        lifecycle_phase: "stream_opened",
        reacquisition_notice:
          "Live hardware input via Mac audio ring buffer (20s max).",
      };
    case "cosmic":
      return {
        ...base,
        territory: "space_environment",
        source_type: "nonacoustic_series",
        traffic_type: "context",
        availability: "available",
        capture_bound_s: null,
        effective_retention: "do_not_preserve",
        lifecycle_phase: "window_captured",
        reacquisition_notice:
          "Nonacoustic observation series. A model reading this report does not receive source audio.",
      };
    case "library":
      return {
        ...base,
        territory: "digital_corpus",
        source_type: "library_asset",
        traffic_type: "audio",
        availability: "available",
        capture_bound_s: null,
        effective_retention: "preserve",
        lifecycle_phase: "bytes_retained",
        reacquisition_notice:
          "Persistent library asset with immutable sound identity.",
      };
    case "file":
    case "simulated":
    default:
      return {
        ...base,
        territory: base.territory || "local_filesystem",
        source_type: "digital_fixture",
        traffic_type: "audio",
        availability: "available",
        capture_bound_s: null,
        effective_retention: base.effective_retention || "temp_buffer",
        lifecycle_phase: "window_captured",
        reacquisition_notice: "Digital fixture / local audio file.",
      };
  }
}
