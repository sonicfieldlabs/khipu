import { useEffect, useState } from "react";
import { scoped } from "./api";
import { download } from "./RecordDialog";
const read = scoped(
  "/api/owner/transport/",
  "Configuration history unavailable",
);
export function ConfigurationHistory() {
  const [rows, setRows] = useState<any[]>([]),
    [offset, setOffset] = useState(0),
    [selected, setSelected] = useState<any>(null),
    [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    void read("snapshots")
      .then((v) => active && setRows(v.snapshots))
      .catch((e) => active && setError(e.message));
    return () => {
      active = false;
    };
  }, []);
  return (
    <section className="evidence-lenses">
      <h3>Configuration snapshots</h3>
      <p>
        Immutable configuration revisions. Loading or downloading evidence does
        not run them.
      </p>
      {error && <p role="status">{error}</p>}
      <table>
        <thead>
          <tr>
            <th>Snapshot</th>
            <th>Revision / hash</th>
            <th>Inspect</th>
          </tr>
        </thead>
        <tbody>
          {rows.slice(offset, offset + 10).map((s) => (
            <tr key={s.id}>
              <th>{s.name}</th>
              <td>
                {s.revision} · <small>{s.sha256}</small>
              </td>
              <td>
                <button
                  onClick={() =>
                    void read(`snapshots/${s.id}`)
                      .then((v) => setSelected(v))
                      .catch((e) => setError(e.message))
                  }
                >
                  Inspect snapshot
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {!rows.length && <p>No configuration snapshots retained.</p>}
      <button disabled={!offset} onClick={() => setOffset(offset - 10)}>
        Previous snapshots
      </button>
      <button
        disabled={offset + 10 >= rows.length}
        onClick={() => setOffset(offset + 10)}
      >
        Next snapshots
      </button>
      {selected && (
        <article className="evidence-inspector">
          <div className="section-heading">
            <h4>{selected.name}</h4>
            <button onClick={() => setSelected(null)}>Close</button>
          </div>
          <p>
            Frozen revision {selected.revision} · validation{" "}
            {selected.validation_state}
          </p>
          <small>{selected.note}</small>
          <pre>{JSON.stringify(selected.configuration, null, 2)}</pre>
          <button
            onClick={() => download("configuration-evidence.json", selected)}
          >
            Download snapshot
          </button>
        </article>
      )}
    </section>
  );
}
