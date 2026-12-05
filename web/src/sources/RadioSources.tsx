import { useEffect, useRef, useState } from "react";
import type { Station } from "../catalog";
import { useKhipu } from "../KhipuContext";
import type { SourceChange } from "../listeningSource";
import { StatusChip } from "../ui";
import { usePrivateRead } from "../usePrivateRead";
import { callSource, sourceErrorMessage } from "./sourcesApi";

export function Radio({
  stations,
  reset,
  onSourceChange,
  refreshCatalog,
}: {
  stations: Station[];
  reset: number;
  onSourceChange: SourceChange;
  refreshCatalog: () => void;
}) {
  const { choices, choose, setOptions } = useKhipu();
  const found = stations.findIndex((s) => s.id === choices.radio?.ref);
  const index = found < 0 ? 0 : found;
  const setIndex = (value: React.SetStateAction<number>) => {
    const selected =
      stations[typeof value === "function" ? value(index) : value];
    if (selected)
      choose("radio", {
        ref: selected.id,
        label: selected.name,
        start_seconds: 0,
      });
  };
  const [enabled, setEnabled] = useState(false);
  const [rotate, setRotate] = useState(false);
  const [search, setSearch] = useState("");
  const [state, setState] = useState("Off");
  const [error, setError] = useState("");
  const [registering, setRegistering] = useState(false);
  const [finitePlaylist, setFinitePlaylist] = useState(false);
  const formatDeclaration = usePrivateRead<{
    format_capabilities?: { contract: string; routes: string[] };
  }>({
    key: "radio-format-capabilities",
    load: (signal) => callSource("/registered", undefined, signal),
  });
  const finiteAvailable =
    formatDeclaration.value?.format_capabilities?.contract ===
      "oida/stream-formats/v1" &&
    formatDeclaration.value.format_capabilities.routes.includes("finite_hls");
  const [consentRef, setConsentRef] = useState("");
  const [rightsRef, setRightsRef] = useState("");
  const [sourceRef, setSourceRef] = useState("");
  const audio = useRef<HTMLAudioElement>(null);
  const station = choices.radio?.ref?.startsWith("radio_")
    ? undefined
    : stations[index];
  useEffect(() => {
    if (station && !choices.radio?.ref)
      choose("radio", {
        ref: station.id,
        label: station.name,
        start_seconds: 0,
      });
  }, [station?.id, choices.radio?.ref, choose]);
  useEffect(() => {
    onSourceChange(
      enabled && station
        ? { kind: "radio", ref: station.id, label: station.name }
        : null,
    );
  }, [enabled, station?.id, station?.name, onSourceChange]);
  useEffect(() => {
    if (!enabled || station?.oida_source?.retention !== "temp_only") return;
    setOptions((current) => {
      if (
        (current.retention_mode === "temp_buffer" ||
          current.retention_mode === "do_not_preserve") &&
        !current.aperture?.views.length
      )
        return current;
      return {
        ...current,
        retention_mode: "temp_buffer",
        memory: "record_audio",
        aperture: current.aperture
          ? { ...current.aperture, views: [] }
          : current.aperture,
      };
    });
  }, [enabled, station?.id, station?.oida_source?.retention, setOptions]);
  const lastReset = useRef(reset);
  useEffect(() => {
    if (lastReset.current === reset) return;
    lastReset.current = reset;
    setEnabled(false);
    setRotate(false);
  }, [reset]);
  useEffect(() => {
    const player = audio.current;
    if (!player || !enabled || !station) {
      setState("Off");
      return;
    }
    setError("");
    setState("Connecting");
    player.src = station.playback_url;
    player.play().catch(() => {
      setState("Paused");
      setError("Press play to start this station.");
    });
    const timer = window.setTimeout(() => {
      if (player.readyState < 2) {
        setState("Unavailable");
        setError(
          "This station is not responding. Retry or choose another station.",
        );
        player.pause();
        player.removeAttribute("src");
        player.load();
      }
    }, 15000);
    return () => {
      clearTimeout(timer);
      player.pause();
      player.removeAttribute("src");
      player.load();
    };
  }, [enabled, station]);
  useEffect(() => {
    if (!enabled || !rotate || state !== "Playing" || stations.length < 2)
      return;
    const timer = window.setInterval(
      () => setIndex((i) => (i + 1) % stations.length),
      60000,
    );
    return () => clearInterval(timer);
  }, [enabled, rotate, state, stations.length]);
  async function register() {
    if (
      !station ||
      !consentRef.trim() ||
      !rightsRef.trim() ||
      !sourceRef.trim()
    ) {
      setError(
        "Provide consent, rights, and source references before registration.",
      );
      return;
    }
    setRegistering(true);
    setError("");
    try {
      await callSource("/registered", {
        url: station.url,
        consent: "granted",
        consent_ref: consentRef.trim(),
        rights_ref: rightsRef.trim(),
        source_ref: sourceRef.trim(),
        retention: "temp_only",
        max_seconds: 30,
        ...(finitePlaylist && finiteAvailable
          ? { playlist_policy: "finite" }
          : {}),
      });
      refreshCatalog();
    } catch (cause) {
      setError(sourceErrorMessage(cause));
    } finally {
      setRegistering(false);
    }
  }
  if (choices.radio?.ref?.startsWith("radio_"))
    return (
      <article className="source-card">
        <h3>{choices.radio.label}</h3>
        <p>
          Registered stream selected. Listening uses temporary capture; no
          browser preview or retained audio.
        </p>
        <button onClick={() => setIndex(0)}>Return to curated radio</button>
      </article>
    );
  return (
    <article className="source-card">
      <div className="source-card-heading">
        <StatusChip active={state === "Playing"}>{state}</StatusChip>
        <button
          disabled={!station}
          aria-pressed={enabled}
          onClick={() => setEnabled((v) => !v)}
        >
          {enabled ? "Turn radio off" : "Turn radio on"}
        </button>
      </div>
      <label htmlFor="radio-station">Station</label>
      <input
        type="search"
        value={search}
        placeholder="Search country or station"
        aria-label="Search radio stations"
        onChange={(event) => setSearch(event.target.value)}
      />
      <select
        id="radio-station"
        value={index}
        onChange={(e) => setIndex(Number(e.target.value))}
        disabled={!stations.length}
      >
        {[...new Set(stations.map((row) => row.region))].map((region) => (
          <optgroup key={region} label={region}>
            {stations.map((s, i) =>
              s.region === region &&
              [s.name, s.country, s.location]
                .join(" ")
                .toLowerCase()
                .includes(search.trim().toLowerCase()) ? (
                <option key={s.id} value={i}>
                  {s.name} — {s.location}
                </option>
              ) : null,
            )}
          </optgroup>
        ))}
      </select>
      <div className="source-actions">
        <button
          disabled={!stations.length}
          aria-label="Previous station"
          onClick={() =>
            setIndex((i) => (i + stations.length - 1) % stations.length)
          }
        >
          ←
        </button>
        <button
          disabled={!stations.length}
          aria-label="Next station"
          onClick={() => setIndex((i) => (i + 1) % stations.length)}
        >
          →
        </button>
        <label className="source-check">
          <input
            type="checkbox"
            checked={rotate}
            onChange={(e) => setRotate(e.target.checked)}
          />
          Rotate every minute while playing
        </label>
        {station && (
          <a href={station.website} target="_blank" rel="noreferrer">
            {station.location} ↗
          </a>
        )}
      </div>
      {station && (
        <>
          <small className="source-detail">
            {station.source_conditions && (
              <>
                {station.analysis === false ? "Refused: " : "Terms: "}
                {station.source_conditions}
                {" · "}
              </>
            )}
            Directory check: {station.check_status}
            {" · "}
            {station.oida_source
              ? `Oída source ${station.oida_source.consent ?? "unknown consent"} · ${station.oida_source.retention ?? "retention not declared"}`
              : "Preview only. Register an attested source with Oída to listen with models."}
          </small>
          {!station.oida_source && (
            <details>
              <summary>Register this source for temporary listening</summary>
              <p>
                Oída requires references that establish permission and source
                provenance. Registration retains no stream audio.
              </p>
              {finiteAvailable && (
                <label>
                  <input
                    type="checkbox"
                    checked={finitePlaylist}
                    onChange={(event) =>
                      setFinitePlaylist(event.target.checked)
                    }
                  />
                  Permit bounded finite HLS or a single-entry M3U playlist
                </label>
              )}
              {finiteAvailable && (
                <p>
                  Live, encrypted, master, and nested playlists remain
                  unavailable.
                </p>
              )}
              <label>
                Consent attestation reference
                <input
                  value={consentRef}
                  onChange={(event) => setConsentRef(event.target.value)}
                />
              </label>
              <label>
                Rights reference
                <input
                  value={rightsRef}
                  onChange={(event) => setRightsRef(event.target.value)}
                />
              </label>
              <label>
                Source reference
                <input
                  value={sourceRef}
                  onChange={(event) => setSourceRef(event.target.value)}
                />
              </label>
              <button disabled={registering} onClick={() => void register()}>
                {registering ? "Registering…" : "Register with Oída"}
              </button>
            </details>
          )}
        </>
      )}
      <audio
        ref={audio}
        controls
        preload="none"
        aria-label="Radio player"
        hidden={!enabled}
        onPlaying={() => {
          setState("Playing");
          setError("");
        }}
        onPause={() => setState(enabled ? "Paused" : "Off")}
        onWaiting={() => setState("Buffering")}
        onError={() => {
          if (enabled) {
            setState("Unavailable");
            setError(
              "This station could not play. Choose another station or retry.",
            );
          }
        }}
      />
      {error && (
        <p role="alert" className="source-error">
          {error}
        </p>
      )}
    </article>
  );
}
