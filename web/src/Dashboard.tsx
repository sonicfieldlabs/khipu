import { HarnessProvider } from "./HarnessControls";
import { PanelActivity, usePanelActive } from "./PanelActivity";
import { AcousticsPanel } from "./AcousticsPanel";
import { Suspense, lazy, useCallback, useEffect, useState } from "react";
import { ExportAuditum } from "./ExportAuditum";
import type { ListeningSource } from "./listeningSource";
import { useAudioLibrary } from "./AudioLibrary";
import RunWorkspace from "./RunWorkspace";
import { KhipuProvider, useKhipu } from "./KhipuContext";
import { modelRoutingUI } from "./features";
import { sectionFromPath } from "./stackSections";
import type { RetentionMode } from "./khipuSettings";
import { SectionHeading } from "./ui";

const SourcesPanel = lazy(() =>
  import("./SourcesPanel").then((m) => ({ default: m.SourcesPanel })),
);
const ListeningDocEditor = lazy(() =>
  import("./ListeningDocEditor").then((m) => ({
    default: m.ListeningDocEditor,
  })),
);
const ListeningProfilesPanel = lazy(() =>
  import("./ListeningProfilesPanel").then((m) => ({
    default: m.ListeningProfilesPanel,
  })),
);
const InscriptionsPanel = lazy(() =>
  import("./InscriptionsPanel").then((m) => ({ default: m.InscriptionsPanel })),
);
const ListeningPanel = lazy(() =>
  import("./ListeningPanel").then((m) => ({ default: m.ListeningPanel })),
);
const ReasoningPanel = lazy(() =>
  import("./ReasoningPanel").then((m) => ({ default: m.ReasoningPanel })),
);
const ResearchWorkspace = lazy(() =>
  import("./ResearchWorkspace").then((m) => ({ default: m.ResearchWorkspace })),
);
const RoutingPanel = lazy(() =>
  import("./RoutingPanel").then((m) => ({ default: m.RoutingPanel })),
);
const GenerationPanel = lazy(() =>
  import("./GenerationPanel").then((m) => ({ default: m.GenerationPanel })),
);
const MemoryPanel = lazy(() =>
  import("./MemoryPanel").then((m) => ({ default: m.MemoryPanel })),
);
const RelisteningPanel = lazy(() =>
  import("./RelisteningPanel").then((m) => ({ default: m.RelisteningPanel })),
);
const AnalysisPanel = lazy(() => import("./AnalysisPanel"));
const panels = [
  "Signals",
  "Inscriptions",
  "Listening",
  "Analysis",
  "LISTENING.md",
  "Acoustics",
  "Memory",
  ...(modelRoutingUI ? (["Routing"] as const) : []),
  "Reasoning",
  "Generation",
];
export default function Dashboard() {
  return (
    <KhipuProvider>
      <HarnessProvider>
        <DashboardContent />
      </HarnessProvider>
    </KhipuProvider>
  );
}
/** The section the URL shows (/stack/<slug>); the others stay mounted and hidden. */
function useStackSection() {
  const [section, setSection] = useState(() =>
    sectionFromPath(location.pathname),
  );
  useEffect(() => {
    const change = () => setSection(sectionFromPath(location.pathname));
    window.addEventListener("popstate", change);
    return () => window.removeEventListener("popstate", change);
  }, []);
  return section;
}
function DashboardContent() {
  const dashboardActive = usePanelActive();
  const section = useStackSection();
  const [visited, setVisited] = useState<Set<string>>(() => new Set([section]));
  useEffect(() => {
    setVisited((prev) =>
      prev.has(section) ? prev : new Set([...prev, section]),
    );
  }, [section]);
  const { options, setOptions, catalog } = useKhipu();
  const owners = catalog.owners;
  const [listeningSource, setListeningSource] =
    useState<ListeningSource | null>(null);
  const [memoryVersion, setMemoryVersion] = useState(0);
  const [expanded, setExpanded] = useState(false);
  const librarySurface = [
    "signals",
    "discovery",
    "analysis",
    "generation",
    "listening",
  ].includes(section);
  const library = useAudioLibrary(
    memoryVersion,
    librarySurface || options.source.kind === "library",
    librarySurface || (expanded && section === "listening-run")
      ? undefined
      : (options.source.ref ?? ""),
  );
  useEffect(() => {
    if (section !== "listening-run") setExpanded(false);
  }, [section]);

  const [latestRecord, setLatestRecord] = useState<string | null>(null);
  const memoryChanged = useCallback((recordId: string | null) => {
    setLatestRecord(recordId);
    setMemoryVersion((value) => value + 1);
  }, []);
  return (
    <RunWorkspace
      library={library}
      onMemoryChange={memoryChanged}
      stackPanels={panels}
      section={section}
      visited={visited}
      expandLibrary={() => setExpanded(true)}
    >
      {(swarm) =>
        panels.map((panel) => {
          const id = panel.toLowerCase();
          return (
            <section
              key={panel}
              id={id}
              className="dashboard-section"
              aria-labelledby={`${id}-heading`}
              tabIndex={-1}
              hidden={section !== id}
            >
              <PanelActivity.Provider value={dashboardActive && section === id}>
                {panel === "Signals" && (
                  <span id="sources" aria-hidden="true" />
                )}
                <SectionHeading
                  id={`${id}-heading`}
                  title={panel}
                  actions={
                    panel === "Listening" ? (
                      <ExportAuditum connected={owners.includes("akousmata")} />
                    ) : undefined
                  }
                />
                {(section === id || visited.has(id)) && (
                  <Suspense
                    fallback={<p className="muted">Loading {panel}…</p>}
                  >
                    {panel === "Signals" ? (
                      <SourcesPanel
                        swarm={swarm}
                        onSourceChange={setListeningSource}
                        library={library}
                      />
                    ) : panel === "Inscriptions" ? (
                      <InscriptionsPanel />
                    ) : panel === "Listening" ? (
                      <>
                        <ListeningPanel
                          source={listeningSource}
                          connected={owners.includes("oida")}
                          onMemoryChange={memoryChanged}
                        />
                        <RelisteningPanel />
                      </>
                    ) : panel === "LISTENING.md" ? (
                      <>
                        <ListeningProfilesPanel />
                        <details className="inscription-legacy">
                          <summary>
                            Historical acoustic orientation · 4,000-character
                            interface
                          </summary>
                          <ListeningDocEditor />
                        </details>
                      </>
                    ) : panel === "Analysis" ? (
                      <AnalysisPanel
                        library={library}
                        onMemoryChange={memoryChanged}
                      />
                    ) : panel === "Acoustics" ? (
                      <AcousticsPanel />
                    ) : panel === "Memory" ? (
                      <>
                        <label>
                          Retention policy
                          <select
                            value={
                              options.retention_mode ||
                              (options.memory === "record_audio"
                                ? "preserve"
                                : "do_not_preserve")
                            }
                            onChange={(e) => {
                              const mode = e.target.value as RetentionMode;
                              setOptions((o) => ({
                                ...o,
                                retention_mode: mode,
                                memory:
                                  mode === "do_not_preserve"
                                    ? "record"
                                    : "record_audio",
                              }));
                            }}
                          >
                            <option value="preserve">
                              Preserve audio (Auditum & Library)
                            </option>
                            <option value="temp_buffer">
                              Temporary buffer
                            </option>
                            <option value="do_not_preserve">
                              Do not preserve
                            </option>
                          </select>
                        </label>
                        <MemoryPanel
                          connected={owners.includes("akousmata")}
                          version={memoryVersion}
                          latestRecord={latestRecord}
                        />
                      </>
                    ) : panel === "Routing" ? (
                      <RoutingPanel connected={owners.includes("oida")} />
                    ) : panel === "Reasoning" ? (
                      <>
                        <ReasoningPanel connected={owners.includes("oida")} />
                        <ResearchWorkspace
                          connected={owners.includes("oida")}
                        />
                      </>
                    ) : panel === "Generation" ? (
                      <GenerationPanel
                        library={library}
                        connected={owners.includes("germ")}
                        memoryVersion={memoryVersion}
                        latestRecord={latestRecord}
                      />
                    ) : null}
                  </Suspense>
                )}
              </PanelActivity.Provider>
            </section>
          );
        })
      }
    </RunWorkspace>
  );
}
