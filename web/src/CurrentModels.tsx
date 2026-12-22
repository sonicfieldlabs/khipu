import { useKhipu } from "./KhipuContext";
import { currentModelRows, extendedAnalysisChips } from "./modelRoles";
import { StatusChip } from "./ui";

/**
 * The Quick Setup current-model strip (plan §5.2): Listening | Router |
 * Reasoning (off/on) | Sounding, then the extended-analysis chips, each linked
 * to the Stack section that owns the setting, with one link to Manage models.
 */
export function CurrentModels() {
  const { options, catalog } = useKhipu();
  const rows = currentModelRows(options, catalog);
  const passes = catalog.routes.find(
    (r) => r.id === options.source.route_preset,
  )?.moss_passes?.length;
  const chips = extendedAnalysisChips(options, catalog);
  return (
    <section className="current-models" aria-label="Current models">
      <p className="meta">
        {options.source.seconds
          ? options.source.seconds + " s window"
          : "Window set by source"}
        {" · "}
        {options.source.kind === "cosmic"
          ? "Observation"
          : passes != null
            ? String(passes) +
              (passes === 1
                ? " planned audio model pass"
                : " planned audio model passes")
            : "Pass count unavailable"}
        {" · "}
        {options.reasoning ? "Reasoning on" : "Reasoning off"}
        {" · "}
        {options.generation === "off"
          ? "Generation off"
          : "Generation by " + options.generation}
      </p>
      <ul className="current-model-rows">
        {rows.map((row) => (
          <li key={row.key}>
            <a href={row.href}>{roleTitle(row.key)}</a>
            <strong data-unavailable={row.unavailable || undefined}>
              {row.key === "listening" &&
                row.status !== "no audio model" &&
                "Oída · "}
              {row.label}
            </strong>
            <small>{row.status}</small>
            {row.detail && (
              <small className="mono break" title={row.detail}>
                {row.detail}
              </small>
            )}
          </li>
        ))}
      </ul>
      <ul className="analysis-chips" aria-label="Extended analysis">
        {chips.map((chip) => (
          <li key={chip.id}>
            <a
              href={chip.href}
              title={chip.detail}
              aria-label={chip.label + " · " + chip.status}
            >
              {chip.label}
            </a>
            <StatusChip
              active={chip.status === "available"}
              tone={chip.status === "unavailable" ? "muted" : undefined}
            >
              {chip.status === "unavailable" ? "unavailable" : chip.status}
            </StatusChip>
          </li>
        ))}
      </ul>
      <p className="manage-models-link">
        <a href="#models">Manage models</a>
      </p>
    </section>
  );
}

function roleTitle(key: RoleSummaryKey) {
  return {
    listening: "Listening",
    router: "Router",
    reasoning: "Reasoning",
    sounding: "Sounding",
  }[key];
}
type RoleSummaryKey = "listening" | "router" | "reasoning" | "sounding";
