/**
 * Playback is opt-in and expires, under the grant the host holds. Audio is fetched
 * whole, within a byte limit, into a Blob the page owns; nothing plays before the
 * reader asks. Peaks are Khipu's: derived min/max bins of the retained file, drawn
 * as they are.
 */
import {
  createContext,
  useContext,
  useEffect,
  useState,
  useSyncExternalStore,
} from "react";
import {
  bounded,
  deadline,
  khipuJson,
  KhipuError,
  routes,
  type Fetch,
} from "../sources/khipu.ts";

export const AUDIO_BYTES = 128 * 1024 * 1024;
export const ALIAS = /^snd_[0-9a-f]{20}$/;

/**
 * Whether sounds may play now. The gate keeps no clock of its own: it follows a grant its host
 * holds (in Khipu, the one playback session of the whole program). `enable()` and `disable()`
 * ask the host, which answers with `set()`; closing takes effect at once, before the host
 * confirms. With no host attached, nothing can be enabled.
 */
export class PlaybackGate {
  private open = false;
  private listeners = new Set<() => void>();
  private host: ((enabled: boolean) => void) | null = null;

  get enabled() {
    return this.open;
  }

  /** Whether a host holds the grant; without one there is no control to offer. */
  get hosted() {
    return this.host !== null;
  }

  /** Attach the host that holds the grant, with its state now. Returns the detach. */
  attach(request: (enabled: boolean) => void, enabled: boolean) {
    this.host = request;
    this.open = enabled;
    this.emit();
    return () => {
      if (this.host !== request) return;
      this.host = null;
      this.open = false;
      this.emit();
    };
  }

  /** The host's answer: its grant is open or closed. */
  set(enabled: boolean) {
    if (this.open === enabled) return;
    this.open = enabled;
    this.emit();
  }

  enable() {
    this.host?.(true);
  }

  disable() {
    this.set(false);
    this.host?.(false);
  }

  private emit() {
    for (const listener of this.listeners) listener();
  }

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };
}

export const gate = new PlaybackGate();

export function usePlayback(): boolean {
  return useSyncExternalStore(
    gate.subscribe,
    () => gate.enabled,
    () => false,
  );
}

export async function fetchAudio(
  alias: string,
  signal?: AbortSignal,
  fetchImpl: Fetch = routes.fetch,
): Promise<Blob> {
  if (!gate.enabled) throw new Error("Enable playback first");
  if (!ALIAS.test(alias)) throw new Error("Invalid sound");
  const requestSignal = deadline(signal);
  let response: Response;
  try {
    response = await fetchImpl(`${routes.station}audio/${alias}`, {
      cache: "no-store",
      credentials: "same-origin",
      redirect: "error",
      signal: requestSignal,
    });
  } catch {
    throw new Error("Khipu is not reachable.");
  }
  const bytes = await bounded(
    response,
    response.ok ? AUDIO_BYTES : 64 * 1024,
    requestSignal,
  );
  if (!response.ok) {
    let detail: string | undefined;
    try {
      detail = JSON.parse(new TextDecoder().decode(bytes))?.detail;
    } catch {
      /* bounded non-JSON error */
    }
    throw new KhipuError(
      detail ?? `Audio unavailable (${response.status})`,
      response.status,
    );
  }
  return new Blob([bytes as Uint8Array<ArrayBuffer>], {
    type: response.headers.get("content-type") || "application/octet-stream",
  });
}

import { validatePeaks, type Peaks } from "./peaks.ts";

export { validatePeaks };
export type { Peaks };

/**
 * Where a sound's bytes and peaks come from: Khipu, or a package on disk. The panels
 * ask the backend in their context and do not know which one it is.
 */
export interface AudioBackend {
  id: string;
  authorize?(
    alias: string,
    signal: AbortSignal,
  ): Promise<{ authorized: boolean; expires_at?: string | null }>;
  audio(alias: string, signal?: AbortSignal): Promise<Blob>;
  peaks(alias: string, signal: AbortSignal): Promise<Peaks>;
  /** When the backend holds a fixed set of sounds, whether this one is among them. */
  has?(alias: string): boolean;
}

export const khipuAudio: AudioBackend = {
  id: "khipu",
  authorize: (alias, signal) =>
    khipuJson(`audio/${alias}/authorization`, undefined, signal, 4096),
  audio: (alias, signal) => fetchAudio(alias, signal),
  peaks: async (alias, signal) =>
    validatePeaks(
      await khipuJson(`peaks/${alias}`, undefined, signal, 256 * 1024),
    ),
};

export const AudioBackendContext = createContext<AudioBackend>(khipuAudio);
export const useAudioBackend = () => useContext(AudioBackendContext);

/**
 * At most two peak requests at a time. Each can cost Khipu a slow owner lookup, and a
 * page of cards must never queue in front of the sound the reader asked to hear.
 */
const PEAK_SLOTS = 2;
let running = 0;
const waiting: (() => void)[] = [];
async function slot<T>(
  work: () => Promise<T>,
  signal: AbortSignal,
): Promise<T> {
  if (running >= PEAK_SLOTS)
    await new Promise<void>((resolve) => waiting.push(resolve));
  running += 1;
  try {
    signal.throwIfAborted();
    return await work();
  } finally {
    running -= 1;
    waiting.shift()?.();
  }
}

/** Peaks for a sound, only when the sharing settings admit its audio and the caller wants them now. */
export function usePeaks(
  alias: string | undefined,
  allowed: boolean,
  wanted = true,
): Peaks | null {
  const backend = useAudioBackend();
  const [value, setValue] = useState<Peaks | null>(null);
  useEffect(() => {
    setValue(null);
    if (!alias || !allowed || !wanted) return;
    const controller = new AbortController();
    let refresh: ReturnType<typeof setTimeout> | undefined;
    let expiry: ReturnType<typeof setTimeout> | undefined;
    const read = async () => {
      if (
        typeof document !== "undefined" &&
        document.visibilityState === "hidden"
      )
        return;
      const started = Date.now();
      try {
        const signal = AbortSignal.any([
          controller.signal,
          AbortSignal.timeout(5000),
        ]);
        const peaks = await slot(() => backend.peaks(alias, signal), signal);
        if (controller.signal.aborted) return;
        if (backend.id === "khipu" && Date.now() >= started + 5000) return;
        setValue(peaks);
        if (backend.id === "khipu") {
          clearTimeout(expiry);
          expiry = setTimeout(
            () => setValue(null),
            Math.max(0, started + 5000 - Date.now()),
          );
        }
      } catch (error) {
        if (!controller.signal.aborted)
          setValue({
            state: "unavailable",
            reason: error instanceof Error ? error.message : "unavailable",
          });
      } finally {
        if (
          backend.id === "khipu" &&
          !controller.signal.aborted &&
          (typeof document === "undefined" ||
            document.visibilityState !== "hidden")
        )
          refresh = setTimeout(() => void read(), 2000);
      }
    };
    const onVisibility = () => {
      if (document.visibilityState === "hidden") {
        clearTimeout(refresh);
        if (backend.id === "khipu") setValue(null);
      } else if (!controller.signal.aborted) {
        clearTimeout(refresh);
        void read();
      }
    };
    if (typeof document !== "undefined")
      document.addEventListener("visibilitychange", onVisibility);
    void read();
    return () => {
      controller.abort();
      clearTimeout(refresh);
      clearTimeout(expiry);
      if (typeof document !== "undefined")
        document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [alias, allowed, wanted, backend]);
  return allowed && wanted ? value : null;
}

/** True while an element is on screen; used so off-screen cards stop polling peaks. */
export function useSeen(ref: { current: Element | null }): boolean {
  const [seen, setSeen] = useState(false);
  useEffect(() => {
    const node = ref.current;
    if (!node) return;
    if (typeof IntersectionObserver === "undefined") {
      setSeen(true);
      return;
    }
    const observer = new IntersectionObserver((entries) => {
      setSeen(entries.some((e) => e.isIntersecting));
    });
    observer.observe(node);
    return () => observer.disconnect();
  }, [ref]);
  return seen;
}
