import { useEffect, useRef, useState } from "react";
import {
  ARRIVAL_BYTES,
  deliveryKey,
  describeArrival,
  type Arrival,
  type DeclaredSheet,
} from "../arrivals";
import { workspaceContext } from "../workspaceContext";
import type { QueuePreset } from "../listeningQueue";
import { OrderControls } from "./OrderControls";
import {
  endRecording,
  forgetTake,
  keepTake,
  pendingTakes,
  stateOf,
  updateTake,
  type PendingTake,
} from "./pendingTakes";
import { RecordPanel, recoverTakes } from "./RecordPanel";
import { takeSheet, type Take } from "./recorder";
import {
  bytesText,
  count,
  digestOf,
  refusedForGood,
  sendArrival,
  stillReceiving,
} from "./remoteApi";
import {
  Confirmed,
  message,
  Notice,
  readDevice,
  retryHere,
  saveDevice,
  type Tab,
} from "./remoteShared";

type Delivery =
  | { step: "idle" }
  | { step: "checking" }
  | { step: "sending"; sent: number; total: number }
  | { step: "failed"; error: string; again: boolean }
  | { step: "received"; arrival: Arrival; replayed: boolean };

/** One sound to deliver: a chosen file or a recorded take, with the key it is sent under. */
type Item = {
  blob: Blob;
  name: string;
  key: string;
  sha256: string | null;
  sheet: DeclaredSheet;
  /** Kept on this phone until Khipu confirms the receipt. */
  kept: boolean;
  seconds: number;
  created_at: string;
};

/** How a kept take stands, in a line. */
function keptLine(take: PendingTake): string {
  const size = bytesText(take.blob.size);
  switch (stateOf(take)) {
    case "sent":
      return retryHere(take)
        ? size +
            " · waiting for the receipt. Reconnecting retries this delivery."
        : size +
            " · destination unverified here. Choose to send to this workspace.";
    case "refused":
      return `${size} · Khipu refused it: ${take.error ?? "no reason given"}`;
    default:
      return `${size} · ${take.recovered ? "recovered after the page closed, " : ""}not sent yet`;
  }
}

export function SendScreen({
  presets,
  presetsError,
  open,
  onActivity,
}: {
  presets: QueuePreset[] | null;
  presetsError: string;
  open: (tab: Tab) => void;
  /** What Send is doing, for the tab bar while another screen is shown. */
  onActivity?: (text: string) => void;
}) {
  const [source, setSource] = useState<"record" | "file">("record");
  const [item, setItem] = useState<Item | null>(null);
  const [device, setDevice] = useState(readDevice);
  const [note, setNote] = useState("");
  const [delivery, setDelivery] = useState<Delivery>({ step: "idle" });
  const [placed, setPlaced] = useState("");
  const [kept, setKept] = useState<PendingTake[]>([]);
  const [keepFailed, setKeepFailed] = useState(false);
  const [recovered, setRecovered] = useState(0);
  const [recording, setRecording] = useState(false);
  const controller = useRef<AbortController | null>(null);
  // A take sent and not answered may be received by the resend that runs when the page is
  // shown again: its receipt is asked for with the same key, which never receives it twice.
  const shown = useRef<{ item: Item | null; step: Delivery["step"] }>({
    item: null,
    step: "idle",
  });
  shown.current = { item, step: delivery.step };
  const reread = () => void pendingTakes().then(setKept);
  useEffect(() => {
    const received = (event: Event) => {
      const { key, arrival } = (event as CustomEvent).detail;
      if (shown.current.item?.key === key && shown.current.step === "failed")
        setDelivery({ step: "received", arrival, replayed: true });
    };
    window.addEventListener("khipu-remote-received", received);
    return () => window.removeEventListener("khipu-remote-received", received);
  }, []);
  useEffect(() => {
    // A take whose page was closed while it was recorded comes back from its kept parts.
    void recoverTakes().then((count) => {
      if (count) setRecovered(count);
      reread();
    });
    window.addEventListener("khipu-remote-kept", reread);
    return () => {
      window.removeEventListener("khipu-remote-kept", reread);
      controller.current?.abort();
    };
  }, []);
  useEffect(() => {
    onActivity?.(
      delivery.step === "sending"
        ? `${Math.floor((100 * delivery.sent) / Math.max(1, delivery.total))}%`
        : delivery.step === "checking"
          ? "…"
          : recording
            ? "rec"
            : "",
    );
  }, [delivery, recording]);
  const reset = (next: Item | null) => {
    controller.current?.abort();
    setItem(next);
    setPlaced("");
    setDelivery(
      next && next.blob.size > ARRIVAL_BYTES
        ? {
            step: "failed",
            error: "An arrival holds 96 MiB at most.",
            again: false,
          }
        : { step: "idle" },
    );
  };
  const choose = (file: File | null) =>
    reset(
      file && {
        blob: file,
        name: file.name,
        key: deliveryKey(),
        sha256: null,
        kept: false,
        seconds: 0,
        created_at: new Date().toISOString(),
        sheet: {
          name: file.name,
          // When the file was last modified, said as that: a copied or exported file was
          // not captured then.
          ...(file.lastModified
            ? { file_modified_at: new Date(file.lastModified).toISOString() }
            : {}),
        },
      },
    );
  const recorded = async (take: Take) => {
    const label = device.trim();
    saveDevice(label);
    const next: Item = {
      blob: take.blob,
      name: take.name,
      key: take.key ?? deliveryKey(),
      sha256: null,
      sheet: takeSheet(take, label, ""),
      kept: false,
      seconds: take.seconds,
      created_at: take.started_at,
    };
    // Kept on the phone before anything else: a take is never only in memory. It is not sent
    // until the operator sends it, with the note they write for it.
    next.kept = await keepTake({
      key: next.key,
      blob: next.blob,
      sheet: next.sheet,
      sha256: null,
      seconds: next.seconds,
      created_at: next.created_at,
      state: "unsent",
    });
    if (next.kept) await endRecording(next.key);
    setKeepFailed(!next.kept);
    reset(next);
    reread();
  };
  const resume = (take: PendingTake) => {
    reset({
      blob: take.blob,
      name: take.sheet.name ?? "Take",
      key: take.key,
      sha256: take.sha256,
      sheet: take.sheet,
      kept: true,
      seconds: take.seconds,
      created_at: take.created_at,
    });
    // The note it was sent with, when it was: sending again carries the same words. A take
    // never sent has none, and what is already written for it stays.
    if (take.sheet.note) setNote(take.sheet.note);
  };
  const send = async () => {
    if (!item) return;
    controller.current?.abort();
    const current = new AbortController();
    controller.current = current;
    const label = device.trim();
    saveDevice(label);
    const { note: _earlier, ...rest } = item.sheet;
    const sheet: DeclaredSheet = {
      ...rest,
      ...(label ? { device_label: label } : {}),
      ...(note.trim() ? { note: note.trim() } : {}),
    };
    try {
      setDelivery({ step: "checking" });
      const sha256 = item.sha256 ?? (await digestOf(item.blob));
      if (current.signal.aborted) return;
      if (item.sha256 === null) setItem({ ...item, sha256 });
      // Marked sent before the bytes go: if the answer never arrives, opening the page again
      // sends it once more with the same key and the same sheet.
      if (item.kept)
        await updateTake(item.key, {
          sheet,
          sha256,
          state: "sent",
          destination: workspaceContext()?.id ?? null,
          error: undefined,
        });
      if (current.signal.aborted) return;
      setDelivery({ step: "sending", sent: 0, total: item.blob.size });
      const arrival = await sendArrival(item.blob, sheet, item.key, {
        sha256,
        signal: current.signal,
        onProgress: (sent, total) =>
          setDelivery({ step: "sending", sent, total }),
      });
      if (item.kept) await forgetTake(item.key);
      reread();
      const arrivalFlags = arrival as Arrival & {
        replayed?: boolean;
        already_held?: boolean;
      };
      setDelivery({
        step: "received",
        arrival,
        replayed: Boolean(arrivalFlags.replayed || arrivalFlags.already_held),
      });
    } catch (error) {
      if (current.signal.aborted) return;
      const final = refusedForGood(error);
      if (final && item.kept) {
        await updateTake(item.key, { state: "refused", error: message(error) });
        reread();
      }
      setDelivery({
        step: "failed",
        error: stillReceiving(error)
          ? "Khipu is still receiving this take from a delivery that was cut; send again in half a minute"
          : message(error),
        again: !final,
      });
    }
  };

  const received = delivery.step === "received" ? delivery.arrival : null;
  const moving = delivery.step === "checking" || delivery.step === "sending";
  return (
    <section aria-labelledby="remote-send" className="remote-screen">
      <h1 id="remote-send" className="remote-title">
        Send
      </h1>
      {recovered > 0 && (
        <Notice>
          {count(recovered, "take")} recorded when this page was closed{" "}
          {recovered === 1 ? "was" : "were"} recovered from what the phone kept
          every ten seconds. The last seconds before it closed are not in it.
        </Notice>
      )}
      {kept.length > 0 && (
        <div className="remote-card">
          <h2 className="remote-card-title">
            {count(kept.length, "take")} kept on this phone
          </h2>
          <ul className="remote-list">
            {kept.map((take) => (
              <li key={take.key}>
                <p className="remote-line">{take.sheet.name ?? "Take"}</p>
                <p className="remote-meta">{keptLine(take)}</p>
                <div className="remote-actions">
                  {stateOf(take) !== "refused" && (
                    <button
                      type="button"
                      className="remote-button"
                      disabled={moving || item?.key === take.key}
                      onClick={() => resume(take)}
                    >
                      {item?.key === take.key ? "Chosen" : "Choose"}
                    </button>
                  )}
                  <Confirmed
                    label="Discard"
                    confirm="Discard this take"
                    tone="bad"
                    disabled={moving}
                    onConfirm={() =>
                      void forgetTake(take.key).then(() => {
                        if (item?.key === take.key) reset(null);
                        reread();
                      })
                    }
                  />
                </div>
              </li>
            ))}
          </ul>
        </div>
      )}
      <div className="remote-segments" role="group" aria-label="What to send">
        {(
          [
            ["record", "Record"],
            ["file", "Choose a file"],
          ] as const
        ).map(([value, label]) => (
          <button
            key={value}
            type="button"
            className="remote-segment"
            aria-pressed={source === value}
            disabled={moving || recording}
            onClick={() => setSource(value)}
          >
            {label}
          </button>
        ))}
      </div>
      {source === "record" ? (
        <RecordPanel
          onTake={(take) => void recorded(take)}
          disabled={moving}
          onRecording={setRecording}
        />
      ) : (
        <>
          <label className="remote-field">
            <span>Sound file</span>
            <input
              type="file"
              disabled={moving || recording}
              accept="audio/*,.wav,.flac,.mp3,.m4a,.aac,.aiff,.caf,.ogg,.webm"
              onChange={(event) => choose(event.target.files?.[0] ?? null)}
            />
          </label>
          <p className="remote-meta">
            A voice memo: in Voice Memos, share it and save it to Files, then
            choose it here.
          </p>
        </>
      )}
      {keepFailed && (
        <Notice tone="bad">
          This phone could not keep the take: it lives only while this page is
          open. Send it now.
        </Notice>
      )}
      {item && (
        <p className="remote-meta">
          To send: {item.name} · {bytesText(item.blob.size)}
          {item.kept ? " · kept on this phone until Khipu receives it" : ""}
        </p>
      )}
      <label className="remote-field">
        <span>This device</span>
        <input
          type="text"
          maxLength={80}
          autoComplete="off"
          placeholder="A name you give this phone"
          value={device}
          onChange={(event) => setDevice(event.target.value)}
        />
      </label>
      <label className="remote-field">
        <span>Note (kept with the arrival)</span>
        <textarea
          rows={3}
          maxLength={1000}
          value={note}
          onChange={(event) => setNote(event.target.value)}
        />
      </label>
      <p className="remote-meta">
        Khipu keeps the name, this device's label, the note and the microphone's
        treatment as declared by the phone, never as measured. The note can be
        corrected in Queue until its first listening.
      </p>
      {!received && (
        <div className="remote-actions">
          <button
            type="button"
            className="remote-button"
            data-kind="primary"
            disabled={
              !item || moving || (delivery.step === "failed" && !delivery.again)
            }
            onClick={() => void send()}
          >
            {delivery.step === "failed" && delivery.again
              ? "Send again"
              : "Send to Khipu"}
          </button>
          {delivery.step === "sending" && (
            <button
              type="button"
              className="remote-button"
              data-kind="quiet"
              onClick={() => {
                // Cancelled by the operator: it waits, unsent, and nothing sends it by itself.
                if (item?.kept)
                  void updateTake(item.key, { state: "unsent" }).then(reread);
                controller.current?.abort();
                setDelivery({ step: "idle" });
              }}
            >
              Cancel
            </button>
          )}
        </div>
      )}
      {delivery.step === "checking" && <Notice>Reading the sound…</Notice>}
      {delivery.step === "sending" && (
        <div className="remote-progress">
          <progress max={delivery.total || 1} value={delivery.sent} />
          <span role="status">
            Sending {bytesText(delivery.sent)} of {bytesText(delivery.total)}.
            Other screens can be opened meanwhile.
          </span>
        </div>
      )}
      {delivery.step === "failed" && (
        <Notice tone="bad">
          {delivery.error}
          {delivery.again
            ? ". Sending again uses the same key, so nothing is received twice."
            : ". Khipu will not take it as it is."}
          {item?.kept
            ? delivery.again
              ? " The take stays on this phone until Khipu receives it."
              : " It stays on this phone until you discard it."
            : ""}
        </Notice>
      )}
      {received && (
        <>
          <Notice>
            {delivery.step === "received" && delivery.replayed
              ? "Khipu already held this sound: "
              : "Received: "}
            {describeArrival(received)}
          </Notice>
          {placed ? (
            <>
              <Notice>Queued: {placed}</Notice>
              <div className="remote-actions">
                <button
                  type="button"
                  className="remote-button"
                  onClick={() => open("now")}
                >
                  See it in Now
                </button>
                <button
                  type="button"
                  className="remote-button"
                  data-kind="quiet"
                  onClick={() => {
                    setNote("");
                    reset(null);
                  }}
                >
                  Send another
                </button>
              </div>
            </>
          ) : presets === null ? (
            <Notice tone={presetsError ? "bad" : undefined}>
              {presetsError || "Reading the presets…"}
            </Notice>
          ) : (
            <OrderControls
              presets={presets}
              arrival={received}
              device={device.trim()}
              onPlaced={setPlaced}
            />
          )}
        </>
      )}
    </section>
  );
}
