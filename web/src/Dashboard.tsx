import { PanelActivity, usePanelActive } from "./PanelActivity";
import { AcousticsPanel } from "./AcousticsPanel";
import { useCallback, useEffect, useState } from "react";
import { ExportAuditum } from "./ExportAuditum";
import { SourcesPanel } from "./SourcesPanel";
import { ListeningDocEditor } from "./ListeningDocEditor";
import { ListeningProfilesPanel } from "./ListeningProfilesPanel";
import { InscriptionsPanel } from "./InscriptionsPanel";
import { ListeningPanel } from "./ListeningPanel";
import type { ListeningSource } from "./listeningSource";
import { ReasoningPanel } from "./ReasoningPanel";
import { ResearchWorkspace } from "./ResearchWorkspace";
import { RoutingPanel } from "./RoutingPanel";
import { GenerationPanel } from "./GenerationPanel";
import { useAudioLibrary } from "./AudioLibrary";
import { MemoryPanel } from "./MemoryPanel";
import { RelisteningPanel } from "./RelisteningPanel";
import RunWorkspace from "./RunWorkspace";
import { KhipuProvider, useKhipu } from "./KhipuContext";
import { modelRoutingUI } from "./features";
import { sectionFromPath } from "./stackSections";
import type { RetentionMode } from "./khipuSettings";
import { SectionHeading } from "./ui";
const panels = [
  "Signals",
  "Inscriptions",
  "Listening",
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
      <DashboardContent />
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
  const { options, setOptions, catalog } = useKhipu();
  const owners = catalog.owners;
  const [listeningSource, setListeningSource] =
    useState<ListeningSource | null>(null);
  const [memoryVersion, setMemoryVersion] = useState(0);
  const library = useAudioLibrary(memoryVersion);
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
                        <option value="temp_buffer">Temporary buffer</option>
                        <option value="do_not_preserve">Do not preserve</option>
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
                    <ResearchWorkspace connected={owners.includes("oida")} />
                  </>
                ) : panel === "Generation" ? (
                  <GenerationPanel
                    library={library}
                    connected={owners.includes("germ")}
                    memoryVersion={memoryVersion}
                    latestRecord={latestRecord}
                  />
                ) : null}
              </PanelActivity.Provider>
            </section>
          );
        })
      }
    </RunWorkspace>
  );
}
