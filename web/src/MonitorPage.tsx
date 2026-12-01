import { MonitoringPanel } from "./MonitoringPanel";
import { PageHead } from "./ui";

export default function MonitorPage() {
  return (
    <main id="main" className="monitor-page">
      <PageHead
        title="Monitor"
        sub="operations · runs · swarms · model activity"
      />
      <MonitoringPanel />
    </main>
  );
}
