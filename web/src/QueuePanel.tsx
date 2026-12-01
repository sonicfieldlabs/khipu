import { useState } from "react";
import {
  decideItem,
  describeItem,
  type QueueListing,
  readQueue,
} from "./listeningQueue";
import { usePrivateRead } from "./usePrivateRead";

/**
 * The listening queue in Monitor: prepared listenings that wait until Khipu is free. The
 * transport starts them itself, the oldest first; a held transport keeps them.
 */
export function QueuePanel() {
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const read = usePrivateRead<QueueListing>({
    key: "monitor-listening-queue",
    interval: (value) => (value?.items.length ? 2000 : 10000),
    load: (signal) => readQueue(signal),
  });
  const queue = read.value;

  async function decide(id: string, action: "cancel" | "first") {
    setBusy(true);
    setNotice("");
    try {
      await decideItem(id, action);
      void read.refresh();
    } catch (error) {
      setNotice(
        error instanceof Error ? error.message : "The queue is unavailable",
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <section
      className="monitor-block"
      id="listening-queue"
      aria-labelledby="queue-title"
    >
      <div className="section-heading">
        <h3 id="queue-title">Listening queue</h3>
        <span>{queue ? `${queue.items.length} of ${queue.limit}` : "…"}</span>
      </div>
      {queue && queue.transport !== "running" && !!queue.items.length && (
        <p role="status">
          The transport is {queue.transport}: the queue waits and loses nothing.
        </p>
      )}
      {queue?.items.map((item, index) => (
        <div key={item.id} className="monitor-receipt">
          <p>
            {describeItem(item)}
            {item.deferred && ` · waiting: ${item.deferred}`}
          </p>
          {item.status === "queued" && (
            <p>
              {index > 0 && (
                <button
                  disabled={busy}
                  onClick={() => void decide(item.id, "first")}
                >
                  Move first
                </button>
              )}{" "}
              <button
                disabled={busy}
                onClick={() => void decide(item.id, "cancel")}
              >
                Cancel
              </button>
            </p>
          )}
        </div>
      ))}
      {queue && !queue.items.length && <p>Nothing is waiting.</p>}
      {!!queue?.settled.length && (
        <details>
          <summary>Last settled</summary>
          {queue.settled.slice(0, 8).map((item) => (
            <p key={item.id}>
              {describeItem(item)}
              {item.error && ` · ${item.error}`}
            </p>
          ))}
        </details>
      )}
      {(notice || read.error) && (
        <p role="status">{notice || read.error?.message}</p>
      )}
    </section>
  );
}
