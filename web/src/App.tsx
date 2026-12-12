import { Suspense, lazy, useEffect, useState } from "react";
import { subscribeTheme } from "./theme";
import { PlaybackSession } from "./PlaybackSession";
import { stationUI } from "./features";
import { useRuntimeConnection } from "./useRuntimeConnection";
import { MenuSheet, Rail, Wordmark, WorkspaceChip } from "./Shell";
import { PanelActivity } from "./PanelActivity";
import { isStackPath, sectionForHash, sectionFromPath } from "./stackSections";
import { Icon } from "./icons";
import { ViewErrorBoundary } from "./ViewErrorBoundary";
const Dashboard = lazy(() => import("./Dashboard"));
// History is opened from links and cached pages; it loads with them, not with every view.
const HistoryPage = lazy(() =>
  import("./HistoryPage").then((m) => ({ default: m.HistoryPage })),
);
const MonitorPage = lazy(() => import("./MonitorPage"));
const Observatory = lazy(() => import("./ObservatoryPage"));
// The page's stylesheet loads with it; tests import StationPage without it.
const StationPage = lazy(() =>
  Promise.all([import("./StationPage"), import("./station/station.css")]).then(
    ([page]) => page,
  ),
);
const WorkspacesPage = lazy(() => import("./WorkspacesPage"));
// Khipu Remote: the page for the hand, without the rail; its stylesheet loads with it.
const RemotePage = lazy(() =>
  Promise.all([
    import("./remote/RemotePage"),
    import("./remote/remote.css"),
  ]).then(([page]) => page),
);
const SettingsPage = lazy(() => import("./SettingsPage"));
const NowPage = lazy(() => import("./NowPage"));
const SessionsPage = lazy(() => import("./SessionsPage"));
const LinePage = lazy(() => import("./LinePage"));
const ConnectionsPage = lazy(() => import("./ConnectionsPage"));
const EvalPage = lazy(() => import("./EvalPage"));
const TrainPage = lazy(() =>
  Promise.all([import("./TrainPage"), import("./train/train.css")]).then(
    ([page]) => page,
  ),
);
export default function App() {
  const [route, setRoute] = useState(() => location.pathname + location.search);
  const path = route.split("?")[0].replace(/\/$/, "");
  const dashboard = isStackPath(path);
  const cached = path === "/history",
    observatory = path === "/observatory",
    monitor = path === "/monitor",
    station = stationUI && path === "/station";
  const workspaces = path === "/workspaces";
  const settings = path === "/settings";
  // Khipu opens at Now (DESIGN.md §6); the Listen group's pages and Connections are owner views.
  const now = path === "" || path === "/now";
  const listenPage = now
    ? "now"
    : path === "/sessions"
      ? "sessions"
      : path === "/line"
        ? "line"
        : path === "/connections"
          ? "connections"
          : null;
  const stackSection = dashboard ? sectionFromPath(path) : "";
  const [menuOpen, setMenuOpen] = useState(false);
  const [railHidden, setRailHidden] = useState(() => {
    try {
      return localStorage.getItem("khipu.rail") === "hidden";
    } catch {
      return false;
    }
  });
  const toggleRail = (hidden: boolean) => {
    setRailHidden(hidden);
    try {
      if (hidden) localStorage.setItem("khipu.rail", "hidden");
      else localStorage.removeItem("khipu.rail");
    } catch {
      // The choice holds for this page when storage is blocked.
    }
  };
  const benchmark = path === "/eval";
  const train = path === "/train";
  const [visitedStack, setVisitedStack] = useState(dashboard);
  const connection = useRuntimeConnection();
  const runtimeState = connection.value;
  const controls = runtimeState?.owner_controls === true;
  useEffect(() => subscribeTheme(() => {}), []);
  useEffect(() => {
    if (dashboard && controls) setVisitedStack(true);
  }, [controls, dashboard]);
  useEffect(() => {
    let observer: MutationObserver | undefined;
    let timer: ReturnType<typeof setTimeout>;
    const clearFocus = () => {
      observer?.disconnect();
      clearTimeout(timer);
    };
    const view = () =>
      location.pathname +
      "?" +
      (new URLSearchParams(location.search).get("view") ?? "");
    let lastView = view();
    const change = () => {
      setMenuOpen(false);
      setRoute(location.pathname + location.search);
      if (view() === lastView) return;
      lastView = view();
      clearFocus();
      // Wait for a lazy view to replace the opening message. A later tap or
      // keystroke always takes priority over this pending focus transfer.
      if (location.hash || !window.MutationObserver) return;
      const focus = () => {
        const main = document.querySelector<HTMLElement>(
          "main#main:not([hidden])",
        );
        if (!main || main.closest("[hidden]")) return;
        const heading =
          main.querySelector<HTMLElement>(
            ".control-sections > section:not([hidden]) h2, .dashboard-section:not([hidden]) h2",
          ) ?? main.querySelector<HTMLElement>("h1");
        if (!heading || !heading.getClientRects().length) return;
        clearFocus();
        heading.tabIndex = -1;
        heading.focus({ preventScroll: true });
      };
      observer = new window.MutationObserver(focus);
      observer.observe(document.body, {
        childList: true,
        subtree: true,
        attributes: true,
        attributeFilter: ["hidden"],
      });
      timer = setTimeout(clearFocus, 5000);
    };
    document.addEventListener("keydown", clearFocus);
    document.addEventListener("pointerdown", clearFocus);
    const navigate = (event: MouseEvent) => {
      if (
        event.defaultPrevented ||
        event.button !== 0 ||
        event.ctrlKey ||
        event.metaKey ||
        event.shiftKey ||
        event.altKey
      )
        return;
      if (!(event.target instanceof Element)) return;
      const a = event.target.closest<HTMLAnchorElement>("a[href]");
      if (!a || a.target || a.hasAttribute("download")) return;
      const target = new URL(a.href);
      // A Stack section's old anchor (#memory, /stack#memory) opens that section's view.
      const section =
        target.origin === location.origin &&
        (isStackPath(target.pathname) || target.pathname === "/")
          ? sectionForHash(target.hash)
          : null;
      if (
        section &&
        target.origin === location.origin &&
        (target.pathname === location.pathname ||
          isStackPath(target.pathname) ||
          target.pathname === "/")
      ) {
        event.preventDefault();
        history.pushState(null, "", section + target.search);
        window.dispatchEvent(new PopStateEvent("popstate"));
        window.scrollTo(0, 0);
        return;
      }
      if (
        target.origin !== location.origin ||
        (![
          "/",
          "/now",
          "/sessions",
          "/line",
          "/connections",
          "/stack",
          "/dashboard",
          "/history",
          "/observatory",
          "/monitor",
          "/eval",
          "/train",
          "/workspaces",
          "/settings",
          ...(stationUI ? ["/station"] : []),
        ].includes(target.pathname) &&
          !target.pathname.startsWith("/stack/"))
      )
        return;
      if (
        target.pathname === location.pathname &&
        target.search === location.search
      )
        return;
      event.preventDefault();
      history.pushState(
        null,
        "",
        target.pathname + target.search + target.hash,
      );
      window.dispatchEvent(new PopStateEvent("popstate"));
      window.dispatchEvent(new HashChangeEvent("hashchange"));
      if (target.hash)
        requestAnimationFrame(() =>
          document.getElementById(target.hash.slice(1))?.scrollIntoView(),
        );
      else window.scrollTo(0, 0);
    };
    // A hash set in code (location.hash = "signals") or a direct load of /stack#memory
    // becomes the section's own path.
    const anchored = () => {
      if (!isStackPath(location.pathname) && location.pathname !== "/") return;
      const section = sectionForHash(location.hash);
      if (!section) return;
      history.replaceState(null, "", section + location.search);
      window.dispatchEvent(new PopStateEvent("popstate"));
      window.scrollTo(0, 0);
    };
    document.addEventListener("click", navigate);
    window.addEventListener("popstate", change);
    window.addEventListener("hashchange", anchored);
    anchored();
    return () => {
      clearFocus();
      document.removeEventListener("keydown", clearFocus);
      document.removeEventListener("pointerdown", clearFocus);
      document.removeEventListener("click", navigate);
      window.removeEventListener("popstate", change);
      window.removeEventListener("hashchange", anchored);
    };
  }, []);
  if (path === "/remote") {
    const remoteRuntime =
      runtimeState ??
      (connection.error?.kind === "connection" ? connection.lastValue : null);
    const remoteControls = remoteRuntime?.owner_controls === true;
    return (
      <>
        <a className="skip" href="#main">
          Skip to content
        </a>
        {!remoteRuntime || !remoteControls ? (
          <main id="main" className="remote-opening">
            <h1>Khipu Remote</h1>
            {connection.error ? (
              <>
                <p role="alert">{connection.error.message}</p>
                <button
                  type="button"
                  disabled={connection.checking}
                  onClick={connection.retry}
                >
                  {connection.checking ? "Retrying Khipu…" : "Retry"}
                </button>
              </>
            ) : remoteRuntime ? (
              <p role="status">
                Khipu Remote needs Khipu's owner controls: start the supervised
                stack on the computer.
              </p>
            ) : (
              <p role="status">Opening Khipu…</p>
            )}
          </main>
        ) : (
          <ViewErrorBoundary view="Remote" resetKey={route}>
            {connection.error && (
              <div className="remote-reconnect" role="status">
                <span>Connection interrupted — retrying Khipu…</span>
                <button
                  type="button"
                  disabled={connection.checking}
                  onClick={connection.retry}
                >
                  {connection.checking ? "Retrying…" : "Retry"}
                </button>
              </div>
            )}
            <Suspense
              fallback={
                <main id="main" className="remote-opening">
                  <p role="status">Opening Khipu Remote…</p>
                </main>
              }
            >
              <RemotePage
                key={`${remoteRuntime.workspace?.id ?? "legacy"}:${remoteRuntime.workspace?.generation ?? "0"}`}
                connected={!connection.error}
                workspace={remoteRuntime.workspace?.name}
                playback={<PlaybackSession ownerControls />}
              />
            </Suspense>
          </ViewErrorBoundary>
        )}
      </>
    );
  }
  return (
    <>
      <a className="skip" href="#main">
        Skip to content
      </a>
      <div className="shell" data-rail={railHidden ? "hidden" : "shown"}>
        {!railHidden && (
          <aside className="rail" aria-label="Khipu">
            <Rail
              runtime={runtimeState}
              path={path}
              stackSection={stackSection}
              onCollapse={() => toggleRail(true)}
            />
          </aside>
        )}
        <MenuSheet open={menuOpen} onClose={() => setMenuOpen(false)}>
          <Rail
            runtime={runtimeState}
            path={path}
            stackSection={stackSection}
          />
        </MenuSheet>
        <div className="shell-main">
          <header className="topbar">
            <button
              type="button"
              className="icon-button topbar-menu"
              onClick={() => setMenuOpen(true)}
              aria-label="Open the menu"
              aria-expanded={menuOpen}
            >
              <Icon name="menu" />
            </button>
            {railHidden && (
              <button
                type="button"
                className="icon-button topbar-rail"
                onClick={() => toggleRail(false)}
                aria-label="Show the menu"
                title="Show the menu"
              >
                <Icon name="rail" />
              </button>
            )}
            <Wordmark className="topbar-wordmark" href="/" />
            {controls && (
              <span className="topbar-workspace">
                <WorkspaceChip runtime={runtimeState} />
              </span>
            )}
            <span className="topbar-spacer" />
            {runtimeState && (
              <PlaybackSession
                ownerControls={controls}
                key={`${controls}:${runtimeState?.workspace?.id ?? "legacy"}:${runtimeState?.workspace?.generation ?? "0"}`}
              />
            )}
          </header>
          {!runtimeState ? (
            <main id="main">
              <h1>
                {connection.error
                  ? "Khipu could not connect"
                  : "Opening Khipu…"}
              </h1>
              {connection.error ? (
                <>
                  <p role="alert" data-runtime-error={connection.error.kind}>
                    {connection.error.message}
                  </p>
                  <p>
                    Owner controls are unavailable until Khipu confirms the
                    current runtime and workspace. Owner availability is checked
                    separately after connection.
                  </p>
                  {connection.lastSuccess !== null && (
                    <p>
                      Last connected:{" "}
                      <time
                        dateTime={new Date(
                          connection.lastSuccess,
                        ).toISOString()}
                      >
                        {new Date(connection.lastSuccess).toLocaleString()}
                      </time>
                    </p>
                  )}
                  <button
                    type="button"
                    disabled={connection.checking}
                    onClick={connection.retry}
                  >
                    {connection.checking
                      ? "Retrying Khipu…"
                      : "Retry connection"}
                  </button>
                  {connection.error?.kind === "build" && (
                    <button
                      type="button"
                      disabled={connection.checking}
                      onClick={connection.verifyBuild}
                    >
                      Check served files
                    </button>
                  )}
                  <a href={route}>Reload Khipu</a>
                </>
              ) : (
                <p role="status">Checking the runtime and workspace…</p>
              )}
            </main>
          ) : (
            <div
              key={`${runtimeState?.workspace?.id ?? "legacy"}:${runtimeState?.workspace?.generation ?? "0"}`}
            >
              {controls && (visitedStack || dashboard) && (
                <div hidden={!dashboard}>
                  <PanelActivity.Provider value={dashboard}>
                    <ViewErrorBoundary view="Stack" resetKey={path}>
                      <Suspense
                        fallback={
                          <main id={dashboard ? "main" : undefined}>
                            <p role="status">Opening Stack…</p>
                          </main>
                        }
                      >
                        <Dashboard />
                      </Suspense>
                    </ViewErrorBoundary>
                  </PanelActivity.Provider>
                </div>
              )}
              <ViewErrorBoundary
                view={benchmark ? "Eval" : path.slice(1) || "Khipu"}
                resetKey={route}
              >
                <Suspense
                  fallback={
                    <main id="main">
                      <p role="status">Opening view…</p>
                    </main>
                  }
                >
                  {dashboard ? (
                    controls ? null : (
                      <main id="main" className="read-only-landing">
                        <p className="eyebrow">Read-only Khipu</p>
                        <h1>Owner controls are not enabled</h1>
                        <p>
                          Start the supervised local stack to listen, reason or
                          generate. Cached public records remain available in
                          History.
                        </p>
                        <a href="/history">Open History</a>
                      </main>
                    )
                  ) : listenPage ? (
                    controls ? (
                      listenPage === "now" ? (
                        <NowPage />
                      ) : listenPage === "sessions" ? (
                        <SessionsPage
                          workspace={runtimeState?.workspace?.name}
                        />
                      ) : listenPage === "line" ? (
                        <LinePage />
                      ) : (
                        <ConnectionsPage />
                      )
                    ) : (
                      <main id="main" className="read-only-landing">
                        <p className="eyebrow">Read-only Khipu</p>
                        <h1>Owner controls are not enabled</h1>
                        <p>
                          Start the supervised local stack to listen. Cached
                          public records remain available in History.
                        </p>
                        <a href="/history">Open History</a>
                      </main>
                    )
                  ) : workspaces ? (
                    controls ? (
                      <WorkspacesPage />
                    ) : (
                      <main id="main">
                        <p role="status">
                          Workspaces need Khipu's owner controls.
                        </p>
                        <a href="/history">Open History</a>
                      </main>
                    )
                  ) : train ? (
                    controls ? (
                      <TrainPage route={route} />
                    ) : (
                      <main id="main">
                        <h1>Train needs local owner controls</h1>
                        <a href="/history">Open History</a>
                      </main>
                    )
                  ) : benchmark ? (
                    controls ? (
                      <EvalPage route={route} />
                    ) : (
                      <main id="main">
                        <p role="status">Eval needs Khipu's owner controls.</p>
                      </main>
                    )
                  ) : monitor ? (
                    controls ? (
                      <MonitorPage />
                    ) : (
                      <main id="main">
                        <p role="status">
                          Monitor needs Khipu's owner controls.
                        </p>
                        <a href="/history">Open History</a>
                      </main>
                    )
                  ) : station ? (
                    controls ? (
                      <StationPage />
                    ) : (
                      <main id="main">
                        <p role="status">
                          The Station needs Khipu's owner controls.
                        </p>
                      </main>
                    )
                  ) : settings ? (
                    controls ? (
                      <SettingsPage />
                    ) : (
                      <main id="main">
                        <p role="status">
                          Settings need Khipu's owner controls.
                        </p>
                      </main>
                    )
                  ) : observatory ? (
                    controls ? (
                      <Observatory />
                    ) : (
                      <main id="main">
                        <p role="status">
                          Observatory needs Khipu's owner controls.
                        </p>
                        <a href="/history">Open History</a>
                      </main>
                    )
                  ) : cached ? (
                    <HistoryPage route={route} />
                  ) : (
                    <main id="main">
                      <h1>Page not found</h1>
                      <a href="/">Open Now</a>
                    </main>
                  )}
                </Suspense>
              </ViewErrorBoundary>
            </div>
          )}
        </div>
      </div>
    </>
  );
}
