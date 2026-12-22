import { RunRoles } from "./DirectRoles";
import { useEffect, useMemo, useState } from "react";
import { useKhipu } from "./KhipuContext";
import { useKhipuFeed } from "./useKhipuFeed";
import { ModelRoleSelect } from "./ModelRoleSelect";
import { GenerationModels } from "./GenerationModels";
import { catalogueState } from "./catalogueState";
import {
  agentOverrides,
  filterFederated,
  type FederatedRole,
} from "./modelRoles";
import type { FederatedModelRow } from "./catalog";
import type { Options } from "./khipuSettings";
import {
  clampDuration,
  listeningModelPatch,
  maximumDuration,
  minimumDuration,
  selectGenerator,
  type GenerationModel,
} from "./khipuSettings";
import { Help, StatusChip } from "./ui";

const MODEL_PAGE = 25;
const ROLE_FILTERS: (FederatedRole | "all")[] = [
  "all",
  "listening",
  "reasoning",
  "sounding",
  "decision",
  "retrieval",
  "analysis",
];
const ROLE_LABELS: Record<string, string> = {
  all: "All roles",
  listening: "Listening",
  reasoning: "Reasoning",
  sounding: "Sounding",
  decision: "Decision",
  retrieval: "Retrieval",
  analysis: "Analysis",
};
const OWNER_LABELS: Record<string, string> = {
  oida: "Oída · listening",
  germ: "GERM · sounding",
  akousmata: "Akousmata · memory",
  cosmoaudition: "Cosmoaudition · observations",
};

/**
 * Run → Models (plan §5.2): the four role selections as shared defaults, the
 * specialist and research instruments with their availability, and the whole
 * discovered inventory with search and filters. Changing a selection here is
 * the same change Quick Setup and the Stack sections make; nothing loads.
 */
import { DeploymentDetail, CapabilityDetail } from "./SpecialistControls";
export function ModelsPanel({
  agents,
  running,
}: {
  agents: unknown;
  running: boolean;
}) {
  const { options, setOptions, catalog, syncStatus } = useKhipu();
  const feed = useKhipuFeed();
  const activityIndex = useMemo(() => {
    const index = new Map<string, ModelUse>();
    for (const entry of [
      ...((feed.data?.model_activity ?? []) as ModelUse[]),
    ].sort((a, b) => (b.timestamp ?? "").localeCompare(a.timestamp ?? ""))) {
      if (!entry.provider) continue;
      if (!index.has(JSON.stringify([entry.provider, null])))
        index.set(JSON.stringify([entry.provider, null]), entry);
      if (
        entry.model &&
        !index.has(JSON.stringify([entry.provider, entry.model]))
      )
        index.set(JSON.stringify([entry.provider, entry.model]), entry);
    }
    return index;
  }, [feed.data?.model_activity]);
  const [query, setQuery] = useState("");
  const [role, setRole] = useState<FederatedRole | "all">("all");
  const [owner, setOwner] = useState<string | "all">("all");
  const routerOptions: {
    id: string;
    name: string;
    available: boolean;
    detail?: string;
  }[] = catalog.modelFederation?.catalogs?.routing?.providers ?? [];
  const reasoningModels = (catalog.modelFederation?.rows ?? [])
    .filter(
      (row) =>
        row.kind === "model" &&
        row.provider_id === options.provider_id &&
        row.roles.includes("reasoning") &&
        row.available,
    )
    .map((row) => ({ id: row.model_id ?? row.id, name: row.label }));
  const federation = catalog.modelFederation;
  const rows = useMemo(
    () => filterFederated(federation?.rows ?? null, query, role, owner),
    [federation, query, role, owner],
  );
  // The inventory is paged, so Models stays one bounded view (U5's open item).
  const [page, setPage] = useState(0);
  useEffect(() => setPage(0), [query, role, owner]);
  const pages = Math.max(1, Math.ceil(rows.length / MODEL_PAGE));
  const shown = rows.slice(
    Math.min(page, pages - 1) * MODEL_PAGE,
    (Math.min(page, pages - 1) + 1) * MODEL_PAGE,
  );
  const overrides = useMemo(
    () => agentOverrides(agents, options),
    [agents, options],
  );

  const selectedListening = options.source.audio_model
    ? catalog.models.find(
        (m) =>
          m.audio_model?.deployment_id ===
          options.source.audio_model?.deployment_id,
      )
    : catalog.models.find((m) => m.id === options.source.model_id);
  const generatorRange = catalog.generators.find(
    (g) => g.id === options.generation_model,
  );
  const queue = federation?.catalogs?.generation?.queue;
  const owners = federation
    ? (["oida", "germ", "akousmata", "cosmoaudition"] as const).filter((name) =>
        federation.rows.some((row) => row.owner === name),
      )
    : [];

  return (
    <div className="models-panel">
      <div className="models-note">
        <StatusChip tone={federation ? undefined : "muted"}>
          {federation
            ? `${federation.rows.length} rows · read ${federation.observed_at.slice(11, 19)}Z`
            : "reading owner catalogs…"}
        </StatusChip>
        {queue &&
          Number.isFinite(queue.outstanding) &&
          Number.isFinite(queue.capacity) && (
            <small>
              Generation queue at last read · {queue.outstanding}/
              {queue.capacity}
            </small>
          )}
        {running && (
          <small className="source-detail">
            Changes apply to new runs; the active run keeps its own snapshot.
          </small>
        )}
        {syncStatus && <small role="status">{syncStatus}</small>}
      </div>

      <RunRoles settings />
      <fieldset className="control-grid model-role-grid">
        <legend className="sr-only">Role selections and shared defaults</legend>
        <ModelRoleSelect
          label="Listening · audio understanding"
          value={selectedListening?.id || ""}
          disabled={
            catalog.engine === null ||
            !catalog.models.some((model) => model.available)
          }
          onChange={(value) =>
            setOptions((o: Options) => ({
              ...o,
              source: {
                ...o.source,
                ...listeningModelPatch(
                  catalog.models.find((m) => m.id === value),
                ),
              },
            }))
          }
          options={[
            ...(!selectedListening
              ? [
                  {
                    value: "",
                    label: "No available audio interpreter",
                    disabled: true,
                  },
                ]
              : []),
            ...catalog.models.map((m) => ({
              value: m.id,
              label: `${m.name} · ${catalogueState(m)}`,
              disabled: !m.available,
              title: m.unavailable_reason,
            })),
          ]}
        />
        {!options.decision_harness && (
          <ModelRoleSelect
            label="Router · decision core"
            value={options.decision?.provider_id ?? "rules"}
            onChange={(provider_id) =>
              setOptions((o) => ({
                ...o,
                decision: {
                  ...o.decision,
                  provider_id,
                  model_id: provider_id === "typesafe" ? "jev-1.13.0" : null,
                },
              }))
            }
            disabled={!routerOptions.length}
            detail={
              <small>
                {options.decision?.enabled
                  ? "Selected for new runs. Disclosure, fallback and limits are in Routing."
                  : "Routing is off. Select a provider here, then enable it in Routing."}
              </small>
            }
            options={routerOptions.map((p) => ({
              value: p.id,
              label: `${p.name}${p.available ? "" : " · unavailable"}`,
              disabled: !p.available,
              title: p.detail,
            }))}
          />
        )}
        {!options.reasoning_harness && (
          <>
            <ModelRoleSelect
              label="Reasoning · provider"
              value={options.provider_id}
              onChange={(value) =>
                setOptions((o: Options) => ({
                  ...o,
                  provider_id: value,
                  model_id: null,
                }))
              }
              options={catalog.providers.map((p) => ({
                value: p.id,
                label:
                  p.id === "local_structured"
                    ? "No LLM · local inspection"
                    : `${p.name}${p.enabled ? "" : " · disabled"}`,
                title: p.detail,
              }))}
            />
            <ModelRoleSelect
              label="Reasoning · model"
              value={options.model_id || ""}
              onChange={(value) =>
                setOptions((o: Options) => ({ ...o, model_id: value || null }))
              }
              options={[
                { value: "", label: "Provider default" },
                ...reasoningModels.map((m) => ({ value: m.id, label: m.name })),
              ]}
            />
          </>
        )}
        <ModelRoleSelect
          label="Sounding · generator"
          value={options.generation_model}
          onChange={(value) =>
            setOptions((o: Options) =>
              selectGenerator(
                o,
                value as GenerationModel,
                catalog.generators.find((g) => g.id === value),
              ),
            )
          }
        >
          <GenerationModels />
        </ModelRoleSelect>
        <label>
          Sounding duration (seconds)
          <input
            type="number"
            min={minimumDuration(options.generation_model, generatorRange)}
            max={maximumDuration(options.generation_model, generatorRange)}
            step={0.1}
            value={options.duration}
            onChange={(event) =>
              setOptions((o: Options) => ({
                ...o,
                duration: clampDuration(
                  options.generation_model,
                  Number(event.target.value),
                  generatorRange,
                ),
              }))
            }
          />
        </label>
      </fieldset>

      <section aria-labelledby="models-specialists-title">
        <h3 id="models-specialists-title">Specialists and extended analysis</h3>
        <ul className="analysis-chips static">
          {catalog.specialistTasks.map((task) => (
            <li key={task.id}>
              <a href="#listening">{task.name}</a>
              <StatusChip
                active={task.available}
                tone={task.available ? undefined : "muted"}
              >
                {task.available ? "available" : "unavailable"}
              </StatusChip>
              <small>{task.detail}</small>
              {task.variants?.map((info, i) => (
                <CapabilityDetail key={i} info={info} />
              ))}
              {task.deployments?.map((row) => (
                <div key={row.id}>
                  {row.id} <DeploymentDetail row={row} />
                </div>
              ))}
            </li>
          ))}
        </ul>
        {catalog.specialistTasks.length === 0 && (
          <p className="source-detail">
            The owners have not reported specialist tasks yet; reload options.
          </p>
        )}
        <Help summary="About specialists and research instruments">
          <p>
            Specialists analyse the same excerpt locally and appear in the
            listening receipt; DSP profiles always run and are algorithms, not
            models. Research instruments (Basic Pitch, RAVE) run in GERM's own
            workers and never install a duplicate model. Retrieval (CLAP) has
            its own resource cost and embedding space.
          </p>
        </Help>
      </section>

      <section
        className="models-inventory"
        aria-labelledby="models-inventory-title"
      >
        <h3 id="models-inventory-title">
          All models, tools and deployment status
        </h3>
        <div className="models-filters">
          <label>
            Search
            <input
              type="search"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="id, name, qualification, reason…"
            />
          </label>
          <label>
            Role
            <select
              value={role}
              onChange={(event) =>
                setRole(event.target.value as FederatedRole | "all")
              }
            >
              {ROLE_FILTERS.map((value) => (
                <option key={value} value={value}>
                  {ROLE_LABELS[value] ?? value}
                </option>
              ))}
            </select>
          </label>
          <label>
            Owner
            <select
              value={owner}
              onChange={(event) => setOwner(event.target.value)}
            >
              <option value="all">All owners</option>
              {owners.map((name) => (
                <option key={name} value={name}>
                  {OWNER_LABELS[name] ?? name}
                </option>
              ))}
            </select>
          </label>
          {federation && (
            <p className="source-detail">
              Sources:{" "}
              {Object.entries(federation.sources)
                .map(([name, state]) => `${name} ${state}`)
                .join(" · ")}
            </p>
          )}
        </div>
        {federation ? (
          <ul className="models-rows">
            {shown.map((row) => (
              <li key={row.owner + ":" + row.id}>
                <StatusChip
                  active={row.available}
                  tone={row.available ? undefined : "muted"}
                >
                  {row.available ? "available" : "unavailable"}
                </StatusChip>
                <span className="models-row-label">
                  <strong>{row.label}</strong>
                  <small>
                    {KIND_LABELS[row.kind]} ·{" "}
                    {OWNER_LABELS[row.owner] ?? row.owner}
                    {` · role: ${row.roles.join(", ")}`}
                  </small>
                  <CapabilityDetail info={row.capability} />
                  {row.catalog_check?.stale && (
                    <small>Stale · refresh the catalog</small>
                  )}
                  {row.detail && (
                    <small className="source-detail">{row.detail}</small>
                  )}
                </span>
                {row.deployment && (
                  <small
                    className="mono break"
                    title="Exact deployment identity"
                  >
                    {row.deployment.provider_id}/{row.deployment.deployment_id}
                  </small>
                )}
                {row.qualification && <small>{row.qualification}</small>}
                {row.unavailable_reason && (
                  <small className="source-detail">
                    {row.unavailable_reason}
                  </small>
                )}
                {row.size_gb != null && (
                  <small>{row.size_gb.toFixed(1)} GB</small>
                )}
                <LastUse
                  entry={activityIndex.get(
                    JSON.stringify([
                      row.provider_id ?? row.deployment?.provider_id ?? row.id,
                      row.kind === "provider"
                        ? null
                        : (row.model_id ?? row.deployment?.model_id ?? row.id),
                    ]),
                  )}
                />
              </li>
            ))}
          </ul>
        ) : (
          <p className="source-detail">
            The federated inventory answers when the owners' catalogs are
            readable; a failed catalog read never leaves a stale row selectable.
          </p>
        )}
        {federation && rows.length === 0 && (
          <p className="source-detail">No rows match this search.</p>
        )}
        {rows.length > MODEL_PAGE && (
          <div className="control-actions models-paging">
            <button
              disabled={page === 0}
              onClick={() => setPage((value) => Math.max(0, value - 1))}
            >
              Previous rows
            </button>
            <span role="status">
              {Math.min(page, pages - 1) * MODEL_PAGE + 1}–
              {Math.min(
                rows.length,
                (Math.min(page, pages - 1) + 1) * MODEL_PAGE,
              )}{" "}
              of {rows.length}
            </span>
            <button
              disabled={page >= pages - 1}
              onClick={() => setPage((value) => Math.min(pages - 1, value + 1))}
            >
              Next rows
            </button>
          </div>
        )}
      </section>

      {overrides.length > 0 && (
        <section aria-labelledby="overrides-title">
          <h3 id="overrides-title">Per-agent overrides</h3>
          <ul className="override-lines">
            {overrides.map((override) => (
              <li key={override.name}>
                <strong>{override.name}</strong> overrides:{" "}
                {override.fields.join(", ")}
              </li>
            ))}
          </ul>
          <small className="source-detail">
            Every other agent inherits these shared defaults.
          </small>
        </section>
      )}

      {(catalog.error || !federation) && (
        <div className="control-actions">
          <p role="status">{catalog.error || ""}</p>
          <button onClick={() => catalog.refresh()}>Reload options</button>
        </div>
      )}
    </div>
  );
}

const KIND_LABELS: Record<FederatedModelRow["kind"], string> = {
  model: "model",
  tool: "tool",
  engine: "engine",
  provider: "provider",
  space: "embedding space",
};

/** Recent use of a provider in this session's monitoring feed, when any. */
type ModelUse = {
  timestamp?: string;
  role?: string;
  admission?: string;
  provider: string | null;
  model: string | null;
  status: string;
  basis?: string;
};
function LastUse({ entry: last }: { entry?: ModelUse }) {
  if (!last) return null;
  return (
    <small title={last.basis}>
      {last.role ?? "decision"} · {last.status}
      {last.admission ? ` · ${last.admission}` : ""}
      {last.model ? ` · ${last.model}` : ""}
    </small>
  );
}
