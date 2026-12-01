/**
 * One audio element for the whole page, so only one sound plays at a time and
 * the reader always knows which. It plays only what the reader asks for, after
 * playback is enabled, and drops the Blob when the sound changes or stops.
 */
import { useSyncExternalStore } from "react";
import { gate, khipuAudio, type AudioBackend } from "./playback.ts";

export interface PlayerState {
  alias?: string;
  status: "idle" | "loading" | "playing" | "paused" | "error";
  error?: string;
  /** The sound whose playback failed or was stopped for a reason the reader must see. Kept apart
      from `alias`, which is cleared when media is released, so the reason outlives the release. */
  failed?: string;
  position: number;
  duration: number;
  volume: number;
}

export class Player {
  state: PlayerState = {
    status: "idle",
    position: 0,
    duration: 0,
    volume: 0.8,
  };
  private audio: HTMLAudioElement | null = null;
  private url = "";
  private controller: AbortController | null = null;
  private backend: AudioBackend | null = null;
  private leaseTimer: ReturnType<typeof setTimeout> | undefined;
  private checkTimer: ReturnType<typeof setTimeout> | undefined;
  private listeners = new Set<() => void>();

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  private set(patch: Partial<PlayerState>) {
    this.state = { ...this.state, ...patch };
    for (const listener of this.listeners) listener();
  }

  private element(): HTMLAudioElement {
    if (!this.audio) {
      const audio = new Audio();
      audio.preload = "auto";
      audio.volume = this.state.volume;
      audio.addEventListener("timeupdate", () =>
        this.set({ position: audio.currentTime }),
      );
      audio.addEventListener("loadedmetadata", () =>
        this.set({ duration: audio.duration || 0 }),
      );
      audio.addEventListener("ended", () =>
        this.set({ status: "paused", position: 0 }),
      );
      audio.addEventListener(
        "pause",
        () => this.state.status === "playing" && this.set({ status: "paused" }),
      );
      audio.addEventListener("play", () => this.set({ status: "playing" }));
      this.audio = audio;
    }
    return this.audio;
  }

  private async authorize(
    alias: string,
    backend: AudioBackend,
    controller: AbortController,
  ) {
    if (!backend.authorize) return;
    // The lease starts before the owner lookup, so a slow lookup cannot extend it.
    const started = Date.now();
    const watchdog = setTimeout(() => {
      if (this.controller === controller)
        this.fail(
          alias,
          "Khipu did not confirm permission to play this sound in time.",
        );
    }, 5000);
    try {
      const result = await backend.authorize(
        alias,
        AbortSignal.any([controller.signal, AbortSignal.timeout(5000)]),
      );
      controller.signal.throwIfAborted();
      const expiry = result.expires_at
        ? Date.parse(result.expires_at)
        : Infinity;
      const until = Math.min(started + 5000, expiry);
      if (expiry <= Date.now())
        throw new Error(
          "This research sample has expired; its owner deletes it at that time.",
        );
      if (!result.authorized || Number.isNaN(until) || until <= Date.now())
        throw new Error("Khipu no longer permits playing this sound.");
      clearTimeout(this.leaseTimer);
      this.leaseTimer = setTimeout(() => {
        if (this.controller !== controller) return;
        this.fail(
          alias,
          until === expiry
            ? "This research sample has expired; its owner deletes it at that time."
            : "Playback stopped: Khipu's permission could not be renewed.",
        );
      }, until - Date.now());
      clearTimeout(this.checkTimer);
      this.checkTimer = setTimeout(
        () => {
          void this.authorize(alias, backend, controller).catch(
            (error: unknown) => {
              if (this.controller === controller)
                this.fail(
                  alias,
                  error instanceof Error
                    ? error.message
                    : "Playback stopped: Khipu's permission could not be renewed.",
                );
            },
          );
        },
        Math.min(2000, until - Date.now()),
      );
    } finally {
      clearTimeout(watchdog);
    }
  }

  async toggle(alias: string, backend: AudioBackend = khipuAudio) {
    if (!gate.enabled) {
      this.stop();
      return;
    }
    const audio = this.element();
    if (
      this.state.alias === alias &&
      this.backend === backend &&
      this.url &&
      !audio.paused
    ) {
      audio.pause();
      return;
    }
    // Resuming fetches fresh bytes; a previously downloaded Blob is never authority.
    this.stop();
    const controller = new AbortController();
    this.controller = controller;
    this.backend = backend;
    this.set({
      alias,
      status: "loading",
      error: undefined,
      failed: undefined,
      position: 0,
      duration: 0,
    });
    try {
      const blob = await backend.audio(alias, controller.signal);
      if (controller.signal.aborted) return;
      await this.authorize(alias, backend, controller);
      if (controller.signal.aborted || !gate.enabled) return;
      this.url = URL.createObjectURL(blob);
      audio.src = this.url;
      await audio.play();
      if (controller.signal.aborted && this.controller === controller)
        audio.pause();
    } catch (error) {
      if (!controller.signal.aborted)
        this.fail(
          alias,
          error instanceof Error ? error.message : "Playback failed",
        );
    }
  }

  invalidateLive() {
    if (this.backend?.id === "khipu") this.stop();
  }

  seek(seconds: number) {
    if (this.audio && Number.isFinite(seconds))
      this.audio.currentTime = seconds;
  }

  setVolume(volume: number) {
    if (this.audio) this.audio.volume = volume;
    this.set({ volume });
  }

  /** Release everything, as stop() does, but keep which sound failed and why. */
  private fail(alias: string, message: string) {
    this.release();
    this.set({
      alias: undefined,
      status: "error",
      error: message,
      failed: alias,
      position: 0,
      duration: 0,
    });
  }

  /** Forget a shown failure without touching playback. */
  dismiss() {
    if (this.state.status === "error")
      this.set({ status: "idle", error: undefined, failed: undefined });
  }

  /** A deliberate stop: by the reader, a mode change, or a change of what Khipu shares. */
  stop() {
    this.release();
    this.set({
      alias: undefined,
      status: "idle",
      error: undefined,
      failed: undefined,
      position: 0,
      duration: 0,
    });
  }

  private release() {
    this.controller?.abort();
    clearTimeout(this.leaseTimer);
    clearTimeout(this.checkTimer);
    if (this.audio) {
      this.audio.pause();
      this.audio.removeAttribute("src");
    }
    if (this.url) URL.revokeObjectURL(this.url);
    this.url = "";
    this.backend = null;
  }
}

export const player = new Player();
gate.subscribe(() => {
  if (!gate.enabled) player.stop();
});

export function usePlayer(): PlayerState {
  return useSyncExternalStore(
    player.subscribe,
    () => player.state,
    () => player.state,
  );
}
