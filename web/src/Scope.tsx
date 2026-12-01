/** A small SVG polyline for a source's recent values; decoration only. */

export function Scope({
  values,
  width = 240,
  height = 48,
  stale = false,
}: {
  values: (number | null)[];
  width?: number;
  height?: number;
  stale?: boolean;
}) {
  const usable = values.filter((v) => v != null) as number[];
  if (!usable.length)
    return (
      <svg
        className="mod-scope"
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label="No sampled values yet"
      >
        <line
          x1={0}
          y1={height / 2}
          x2={width}
          y2={height / 2}
          className="mod-scope-flat"
        />
      </svg>
    );
  const last = usable[usable.length - 1];
  const points = values
    .map((value, index) => {
      if (value == null) return null;
      const x = (index / Math.max(1, values.length - 1)) * width;
      const y = height - 4 - clampUnit(value) * (height - 8);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .filter(Boolean)
    .join(" ");
  return (
    <svg
      className="mod-scope"
      viewBox={`0 0 ${width} ${height}`}
      role="img"
      aria-label={`Latest value ${last.toFixed(2)}`}
      data-stale={stale}
      preserveAspectRatio="none"
    >
      <polyline points={points} fill="none" className="mod-scope-line" />
      <circle
        cx={width}
        cy={height - 4 - clampUnit(last) * (height - 8)}
        r={2.5}
        className="mod-scope-dot"
      />
    </svg>
  );
}

const clampUnit = (value: number) => Math.max(0, Math.min(1, value));
