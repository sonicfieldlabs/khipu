import { useContent, type ContentStore } from "../content/content.ts";
import type { LaneState, StationState } from "../store/reduce.ts";

const STAGES = [
  "source",
  "queue",
  "listening",
  "memory",
  "retrieval",
  "reasoning",
  "generation",
  "generation_review",
];

/** The lane that most recently did something and has not ended. */
export function nowListening(state: StationState): LaneState | undefined {
  return [...state.lanes.values()]
    .filter((lane) => lane.run && lane.stageState !== "ended")
    .sort((a, b) => (b.lastAt ?? "").localeCompare(a.lastAt ?? ""))[0];
}

export function SignalsPanel({
  state,
  muted,
  onToggle,
  content = null,
  audioShared = false,
  compact = false,
}: {
  state: StationState;
  muted: Set<string>;
  onToggle: (key: string) => void;
  content?: ContentStore | null;
  audioShared?: boolean;
  /** A denser rendering for an embedding: source controls only, without run status or footnotes. */
  compact?: boolean;
}) {
  const sources = [...state.sources.values()].sort((a, b) =>
    a.traffic === b.traffic
      ? a.label.localeCompare(b.label)
      : a.traffic === "audio"
        ? -1
        : 1,
  );
  const now = nowListening(state);
  const source = now?.sourceKey ? state.sources.get(now.sourceKey) : undefined;
  useContent(content, now?.sourceRef ? [now.sourceRef] : []);
  const label = content?.get(now?.sourceRef);
  return (
    <section
      className="panel signals"
      aria-labelledby="signals-title"
      data-density={compact ? "compact" : undefined}
    >
      <header>
        <h2 id="signals-title">
          <span className="panel-number">1.</span> Signals
        </h2>
        <p>Sources this session admitted</p>
      </header>
      {sources.length === 0 ? (
        <p className="empty">No source has been admitted at this point.</p>
      ) : (
        <ul className="source-list">
          {sources.map((item) => (
            <li key={item.key}>
              <span className="source-name">
                {item.label}
                <small>
                  {item.origin === "control"
                    ? "control signal"
                    : item.origin === "discovery"
                      ? "discovery provider"
                      : "source kind"}{" "}
                  · {item.uses}×
                </small>
              </span>
              <button
                type="button"
                role="switch"
                className="toggle"
                aria-checked={!muted.has(item.key)}
                aria-label={`Show events from ${item.label} in this view`}
                onClick={() => onToggle(item.key)}
              />
            </li>
          ))}
        </ul>
      )}
      {!compact && (
        <p className="note">
          Switches filter the log in this view only. What Khipu listens to is
          decided in Khipu.
        </p>
      )}
      {!compact && (
        <div className="now">
          <h3>Now listening</h3>
          {now ? (
            <>
              <p className="now-source">
                {label?.state === "shared" && label.text
                  ? label.text
                  : (source?.label ?? "unknown source")}
              </p>
              {label?.state === "shared" && source && (
                <p className="now-kind">{source.label}</p>
              )}
              <p className="now-detail">
                {[
                  now.routePreset,
                  now.listeningMode,
                  now.windowSeconds !== undefined && `${now.windowSeconds} s`,
                  now.retention,
                ]
                  .filter(Boolean)
                  .join(" · ")}
              </p>
              <ol
                className="stage-meter"
                aria-label="Stages of the current run"
              >
                {STAGES.map((stage) => (
                  <li
                    key={stage}
                    aria-current={now.stage === stage ? "step" : undefined}
                  >
                    {stage.replace("_", " ")}
                  </li>
                ))}
              </ol>
              {!compact && (
                <p className="note">
                  {source?.label === "radio"
                    ? "Radio is captured temporarily and its audio deleted after listening: there is nothing to draw or play."
                    : audioShared
                      ? "The input becomes playable in the memory browser once it has been listened to and retained."
                      : "Khipu does not share input audio, so no waveform is drawn."}
                </p>
              )}
            </>
          ) : (
            <p className="empty">Nothing is being listened to at this point.</p>
          )}
        </div>
      )}
    </section>
  );
}
