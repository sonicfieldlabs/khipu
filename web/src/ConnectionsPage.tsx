import { useEffect, useState } from "react";
import { AgentAccessPanel } from "./AgentAccessPanel";
import { AudioDecisionsPanel } from "./AudioDecisionsPanel";
import { stationUI } from "./features";
import { RelayPanel } from "./RelayPanel";
import { runtime as readRuntime, type Runtime } from "./runtime";
import { StationPanel } from "./StationPanel";
import { PageHead } from "./ui";

/** Connections (DESIGN.md §13.4): the phone, agents, audio decisions, the relay and Station sharing. */
export default function ConnectionsPage() {
  const [runtime, setRuntime] = useState<Runtime | null>(null);
  useEffect(() => {
    readRuntime()
      .then(setRuntime)
      .catch(() => {});
  }, []);
  return (
    <main id="main" className="settings-page connections-page">
      <PageHead
        title="Connections"
        sub="what reaches this Khipu, and what leaves it"
      />
      <section className="settings-band" aria-labelledby="phone-title">
        <h2 id="phone-title">The phone</h2>
        <p>
          Khipu Remote is this Khipu's page for the hand, at{" "}
          <a href="/remote">/remote</a> on the address the phone uses. It sends
          sounds, orders sessions and reads the line.
        </p>
        <p className="meta">
          This page was opened through {runtime?.ingress ?? "loopback"}. The
          devices that sent sounds are named on each arrival in Sources · Pools
          · remote.
        </p>
      </section>
      <section className="settings-band" aria-labelledby="agents-title">
        <h2 id="agents-title">Agents</h2>
        <AgentAccessPanel />
      </section>
      <section className="settings-band" aria-labelledby="decisions-title">
        <h2 id="decisions-title">Audio decisions</h2>
        <AudioDecisionsPanel />
      </section>
      <section className="settings-band" aria-labelledby="relay-title">
        <h2 id="relay-title">Relay</h2>
        <RelayPanel />
      </section>
      {stationUI && (
        <section className="settings-band" aria-labelledby="station-title">
          <h2 id="station-title">Station sharing</h2>
          <StationPanel />
        </section>
      )}
    </main>
  );
}
