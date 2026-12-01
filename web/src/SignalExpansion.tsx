import { useState } from "react";
import { request } from "./api";
import { useKhipu } from "./KhipuContext";

type Sound = {
  id: string;
  name: string;
  duration: number;
  sample_rate: number;
};
type Candidate = {
  title: string;
  audio_url: string;
  page_url: string;
  creator: string;
  catalog_id?: string;
  provider: string;
  last_successful_check?: string;
};
const base = "/api/owner/sources";

export function SignalExpansion() {
  const { options, setOptions, catalog } = useKhipu();
  const [directory, setDirectory] = useState("");
  const [soundFilter, setSoundFilter] = useState("");
  const [sounds, setSounds] = useState<Sound[]>([]);
  const [sweep, setSweep] = useState("next_file");
  const [seed, setSeed] = useState(0);
  const [provider, setProvider] = useState("radio");
  const [name, setName] = useState("");
  const [country, setCountry] = useState("");
  const [tag, setTag] = useState("");
  const [results, setResults] = useState<Candidate[]>([]);
  const [url, setUrl] = useState("");
  const [rights, setRights] = useState("");
  const [consent, setConsent] = useState(false);
  const [candidate, setCandidate] = useState<Candidate | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  async function perform(action: () => Promise<void>) {
    setBusy(true);
    setNotice("");
    try {
      await action();
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "Signal unavailable");
    } finally {
      setBusy(false);
    }
  }
  function chooseSound(sound: Sound) {
    setOptions((o) => ({
      ...o,
      source: {
        ...o.source,
        kind: "file",
        ref: `folder:${sound.id}`,
        label: sound.name,
        start_seconds: 0,
        folder_sweep: {
          mode: sweep,
          seed,
          membership:
            sweep === "random_window" ? [sound.id] : sounds.map((s) => s.id),
        },
      },
    }));
    setNotice(
      `Selected ${sound.name}. Loop membership and seed are saved with the plan.`,
    );
  }
  return (
    <details className="source-card">
      <summary>More signals · folders, directories and streams</summary>
      <h3>Folder of sounds</h3>
      <p>
        Index an allowed local folder. Choose a sound for a single window, or
        use its folder sweep in Loop and Swarm.
      </p>
      <label>
        Sound directory
        <input
          value={directory}
          onChange={(e) => setDirectory(e.target.value)}
          placeholder="Path inside an allowed sound root"
        />
      </label>
      <button
        disabled={busy}
        onClick={() =>
          void perform(async () => {
            const r = await request<{ roots: string[] }>(`${base}/folders`);
            setNotice(`Allowed roots: ${r.roots.join(" · ")}`);
          })
        }
      >
        Show allowed roots
      </button>
      <button
        disabled={busy || !directory}
        onClick={() =>
          void perform(async () => {
            const r = await request<{ files: Sound[]; skipped: number }>(
              `${base}/folders/refresh`,
              { body: { directory }, timeout: 75000 },
            );
            setSounds(r.files);
            setNotice(
              `${r.files.length} sounds indexed; ${r.skipped} skipped. Existing plans keep their membership.`,
            );
          })
        }
      >
        Refresh folder
      </button>
      <label>
        Folder sweep
        <select value={sweep} onChange={(e) => setSweep(e.target.value)}>
          <option value="next_file">Next file</option>
          <option value="random_file">Random file · seeded</option>
          <option value="random_window">Random window of one file</option>
        </select>
      </label>
      <label>
        Sweep seed
        <input
          type="number"
          min={0}
          max={2147483647}
          value={seed}
          onChange={(e) => setSeed(Number(e.target.value))}
        />
      </label>
      {!!sounds.length && (
        <label>
          Filter folder sounds
          <input
            value={soundFilter}
            onChange={(e) => setSoundFilter(e.target.value)}
          />
          <small>
            Showing up to 100 matches; the sweep includes all {sounds.length}{" "}
            indexed sounds.
          </small>
        </label>
      )}
      <div className="signal-options">
        {sounds
          .filter((sound) =>
            sound.name.toLowerCase().includes(soundFilter.toLowerCase()),
          )
          .slice(0, 100)
          .map((sound) => (
            <button
              key={sound.id}
              onClick={() => chooseSound(sound)}
              aria-pressed={options.source.ref === `folder:${sound.id}`}
            >
              {sound.name} · {sound.duration.toFixed(1)} s · {sound.sample_rate}{" "}
              Hz
            </button>
          ))}
      </div>
      <h3>World radio and open microphones</h3>
      <button
        disabled={busy}
        onClick={() =>
          void perform(async () => {
            const r = await request<{
              results: Candidate[];
              checked_at: string;
            }>(`${base}/directory/curated`);
            setResults(r.results);
            setNotice(
              `Curated discovery batch checked ${r.checked_at}. Source permission still required.`,
            );
          })
        }
      >
        Browse curated discovery batch
      </button>
      <label>
        Directory
        <select value={provider} onChange={(e) => setProvider(e.target.value)}>
          <option value="radio">Radio Browser</option>
          <option value="open_mics">Locus Sonus · open microphones</option>
        </select>
      </label>
      <label>
        Name
        <input
          value={name}
          onChange={(e) => setName(e.target.value)}
          maxLength={100}
        />
      </label>
      <label>
        Country
        <input
          value={country}
          onChange={(e) => setCountry(e.target.value)}
          maxLength={100}
        />
      </label>
      {provider === "radio" && (
        <label>
          Tag
          <input
            value={tag}
            onChange={(e) => setTag(e.target.value)}
            maxLength={100}
          />
        </label>
      )}
      <button
        disabled={busy}
        onClick={() =>
          void perform(async () => {
            const r = await request<{ results: Candidate[]; cached: boolean }>(
              `${base}/directory?${new URLSearchParams({ provider, name, country, tag })}`,
            );
            setResults(r.results);
            setNotice(
              `${r.results.length} directory entries${r.cached ? " · cached" : ""}. No audio captured.`,
            );
          })
        }
      >
        Search directory
      </button>
      <div className="signal-options">
        {results.map((row, i) => (
          <div key={`${row.audio_url}:${i}`}>
            <button
              onClick={() => {
                setCandidate(row);
                setUrl(row.audio_url);
                setRights(row.page_url);
                setConsent(false);
              }}
            >
              {row.title} · {row.creator}
            </button>{" "}
            <a href={row.page_url} target="_blank" rel="noreferrer">
              Source terms ↗
            </a>
            {row.last_successful_check && (
              <small>
                {" "}
                Directory last successful check: {row.last_successful_check}
              </small>
            )}
          </div>
        ))}
      </div>
      <h3>Direct stream URL</h3>
      <p>
        Direct HTTP(S) audio only. HLS and playlists are unavailable. Temporary
        capture produces a listening record without keeping an audio object or
        spectral views.
      </p>
      <label>
        Stream URL
        <input
          type="url"
          value={url}
          onChange={(e) => {
            setUrl(e.target.value);
            setCandidate(null);
            setConsent(false);
          }}
        />
      </label>
      <label>
        Source / rights reference
        <input
          value={rights}
          onChange={(e) => {
            setRights(e.target.value);
            setConsent(false);
          }}
        />
      </label>
      <label>
        <input
          type="checkbox"
          checked={consent}
          onChange={(e) => setConsent(e.target.checked)}
        />
        I have reviewed the source conditions and permit temporary listening
        capture (up to 10 seconds).
      </label>
      <button
        disabled={busy || !consent || !rights.trim() || !url}
        onClick={() =>
          void perform(async () => {
            const r = await request<{ id: string }>(`${base}/registered`, {
              body: {
                url,
                consent: "granted",
                consent_ref: "station-explicit-temporary-listening",
                rights_ref: rights,
                source_ref:
                  candidate?.provider === "Radio Browser" &&
                  candidate.catalog_id
                    ? `https://www.radio-browser.info/history/${candidate.catalog_id}`
                    : rights,
                retention: "temp_only",
                max_seconds: 10,
              },
            });
            setOptions((o) => ({
              ...o,
              memory: "record",
              aperture: o.aperture ? { ...o.aperture, views: [] } : undefined,
              source: {
                ...o.source,
                folder_sweep: undefined,
                kind: "radio",
                ref: r.id,
                label: candidate?.title || "Direct stream",
                retain_library_audio: false,
              },
            }));
            catalog.refresh();
            setNotice("Registered and selected. Start Listening when ready.");
          })
        }
      >
        Register and select
      </button>
      <p>
        For what is playing on this Mac, open Microphone &amp; interface →
        System output. The configured loopback backend is required; capture
        remains temporary. Review source conditions before capture. Browse{" "}
        <a
          href="https://openwebcamdb.com/webcams"
          target="_blank"
          rel="noreferrer"
        >
          OpenWebcamDB ↗
        </a>{" "}
        for external players; Khipu does not extract their streams.
      </p>
      {notice && <p role="status">{notice}</p>}
    </details>
  );
}
