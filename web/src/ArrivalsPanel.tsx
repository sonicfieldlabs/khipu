import { useCallback, useRef, useState } from "react";
import { request } from "./api";
import {
  type Arrival,
  arrivalListenable,
  arrivalSource,
  deliverArrival,
  deliveryKey,
  describeArrival,
} from "./arrivals";
import { useKhipu } from "./KhipuContext";
import {
  describePreview,
  placeOrder,
  previewOrder,
  type QueueOrder,
  type QueuePreset,
  readQueue,
} from "./listeningQueue";

type Listing = {
  arrivals: Arrival[];
  store: { bytes_used: number; bytes_limit: number };
};
const base = "/api/owner/arrivals";
const mebibytes = (bytes: number) => `${(bytes / 1048576).toFixed(1)} MiB`;

/**
 * Audio delivered to this Khipu. A delivery is accepted while a run is active, belongs to no
 * workspace until it is listened to, and is listened to like any other signal: selected here,
 * started from Quick Setup or a program.
 */
export function ArrivalsPanel() {
  const { options, setOptions } = useKhipu();
  const [listing, setListing] = useState<Listing | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const opened = useRef(false);
  const [presets, setPresets] = useState<QueuePreset[]>([]);
  const [preset, setPreset] = useState("");
  const [whole, setWhole] = useState(false);
  // An order that reaches beyond the local envelope is shown first and confirmed once.
  const [pending, setPending] = useState<{
    order: QueueOrder;
    name: string;
    line: string;
  } | null>(null);

  const refresh = useCallback(async () => {
    const [arrivals, queue] = await Promise.all([
      request<Listing>(`${base}?limit=50`),
      readQueue(),
    ]);
    setListing(arrivals);
    setPresets(queue.presets);
    setPreset((current) => current || queue.presets[0]?.id || "");
  }, []);

  const selectedPreset = presets.find((p) => p.id === preset);
  const isProgramPreset = selectedPreset?.kind === "program";

  /** Queue a listening of this arrival with the chosen preset. Khipu starts it when it is free. */
  function queueListening(arrival: Arrival) {
    const order: QueueOrder = {
      preset,
      arrival_id: arrival.id,
      window: { mode: !isProgramPreset && whole ? "whole" : "first" },
    };
    void perform(async () => {
      const preview = await previewOrder(order);
      const line = describePreview(preview);
      if (preview.outside.length || (preview.passes ?? 1) > 1) {
        setPending({ order, name: arrival.name, line });
        return `${arrival.name}: ${line} Confirm to queue it.`;
      }
      await placeOrder(order);
      return `Queued ${arrival.name}: ${line}`;
    });
  }

  async function perform(action: () => Promise<string | void>) {
    setBusy(true);
    setNotice("");
    try {
      const said = await action();
      await refresh();
      if (said) setNotice(said);
    } catch (error) {
      setNotice(
        error instanceof Error ? error.message : "Arrivals are unavailable",
      );
    } finally {
      setBusy(false);
    }
  }

  function select(arrival: Arrival) {
    setOptions((o) => ({
      ...o,
      source: {
        ...o.source,
        folder_sweep: undefined,
        ...arrivalSource(arrival),
      },
    }));
    setNotice(
      `Selected ${arrival.name}. Start Listening when ready; a run hears up to 60 seconds from the start of the window.`,
    );
  }

  return (
    <details
      className="source-card"
      onToggle={(event) => {
        if (event.currentTarget.open && !opened.current) {
          opened.current = true;
          void perform(async () => {});
        }
      }}
    >
      <summary>Arrivals · audio delivered to this Khipu</summary>
      <p>
        A delivery is kept outside every workspace until it is listened to.
        Khipu accepts it while a run is active or the transport is held, and
        receiving starts no listening.
      </p>
      <label className="source-drop">
        <span>Deliver an audio file</span>
        <small>
          WAV, FLAC, MP3, OGG, M4A · up to 96 MiB · kept on this computer
        </small>
        <input
          type="file"
          accept="audio/*,.wav,.flac,.mp3,.ogg,.m4a,.aiff"
          disabled={busy}
          onChange={(event) => {
            const file = event.target.files?.[0];
            event.target.value = "";
            if (file)
              void perform(async () => {
                const arrival = await deliverArrival(
                  file,
                  { name: file.name },
                  deliveryKey(),
                );
                return `Received ${arrival.name}: ${describeArrival(arrival)}.`;
              });
          }}
        />
      </label>
      <button disabled={busy} onClick={() => void perform(async () => {})}>
        Refresh arrivals
      </button>
      {listing && (
        <small>
          {listing.arrivals.length} shown ·{" "}
          {mebibytes(listing.store.bytes_used)} of{" "}
          {mebibytes(listing.store.bytes_limit)} held
        </small>
      )}
      {!!presets.length && (
        <>
          <label>
            Preset for a queued listening
            <select value={preset} onChange={(e) => setPreset(e.target.value)}>
              {presets.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                  {p.kind === "program" ? " · program" : ""}
                </option>
              ))}
            </select>
          </label>
          <label>
            <input
              type="checkbox"
              checked={!isProgramPreset && whole}
              disabled={isProgramPreset}
              onChange={(e) => setWhole(e.target.checked)}
            />
            Hear the whole sound, as a chain of windows (24 at most)
            {isProgramPreset && (
              <small> · program presets use their own windowing</small>
            )}
          </label>
        </>
      )}
      {pending && (
        <p>
          {pending.name}: {pending.line}{" "}
          <button
            disabled={busy}
            onClick={() => {
              const { order, name } = pending;
              setPending(null);
              void perform(async () => {
                await placeOrder({ ...order, confirm_outside: true });
                return `Queued ${name}.`;
              });
            }}
          >
            Confirm and queue
          </button>{" "}
          <button disabled={busy} onClick={() => setPending(null)}>
            Do not queue
          </button>
        </p>
      )}
      <div className="signal-options">
        {listing?.arrivals.map((arrival) => (
          <div key={arrival.id}>
            <button
              disabled={!arrivalListenable(arrival)}
              aria-pressed={options.source.ref === `arrival:${arrival.id}`}
              onClick={() => select(arrival)}
            >
              {arrival.name} · {describeArrival(arrival)}
            </button>{" "}
            {!!preset && (
              <button
                disabled={busy || !arrivalListenable(arrival)}
                onClick={() => queueListening(arrival)}
              >
                Queue
              </button>
            )}{" "}
            {arrival.state === "dismissed" ? (
              arrival.bytes === "present" && (
                <button
                  disabled={busy}
                  onClick={() =>
                    void perform(async () => {
                      await request(`${base}/${arrival.id}/restore`, {
                        method: "POST",
                      });
                      return `Restored ${arrival.name}.`;
                    })
                  }
                >
                  Restore
                </button>
              )
            ) : (
              <button
                disabled={
                  busy ||
                  arrival.bytes !== "present" ||
                  arrival.state === "listening" ||
                  arrival.state === "queued"
                }
                onClick={() =>
                  void perform(async () => {
                    await request(`${base}/${arrival.id}/dismiss`, {
                      method: "POST",
                    });
                    return `Dismissed ${arrival.name}. Its bytes are removed in ten minutes; until then it can be restored.`;
                  })
                }
              >
                Dismiss
              </button>
            )}
          </div>
        ))}
      </div>
      {listing && !listing.arrivals.length && <p>No arrivals yet.</p>}
      {notice && <p role="status">{notice}</p>}
    </details>
  );
}
