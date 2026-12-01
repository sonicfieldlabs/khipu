import { useEffect, useState } from "react";
import { request } from "./api";

type Reading = {
  state: "loading" | "available" | "unavailable";
  value?: any;
  error?: string;
};
const paths = {
  registrations: "/api/owner/sources/registered",
  workers: "/api/owner/acoustics/catalog",
  playback: "/api/owner/playback-session",
};

export function MonitoringEvidence() {
  const [data, setData] = useState<Record<string, Reading>>(() =>
    Object.fromEntries(
      Object.keys(paths).map((key) => [key, { state: "loading" }]),
    ),
  );
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setData(
      Object.fromEntries(
        Object.keys(paths).map((key) => [key, { state: "loading" }]),
      ),
    );
    void Promise.all(
      Object.entries(paths).map(async ([key, path]) => {
        try {
          const value = await request(path, {
            timeout: 8000,
            signal: controller.signal,
          });
          return [key, { state: "available", value }] as const;
        } catch (failure) {
          return [
            key,
            { state: "unavailable", error: (failure as Error).message },
          ] as const;
        }
      }),
    ).then((values) => {
      if (!controller.signal.aborted) setData(Object.fromEntries(values));
    });
    return () => controller.abort();
  }, [revision]);
  const registrationRead = data.registrations;
  const registrations =
    registrationRead?.value?.sources ||
    registrationRead?.value?.registrations ||
    [];
  const workers = data.workers;
  const playback = data.playback;
  return (
    <section aria-labelledby="capture-admission-title">
      <div className="section-heading">
        <h3 id="capture-admission-title">Captures and playback</h3>
        <button onClick={() => setRevision((value) => value + 1)}>
          Refresh capture status
        </button>
      </div>
      <p>
        Playback gate:{" "}
        {playback?.state === "loading"
          ? "reading…"
          : playback?.state === "unavailable"
            ? `unavailable · ${playback.error}`
            : playback?.value?.enabled
              ? "enabled for this browser session"
              : "locked"}
      </p>
      {registrationRead?.state === "loading" ? (
        <p role="status">Reading registered capture sources…</p>
      ) : registrationRead?.state === "unavailable" ? (
        <p role="alert">
          Registered capture sources unavailable · {registrationRead.error}
        </p>
      ) : registrations.length ? (
        <div className="table-wrap">
          <table>
            <caption>Registered capture sources</caption>
            <thead>
              <tr>
                <th>Registration</th>
                <th>Consent</th>
                <th>Maximum seconds</th>
              </tr>
            </thead>
            <tbody>
              {registrations.slice(0, 100).map((registration: any) => (
                <tr key={registration.id}>
                  <th>{registration.name || registration.id}</th>
                  <td>
                    {String(
                      registration.consent ??
                        registration.consent_status ??
                        "undetermined",
                    )}
                  </td>
                  <td>{registration.max_seconds ?? "undetermined"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p>No capture sources are registered.</p>
      )}
      {workers?.state === "loading" ? (
        <p role="status">Reading spectral workers…</p>
      ) : workers?.state === "unavailable" ? (
        <p role="alert">
          Spectral worker catalog unavailable · {workers.error}
        </p>
      ) : (
        ["nsgt", "scattering"].map((key) => (
          <p key={key}>
            {key === "scattering" ? "Kymatio / scattering" : "NSGT"}:{" "}
            {JSON.stringify(
              workers.value?.snapshot?.capabilities?.retained_views?.[key] || {
                status: "not declared",
              },
            )}
          </p>
        ))
      )}
    </section>
  );
}
