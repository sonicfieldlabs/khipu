import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { gate } from "../web/src/station/audio/playback.ts";
import {
  listPackages,
  openPackage,
  PackageError,
  packageInputs,
  packageProvenance,
} from "../web/src/station/sources/package.ts";

const encoder = new TextEncoder();
const digest = (bytes: Uint8Array) =>
  createHash("sha256").update(bytes).digest("hex");
const timelineRaw = readFileSync(
  "docs/contracts/station/fixtures/timeline.swarm.synthetic.json",
);
const timeline = JSON.parse(timelineRaw.toString());
const alias = "snd_0123456789abcdef0123";
const wav = new Uint8Array([82, 73, 70, 70, 1, 2, 3, 4, 5, 6, 7, 8]);

/** A small package: the synthetic Swarm timeline, two content answers and one sound. */
function build(change: (files: Map<string, Uint8Array>) => void = () => {}) {
  const ref = { kind: "record_summary", id: "akm_one" };
  const audioFile = `audio/${digest(wav)}.wav`;
  const files = new Map<string, Uint8Array>([
    ["timeline.json", new Uint8Array(timelineRaw)],
    [
      "content.json",
      encoder.encode(
        JSON.stringify({
          contract: "telar/station-content/v1",
          audience: "local",
          items: [
            { ref, state: "shared", text: "Rain on a metal roof" },
            { ref: { kind: "tags", id: "x" }, state: "withheld" },
          ],
        }),
      ),
    ],
    [
      "audio.json",
      encoder.encode(
        JSON.stringify({
          requested: true,
          items: [
            {
              alias,
              role: "input",
              records: ["akm_one"],
              state: "included",
              file: audioFile,
              sha256: digest(wav),
              bytes: wav.byteLength,
              peaks: {
                state: "derived",
                bins: [[-0.5, 0.5]],
                duration_seconds: 1,
              },
            },
            {
              alias: "snd_ffffffffffffffffffff",
              role: "input",
              records: ["akm_two"],
              state: "not_included",
              reason: "over the package audio limit",
            },
          ],
        }),
      ),
    ],
    [audioFile, wav],
  ]);
  const manifest = {
    contract: "telar/station-package/v1",
    created_at: "2026-09-24T02:58:37+00:00",
    producer: { system: "Khipu", version: "0.4.0" },
    workspace: { name: "Testing" },
    session: timeline.session,
    audience: "local",
    sharing: { audio: { generated: true, input_excerpts: true } },
    counts: {},
    files: [...files].map(([path, bytes]) => ({
      path,
      sha256: digest(bytes),
      bytes: bytes.byteLength,
    })),
    cannot_establish: ["Content was resolved when this package was written."],
  };
  files.set("manifest.json", encoder.encode(JSON.stringify(manifest)));
  change(files);
  const fetchImpl = async (url: string) => {
    const bytes = files.get(url.replace("/api/owner/station/packages/p/", ""));
    return bytes
      ? new Response(bytes as Uint8Array<ArrayBuffer>, { status: 200 })
      : new Response("{}", { status: 404 });
  };
  return { fetchImpl: fetchImpl as typeof fetch, ref, audioFile };
}

test("a package opens after its indexes match the manifest, and its content is what it holds", async () => {
  const { fetchImpl, ref } = build();
  const pkg = await openPackage("p", fetchImpl);
  assert.equal(pkg.timeline.session.key, timeline.session.key);
  assert.equal(pkg.content.get(ref)?.text, "Rain on a metal roof");
  assert.equal(pkg.content.get({ kind: "tags", id: "x" })?.state, "withheld");
  pkg.content.want([{ kind: "record_summary", id: "elsewhere" }]);
  assert.deepEqual(
    pkg.content.get({ kind: "record_summary", id: "elsewhere" }),
    { state: "unavailable", reason: "Not in this package" },
  );
  assert.ok(
    pkg.backend.has!(alias) && !pkg.backend.has!("snd_ffffffffffffffffffff"),
  );
  assert.equal(pkg.omitted[0].reason, "over the package audio limit");
  assert.equal(
    (await pkg.backend.peaks(alias, new AbortController().signal)).bins?.length,
    1,
  );
  assert.deepEqual([...packageInputs(pkg)], [["akm_one", alias]]);
  assert.match(packageProvenance(pkg), /Khipu 0\.4\.0 \(Testing\).*verified/);
});

test("a changed byte in a JSON file refuses the whole package", async () => {
  for (const path of ["timeline.json", "content.json", "audio.json"]) {
    const { fetchImpl } = build((files) => {
      const bytes = new Uint8Array(files.get(path)!);
      bytes[bytes.length - 2] ^= 1;
      files.set(path, bytes);
    });
    await assert.rejects(
      openPackage("p", fetchImpl),
      (e: Error) =>
        e instanceof PackageError &&
        e.message.includes(`${path} does not match`),
    );
  }
});

test("audio plays only after its own digest checks, and a changed byte is refused", async () => {
  gate.set(true);
  try {
    const good = await openPackage("p", build().fetchImpl);
    assert.equal((await good.backend.audio(alias)).size, wav.byteLength);
    const tampered = build((files) => {
      const [path] = [...files.keys()].filter((k) => k.startsWith("audio/"));
      const bytes = new Uint8Array(files.get(path)!);
      bytes[5] ^= 1;
      files.set(path, bytes);
    });
    const pkg = await openPackage("p", tampered.fetchImpl);
    await assert.rejects(
      pkg.backend.audio(alias),
      /does not match the manifest/,
    );
    await assert.rejects(
      pkg.backend.audio("snd_ffffffffffffffffffff"),
      /not in the package/,
    );
  } finally {
    gate.set(false);
  }
});

test("a manifest that lists an unsafe path or disagrees with audio.json is refused", async () => {
  const unsafe = build((files) => {
    const m = JSON.parse(new TextDecoder().decode(files.get("manifest.json")));
    m.files.push({
      path: "../station.local.json",
      sha256: "0".repeat(64),
      bytes: 1,
    });
    files.set("manifest.json", encoder.encode(JSON.stringify(m)));
  });
  await assert.rejects(
    openPackage("p", unsafe.fetchImpl),
    /Invalid or duplicate package file/,
  );
  await assert.rejects(
    openPackage("../p", unsafe.fetchImpl),
    /Not a package name/,
  );
  const other = build((files) => {
    const a = JSON.parse(new TextDecoder().decode(files.get("audio.json")));
    a.items[0].sha256 = "1".repeat(64);
    const bytes = encoder.encode(JSON.stringify(a));
    files.set("audio.json", bytes);
    const m = JSON.parse(new TextDecoder().decode(files.get("manifest.json")));
    m.files.find((f: { path: string }) => f.path === "audio.json").sha256 =
      digest(bytes);
    m.files.find((f: { path: string }) => f.path === "audio.json").bytes =
      bytes.byteLength;
    files.set("manifest.json", encoder.encode(JSON.stringify(m)));
  });
  await assert.rejects(openPackage("p", other.fetchImpl), /does not vouch/);
});

test("packages are read from Khipu's listing and its package file route", async () => {
  const { fetchImpl } = build();
  const calls: string[] = [];
  const listing = {
    packages: [
      {
        name: "p",
        state: "awaiting_verification",
        session: timeline.session,
        created_at: "2026-09-24T02:58:37+00:00",
        counts: { events: 1 },
      },
      {
        name: "broken",
        state: "invalid",
        reason: "Unreadable or malformed package manifest",
      },
      { name: "../escape", state: "awaiting_verification" },
    ],
  };
  const recording = (async (url: string) => {
    calls.push(url);
    return url === "/api/owner/station/packages"
      ? new Response(JSON.stringify(listing))
      : fetchImpl(url);
  }) as typeof fetch;
  const rows = await listPackages(recording);
  assert.deepEqual(
    rows.map((row) => [row.name, row.state]),
    [
      ["p", "awaiting_verification"],
      ["broken", "invalid"],
    ],
  );
  await openPackage("p", recording);
  assert.equal(calls[0], "/api/owner/station/packages");
  assert.ok(
    calls
      .slice(1)
      .every((url) => url.startsWith("/api/owner/station/packages/p/")),
  );
  assert.ok(calls.includes("/api/owner/station/packages/p/manifest.json"));
});

test("malformed package envelopes fail before rendering", async () => {
  for (const mutate of [
    (m: any) => {
      m.producer = null;
    },
    (m: any) => {
      m.workspace = "broken";
    },
    (m: any) => {
      m.session.id = "different";
    },
    (m: any) => {
      m.files.push(m.files[0]);
    },
    (m: any) => {
      m.files = m.files.filter((r: any) => r.path !== "audio.json");
    },
    (m: any) => {
      m.counts.events = "many";
    },
    (m: any) => {
      m.sharing.audio.generated = "yes";
    },
  ]) {
    const fixture = build((files) => {
      const value = JSON.parse(
        new TextDecoder().decode(files.get("manifest.json")),
      );
      mutate(value);
      files.set("manifest.json", encoder.encode(JSON.stringify(value)));
    });
    await assert.rejects(openPackage("p", fixture.fetchImpl), PackageError);
  }
});

test("index verification wording does not claim unread audio has been verified", async () => {
  const pkg = await openPackage("p", build().fetchImpl);
  assert.match(packageProvenance(pkg), /audio verified on playback/);
  assert.doesNotMatch(packageProvenance(pkg), /every file verified/);
});

test("matching digests do not excuse duplicate or undisclosed index content", async () => {
  for (const mode of [
    "content_duplicate",
    "withheld_text",
    "audio_duplicate",
    "audio_role",
  ]) {
    const fixture = build((files) => {
      const path = mode.startsWith("audio") ? "audio.json" : "content.json";
      const index = JSON.parse(new TextDecoder().decode(files.get(path)));
      if (mode.endsWith("duplicate")) index.items.push(index.items[0]);
      else if (mode === "withheld_text") index.items[0].state = "withheld";
      else index.items[0].role = "research_sample";
      const bytes = encoder.encode(JSON.stringify(index));
      files.set(path, bytes);
      const manifest = JSON.parse(
        new TextDecoder().decode(files.get("manifest.json")),
      );
      Object.assign(
        manifest.files.find((row: { path: string }) => row.path === path),
        { bytes: bytes.length, sha256: digest(bytes) },
      );
      files.set("manifest.json", encoder.encode(JSON.stringify(manifest)));
    });
    await assert.rejects(openPackage("p", fixture.fetchImpl), PackageError);
  }
});
