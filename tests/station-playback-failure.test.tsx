/**
 * V03: a playback failure used to clear the selected sound before recording its error, and the
 * alert was rendered only for a selected sound, so the reader saw playback stop without a reason.
 * These tests mount the Sound player and check that every kind of failure is shown, that media is
 * still released, and that a retry or a dismissal behaves.
 */
import React from "react";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { test } from "node:test";
import { JSDOM } from "jsdom";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { player } from "../web/src/station/audio/player.ts";
import {
  AudioBackendContext,
  gate,
  type AudioBackend,
} from "../web/src/station/audio/playback.ts";
import { SoundPlayer } from "../web/src/station/panels/SoundPlayer.tsx";
import { createState } from "../web/src/station/store/reduce.ts";
import { openPackage } from "../web/src/station/sources/package.ts";
import { readFileSync } from "node:fs";

Object.assign(globalThis, { React });

class FakeAudio extends EventTarget {
  paused = true;
  src = "";
  preload = "";
  volume = 1;
  currentTime = 0;
  duration = 1;
  play() {
    this.paused = false;
    this.dispatchEvent(new Event("play"));
    return Promise.resolve();
  }
  pause() {
    this.paused = true;
    this.dispatchEvent(new Event("pause"));
  }
  removeAttribute() {
    this.src = "";
  }
}

const alias = "snd_0123456789abcdef0123";
const sharing = {
  generated: true,
  input_excerpts: true,
  research_samples: true,
};
const settle = async () => {
  for (let i = 0; i < 40; i++) await Promise.resolve();
};

function stateWith(
  role: "output" | "input" = "output",
  extra: Record<string, unknown> = {},
) {
  const state = createState();
  state.sounds.set(alias, {
    alias,
    role,
    records: [],
    parents: [],
    provider: "stable_audio_mlx",
    model: "sm-sfx",
    durationSeconds: 2,
    ...extra,
  });
  return state;
}

function mount(backend: AudioBackend, state = stateWith()) {
  const window = new JSDOM('<div id="root"></div>', { url: "http://station" })
    .window;
  Object.assign(globalThis, {
    window,
    document: window.document,
    IS_REACT_ACT_ENVIRONMENT: true,
    Audio: FakeAudio,
  });
  const root = createRoot(window.document.getElementById("root")!);
  const render = () =>
    root.render(
      <AudioBackendContext.Provider value={backend}>
        <SoundPlayer state={state} sharing={sharing} content={null} />
      </AudioBackendContext.Provider>,
    );
  return {
    window,
    root,
    render,
    text: () => window.document.body.textContent ?? "",
    alert: () => window.document.querySelector('[role="alert"]'),
    button: (label: string) =>
      [...window.document.querySelectorAll("button")].find(
        (b) => b.textContent === label,
      ),
  };
}

async function withMounted(
  backend: AudioBackend,
  run: (m: ReturnType<typeof mount>) => Promise<void>,
  state?: ReturnType<typeof stateWith>,
) {
  gate.set(true);
  const m = mount(backend, state);
  try {
    await act(async () => m.render());
    await run(m);
  } finally {
    await act(async () => {
      player.stop();
      m.root.unmount();
    });
    gate.set(false);
    m.window.close();
  }
}

test("an unavailable sound says why, releases its media, and can be retried", async (t) => {
  const created: string[] = [],
    revoked: string[] = [];
  t.mock.method(URL, "createObjectURL", () => {
    const url = `blob:${created.length}`;
    created.push(url);
    return url;
  });
  t.mock.method(URL, "revokeObjectURL", (url: string) => revoked.push(url));
  let available = false;
  const backend: AudioBackend = {
    id: "khipu",
    peaks: async () => ({ state: "unavailable" }),
    audio: async () => {
      if (!available)
        throw new Error("Sound is no longer available in the library");
      return new Blob(["audio"]);
    },
    authorize: async () => ({ authorized: true }),
  };
  await withMounted(backend, async (m) => {
    await act(async () => {
      await player.toggle(alias, backend);
    });
    assert.equal(
      player.state.alias,
      undefined,
      "the failed sound's media is released",
    );
    assert.ok(
      m.alert(),
      "the failure is announced even though no sound is selected",
    );
    assert.match(
      m.text(),
      /A generated sound could not play\. Sound is no longer available in the library/,
    );
    available = true;
    await act(async () => {
      m.button("Try again")!.click();
      await settle();
    });
    assert.equal(player.state.status, "playing");
    assert.equal(m.alert(), null);
    await act(async () => {
      player.stop();
    });
    assert.deepEqual(revoked, created);
  });
});

test("an owner that never confirms permission is reported as a timeout", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout", "Date"], now: Date.now() });
  const backend: AudioBackend = {
    id: "khipu",
    peaks: async () => ({ state: "unavailable" }),
    audio: async () => new Blob(["audio"]),
    authorize: () => new Promise(() => {}),
  };
  await withMounted(backend, async (m) => {
    await act(async () => {
      void player.toggle(alias, backend);
      await settle();
    });
    await act(async () => {
      t.mock.timers.tick(5001);
      await settle();
    });
    assert.equal(player.state.status, "error");
    assert.match(
      m.text(),
      /did not confirm permission to play this sound in time/,
    );
  });
});

test("an expired research sample and a denied sound each state their reason", async () => {
  const expired: AudioBackend = {
    id: "khipu",
    peaks: async () => ({ state: "unavailable" }),
    audio: async () => new Blob(["audio"]),
    authorize: async () => ({
      authorized: true,
      expires_at: new Date(Date.now() - 1000).toISOString(),
    }),
  };
  const future = new Date(Date.now() + 60_000).toISOString();
  await withMounted(
    expired,
    async (m) => {
      await act(async () => {
        await player.toggle(alias, expired);
      });
      assert.match(
        m.text(),
        /An input excerpt could not play\. This research sample has expired/,
      );
      await act(async () => {
        m.button("Dismiss")!.click();
      });
      assert.equal(m.alert(), null);
      assert.equal(player.state.failed, undefined);
    },
    stateWith("input", { kind: "research_sample", expiresAt: future }),
  );
  const denied: AudioBackend = {
    id: "khipu",
    peaks: async () => ({ state: "unavailable" }),
    audio: async () => new Blob(["audio"]),
    authorize: async () => ({ authorized: false }),
  };
  await withMounted(denied, async (m) => {
    await act(async () => {
      await player.toggle(alias, denied);
    });
    assert.match(m.text(), /Khipu no longer permits playing this sound/);
  });
});

test("a package sound whose bytes do not match the manifest is refused on screen", async () => {
  const encoder = new TextEncoder();
  const digest = (bytes: Uint8Array) =>
    createHash("sha256").update(bytes).digest("hex");
  const timelineRaw = readFileSync(
    "docs/contracts/station/fixtures/timeline.swarm.synthetic.json",
  );
  const timeline = JSON.parse(timelineRaw.toString());
  const wav = new Uint8Array([82, 73, 70, 70, 1, 2, 3, 4, 5, 6, 7, 8]);
  const audioFile = `audio/${digest(wav)}.wav`;
  const files = new Map<string, Uint8Array>([
    ["timeline.json", new Uint8Array(timelineRaw)],
    [
      "content.json",
      encoder.encode(
        JSON.stringify({
          contract: "telar/station-content/v1",
          audience: "local",
          items: [],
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
              role: "output",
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
          ],
        }),
      ),
    ],
    [audioFile, wav],
  ]);
  files.set(
    "manifest.json",
    encoder.encode(
      JSON.stringify({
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
        cannot_establish: [],
      }),
    ),
  );
  const tampered = new Uint8Array(wav);
  tampered[5] ^= 1;
  files.set(audioFile, tampered);
  const fetchImpl = (async (url: string) => {
    const bytes = files.get(url.replace("/api/owner/station/packages/p/", ""));
    return bytes
      ? new Response(bytes as Uint8Array<ArrayBuffer>)
      : new Response("{}", { status: 404 });
  }) as typeof fetch;
  const pkg = await openPackage("p", fetchImpl);
  await withMounted(pkg.backend, async (m) => {
    await act(async () => {
      await player.toggle(alias, pkg.backend);
    });
    assert.match(m.text(), /could not play\..*does not match the manifest/);
    assert.ok(
      m.button("Try again"),
      "a package sound can be retried; it will be verified again",
    );
  });
});

test("a deliberate stop clears a shown failure", async () => {
  const backend: AudioBackend = {
    id: "khipu",
    peaks: async () => ({ state: "unavailable" }),
    audio: async () => {
      throw new Error("Owner unavailable");
    },
  };
  await withMounted(backend, async (m) => {
    await act(async () => {
      await player.toggle(alias, backend);
    });
    assert.ok(m.alert());
    await act(async () => {
      player.stop();
    });
    assert.equal(m.alert(), null);
  });
});
