import { useEffect, useState } from "react";
import { arrivalListenable, describeArrival, queuedHere } from "../arrivals";
import { LineList } from "../LineList";
import { orderSummary } from "../listen";
import { decideItem, describeItem, type QueueListing } from "../listeningQueue";
import { Listening, useNow as useLine } from "../NowPage";
import { usePrivateRead } from "../usePrivateRead";
import { ArrivalNote } from "./ArrivalNote";
import { OrderControls } from "./OrderControls";
import { bytesText, decideArrival, readArrivals } from "./remoteApi";
import { Confirmed, Notice, readDevice, useAction } from "./remoteShared";

/** The whole line, with "Next" and "Remove" (DESIGN.md §13.6). */
export function RemoteLine({ onCount }: { onCount?: (count: number) => void }) {
  const { line, error, refresh } = useLine(5000, false);
  useEffect(() => {
    onCount?.(line ? line.waiting.length + line.yielded.length : 0);
  }, [line, onCount]);
  if (error) return <Notice tone="bad">{error}</Notice>;
  if (!line) return <Notice>Reading the line…</Notice>;
  return <LineList line={line} onChanged={refresh} />;
}

/** On Now: what is heard, the session's sources, and "Skip this audio". */
export function RemoteListening({
  onCount,
}: {
  onCount?: (count: number) => void;
}) {
  const { line, session, refresh, error } = useLine(5000, false);
  useEffect(() => {
    onCount?.(line ? line.waiting.length + line.yielded.length : 0);
  }, [line, onCount]);
  if (error) return <Notice tone="bad">{error}</Notice>;
  if (!line) return null;
  return (
    <section className="remote-card" aria-label="Heard now">
      <h2 className="micro-label">Heard now</h2>
      <Listening
        line={line}
        session={session}
        onChanged={refresh}
        sessionsHref="#session"
      />
      {session && (
        <p className="remote-meta">{orderSummary(session.order)[0][1]}</p>
      )}
    </section>
  );
}

export function QueueScreen({
  queue,
  queueError,
  refreshQueue,
  onLineCount,
}: {
  queue: QueueListing | null;
  queueError: string;
  refreshQueue: () => void;
  onLineCount?: (count: number) => void;
}) {
  const action = useAction();
  const arrivals = usePrivateRead({
    key: "remote-arrivals",
    load: readArrivals,
    interval: 10000,
  });
  const [opened, setOpened] = useState("");
  const [noted, setNoted] = useState("");
  const [placed, setPlaced] = useState("");
  const refresh = () => {
    refreshQueue();
    arrivals.refresh();
  };
  return (
    <section aria-labelledby="remote-queue" className="remote-screen">
      <h1 id="remote-queue" className="remote-title">
        Line
      </h1>
      <RemoteLine onCount={onLineCount} />
      <h2 className="micro-label">Put a sound in the line</h2>
      {queueError && <Notice tone="bad">{queueError}</Notice>}
      {!queue && !queueError && <Notice>Reading the queue…</Notice>}
      {queue && (
        <>
          <p className="remote-line">
            {queue.items.length
              ? `${queue.items.length} waiting · transport ${queue.transport}`
              : `Nothing waits · transport ${queue.transport}`}
          </p>
          <ol className="remote-list">
            {queue.items.map((item, index) => (
              <li key={item.id} className="remote-card">
                <p className="remote-line">{describeItem(item)}</p>
                {item.deferred && (
                  <p className="remote-meta">
                    Waiting for Khipu: {item.deferred}
                  </p>
                )}
                {item.status === "queued" && (
                  <div className="remote-actions">
                    {index > 0 && (
                      <button
                        type="button"
                        className="remote-button"
                        data-kind="quiet"
                        disabled={action.busy}
                        onClick={() =>
                          void action.run(
                            () => decideItem(item.id, "first"),
                            refresh,
                          )
                        }
                      >
                        Put first
                      </button>
                    )}
                    <Confirmed
                      label="Cancel"
                      confirm="Cancel this order"
                      tone="bad"
                      disabled={action.busy}
                      onConfirm={() =>
                        void action.run(
                          () => decideItem(item.id, "cancel"),
                          refresh,
                        )
                      }
                    />
                  </div>
                )}
              </li>
            ))}
          </ol>
          {queue.settled.length > 0 && (
            <details className="remote-details">
              <summary>Last settled ({queue.settled.length})</summary>
              <ul className="remote-list">
                {queue.settled.slice(0, 8).map((item) => (
                  <li key={item.id}>
                    {describeItem(item)}
                    {item.error ? ` · ${item.error}` : ""}
                  </li>
                ))}
              </ul>
            </details>
          )}
        </>
      )}
      {action.error && <Notice tone="bad">{action.error}</Notice>}
      {placed && <Notice>Queued: {placed}</Notice>}
      <h2 className="remote-subtitle">Arrivals</h2>
      {arrivals.error && <Notice tone="bad">{arrivals.error.message}</Notice>}
      {!arrivals.value && !arrivals.error && <Notice>Reading arrivals…</Notice>}
      {arrivals.value && (
        <>
          <p className="remote-meta">
            {bytesText(arrivals.value.store.bytes_used)} of{" "}
            {bytesText(arrivals.value.store.bytes_limit)} held
          </p>
          <ul className="remote-list">
            {arrivals.value.arrivals.map((arrival) => (
              <li key={arrival.id} className="remote-card">
                <h3 className="remote-card-title">{arrival.name}</h3>
                <p className="remote-line">{describeArrival(arrival)}</p>
                <div className="remote-actions">
                  {arrivalListenable(arrival) && !queuedHere(arrival) && (
                    <button
                      type="button"
                      className="remote-button"
                      data-kind="quiet"
                      aria-expanded={opened === arrival.id}
                      onClick={() => {
                        setPlaced("");
                        setOpened(opened === arrival.id ? "" : arrival.id);
                      }}
                    >
                      {arrival.state === "received" ? "Listen" : "Listen again"}
                    </button>
                  )}
                  {!["dismissed", "expired"].includes(arrival.state) && (
                    <button
                      type="button"
                      className="remote-button"
                      data-kind="quiet"
                      aria-expanded={noted === arrival.id}
                      onClick={() =>
                        setNoted(noted === arrival.id ? "" : arrival.id)
                      }
                    >
                      Note
                    </button>
                  )}
                  {arrival.state === "dismissed"
                    ? arrival.bytes === "present" && (
                        <button
                          type="button"
                          className="remote-button"
                          disabled={action.busy}
                          onClick={() =>
                            void action.run(
                              () => decideArrival(arrival.id, "restore"),
                              refresh,
                            )
                          }
                        >
                          Restore
                        </button>
                      )
                    : !["queued", "listening", "expired"].includes(
                        arrival.state,
                      ) && (
                        <Confirmed
                          label="Dismiss"
                          confirm="Dismiss this arrival"
                          tone="bad"
                          disabled={action.busy}
                          onConfirm={() =>
                            void action.run(
                              () => decideArrival(arrival.id, "dismiss"),
                              refresh,
                            )
                          }
                        />
                      )}
                </div>
                {arrival.state === "dismissed" && arrival.restorable_until && (
                  <p className="remote-meta">
                    Its bytes go at{" "}
                    {new Date(arrival.restorable_until).toLocaleTimeString()}
                  </p>
                )}
                {arrival.state !== "dismissed" &&
                  arrival.bytes === "present" &&
                  arrival.kept === "until_removed" && (
                    <p className="remote-meta">
                      Its bytes are kept until you remove it.
                    </p>
                  )}
                {arrival.state !== "dismissed" &&
                  arrival.bytes === "present" &&
                  arrival.retain_until && (
                    <p className="remote-meta">
                      Its bytes are kept until{" "}
                      {new Date(arrival.retain_until).toLocaleDateString()},
                      longer if it is listened to again.
                    </p>
                  )}
                {noted === arrival.id && (
                  <ArrivalNote arrival={arrival} onChanged={refresh} />
                )}
                {opened === arrival.id && queue && (
                  <OrderControls
                    presets={queue.presets}
                    arrival={arrival}
                    device={readDevice()}
                    label="Queue this listening"
                    onPlaced={(text) => {
                      setOpened("");
                      setPlaced(text);
                      refresh();
                    }}
                  />
                )}
              </li>
            ))}
          </ul>
          {arrivals.value.arrivals.length === 0 && (
            <p className="remote-line">No arrivals yet. Send one from Send.</p>
          )}
          {arrivals.value.has_more && (
            <p className="remote-meta">
              The latest {arrivals.value.arrivals.length} are shown; older ones
              are at the desk.
            </p>
          )}
        </>
      )}
    </section>
  );
}
