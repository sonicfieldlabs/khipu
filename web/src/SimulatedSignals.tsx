import { useState } from "react";
import { request } from "./api";
import { useKhipu } from "./KhipuContext";

type Signal = {
  key: string;
  label: string;
  duration: number;
  receipt: unknown;
};
const base = "/api/owner/generation/simulated";
export function SimulatedSignals() {
  const { setOptions } = useKhipu();
  const [model, setModel] = useState("additive");
  const [rate, setRate] = useState(192000);
  const [duration, setDuration] = useState(1);
  const [seed, setSeed] = useState(42);
  const [parameters, setParameters] = useState(
    '{"frequencies":[1000,40000],"partials":[1,1],"gain":0.2,"gaps":[],"clock_ppm":0}',
  );
  const [signals, setSignals] = useState<Signal[]>([]);
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  async function perform(action: () => Promise<void>) {
    setBusy(true);
    try {
      await action();
    } catch (e) {
      setStatus(e instanceof Error ? e.message : "Simulation unavailable");
    } finally {
      setBusy(false);
    }
  }
  return (
    <details className="source-card simulated-signals">
      <summary>Simulated signals · aperture tests</summary>
      <p>
        Designed digital waveforms with retained parameters and seed. Gaps are
        zero-filled intervals; clock perturbation changes oscillator time. These
        tests provide no evidence about a physical room or audibility.
      </p>
      <label>
        Waveform
        <select
          value={model}
          onChange={(e) => {
            const next = e.target.value;
            setModel(next);
            setParameters(
              JSON.stringify(
                next === "additive"
                  ? {
                      frequencies: [1000, 40000],
                      partials: [1, 1],
                      gain: 0.2,
                      gaps: [],
                      clock_ppm: 0,
                    }
                  : next === "chirp"
                    ? {
                        frequency: 100,
                        end_frequency: 10000,
                        gain: 0.2,
                        gaps: [],
                        clock_ppm: 0,
                      }
                    : {
                        low_frequency: 1000,
                        high_frequency: 10000,
                        components: 64,
                        gain: 0.2,
                        gaps: [],
                        clock_ppm: 0,
                      },
              ),
            );
          }}
        >
          <option value="additive">Sum of partials</option>
          <option value="chirp">Linear chirp</option>
          <option value="band-noise">Seeded noise band</option>
        </select>
      </label>
      <label>
        Sample rate
        <select value={rate} onChange={(e) => setRate(Number(e.target.value))}>
          {[44100, 48000, 96000, 192000].map((r) => (
            <option key={r} value={r}>
              {r} Hz
            </option>
          ))}
        </select>
      </label>
      <label>
        Duration (seconds)
        <input
          type="number"
          min={0.1}
          max={30}
          step={0.1}
          value={duration}
          onChange={(e) => setDuration(Number(e.target.value))}
        />
      </label>
      <label>
        Seed
        <input
          type="number"
          min={0}
          max={4294967294}
          value={seed}
          onChange={(e) => setSeed(Number(e.target.value))}
        />
      </label>
      <label>
        Oscillator parameters (JSON)
        <textarea
          rows={5}
          maxLength={8192}
          value={parameters}
          onChange={(e) => setParameters(e.target.value)}
        />
      </label>
      <p>
        Frequencies are in Hz. Gain: 0–1. Gaps: up to 32 [start, end] intervals
        in seconds. Clock perturbation: −1000 to 1000 ppm. Components must
        remain below Nyquist after perturbation.
      </p>
      <button
        disabled={busy}
        onClick={() =>
          void perform(async () => {
            const p: unknown = JSON.parse(parameters);
            if (!p || typeof p !== "object" || Array.isArray(p))
              throw new Error("Parameters must be a JSON object");
            const result = await request<{ job_id: string }>(`${base}/render`, {
              body: {
                model,
                duration,
                seed,
                parameters: { ...p, sample_rate: rate },
              },
            });
            setStatus(
              `Queued ${result.job_id}. Check Jobs, then refresh designed signals when complete.`,
            );
          })
        }
      >
        Render designed signal
      </button>
      <button
        disabled={busy}
        onClick={() =>
          void perform(async () => {
            const result = await request<{ sources: Signal[]; total: number }>(
              `${base}/sources`,
            );
            setSignals(result.sources);
            setStatus(
              result.total
                ? `Showing ${result.sources.length} of ${result.total} designed signals.`
                : "No retained designed signals yet.",
            );
          })
        }
      >
        Refresh designed signals
      </button>
      {signals.map((s) => (
        <div key={s.key}>
          <button
            onClick={() => {
              setOptions((o) => ({
                ...o,
                source: {
                  ...o.source,
                  kind: "simulated",
                  ref: s.key,
                  label: s.label,
                  folder_sweep: undefined,
                  start_seconds: 0,
                },
              }));
              setStatus(
                "Selected designed signal. Choose an aperture and start Listening when ready.",
              );
            }}
          >
            Select {s.label} · {s.duration} s
          </button>
          <details>
            <summary>Design receipt</summary>
            <pre>{JSON.stringify(s.receipt, null, 2)}</pre>
          </details>
        </div>
      ))}
      <p>
        Optional room rendering uses GERM’s MASA Processing adapter with an
        authorized retained source, shoebox geometry and a new descendant
        receipt. See the local Phase 8 room-processing instructions.
      </p>
      {status && <p role="status">{status}</p>}
    </details>
  );
}
