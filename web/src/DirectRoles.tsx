import { useKhipu } from "./KhipuContext";
import { ModelChoice, Providers, useHarnesses } from "./HarnessControls";
import {
  changeRole,
  directProblem,
  directRoles,
  grantText,
  roleLabel,
} from "./harness";
import { externalFor, type Options } from "./khipuSettings";

type Props = { options: Options; update: (o: Options) => void };
export function DirectGrant({ options: o, update }: Props) {
  if (!directRoles(o).length) return null;
  const access = externalFor(o.source, o.source).external;
  const checked = !!(
    access?.text &&
    access.memory &&
    access.speech &&
    (!o.decision_harness || o.decision.allow_external_text)
  );
  return (
    <div className="h-band">
      <p>
        <strong>{o.source.label}</strong> · {directRoles(o).join(" / ")}
      </p>
      {o.source.ref && o.source.kind !== "cosmic" ? (
        <label className="h-check">
          <input
            type="checkbox"
            checked={checked}
            onChange={(e) => update(grantText(o, e.target.checked))}
          />
          Allow these stages to send questions, listening text, memory and
          possible speech content for this source and its re-listenings.
          Providers may retain text.
        </label>
      ) : (
        <p>Choose a source eligible for external processing in Quick Setup.</p>
      )}
      <small>
        {o.source.allow_external_audio
          ? "Audio permission is also enabled separately."
          : "These stages send no audio."}{" "}
        Khipu checks each proposed move. A direct failure stops the stage.
      </small>
      {directProblem(o) && <p className="h-warning">{directProblem(o)}</p>}
    </div>
  );
}
export function RoleEditor({
  options: o,
  update,
  role,
  base,
}: Props & { role?: "reasoning" | "decision"; base?: Partial<Options> }) {
  const ctx = useHarnesses();
  if (!ctx?.allowances.length && !directRoles(o).length) return null;
  const r = o.reasoning_harness,
    d = o.decision_harness;
  return (
    <div className="h-band">
      <h4>
        {role === "reasoning"
          ? "Inquiry for new runs"
          : role === "decision"
            ? "Decision for new runs"
            : "Direct text stages"}
      </h4>
      {!Object.values(ctx?.catalogs ?? {}).some(Boolean) && (
        <small>
          Discover models to choose a direct stage. Oída settings stay separate.
        </small>
      )}
      {role !== "decision" && (
        <>
          <ModelChoice
            role="reasoning"
            label="Inquiry model"
            empty="Use Oída settings"
            selection={
              r ? { target: r, effort: o.reasoning_effort ?? "" } : null
            }
            change={(c) => update(changeRole(o, "reasoning", c, base))}
          />
          {r && (
            <div className="h-select">
              <label>
                Inquiry question
                <textarea
                  rows={2}
                  maxLength={1800}
                  value={o.question}
                  onChange={(e) => update({ ...o, question: e.target.value })}
                />
                <small>Leave out names, paths and links.</small>
              </label>
              <label>
                Inquiry context
                <select
                  value={o.reasoning_context}
                  onChange={(e) =>
                    update({
                      ...o,
                      reasoning_context: e.target.value as "record" | "memory",
                    })
                  }
                >
                  <option value="record">Current account</option>
                  <option value="memory">Related accounts</option>
                </select>
              </label>
              <small className="h-meta">
                {o.decision?.enabled
                  ? "Inquiry runs when the router selects a reasoning move."
                  : "One inquiry follows the configured listening passes."}
              </small>
            </div>
          )}
        </>
      )}
      {role !== "reasoning" && (
        <>
          <ModelChoice
            role="decision"
            label="Direct decision model"
            empty="Use Oída settings"
            selection={
              d ? { target: d, effort: o.decision_effort ?? "" } : null
            }
            change={(c) => update(changeRole(o, "decision", c, base))}
          />
          {d && (
            <div className="h-columns">
              {(
                [
                  ["deadline_seconds", "Deadline (s)", 5, 900],
                  ["max_output_tokens", "Output tokens", 64, 8192],
                  ["max_steps", "Steps", 1, 64],
                  ["max_relistens", "Re-listenings", 0, 16],
                ] as const
              ).map(([key, label, min, max]) => (
                <label key={key}>
                  {label}
                  <input
                    type="number"
                    min={min}
                    max={max}
                    value={o.decision.limits[key]}
                    onChange={(e) =>
                      update({
                        ...o,
                        decision: {
                          ...o.decision,
                          limits: {
                            ...o.decision.limits,
                            [key]: Number(e.target.value),
                          },
                        },
                      })
                    }
                  />
                </label>
              ))}
            </div>
          )}
        </>
      )}
      <DirectGrant options={o} update={update} />
    </div>
  );
}
export function RunRoles({
  role,
  settings = false,
}: {
  role?: "reasoning" | "decision";
  settings?: boolean;
}) {
  const { options, setOptions, ownerDefaults } = useKhipu();
  const ctx = useHarnesses();
  if (!settings && !ctx?.allowances.length && !directRoles(options).length)
    return null;
  return (
    <>
      <Providers settings={settings} />
      <RoleEditor
        options={options}
        update={setOptions}
        role={role}
        base={ownerDefaults}
      />
    </>
  );
}
export function StepRoles({ options, update }: Props) {
  const ctx = useHarnesses();
  if (!ctx?.allowances.length && !directRoles(options).length) return null;
  return (
    <>
      <StageSummary options={options} />
      <details className="h-band">
        <summary>Edit inquiry and decision</summary>
        <RoleEditor options={options} update={update} />
      </details>
    </>
  );
}
export function StageSummary({ options: o }: { options: Partial<Options> }) {
  const roles = directRoles(o);
  if (!roles.length) return null;
  return (
    <div className="h-meta">
      {roles.map((r) => (
        <span key={r}>{r}</span>
      ))}
      <span>
        External text ·{" "}
        {o.source?.external?.text &&
        o.source.external.speech &&
        o.source.external.memory
          ? "source permission set"
          : "permission needed"}
      </span>
    </div>
  );
}
export function ReviewSteps({ steps }: { steps: Options[] }) {
  return (
    <div className="h-band">
      {steps.map((o, i) =>
        directRoles(o).length ? (
          <div className="h-line" key={i}>
            <div>
              <strong>{o.source?.label || "Source unavailable"}</strong> ·{" "}
              {o.source?.kind}
              {o.reasoning_harness && (
                <p>
                  Inquiry · {roleLabel(o.reasoning_harness, o.reasoning_effort)}{" "}
                  · {o.reasoning_context} · {o.question}
                </p>
              )}
              {o.decision_harness && (
                <p>
                  Decision · {roleLabel(o.decision_harness, o.decision_effort)}{" "}
                  · up to {o.decision?.limits?.max_steps ?? "–"} steps,{" "}
                  {o.decision?.limits?.max_relistens ?? "–"} re-listenings
                </p>
              )}
              {o.source?.allow_external_audio && (
                <p className="h-warning">External audio separately enabled</p>
              )}
            </div>
          </div>
        ) : null,
      )}
    </div>
  );
}
