/**
 * What ties the Station's portable core (`./station/`, MIT) to Khipu: where its
 * requests go, a fetch that refuses an answer from another workspace generation,
 * and its playback gate bound to Khipu's one playback session.
 */
import { gate } from "./station/audio/playback.ts";
import { configureRoutes, type Fetch } from "./station/sources/khipu.ts";
import { playbackEnabled, requestPlayback } from "./playbackState";
import {
  assertResponseWorkspace,
  workspaceRequestSignal,
} from "./workspaceContext";

export const STATION_ROUTES = {
  station: "/api/station/v1/",
  packages: "/api/owner/station/packages",
  packageFiles: "/api/owner/station/packages/",
};

/** Same-origin reads that end with the workspace generation and check whom they came from. */
export const stationFetch: Fetch = async (input, init = {}) => {
  const generation = workspaceRequestSignal();
  const signal = init.signal
    ? AbortSignal.any([init.signal, generation])
    : generation;
  const response = await fetch(input, { ...init, signal });
  assertResponseWorkspace(response);
  return response;
};

/** Point the core at Khipu and bind its gate to the playback session. Returns the unbinding. */
export function bindStation(): () => void {
  configureRoutes({ ...STATION_ROUTES, fetch: stationFetch });
  const detach = gate.attach(requestPlayback, playbackEnabled());
  const follow = (event: Event) =>
    gate.set(
      (event as CustomEvent<{ enabled?: unknown }>).detail?.enabled === true,
    );
  window.addEventListener("khipu-playback-change", follow);
  return () => {
    window.removeEventListener("khipu-playback-change", follow);
    detach();
  };
}
