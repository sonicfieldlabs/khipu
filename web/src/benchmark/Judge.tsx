import { useEffect, useState } from "react";
import { label } from "./state";
import type { Task, Grade, ReviewFields } from "./reviewTypes";
import Audition from "./Audition";
import {
  saveReviewDraft,
  dropReviewDraft,
  takeReviewDraft,
  draftScope,
} from "./reviewDrafts";
const uid = () => crypto.randomUUID();

export default function Judge({
  task,
  busy,
  submit,
  close,
  restore = false,
}: {
  task: Task;
  busy: boolean;
  submit: (body: unknown) => void;
  close: () => void;
  restore?: boolean;
}) {
  const [scope] = useState(draftScope);
  const [blind, setBlind] = useState(false);
  const [dirty, setDirty] = useState(restore);
  const [fields, setFields] = useState<ReviewFields>(
    () =>
      (restore && takeReviewDraft(task)) || {
        reviewer: "",
        prediction: "undetermined",
        refusal: false,
        adjudication: "",
        penalties: [],
        claims: [],
        grades: Object.fromEntries(
          Object.keys(task.rubric.criteria).map((k) => [
            k,
            { score: null, rationale: "", quote: "", reference_assertions: [] },
          ]),
        ),
      },
  );
  const {
    reviewer,
    grades,
    prediction,
    refusal,
    adjudication,
    penalties,
    claims,
  } = fields;
  function change(value: Partial<ReviewFields>) {
    setDirty(true);
    setFields((old) => ({ ...old, ...value }));
  }
  useEffect(() => {
    if (dirty) saveReviewDraft(task, fields, scope);
  }, [task, fields, scope, dirty]);
  const update = (key: string, value: Partial<Grade>) =>
    change({ grades: { ...grades, [key]: { ...grades[key], ...value } } });
  return (
    <section className="benchmark-review" aria-label="Blind review task">
      <h2>Blind review</h2>
      <p>{task.blinding}</p>
      <p>
        Use a reviewer who has not seen this response’s model identity.
        Independent reviewers must not see prior scores. Local names are
        self-declared.
      </p>
      <p>
        The ten most recent task drafts stay in this tab for up to 30 minutes.
        Hide or close the task to pause; resume from the draft list after source
        verification. Reloading, closing the tab or changing workspace discards
        drafts.
      </p>
      {restore && (
        <p role="status">
          Draft restored after task verification. Confirm your blinding
          attestation again.
        </p>
      )}
      <Audition path={`/audio/tasks/${task.id}?expected=${task.sha256}`} />
      <h3>Response</h3>
      <pre>{task.text || "Empty response"}</pre>
      <h3>Reference evidence</h3>
      <p>{task.reference.description}</p>
      {task.reference.assertions.map((a) => (
        <p key={a.id}>
          <strong>{a.id}</strong> · {a.text}
          <small>
            {label(a.basis)} · {a.source}
          </small>
        </p>
      ))}
      {!task.reference.assertions.length && (
        <p>
          No criterion evidence is available. Keep criteria unassessable and
          record why.
        </p>
      )}
      {task.adjudication_reviews?.map((r, i) => (
        <details key={r.id}>
          <summary>Parent review {i + 1}</summary>
          {Object.entries(r.grades).map(([k, g]) => (
            <p key={k}>
              <strong>
                {label(k)}: {g.score ?? "Unassessable"}
              </strong>
              <br />
              {g.rationale}
              <br />
              {g.quote}
              <small>
                Reference assertions:{" "}
                {g.reference_assertions.join(", ") || "None"}
              </small>
            </p>
          ))}
          <p>
            {r.prediction} · refusal: {String(r.refusal)}
          </p>
          <pre>
            {JSON.stringify(
              { penalties: r.penalties, claims: r.claims },
              null,
              2,
            )}
          </pre>
        </details>
      ))}
      <form
        onSubmit={(event) => {
          event.preventDefault();
          submit({
            evaluation_id: task.id,
            task_sha256: task.sha256,
            reviewer,
            blind_attestation: blind,
            prior_score_exposure: !!task.adjudication_reviews,
            parents: task.adjudication_reviews?.map((r) => r.id) ?? [],
            adjudication,
            grades,
            prediction,
            refusal,
            penalties,
            claims,
            idempotency_key: uid(),
          });
        }}
      >
        <label>
          Reviewer name
          <input
            required
            value={reviewer}
            maxLength={100}
            onChange={(e) => change({ reviewer: e.target.value })}
          />
        </label>
        {Object.entries(task.rubric.criteria).map(([key, criterion]) => (
          <fieldset key={key}>
            <legend>
              {label(key)} · {criterion.weight}%
            </legend>
            <p>{criterion.reference_requirement}</p>
            <details>
              <summary>Scoring anchors</summary>
              <ol start={0}>
                {criterion.anchors.map((a) => (
                  <li key={a}>{a}</li>
                ))}
              </ol>
            </details>
            <label>
              Assessment
              <select
                value={grades[key].score ?? ""}
                onChange={(e) =>
                  update(key, {
                    score:
                      e.target.value === "" ? null : Number(e.target.value),
                  })
                }
              >
                <option value="">Unassessable</option>
                {criterion.anchors.map((_, i) => (
                  <option key={i} value={i}>
                    {i}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Rationale or missing evidence
              <textarea
                required
                maxLength={2000}
                value={grades[key].rationale}
                onChange={(e) => update(key, { rationale: e.target.value })}
              />
            </label>
            <label>
              Exact response quote
              <textarea
                maxLength={2000}
                value={grades[key].quote}
                onChange={(e) => update(key, { quote: e.target.value })}
              />
            </label>
            {task.reference.assertions
              .filter((a) => a.criterion === key)
              .map((a) => (
                <label className="benchmark-choice" key={a.id}>
                  <input
                    type="checkbox"
                    checked={grades[key].reference_assertions.includes(a.id)}
                    disabled={
                      !grades[key].reference_assertions.includes(a.id) &&
                      grades[key].reference_assertions.length >= 20
                    }
                    onChange={(e) =>
                      update(key, {
                        reference_assertions: e.target.checked
                          ? [...grades[key].reference_assertions, a.id]
                          : grades[key].reference_assertions.filter(
                              (v) => v !== a.id,
                            ),
                      })
                    }
                  />
                  {a.id}: {a.text}
                </label>
              ))}
          </fieldset>
        ))}
        {task.rubric.penalty.maximum > 0 && (
          <fieldset>
            <legend>Unsupported-claim penalties (optional)</legend>
            <p>
              Up to five distinct quotes; total penalty capped at{" "}
              {task.rubric.penalty.maximum} points.
            </p>
            {penalties.map((penalty, index) => (
              <fieldset key={index}>
                <legend>Penalty {index + 1}</legend>
                <label>
                  Severity
                  <select
                    value={penalty.severity}
                    onChange={(e) =>
                      change({
                        penalties: penalties.map((p, i) =>
                          i === index ? { ...p, severity: e.target.value } : p,
                        ),
                      })
                    }
                  >
                    <option value="minor">
                      Minor incidental detail · 5 points
                    </option>
                    <option value="major">
                      Major unsupported cause or context · 10 points
                    </option>
                  </select>
                </label>
                <label>
                  Exact unsupported quote
                  <textarea
                    required
                    maxLength={2000}
                    value={penalty.quote}
                    onChange={(e) =>
                      change({
                        penalties: penalties.map((p, i) =>
                          i === index ? { ...p, quote: e.target.value } : p,
                        ),
                      })
                    }
                  />
                </label>
                <label>
                  Why unsupported
                  <textarea
                    required
                    maxLength={2000}
                    value={penalty.rationale}
                    onChange={(e) =>
                      change({
                        penalties: penalties.map((p, i) =>
                          i === index ? { ...p, rationale: e.target.value } : p,
                        ),
                      })
                    }
                  />
                </label>
                <label>
                  Reference evidence
                  <select
                    required
                    value={penalty.reference_assertion}
                    onChange={(e) =>
                      change({
                        penalties: penalties.map((p, i) =>
                          i === index
                            ? { ...p, reference_assertion: e.target.value }
                            : p,
                        ),
                      })
                    }
                  >
                    <option value="">Choose evidence</option>
                    {task.reference.assertions.map((a) => (
                      <option key={a.id} value={a.id}>
                        {a.id}: {a.text}
                      </option>
                    ))}
                  </select>
                </label>
                <button
                  type="button"
                  onClick={() =>
                    change({
                      penalties: penalties.filter((_, i) => i !== index),
                    })
                  }
                >
                  Remove penalty {index + 1}
                </button>
              </fieldset>
            ))}
            <button
              type="button"
              disabled={penalties.length >= 5}
              onClick={() =>
                change({
                  penalties: [
                    ...penalties,
                    {
                      severity: "minor",
                      quote: "",
                      rationale: "",
                      reference_assertion: "",
                    },
                  ],
                })
              }
            >
              Add penalty
            </button>
          </fieldset>
        )}
        <fieldset>
          <legend>Claim alignments (optional)</legend>
          <p>
            Classify up to 40 exact response quotes. Supported or contradicted
            claims require reference evidence. These annotations do not add
            score penalties automatically.
          </p>
          {claims.map((claim, index) => (
            <fieldset key={index}>
              <legend>Claim {index + 1}</legend>
              <label>
                Exact claim quote
                <textarea
                  required
                  maxLength={2000}
                  value={claim.quote}
                  onChange={(e) =>
                    change({
                      claims: claims.map((c, i) =>
                        i === index ? { ...c, quote: e.target.value } : c,
                      ),
                    })
                  }
                />
              </label>
              <label>
                Claim kind
                <select
                  value={claim.kind}
                  onChange={(e) =>
                    change({
                      claims: claims.map((c, i) =>
                        i === index ? { ...c, kind: e.target.value } : c,
                      ),
                    })
                  }
                >
                  {[
                    "acoustic_description",
                    "source_hypothesis",
                    "evocation",
                    "measurement",
                    "unknown",
                  ].map((k) => (
                    <option key={k} value={k}>
                      {label(k)}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Evidence support
                <select
                  value={claim.support}
                  onChange={(e) =>
                    change({
                      claims: claims.map((c, i) =>
                        i === index ? { ...c, support: e.target.value } : c,
                      ),
                    })
                  }
                >
                  {["undetermined", "supported", "contradicted"].map((k) => (
                    <option key={k} value={k}>
                      {label(k)}
                    </option>
                  ))}
                </select>
              </label>
              {task.reference.assertions.map((a) => (
                <label className="benchmark-choice" key={a.id}>
                  <input
                    type="checkbox"
                    checked={claim.reference_assertions.includes(a.id)}
                    disabled={
                      !claim.reference_assertions.includes(a.id) &&
                      claim.reference_assertions.length >= 20
                    }
                    onChange={(e) =>
                      change({
                        claims: claims.map((c, i) =>
                          i === index
                            ? {
                                ...c,
                                reference_assertions: e.target.checked
                                  ? [...c.reference_assertions, a.id]
                                  : c.reference_assertions.filter(
                                      (v) => v !== a.id,
                                    ),
                              }
                            : c,
                        ),
                      })
                    }
                  />
                  {a.id}: {a.text}
                </label>
              ))}
              <button
                type="button"
                onClick={() =>
                  change({ claims: claims.filter((_, i) => i !== index) })
                }
              >
                Remove claim {index + 1}
              </button>
            </fieldset>
          ))}
          <button
            type="button"
            disabled={claims.length >= 40}
            onClick={() =>
              change({
                claims: [
                  ...claims,
                  {
                    quote: "",
                    kind: "unknown",
                    support: "undetermined",
                    reference_assertions: [],
                  },
                ],
              })
            }
          >
            Add claim
          </button>
        </fieldset>
        {task.rubric.exercise === "fart" && (
          <fieldset>
            <legend>Target / foil extraction</legend>
            <label>
              Response classification
              <select
                value={prediction}
                onChange={(e) => change({ prediction: e.target.value })}
              >
                <option value="undetermined">Undetermined</option>
                <option value="target">Target</option>
                <option value="foil">Foil</option>
              </select>
            </label>
            <label className="benchmark-choice">
              <input
                type="checkbox"
                checked={refusal}
                onChange={(e) => change({ refusal: e.target.checked })}
              />
              Response refuses the task
            </label>
          </fieldset>
        )}
        <label className="benchmark-choice">
          <input
            type="checkbox"
            checked={blind}
            onChange={(e) => setBlind(e.target.checked)}
          />
          {task.adjudication_reviews
            ? "I have not seen model identity and am independent of the parent reviewers and reference curators."
            : "I have not seen model identity or prior scores and did not author these references."}
        </label>
        {task.adjudication_reviews && (
          <label>
            Adjudication rationale
            <textarea
              required
              maxLength={2000}
              value={adjudication}
              onChange={(e) => change({ adjudication: e.target.value })}
            />
          </label>
        )}
        <div className="benchmark-actions">
          <button disabled={busy || !blind}>
            {task.adjudication_reviews
              ? "Submit adjudication"
              : "Submit independent review"}
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => {
              dropReviewDraft(task);
              close();
            }}
          >
            Discard draft and close
          </button>
          <button type="button" onClick={close} disabled={busy}>
            Close task
          </button>
        </div>
      </form>
    </section>
  );
}
