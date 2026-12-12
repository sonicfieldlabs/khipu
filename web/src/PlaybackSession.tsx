import { useState, useRef, useEffect } from "react";
import { Icon } from "./icons";

import { setPlaybackEnabled } from "./playbackGuard";
import { request } from "./api";
import {
  PlaybackSessionState,
  type PlaybackState,
} from "./playbackSessionState";

export function PlaybackSession({
  ownerControls = true,
}: {
  ownerControls?: boolean;
}) {
  const session = useRef<PlaybackSessionState | null>(null);
  const [{ enabled, busy, error }, setState] = useState<PlaybackState>({
    enabled: false,
    busy: false,
    error: "",
  });
  useEffect(() => {
    const current = new PlaybackSessionState(
      async (next, signal) => {
        if (ownerControls)
          await request("/api/owner/playback-session", {
            method: next ? "POST" : "DELETE",
            signal,
            timeout: 10000,
            fallback: "Playback session could not be changed.",
          });
        // Public consent unlocks this tab only, never owner routes or publication grants.
      },
      setState,
      (next) => {
        setPlaybackEnabled(next);
        document.querySelectorAll("audio,video").forEach((node) => {
          const media = node as HTMLMediaElement;
          media.pause();
          if (next && !media.src.startsWith("blob:")) media.load();
        });
      },
    );
    session.current = current;
    const reset = () => current.dispose();
    // Another control on the page (the Station's sound player) asks for the same session.
    const requested = (event: Event) => {
      const wanted = (event as CustomEvent<{ enabled?: unknown }>).detail
        ?.enabled;
      if (typeof wanted === "boolean" && wanted !== current.state.enabled)
        void current.change();
    };
    window.addEventListener("khipu-workspace-change", reset);
    window.addEventListener("khipu-playback-request", requested);
    return () => {
      window.removeEventListener("khipu-workspace-change", reset);
      window.removeEventListener("khipu-playback-request", requested);
      current.dispose();
      session.current = null;
    };
  }, [ownerControls]);
  // The pill shows the time left; the session itself locks after 15 minutes.
  const [open, setOpen] = useState(false);
  useEffect(() => {
    const explain = () => setOpen(true);
    const close = () => setOpen(false);
    window.addEventListener("khipu-playback-locked", explain);
    window.addEventListener("popstate", close);
    return () => {
      window.removeEventListener("khipu-playback-locked", explain);
      window.removeEventListener("popstate", close);
    };
  }, []);
  const [until, setUntil] = useState(0);
  const [now, setNow] = useState(() => Date.now());
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!enabled) return setUntil(0);
    const started = Date.now();
    setNow(started);
    setUntil(started + 900000);
    const timer = setInterval(() => {
      if (document.visibilityState !== "hidden") setNow(Date.now());
    }, 1000);
    const onVis = () => {
      if (document.visibilityState !== "hidden") setNow(Date.now());
    };
    document.addEventListener("visibilitychange", onVis);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", onVis);
    };
  }, [enabled]);
  useEffect(() => {
    if (!open) return;
    box.current
      ?.querySelector<HTMLButtonElement>(".popover button")
      ?.focus({ preventScroll: true });
    const away = (event: Event) => {
      if (event instanceof KeyboardEvent && event.key === "Escape")
        box.current
          ?.querySelector<HTMLButtonElement>(".pill")
          ?.focus({ preventScroll: true });
      if (
        event instanceof KeyboardEvent
          ? event.key === "Escape"
          : !box.current?.contains(event.target as Node)
      )
        setOpen(false);
    };
    document.addEventListener("keydown", away);
    document.addEventListener("pointerdown", away);
    return () => {
      document.removeEventListener("keydown", away);
      document.removeEventListener("pointerdown", away);
    };
  }, [open]);
  const left = Math.max(0, Math.round((until - now) / 1000));
  const clock = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`;
  return (
    <div className="playback-pill" ref={box}>
      <button
        type="button"
        className="pill"
        data-enabled={enabled}
        aria-expanded={open}
        aria-controls="playback-popover"
        onClick={() => setOpen((value) => !value)}
      >
        <Icon name={enabled ? "play" : "lock"} />
        {enabled && until ? `Playback · ${clock} left` : "Playback locked"}
      </button>
      {open && (
        <div
          id="playback-popover"
          className="popover"
          role="dialog"
          aria-label="Playback session"
        >
          <button
            disabled={busy}
            onClick={() => void session.current?.change()}
            aria-pressed={enabled}
            className={enabled ? undefined : "primary"}
          >
            {enabled ? "Lock playback" : "Enable playback for 15 minutes"}
          </button>
          <small>
            {!enabled && "Enable playback, then press Play on the sound. "}
            {!ownerControls &&
              "Public playback consent applies only to this tab and does not grant access to private media. "}
            Outputs may contain frequencies outside 20 Hz–20 kHz or have unknown
            spectral scope. Browser and device resampling can alter them.
            Playback does not verify physical ultrasonic emission. Reloading
            locks playback; digital listening stays available.
          </small>
        </div>
      )}
      {error && (
        <p role="alert" className="playback-error">
          {error}
        </p>
      )}
    </div>
  );
}
