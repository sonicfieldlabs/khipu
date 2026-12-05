import { useRef, useState } from "react";
import { deliveryKey, type Arrival } from "../arrivals";
import {
  describeItem,
  describePreview,
  placeOrder,
  previewOrder,
  type QueueOrder,
  type QueuePreset,
  type QueuePreview,
} from "../listeningQueue";
import { orderId } from "./remoteApi";
import {
  Notice,
  spanWindow,
  useAction,
  wholeNumber,
  type Span,
} from "./remoteShared";

/** Order a listening of an arrival: always queued; the transport starts it when Khipu is free. */
export function OrderControls({
  presets,
  arrival,
  device,
  onPlaced,
  label = "Listen",
}: {
  presets: QueuePreset[];
  arrival: Arrival;
  device: string;
  onPlaced: (text: string) => void;
  label?: string;
}) {
  const runs = presets.filter((preset) => preset.kind === "run");
  const [preset, setPreset] = useState(runs[0]?.id ?? presets[0]?.id ?? "");
  const [span, setSpan] = useState<Span>({
    mode: "first",
    start: 0,
    seconds: null,
  });
  const last = Math.max(0, Math.floor(arrival.measured.duration_seconds) - 1);
  const [preview, setPreview] = useState<QueuePreview | null>(null);
  const [pending, setPending] = useState<QueueOrder | null>(null);
  const action = useAction();
  const chosen = presets.find((item) => item.id === preset);
  // One request id per choice: pressing again after a lost answer finds the order it made.
  const request = useRef(orderId(deliveryKey()));
  const change = () => {
    request.current = orderId(deliveryKey());
    setPreview(null);
    setPending(null);
  };
  const order = (): QueueOrder => ({
    preset,
    arrival_id: arrival.id,
    request_id: request.current,
    window: spanWindow(span),
    ...(device ? { device_label: device } : {}),
  });
  const placedNow = (text: string) => {
    change();
    onPlaced(text);
  };
  if (!presets.length)
    return <Notice>Save a preset at the desk to listen from here.</Notice>;
  return (
    <div className="remote-order">
      <label className="remote-field">
        <span>Preset</span>
        <select
          value={preset}
          onChange={(event) => {
            setPreset(event.target.value);
            change();
          }}
        >
          {presets.map((item) => (
            <option key={item.id} value={item.id}>
              {item.name}
              {item.kind === "program" ? " (program)" : ""}
            </option>
          ))}
        </select>
      </label>
      <fieldset className="remote-field">
        <legend>What to hear</legend>
        <label className="remote-choice">
          <input
            type="radio"
            name={`window-${arrival.id}`}
            checked={span.mode === "first"}
            onChange={() => {
              setSpan({ ...span, mode: "first" });
              change();
            }}
          />
          The first seconds
        </label>
        <label className="remote-choice">
          <input
            type="radio"
            name={`window-${arrival.id}`}
            checked={span.mode === "at"}
            onChange={() => {
              setSpan({ ...span, mode: "at" });
              change();
            }}
          />
          From a chosen second
        </label>
        <label className="remote-choice">
          <input
            type="radio"
            name={`window-${arrival.id}`}
            checked={span.mode === "whole"}
            disabled={chosen?.kind === "program"}
            onChange={() => {
              setSpan({ ...span, mode: "whole" });
              change();
            }}
          />
          The whole sound, window by window
        </label>
        {span.mode === "at" && (
          <label className="remote-field remote-inline">
            <span>From second</span>
            <input
              type="number"
              inputMode="numeric"
              min={0}
              max={last}
              value={span.start}
              onChange={(event) => {
                setSpan({
                  ...span,
                  start: wholeNumber(event.target.value, 0, last) ?? 0,
                });
                change();
              }}
            />
          </label>
        )}
        <label className="remote-field remote-inline">
          <span>
            {span.mode === "whole" ? "Seconds per window" : "Seconds"}
          </span>
          <input
            type="number"
            inputMode="numeric"
            min={1}
            max={60}
            placeholder="the preset's"
            value={span.seconds ?? ""}
            onChange={(event) => {
              setSpan({
                ...span,
                seconds: wholeNumber(event.target.value, 1, 60),
              });
              change();
            }}
          />
        </label>
        <p className="remote-meta">
          The sound lasts {arrival.measured.duration_seconds.toFixed(1)} s. Left
          empty, the seconds are the preset's own, at most 60 a listening.
        </p>
      </fieldset>
      {preview && pending && (
        <div className="remote-preview" role="status">
          <p>{describePreview(preview)}</p>
          <div className="remote-actions">
            <button
              type="button"
              className="remote-button"
              data-tone={preview.outside.length ? "bad" : undefined}
              disabled={action.busy}
              onClick={() =>
                void action.run(async () => {
                  const item = await placeOrder({
                    ...pending,
                    confirm_outside: preview.outside.length > 0,
                  });
                  placedNow(describeItem(item));
                })
              }
            >
              {preview.outside.length ? "Confirm and queue" : "Queue it"}
            </button>
            <button
              type="button"
              className="remote-button"
              data-kind="quiet"
              onClick={change}
            >
              Not now
            </button>
          </div>
        </div>
      )}
      {!pending && (
        <div className="remote-actions">
          <button
            type="button"
            className="remote-button"
            data-kind="primary"
            disabled={action.busy || !preset}
            onClick={() =>
              void action.run(async () => {
                const asked = order();
                const looked = await previewOrder(asked);
                // Said before anything is queued: how many passes, and what leaves the envelope.
                if (looked.outside.length || (looked.passes ?? 1) > 1) {
                  setPreview(looked);
                  setPending(asked);
                  return;
                }
                placedNow(describeItem(await placeOrder(asked)));
              })
            }
          >
            {action.busy ? "Ordering…" : label}
          </button>
        </div>
      )}
      {action.error && <Notice tone="bad">{action.error}</Notice>}
    </div>
  );
}
