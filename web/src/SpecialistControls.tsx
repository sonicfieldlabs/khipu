import type { SpecialistTask, SpecialistDeployment } from "./catalog";
import type { Source } from "./khipuSettings";

export function activeDeployment(source: Source, task: SpecialistTask) {
  const pin = source.specialist_deployments?.[task.id];
  const id = typeof pin === "string" ? pin : pin?.deployment_id;
  return task.deployments?.find((d) => (id ? d.id === id : d.default));
}

export function DeploymentDetail({ row: d }: { row: SpecialistDeployment }) {
  return (
    <small className="break">
      {[
        d.simulated
          ? "Simulated"
          : d.validated
            ? "Validated"
            : d.available
              ? "Available"
              : "Unavailable",
        d.detail,
        d.revision && "revision " + d.revision.slice(0, 12),
        d.measured_peak_memory_mib && d.measured_peak_memory_mib + " MiB peak",
        d.max_input_seconds && d.max_input_seconds + " s maximum",
        d.profile?.commercial_ok === false
          ? "Noncommercial research only"
          : d.license_review,
      ]
        .filter(Boolean)
        .join(" · ")}
    </small>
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
  const selected = source.specialist_tasks ?? [];
  if (!tasks.length && !selected.length) return null;
  const unavailable = tasks.filter((t) => !t.available);
  const deployments = selected.map((id) => {
    const task = tasks.find((t) => t.id === id);
    return task && activeDeployment(source, task);
  });
  const peaks = deployments.flatMap((d) =>
    d?.measured_peak_memory_mib ? [d.measured_peak_memory_mib] : [],
  );
  const overLimit = deployments.some(
    (d) =>
      d?.max_input_seconds &&
      source.seconds &&
      source.seconds > d.max_input_seconds,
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
                {t.detail || "No eligible deployment reported"}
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
                  !checked && (!t.available || selected.length >= limit)
                }
                onChange={(e) =>
                  choose(
                    t.id,
                    e.target.checked,
                    t.deployments?.find((d) => d.default && d.available) ??
                      t.deployments?.find((d) => d.available),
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
            Remove unavailable {id}
          </button>
        ))}
      <div className="specialist-deployments">
        {tasks
          .filter((t) => selected.includes(t.id) && t.deployments?.length)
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
                        Choose a deployment
                      </option>
                    )}
                    {t.deployments?.map((d) => (
                      <option key={d.id} value={d.id} disabled={!d.available}>
                        {d.id}
                        {d.default ? " · default" : ""}
                        {d.available ? "" : " · unavailable"}
                      </option>
                    ))}
                  </select>
                </label>
                {current && <DeploymentDetail row={current} />}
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
