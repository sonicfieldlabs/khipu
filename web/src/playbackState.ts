/**
 * Khipu's playback session as other modules may read it, without playbackGuard's
 * media hooks: whether it is open now, and a request that PlaybackSession, which
 * holds the session, answers by opening or locking it.
 */
let enabled = false;

export function playbackEnabled() {
  return enabled;
}

/** Called by playbackGuard whenever the session opens or locks. */
export function notePlayback(value: boolean) {
  enabled = value;
}

export function requestPlayback(value: boolean) {
  window.dispatchEvent(
    new CustomEvent("khipu-playback-request", { detail: { enabled: value } }),
  );
}
