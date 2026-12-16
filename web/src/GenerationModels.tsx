import { generatorIssue } from "./generatorChoice";
import { useKhipu } from "./KhipuContext";
export type { Generator } from "./catalog";
/** Preserve an unavailable selection until the operator chooses another model. */
export function GenerationModels() {
  const { catalog, options } = useKhipu();
  return (
    <>
      {!catalog.generators.some((g) => g.id === options.generation_model) && (
        <option value={options.generation_model} disabled>
          {options.generation_model} · unavailable
        </option>
      )}
      {catalog.generators.map((g) => {
        const issue = generatorIssue(g);
        return (
          <option key={g.id} value={g.id} disabled={!!issue}>
            {g.name}
            {issue ? " · " + issue : ""}
          </option>
        );
      })}
    </>
  );
}
