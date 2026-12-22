import { useEffect, useState } from "react";
import { openStackSection } from "./stackSections";
import { SpecialistEvidence } from "./SpecialistEvidence";
import { ApiError, scoped } from "./api";
import { ListeningAccounts } from "./ListeningAccounts";
import { RecordEvidence } from "./EvidenceLenses";
import { apertureLabels, evidenceAccessState } from "./historyState";
import { DetailDialog } from "./DetailDialog";
import { usePrivateRead } from "./usePrivateRead";
import { AccountResearch } from "./ResearchAccount";

const memory = scoped("/api/owner/memory", "Record evidence unavailable");
const reasoning = scoped(
  "/api/owner/reasoning/",
  "Attention paths unavailable",
);
const evidence = scoped("/api/owner/evidence", "Acoustic evidence unavailable");
const stateOf = (error: unknown) =>
  evidenceAccessState(error instanceof ApiError ? error.status : undefined);

type AttentionPath = {
  id: string;
  origin?: string;
  status: string;
};

export function EvidenceInspector({
  recordId,
  onEvidence,
  inInspector = false,
}: {
  recordId: string;
  onEvidence?: (value: Record<string, unknown> | null) => void;
  /** Inside History's inspector (U6): its title is the inspector's, and the acoustic
   *  evidence, which needs the width, opens in a dialog. */
  inInspector?: boolean;
}) {
  const [readingAcoustic, setReadingAcoustic] = useState(false);
  const [readingResearch, setReadingResearch] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const retained = usePrivateRead({
    key: `evidence:${recordId}:${attempt}`,
    load: async (signal) => {
      const [recordResult, pathResult, evidenceResult] =
        await Promise.allSettled([
          memory("/" + encodeURIComponent(recordId), {
            signal,
            limit: 16 * 1024 * 1024,
          }),
          reasoning(
            "chains?" +
              new URLSearchParams({
                record: recordId,
                limit: "25",
                offset: "0",
              }),
            { signal, limit: 2 * 1024 * 1024 },
          ),
          evidence("/" + encodeURIComponent(recordId), {
            signal,
            limit: 2 * 1024 * 1024,
          }),
        ]);
      signal.throwIfAborted();
      if (recordResult.status === "rejected") throw recordResult.reason;
      return {
        value: recordResult.value,
        paths:
          pathResult.status === "fulfilled"
            ? (pathResult.value.chains ?? [])
            : [],
        pathsAccess:
          pathResult.status === "fulfilled" ? "retained" : "unavailable",
        error:
          pathResult.status === "rejected"
            ? `Record loaded. Attention paths: ${(pathResult.reason as Error).message}`
            : "",
        acoustic:
          evidenceResult.status === "fulfilled" ? evidenceResult.value : null,
        acousticAccess:
          evidenceResult.status === "fulfilled"
            ? "retained"
            : stateOf(evidenceResult.reason),
      };
    },
  });
  const value = retained.value?.value;
  const acoustic = retained.value?.acoustic;
  const paths: AttentionPath[] = retained.value?.paths ?? [];
  const pathsAccess = retained.value?.pathsAccess ?? "unavailable";
  const access = value
    ? "retained"
    : retained.error
      ? stateOf(retained.error)
      : retained.loading
        ? "loading"
        : "unavailable";
  const acousticAccess = retained.value?.acousticAccess ?? access;
  const error = retained.error?.message || retained.value?.error;
  useEffect(() => {
    onEvidence?.(acoustic ?? null);
    return () => onEvidence?.(null);
  }, [acoustic, onEvidence]);
  useEffect(() => {
    if (!acoustic) setReadingAcoustic(false);
  }, [acoustic]);
  useEffect(() => {
    if (!value) setReadingResearch(false);
  }, [value]);
  const refreshAcoustic = async () => {
    const current = await retained.refresh();
    if (!current.acoustic)
      throw new Error("Acoustic evidence is unavailable under current access.");
    return current.acoustic;
  };
  const record = value?.record,
    card = value?.card,
    replay = value?.replay;
  const { permission, claim } = apertureLabels(record);
  return (
    <section
      className="evidence-inspector"
      aria-labelledby={inInspector ? undefined : "evidence-inspector-title"}
      aria-label={inInspector ? "Record evidence" : undefined}
      data-in-inspector={inInspector || undefined}
    >
      {!inInspector && (
        <>
          <div className="section-heading">
            <h2 id="evidence-inspector-title">Evidence inspector</h2>
            <small>
              Record · {access}; acoustic · {acousticAccess}
            </small>
          </div>
          <p className="mono break">{recordId}</p>
          <a href={`/history?record=${encodeURIComponent(recordId)}`}>
            Open in History → Records ↗
          </a>
        </>
      )}
      <div
        className="evidence-chips"
        aria-label="Selected record evidence states"
      >
        <span>Record · {access}</span>
        <span>Acoustic · {acousticAccess}</span>
        <span>Permission · {permission}</span>
        <span>Claim · {claim}</span>
      </div>
      {access === "loading" && <p role="status">Reading retained metadata…</p>}
      {error && (
        <div role="alert">
          <p>{error}</p>
          <button onClick={() => setAttempt((current) => current + 1)}>
            Retry record
          </button>
        </div>
      )}
      {record && (
        <>
          <p>{card?.summary || record.summary || "No retained summary."}</p>
          <dl className="evidence-grid">
            <div>
              <dt>Recorded</dt>
              <dd>
                {new Date(
                  card?.created_at || record.created_at,
                ).toLocaleString()}
              </dd>
            </div>
            <div>
              <dt>Source</dt>
              <dd>
                {card?.source_type ||
                  record.provenance?.origin ||
                  "unspecified"}
              </dd>
            </div>
            <div>
              <dt>Listeners</dt>
              <dd>
                {card?.listener_types?.join(" / ") ||
                  record.auditum?.listenings
                    ?.map((item: { listener_id: string }) => item.listener_id)
                    .join(" / ") ||
                  "unattributed"}
              </dd>
            </div>
            <div>
              <dt>Retained listenings</dt>
              <dd>{record.auditum?.listenings?.length ?? 0}</dd>
            </div>
            <div>
              <dt>Aperture permission</dt>
              <dd>{permission}</dd>
            </div>
            <div>
              <dt>Acoustic claim status</dt>
              <dd>{claim}</dd>
            </div>
          </dl>
          <small className="source-detail">
            Permission records allowed access. Claim status records the evidence
            assertion. Unknown apparatus remains unknown.
          </small>
          <ListeningAccounts accounts={value?.accounts} />
          <SpecialistEvidence
            disagreements={
              record?.listening?.["oida.listen"]?.payload?.disagreements ??
              record?.auditum?.disagreements
            }
            lanes={
              record?.listening?.["oida.listen"]?.payload
                ?.specialist_evidence ?? []
            }
            audioKey={replay?.state === "retained" ? replay.key : undefined}
          />
          {replay?.state === "retained" && (
            <div className="evidence-replay">
              <h3>Retained audio replay</h3>
              <button
                type="button"
                onClick={() =>
                  openStackSection("analysis", "?asset=library:" + replay.key)
                }
              >
                Analyze retained sound
              </button>
              <audio
                controls
                preload="none"
                aria-label={`Replay ${replay.title}`}
                src={`/api/owner/generation/audio/${replay.key}`}
              />
              <small className="source-detail">
                Linked by {replay.basis}. Playback still requires the temporary
                local playback session above.
              </small>
            </div>
          )}
          {replay?.state === "unavailable" && (
            <p className="source-detail">
              Retained audio replay is unavailable: {replay.reason}
            </p>
          )}
          <h3>Attention paths</h3>
          {paths.length ? (
            <ul>
              {paths.map((path) => (
                <li key={path.id}>
                  <a
                    href={`/history?execution=${encodeURIComponent(`attention:${path.id}`)}`}
                  >
                    {path.origin || "attention"} · {path.status}
                  </a>
                </li>
              ))}
            </ul>
          ) : (
            <p className="source-detail">
              {pathsAccess === "retained"
                ? "No retained attention path was indexed for this record."
                : "Attention paths are unavailable; their absence has not been established."}
            </p>
          )}
          <details>
            <summary>Retained metadata and provenance</summary>
            <pre>{JSON.stringify(record, null, 2)}</pre>
          </details>
          <details
            open={readingResearch}
            onToggle={(event) => setReadingResearch(event.currentTarget.open)}
          >
            <summary>Research accounts and sources</summary>
            {readingResearch && (
              <AccountResearch key={recordId} recordId={recordId} />
            )}
          </details>
        </>
      )}
      {acoustic && !inInspector && (
        <RecordEvidence data={acoustic} refresh={refreshAcoustic} />
      )}
      {acoustic && inInspector && (
        <button onClick={() => setReadingAcoustic(true)}>
          Read the acoustic evidence
        </button>
      )}
      {readingAcoustic && acoustic && (
        <DetailDialog
          title="Acoustic evidence"
          onClose={() => setReadingAcoustic(false)}
        >
          <RecordEvidence data={acoustic} refresh={refreshAcoustic} />
        </DetailDialog>
      )}
    </section>
  );
}
