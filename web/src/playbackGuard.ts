import { managePreviews } from "./mediaPreviews";
import { notePlayback } from "./playbackState";

// In-memory only. This state is never part of Khipu settings or imported state.
let enabled = false;
managePreviews(document, () => enabled);
const contexts = new Set<AudioContext>();
export function setPlaybackEnabled(value: boolean) {
  enabled = value;
  notePlayback(value);
  window.dispatchEvent(
    new CustomEvent("khipu-playback-change", { detail: { enabled } }),
  );
  if (!value) {
    document
      .querySelectorAll("audio,video")
      .forEach((node) => (node as HTMLMediaElement).pause());
    contexts.forEach((context) => {
      if (context.state !== "closed") void context.suspend();
    });
  }
}
document.addEventListener(
  "play",
  (event) => {
    if (!enabled && event.target instanceof HTMLMediaElement)
      event.target.pause();
  },
  true,
);
const originalPlay = HTMLMediaElement.prototype.play;
HTMLMediaElement.prototype.play = function () {
  return enabled
    ? originalPlay.call(this)
    : Promise.reject(new Error("Enable this playback session first"));
};
const NativeContext = window.AudioContext;
if (NativeContext) {
  window.AudioContext = new Proxy(NativeContext, {
    construct(target, args) {
      const context = new target(...args);
      contexts.add(context);
      if (!enabled) void context.suspend();
      const resume = context.resume.bind(context);
      context.resume = () =>
        enabled
          ? resume()
          : Promise.reject(new Error("Enable this playback session first"));
      const close = context.close.bind(context);
      context.close = () => {
        contexts.delete(context);
        return close();
      };
      return context;
    },
  });
}

/**
 * A context that captures and never plays. Recording from the microphone needs a running
 * context, and the playback session suspends every other one until it is enabled. Nothing a
 * capture context holds reaches the speakers: its graph ends in a stream sink
 * (`createMediaStreamDestination`), never at `destination`. It is closed with its take.
 */
export function captureContext(options?: AudioContextOptions): AudioContext {
  if (!NativeContext)
    throw new Error("This browser has no audio engine to record with");
  return new NativeContext(options);
}
