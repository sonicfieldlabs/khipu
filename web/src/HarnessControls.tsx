import {
  createContext,
  useContext,
  useEffect,
  useState,
  type ReactNode,
} from "react";
import { useLocalControls } from "./useLocalControls";
import { usePrivateRead, usePrivateAction } from "./usePrivateRead";
import { workspaceContext } from "./workspaceContext";
import { harnessName } from "./ListeningAccounts";
import {
  budgetProblem,
  harnessApi,
  keyOf,
  type Allowance,
  type Choice,
  type DirectId,
  type Discovery,
  type Offer,
  type Usage,
} from "./harness";
import type { HarnessRole } from "./khipuSettings";

export function useUsage() {
  const local = useLocalControls();
  return usePrivateRead<Usage>({
    enabled: local && !!workspaceContext(),
    key: "operator-harness-usage",
    interval: (v) =>
      v?.jobs?.some((j) =>
        ["dispatching", "cancelling", "reserved"].includes(j.status),
      )
        ? 2500
        : 15000,
    load: (signal) => harnessApi("usage", { signal }),
  });
}

type Catalogs = Partial<Record<DirectId, Discovery>>;
function useHarnessState() {
  const usage = useUsage();
  const [catalogs, set] = useState<Catalogs>({});
  const action = usePrivateAction();
  const [checking, setChecking] = useState<DirectId>();
  const allowances = usage.value?.allowances ?? [];
  useEffect(() => {
    const clear = () => set({});
    window.addEventListener("khipu-workspace-change", clear);
    return () => window.removeEventListener("khipu-workspace-change", clear);
  }, []);
  function discover(id: DirectId) {
    setChecking(id);
    set((previous) => ({ ...previous, [id]: undefined }));
    void action.run(async (signal) => {
      const value = await harnessApi<Discovery>(id + "/discover", {
        method: "POST",
        signal,
        timeout: 45000,
      });
      if (
        !Array.isArray(value.models) ||
        !Array.isArray(value.text_models?.reasoning) ||
        !Array.isArray(value.text_models?.decision)
      )
        throw Error("Incomplete discovery. Check the installed Khipu version.");
      if (!signal.aborted) set((previous) => ({ ...previous, [id]: value }));
      void usage.revalidate();
    });
  }
  return { usage, catalogs, checking, action, allowances, discover };
}
const Context = createContext<ReturnType<typeof useHarnessState> | null>(null);
export function HarnessProvider({ children }: { children: ReactNode }) {
  const state = useHarnessState();
  return <Context.Provider value={state}>{children}</Context.Provider>;
}
export const useHarnesses = () => useContext(Context);
export function useOffers<R extends HarnessRole>(role: R): Offer<R>[] {
  const context = useHarnesses();
  const offers: Offer<R>[] = [];
  for (const a of context?.allowances ?? []) {
    const c = context?.catalogs[a.harness_id];
    if (!c) continue;
    const rows =
      role === "listening"
        ? c.models
        : c.text_models[role as "reasoning" | "decision"];
    for (const r of rows) {
      const t = r.capability?.target;
      if (
        t?.harness_id === a.harness_id &&
        t.role === role &&
        t.provider_id === a.provider &&
        r.efforts?.length
      )
        offers.push(r as Offer<R>);
    }
  }
  return offers;
}
const number = (n: number) => n.toLocaleString("en-US");
export function Balance({ value: a }: { value: Allowance }) {
  if (!a.remaining)
    return <span className="h-warning">Subscription limits unavailable</span>;
  return (
    <div className="h-balance">
      <span>
        {number(a.remaining.calls)} {a.remaining.calls === 1 ? "call" : "calls"}{" "}
        left
      </span>
      <span>{number(a.remaining.audio_ms / 1000)} s audio</span>
      <span>{number(a.remaining.tokens)} tokens</span>
      <span>
        {number(a.slots)} {a.slots === 1 ? "slot" : "slots"} free
      </span>
      <span>
        {number(a.tokens_per_turn)} tokens reserved per turn ·{" "}
        {a.deadline_seconds} s deadline
      </span>
      {!!a.held_tokens && (
        <span className="h-warning">{number(a.held_tokens)} tokens held</span>
      )}
      {!!a.unknown && (
        <strong className="h-warning">
          {a.unknown} unconfirmed · review before resubmitting
        </strong>
      )}
    </div>
  );
}
export function Providers({ settings = false }: { settings?: boolean }) {
  const ctx = useHarnesses();
  if (!ctx) return null;
  const { catalogs, checking, action, discover, allowances, usage } = ctx;
  if (!settings && !allowances.length) return null;
  return (
    <section className="h-band" aria-label="Direct providers">
      {settings && (
        <>
          <h3>Direct providers</h3>
          <p>
            Oída handles ordinary listening. Choose a direct provider for a
            separate WAV audition or for individual text stages. Discovery
            contacts the signed-in account. It sends no listening material.
          </p>
        </>
      )}
      {(["codex", "antigravity"] as const).map((id) => {
        const allowance = allowances.find((a) => a.harness_id === id);
        if (!settings && !allowance) return null;
        const catalog = allowance && catalogs[id];
        return (
          <div className="h-line" key={id}>
            <div>
              <strong>{harnessName(id)}</strong> ·{" "}
              {id === "codex" ? "OpenAI" : "Google"}
              {" · "}
              {!allowance
                ? usage.value
                  ? "disabled"
                  : "registration unavailable"
                : catalog
                  ? `${catalog.version} · ${catalog.models.length} audio · ${catalog.text_models.reasoning.length} inquiry · ${catalog.text_models.decision.length} decision`
                  : "registered · account unchecked"}
              {allowance && <Balance value={allowance} />}
            </div>
            {allowance && (
              <button
                type="button"
                disabled={action.busy || !allowance.remaining}
                onClick={() => discover(id)}
              >
                {checking === id && action.busy
                  ? "Checking…"
                  : catalog
                    ? "Refresh"
                    : "Discover"}{" "}
                {harnessName(id)}
              </button>
            )}
          </div>
        );
      })}
      {action.error && <p role="alert">{action.error}</p>}
      {usage.error && <p role="alert">{usage.error.message}</p>}
      {settings ? (
        <details>
          <summary>Registration and limits</summary>
          <p>
            On the station Mac, sign in through each CLI. Configure the private
            workspace registration and subscription limits under{" "}
            <code>khipu-harnesses</code> in the station trial root, then restart
            Khipu. Keep credentials outside Khipu. Use the loopback operator
            connection to discover models.
          </p>
          <p>
            These are station limits shared across workspaces. The provider can
            impose other limits and retain submissions. Model listings describe
            advertised support. Check the execution receipt for the model
            actually used.
          </p>
        </details>
      ) : (
        <small>
          Discovery checks a signed-in account. Limits are shared across
          workspaces.
        </small>
      )}
    </section>
  );
}

export function ModelChoice<R extends HarnessRole>({
  role,
  selection,
  change,
  label,
  empty = "Choose a model",
  disabled = false,
}: {
  role: R;
  selection: Choice<R> | null;
  change: (choice: Choice<R> | null) => void;
  label: string;
  empty?: string;
  disabled?: boolean;
}) {
  const offers = useOffers(role);
  const key = selection ? keyOf(selection.target) : "";
  const match = offers.find((r) => keyOf(r.capability.target) === key);
  const a = useHarnesses()?.allowances.find(
    (a) => a.harness_id === selection?.target.harness_id,
  );
  return (
    <div className="h-select">
      <label>
        {label}
        <select
          value={key}
          disabled={disabled || (!selection && !offers.length)}
          onChange={(e) => {
            const row = offers.find(
              (r) => keyOf(r.capability.target) === e.target.value,
            );
            change(
              row
                ? {
                    target: row.capability.target,
                    effort: row.default_effort ?? "",
                  }
                : null,
            );
          }}
        >
          <option value="">{empty}</option>
          {selection && !match && (
            <option disabled value={key}>
              {harnessName(selection.target.harness_id)} ·{" "}
              {selection.target.model_id} · rediscover
            </option>
          )}
          {offers.map((row) => (
            <option
              value={keyOf(row.capability.target)}
              key={keyOf(row.capability.target)}
            >
              {harnessName(row.capability.target.harness_id)} ·{" "}
              {row.capability.target.model_id}
            </option>
          ))}
        </select>
      </label>
      {selection && (
        <label>
          Effort
          <select
            aria-label={label + " effort"}
            disabled={disabled || !match}
            value={selection.effort}
            onChange={(e) => change({ ...selection, effort: e.target.value })}
          >
            <option value="" disabled>
              Choose effort
            </option>
            {!match?.efforts.includes(selection.effort) && selection.effort && (
              <option disabled value={selection.effort}>
                {selection.effort} · unchecked
              </option>
            )}
            {match?.efforts.map((e) => (
              <option key={e} value={e}>
                {e}
              </option>
            ))}
          </select>
        </label>
      )}
      {selection && (
        <div className="h-meta">
          <span>
            External · {selection.target.provider_id} ·{" "}
            {selection.target.deployment_id}
            {match?.capability.verified === false ? " · advertised" : ""}
          </span>
          {budgetProblem(a) && (
            <span className="h-warning">{budgetProblem(a)}</span>
          )}
        </div>
      )}
    </div>
  );
}
