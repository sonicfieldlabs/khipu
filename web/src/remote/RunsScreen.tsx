import { useState } from "react";
import { arrivalListenable } from "../arrivals";
import { readQueue } from "../listeningQueue";
import { usePrivateRead } from "../usePrivateRead";
import { ArrivalNote } from "./ArrivalNote";
import { OrderControls } from "./OrderControls";
import { HearArrival } from "./RemoteSteer";
import {
  count,
  readArrival,
  readProgram,
  readRecord,
  readRun,
  readStack,
  stopRun,
  type Brief,
} from "./remoteApi";
import {
  Confirmed,
  LiveRunLine,
  Notice,
  programLine,
  programStep,
  readDevice,
  useAction,
} from "./remoteShared";

type HonestAbsence = {
  note?: string;
  reason?: string;
  kind?: string;
};

type RemoteRunDetail = {
  status?: string;
  stage?: string;
  created_at?: string;
  error?: unknown;
  execution_owner?: unknown;
  initiator_class?: string;
  options?: { source?: { label?: string } };
  request_origin?: {
    ingress?: string;
    device_label?: string;
    agent?: string;
    queue_item?: string;
  };
  results?: {
    record_id?: string;
    summary?: string;
    listening_count?: number;
    absence_count?: number;
    arrival?: {
      id?: string;
      effective_seconds?: number;
      start_seconds?: number;
    };
  };
};

type RemoteProgramDetail = {
  status?: string;
  cycle?: number | null;
  step?: number | null;
  stopping_reason?: string;
  run_ids?: string[];
  plan?: {
    name?: string;
    kind?: string | null;
    steps?: unknown[];
    cycles?: number | null;
  };
  request_origin?: {
    ingress?: string;
    device_label?: string;
    agent?: string;
    queue_item?: string;
  };
};

function RecordAccount({ record }: { record: string }) {
  const stack = usePrivateRead({
    key: `remote-stack:${record}`,
    load: (signal) => readStack(record, signal),
    poll: false,
  });
  const [limits, setLimits] = useState<HonestAbsence[] | null>(null);
  const action = useAction();
  return (
    <div className="remote-account">
      <h3 className="remote-subtitle">What was said, layer by layer</h3>
      {stack.error && <Notice tone="bad">{stack.error.message}</Notice>}
      {!stack.value && !stack.error && <Notice>Reading the record…</Notice>}
      {stack.value?.state && stack.value.state !== "available" && (
        <Notice>This record is {stack.value.state}.</Notice>
      )}
      {stack.value && (
        <ol className="remote-list">
          {stack.value.layers.map((layer, index) => (
            <li key={layer.ref ?? index}>
              <strong>{layer.layer}</strong>
              {layer.attributed_to ? ` · ${layer.attributed_to}` : ""}
              {layer.route ? ` · ${layer.route}` : ""}
              {layer.text && <p className="remote-text">{layer.text}</p>}
            </li>
          ))}
        </ol>
      )}
      {limits === null ? (
        <div className="remote-actions">
          <button
            type="button"
            className="remote-button"
            data-kind="quiet"
            disabled={action.busy}
            onClick={() =>
              void action.run(async () => {
                const value = await readRecord(record);
                setLimits(
                  (value.record?.auditum?.honest_absences ??
                    []) as HonestAbsence[],
                );
              })
            }
          >
            {action.busy ? "Reading…" : "What was not established"}
          </button>
        </div>
      ) : limits.length ? (
        <ul className="remote-list">
          {limits.map((absence, index) => (
            <li key={index}>
              {absence.note ?? absence.reason ?? absence.kind}
            </li>
          ))}
        </ul>
      ) : (
        <p className="remote-line">The record names no limits or absences.</p>
      )}
      {action.error && <Notice tone="bad">{action.error}</Notice>}
    </div>
  );
}

/** What the sending device declared of how the sound was taken, from the arrival's receipt. */
function ArrivalTreatment({ id }: { id: string }) {
  const arrival = usePrivateRead({
    key: `remote-arrival:${id}`,
    load: (signal) => readArrival(id, signal),
    poll: false,
  });
  const declared = arrival.value?.declared;
  if (!declared) return null;
  const granted = declared.microphone?.granted;
  const format = declared.original_format;
  const said = (value: boolean | undefined, name: string) =>
    value === undefined ? "" : `${name} ${value ? "on" : "off"}`;
  const treatment = granted
    ? [
        said(granted.echo_cancellation, "echo cancellation"),
        said(granted.noise_suppression, "noise suppression"),
        said(granted.auto_gain_control, "automatic gain"),
      ]
        .filter(Boolean)
        .join(" · ")
    : "";
  const place = declared.location;
  const note = (
    <ArrivalNote arrival={arrival.value!} onChanged={arrival.refresh} />
  );
  if (!treatment && !format && !declared.device_label && !place) return note;
  return (
    <>
      <dl className="remote-facts">
        {declared.device_label && (
          <div>
            <dt>Sent from</dt>
            <dd>{declared.device_label} (declared)</dd>
          </div>
        )}
        {format && (
          <div>
            <dt>Taken as</dt>
            <dd>
              {[
                format.container,
                format.codec,
                format.sample_rate ? `${format.sample_rate} Hz` : "",
                format.channels === 1
                  ? "mono"
                  : format.channels
                    ? `${format.channels} channels`
                    : "",
              ]
                .filter(Boolean)
                .join(" · ")}{" "}
              (declared)
            </dd>
          </div>
        )}
        {treatment && (
          <div>
            <dt>Microphone</dt>
            <dd>{treatment} (granted, as the phone reported it)</dd>
          </div>
        )}
        {place && (
          <div>
            <dt>Place</dt>
            <dd>
              Attached to this take ({place.lat.toFixed(4)},{" "}
              {place.lon.toFixed(4)}
              {place.accuracy_m ? `, within ${place.accuracy_m} m` : ""}); kept
              in Khipu only
            </dd>
          </div>
        )}
      </dl>
      {note}
    </>
  );
}

/** Listen to the run's arrival again, with another preset: an order in the queue. */
function ListenAgain({ id }: { id: string }) {
  const [open, setOpen] = useState(false);
  const [placed, setPlaced] = useState("");
  const arrival = usePrivateRead({
    key: `remote-again:${id}`,
    load: (signal) => readArrival(id, signal),
    enabled: open,
    poll: false,
  });
  const queue = usePrivateRead({
    key: `remote-again-presets:${id}`,
    load: readQueue,
    enabled: open,
    poll: false,
  });
  if (placed) return <Notice>Queued: {placed}</Notice>;
  return (
    <>
      <div className="remote-actions">
        <button
          type="button"
          className="remote-button"
          data-kind="quiet"
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        >
          Listen again with another preset
        </button>
      </div>
      {open &&
        (arrival.error || queue.error ? (
          <Notice tone="bad">{(arrival.error ?? queue.error)?.message}</Notice>
        ) : arrival.value && queue.value ? (
          arrivalListenable(arrival.value) ? (
            <OrderControls
              presets={queue.value.presets}
              arrival={arrival.value}
              device={readDevice()}
              label="Queue this listening"
              onPlaced={setPlaced}
            />
          ) : (
            <Notice>This arrival can no longer be listened to.</Notice>
          )
        ) : (
          <Notice>Reading the arrival…</Notice>
        ))}
    </>
  );
}

function RunDetail({ id, back }: { id: string; back: () => void }) {
  const stopping = useAction();
  const run = usePrivateRead<RemoteRunDetail>({
    key: `remote-run:${id}`,
    load: (signal) => readRun(id, signal) as Promise<RemoteRunDetail>,
    interval: (value) =>
      value?.status && ["running", "stopping", "pending"].includes(value.status)
        ? 2000
        : 30000,
  });
  const value = run.value;
  const results = value?.results ?? {};
  const record: string | undefined = results.record_id;
  const heard = results.arrival ?? null;
  return (
    <section aria-labelledby="remote-run" className="remote-screen">
      <button
        type="button"
        className="remote-button"
        data-kind="quiet"
        onClick={back}
      >
        Back to runs
      </button>
      <h1 id="remote-run" className="remote-title">
        {value?.options?.source?.label || id}
      </h1>
      {run.error && <Notice tone="bad">{run.error.message}</Notice>}
      {!value && !run.error && <Notice>Reading the run…</Notice>}
      {value && (
        <>
          <dl className="remote-facts">
            <div>
              <dt>Status</dt>
              <dd>
                {value.status}
                {value.stage && value.stage !== value.status
                  ? ` · ${value.stage}`
                  : ""}
              </dd>
            </div>
            <div>
              <dt>Started</dt>
              <dd>
                {value.created_at
                  ? new Date(value.created_at).toLocaleString()
                  : "—"}
              </dd>
            </div>
            {heard && (
              <div>
                <dt>Heard</dt>
                <dd>
                  {heard.effective_seconds} s from {heard.start_seconds} s of
                  the arrival
                </dd>
              </div>
            )}
            {value.request_origin && (
              <div>
                <dt>Ordered</dt>
                <dd>
                  {value.request_origin.ingress === "tailnet"
                    ? "through the tailnet"
                    : "at this computer"}
                  {value.request_origin.device_label
                    ? ` · from ${value.request_origin.device_label}`
                    : ""}
                  {value.request_origin.agent
                    ? ` · by the agent ${String(value.request_origin.agent).replace(/^agent:/, "")}`
                    : ""}
                  {value.request_origin.queue_item ? " · from the queue" : ""}
                </dd>
              </div>
            )}
            {value.initiator_class === "model_proposed_admitted" && (
              <div>
                <dt>Proposed</dt>
                <dd>by a model, and admitted</dd>
              </div>
            )}
            {typeof results.listening_count === "number" && (
              <div>
                <dt>Account</dt>
                <dd>
                  {count(results.listening_count, "attributable listening")} ·{" "}
                  {count(results.absence_count ?? 0, "stated absence")}
                </dd>
              </div>
            )}
          </dl>
          {Boolean(value.error) && (
            <Notice tone="bad">{String(value.error).slice(0, 400)}</Notice>
          )}
          {heard?.id && (
            <>
              <ArrivalTreatment id={heard.id} />
              <HearArrival id={heard.id} />
              <ListenAgain id={heard.id} />
            </>
          )}
          {results.summary && <p className="remote-text">{results.summary}</p>}
          {record ? (
            <RecordAccount record={record} />
          ) : (
            value.status !== "running" && (
              <p className="remote-line">This run kept no record.</p>
            )
          )}
          {value.status &&
            ["running", "stopping"].includes(value.status) &&
            !value.execution_owner && (
              <div className="remote-actions">
                <Confirmed
                  label="Stop run"
                  confirm="Stop this run"
                  tone="bad"
                  disabled={stopping.busy}
                  onConfirm={() =>
                    void stopping.run(() => stopRun(id), run.refresh)
                  }
                />
              </div>
            )}
          {stopping.error && <Notice tone="bad">{stopping.error}</Notice>}
        </>
      )}
    </section>
  );
}

function ProgramDetail({
  id,
  back,
  select,
}: {
  id: string;
  back: () => void;
  select: (id: string) => void;
}) {
  const program = usePrivateRead<RemoteProgramDetail>({
    key: `remote-program:${id}`,
    load: (signal) => readProgram(id, signal) as Promise<RemoteProgramDetail>,
    interval: (value) =>
      value?.status &&
      ["running", "pausing", "paused", "stopping"].includes(value.status)
        ? 3000
        : 30000,
  });
  const value = program.value;
  const runs: string[] = [...(value?.run_ids ?? [])].reverse();
  const origin = value?.request_origin;
  return (
    <section aria-labelledby="remote-program" className="remote-screen">
      <button
        type="button"
        className="remote-button"
        data-kind="quiet"
        onClick={back}
      >
        Back to runs
      </button>
      <h1 id="remote-program" className="remote-title">
        {value?.plan?.name || id}
      </h1>
      {program.error && <Notice tone="bad">{program.error.message}</Notice>}
      {!value && !program.error && <Notice>Reading the program…</Notice>}
      {value && (
        <>
          <dl className="remote-facts">
            <div>
              <dt>Status</dt>
              <dd>
                {programLine({
                  id,
                  status: value.status ?? "",
                  kind: value.plan?.kind ?? null,
                  name: null,
                  cycle: value.cycle ?? null,
                  step: value.step ?? null,
                  steps: value.plan?.steps?.length ?? null,
                  cycles: value.plan?.cycles ?? null,
                  started_at: null,
                  updated_at: null,
                  waiting_for: null,
                })}
              </dd>
            </div>
            {value.stopping_reason && (
              <div>
                <dt>Ended</dt>
                <dd>{value.stopping_reason}</dd>
              </div>
            )}
            {origin && (
              <div>
                <dt>Ordered</dt>
                <dd>
                  {origin.ingress === "tailnet"
                    ? "through the tailnet"
                    : "at this computer"}
                  {origin.device_label ? ` · from ${origin.device_label}` : ""}
                  {origin.agent
                    ? ` · by the agent ${String(origin.agent).replace(/^agent:/, "")}`
                    : ""}
                  {origin.queue_item ? " · from the queue" : ""}
                </dd>
              </div>
            )}
          </dl>
          <h2 className="remote-subtitle">
            {count(runs.length, "listening")}, the latest first
          </h2>
          {runs.length === 0 && (
            <p className="remote-line">No listening yet.</p>
          )}
          <ul className="remote-list">
            {runs.slice(0, 48).map((run) => (
              <li key={run}>
                <button
                  type="button"
                  className="remote-row"
                  onClick={() => select(run)}
                >
                  <span className="remote-row-title">
                    {programStep(run, id)}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}

export function RunsScreen({
  brief,
  selected,
  select,
}: {
  brief: Brief;
  selected: string;
  select: (id: string) => void;
}) {
  const runningIds = new Set(brief.running.map((run) => run.id));
  if (selected.startsWith("program/"))
    return (
      <ProgramDetail
        id={selected.slice("program/".length)}
        back={() => select("")}
        select={select}
      />
    );
  if (selected) return <RunDetail id={selected} back={() => select("")} />;
  const runs = [...brief.running, ...brief.recent];
  // A program's runs are gathered under it: a sound heard whole is one entry, not many.
  const programs = brief.programs ?? (brief.program ? [brief.program] : []);
  const named = new Set(programs.map((program) => program.id));
  const entries = [
    ...programs.map((program) => ({
      at: program.updated_at ?? program.started_at ?? "",
      program,
      run: null,
    })),
    ...runs
      .filter((run) => !run.program_id || !named.has(run.program_id))
      .map((run) => ({
        at: run.updated_at ?? run.started_at ?? "",
        program: null,
        run,
      })),
  ].sort((a, b) => b.at.localeCompare(a.at));
  return (
    <section aria-labelledby="remote-runs" className="remote-screen">
      <h1 id="remote-runs" className="remote-title">
        Runs
      </h1>
      {entries.length === 0 && (
        <p className="remote-line">No runs yet in this workspace.</p>
      )}
      <ul className="remote-list">
        {entries.map(({ program, run }) =>
          program ? (
            <li key={`program-${program.id}`}>
              <button
                type="button"
                className="remote-row"
                onClick={() => select(`program/${program.id}`)}
              >
                <span className="remote-row-title">
                  {program.name || program.id}
                </span>
                <span className="remote-meta">
                  {programLine(program)}
                  {(() => {
                    const mine = runs.filter(
                      (r) => r.program_id === program.id,
                    );
                    return mine.length
                      ? ` · ${count(mine.length, "listening")} among the latest`
                      : "";
                  })()}
                </span>
              </button>
            </li>
          ) : (
            run && (
              <li key={run.id}>
                <button
                  type="button"
                  className="remote-row"
                  onClick={() => select(run.id)}
                >
                  <span className="remote-row-title">
                    {run.label || run.id}
                  </span>
                  <span className="remote-meta">
                    <LiveRunLine run={run} live={runningIds.has(run.id)} />
                    {run.has_error ? " · with an error" : ""}
                    {run.ingress === "tailnet" ? " · from the tailnet" : ""}
                  </span>
                </button>
              </li>
            )
          ),
        )}
      </ul>
    </section>
  );
}
