export const views = [
  "corpus",
  "explore",
  "ideas",
  "cycles",
  "review",
  "library",
] as const;
export type View = (typeof views)[number];
export function viewOf(route: string): View {
  const view = new URLSearchParams(route.split("?")[1] ?? "").get("view");
  return views.includes(view as View) ? (view as View) : "corpus";
}
export function trainUrl(view: View) {
  return `/train?view=${view}`;
}
export const label = (value: string) =>
  value.replaceAll("_", " ").replace(/^./, (s) => s.toUpperCase());
