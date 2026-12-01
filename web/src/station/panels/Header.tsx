import type { Framing } from "../framing.ts";

export interface StationStatus {
  /** e.g. LIVE, REPLAY, OFFLINE. Never LIVE unless Khipu is reachable, sharing and working. */
  mark: string;
  detail: string;
  lit: boolean;
}

/** The Station's own header: the page's title, which the host names, and the status mark. */
export function Header({
  title,
  status,
  framing,
}: {
  title: string;
  status: StationStatus;
  framing: Framing;
}) {
  return (
    <header className="station-header">
      <div className="wordmark">
        {framing.eyebrow && <span className="eyebrow">{framing.eyebrow}</span>}
        <h1>{title}</h1>
      </div>
      {framing.tagline && <p className="tagline">{framing.tagline}</p>}
      <div className="status" role="status" aria-live="polite">
        <span
          className={status.lit ? "status-dot lit" : "status-dot"}
          aria-hidden="true"
        />
        <strong>{status.mark}</strong>
        <small>{status.detail}</small>
      </div>
    </header>
  );
}
