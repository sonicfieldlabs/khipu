import { audioAllowed, retentionLabel } from "../audio/policy.ts";
import { useMemo, useRef, useState } from "react";
import { usePeaks, useSeen } from "../audio/playback.ts";
import { Waveform } from "../audio/Waveform.tsx";
import { absence, useContent, type ContentStore } from "../content/content.ts";
import {
  inputFor,
  type RecordState,
  type StationState,
} from "../store/reduce.ts";
import { clockText, dateText, shortId } from "../ui/format.ts";
import { PlayButton, type AudioSharing } from "./SoundPlayer.tsx";

const SORTS = {
  newest: {
    label: "Newest first",
    by: (a: RecordState, b: RecordState) =>
      (b.at ?? "").localeCompare(a.at ?? ""),
  },
  oldest: {
    label: "Oldest first",
    by: (a: RecordState, b: RecordState) =>
      (a.at ?? "").localeCompare(b.at ?? ""),
  },
  accounts: {
    label: "Most accounts",
    by: (a: RecordState, b: RecordState) =>
      (b.listeningCount ?? 0) - (a.listeningCount ?? 0),
  },
  absences: {
    label: "Most absences",
    by: (a: RecordState, b: RecordState) =>
      (b.absences ?? 0) - (a.absences ?? 0),
  },
} as const;
type Sort = keyof typeof SORTS;
const SHOWN = 60;

function Card({
  record,
  state,
  content,
  sharing,
  inputs,
}: {
  record: RecordState;
  state: StationState;
  content: ContentStore | null;
  sharing: AudioSharing | null;
  inputs?: Map<string, string>;
}) {
  const known = inputs?.get(record.id);
  const input:
    { alias: string; kind?: string; expiresAt?: string } | undefined =
    inputFor(state, record.id) ?? (known ? { alias: known } : undefined);
  const research = input?.kind === "research_sample";
  const withheld = record.visibility === "withheld";
  const allowed = audioAllowed(input, sharing) && !withheld;
  const element = useRef<HTMLLIElement>(null);
  const seen = useSeen(element);
  const peaks = usePeaks(input?.alias, allowed, seen);
  const item = withheld ? undefined : content?.get(record.summaryRef);
  const reason = withheld
    ? "the record is withheld under current policy"
    : !input
      ? "no retained audio is listed for this memory"
      : !sharing
        ? "audio is not part of this view"
        : research && !sharing.research_samples
          ? "Khipu does not share research samples"
          : !research && !sharing.input_excerpts
            ? "Khipu does not share input excerpts"
            : "no derived peaks";
  return (
    <li className={withheld ? "card withheld-card" : "card"} ref={element}>
      <Waveform peaks={peaks} reason={reason} />
      <div className="card-head">
        <strong
          title={
            record.ordinalScope === "view"
              ? "Number in this view"
              : "Khipu's workspace number"
          }
        >
          #{record.ordinal}
        </strong>
        <time
          dateTime={record.at}
          title={`${dateText(record.at)} · ${record.at ?? ""}`}
        >
          {clockText(record.at)}
        </time>
      </div>
      {withheld ? (
        <p className="withheld">Withheld under current policy</p>
      ) : item?.state === "shared" && item.text ? (
        <p className="summary">{item.text}</p>
      ) : (
        <p className="withheld">
          {content ? absence(item, "Summary") : "Summary not shared yet"}
        </p>
      )}
      <ul className="chips">
        {item?.tags?.map((tag) => (
          <li key={tag} className="tag-chip">
            {tag}
          </li>
        ))}
        {record.listeningCount !== undefined && (
          <li>{record.listeningCount} accounts</li>
        )}
        {record.absences !== undefined && <li>{record.absences} absences</li>}
        {record.disagreements ? (
          <li>{record.disagreements} disagreements</li>
        ) : null}
        {record.sourceType && <li>{record.sourceType}</li>}
        {research && (
          <li
            className="research-chip"
            title={
              input?.expiresAt
                ? `Oída deletes it at ${input.expiresAt}`
                : undefined
            }
          >
            {input && retentionLabel(input)}
          </li>
        )}
      </ul>
      <div className="card-foot">
        <small className="card-id">{shortId(record.id)}</small>
        {input && (
          <PlayButton
            alias={input.alias}
            label={`the ${research ? "research sample" : "input"} of memory #${record.ordinal}`}
            allowed={allowed}
          />
        )}
      </div>
    </li>
  );
}

export function MemoryBrowser({
  state,
  content,
  sharing,
  inputs,
  compact = false,
}: {
  state: StationState;
  content: ContentStore | null;
  sharing: AudioSharing | null;
  inputs?: Map<string, string>;
  /** A denser rendering for an embedding (smaller cards, set by its stylesheet). */
  compact?: boolean;
}) {
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(0);
  const [sort, setSort] = useState<Sort>("newest");
  const records = useMemo(() => {
    const text = query.trim().toLowerCase().replace(/^#/, "");
    return [...state.records.values()]
      .filter((record) => {
        if (!text) return true;
        const item =
          record.visibility === "withheld"
            ? undefined
            : content?.get(record.summaryRef);
        return (
          String(record.ordinal) === text ||
          record.id.toLowerCase().includes(text) ||
          (record.sourceType ?? "").toLowerCase().includes(text) ||
          (item?.text ?? "").toLowerCase().includes(text) ||
          (item?.tags ?? []).some((tag) => tag.toLowerCase().includes(text))
        );
      })
      .sort(SORTS[sort].by);
  }, [state, query, sort, content, content?.version]);
  const activePage = Math.min(
    page,
    Math.max(0, Math.ceil(records.length / SHOWN) - 1),
  );
  const shown = records.slice(activePage * SHOWN, (activePage + 1) * SHOWN);
  useContent(
    content,
    shown.filter((r) => r.summaryRef).map((r) => r.summaryRef!),
  );
  return (
    <section
      className="panel browser"
      aria-labelledby="browser-title"
      data-density={compact ? "compact" : undefined}
    >
      <header className="browser-head">
        <div>
          <h2 id="browser-title">
            <span className="panel-number">{compact ? "3." : "5."}</span>{" "}
            {compact ? "Auditum Browser" : "Listening memory browser"}
          </h2>
          <p>
            {compact
              ? "Memories retained in this view."
              : "Memories retained in this view. Text and tag search covers loaded summaries only."}
          </p>
        </div>
        <div className="browser-controls">
          <label className="search">
            <span className="visually-hidden">Search memories</span>
            <input
              type="search"
              placeholder="Search by number, text, tag or source type…"
              value={query}
              onChange={(event) => {
                setQuery(event.target.value);
                setPage(0);
              }}
            />
          </label>
          <label>
            <span className="visually-hidden">Sort</span>
            <select
              value={sort}
              onChange={(event) => setSort(event.target.value as Sort)}
            >
              {Object.entries(SORTS).map(([key, value]) => (
                <option key={key} value={key}>
                  {value.label}
                </option>
              ))}
            </select>
          </label>
        </div>
      </header>
      {records.length === 0 ? (
        <p className="empty">
          {state.records.size
            ? "No memory matches this search."
            : "No memory at this point."}
        </p>
      ) : (
        <>
          <ul className="cards">
            {shown.map((record) => (
              <Card
                key={record.id}
                record={record}
                state={state}
                content={content}
                sharing={sharing}
                inputs={inputs}
              />
            ))}
          </ul>
          {records.length > SHOWN && (
            <p className="note">
              Showing {activePage * SHOWN + 1}–
              {Math.min((activePage + 1) * SHOWN, records.length)} of{" "}
              {records.length}.
              <button
                type="button"
                disabled={activePage === 0}
                onClick={() => setPage(activePage - 1)}
              >
                Previous memories
              </button>
              <button
                type="button"
                disabled={(activePage + 1) * SHOWN >= records.length}
                onClick={() => setPage(activePage + 1)}
              >
                Next memories
              </button>
            </p>
          )}
        </>
      )}
    </section>
  );
}
