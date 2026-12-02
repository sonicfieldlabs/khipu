import { useEffect, useMemo, useRef, type ReactNode } from "react";
import { useContent, type ContentStore } from "../content/content.ts";
import { contentMode, type Line } from "../text/lines.ts";
import { clockText } from "../ui/format.ts";

const SHOWN = 300;

function Shared({
  line,
  content,
  withheld,
}: {
  line: Line;
  content: ContentStore | null;
  withheld: Set<string>;
}) {
  if (
    line.event.status === "withheld" ||
    withheld.has(String(line.event.content_ref?.id)) ||
    (Array.isArray(line.event.refs?.records) &&
      line.event.refs.records.some((id) => withheld.has(id)))
  )
    return null;
  const mode = contentMode(line.event);
  const item = content?.get(line.event.content_ref);
  if (!mode || !item) return null;
  if (item.state === "shared" && item.text)
    return mode === "label" ? (
      <span className="label-text"> · {item.text}</span>
    ) : (
      <q
        className="quote"
        title={`${line.event.kind === "reasoning.decision_completed" ? "The reasoner's recorded words" : "The record's own text"}: ${item.text}`}
      >
        {item.text}
      </q>
    );
  if (item.state === "withheld" && mode === "quote")
    return <small className="absent">Text withheld under current policy</small>;
  return null;
}

export function ListeningLog({
  lines,
  live,
  content,
  withheld: blocked,
  compact = false,
  aside,
  lineAction,
}: {
  lines: Line[];
  live: boolean;
  content: ContentStore | null;
  withheld?: Set<string>;
  /** A denser rendering for an embedding: no footnote. */
  compact?: boolean;
  /** An embedding's controls, set at the right of the header (the reader: the source switches). */
  aside?: ReactNode;
  /** An embedding's control at the end of a line (the reader: play the sound the line carries). */
  lineAction?: (line: Line) => ReactNode;
}) {
  const withheld =
    blocked ??
    new Set(
      lines
        .filter((line) => line.event.kind === "memory.record_withheld")
        .map((line) => line.event.subject.id),
    );
  const list = useRef<HTMLOListElement>(null);
  const shown = lines.slice(-SHOWN);
  // Newest first, and only the lines nearest the end: those are the ones on screen.
  const refs = useMemo(
    () =>
      shown
        .slice(-80)
        .reverse()
        .filter((line) => contentMode(line.event))
        .map((line) => line.event.content_ref!),
    [shown],
  );
  useContent(content, refs);
  useEffect(() => {
    // Keep the newest line in view inside the log itself, never by scrolling the page.
    if (list.current) list.current.scrollTop = list.current.scrollHeight;
  }, [lines.length]);
  return (
    <section
      className="panel log"
      aria-labelledby="log-title"
      data-density={compact ? "compact" : undefined}
    >
      <header className={aside ? "with-aside" : undefined}>
        <div>
          <h2 id="log-title">
            <span className="panel-number">{compact ? "1." : "2."}</span>{" "}
            {compact ? "Agent Listening" : "Agent listening"}
            {live ? " (live)" : ""}
          </h2>
          <p>What the listeners did, in order</p>
        </div>
        {aside}
      </header>
      {lines.length === 0 ? (
        <p className="empty">No event at this point.</p>
      ) : (
        <ol
          className="log-lines"
          ref={list}
          aria-live={live ? "polite" : "off"}
        >
          {lines.length > SHOWN && (
            <li className="earlier">
              {lines.length - SHOWN} earlier lines not shown
            </li>
          )}
          {shown.map((line) => (
            <li
              key={line.id}
              className={`line tone-${line.tone}${line.basis === "observed_live" ? " observed" : " reconstructed"}`}
            >
              <time
                dateTime={line.at}
                title={
                  line.placedByOwnClock
                    ? `${line.at} · the receipt's own clock`
                    : `${line.at ?? "no clock"} · placed by a related clock; the receipt recorded none`
                }
              >
                {line.placedByOwnClock ? "" : "~"}
                {clockText(line.at)}
              </time>
              <span className="tag">[{line.tag}]</span>
              <span className="text">
                {line.text}
                {line.event.status === "withheld" &&
                  " · withheld: depends on an undisclosed routing decision"}
                <Shared line={line} content={content} withheld={withheld} />
                {lineAction?.(line)}
              </span>
            </li>
          ))}
        </ol>
      )}
      {!compact && (
        <p className="note">
          Lines are the Station's wording of recorded facts; quoted text is the
          record's own, shown as Khipu shares it.{" "}
          <span aria-hidden="true">~</span> marks a time taken from a related
          receipt.
        </p>
      )}
    </section>
  );
}
