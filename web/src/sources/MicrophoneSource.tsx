import { useEffect, useRef, useState } from "react";
import { captureKeepaliveCleanup, requestBytes } from "../api";
import { useKhipu } from "../KhipuContext";
import type { SourceChange } from "../listeningSource";
import { StatusChip } from "../ui";
import {
  callSource,
  sourceErrorMessage,
  SOURCES_BASE,
  type Device,
  type Input,
} from "./sourcesApi";

export function Microphone({
  reset,
  onSourceChange,
}: {
  reset: number;
  onSourceChange: SourceChange;
}) {
  const { choices, choose, sourceMode, catalog } = useKhipu();
  const devices = catalog.devices;
  const device = choices.microphone?.ref || "";
  const setDevice = (value: React.SetStateAction<string>) => {
    const id = typeof value === "function" ? value(device) : value;
    choose("microphone", {
      ref: id,
      label: devices.find((d) => d.id === id)?.label || id,
    });
  };
  const [input, setInput] = useState<Input | null>(null);
  const [systemOutput, setSystemOutput] = useState<{
    status: string;
    reason?: string;
    device?: Device;
  } | null>(null);
  useEffect(() => {
    if (sourceMode !== 3) return;
    let active = true;
    void callSource<{ status: string; reason?: string; device?: Device }>(
      "/system-output",
    )
      .then((value) => {
        if (active) setSystemOutput(value);
      })
      .catch(() => {
        if (active)
          setSystemOutput({
            status: "unavailable",
            reason: "System output is unavailable from the listening service.",
          });
      });
    return () => {
      active = false;
    };
  }, [sourceMode, devices]);
  useEffect(() => {
    onSourceChange(
      input?.active && input.state === "receiving" && input.device.id === device
        ? { kind: "microphone", ref: input.id, label: input.device.label }
        : null,
    );
  }, [
    input?.id,
    input?.active,
    input?.state,
    input?.device.label,
    device,
    onSourceChange,
  ]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [monitor, setMonitor] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const session = useRef<string | null>(null);
  const releaseSession = useRef<(() => void) | null>(null);
  const polling = useRef<AbortController | null>(null);
  const context = useRef<AudioContext | null>(null);
  const lastChunk = useRef(-1);
  const nextTime = useRef(0);
  const generation = useRef(0);
  const alive = useRef(true);
  const closeMonitor = () => {
    const audio = context.current;
    context.current = null;
    if (audio) void audio.close();
    setMonitor(false);
    nextTime.current = 0;
  };
  async function stop() {
    generation.current++;
    closeMonitor();
    const id = session.current;
    if (!id) return;
    session.current = null;
    releaseSession.current = null;
    polling.current?.abort();
    setInput(null);
    setBusy(true);
    try {
      await callSource(`/mic/${id}/stop`, {});
      setError("");
    } catch (e) {
      setError(
        `${sourceErrorMessage(e)}. Monitoring is muted; the Mac lease stops capture within 45 seconds without updates.`,
      );
    } finally {
      session.current = null;
      setInput(null);
      setBusy(false);
    }
  }
  const lastReset = useRef(reset);
  useEffect(() => {
    if (lastReset.current === reset) return;
    lastReset.current = reset;
    void stop();
  }, [reset]);
  useEffect(() => {
    alive.current = true;
    const release = () => {
      generation.current++;
      releaseSession.current?.();
      session.current = null;
      releaseSession.current = null;
      polling.current?.abort();
      if (context.current) void context.current.close();
      context.current = null;
      if (alive.current) {
        setInput(null);
        setMonitor(false);
        setBusy(false);
      }
    };
    window.addEventListener("pagehide", release);
    window.addEventListener("khipu-workspace-change", release);
    return () => {
      alive.current = false;
      generation.current++;
      release();
      if (context.current) void context.current.close();
      window.removeEventListener("pagehide", release);
      window.removeEventListener("khipu-workspace-change", release);
    };
  }, []);
  async function refresh() {
    setBusy(true);
    setError("");
    try {
      await catalog.refreshDevices();
      setLoaded(true);
    } catch (e) {
      setError(sourceErrorMessage(e));
    } finally {
      setBusy(false);
    }
  }
  useEffect(() => {
    if (!devices.length) return;
    const chosen = devices.find((v) => v.id === device) || devices[0];
    if (chosen && chosen.id !== device)
      choose("microphone", { ref: chosen.id, label: chosen.label });
    setLoaded(true);
  }, [devices, device]);
  async function start(system = false) {
    const selected = system
      ? systemOutput?.device
      : devices.find((d) => d.id === device);
    if (!selected) return;
    if (system)
      choose("microphone", { ref: selected.id, label: selected.label });
    setBusy(true);
    setError("");
    const epoch = ++generation.current;
    try {
      const result = await callSource<Input>(
        system ? "/system-output/start" : "/mic/start",
        {
          device_id: selected.id,
          device_label: selected.label,
        },
      );
      if (!alive.current || generation.current !== epoch) {
        void callSource(`/mic/${result.id}/stop`, {}).catch(() => {});
        return;
      }
      lastChunk.current = -1;
      session.current = result.id;
      releaseSession.current = captureKeepaliveCleanup(
        SOURCES_BASE + `/mic/${result.id}/stop`,
      );
      setInput(result);
    } catch (e) {
      setError(sourceErrorMessage(e));
    } finally {
      setBusy(false);
    }
  }
  useEffect(() => {
    if (!input?.id) return;
    const id = input.id;
    const controller = new AbortController();
    polling.current = controller;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const status = await callSource<Input>(
          `/mic/${id}/status`,
          {},
          controller.signal,
        );
        if (controller.signal.aborted || session.current !== id) return;
        setInput(status);
        if (status.error) {
          setError(status.error);
          closeMonitor();
          return;
        }
        const audio = context.current;
        if (audio) {
          const pending = status.chunks.filter(
            (c) => c.sequence > lastChunk.current,
          );
          for (const chunk of pending.slice(-3)) {
            const data = await requestBytes(
              SOURCES_BASE +
                `/mic/${encodeURIComponent(id)}/chunks/${chunk.sequence}`,
              {
                signal: controller.signal,
                limit: 16 * 1024 * 1024,
                fallback: "Could not read microphone audio chunk",
              },
            );
            const decoded = await audio.decodeAudioData(
              data.buffer.slice(
                data.byteOffset,
                data.byteOffset + data.byteLength,
              ) as ArrayBuffer,
            );
            if (controller.signal.aborted || context.current !== audio) return;
            const node = audio.createBufferSource();
            node.buffer = decoded;
            node.connect(audio.destination);
            if (
              nextTime.current < audio.currentTime ||
              nextTime.current > audio.currentTime + 8
            )
              nextTime.current = audio.currentTime + 0.1;
            node.start(nextTime.current);
            nextTime.current += decoded.duration;
            lastChunk.current = chunk.sequence;
          }
        } else lastChunk.current = status.chunks.at(-1)?.sequence ?? -1;
      } catch (e) {
        if (!controller.signal.aborted) {
          setError(sourceErrorMessage(e));
          closeMonitor();
        }
      } finally {
        if (!controller.signal.aborted && session.current === id)
          timer = setTimeout(poll, 1000);
      }
    }
    void poll();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [input?.id]);
  useEffect(() => {
    if (sourceMode === 3 && !loaded && !busy && !devices.length) void refresh();
  }, [sourceMode, loaded]);
  useEffect(() => {
    if (input?.active && input.device.id !== device) void stop();
  }, [device]);
  const chunk = input?.chunks.at(-1);
  const level = chunk?.rms_dbfs;
  return (
    <article className="source-card">
      <div className="source-card-heading">
        <StatusChip active={input?.state === "receiving"}>
          {input?.state ?? "Closed"}
        </StatusChip>
        <div className="source-actions">
          {!!devices.length && (
            <button
              disabled={busy}
              onClick={() => void (input ? stop() : start())}
            >
              {input ? "Close input" : "Open input"}
            </button>
          )}
          <button disabled={busy || !!input} onClick={() => void refresh()}>
            {busy && !input ? "Working…" : "Refresh Mac inputs"}
          </button>
        </div>
      </div>
      {loaded && !devices.length && (
        <p>
          No audio inputs found on the Mac. Connect your interface, then
          refresh.
        </p>
      )}
      {systemOutput && (
        <div className="source-actions">
          <button
            disabled={busy || !!input || systemOutput.status !== "available"}
            onClick={() => void start(true)}
          >
            What is playing · open system output
          </button>
          <small>
            {systemOutput.status === "available"
              ? "Temporary buffer; record-only memory. Monitoring is disabled."
              : systemOutput.reason}
          </small>
        </div>
      )}
      {!!devices.length && (
        <>
          <label htmlFor="mac-input">Mac audio device</label>
          <select
            id="mac-input"
            value={device}
            disabled={!!input || busy}
            onChange={(e) => setDevice(e.target.value)}
          >
            {devices.map((d) => (
              <option key={d.id} value={d.id}>
                {d.label}
              </option>
            ))}
          </select>
          {input?.active && input.source_type !== "system_output" && (
            <div className="source-actions">
              <button
                aria-pressed={monitor}
                onClick={() => {
                  if (monitor) closeMonitor();
                  else if (!context.current) {
                    const audio = new AudioContext();
                    context.current = audio;
                    void audio
                      .resume()
                      .then(() => {
                        if (context.current === audio) setMonitor(true);
                        else void audio.close();
                      })
                      .catch((e) => {
                        if (context.current === audio) {
                          setError(sourceErrorMessage(e));
                          closeMonitor();
                        } else void audio.close();
                      });
                  }
                }}
              >
                {monitor ? "Mute monitor" : "Monitor audio"}
              </button>
            </div>
          )}
        </>
      )}
      {input && (
        <>
          <label htmlFor="mac-level">
            Input level{" "}
            {typeof level === "number"
              ? `${level.toFixed(1)} dBFS`
              : "· awaiting audio"}
          </label>
          <meter
            id="mac-level"
            min={-60}
            max={0}
            value={
              typeof level === "number"
                ? Math.max(-60, Math.min(0, level))
                : -60
            }
          />
          <small className="source-detail">
            {chunk &&
              `${chunk.sample_rate.toLocaleString()} Hz · ${chunk.channels} channels · captured on the Mac · `}
            {monitor
              ? "Monitoring with a short buffer; use headphones to avoid feedback."
              : "Monitor muted; the Mac input remains open."}{" "}
            Only the latest 20 seconds remain in the input buffer.
          </small>
        </>
      )}
      {error && (
        <p role="alert" className="source-error">
          {error}
        </p>
      )}
    </article>
  );
}
