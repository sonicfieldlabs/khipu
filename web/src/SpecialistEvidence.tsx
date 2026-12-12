import { useRef, useState } from "react";

const seconds = (n: number) => n.toFixed(2) + " s";
type Region = {
  start_seconds: number;
  end_seconds?: number;
  text?: string;
  timing?: string;
  alignment_error?: string;
  taxa?: { label: string; logit: number }[];
  sig?: number;
  bak?: number;
  ovrl?: number;
  status?: string;
};
function regions(r: any): Region[] {
  return [
    ...(r.spans ?? []),
    ...(r.windows ?? []),
    ...(r.hypotheses ?? []),
    ...(r.beats_seconds ?? []).map((time: number) => ({
      start_seconds: time,
      text: r.downbeats_seconds?.includes(time)
        ? "Downbeat candidate"
        : "Beat candidate",
    })),
  ].filter((row) => Number.isFinite(row.start_seconds));
}

export function SpecialistEvidence({
  lanes,
  audioKey,
  original = false,
}: {
  lanes: any[];
  audioKey?: string;
  original?: boolean;
}) {
  const audio = useRef<HTMLAudioElement>(null);
  const [position, setPosition] = useState<number | null>(null);
  const [compare, setCompare] = useState(false);
  if (!Array.isArray(lanes))
    return (
      <p>
        The evidence exceeded the listening summary limit. Open the saved record
        in Memory to inspect the full result if it was retained.
      </p>
    );
  if (!lanes.length) return null;
  const playable = audioKey && /^[a-f0-9]{64}$/.test(audioKey);
  const digest = original ? lanes[0].time_origin?.source_sha256 : null;
  const offset = original
    ? Number(lanes[0].time_origin?.start_seconds ?? 0)
    : 0;
  return (
    <section aria-label="Specialist evidence">
      <h3>Specialist evidence</h3>
      {playable && (
        <audio
          key={audioKey}
          ref={audio}
          controls
          preload="none"
          aria-label="Evidence playback"
          src={
            "/api/owner/generation/audio/" +
            audioKey +
            (digest ? "?sha256=" + encodeURIComponent(digest) : "")
          }
          onLoadedMetadata={(e) => {
            if (offset) e.currentTarget.currentTime = offset;
          }}
          onTimeUpdate={(e) =>
            setPosition(e.currentTarget.currentTime - offset)
          }
        />
      )}
      {lanes.length > 1 && (
        <button
          type="button"
          aria-pressed={compare}
          onClick={() => setCompare(!compare)}
        >
          Compare listening models
        </button>
      )}
      <div
        style={
          compare
            ? {
                display: "grid",
                gap: "1rem",
                gridTemplateColumns:
                  "repeat(auto-fit,minmax(min(100%,18rem),1fr))",
              }
            : undefined
        }
      >
        {lanes.map((lane, index) => {
          const e = lane.evidence,
            r = e?.result ?? {},
            view = e?.view;
          const items = regions(r);
          const mock =
            r.mock || lane.simulated || lane.deployment_id?.startsWith("mock-");
          return (
            <article key={lane.task + index} style={{ minWidth: 0 }}>
              <h4>
                {lane.model || lane.task} · {r.status || lane.status}
              </h4>
              {mock && <strong>Simulated result · fixture only</strong>}
              {lane.reason && <p>{lane.reason}</p>}
              {e && (
                <>
                  <p className="break">
                    {lane.task} · {e.deployment_id ?? lane.deployment_id} ·{" "}
                    {e.model_revision ?? r.checkpoint_rev} ·{" "}
                    {e.evidence_kind?.replaceAll("_", " ")} ·{" "}
                    {e.confidence_kind?.replaceAll("_", " ")}
                  </p>
                  {view && (
                    <p>
                      {view.sample_rate_hz?.toLocaleString()} Hz analysis view ·{" "}
                      {view.channels} channel · source start{" "}
                      {seconds(Number(lane.time_origin?.start_seconds ?? 0))}
                    </p>
                  )}
                  {(lane.task === "transcribe" || r.task) && (
                    <p>
                      {r.task === "translate"
                        ? "Translation hypothesis"
                        : "Transcript hypothesis"}{" "}
                      · {r.source_language ?? "Language undetermined"}
                      {r.task === "translate" &&
                        " → " + (r.target_language ?? "en")}
                    </p>
                  )}
                  {r.text && !r.spans?.length && (
                    <p>
                      <strong>Model description</strong> {r.text}
                    </p>
                  )}
                  {r.spans?.length === 0 && (
                    <p>No speech transcript retained.</p>
                  )}
                  {r.labels?.length > 0 && (
                    <ul>
                      {r.labels.map((l: any, i: number) => (
                        <li key={i}>
                          {l.label} · {l.score?.toFixed(3)}
                        </li>
                      ))}
                    </ul>
                  )}
                  {r.beats_seconds && (
                    <p>
                      {r.beats_seconds.length} beat candidates ·{" "}
                      {r.downbeats_seconds?.length || 0} downbeat candidates
                    </p>
                  )}
                  {items.length > 0 && (
                    <div style={{ maxHeight: "18rem", overflow: "auto" }}>
                      <small>Time within the excerpt</small>
                      {items.map((x, i) => {
                        const end =
                          x.end_seconds ??
                          items[i + 1]?.start_seconds ??
                          x.start_seconds + 0.25;
                        const current =
                          position !== null &&
                          position >= x.start_seconds &&
                          position < end;
                        return (
                          <p key={i}>
                            <button
                              type="button"
                              aria-current={current ? "time" : undefined}
                              disabled={!playable}
                              onClick={() => {
                                if (audio.current) {
                                  audio.current.currentTime =
                                    offset + x.start_seconds;
                                  setPosition(x.start_seconds);
                                }
                              }}
                            >
                              {current ? "▶ " : ""}
                              {seconds(x.start_seconds)}
                              {x.end_seconds != null &&
                                " – " + seconds(x.end_seconds)}
                            </button>{" "}
                            {x.text} {x.status} {x.timing} {x.alignment_error}
                            {x.taxa?.map((t, j) => (
                              <span key={j}>
                                {" "}
                                · {t.label} (logit {t.logit.toFixed(2)})
                              </span>
                            ))}
                            {x.ovrl != null && (
                              <span>
                                Raw speech estimates · SIG {x.sig?.toFixed(2)} ·
                                BAK {x.bak?.toFixed(2)} · OVRL{" "}
                                {x.ovrl.toFixed(2)}
                              </span>
                            )}
                          </p>
                        );
                      })}
                    </div>
                  )}
                  {(e.limitations ?? r.limitations ?? []).map(
                    (line: string, i: number) => (
                      <p key={i}>{line}</p>
                    ),
                  )}
                </>
              )}
              <details>
                <summary>Inspect view, timings and model provenance</summary>
                <pre>{JSON.stringify(lane, null, 2)}</pre>
              </details>
            </article>
          );
        })}
      </div>
    </section>
  );
}
