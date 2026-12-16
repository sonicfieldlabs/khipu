import type {
  Capability,
  SpecialistTask,
  SpecialistDeployment,
} from "./catalog";
import type { Source } from "./khipuSettings";

function pinId(source: Source, task: SpecialistTask["id"]) {
  const pin = source.specialist_deployments?.[task];
  return typeof pin === "string" ? pin : pin?.deployment_id;
}
export function activeDeployment(source: Source, task: SpecialistTask) {
  const id = pinId(source, task.id);
  return task.deployments?.find((d) => (id ? d.id === id : d.default));
}

function ready(d: SpecialistDeployment) {
  return (
    d.available &&
    !d.catalog_check?.stale &&
    (!d.capability || !!d.capability.state?.available)
  );
}

export function CapabilityDetail({ info }: { info?: Capability }) {
  if (!info) return null;
  const r = info.resources,
    u = info.usage;
  return (
    <small className="break">
      {[
        info.identity?.family,
        info.identity?.variant,
        u?.research_required &&
          (u.research_enabled
            ? "Research enabled"
            : "Research opt-in required"),
        u?.restrictions,
        info.state?.simulated && "Simulation only",
        info.state?.reason,
        r?.backend,
        r?.platforms?.join(", "),
        r?.required_dtype,
        r?.min_ram_gb && r.min_ram_gb + " GB RAM minimum",
        r?.dependencies?.join(", "),
        r?.reservation_mib && r.reservation_mib + " MiB reserved estimate",
        r?.budget_mib && r.budget_mib + " MiB managed budget",
        r?.observed_peak_mib &&
          r.observed_peak_mib + " MiB observed worker peak",
        r?.device_peak_mib && r.device_peak_mib + " MiB device peak",
        r?.residency === "eviction_required" && "An idle model may unload",
        r?.residency === "over_budget" && "Exceeds managed memory",
        (r?.busy || r?.residency === "wait") && "Resources busy · retry later",
      ]
        .filter(Boolean)
        .join(" · ")}
    </small>
  );
}

export function DeploymentDetail({ row: d }: { row: SpecialistDeployment }) {
  return (
    <>
      <CapabilityDetail info={d.capability} />
      {d.catalog_check && (
        <small>
          {d.catalog_check.stale
            ? "Stale · unavailable"
            : "Admission checked " + d.catalog_check.age_seconds + " s ago"}
          {d.catalog_check.refreshing ? " · refreshing" : ""}
        </small>
      )}
      <small className="break">
        {[
          !ready(d)
            ? "Unavailable"
            : d.simulated
              ? "Simulated"
              : d.validated
                ? "Validated"
                : d.available
                  ? "Available"
                  : "Unavailable",
          d.detail,
          d.revision && "revision " + d.revision.slice(0, 12),
          d.measured_peak_memory_mib &&
            d.measured_peak_memory_mib + " MiB peak",
          (d.max_input_seconds || d.capability?.controls?.max_input_seconds) &&
            Math.min(
              d.max_input_seconds ?? Infinity,
              d.capability?.controls?.max_input_seconds ?? Infinity,
            ) + " s maximum",
          d.profile?.commercial_ok === false
            ? "Noncommercial research only"
            : d.license_review,
        ]
          .filter(Boolean)
          .join(" · ")}
      </small>
    </>
  );
}

export function SpecialistControls({
  source,
  onChange,
  tasks,
  limit,
}: {
  source: Source;
  onChange: (patch: Partial<Source>) => void;
  tasks: SpecialistTask[];
  limit: number;
}) {
  limit = Math.min(3, limit);
  const selected = source.specialist_tasks ?? [];
  if (!tasks.length && !selected.length) return null;
  const unavailable = tasks.filter((t) => !t.available);
  const deployments = selected.map((id) => {
    const task = tasks.find((t) => t.id === id);
    return task && activeDeployment(source, task);
  });
  const resources = deployments.flatMap((d) =>
    d?.capability?.resources ? [d.capability.resources] : [],
  );
  const sum = resources.reduce((n, r) => n + (r.reservation_mib ?? 0), 0);
  const cannotCoexist = resources.some(
    (r) =>
      (r.budget_mib != null && sum > r.budget_mib) ||
      (r.heavy_limit != null &&
        r.heavy_threshold_mib != null &&
        resources.filter(
          (x) => (x.reservation_mib ?? 0) > r.heavy_threshold_mib!,
        ).length > r.heavy_limit),
  );
  const peaks = deployments.flatMap((d) =>
    d?.measured_peak_memory_mib ? [d.measured_peak_memory_mib] : [],
  );
  const overLimit = deployments.some(
    (d) =>
      source.seconds &&
      source.seconds >
        Math.min(
          d?.max_input_seconds ?? Infinity,
          d?.capability?.controls?.max_input_seconds ?? Infinity,
        ),
  );

  function choose(
    id: SpecialistTask["id"],
    active: boolean,
    d?: SpecialistDeployment,
  ) {
    const pins = { ...source.specialist_deployments };
    delete pins[id];
    if (active && d)
      pins[id] = {
        provider_id: "oida_specialists",
        model_id: id,
        deployment_id: d.id,
      };
    onChange({
      specialist_tasks: active
        ? [...new Set([...selected, id])]
        : selected.filter((k) => k !== id),
      specialist_deployments: pins,
      ...(id === "transcribe"
        ? { speech_task: "transcribe", speech_alignment: false }
        : {}),
    });
  }
  return (
    <fieldset className="specialist-tasks">
      <legend>
        Additional evidence · {selected.length} of {limit}
      </legend>
      <p className="meta" role="status">
        {tasks.length - unavailable.length} of {tasks.length} tasks available
        {selected.length > 0 && (
          <>
            {" "}
            · {selected.length} requested per window
            {source.seconds ? " · " + source.seconds + " s input" : ""}
            {peaks.length
              ? " · highest measured peak " +
                Math.max(...peaks) +
                " MiB (" +
                peaks.length +
                "/" +
                selected.length +
                " reported)"
              : " · peak memory unknown"}
          </>
        )}
      </p>
      {cannotCoexist && (
        <p role="status">
          These models cannot stay resident together. Sequential work may unload
          an idle model.
        </p>
      )}
      {overLimit && (
        <p role="alert">
          This window exceeds a selected model’s input limit. Shorten it or
          change the deployment.
        </p>
      )}
      {unavailable.length > 0 && (
        <details>
          <summary>Unavailable tasks and requirements</summary>
          <ul>
            {unavailable.map((t) => (
              <li key={t.id}>
                <strong>{t.name}</strong> ·{" "}
                {t.deployments?.length
                  ? t.deployments.map((d) => (
                      <DeploymentDetail key={d.id} row={d} />
                    ))
                  : t.detail || "No eligible deployment reported"}
              </li>
            ))}
          </ul>
        </details>
      )}
      <div className="discovery-switches">
        {tasks.map((t) => {
          const checked = selected.includes(t.id);
          return (
            <label key={t.id} className="source-check" title={t.detail}>
              <input
                type="checkbox"
                checked={checked}
                disabled={
                  !checked &&
                  (!t.available ||
                    (!!t.deployments?.length && !t.deployments.some(ready)) ||
                    selected.length >= limit)
                }
                onChange={(e) =>
                  choose(
                    t.id,
                    e.target.checked,
                    t.deployments?.find((d) => d.default && ready(d)) ??
                      t.deployments?.find(ready),
                  )
                }
              />
              {t.name}
            </label>
          );
        })}
      </div>
      {selected
        .filter((id) => !tasks.some((t) => t.id === id))
        .map((id) => (
          <button type="button" key={id} onClick={() => choose(id, false)}>
            Remove unavailable {id} {pinId(source, id)}
          </button>
        ))}
      <div className="specialist-deployments">
        {tasks
          .filter(
            (t) =>
              selected.includes(t.id) &&
              (t.deployments?.length || pinId(source, t.id)),
          )
          .map((t) => {
            const current = activeDeployment(source, t);
            return (
              <div key={t.id}>
                <label>
                  {t.name} deployment
                  <select
                    value={current?.id ?? ""}
                    onChange={(e) =>
                      choose(
                        t.id,
                        true,
                        t.deployments?.find((d) => d.id === e.target.value),
                      )
                    }
                  >
                    {!current && (
                      <option value="" disabled>
                        {pinId(source, t.id)
                          ? pinId(source, t.id) +
                            " · saved deployment unavailable"
                          : "Choose a deployment"}
                      </option>
                    )}
                    {t.deployments?.map((d) => (
                      <option key={d.id} value={d.id} disabled={!ready(d)}>
                        {d.id}
                        {d.default ? " · default" : ""}
                        {ready(d)
                          ? ""
                          : " · " +
                            (d.capability?.state?.reason ||
                              d.detail ||
                              "unavailable")}
                      </option>
                    ))}
                  </select>
                </label>
                {!current && (
                  <p role="alert">
                    Choose an available deployment or remove this task.
                  </p>
                )}
                {current && <DeploymentDetail row={current} />}
                {t.deployments
                  ?.filter((d) => d !== current && !ready(d))
                  .map((d) => (
                    <div key={d.id}>
                      {d.id}
                      <DeploymentDetail row={d} />
                    </div>
                  ))}
                {t.variants?.map((v, i) => (
                  <CapabilityDetail key={i} info={v} />
                ))}
                {t.id === "transcribe" &&
                  current?.tasks?.includes("translate") && (
                    <label>
                      Speech task
                      <select
                        value={source.speech_task ?? "transcribe"}
                        onChange={(e) =>
                          onChange({
                            speech_task: e.target
                              .value as Source["speech_task"],
                            speech_alignment: false,
                          })
                        }
                      >
                        <option value="transcribe">
                          Transcribe in source language
                        </option>
                        <option value="translate">Translate to English</option>
                      </select>
                    </label>
                  )}
              </div>
            );
          })}
      </div>
    </fieldset>
  );
}
