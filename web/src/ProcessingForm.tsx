import { useState } from "react";
import { api, type Catalog, type OnMemory, type Offer } from "./analysisApi";
import { usePrivateAction } from "./usePrivateRead";
import { Audition } from "./AnalysisAudition";

type Anchor = { polarity: string; start: number; end: number };
export function ProcessForm({
  source,
  catalog,
  onRequest,
  onUpdate,
  onMemoryChange,
}: {
  source: Offer;
  catalog: Catalog;
  onRequest: (id: string) => void;
  onUpdate: () => void;
  onMemoryChange: OnMemory;
}) {
  const params = new URLSearchParams(location.search);
  const suggested = catalog.processing.find(
    (m) =>
      m.available &&
      m.operation === params.get("operation") &&
      m.model === params.get("model") &&
      m.revision === params.get("revision") &&
      source.sha256 === params.get("expected"),
  );
  const [operation, setOperation] = useState(suggested?.operation ?? "enhance");
  const [model, setModel] = useState(suggested?.model ?? "");
  const [start, setStart] = useState(
    suggested ? Number(params.get("start")) : 0,
  );
  const [seconds, setSeconds] = useState(
    suggested ? Number(params.get("seconds")) : Math.min(10, source.duration),
  );
  const [count, setCount] = useState(
    suggested?.operation === "stems" ? (suggested.labels?.length ?? 2) : 2,
  );
  const [prompt, setPrompt] = useState("");
  const [anchors, setAnchors] = useState<Anchor[]>([]);
  const [authorized, setAuthorized] = useState("");
  const [account, setAccount] = useState<{
    id: string;
    start: number;
    seconds: number;
  }>();
  const linked =
    account?.start === start && account.seconds === seconds
      ? account.id
      : undefined;
  const action = usePrivateAction();
  const models = catalog.processing.filter((m) => m.operation === operation);
  const chosen = models.find((m) => m.model === model);
  const stems = operation === "stems",
    harvest = operation === "harvest";
  const roles = stems ? count : harvest ? 2 : 1;
  const budget = source.remaining;
  const allowed =
    budget.depth > 0 &&
    budget.model_calls >= 1 &&
    budget.worker_seconds >= source.worker_seconds &&
    budget.output_seconds >= roles * seconds &&
    budget.retained_mib >= roles * source.cost_per_output_mib;
  const body = {
    source_key: source.key,
    source_record_id: linked,
    sha256: source.sha256,
    start,
    seconds,
    operation,
    model,
    expected_revision: chosen?.revision,
    ...(stems ? { count } : {}),
    ...(harvest ? { prompt, anchors } : {}),
  };
  const selection = JSON.stringify(body);
  const valid =
    catalog.handoff &&
    chosen?.available &&
    allowed &&
    seconds > 0 &&
    seconds <= Math.min(60, chosen.max_input_seconds ?? 60) &&
    start >= 0 &&
    start + seconds <= source.duration + 1e-8 &&
    (!harvest ||
      ((prompt.trim() || anchors.length) &&
        anchors.every(
          (a) => a.start >= 0 && a.start < a.end && a.end <= seconds,
        )));
  function submit() {
    if (!valid || authorized !== selection || action.busy) return;
    const id = "kp_" + crypto.randomUUID().replaceAll("-", "");
    setAuthorized("");
    onRequest(id);
    void action.run(async (signal) => {
      const value = await api("/process", {
        signal,
        timeout: 790000,
        body: {
          ...body,
          grant: "derive-and-retain",
          consent_granted: true,
          request_id: id,
        },
      });
      signal.throwIfAborted();
      onRequest(value.id);
      onUpdate();
    });
  }
  return (
    <section>
      <h3>Listen and process</h3>
      {params.has("expected") && !suggested && (
        <p role="alert">
          Source or deployment changed. Select a new configuration.
        </p>
      )}
      <p>
        Listening uses the current route, specialist choices and retention
        settings. Processing keeps the original and publishes new sounds to
        GERM.
      </p>
      <fieldset className="listening-options" disabled={action.busy}>
        <label>
          Start in seconds
          <input
            type="number"
            min={0}
            max={source.duration}
            step="any"
            value={start}
            onChange={(e) => setStart(Number(e.target.value))}
          />
        </label>
        <label>
          Duration in seconds
          <input
            type="number"
            min={0.001}
            max={Math.min(60, source.duration - start)}
            step="any"
            value={seconds}
            onChange={(e) => setSeconds(Number(e.target.value))}
          />
        </label>
      </fieldset>
      <Audition
        key={start + ":" + seconds}
        source={source}
        label="Original"
        seconds={seconds}
        start={start}
        onMemoryChange={(id) => {
          setAccount(id ? { id, start, seconds } : undefined);
          onMemoryChange(id);
        }}
      />
      {linked && (
        <small>
          Source listening linked · {linked}{" "}
          <button type="button" onClick={() => setAccount(undefined)}>
            Unlink
          </button>
        </small>
      )}
      {catalog.processing_error && (
        <p role="alert">{catalog.processing_error}</p>
      )}
      {!catalog.handoff && (
        <p>The local Oída to GERM processing handoff is disabled.</p>
      )}
      <fieldset
        className="listening-options"
        disabled={action.busy || !catalog.handoff}
      >
        <label>
          Operation
          <select
            value={operation}
            onChange={(e) => {
              setOperation(e.target.value);
              setModel("");
              setAuthorized("");
            }}
          >
            <option value="enhance">Enhance</option>
            <option value="stems">Stems</option>
            <option value="harvest">Harvest</option>
          </select>
        </label>
        <label>
          Processing deployment
          <select
            value={model}
            onChange={(e) => {
              setModel(e.target.value);
              setAuthorized("");
              const row = models.find((m) => m.model === e.target.value);
              if (stems && row?.labels?.length) setCount(row.labels.length);
            }}
          >
            <option value="">Choose a deployment</option>
            {models.map((m) => (
              <option key={m.model} disabled={!m.available} value={m.model}>
                {m.model}
                {m.simulated ? " · simulated" : ""}
                {!m.available ? " · unavailable" : ""}
              </option>
            ))}
          </select>
        </label>
        {chosen && (
          <small className="break">
            {[
              chosen.revision,
              chosen.license,
              chosen.commercial_ok === false
                ? "Noncommercial research only"
                : "",
              chosen.measured_peak_memory_mib &&
                chosen.measured_peak_memory_mib + " MiB peak",
              chosen.max_input_seconds &&
                chosen.max_input_seconds + " s maximum",
              chosen.labels?.join(", "),
            ]
              .filter(Boolean)
              .join(" · ")}
          </small>
        )}
        {stems && (
          <label>
            Stems
            <select
              value={count}
              onChange={(e) => setCount(Number(e.target.value))}
            >
              {[2, 4, 6].map((n) => (
                <option
                  disabled={!!chosen?.labels && chosen.labels.length !== n}
                  key={n}
                >
                  {n}
                </option>
              ))}
            </select>
          </label>
        )}
        {harvest && (
          <>
            <label>
              Describe what to isolate
              <input
                value={prompt}
                maxLength={256}
                onChange={(e) => setPrompt(e.target.value)}
              />
            </label>
            <small>
              Provide a description or mark excerpt-relative intervals.
            </small>
            {anchors.map((a, i) => (
              <div className="jukebox-toolbar" key={i}>
                <select
                  aria-label="Anchor polarity"
                  value={a.polarity}
                  onChange={(e) =>
                    setAnchors(
                      anchors.map((v, j) =>
                        j === i ? { ...v, polarity: e.target.value } : v,
                      ),
                    )
                  }
                >
                  <option value="+">Include</option>
                  <option value="-">Exclude</option>
                </select>
                {(["start", "end"] as const).map((k) => (
                  <label key={k}>
                    Anchor {k}
                    <input
                      type="number"
                      step="any"
                      min={0}
                      max={seconds}
                      value={a[k]}
                      onChange={(e) =>
                        setAnchors(
                          anchors.map((v, j) =>
                            j === i ? { ...v, [k]: Number(e.target.value) } : v,
                          ),
                        )
                      }
                    />
                  </label>
                ))}
                <button
                  type="button"
                  onClick={() => setAnchors(anchors.filter((_, j) => i !== j))}
                >
                  Remove
                </button>
              </div>
            ))}
            <button
              type="button"
              disabled={anchors.length >= 24}
              onClick={() =>
                setAnchors([
                  ...anchors,
                  { polarity: "+", start: 0, end: seconds },
                ])
              }
            >
              Add anchor
            </button>
          </>
        )}
      </fieldset>
      <p>
        Depth {source.depth} · {budget.model_calls} model calls left. This step
        reserves one call, up to {source.worker_seconds} worker seconds,{" "}
        {Number((roles * seconds).toFixed(3))} output seconds and{" "}
        {roles * source.cost_per_output_mib} MiB.
      </p>
      {!allowed && (
        <p role="alert">This step exceeds the remaining processing budget.</p>
      )}
      <label>
        <input
          type="checkbox"
          disabled={!valid || action.busy}
          checked={authorized === selection}
          onChange={(e) => setAuthorized(e.target.checked ? selection : "")}
        />
        I authorize deriving and retaining these outputs
      </label>
      <button
        type="button"
        disabled={!valid || authorized !== selection || action.busy}
        onClick={submit}
      >
        {action.busy ? "Processing…" : "Process selection"}
      </button>
      {action.error && (
        <p role="alert">
          {action.error} Check the request in processing history before starting
          new work.
        </p>
      )}
    </section>
  );
}
