import { useEffect, useRef, type ReactNode } from "react";
import { stationUI, modelRoutingUI } from "./features";
import { Icon, type IconName } from "./icons";
import type { Runtime } from "./runtime";
import { isStackPath, stackPath } from "./stackSections";

type Item = {
  label: string;
  href: string;
  icon: IconName;
  /** A page path, or for Stack's sections the anchor that the scroll position marks. */
  page?: string;
  section?: string;
  target?: string;
};
type Group = { label: string; items: Item[] };

const section = (label: string, id: string, icon: IconName): Item => ({
  label,
  href: stackPath(id),
  icon,
  section: id,
});
const page = (label: string, path: string, icon: IconName): Item => ({
  label,
  href: path,
  icon,
  page: path,
});

/** DESIGN.md §6. Stack's sections are views of one mounted workspace (U5). */
export function railGroups(controls: boolean): Group[] {
  if (!controls)
    return [
      { label: "Records", items: [page("History", "/history", "history")] },
    ];
  return [
    {
      label: "Listen",
      items: [
        page("Now", "/now", "now"),
        page("Sessions", "/sessions", "sessions"),
        page("Line", "/line", "line"),
      ],
    },
    {
      label: "Run",
      items: [
        section("Quick Setup", "listening-run", "quick"),
        section("Discovery", "discovery", "discovery"),
        section("Chain", "chain", "chain"),
        section("Loop", "loop", "loop"),
        {
          label: "Swarm",
          href: `${stackPath("listening-run")}?target=swarm`,
          icon: "swarm",
          section: "listening-run",
          target: "swarm",
        },
        section("Modulation", "modulation", "modulation"),
      ],
    },
    {
      label: "Stack",
      items: [
        section("Sources", "signals", "signals"),
        section("Inscriptions", "inscriptions", "document"),
        section("Listening", "listening", "listening"),
        section("LISTENING.md", "listening.md", "document"),
        section("Acoustics", "acoustics", "acoustics"),
        section("Memory", "memory", "memory"),
        ...(modelRoutingUI ? [section("Routing", "routing", "routing")] : []),
        section("Reasoning", "reasoning", "reasoning"),
        section("Generation", "generation", "generation"),
        ...(modelRoutingUI ? [section("Models", "models", "models")] : []),
      ],
    },
    {
      label: "Observe",
      items: [
        page("Monitor", "/monitor", "monitor"),
        ...(stationUI ? [page("Station", "/station", "station")] : []),
        page("Observatory", "/observatory", "observatory"),
      ],
    },
    {
      label: "Records",
      items: [
        page("History", "/history", "history"),
        page("Eval", "/eval", "eval"),
        page("Train", "/train", "train"),
      ],
    },
    {
      label: "System",
      items: [
        page("Workspaces", "/workspaces", "workspaces"),
        page("Connections", "/connections", "connections"),
        page("Settings", "/settings", "settings"),
      ],
    },
  ];
}

export function Rail({
  runtime,
  path,
  stackSection,
  onCollapse,
  id,
}: {
  runtime: Runtime | null;
  path: string;
  stackSection: string;
  onCollapse?: () => void;
  id?: string;
}) {
  const controls = runtime?.owner_controls === true;
  const onStack = isStackPath(path);
  const queryTarget =
    typeof location !== "undefined"
      ? new URLSearchParams(location.search).get("target")
      : null;
  return (
    <div className="rail-inner">
      <div className="rail-head">
        <Wordmark href={controls ? "/" : "/history"} />
        {onCollapse && (
          <button
            type="button"
            className="icon-button"
            onClick={onCollapse}
            aria-label="Hide the menu"
            title="Hide the menu"
          >
            <Icon name="rail" />
          </button>
        )}
      </div>
      <nav className="rail-nav" aria-label="Views" id={id}>
        {railGroups(controls).map((group) => (
          <div className="rail-group" key={group.label}>
            <p className="micro-label rail-group-label">{group.label}</p>
            <ul>
              {group.items.map((item) => {
                const current = item.page
                  ? path === item.page || (item.page === "/now" && path === "")
                  : onStack &&
                    !!item.section &&
                    stackSection === item.section &&
                    (item.target
                      ? queryTarget === item.target
                      : !(
                          item.section === "listening-run" &&
                          queryTarget === "swarm"
                        ));
                return (
                  <li key={item.label}>
                    <a
                      href={item.href}
                      aria-current={current ? "page" : undefined}
                    >
                      <Icon name={item.icon} />
                      <span>{item.label}</span>
                    </a>
                  </li>
                );
              })}
            </ul>
          </div>
        ))}
      </nav>
      {controls && <WorkspaceChip runtime={runtime} />}
    </div>
  );
}

/** DESIGN.md §4: Khipu, with its full name under it in the micro-label voice. */
export function Wordmark({
  href,
  className = "",
}: {
  href: string;
  className?: string;
}) {
  return (
    <a
      className={`wordmark ${className}`.trim()}
      href={href}
      aria-label="Khipu - Centaur Listening System"
    >
      <span>Khipu</span>
      <span className="wordmark-sub" aria-hidden="true">
        Centaur Listening System
      </span>
    </a>
  );
}

export function WorkspaceChip({ runtime }: { runtime: Runtime | null }) {
  const workspace = runtime?.workspace;
  return (
    <a className="workspace-chip" href="/workspaces">
      <span className="workspace-chip-name">{workspace?.name ?? "Legacy"}</span>
      <span className="workspace-chip-meta">
        {runtime?.ingress ?? "loopback"}
        {workspace?.generation ? ` · ${workspace.generation.slice(0, 8)}` : ""}
      </span>
    </a>
  );
}

/** At 860 px and below the rail opens as a sheet over the page (DESIGN.md §6). */
export function MenuSheet({
  open,
  onClose,
  children,
}: {
  open: boolean;
  onClose: () => void;
  children: ReactNode;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const node = dialog.current;
    if (!node) return;
    if (open && !node.open) node.showModal?.();
    if (!open && node.open) node.close?.();
  }, [open]);
  return (
    <dialog
      ref={dialog}
      className="menu-sheet"
      aria-label="Menu"
      onClose={onClose}
      onClick={(event) => {
        // A link chosen in the sheet, or a click on the backdrop, closes it.
        const target = event.target as Element;
        if (target === dialog.current || target.closest("a[href]")) onClose();
      }}
    >
      <button
        type="button"
        className="icon-button menu-sheet-close"
        onClick={onClose}
        aria-label="Close the menu"
      >
        <Icon name="close" />
      </button>
      {children}
    </dialog>
  );
}
