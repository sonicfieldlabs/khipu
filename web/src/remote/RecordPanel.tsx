import { useEffect, useRef, useState } from "react";
import { deliveryKey } from "../arrivals";
import {
  beginRecording,
  endRecording,
  interruptedRecordings,
  keepPart,
  keepTake,
} from "./pendingTakes";
import {
  assembleWav,
  compressedType,
  longestSeconds,
  placeNow,
  record,
  SAMPLE_RATE,
  standalone,
  type Take,
  type TakeFormat,
  type TakeLocation,
  takeSheet,
} from "./recorder";

const DEVICE_KEY = "khipu.remote.device";

const readDevice = () => {
  try {
    return localStorage.getItem(DEVICE_KEY) ?? "";
  } catch {
    return ""; // No label: the take is still kept.
  }
};

/** Takes this page is recording now: never taken for interrupted ones. */
const recording = new Set<string>();

/**
 * A take whose page went away while it was recorded: kept whole under its own key, unsent,
 * and its parts let go. Sending it is the operator's.
 */
async function keepOrphan(take: Take) {
  const key = take.key ?? deliveryKey();
  const kept = await keepTake({
    key,
    blob: take.blob,
    sheet: takeSheet(take, readDevice(), ""),
    sha256: null,
    seconds: take.seconds,
    created_at: take.started_at,
    state: "unsent",
  });
  if (kept) await endRecording(key);
  recording.delete(key);
}

/**
 * Takes whose page was closed while they were recorded (Safari ended it, the phone ran out of
 * memory): rebuilt from the parts kept every ten seconds, and kept unsent. What was recorded
 * after the last part is lost. Returns how many were recovered.
 */
export async function recoverTakes(): Promise<number> {
  let recovered = 0;
  for (const {
    recording: start,
    parts,
    seconds,
  } of await interruptedRecordings()) {
    if (recording.has(start.key)) continue;
    if (!parts.length) {
      await endRecording(start.key);
      continue;
    }
    const blob =
      start.format === "wav"
        ? assembleWav(
            parts,
            start.sample_rate ?? SAMPLE_RATE,
            start.channels ?? 1,
          )
        : new Blob(parts, { type: start.mime ?? "audio/mp4" });
    const take: Take = {
      key: start.key,
      blob,
      name: `${takeName(start)} (recovered)`,
      format: start.format,
      seconds,
      started_at: start.started_at,
      ...(start.sample_rate ? { sample_rate: start.sample_rate } : {}),
      ...(start.channels ? { channels: start.channels } : {}),
      requested: start.requested,
      granted: start.granted,
      cut: "The page was closed during the take; what was kept until then was recovered",
      ...(start.location ? { location: start.location as TakeLocation } : {}),
    };
    const kept = await keepTake({
      key: start.key,
      blob,
      sheet: takeSheet(take, start.device, ""),
      sha256: null,
      seconds,
      created_at: start.started_at,
      state: "unsent",
      recovered: true,
    });
    if (kept) {
      await endRecording(start.key);
      recovered++;
    }
  }
  return recovered;
}

const takeName = (start: {
  started_at: string;
  format: TakeFormat;
  mime?: string;
}) => {
  const at = new Date(start.started_at);
  const pad = (n: number) => String(n).padStart(2, "0");
  const suffix =
    start.format === "wav"
      ? "wav"
      : start.mime?.includes("webm")
        ? "webm"
        : "m4a";
  return `Take ${at.getFullYear()}-${pad(at.getMonth() + 1)}-${pad(at.getDate())} ${pad(at.getHours())}.${pad(at.getMinutes())}.${pad(at.getSeconds())}.${suffix}`;
};

const describeTreatment = (take: Take) => {
  const granted = take.granted;
  const said = (value: boolean | undefined, name: string) =>
    value === undefined
      ? `${name} not reported`
      : `${name} ${value ? "on" : "off"}`;
  return [
    said(granted.echo_cancellation, "echo cancellation"),
    said(granted.noise_suppression, "noise suppression"),
    said(granted.auto_gain_control, "automatic gain"),
    granted.sample_rate
      ? `${granted.sample_rate} Hz`
      : "sample rate not reported",
    granted.channel_count
      ? granted.channel_count === 1
        ? "mono"
        : `${granted.channel_count} channels`
      : "channels not reported",
  ].join(" · ");
};

export const clock = (seconds: number) => {
  const whole = Math.floor(seconds);
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}`;
};

/**
 * Record a take with the phone's microphone, asking for no echo cancellation, no noise
 * suppression and no automatic gain, and saying what the system granted. The take ends when it
 * is stopped, when the page is hidden or the screen locks (iOS stops a web page's microphone
 * then), or at the 96 MiB an arrival holds.
 */
export function RecordPanel({
  onTake,
  disabled,
  onRecording,
}: {
  onTake: (take: Take) => void;
  disabled?: boolean;
  /** Whether a take is being recorded, for a page that shows it elsewhere. */
  onRecording?: (on: boolean) => void;
}) {
  const [format, setFormat] = useState<TakeFormat>("wav");
  const [channels, setChannels] = useState<1 | 2>(1);
  const [state, setState] = useState<
    "idle" | "opening" | "recording" | "ending"
  >("idle");
  const [level, setLevel] = useState(0);
  const [seconds, setSeconds] = useState(0);
  const [error, setError] = useState("");
  const [cut, setCut] = useState("");
  const [muted, setMuted] = useState(false);
  useEffect(() => onRecording?.(state === "recording"), [state]);
  const [last, setLast] = useState<Take | null>(null);
  // Asked for each take and off again after it: a place is never attached by habit.
  const [attachPlace, setAttachPlace] = useState(false);
  const [placeNote, setPlaceNote] = useState("");
  const place = useRef<Promise<TakeLocation | undefined> | null>(null);
  const session = useRef<Awaited<ReturnType<typeof record>> | null>(null);
  const writingRef = useRef<Promise<unknown>>(Promise.resolve());
  const mounted = useRef(true);
  const onRecordingRef = useRef(onRecording);
  onRecordingRef.current = onRecording;
  const takeKey = useRef("");
  const home = standalone();
  const compressed = compressedType();
  useEffect(
    () => () => {
      mounted.current = false;
      onRecordingRef.current?.(false);
      // Leaving the page mid-take (the screen locks, the app changes): the take is ended and
      // kept on the phone, never dropped. Send offers it, and opening the page sends it.
      const current = session.current;
      session.current = null;
      const key = takeKey.current;
      const pendingWrite = writingRef.current;
      if (current)
        void current.stop().then(
          async (take) => {
            await pendingWrite.catch(() => {});
            await keepOrphan({ ...take, key });
          },
          () => recording.delete(key),
        );
    },
    [],
  );
  const finish = async () => {
    const current = session.current;
    if (!current) return;
    session.current = null;
    setState("ending");
    const key = takeKey.current;
    const pendingWrite = writingRef.current;
    try {
      const take = await current.stop();
      await pendingWrite.catch(() => {});
      take.key = key;
      const where = place.current ? await place.current : undefined;
      place.current = null;
      if (where) take.location = where;
      setAttachPlace(false);
      setLast(take);
      onTake(take);
    } catch (failure) {
      await pendingWrite.catch(() => {});
      void endRecording(key);
      setError(
        failure instanceof Error ? failure.message : "The take was lost",
      );
    } finally {
      recording.delete(key);
      setState("idle");
      setLevel(0);
      setMuted(false);
    }
  };
  const start = async () => {
    setError("");
    setCut("");
    setLast(null);
    setSeconds(0);
    setPlaceNote("");
    setMuted(false);
    setState("opening");
    const key = deliveryKey();
    takeKey.current = key;
    recording.add(key);
    // Parts are kept in order, one write after another.
    let writing: Promise<unknown> = Promise.resolve();
    writingRef.current = writing;
    // Asked once, while the take begins; the take never waits for it.
    place.current = attachPlace
      ? placeNow().then(
          (where) => where,
          (failure: Error) => {
            setPlaceNote(`${failure.message}: this take carries no place.`);
            return undefined;
          },
        )
      : null;
    try {
      const active = await record({
        format,
        channels,
        onLevel: (peak, at) => {
          setLevel(peak);
          setSeconds(at);
        },
        onCut: (reason) => {
          setCut(reason);
          void finish();
        },
        onMuted: setMuted,
        onStart: (began) => {
          writing = writing.then(() =>
            beginRecording({ key, device: readDevice(), ...began }),
          );
          writingRef.current = writing;
        },
        onPart: (part, index, at) => {
          writing = writing.then(() => keepPart(key, index, part, at));
          writingRef.current = writing;
        },
      });
      if (!mounted.current) {
        active.cancel();
        recording.delete(key);
        await writingRef.current.catch(() => {});
        void endRecording(key);
        return;
      }
      session.current = active;
      setState("recording");
    } catch (failure) {
      session.current = null;
      recording.delete(key);
      await writingRef.current.catch(() => {});
      void endRecording(key);
      if (!mounted.current) return;
      setState("idle");
      setError(
        failure instanceof Error && failure.name === "NotAllowedError"
          ? "The microphone was not allowed. Allow it for this page in the browser's settings."
          : failure instanceof Error
            ? failure.message
            : "The microphone did not open",
      );
    }
  };
  const busy = state !== "idle";
  const bound = clock(longestSeconds(SAMPLE_RATE, channels));
  return (
    <div className="remote-order" aria-label="Record">
      <fieldset className="remote-field" disabled={busy || disabled}>
        <legend>Format</legend>
        <label className="remote-choice">
          <input
            type="radio"
            name="take-format"
            checked={format === "wav"}
            onChange={() => setFormat("wav")}
          />
          WAV, uncompressed (up to {bound} {channels === 1 ? "mono" : "stereo"})
        </label>
        <label className="remote-choice">
          <input
            type="radio"
            name="take-format"
            checked={format === "aac"}
            disabled={!compressed}
            onChange={() => setFormat("aac")}
          />
          {compressed?.includes("webm")
            ? "Opus, compressed, for long takes"
            : "AAC, compressed, for long takes"}
        </label>
        <label className="remote-choice">
          <input
            type="checkbox"
            checked={channels === 2}
            onChange={(event) => setChannels(event.target.checked ? 2 : 1)}
          />
          Stereo, if the microphone has two channels
        </label>
        <label className="remote-choice">
          <input
            type="checkbox"
            checked={attachPlace}
            onChange={(event) => setAttachPlace(event.target.checked)}
          />
          Attach this place to this take
        </label>
      </fieldset>
      {attachPlace && (
        <p className="remote-meta">
          Asked once, when the take begins, and kept only in Khipu: no export,
          package or page carries it. It applies to this take alone.
        </p>
      )}
      {home && (
        <p className="remote-meta">
          Opened from the Home Screen. If the take stops when the screen locks,
          or the microphone does not open, record from Safari instead: the same
          address works there.
        </p>
      )}
      <div className="remote-recorder" data-state={state}>
        <span className="remote-clock" role="timer" aria-live="off">
          {clock(seconds)}
        </span>
        <meter
          className="remote-meter"
          min={0}
          max={1}
          low={0.5}
          high={0.89}
          optimum={0.3}
          value={Math.min(1, level)}
          aria-label="Input level"
        />
      </div>
      <div className="remote-actions">
        {state === "recording" ? (
          <button
            type="button"
            className="remote-button"
            data-kind="primary"
            onClick={() => void finish()}
          >
            Stop recording
          </button>
        ) : (
          <button
            type="button"
            className="remote-button"
            data-kind="primary"
            disabled={busy || disabled}
            onClick={() => void start()}
          >
            {state === "opening"
              ? "Opening the microphone…"
              : state === "ending"
                ? "Ending the take…"
                : "Record"}
          </button>
        )}
      </div>
      {state === "recording" && (
        <p className="remote-meta" role="status">
          Recording. Keep this page open and the screen on: hiding the page or
          locking the phone ends the take. What is recorded is kept on the phone
          every ten seconds as it goes.
        </p>
      )}
      {state === "recording" && muted && (
        <p className="remote-notice" data-tone="bad" role="alert">
          The phone took the microphone away (a call, Siri or another app). The
          take goes on, silent, until it comes back.
        </p>
      )}
      {cut && (
        <p className="remote-notice" role="status">
          {cut}.
        </p>
      )}
      {error && (
        <p className="remote-notice" data-tone="bad" role="alert">
          {error}
        </p>
      )}
      {placeNote && (
        <p className="remote-notice" role="status">
          {placeNote}
        </p>
      )}
      {last && (
        <p className="remote-meta">
          {clock(last.seconds)} recorded. Granted: {describeTreatment(last)}.
          {last.location ? " With the place attached." : ""}
        </p>
      )}
    </div>
  );
}
