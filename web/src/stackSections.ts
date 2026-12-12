/** Stack's sections as views (DESIGN.md §7, design plan U5): /stack/<slug>, one mounted workspace. */
export type StackSection = { id: string; slug: string; label: string };

export const stackSections: StackSection[] = [
  { id: "listening-run", slug: "quick-setup", label: "Quick Setup" },
  { id: "discovery", slug: "discovery", label: "Discovery" },
  { id: "chain", slug: "chain", label: "Chain" },
  { id: "loop", slug: "loop", label: "Loop" },
  { id: "modulation", slug: "modulation", label: "Modulation" },
  { id: "signals", slug: "signals", label: "Sources" },
  { id: "inscriptions", slug: "inscriptions", label: "Inscriptions" },
  { id: "listening", slug: "listening", label: "Listening" },
  { id: "listening.md", slug: "listening-md", label: "LISTENING.md" },
  { id: "analysis", slug: "analysis", label: "Analysis" },
  { id: "acoustics", slug: "acoustics", label: "Acoustics" },
  { id: "memory", slug: "memory", label: "Memory" },
  { id: "routing", slug: "routing", label: "Routing" },
  { id: "reasoning", slug: "reasoning", label: "Reasoning" },
  { id: "generation", slug: "generation", label: "Generation" },
  { id: "models", slug: "models", label: "Models" },
];

const byId = new Map(stackSections.map((s) => [s.id, s]));
const bySlug = new Map(stackSections.map((s) => [s.slug, s]));

/** Khipu opens at Now (DESIGN.md §6); Stack keeps its own paths. */
export const isStackPath = (path: string) =>
  ["/stack", "/dashboard"].includes(path) || path.startsWith("/stack/");

/** The section a Stack path shows; /stack itself shows Quick Setup. */
export function sectionFromPath(path: string): string {
  const slug = path.replace(/\/$/, "").split("/")[2];
  return (slug && bySlug.get(slug)?.id) || "listening-run";
}

export const stackPath = (id: string) =>
  `/stack/${byId.get(id)?.slug ?? "quick-setup"}`;

/** An old anchor (#memory, /stack#memory) names a section: the path that now shows it. */
export function sectionForHash(hash: string): string | null {
  try {
    const id = decodeURIComponent(hash.replace(/^#/, ""));
    return byId.has(id) ? stackPath(id) : null;
  } catch {
    return null;
  }
}

/** Opens a section as a view, the way the app's own links do. */
export function openStackSection(id: string, search = "") {
  history.pushState(null, "", stackPath(id) + search);
  window.dispatchEvent(new PopStateEvent("popstate"));
  window.scrollTo(0, 0);
}
