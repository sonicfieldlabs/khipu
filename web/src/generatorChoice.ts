import type { Generator } from "./catalog";

type Runtime = {
  id: string;
  available: boolean;
  detail?: string;
  ready_models?: string[] | null;
};
export function generatorIssue(entry?: Generator, providers?: Runtime[]) {
  if (!entry)
    return "Saved model unavailable. Refresh or choose another model.";
  const { capability: c, provider, model } = entry;
  if (
    c?.usage?.execution === "external" ||
    c?.usage?.confirmation_required ||
    ["elevenlabs", "stability_api"].includes(provider) ||
    entry.id.startsWith("eleven-")
  )
    return "Hosted generation requires separate qualification and human review.";
  if (
    (c?.identity?.model && c.identity.model !== model) ||
    (c?.identity?.provider && c.identity.provider !== provider)
  )
    return "Model identity changed. Refresh the catalog.";
  if (!entry.available || (c && !c.state?.available))
    return c?.state?.reason || entry.detail || "Model unavailable";
  if (providers) {
    const runtime = providers.find((p) => p.id === provider);
    if (!runtime?.available)
      return runtime?.detail || "Generation provider unavailable";
    if (
      runtime.ready_models &&
      !runtime.ready_models.includes(model ?? entry.id)
    )
      return "Selected checkpoint is not ready";
  }
  return "";
}

export function generatorControls(entry?: Generator) {
  const controls = entry?.capability?.controls ?? entry?.controls;
  const operations = (entry?.operations ?? ["generate"]).filter(
    (op) => !controls?.operations || controls.operations.includes(op),
  );
  const limits = controls?.constraints;
  return {
    operations,
    limits,
    fixed: controls?.fixed,
    can: (field: string, legacy = true) =>
      controls?.adjustable?.includes(field) ?? legacy,
    min: Math.max(entry?.min_duration ?? 0, controls?.min_duration ?? 0),
    max: Math.min(entry?.max_duration ?? 380, controls?.max_duration ?? 380),
    useSeed: controls?.seed_mode !== "unused",
  };
}
