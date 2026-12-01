import { useKhipu } from "./KhipuContext";
export type { Generator } from "./catalog";
/** Option list for a generation-model select; falls back to the Stable Audio trio. */
export function GenerationModels() {
  const { catalog } = useKhipu();
  return (
    <>
      {catalog.generators.length ? (
        catalog.generators.map((m) => (
          <option key={m.id} value={m.id} disabled={!m.available}>
            {m.name}
            {!m.available ? " · unavailable" : ""}
          </option>
        ))
      ) : (
        <>
          <option value="sm-sfx">Stable Audio 3 · Small SFX</option>
          <option value="sm-music">Stable Audio 3 · Small Music</option>
          <option value="medium">Stable Audio 3 · Medium</option>
        </>
      )}
    </>
  );
}
