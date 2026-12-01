import { useEffect, useRef, useState } from "react";
import { playbackEnabled, requestPlayback } from "../playbackState";
import { readBounded } from "../bundle";
import {
  assertResponseWorkspace,
  workspaceRequestSignal,
} from "../workspaceContext";
import { requestSignal } from "../requestSignal";

const isHidden = () => document.visibilityState === "hidden";

/** Short-lived, explicitly loaded audio. Permission changes revoke buffered bytes too. */
export default function Audition({ path }: { path: string }) {
  const [enabled, setEnabled] = useState(playbackEnabled);
  const [url, setUrl] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const controller = useRef<AbortController | null>(null);
  const blob = useRef("");
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const audio = useRef<HTMLAudioElement>(null);
  function clear() {
    controller.current?.abort();
    controller.current = null;
    clearTimeout(timer.current);
    audio.current?.pause();
    if (blob.current) URL.revokeObjectURL(blob.current);
    blob.current = "";
    setUrl("");
    setBusy(false);
  }
  useEffect(() => {
    clear();
    setError("");
    const permission = () => {
      setEnabled(playbackEnabled());
      if (!playbackEnabled()) clear();
    };
    const hidden = () => {
      if (isHidden()) clear();
    };
    window.addEventListener("khipu-playback-change", permission);
    window.addEventListener("khipu-workspace-change", clear);
    document.addEventListener("visibilitychange", hidden);
    return () => {
      clear();
      window.removeEventListener("khipu-playback-change", permission);
      window.removeEventListener("khipu-workspace-change", clear);
      document.removeEventListener("visibilitychange", hidden);
    };
  }, [path]);
  async function load() {
    clear();
    if (!playbackEnabled() || isHidden()) return;
    const c = new AbortController();
    controller.current = c;
    const signal = AbortSignal.any([c.signal, workspaceRequestSignal()]);
    setBusy(true);
    setError("");
    try {
      const response = await fetch(`/api/owner/benchmark${path}`, {
        cache: "no-store",
        signal: requestSignal(signal, 25000),
      });
      assertResponseWorkspace(response);
      const bytes = await readBounded(response, 8 * 1024 * 1024, {
        allowError: true,
      });
      if (!response.ok) {
        let detail =
          "Audio source unavailable; reopen the task or refresh inputs.";
        try {
          detail = JSON.parse(new TextDecoder().decode(bytes)).detail || detail;
        } catch {
          /* Generic error for non-JSON responses. */
        }
        throw new Error(detail);
      }
      if (response.headers.get("Content-Type")?.split(";")[0] !== "audio/wav")
        throw new Error("Unexpected audio format");
      signal.throwIfAborted();
      if (!playbackEnabled() || isHidden()) return;
      blob.current = URL.createObjectURL(
        new Blob([new Uint8Array(bytes)], { type: "audio/wav" }),
      );
      setUrl(blob.current);
      timer.current = setTimeout(() => {
        clear();
        setError("Audition expired; load again to recheck the source.");
      }, 30000);
    } catch (e) {
      if (!signal.aborted) {
        clear();
        setError((e as Error).message);
      }
    } finally {
      if (controller.current === c) setBusy(false);
    }
  }
  return (
    <div className="benchmark-audition" aria-label="Input audition">
      <p>
        Input audio · explicit playback only. Loaded audio expires after 30
        seconds.
      </p>
      {!enabled ? (
        <button type="button" onClick={() => requestPlayback(true)}>
          Enable audition playback
        </button>
      ) : (
        <button type="button" disabled={busy} onClick={() => void load()}>
          {busy ? "Checking audio…" : "Load audition"}
        </button>
      )}
      {url && (
        <audio
          ref={audio}
          controls
          preload="none"
          src={url}
          aria-label="Anonymous input audio"
          onError={() => {
            clear();
            setError("Audio could not be played.");
          }}
        />
      )}
      {error && <p role="alert">{error}</p>}
    </div>
  );
}
