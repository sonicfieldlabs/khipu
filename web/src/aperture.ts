export const apertureContract = "listeningstack/aperture-request/v1" as const;
export const apertureModes = ["centaur", "human_reference", "beyond"] as const;
export const apertureViews = ["complex_stft", "nsgt", "scattering"] as const;
export type Aperture = {
  contract: typeof apertureContract;
  mode: (typeof apertureModes)[number];
  bands_hz: [number, number][] | null;
  analysis_profile: "pyramid-v1";
  views: (typeof apertureViews)[number][];
  retention?: {
    derivatives_permitted: true;
    expires_at: number;
    permission_ref: string;
  } | null;
};
export function validateAperture(value: unknown): Aperture {
  if (!value || typeof value !== "object" || Array.isArray(value))
    throw new Error("Invalid aperture request");
  const a = value as Aperture;
  if (
    Object.keys(a).some(
      (k) =>
        ![
          "contract",
          "mode",
          "bands_hz",
          "analysis_profile",
          "views",
          "retention",
        ].includes(k),
    ) ||
    (a.retention != null &&
      (typeof a.retention !== "object" ||
        Object.keys(a.retention).some(
          (k) =>
            !["derivatives_permitted", "expires_at", "permission_ref"].includes(
              k,
            ),
        ) ||
        a.retention.derivatives_permitted !== true ||
        !Number.isFinite(a.retention.expires_at) ||
        a.retention.expires_at <= 0 ||
        typeof a.retention.permission_ref !== "string" ||
        a.retention.permission_ref.length < 1 ||
        a.retention.permission_ref.length > 512)) ||
    a.contract !== apertureContract ||
    !apertureModes.includes(a.mode) ||
    a.analysis_profile !== "pyramid-v1" ||
    !Array.isArray(a.views) ||
    a.views.some((v) => !apertureViews.includes(v)) ||
    new Set(a.views).size !== a.views.length ||
    (a.bands_hz !== null &&
      (!Array.isArray(a.bands_hz) ||
        !a.bands_hz.length ||
        a.bands_hz.length > 16 ||
        a.bands_hz.some(
          (b, i) =>
            !Array.isArray(b) ||
            b.length !== 2 ||
            !b.every(Number.isFinite) ||
            b[0] < 0 ||
            b[0] >= b[1] ||
            b[1] > 96000 ||
            (i > 0 && a.bands_hz![i - 1][1] > b[0]),
        )))
  )
    throw new Error("Invalid aperture request");
  return a;
}
export const newAperture = (mode: Aperture["mode"]): Aperture => ({
  contract: apertureContract,
  mode,
  bands_hz: null,
  analysis_profile: "pyramid-v1",
  views: [],
});
