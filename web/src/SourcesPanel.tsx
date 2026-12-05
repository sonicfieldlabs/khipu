import { useEffect, useRef, useState, type ReactNode } from "react";
import { ArrivalsPanel } from "./ArrivalsPanel";
import { AudioJukebox, type AudioLibraryState } from "./AudioLibrary";
import { useKhipu } from "./KhipuContext";
import {
  resolveSourceMetadata,
  type ListeningSource,
  type SourceChange,
} from "./listeningSource";
import { PoolsPanel } from "./PoolsPanel";
import { SignalExpansion } from "./SignalExpansion";
import { SimulatedSignals } from "./SimulatedSignals";
import { SourceDial, sourceModes } from "./SourceDial";
import { Cosmic, LocalObservationSources } from "./sources/CosmicSources";
import { Microphone } from "./sources/MicrophoneSource";
import { Radio } from "./sources/RadioSources";
import { sourceErrorMessage } from "./sources/sourcesApi";
import { SourceTrafficClassifier } from "./sources/SourceTrafficClassifier";
import { Help, Segmented, StatusChip } from "./ui";

export { Microphone } from "./sources/MicrophoneSource";

type SourcesView = "radio" | "pools" | "inputs";
const SOURCES_VIEWS = [
  ["radio", "Radio"],
  ["pools", "Pools"],
  ["inputs", "Inputs"],
] as const;

export function SourcesPanel({
  onSourceChange,
  library,
  swarm,
}: {
  onSourceChange: SourceChange;
  library: AudioLibraryState;
  swarm: ReactNode;
}) {
  const {
    choices: sourceChoices,
    choose,
    sourceMode: mode,
    setSourceMode: setMode,
    files,
    setFiles,
    uploadFile,
    removeFile,
    stopUploads,
    options: settings,
    catalog,
  } = useKhipu();
  const libraryKeys = sourceChoices.library?.ref
    ? [sourceChoices.library.ref]
    : [];
  const setLibraryKeys = (keys: string[]) =>
    choose("library", {
      ref: keys[0] || "",
      label: library.items.find((s) => s.key === keys[0])?.title || "Library",
      start_seconds: 0,
    });
  const [error, setError] = useState("");
  const fileFocus =
    files.find((f) => f.path === sourceChoices.file?.ref)?.id || "";
  const setFileFocus = (id: string) => {
    const f = files.find((f) => f.id === id);
    if (f?.path)
      choose("file", { ref: f.path, label: f.name, start_seconds: 0 });
  };
  const [activeSource, setActiveSource] = useState<ListeningSource | null>(
    null,
  );
  const [radioSource, setRadioSource] = useState<ListeningSource | null>(null);
  const [cosmicSource, setCosmicSource] = useState<ListeningSource | null>(
    null,
  );
  const [micSource, setMicSource] = useState<ListeningSource | null>(null);
  const selectedFile = files.find(
    (f) => f.id === fileFocus && f.enabled && f.path,
  );
  useEffect(() => {
    const fileSource: ListeningSource | null = selectedFile?.path
      ? {
          kind: "file",
          ref: selectedFile.path,
          label: selectedFile.name,
          getStartSeconds: () => {
            const player = root.current?.querySelector<HTMLAudioElement>(
              `[data-file="${selectedFile.id}"]`,
            );
            return player && player.readyState > 0 && !player.ended
              ? player.currentTime
              : settings.source.start_seconds;
          },
        }
      : null;
    const presetFile: ListeningSource | null =
      settings.source.kind === "file" &&
      settings.source.ref &&
      !files.some((f) => f.path === settings.source.ref)
        ? {
            kind: "file",
            ref: settings.source.ref,
            label: settings.source.label,
            getStartSeconds: () => settings.source.start_seconds,
          }
        : null;
    const sound = library.items.find((item) => item.key === libraryKeys[0]);
    const librarySource: ListeningSource | null = sound
      ? {
          kind: "library",
          ref: sound.key,
          label: sound.title.slice(0, 256),
          getStartSeconds: () => {
            const player = root.current?.querySelector<HTMLAudioElement>(
              `[data-sound="${sound.key}"]`,
            );
            return player && player.readyState > 0 && !player.ended
              ? player.currentTime
              : settings.source.start_seconds;
          },
        }
      : null;
    const rawSource = [
      fileSource || presetFile,
      settings.source.kind === "radio" &&
      settings.source.ref.startsWith("radio_")
        ? {
            kind: "radio" as const,
            ref: settings.source.ref,
            label: settings.source.label,
          }
        : radioSource,
      cosmicSource,
      micSource,
      librarySource,
      null,
      settings.source.kind === "simulated" && settings.source.ref
        ? {
            kind: "simulated" as const,
            ref: settings.source.ref,
            label: settings.source.label,
            getStartSeconds: () => settings.source.start_seconds,
          }
        : null,
    ][mode];
    const resolved = resolveSourceMetadata(rawSource);
    setActiveSource(resolved);
    onSourceChange(resolved);
  }, [
    mode,
    selectedFile?.id,
    selectedFile?.path,
    selectedFile?.name,
    radioSource,
    cosmicSource,
    micSource,
    library.items,
    sourceChoices.library?.ref,
    sourceChoices.radio?.ref,
    sourceChoices.file?.ref,
    sourceChoices.file?.start_seconds,
    sourceChoices.library?.start_seconds,
    settings.source.kind,
    settings.source.ref,
    settings.source.label,
    settings.source.start_seconds,
    onSourceChange,
  ]);
  const [reset, setReset] = useState(0);
  const [poolsView, setPoolsView] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const selector =
      mode === 4
        ? `[data-sound="${libraryKeys[0]}"]`
        : mode === 0
          ? `[data-file="${fileFocus}"]`
          : null;
    const player = selector
      ? root.current?.querySelector<HTMLAudioElement>(selector)
      : null;
    if (
      player?.readyState &&
      player.paused &&
      Math.abs(player.currentTime - settings.source.start_seconds) > 0.1
    )
      player.currentTime = Math.min(
        settings.source.start_seconds,
        Number.isFinite(player.duration)
          ? player.duration
          : settings.source.start_seconds,
      );
  }, [
    mode,
    sourceChoices.library?.ref,
    fileFocus,
    settings.source.start_seconds,
  ]);
  async function upload(list: FileList | File[]) {
    for (const file of Array.from(list)) {
      try {
        const result = await uploadFile(file);
        choose("file", {
          ref: result.path,
          label: file.name,
          start_seconds: 0,
        });
        library.refresh();
      } catch (e) {
        setError(sourceErrorMessage(e));
      }
    }
  }
  function stopAll() {
    setLibraryKeys([]);
    root.current?.querySelectorAll("audio").forEach((player) => player.pause());
    stopUploads();
    setReset((v) => v + 1);
  }
  const enabledFiles = files.filter((f) => f.enabled).length;
  // Sources' three views (DESIGN.md §6): Radio and Inputs open the source console at their
  // kind, which still offers every kind; Pools holds the pools and the pool remote.
  const view: SourcesView = poolsView
    ? "pools"
    : mode === 3
      ? "inputs"
      : "radio";
  const chooseView = (next: SourcesView) => {
    setPoolsView(next === "pools");
    if (next === "radio") setMode(1);
    if (next === "inputs") setMode(3);
  };
  return (
    <div className="sources-workspace" ref={root}>
      <Segmented
        label="Sources"
        value={view}
        options={SOURCES_VIEWS}
        onChange={chooseView}
      />
      {(error || catalog.error) && (
        <p role="alert" className="source-error">
          {error || catalog.error}{" "}
          <button
            onClick={() => {
              setError("");
              catalog.refresh();
            }}
          >
            Retry connection
          </button>
        </p>
      )}
      {!catalog.loaded && !catalog.error && (
        <p role="status">Connecting to source services…</p>
      )}
      {poolsView && (
        <>
          <PoolsPanel />
          <ArrivalsPanel />
        </>
      )}
      <div hidden={poolsView}>
        <SignalExpansion />
        <LocalObservationSources />
        <SourceTrafficClassifier source={activeSource} />
        <div className="source-console">
          <SourceDial value={mode} onChange={setMode} />
          <div className="source-module">
            <div
              id="source-module-0"
              role="region"
              aria-label={sourceModes[0]}
              hidden={mode !== 0}
            >
              <article className="source-card">
                <div className="source-card-heading">
                  <StatusChip active={enabledFiles > 0}>
                    {enabledFiles} enabled
                  </StatusChip>
                  <button onClick={stopAll}>Stop source inputs</button>
                </div>
                {settings.source.ref &&
                  settings.source.kind === "file" &&
                  !files.some((f) => f.path === settings.source.ref) && (
                    <small className="source-detail">
                      Selected file from preset:{" "}
                      <strong>{settings.source.label}</strong>
                    </small>
                  )}
                <label
                  className="source-drop"
                  onDragOver={(e) => e.preventDefault()}
                  onDrop={(e) => {
                    e.preventDefault();
                    if (catalog.uploads) void upload(e.dataTransfer.files);
                  }}
                >
                  <span>Choose audio files or drop them here</span>
                  <small>
                    WAV, MP3, FLAC, OGG, M4A · up to 12 files · 64 MiB each ·
                    uploaded to the Mac
                  </small>
                  <input
                    type="file"
                    multiple
                    accept="audio/*,.wav,.flac,.mp3,.ogg,.m4a,.aiff"
                    disabled={!catalog.uploads}
                    onChange={(e) => {
                      if (e.target.files) void upload(e.target.files);
                      e.target.value = "";
                    }}
                  />
                </label>
                {catalog.loaded && !catalog.uploads && (
                  <p>Connect Oída to upload files to the Mac.</p>
                )}
                <div className="source-files">
                  {files.map((file) => (
                    <div className="source-file" key={file.id}>
                      <div className="source-file-heading">
                        <label className="source-check">
                          <input
                            type="checkbox"
                            checked={file.enabled}
                            disabled={!file.path}
                            onChange={(e) => {
                              const enabled = e.target.checked;
                              if (!enabled)
                                root.current
                                  ?.querySelector<HTMLAudioElement>(
                                    `[data-file="${file.id}"]`,
                                  )
                                  ?.pause();
                              setFiles((rows) =>
                                rows.map((row) =>
                                  row.id === file.id
                                    ? { ...row, enabled }
                                    : row,
                                ),
                              );
                            }}
                          />
                          <span>{file.name}</span>
                        </label>
                        <small className="source-detail">
                          {file.state}
                          {file.path &&
                            (file.enabled ? " · enabled" : " · off")}
                        </small>
                        <button
                          aria-label={`Remove ${file.name}`}
                          onClick={() => removeFile(file.id)}
                        >
                          Remove
                        </button>
                      </div>
                      <audio
                        data-file={file.id}
                        onSeeked={(e) => {
                          if (file.path === sourceChoices.file?.ref)
                            choose("file", {
                              start_seconds: e.currentTarget.currentTime,
                            });
                        }}
                        src={file.url}
                        controls
                        preload="metadata"
                        aria-label={`Preview ${file.name}`}
                        onPlay={(e) => {
                          if (!file.enabled) e.currentTarget.pause();
                        }}
                        onError={() =>
                          setFiles((rows) =>
                            rows.map((row) =>
                              row.id === file.id
                                ? {
                                    ...row,
                                    error:
                                      "This browser cannot preview this audio format. The Mac upload may still be usable.",
                                  }
                                : row,
                            ),
                          )
                        }
                      />
                      <div className="source-actions">
                        <label className="source-check">
                          <input
                            type="checkbox"
                            onChange={(e) => {
                              const player =
                                root.current?.querySelector<HTMLAudioElement>(
                                  `[data-file="${file.id}"]`,
                                );
                              if (player) player.loop = e.target.checked;
                            }}
                          />
                          Loop preview
                        </label>
                        {file.path && (
                          <label className="source-check">
                            <input
                              type="radio"
                              name="listening-file"
                              checked={selectedFile?.id === file.id}
                              disabled={!file.enabled}
                              onChange={() => setFileFocus(file.id)}
                            />
                            Use for Listening
                          </label>
                        )}
                        {file.path && (
                          <details>
                            <summary>Local source location</summary>
                            <code>{file.path}</code>
                          </details>
                        )}
                      </div>
                      {file.error && (
                        <p className="source-error" role="alert">
                          {file.error}
                        </p>
                      )}
                    </div>
                  ))}
                </div>
              </article>
            </div>
            <div
              id="source-module-1"
              role="region"
              aria-label={sourceModes[1]}
              hidden={mode !== 1}
            >
              <Radio
                stations={catalog.radios}
                reset={reset}
                onSourceChange={setRadioSource}
                refreshCatalog={catalog.refresh}
              />
            </div>
            <div
              id="source-module-2"
              role="region"
              aria-label={sourceModes[2]}
              hidden={mode !== 2}
            >
              <Cosmic
                library={library}
                signals={catalog.signals}
                catalogError={catalog.cosmoError}
                reset={reset}
                onSourceChange={setCosmicSource}
              />
            </div>
            <div
              id="source-module-3"
              role="region"
              aria-label={sourceModes[3]}
              hidden={mode !== 3}
            >
              <Microphone reset={reset} onSourceChange={setMicSource} />
            </div>
            <div
              id="source-module-4"
              role="region"
              aria-label={sourceModes[4]}
              hidden={mode !== 4}
            >
              <article className="source-card">
                <small className="source-detail">
                  Choose a stored sound to feed Listening; listening uses the
                  window from the player’s position.
                </small>
                <AudioJukebox
                  library={library}
                  selected={libraryKeys}
                  onSelect={setLibraryKeys}
                  single
                  onPosition={(key, seconds) => {
                    if (key === sourceChoices.library?.ref)
                      choose("library", { start_seconds: seconds });
                  }}
                />
              </article>
            </div>
            <div
              id="source-module-5"
              role="region"
              aria-label={sourceModes[5]}
              hidden={mode !== 5}
            >
              {swarm}
            </div>
            <div
              id="source-module-6"
              role="region"
              aria-label={sourceModes[6]}
              hidden={mode !== 6}
            >
              <SimulatedSignals />
            </div>
          </div>
        </div>
        <div className="control-actions">
          {mode !== 0 && <button onClick={stopAll}>Stop source inputs</button>}
          {catalog.cosmoError && (
            <button onClick={() => catalog.refresh()}>
              Retry signal catalog
            </button>
          )}
        </div>
      </div>
      <Help summary="About Sources">
        <p>
          Sources prepares and monitors inputs; it never listens by itself. Open
          several signals, preview audio and inspect incoming data; they stay
          open as you move through the station. Uploads use Oída’s decoder and
          remain on the Mac; removing an entry does not delete the file. Radio
          relays only the five configured stations. Mac inputs enumerate the
          audio devices of the Mac running Oída; monitoring is muted until
          requested. Swarm runs up to three bounded loops; Discovery has its own
          controls in Run.
        </p>
      </Help>
    </div>
  );
}
