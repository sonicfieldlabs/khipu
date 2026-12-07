import { useCallback, useEffect, useId, useRef, useState } from "react";
import { request } from "./api";

type Settings = {
  contract: string;
  revision: number;
  enabled: boolean;
  enabled_at: string | null;
  address: string | null;
  credential: { keychain: string } | null;
  reviewer_group: string | null;
  hand: {
    chains: boolean;
    accounts: boolean;
    moves: boolean;
    reports: boolean;
    persons_notes: boolean;
    audio: { radio: string; pools: string; remote: string; inputs: string };
  };
};
type Handoff = {
  session: string;
  state: "pending" | "handed" | "private" | "failed";
  reason: string | null;
  closed_at: string | null;
  attempts: number;
  receipt: string | null;
  settings_revision: number;
  /** What the receiver said of its weave: null when it did not say. */
  woven?: boolean | null;
  weave_reason?: string | null;
};
type State = {
  contract: string;
  settings: Settings;
  receiver: { at: string; answered: boolean; reason: string | null } | null;
  handoffs: Handoff[];
  not_built: string[];
};

const SWITCHES: [keyof Omit<Settings["hand"], "audio">, string][] = [
  ["chains", "The chain: each window's listening"],
  ["accounts", "Accounts (only those Akousmata grants)"],
  ["moves", "The session's moves"],
  ["reports", "Final reports"],
  ["persons_notes", "A person's notes, as the Station shares them"],
];
const stateText: Record<Handoff["state"], string> = {
  pending: "Waiting to be handed",
  handed: "Handed",
  private: "Private: not handed",
  failed: "Failed",
};

/**
 * The relay (docs/contracts/relay): a closed session handed once to a receiver on this computer.
 * Khipu names no site; the receiver is whatever program the owner runs at the address they set.
 */
export function RelayPanel() {
  const id = useId();
  const [state, setState] = useState<State | null>(null);
  const [address, setAddress] = useState("");
  const lastServerAddress = useRef<string | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const load = useCallback(async (syncAddress = false) => {
    try {
      const value = await request<State>("/api/owner/relay", {
        fallback: "The relay is unavailable",
      });
      if (value?.contract !== "khipu/relay-state/v1")
        throw new Error("The relay is unavailable from this Khipu");
      const nextAddress = value.settings.address ?? "";
      setState(value);
      setAddress((current) =>
        syncAddress ||
        lastServerAddress.current === null ||
        current === lastServerAddress.current
          ? nextAddress
          : current,
      );
      lastServerAddress.current = nextAddress;
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);
  useEffect(() => {
    void load(true);
  }, [load]);
  async function save(changes: Record<string, unknown>) {
    if (!state) return;
    setBusy(true);
    setError("");
    try {
      await request("/api/owner/relay/settings", {
        method: "PUT",
        body: { changes, expected_revision: state.settings.revision },
        fallback: "The relay settings were not saved",
      });
    } catch (e) {
      setError((e as Error).message);
    } finally {
      await load("address" in changes);
      setBusy(false);
    }
  }
  async function hand(session: string) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await request(
        `/api/owner/relay/sessions/${encodeURIComponent(session)}/hand`,
        {
          method: "POST",
        },
      );
    } catch (e) {
      setError((e as Error).message);
    } finally {
      await load();
      setBusy(false);
    }
  }
  if (!state)
    return <p role={error ? "alert" : undefined}>{error || "Reading…"}</p>;
  const s = state.settings;
  return (
    <div className="relay-panel">
      <fieldset disabled={busy}>
        <legend>The receiver</legend>
        <label htmlFor={`${id}-address`}>
          Address on this computer (http://127.0.0.1:port/path)
        </label>
        <div className="relay-address">
          <input
            id={`${id}-address`}
            value={address}
            spellCheck={false}
            onChange={(e) => setAddress(e.target.value)}
          />
          <button
            type="button"
            disabled={address === (s.address ?? "")}
            onClick={() => void save({ address: address || null })}
          >
            Save
          </button>
        </div>
        <label>
          <input
            type="checkbox"
            checked={s.enabled}
            onChange={(e) => void save({ enabled: e.target.checked })}
          />{" "}
          Hand every session that closes from now on
        </label>
        <small>
          Turning it on is your standing decision for each session that closes
          while these settings hold. A session marked private is never handed.
          {s.enabled_at
            ? ` On since ${new Date(s.enabled_at).toLocaleString()}.`
            : ""}
        </small>
      </fieldset>
      <fieldset disabled={busy}>
        <legend>What is handed by itself</legend>
        {SWITCHES.map(([key, label]) => (
          <label key={key}>
            <input
              type="checkbox"
              checked={s.hand[key]}
              onChange={(e) => void save({ hand: { [key]: e.target.checked } })}
            />{" "}
            {label}
          </label>
        ))}
        <dl className="settings-facts">
          <div>
            <dt>A station's audio</dt>
            <dd>never leaves this computer</dd>
          </div>
          <div>
            <dt>A pool's audio</dt>
            <dd>
              <select
                aria-label="A pool's audio"
                value={s.hand.audio.pools}
                onChange={(e) =>
                  void save({ hand: { audio: { pools: e.target.value } } })
                }
              >
                <option value="as_folder">as its folder says</option>
                <option value="never">never</option>
              </select>
            </dd>
          </div>
          <div>
            <dt>Audio from the phone</dt>
            <dd>
              <select
                aria-label="Audio from the phone"
                value={s.hand.audio.remote}
                onChange={(e) =>
                  void save({ hand: { audio: { remote: e.target.value } } })
                }
              >
                <option value="as_released">when released</option>
                <option value="never">never</option>
              </select>
            </dd>
          </div>
          <div>
            <dt>The computer's input</dt>
            <dd>none in this version</dd>
          </div>
        </dl>
      </fieldset>
      {error && <p role="alert">{error}</p>}
      <h3 className="micro-label">Hand-offs</h3>
      {state.receiver && (
        <p className="meta">
          The receiver {state.receiver.answered ? "answered" : "did not answer"}{" "}
          at {new Date(state.receiver.at).toLocaleString()}
          {state.receiver.reason ? ` · ${state.receiver.reason}` : ""}
        </p>
      )}
      {state.handoffs.length === 0 ? (
        <p className="meta">No session has closed since the relay was on.</p>
      ) : (
        <ul className="session-list">
          {state.handoffs.map((h) => (
            <li key={h.session}>
              <span className="mono">{h.session.slice(0, 12)}</span>
              <span className="status-chip">
                {h.state === "handed" && h.woven === false
                  ? "Handed, not woven"
                  : stateText[h.state]}
              </span>
              <span className="meta">
                {h.state === "handed"
                  ? `receipt ${h.receipt}${h.woven === false && h.weave_reason ? ` · ${h.weave_reason}` : ""}`
                  : (h.reason ?? "")}
                {h.attempts
                  ? ` · ${h.attempts} attempt${h.attempts === 1 ? "" : "s"}`
                  : ""}
              </span>
              {h.state === "failed" && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void hand(h.session)}
                >
                  Hand it again
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      <small>{state.not_built.join(" ")}</small>
    </div>
  );
}
