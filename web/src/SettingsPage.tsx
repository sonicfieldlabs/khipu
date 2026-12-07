import { useEffect, useState } from "react";
import { request } from "./api";
import { runtime as readRuntime, type Runtime } from "./runtime";
import { useThemePreference, storeTheme, type ThemePreference } from "./theme";

type BuildInfo = {
  commit: string | null;
  dirty: boolean;
  built_at: string;
  inputs_sha256?: string;
};
type AssetStatus = {
  status: "verified" | "mismatch" | "unrecorded";
  assets_sha256?: string;
  files?: number;
  checked_at?: string;
};
type UpdateCheckResult = {
  status: "ok" | "unavailable";
  current_version: string;
  latest_version: string | null;
  latest_tag: string | null;
  update_available: boolean;
  release_url: string;
  listening_stack_tag: string | null;
  update_command: string;
  detail?: string;
};

const themes: [ThemePreference, string][] = [
  ["light", "Light"],
  ["dark", "Dark"],
  ["system", "System"],
];

/** Settings (DESIGN.md §7): Appearance and About. Playback lives in its pill; agents, the relay and
 * Station sharing are on Connections. */
export default function SettingsPage() {
  const theme = useThemePreference();
  const [runtime, setRuntime] = useState<Runtime | null>(null);
  const [build, setBuild] = useState<BuildInfo | null>(null);
  const [assets, setAssets] = useState<AssetStatus | null>(null);
  const [updateCheck, setUpdateCheck] = useState<UpdateCheckResult | null>(
    null,
  );
  const [checkingUpdates, setCheckingUpdates] = useState(false);

  async function handleCheckUpdates() {
    setCheckingUpdates(true);
    try {
      const res = await request<UpdateCheckResult>("/api/updates/check", {
        limit: 8192,
      });
      setUpdateCheck(res);
    } catch (err) {
      setUpdateCheck({
        status: "unavailable",
        current_version: "unknown",
        latest_version: null,
        latest_tag: null,
        update_available: false,
        release_url: "https://github.com/sonicfieldlabs/khipu/releases",
        listening_stack_tag: null,
        update_command: "sfl-update update khipu",
        detail: err instanceof Error ? err.message : "Could not check updates",
      });
    } finally {
      setCheckingUpdates(false);
    }
  }
  useEffect(() => {
    let alive = true;
    readRuntime()
      .then((value) => alive && setRuntime(value))
      .catch(() => {});
    request<BuildInfo>("/build-info.json", { limit: 4096 })
      .then((value) => alive && setBuild(value))
      .catch(() => {});
    request<AssetStatus>("/build-status.json", { limit: 4096 })
      .then((value) => alive && setAssets(value))
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, []);
  const identity = runtime?.identity;
  const versions = Object.entries(identity?.distribution_versions ?? {});
  const facts: [string, string, boolean][] = [
    ["Khipu", identity?.source_version ?? "—", false],
    ["Workspace", runtime?.workspace?.name ?? "Legacy", false],
    ["Generation", runtime?.workspace?.generation?.slice(0, 8) ?? "—", true],
    ["Ingress", runtime?.ingress ?? "—", false],
    [
      "Source",
      identity?.source_sha256
        ? `${identity.source_sha256.slice(0, 12)}… · ${identity.source_files} files`
        : "—",
      true,
    ],
    [
      "Interface build",
      build?.commit
        ? `${build.commit.slice(0, 7)}${build.dirty ? " (uncommitted changes)" : ""}`
        : build
          ? "Source archive"
          : "Not recorded",
      true,
    ],
    ["Python", identity?.python_version ?? "—", true],
    [
      "Build inputs",
      build?.inputs_sha256?.slice(0, 12) ?? "Not recorded",
      true,
    ],
    [
      "Served assets",
      assets?.status === "verified"
        ? `Bytes verified · ${assets.files} files · ${assets.assets_sha256?.slice(0, 12)}${assets.checked_at ? ` · checked ${new Date(assets.checked_at).toLocaleString()}` : ""}`
        : assets?.status === "mismatch"
          ? "Byte mismatch · rebuild and reload"
          : "Not verified",
      false,
    ],
    ...versions.map(([name, version]): [string, string, boolean] => [
      name,
      version ?? "not installed",
      true,
    ]),
    [
      "Licences",
      "Khipu is AGPL-3.0-or-later; the Station’s portable core is MIT.",
      false,
    ],
  ];
  return (
    <main id="main" className="settings-page">
      <h1>Settings</h1>
      <section className="settings-band" aria-labelledby="appearance-title">
        <h2 id="appearance-title">Appearance</h2>
        <div
          className="segmented"
          role="radiogroup"
          aria-labelledby="appearance-title"
        >
          {themes.map(([value, label]) => (
            <button
              key={value}
              type="button"
              role="radio"
              aria-checked={theme === value}
              tabIndex={theme === value ? 0 : -1}
              data-theme-choice={value}
              onClick={() => storeTheme(value)}
              onKeyDown={(event) => {
                const step = ["ArrowRight", "ArrowDown"].includes(event.key)
                  ? 1
                  : ["ArrowLeft", "ArrowUp"].includes(event.key)
                    ? -1
                    : 0;
                if (!step && !["Home", "End"].includes(event.key)) return;
                event.preventDefault();
                const index = themes.findIndex(([choice]) => choice === value);
                const next =
                  event.key === "Home"
                    ? 0
                    : event.key === "End"
                      ? themes.length - 1
                      : (index + step + themes.length) % themes.length;
                const choice = themes[next][0];
                storeTheme(choice);
                event.currentTarget.parentElement
                  ?.querySelector<HTMLElement>(
                    `[data-theme-choice="${choice}"]`,
                  )
                  ?.focus();
              }}
            >
              {label}
            </button>
          ))}
        </div>
        <small>
          System follows this computer’s light or dark setting. The choice is
          kept in this browser only.
        </small>
      </section>
      <p className="meta">
        Agents, the relay, the phone and Station sharing are on{" "}
        <a href="/connections">Connections</a>.
      </p>
      <section className="settings-band" aria-labelledby="about-title">
        <h2 id="about-title">About</h2>
        <p>
          <strong>Khipu - Centaur Listening System</strong>
        </p>
        <p>Cached, unavailable and approved are distinct states.</p>
        <dl className="settings-facts">
          {facts.map(([term, value, mono]) => (
            <div key={term}>
              <dt>{term}</dt>
              <dd className={mono ? "mono" : undefined}>{value}</dd>
            </div>
          ))}
        </dl>
        <small>
          The source identity covers Python files on disk when the app started,
          not code in memory, static assets or runtime qualification. Asset
          verification checks files on the server at page opening. It does not
          establish which bytes this browser loaded or qualify runtime behavior.
        </small>
      </section>
      <section className="settings-band" aria-labelledby="updates-title">
        <h2 id="updates-title">Updates</h2>
        <p>
          <button
            type="button"
            onClick={() => void handleCheckUpdates()}
            disabled={checkingUpdates}
          >
            {checkingUpdates
              ? "Checking GitHub Releases…"
              : "Check for updates"}
          </button>
        </p>
        {updateCheck && (
          <dl className="settings-facts">
            <div>
              <dt>Status</dt>
              <dd>
                {updateCheck.status === "unavailable"
                  ? `Unavailable (${updateCheck.detail ?? "offline"})`
                  : updateCheck.update_available
                    ? `Update available: ${updateCheck.latest_tag}`
                    : `Up to date (${updateCheck.current_version})`}
              </dd>
            </div>
            {updateCheck.latest_tag && (
              <div>
                <dt>Release</dt>
                <dd>
                  <a
                    href={updateCheck.release_url}
                    target="_blank"
                    rel="noreferrer"
                  >
                    {updateCheck.latest_tag}
                  </a>
                  {updateCheck.listening_stack_tag
                    ? ` · Listening Stack ${updateCheck.listening_stack_tag}`
                    : ""}
                </dd>
              </div>
            )}
            <div>
              <dt>Update command</dt>
              <dd className="mono">{updateCheck.update_command}</dd>
            </div>
          </dl>
        )}
      </section>
    </main>
  );
}
