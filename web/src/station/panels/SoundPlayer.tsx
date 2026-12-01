import { useMemo } from "react";
import { player, usePlayer } from "../audio/player.ts";
import {
  gate,
  useAudioBackend,
  usePlayback,
  usePeaks,
} from "../audio/playback.ts";
import { Waveform } from "../audio/Waveform.tsx";
import { useContent, type ContentStore } from "../content/content.ts";
import type { SoundState, StationState } from "../store/reduce.ts";
import { duration } from "../ui/format.ts";

import {
  audioAllowed,
  retentionLabel,
  type AudioSharing,
} from "../audio/policy.ts";
export type { AudioSharing } from "../audio/policy.ts";

export function PlayButton({
  alias,
  label,
  allowed,
}: {
  alias: string;
  label: string;
  allowed: boolean;
}) {
  const state = usePlayer();
  const enabled = usePlayback();
  const backend = useAudioBackend();
  const current = state.alias === alias;
  const playing = current && state.status === "playing";
  const reason = !allowed
    ? "not shared by Khipu"
    : backend.has && !backend.has(alias)
      ? "not in this package"
      : !enabled
        ? "enable playback first"
        : "";
  return (
    <button
      type="button"
      className="play"
      disabled={Boolean(reason)}
      aria-label={
        reason
          ? `Play ${label} (unavailable: ${reason})`
          : `${playing ? "Pause" : "Play"} ${label}`
      }
      title={reason || undefined}
      onClick={() => void player.toggle(alias, backend)}
    >
      <span aria-hidden="true">
        {current && state.status === "loading" ? "…" : playing ? "❚❚" : "▶"}
      </span>
    </button>
  );
}

function Row({
  sound,
  number,
  sharing,
  content,
  state,
}: {
  sound: SoundState;
  number: number;
  sharing: AudioSharing | null;
  content: ContentStore | null;
  /** Set when inputs are listed, to name the memory an excerpt was kept with. */
  state?: StationState;
}) {
  const title = content?.get(sound.titleRef);
  const heard = sound.role === "input";
  const memory = heard
    ? sound.records.map((id) => state?.records.get(id)).find(Boolean)
    : undefined;
  const label =
    title?.state === "shared" && title.text
      ? title.text
      : heard
        ? memory
          ? `Input of memory #${memory.ordinal}`
          : `Input excerpt #${number}`
        : `Generated sound #${number}`;
  const allowed = heard
    ? audioAllowed(sound, sharing)
    : Boolean(sharing?.generated);
  return (
    <li data-role={state ? sound.role : undefined}>
      <PlayButton alias={sound.alias} label={label} allowed={allowed} />
      <span className="sound-name">
        {label}
        <small>
          {heard
            ? ["heard", memory && `memory #${memory.ordinal}`]
                .filter(Boolean)
                .join(" · ")
            : [state && "made", sound.provider, sound.model]
                .filter(Boolean)
                .join(" · ") || "provider not stated"}
        </small>
      </span>
      <span className="sound-length">{duration(sound.durationSeconds)}</span>
    </li>
  );
}

export function SoundPlayer({
  state,
  sharing,
  content,
  compact = false,
  heard = false,
}: {
  state: StationState;
  sharing: AudioSharing | null;
  content: ContentStore | null;
  /** A denser rendering for an embedding: no footnote; its stylesheet sets the rows. */
  compact?: boolean;
  /** Also list the input excerpts the listenings kept, beside the generated sounds (the reader). */
  heard?: boolean;
}) {
  const sounds = useMemo(
    () =>
      [...state.sounds.values()]
        .filter((s) => s.role === "output" || (heard && s.role === "input"))
        .sort((a, b) => (b.at ?? "").localeCompare(a.at ?? "")),
    [state, heard],
  );
  // Numbered within their role, oldest first, for the rows whose title is not shared.
  const numbers = useMemo(() => {
    const counts = { input: 0, output: 0, other: 0 };
    const out = new Map<string, number>();
    for (const sound of [...sounds].reverse())
      out.set(sound.alias, ++counts[sound.role]);
    return out;
  }, [sounds]);
  useContent(
    content,
    sounds
      .filter((s) => s.titleRef)
      .slice(0, 60)
      .map((s) => s.titleRef!),
  );
  const enabled = usePlayback();
  const now = usePlayer();
  // The shared audio player may still hold a sound from another trace while this one renders.
  // With inputs listed, only a listed sound gets controls (the reader's replay hero).
  const current = heard
    ? sounds.find((sound) => sound.alias === now.alias)
    : now.alias
      ? state.sounds.get(now.alias)
      : undefined;
  const peaks = usePeaks(current?.alias, audioAllowed(current, sharing));
  const backend = useAudioBackend();
  const failedSound = now.failed ? state.sounds.get(now.failed) : undefined;
  const failedTitle = content?.get(failedSound?.titleRef);
  const failedLabel =
    failedTitle?.state === "shared" && failedTitle.text
      ? failedTitle.text
      : failedSound?.role === "input"
        ? "An input excerpt"
        : "A generated sound";
  const canRetry = Boolean(
    now.failed &&
    enabled &&
    audioAllowed(failedSound, sharing) &&
    (!backend.has || backend.has(now.failed)),
  );
  return (
    <section
      className="panel player"
      aria-labelledby="player-title"
      data-density={compact ? "compact" : undefined}
    >
      <header>
        <h2 id="player-title">
          <span className="panel-number">{compact ? "5." : "4."}</span>{" "}
          {compact ? "Agent Audio" : "Sound player"}
        </h2>
        <p>
          {heard
            ? "What the listeners heard, and what the stack made"
            : "Sounds the stack generated"}
        </p>
      </header>
      <div className="playback-gate">
        {sharing && gate.hosted ? (
          <>
            <button
              type="button"
              aria-pressed={enabled}
              onClick={() => (enabled ? gate.disable() : gate.enable())}
            >
              {enabled ? "Lock playback" : "Enable playback for 15 minutes"}
            </button>
            <small>Khipu's playback session, the same on every page.</small>
          </>
        ) : sharing ? (
          <small>Playback is not available here.</small>
        ) : (
          <small>No audio in this view.</small>
        )}
        {sharing && !sharing.generated && (
          <small>
            Khipu does not share generated sounds (Station section → Audio).
          </small>
        )}
      </div>
      {sounds.length === 0 ? (
        <p className="empty">
          {heard
            ? "No sound has been heard or made at this point."
            : "No sound has been generated at this point."}
        </p>
      ) : (
        <ul className="sound-list">
          {sounds.slice(0, 40).map((sound, index) => (
            <Row
              key={sound.alias}
              sound={sound}
              number={heard ? numbers.get(sound.alias)! : sounds.length - index}
              sharing={sharing}
              content={content}
              state={heard ? state : undefined}
            />
          ))}
        </ul>
      )}
      {now.alias && current && (
        <div className="now-playing">
          <Waveform peaks={peaks} reason="no derived peaks for this sound" />
          <input
            type="range"
            min={0}
            max={now.duration || 0}
            step={0.1}
            value={now.position}
            onChange={(event) => player.seek(Number(event.target.value))}
            aria-label="Position"
          />
          <div className="now-playing-row">
            <span>
              {duration(now.position)} / {duration(now.duration)}
            </span>
            <label>
              <span aria-hidden="true">🔈</span>
              <span className="visually-hidden">Volume</span>
              <input
                type="range"
                min={0}
                max={1}
                step={0.05}
                value={now.volume}
                onChange={(event) =>
                  player.setVolume(Number(event.target.value))
                }
              />
            </label>
          </div>
          {current?.role === "input" && (
            <small>{retentionLabel(current)}</small>
          )}
        </div>
      )}
      {now.status === "error" && failedSound && (
        // Rendered apart from the now-playing block: a failure releases the sound's media, and the
        // reason must stay on screen after that.
        <div className="playback-failure" role="alert">
          <p>
            <strong>{failedLabel} could not play.</strong> {now.error}
          </p>
          <div className="playback-failure-actions">
            {canRetry && (
              <button
                type="button"
                onClick={() => void player.toggle(now.failed!, backend)}
              >
                Try again
              </button>
            )}
            <button type="button" onClick={() => player.dismiss()}>
              Dismiss
            </button>
          </div>
        </div>
      )}
      {!compact && (
        <p className="note">
          A generated sound listened to afterwards is a new subject, not
          corroboration of what it came from.
        </p>
      )}
    </section>
  );
}
