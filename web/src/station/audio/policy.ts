export interface AudioSharing {
  generated: boolean;
  input_excerpts: boolean;
  research_samples?: boolean;
}
export type AudioSubject = { role?: string; kind?: string; expiresAt?: string };
export function audioAllowed(
  sound: AudioSubject | undefined,
  sharing: AudioSharing | null,
  now = Date.now(),
): boolean {
  if (!sound || !sharing) return false;
  if (sound.role === "output") return sharing.generated;
  if (sound.kind === "research_sample")
    return Boolean(
      sharing.research_samples &&
      sound.expiresAt &&
      Date.parse(sound.expiresAt) > now,
    );
  return sharing.input_excerpts;
}
export function retentionLabel(sound: AudioSubject): string {
  return sound.kind === "research_sample"
    ? `research sample · local only · ${sound.expiresAt ? `expires ${sound.expiresAt}` : "expiry unavailable"} · never packaged`
    : "A listening's retained input, for local research use.";
}
