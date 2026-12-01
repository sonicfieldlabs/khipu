import { useState } from "react";
import { usePrivateRead } from "./usePrivateRead";
import { generationApi } from "./AudioLibrary";
import type {
  ResearchArtifact as Artifact,
  ResearchReceipt as Receipt,
} from "./ownerContracts";

const artifactUrl = (r: Receipt, a: Artifact) =>
  `/api/owner/generation/research/jobs/${r.job_id}/artifacts/${a.file}`;

function PitchNotes({ receipt }: { receipt: Receipt }) {
  const [expanded, setExpanded] = useState(false);
  const retained = usePrivateRead<
    {
      start_seconds: number;
      end_seconds: number;
      midi_pitch: number;
      amplitude: number;
    }[]
  >({
    key: `research-notes:${receipt.job_id}`,
    enabled: expanded,
    load: async (signal) =>
      (
        await generationApi(
          `/research/jobs/${receipt.job_id}/artifacts/notes.json`,
          { signal },
        )
      ).notes,
  });
  const notes = retained.value;
  const error = retained.error?.message;
  return (
    <details onToggle={(e) => setExpanded(e.currentTarget.open)}>
      <summary>Inspect note hypotheses</summary>
      {error && <p role="alert">{error}</p>}
      {notes && (
        <>
          <p>
            Note hypotheses: {notes.length}; showing up to 100. Times are
            relative to the selected interval.
          </p>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Start</th>
                  <th>End</th>
                  <th>MIDI pitch</th>
                  <th>Model amplitude</th>
                </tr>
              </thead>
              <tbody>
                {notes.slice(0, 100).map((n, i) => (
                  <tr key={i}>
                    <td>{n.start_seconds.toFixed(3)} s</td>
                    <td>{n.end_seconds.toFixed(3)} s</td>
                    <td>{n.midi_pitch}</td>
                    <td>{n.amplitude.toFixed(3)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </details>
  );
}

export function ResearchArtifacts({ receipts }: { receipts: Receipt[] }) {
  return (
    <div className="generation-jobs">
      {receipts.length === 0 && <p>No completed research artifacts yet.</p>}
      {receipts.map((r) => (
        <details key={r.job_id}>
          <summary>
            {r.tool} ·{" "}
            {r.artifacts.map((a) => a.kind.replaceAll("_", " ")).join(", ")} ·{" "}
            {r.job_id.slice(0, 8)}
          </summary>
          <p>{r.details.limitation}</p>
          <p>
            Profile: {r.profile.replaceAll("_", " ")} · {r.license} ·
            Processing: {r.seconds.toFixed(1)} s
          </p>
          <p>
            Source: {r.source_sound_id}. This output is a derivative, not
            independent corroboration of its source.
          </p>
          <audio
            controls
            preload="none"
            src={`/api/owner/generation/audio/${r.source_key}`}
            aria-label="Original research source"
          />
          {r.artifacts.map((a) => (
            <div key={a.file}>
              <a href={artifactUrl(r, a)} download={a.file}>
                {a.file}
              </a>{" "}
              · {a.kind.replaceAll("_", " ")}
              {a.file.endsWith(".wav") && (
                <audio
                  controls
                  preload="none"
                  src={artifactUrl(r, a)}
                  aria-label="Research transformation"
                />
              )}
              <small>SHA-256: {a.sha256}</small>
            </div>
          ))}
          {r.details.note_count !== undefined && (
            <p>
              {r.details.note_count} inferred notes. JSON includes
              interval-relative timing, pitch and amplitude; MIDI preserves the
              symbolic interpretation.
            </p>
          )}
          {r.tool === "basic-pitch" && <PitchNotes receipt={r} />}
          <details>
            <summary>Inspect provenance and analysis view</summary>
            <pre>{JSON.stringify(r, null, 2)}</pre>
          </details>
        </details>
      ))}
    </div>
  );
}
