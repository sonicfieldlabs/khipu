/**
 * Rollback switch for the T2 model-routing interface (plan §5.2 rollback).
 *
 * Flip to false to hide Run → Models, the Quick Setup current-model strip and
 * Stack → Routing; the orchestration controls return to the Reasoning panel,
 * which renders them whenever this flag is off. Existing panels keep working.
 */
export const modelRoutingUI = true;

/**
 * Rollback switch for the Station: the page (/station), its menu entry and the
 * Station section (Listening Station sharing). Flip to false to hide all three;
 * sharing stays as saved and the routes keep refusing unless on.
 */
export const stationUI = true;
