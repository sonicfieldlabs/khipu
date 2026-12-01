export interface MonitoringDisclosure {
  state: "complete" | "partial";
  unavailable_sections: string[];
  reason: string | null;
  /** D-11: decisions Oída withholds and the attention paths left out because of them. */
  withheld?: { decisions: number; paths: number };
}

/** All or nothing: the Monitor withheld whole sections because it could not verify them. */
export const sectionsWithheld = (value?: MonitoringDisclosure) =>
  (value?.unavailable_sections?.length ?? 0) > 0;

/** Partial data must not look like an idle system or a zero-usage result. */
export function MonitorDisclosure({ value }: { value?: MonitoringDisclosure }) {
  if (value?.state !== "partial") return null;
  return (
    <p role="status" className="caution-band">
      <strong>Partial Monitor.</strong> {value.reason}
      {sectionsWithheld(value) && (
        <>
          {" "}
          Unavailable sections:{" "}
          {value.unavailable_sections
            .map((name) => name.replaceAll("_", " "))
            .join(", ")}
          .
        </>
      )}
    </p>
  );
}

const pathIds = (value: unknown) =>
  new Set(
    ((value as { paths?: { id?: string }[] } | null)?.paths ?? []).map(
      (path) => path.id,
    ),
  );

/** Freezing the display never freezes permission to retain its private evidence. */
export function monitorSnapshot<
  T extends { disclosure?: MonitoringDisclosure },
  U extends { disclosure?: MonitoringDisclosure },
>(
  previous: T | null,
  next: U | null,
  paused: boolean,
  error: string,
): T | U | null {
  if (error || !next || (paused && !previous)) return null;
  if (!paused || next?.disclosure?.state !== "partial")
    return paused ? previous : next;
  // A frozen view keeps its paths only while none of them has since been withheld.
  if (!previous || sectionsWithheld(next.disclosure)) return next;
  const current = pathIds(next);
  return [...pathIds(previous)].every((id) => current.has(id))
    ? previous
    : next;
}
