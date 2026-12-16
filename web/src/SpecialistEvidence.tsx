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
const descriptive = new Set([
  "omni_3b",
  "omni_7b",
  "audio_flamingo",
  "music_flamingo",
]);

function checkedDescriptions(r: any, offset: number): Region[] | null {
  if (
    r.contract !== "oida/interval-hypotheses/v1" ||
    !Number.isFinite(r.duration_seconds) ||
    r.duration_seconds <= 0 ||
    !Number.isFinite(offset) ||
    offset < 0 ||
    offset !== r.source_offset_seconds ||
    !Number.isFinite(r.described_seconds) ||
    r.described_seconds < 0 ||
    r.described_seconds > r.duration_seconds ||
    !Array.isArray(r.hypotheses)
  )
    return null;
  let end = 0;
  const rows: Region[] = [];
  for (const x of r.hypotheses) {
    if (
      !x ||
      !Number.isFinite(x.start_seconds) ||
      !Number.isFinite(x.end_seconds) ||
      x.start_seconds < end ||
      x.start_seconds >= x.end_seconds ||
      x.end_seconds > r.duration_seconds ||
      x.source_start_seconds !== offset + x.start_seconds ||
      x.source_end_seconds !== offset + x.end_seconds ||
      typeof x.text !== "string"
    )
      return null;
    rows.push({
      start_seconds: x.start_seconds,
      end_seconds: x.end_seconds,
      text: x.text,
    });
    end = x.end_seconds;
  }
  const covered = rows.reduce(
    (total, x) => total + x.end_seconds! - x.start_seconds,
    0,
  );
  return Math.abs(covered - r.described_seconds) < 1e-6 ? rows : null;
}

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
  disagreements,
  audioKey,
  original = false,
}: {
  lanes: any[];
  disagreements?: unknown;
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
  const contrasts = Array.isArray(disagreements)
    ? disagreements
        .filter(
          (x) =>
            x &&
            typeof x === "object" &&
            (x.note || x.summary || Array.isArray(x.positions)),
        )
        .slice(0, 8)
    : [];
  if (!lanes.length && !contrasts.length) return null;
  const playable =
    lanes.length > 0 &&
    audioKey &&
    /^[a-f0-9]{64}$/.test(audioKey) &&
    lanes.every(
      (l) =>
        !l?.time_origin ||
        (Number.isFinite(l.time_origin.start_seconds ?? 0) &&
          (l.time_origin.start_seconds ?? 0) >= 0 &&
          (l.time_origin.start_seconds ?? 0) ===
            (lanes[0]?.time_origin?.start_seconds ?? 0) &&
          l.time_origin.source_sha256 === lanes[0]?.time_origin?.source_sha256),
    );
  const digest = original ? lanes[0]?.time_origin?.source_sha256 : null;
  const offset = original
    ? Number(lanes[0]?.time_origin?.start_seconds ?? 0)
    : 0;
  return (
    <section aria-label="Specialist evidence">
      <h3>Specialist evidence</h3>
      {contrasts.map((x, i) => (
        <details key={i}>
          <summary>
            Recorded disagreement ·{" "}
            {String(x.note || x.summary || x.id || i + 1).slice(0, 512)}
          </summary>
          {Array.isArray(x.positions) &&
            x.positions.slice(0, 8).map((position: any, j: number) => (
              <p key={j}>
                {typeof position === "string"
                  ? position.slice(0, 512)
                  : [
                      position?.attributed_to ?? position?.participant_id,
                      position?.claim ?? position?.text ?? position?.position,
                    ]
                      .filter((t) => typeof t === "string")
                      .join(" · ")
                      .slice(0, 512)}
              </p>
            ))}
        </details>
      ))}
      {lanes.length > 1 && (
        <small>
          Compare each model’s claims at the same source time. Differences alone
          do not establish a disagreement.
        </small>
      )}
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
          if (!lane || typeof lane !== "object")
            return <p key={index}>Evidence unavailable.</p>;
          const e = lane.evidence,
            r = e?.result ?? {},
            view = e?.view;
          const description = descriptive.has(lane.task);
          const items =
            description && e
              ? checkedDescriptions(r, lane.time_origin?.start_seconds ?? 0)
              : regions(r);
          if (!items)
            return (
              <article key={lane.task + index}>
                <h4>{lane.task}</h4>
                <p>
                  Interval validation unavailable. Description withheld. Check
                  the interval bounds and source offset.
                </p>
              </article>
            );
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
                  {description && (
                    <p>
                      Model hypotheses · {seconds(r.described_seconds)}{" "}
                      described within {seconds(r.duration_seconds)}.{" "}
                      {r.coverage_windows?.length ?? 0} input windows. Acoustic
                      accuracy unverified.
                    </p>
                  )}
                  {description && (
                    <p>
                      Source offset {seconds(r.source_offset_seconds)}.{" "}
                      {r.status === "undetermined" &&
                        "Undetermined. No validated description. "}
                      {r.repeated_descriptions > 0 &&
                        r.repeated_descriptions +
                          " repeated descriptions. Recurrence unverified. "}
                      {Array.isArray(r.exclusions) &&
                        r.exclusions.some(
                          (x: any) => x?.reason === "phrase_loop",
                        ) &&
                        "Repetitive output excluded. "}
                      {Array.isArray(r.exclusions) &&
                        r.exclusions.some(
                          (x: any) => x?.reason === "abstained",
                        ) &&
                        "Model abstained. "}
                      {Array.isArray(r.exclusions) &&
                        r.exclusions.some((x: any) =>
                          /interval|outside_excerpt|timing|overlap/.test(
                            x?.reason,
                          ),
                        ) &&
                        "Invalid timing excluded."}
                    </p>
                  )}
                  {description &&
                    Array.isArray(r.exclusions) &&
                    r.exclusions.length > 0 && (
                      <details>
                        <summary>{r.exclusions.length} exclusions</summary>
                        <ul>
                          {r.exclusions
                            .slice(0, 64)
                            .map((x: any, i: number) => (
                              <li key={i}>
                                {x?.index ? "Interval " + x.index : "Answer"} ·{" "}
                                {String(x?.reason ?? "unspecified").replaceAll(
                                  "_",
                                  " ",
                                )}
                              </li>
                            ))}
                        </ul>
                      </details>
                    )}
                  {!description && r.text && !r.spans?.length && (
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
                            {description && (
                              <small>
                                Source{" "}
                                {seconds(
                                  r.source_offset_seconds + x.start_seconds,
                                )}
                                –{seconds(r.source_offset_seconds + end)}{" "}
                              </small>
                            )}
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
                <pre>
                  {JSON.stringify(
                    description
                      ? {
                          deployment_id: lane.deployment_id,
                          model_revision: e?.model_revision,
                          view,
                          latency_seconds: lane.latency_seconds,
                          measurement: lane.measurement,
                        }
                      : lane,
                    null,
                    2,
                  )}
                </pre>
              </details>
            </article>
          );
        })}
      </div>
    </section>
  );
}
