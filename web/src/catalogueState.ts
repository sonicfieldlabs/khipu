/**
 * What the owner catalogue can say about a model right now.
 *
 * Selecting a model is not using it, and a loadable checkpoint is not a
 * qualification for a task. Those two states are answered by the claim register
 * and by History, so they are not offered here.
 */
export function catalogueState(model: {
  loaded?: boolean;
  available?: boolean;
}) {
  if (model.loaded) return "loaded in this runtime";
  if (model.available) return "available";
  return "listed";
}
