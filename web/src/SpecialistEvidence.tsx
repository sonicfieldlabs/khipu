export function SpecialistEvidence({ lanes }: { lanes: any[] }) {
  if (!lanes.length) return null;
  return (
    <section aria-label="Specialist evidence">
      <h3>Specialist evidence</h3>
      {lanes.map((lane, index) => (
        <article key={lane.task + index}>
          <h4>
            {lane.model} · {lane.evidence?.result?.status || lane.status}
          </h4>
          {lane.reason && <p>{lane.reason}</p>}
          {lane.evidence && (
            <>
              <p>
                {lane.evidence.view.sample_rate_hz.toLocaleString()} Hz analysis
                view · {lane.evidence.view.channels} channel ·{" "}
                {lane.evidence.confidence_kind.replaceAll("_", " ")}
              </p>
              {lane.time_origin && (
                <p>
                  Excerpt begins at{" "}
                  {Number(lane.time_origin.start_seconds || 0).toFixed(2)}s in{" "}
                  {lane.time_origin.session_id
                    ? "the capture session"
                    : "the source asset"}
                  . Add this offset to excerpt-relative timings.
                </p>
              )}
              {lane.evidence.result.spans && (
                <div>
                  {lane.evidence.result.spans.length === 0 && (
                    <p>No speech transcript retained.</p>
                  )}
                  {lane.evidence.result.spans.map((span: any, i: number) => (
                    <p key={i}>
                      <strong>
                        {span.start_seconds.toFixed(2)}–
                        {span.end_seconds.toFixed(2)}s
                      </strong>{" "}
                      {span.text}
                      <small>
                        {" "}
                        · {span.timing}
                        {span.alignment_error
                          ? ` · ${span.alignment_error}`
                          : ""}
                      </small>
                    </p>
                  ))}
                </div>
              )}
              {!!lane.evidence.result.labels?.length && (
                <ul>
                  {lane.evidence.result.labels.map((label: any) => (
                    <li key={label.ontology_id}>
                      {label.label}: {label.score.toFixed(3)}
                    </li>
                  ))}
                </ul>
              )}
              {lane.evidence.result.beats_seconds && (
                <p>
                  {lane.evidence.result.beats_seconds.length} beat candidates;{" "}
                  {lane.evidence.result.downbeats_seconds?.length || 0} downbeat
                  candidates. Times are relative to this excerpt.
                </p>
              )}
              {lane.evidence.limitations.map((line: string) => (
                <p key={line}>{line}</p>
              ))}
              <details>
                <summary>Inspect view, timings and model provenance</summary>
                <pre>{JSON.stringify(lane, null, 2)}</pre>
              </details>
            </>
          )}
        </article>
      ))}
    </section>
  );
}
