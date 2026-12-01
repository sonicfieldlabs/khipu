import { useState } from "react";
export function PlanetaryLens({ data }: { data: any }) {
  const [offset, setOffset] = useState(0);
  const observations = data.planetary?.observations || [],
    mappings = data.planetary?.mappings || [];
  const located = observations.slice(0, 128).flatMap((o: any) => {
    const c = o.scope?.value?.coordinates;
    return Number.isFinite(c?.latitude) &&
      Number.isFinite(c?.longitude) &&
      Math.abs(c.latitude) <= 90 &&
      Math.abs(c.longitude) <= 180
      ? [{ o, c }]
      : [];
  });
  return (
    <section>
      <svg
        viewBox="0 0 720 360"
        role="img"
        aria-label="Natural Earth source map; unlocated observations stay in the table"
      >
        <image href="/natural-earth.svg" width="720" height="360" />
        {located.map(({ o, c }: any) => (
          <g key={o.id}>
            <circle
              cx={(c.longitude + 180) * 2}
              cy={(90 - c.latitude) * 2}
              r="5"
              className="planetary-observation"
            >
              <title>
                {o.field} ·{" "}
                {o.extensions?.["cosmo:signal"]?.sphere ||
                  "sphere undetermined"}{" "}
                · {o.freshness?.status || "freshness undetermined"}
              </title>
            </circle>
            {mappings.some((m: any) =>
              m.sourceObservationRefs?.includes(o.id),
            ) && (
              <rect
                x={(c.longitude + 180) * 2 + 5}
                y={(90 - c.latitude) * 2 - 4}
                width="7"
                height="7"
                className="planetary-mapping"
              >
                <title>
                  Derived mapping recorded; see mapping inspector. Not proof of
                  audible rendering.
                </title>
              </rect>
            )}
          </g>
        ))}
      </svg>
      <p>
        Made with Natural Earth. {located.length} explicitly located sources.
        Other observations remain unplaced; coverage labels and manual snapshot
        coordinates do not establish a sensor location.
      </p>
      <table>
        <caption>
          Retained observation sources · {offset + 1}–
          {Math.min(offset + 20, observations.length)} of {observations.length}
        </caption>
        <thead>
          <tr>
            <th>Field / sphere</th>
            <th>Freshness and observation time</th>
            <th>Source status</th>
          </tr>
        </thead>
        <tbody>
          {observations.slice(offset, offset + 20).map((o: any) => (
            <tr key={o.id}>
              <th>
                {o.field}
                <small>
                  {o.extensions?.["cosmo:signal"]?.sphere || "undetermined"}
                </small>
              </th>
              <td>
                {o.freshness?.status || "undetermined"}
                <small>{o.observedAt}</small>
              </td>
              <td>
                {o.health?.status || "undetermined"} ·{" "}
                {o.scope?.value?.acquisitionMode || "undetermined"}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <button disabled={!offset} onClick={() => setOffset(offset - 20)}>
        Previous observations
      </button>
      <button
        disabled={offset + 20 >= observations.length}
        onClick={() => setOffset(offset + 20)}
      >
        Next observations
      </button>
      {!observations.length && <p>No retained planetary observations.</p>}
      <details>
        <summary>
          Derived mappings and their named targets ({mappings.length})
        </summary>
        <pre>{JSON.stringify(mappings, null, 2)}</pre>
      </details>
      <details>
        <summary>
          Original series, units, source hashes and snapshot context
        </summary>
        <pre>
          {JSON.stringify(
            { series: data.observation, snapshot: data.planetary?.snapshot },
            null,
            2,
          )}
        </pre>
      </details>
    </section>
  );
}
