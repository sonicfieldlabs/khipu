import { useEffect, useState } from "react";
import { PageHead } from "./ui";
import { trainApi, useTrain } from "./train/useTrain";
import { label, trainUrl, viewOf, views } from "./train/state";
import type { TrainRecord } from "./train/types";

type Pending = { path: string; body: unknown; key: string };
const budget = { turns: 8, calls: 4, seconds: 120, bytes: 1048576 };
const dimensions = [
  "technical_correctness",
  "evidential_grounding",
  "conceptual_fidelity",
  "artistic_usefulness",
];
const operations = [
  "accept",
  "correct",
  "prefer_a",
  "both",
  "neither",
  "not_comparable",
  "insufficient",
  "evaluate_result",
];

export default function TrainPage({ route }: { route: string }) {
  const view = viewOf(route);
  const [revision, setRevision] = useState(0);
  const read = useTrain(revision);
  const data = read.value;
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState<Pending | null>(null);
  const [resultId, setResultId] = useState("");
  const [selected, setSelected] = useState<string[]>([]);
  const [recordSelected, setRecordSelected] = useState<string[]>([]);
  const [brief, setBrief] = useState("");
  const [text, setText] = useState("");
  const [language, setLanguage] = useState("en");
  const [ideaType, setIdeaType] = useState("question");
  const [family, setFamily] = useState("");
  const [rights, setRights] = useState("");
  const [source, setSource] = useState("");
  const [reserved, setReserved] = useState(false);
  const [recipe, setRecipe] = useState("l1");
  const [effect, setEffect] = useState("identity");
  const [seconds, setSeconds] = useState(3);
  const [target, setTarget] = useState("");
  const [otherTarget, setOtherTarget] = useState("");
  const [dimension, setDimension] = useState(dimensions[0]);
  const [operation, setOperation] = useState(operations[0]);
  const [track, setTrack] = useState("h_decision");
  const ready = data?.status.storage.state === "ready";
  const records = data?.records ?? [];
  const sessions = records.filter((r) => r.kind === "session");
  const result = records.find((r) => r.id === resultId);
  const session =
    result?.kind === "session"
      ? sessions.find((r) => r.body.logical_id === result.body.logical_id)
      : sessions[0];
  const act = async (path: string, body: unknown, retry?: Pending) => {
    const attempt = retry ?? { path, body, key: crypto.randomUUID() };
    setPending(attempt);
    setBusy(true);
    setError("");
    try {
      const row = await trainApi<TrainRecord>(attempt.path, {
        body: attempt.body,
        idempotencyKey: attempt.key,
      });
      setResultId(row.id);
      setPending(null);
      setRevision((n) => n + 1);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Train action failed");
    } finally {
      setBusy(false);
    }
  };
  const checkbox = (id: string) =>
    setSelected((s) =>
      s.includes(id) ? s.filter((x) => x !== id) : [...s, id],
    );
  const disabled = !ready || busy;
  const attempts = [
    ...records.filter((r) => r.kind === "cycle-attempt"),
    ...(data?.status.recovery ?? [])
      .filter((r) => !records.some((record) => record.id === r.id))
      .map(
        (r) =>
          ({
            ...r,
            body: {},
            sources: [],
            parents: [],
            created_at: "",
          }) as TrainRecord,
      ),
  ];
  const running = attempts.some((r) => r.status === "running");
  useEffect(() => {
    // A running cycle settles within its deadline; read again until it does.
    if (!running) return;
    const timer = window.setTimeout(() => setRevision((n) => n + 1), 1000);
    return () => window.clearTimeout(timer);
  }, [running, revision]);
  return (
    <main id="main" className="train-page">
      <PageHead
        title="Train"
        sub="Local exploration · ideas · procedural data · private previews"
      />
      <nav className="train-tabs" aria-label="Train views">
        {views.map((v) => (
          <a
            key={v}
            href={trainUrl(v)}
            aria-current={v === view ? "page" : undefined}
          >
            {label(v)}
          </a>
        ))}
      </nav>
      {read.loading && !data && <p role="status">Reading Train’s workspace…</p>}
      {read.error && <p role="alert">{read.error.message}</p>}
      {data && !ready && (
        <p className="train-caution" role="status">
          {data.status.storage.reason}. Corpus metadata remains available;
          private records need the unlocked Train volume.
        </p>
      )}
      <p className="train-limit">
        V1 preparation · no weight training · no model evaluation · no schedules
      </p>
      {error && <p role="alert">{error}</p>}
      {pending && error && (
        <button
          disabled={busy}
          onClick={() => void act(pending.path, pending.body, pending)}
        >
          Retry the same action
        </button>
      )}
      {view === "corpus" && (
        <section aria-labelledby="train-corpus">
          <h2 id="train-corpus">Corpus</h2>
          <p>
            {data?.corpus.total ?? "…"} visible receipts ·{" "}
            {data?.corpus.source_families ?? 0} declared families · coverage{" "}
            {data?.corpus.coverage.state ?? "pending"}
          </p>
          <div
            className="train-table-scroll"
            role="region"
            aria-label="Corpus receipts"
            tabIndex={0}
          >
            <table>
              <thead>
                <tr>
                  <th>Select</th>
                  <th>Source</th>
                  <th>Family</th>
                  <th>Exposure</th>
                  <th>Future use</th>
                </tr>
              </thead>
              <tbody>
                {data?.corpus.rows.map((r) => (
                  <tr key={r.key}>
                    <td>
                      <input
                        type="checkbox"
                        aria-label={`Select ${r.key.slice(0, 12)}`}
                        checked={selected.includes(r.key)}
                        onChange={() => checkbox(r.key)}
                      />
                    </td>
                    <td>
                      <button onClick={() => setSource(r.key)}>
                        {r.source} · {r.kind}
                      </button>
                      <small>
                        {r.key.slice(0, 12)} · {r.status}
                      </small>
                    </td>
                    <td>{r.family ?? "Unassigned"}</td>
                    <td>{label(r.exposure)}</td>
                    <td>{label(r.future_use)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {data?.corpus.total === 0 && (
            <p>
              No visible retained receipts. Missing stores and withheld evidence
              remain distinct from an empty completed cohort.
            </p>
          )}
          <h3>Declare exploration scope</h3>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void act("/sources", {
                key: source,
                family,
                parents: [],
                split: reserved ? "reserved" : "development",
                explore_allowed: !reserved,
                copy_allowed: !reserved,
                rights_basis: rights,
                expires_at: null,
                restricted: false,
                origin: "unknown",
                audio_path: null,
                audio_sha256: null,
              });
            }}
          >
            <label>
              Receipt key
              <input
                value={source}
                onChange={(e) => setSource(e.target.value)}
                required
                pattern="[a-f0-9]{64}"
              />
            </label>
            <label>
              Source family
              <input
                value={family}
                onChange={(e) => setFamily(e.target.value)}
                required
                pattern="[a-z0-9][a-z0-9_-]{0,63}"
              />
            </label>
            <label>
              Permission basis
              <textarea
                value={rights}
                onChange={(e) => setRights(e.target.value)}
                maxLength={2000}
                required
              />
            </label>
            <label className="train-check">
              <input
                type="checkbox"
                checked={reserved}
                onChange={(e) => setReserved(e.target.checked)}
              />
              Reserve this source from exploration
            </label>
            <button disabled={disabled}>Save source declaration</button>
            <small>
              Only declare permissions you hold. Every future training use
              remains unassessed.
            </small>
          </form>
          <a href="/history">Open owner evidence in History</a>
        </section>
      )}
      {view === "explore" && (
        <section aria-labelledby="train-explore">
          <h2 id="train-explore">Explore</h2>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void act("/sessions", {
                brief,
                sources: selected,
                agent: "local_structured",
                language,
                budget,
                stop_rule: "budget_or_no_new_evidence",
              });
            }}
          >
            <label>
              Session brief
              <textarea
                value={brief}
                onChange={(e) => setBrief(e.target.value)}
                maxLength={4000}
                required
              />
            </label>
            <label>
              Language
              <select
                value={language}
                onChange={(e) => setLanguage(e.target.value)}
              >
                <option value="en">English</option>
                <option value="es">Español</option>
              </select>
            </label>
            <p>
              {selected.length} selected source references · 8 turns · 120
              seconds · 1 MiB dialog · 0 neural calls
            </p>
            <button disabled={disabled}>Start metadata session</button>
          </form>
          <ul className="train-roles">
            {data?.status.roles.map((r) => (
              <li key={r.id}>
                <strong>{r.id}</strong> ·{" "}
                {r.available ? "available" : "unavailable"}
                <small>{r.reason}</small>
              </li>
            ))}
          </ul>
          {session && ready && (
            <>
              <h3>{session.body.brief}</h3>
              <p>
                {session.body.state} · {session.body.used_turns} /{" "}
                {session.body.budget.turns} turns · {session.body.dialog_bytes}{" "}
                dialog bytes
                {session.body.stop_reason &&
                  ` · ${label(session.body.stop_reason)}`}
              </p>
              <ol className="train-transcript">
                {session.body.turns.map((turn: any, i: number) => (
                  <li key={i}>
                    <strong>
                      {turn.author} · {turn.ladder}
                    </strong>
                    <p>{turn.text}</p>
                    <small>{turn.evidence.length} evidence references</small>
                  </li>
                ))}
              </ol>
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  void act(`/sessions/${session.id}/turn`, { text });
                }}
              >
                <label>
                  Dialog
                  <textarea
                    value={text}
                    onChange={(e) => setText(e.target.value)}
                    maxLength={4000}
                    required
                  />
                </label>
                <button disabled={disabled}>Send turn</button>
              </form>
              <div className="train-actions">
                <button
                  disabled={disabled}
                  onClick={() => void act(`/sessions/${session.id}/cancel`, {})}
                >
                  Cancel session
                </button>
                <button
                  disabled={disabled}
                  onClick={() => void act(`/sessions/${session.id}/resume`, {})}
                >
                  Resume remaining budget
                </button>
              </div>
            </>
          )}
        </section>
      )}
      {view === "ideas" && (
        <section>
          <h2>Ideas</h2>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void act("/ideas", {
                type: ideaType,
                text,
                sources: selected,
                author: "human",
                status: "draft",
                supersedes: null,
              });
            }}
          >
            <label>
              Type
              <select
                value={ideaType}
                onChange={(e) => setIdeaType(e.target.value)}
              >
                {[
                  "question",
                  "hypothesis",
                  "experiment",
                  "relation",
                  "critique",
                  "creative",
                ].map((t) => (
                  <option key={t}>{t}</option>
                ))}
              </select>
            </label>
            <label>
              Idea
              <textarea
                value={text}
                onChange={(e) => setText(e.target.value)}
                maxLength={4000}
                required
              />
            </label>
            <button disabled={disabled}>Save draft idea</button>
          </form>
          {records
            .filter((r) => r.kind === "idea")
            .map((r) => (
              <article className="train-row" key={r.id}>
                <h3>
                  {label(r.body.type)} · {r.body.status}
                </h3>
                <p>{r.body.text}</p>
                <small>
                  {r.body.author} · {r.sources.length} source references
                </small>
                <div className="train-actions">
                  {["kept", "discarded", "promoted"].map((status) => (
                    <button
                      key={status}
                      disabled={disabled}
                      onClick={() =>
                        void act("/ideas", {
                          ...r.body,
                          status,
                          supersedes: r.id,
                        })
                      }
                    >
                      {label(status)}
                    </button>
                  ))}
                </div>
                <details>
                  <summary>Revise idea</summary>
                  <form
                    onSubmit={(e) => {
                      e.preventDefault();
                      const replacement = new FormData(e.currentTarget).get(
                        "replacement",
                      );
                      void act("/ideas", {
                        ...r.body,
                        text: String(replacement),
                        status: "revised",
                        supersedes: r.id,
                      });
                    }}
                  >
                    <label>
                      Revision for {r.id.slice(0, 12)}
                      <textarea
                        name="replacement"
                        defaultValue={r.body.text}
                        required
                        maxLength={4000}
                      />
                    </label>
                    <button disabled={disabled}>Save revision</button>
                  </form>
                </details>
              </article>
            ))}
          <small>
            Promotion retains a proposal; start its recipe separately.
          </small>
        </section>
      )}
      {view === "cycles" && (
        <section>
          <h2>Cycles</h2>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void act("/recipes", {
                recipe,
                source,
                effect,
                cutoff_hz: 1000,
                modulation_hz: 4,
                depth: 0.5,
                seconds,
                budget,
              });
            }}
          >
            <label>
              Recipe
              <select
                value={recipe}
                onChange={(e) => setRecipe(e.target.value)}
              >
                {data?.status.recipes.map((r) => (
                  <option value={r.id} key={r.id}>
                    {r.id.toUpperCase()} · {r.name} ·{" "}
                    {r.available ? "procedural step" : "unavailable"}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Approved retained audio source
              <input
                value={source}
                onChange={(e) => setSource(e.target.value)}
                pattern="[a-f0-9]{64}"
                required
              />
            </label>
            <label>
              Effect
              <select
                value={effect}
                onChange={(e) => setEffect(e.target.value)}
              >
                {["identity", "lowpass", "amplitude_modulation"].map((e) => (
                  <option key={e}>{e}</option>
                ))}
              </select>
            </label>
            <label>
              Excerpt seconds
              <input
                type="number"
                min={2}
                max={10}
                step={0.5}
                value={seconds}
                onChange={(e) => setSeconds(Number(e.target.value))}
              />
            </label>
            <button disabled={disabled}>Freeze recipe</button>
            <small>
              Start explicitly after freezing. Neural listening remains
              unavailable.
            </small>
          </form>
          {data?.status.recipes.map((r) => (
            <p key={r.id}>
              {r.id.toUpperCase()} · {r.reason}
            </p>
          ))}
          {records
            .filter((r) => r.kind === "cycle-recipe")
            .map((r) => (
              <article className="train-row" key={r.id}>
                <p>
                  {r.body.recipe.toUpperCase()} · {r.body.effect} ·{" "}
                  {r.body.seconds} seconds
                </p>
                <button
                  disabled={disabled}
                  onClick={() => void act(`/recipes/${r.id}/start`, {})}
                >
                  Start frozen recipe
                </button>
              </article>
            ))}
          {attempts.map((r) => (
            <article className="train-row" key={r.id}>
              <strong>Attempt · {r.status}</strong>
              <p>
                {r.content_state === "withheld"
                  ? "Source content is withheld. Cancellation and reconciliation remain available; nothing is replayed."
                  : r.status === "running"
                    ? r.cancel_requested
                      ? "Cancellation requested; stopping."
                      : `Runs until ${new Date(r.body.deadline_at).toLocaleTimeString()} at the latest.`
                    : r.status === "interrupted"
                      ? "Interrupted before a terminal record. Nothing is replayed; reconcile it to record what happened."
                      : "Settled; its receipt is below."}
                {r.body.retry_of
                  ? " A new attempt after an unfinished one."
                  : ""}
              </p>
              {r.status === "running" && (
                <button
                  disabled={busy || r.cancel_requested}
                  onClick={() => void act(`/attempts/${r.id}/cancel`, {})}
                >
                  Cancel cycle
                </button>
              )}
              {r.status === "interrupted" && (
                <button
                  disabled={disabled}
                  onClick={() => void act(`/attempts/${r.id}/reconcile`, {})}
                >
                  Reconcile
                </button>
              )}
            </article>
          ))}
          {records
            .filter((r) => r.kind === "cycle-receipt")
            .map((r) => (
              <article className="train-row" key={r.id}>
                <strong>{r.body.state}</strong>
                <p>{r.body.reason}</p>
                <small>
                  {r.body.written_bytes} bytes · {r.body.physical_model_calls}{" "}
                  neural calls
                </small>
              </article>
            ))}
          <a href="/monitor">Open Monitor</a>
        </section>
      )}
      {view === "review" && (
        <section>
          <h2>Review</h2>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void act("/reviews", {
                target,
                other_target: otherTarget || null,
                dimension,
                operation,
                rationale: text,
                replacement: operation === "correct" ? brief : null,
                reviewer_kind: "human",
                outcome_visibility: "retrospective",
                prior_outcome_exposure: "yes",
                rubric: "four-dimensions/v1",
              });
            }}
          >
            <label>
              Idea or tie
              <select
                value={target}
                onChange={(e) => setTarget(e.target.value)}
                required
              >
                <option value="">Choose an item</option>
                {records
                  .filter((r) => ["idea", "tie"].includes(r.kind))
                  .map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.kind} · {r.id.slice(0, 12)}
                    </option>
                  ))}
              </select>
            </label>
            {["prefer_a", "both", "neither", "not_comparable"].includes(
              operation,
            ) && (
              <label>
                Second item
                <select
                  value={otherTarget}
                  onChange={(e) => setOtherTarget(e.target.value)}
                  required
                >
                  <option value="">Choose a compatible item</option>
                  {records
                    .filter(
                      (r) =>
                        ["idea", "tie"].includes(r.kind) && r.id !== target,
                    )
                    .map((r) => (
                      <option key={r.id} value={r.id}>
                        {r.kind} · {r.id.slice(0, 12)}
                      </option>
                    ))}
                </select>
              </label>
            )}
            <label>
              Dimension
              <select
                value={dimension}
                onChange={(e) => setDimension(e.target.value)}
              >
                {dimensions.map((d) => (
                  <option key={d} value={d}>
                    {label(d)}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Operation
              <select
                value={operation}
                onChange={(e) => setOperation(e.target.value)}
              >
                {operations.map((o) => (
                  <option key={o} value={o}>
                    {label(o)}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Rationale
              <textarea
                value={text}
                onChange={(e) => setText(e.target.value)}
                required
                maxLength={4000}
              />
            </label>
            {operation === "correct" && (
              <label>
                Reviewed replacement
                <textarea
                  value={brief}
                  onChange={(e) => setBrief(e.target.value)}
                  required
                  maxLength={4000}
                />
              </label>
            )}
            <p>
              This view shows outcomes. Reviews are recorded as retrospective.
            </p>
            <button disabled={disabled}>Record human review</button>
          </form>
          {records
            .filter((r) => ["idea", "tie"].includes(r.kind))
            .map((r) => (
              <article className="train-row" key={r.id}>
                <h3>
                  {r.kind} · {r.id.slice(0, 12)}
                </h3>
                {r.kind === "idea" ? (
                  <p>{r.body.text}</p>
                ) : (
                  <>
                    <p>
                      {r.body.support} · {r.body.origin}
                    </p>
                    <audio
                      controls
                      preload="none"
                      src={`/api/owner/train/audio/${r.id}.wav`}
                    />
                  </>
                )}
              </article>
            ))}
        </section>
      )}
      {view === "library" && (
        <section>
          <h2>Library</h2>
          <label>
            Future track
            <select value={track} onChange={(e) => setTrack(e.target.value)}>
              {["g_caption", "o_task", "h_decision"].map((t) => (
                <option key={t} value={t}>
                  {label(t)}
                </option>
              ))}
            </select>
          </label>
          <button
            disabled={disabled}
            onClick={() =>
              void act("/previews", {
                track,
                selected: recordSelected,
                is_release: false,
              })
            }
          >
            Compile private preview
          </button>
          <p>
            Only reviewed, permitted items enter a preview. Previews remain
            non-trainable.
          </p>
          {records.map((r) => (
            <article className="train-row" key={r.id}>
              <label className="train-check">
                <input
                  type="checkbox"
                  checked={recordSelected.includes(r.id)}
                  onChange={() =>
                    setRecordSelected((s) =>
                      s.includes(r.id)
                        ? s.filter((id) => id !== r.id)
                        : [...s, r.id],
                    )
                  }
                />
                {label(r.kind)} · {r.id.slice(0, 12)}
              </label>
              <small>
                {r.sources.length} sources · {r.parents.length} parents ·{" "}
                {r.created_at}
              </small>
              {r.kind === "export-preview" && (
                <p>
                  {r.body.rows.length} included · {r.body.excluded} excluded ·{" "}
                  {r.body.gaps.join("; ")}
                </p>
              )}
            </article>
          ))}
        </section>
      )}
      {!data && !read.loading && (
        <p>Train evidence is currently unavailable.</p>
      )}
      <details>
        <summary>About Train</summary>
        <p>
          Train keeps provenance, exposure and four review dimensions for future
          research. Metadata sessions are deterministic reference records. hmm-0
          reasons through records; its Train route is awaiting qualification.
          Source permissions are checked again when records, audio and previews
          are opened.
        </p>
      </details>
    </main>
  );
}
