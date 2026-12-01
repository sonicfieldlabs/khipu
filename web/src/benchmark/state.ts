export const views = [
  "overview",
  "exercises",
  "runs",
  "datasets",
  "studies",
  "review",
  "compare",
  "activity",
  "data",
  "manage",
] as const;
export type BenchmarkView = (typeof views)[number];
/** Eval's ten views in DESIGN.md §7's five groups (U7). Each view keeps its own ?view= URL. */
export const viewGroups: { label: string; views: BenchmarkView[] }[] = [
  { label: "Evidence", views: ["overview", "activity"] },
  { label: "Exercises", views: ["exercises"] },
  { label: "Work", views: ["runs", "datasets", "studies", "review"] },
  { label: "Results", views: ["compare"] },
  { label: "Archive", views: ["data", "manage"] },
];
export const groupOf = (view: BenchmarkView) =>
  viewGroups.find((group) => group.views.includes(view))!;
export type ArtifactSelection = {
  selected: string;
  select: (id: string) => void;
};
export const artifactId = (value: string | null | undefined) =>
  /^[a-f0-9]{32}$/.test(value ?? "") ? value! : "";
export function readBenchmarkRoute(route: string) {
  const params = new URLSearchParams((route.split("?")[1] ?? "").split("#")[0]);
  const requested = params.get("view") ?? "overview";
  const view: BenchmarkView = views.includes(requested as BenchmarkView)
    ? (requested as BenchmarkView)
    : "overview";
  const filters = Object.fromEntries(
    ["source", "kind", "status", "model", "text"].map((k) => [
      k,
      (params.get(k) ?? "").slice(
        0,
        k === "text" ? 200 : k === "status" ? 80 : k === "model" ? 64 : 40,
      ),
    ]),
  );
  const offset = Math.min(
    50000,
    Math.max(0, Number.parseInt(params.get("offset") ?? "0", 10) || 0),
  );
  const cohort = /^[a-f0-9]{64}$/.test(params.get("cohort") ?? "")
    ? params.get("cohort")!
    : "";
  const query = new URLSearchParams({
    ...filters,
    offset: String(offset),
    limit: "50",
  });
  if (cohort && offset > 0) query.set("cohort", cohort);
  const artifacts = {
    campaign: artifactId(params.get("campaign")),
    dataset: artifactId(params.get("dataset")),
    study: artifactId(params.get("study")),
    preset: /^[a-z][a-z0-9_-]{0,63}$/.test(params.get("preset") ?? "")
      ? params.get("preset")!
      : "",
  };
  const pages = Object.fromEntries(
    ["asset", "dataset", "study", "comparison"].map((prefix) => {
      const offsetText = params.get(`${prefix}_offset`) ?? "0";
      const pageOffset = /^\d{1,4}$/.test(offsetText) ? Number(offsetText) : 0;
      const pageCohort = /^[a-f0-9]{64}$/.test(
        params.get(`${prefix}_cohort`) ?? "",
      )
        ? params.get(`${prefix}_cohort`)!
        : "";
      return [
        prefix,
        {
          offset: pageCohort && pageOffset <= 2000 ? pageOffset : 0,
          cohort:
            pageCohort && pageOffset > 0 && pageOffset <= 2000
              ? pageCohort
              : "",
        },
      ];
    }),
  ) as Record<
    "asset" | "dataset" | "study" | "comparison",
    { offset: number; cohort: string }
  >;
  return { view, filters, offset, artifacts, pages, query: query.toString() };
}
export function benchmarkUrl(
  route: string,
  changes: Record<string, string | null>,
) {
  const params = new URLSearchParams((route.split("?")[1] ?? "").split("#")[0]);
  for (const [key, value] of Object.entries(changes)) {
    if (value) params.set(key, value);
    else params.delete(key);
  }
  return "/eval" + (params.size ? `?${params}` : "");
}
export const label = (value: string) => value.replaceAll("_", " ");
