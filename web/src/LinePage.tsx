import { LineList } from "./LineList";
import { itemLabel, lineStateText } from "./listen";
import { Listening, LineFailure, useNow } from "./NowPage";
import { PageHead } from "./ui";

/** Line (DESIGN.md §13.4): what is heard, everything waiting and scheduled, what returns. */
export default function LinePage() {
  const { line, session, error, refresh } = useNow(3000, false);
  return (
    <main id="main" className="line-page">
      <PageHead
        title="Line"
        sub={
          line
            ? `transport ${line.transport} · one thing heard at a time`
            : error
              ? "line unavailable"
              : "reading…"
        }
      />
      {error && <LineFailure message={error} retry={refresh} />}
      {line && (
        <>
          <section className="now-band" aria-labelledby="line-now">
            <h2 id="line-now" className="micro-label">
              Heard now
            </h2>
            <Listening line={line} session={session} onChanged={refresh} />
          </section>
          <section className="now-band" aria-labelledby="line-waiting">
            <h2 id="line-waiting" className="micro-label">
              Waiting · {line.waiting.length}
            </h2>
            <LineList line={line} onChanged={refresh} />
          </section>
          {(line.yielded.length > 0 || line.background) && (
            <section className="now-band" aria-labelledby="line-returns">
              <h2 id="line-returns" className="micro-label">
                Returns afterwards
              </h2>
              <ul className="session-list">
                {line.yielded.map((y) => (
                  <li key={y.id}>
                    <span className="line-label">{y.title ?? y.id}</span>
                    <span className="meta">
                      gave way; returns under its own id
                    </span>
                  </li>
                ))}
                {line.background && (
                  <li>
                    <span className="line-label">
                      {line.background.title ?? line.background.id}
                    </span>
                    <span className="meta">
                      the background, when nothing waits
                    </span>
                  </li>
                )}
              </ul>
            </section>
          )}
          {line.elsewhere.length > 0 && (
            <section className="now-band" aria-labelledby="line-elsewhere">
              <h2 id="line-elsewhere" className="micro-label">
                In other workspaces
              </h2>
              <p className="meta">
                {line.elsewhere
                  .map((e) => `${e.workspace}: ${e.waiting} waiting`)
                  .join(" · ")}
              </p>
            </section>
          )}
          <section className="now-band" aria-labelledby="line-settled">
            <h2 id="line-settled" className="micro-label">
              Settled
            </h2>
            {line.settled.length === 0 ? (
              <p className="meta">Nothing settled yet.</p>
            ) : (
              <ul className="session-list">
                {line.settled.map((item) => (
                  <li key={item.id}>
                    <span className="line-label">{itemLabel(item)}</span>
                    <span className="status-chip">
                      {lineStateText[item.state] ?? item.state}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </>
      )}
    </main>
  );
}
