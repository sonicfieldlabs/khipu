# Origin of this directory

The Listening Station's portable core, moved into Khipu on 25 September 2026 from `SFL/station` commit
**`b4a5ce480cae92bc62fb05c986f2e6299177fe6d`**. It is MIT-licensed, like the Station: see
`LICENSE` here. The rest of Khipu is AGPL-3.0-or-later; `NOTICE` says which is which.

**The boundary.** Nothing in this directory imports from outside it. What ties the Station to
Khipu is AGPL and lives beside it:

- `../StationPage.tsx`, the page;
- `../stationRoutes.ts`, the request base, the fetch wrapper that checks the workspace, and the
  playback-session binding.

A reader kept apart from Khipu, which replays exported sessions, takes its copy of the player from
this directory (D-14): first at Khipu `b6909e1`, and with the compact mode at Khipu `0156bba`. Its
first copy was taken from the Station at `dd7a268`.

**Formatting.** The files were copied byte for byte from the commit above, then formatted with
Khipu's Prettier (3.6.2) in a commit of their own. The syntax trees of all 30 files are the same
before and after, compared with typescript-estree: whitespace, quotes, parentheses, trailing
commas, the quoting of plain keys and the line-breaking of JSX text are ignored, and comments are
compared as a multiset. The digests below are of the Station's files at that commit, before
formatting.

**Not moved.**

- `src/App.tsx` and `src/main.tsx` become `../StationPage.tsx`, without the fixture mode.
- `src/sources/fixture.ts` and `src/sources/source.ts` stay behind: there is no fixture mode
  (D-21), and the fixtures are test data.
- `src/styles/tokens.css` stays behind: the page takes Khipu's tokens.
- `src/styles/app.css` becomes `station.css`, scoped under `.station`.
- `server/*` and the Vite proxy retire. Pairing is gone, and package files are served by Khipu's
  own route (`station_package.open_package_file`).

## Changes since the move

Each is the smallest that binds the core to Khipu's own routes and playback session, and
each is listed here, file by file. The page's own changes (three modes, no fixture mode,
Replay for History) are in `../StationPage.tsx`.

- `sources/history.ts` has a symmetric `start()` / `stop()` lifecycle (26 September
  2026). Stopping aborts pending reads, clears retained timeline/identity and stops
  timers; starting requires the host to supply its current identity again. The
  Station page starts the source in effect setup and stops it in cleanup, including
  React StrictMode's setup/cleanup/setup cycle. Mounted disclosure and cursor
  regressions exercise that cycle. Frozen Station is not changed.
- `sources/khipu.ts` gains `routes` and `configureRoutes`: the Station routes' base, the package
  listing and file routes, and the fetch function, with Khipu's routes as defaults. The host sets
  them once before the Station mounts. Requests go to `routes.station` rather than `/khipu/`, and
  `explain` loses its pairing text, since no pairing remains.
- `sources/package.ts` reads Khipu's package listing (`routes.packages`) and files
  (`routes.packageFiles`) rather than `/packages/`. `PackageRow` carries the listing's `state`
  and `reason`.
- `audio/playback.ts`: the gate keeps no clock of its own. It follows the grant its host holds
  (`attach`, `set`, `hosted`); `enable()` and `disable()` ask the host, and closing takes effect at
  once. `PLAYBACK_MS` goes with the clock. Audio is read from `routes.station`.
- `panels/SoundPlayer.tsx` offers the gate control only when a host holds the grant, and names it
  as Khipu's playback session.
- `panels/Header.tsx` takes its title from the host, rather than showing its own wordmark.
- `station.css` is the Station's `src/styles/app.css`, scoped as described above, with its
  variables mapped once to Khipu's (see its header). Three rules at its end are Khipu's own, found in the
  page's first browser sitting (25 September 2026): link buttons and panel footers under Khipu's
  global button style, which made the memory map's paging row overflow a 390 px screen, and sound
  names that are ids with no break in them. On 29 September 2026 `.station .toggle` also resets
  `min-height` and `padding`, which the same global rule had set, so a Signals switch is 36×20
  again rather than a 36×42 block (audit of 29 September 2026, K-06). The reader keeps its own stylesheet.
  With DESIGN.md's tokens (U2, 29 September 2026) `--font-serif` maps to Khipu's sans, since Khipu
  uses no serif; the Station's markup and class names are unchanged.
  With U4 (29 September 2026) each selector is defined once: the two `.station` rules, and
  Khipu's own later rules for `button.link`, `.panel-foot` and `.play`, are merged into the rules
  they amended, with the same values, so nothing renders differently.
- An opt-in compact mode for an embedding (25 September 2026, for the reader's reading room). The
  five panels take `compact?: boolean`, default false, and `CompositionPanel` takes
  `open?: boolean`, default true, so the Station page, which passes neither, renders as before
  (`tests/station-compact.test.tsx`). When `compact` is set, the panel's root carries
  `data-density="compact"` and:
  - `ListeningLog`, `SignalsPanel` and `SoundPlayer` leave out their footnotes (`.note`);
  - `MemoryMap` shows its count as "n of m nodes", its paging and Expand buttons as labelled
    icons, and its mode as a labelled mark (▷ replay, ● live);
  - `MemoryBrowser` keeps its markup, including its paging line, and leaves density to the
    embedding's stylesheet.

  `station.css` had no compact rules until U7 (below), because the page did not use the mode. Contracts, `reduce`,
  `lines` and `compose` are unchanged, and so are the parity fixtures.

- Taken back from the reader's copy (29 September 2026, design plan U7), so that Khipu's Station page
  reads like the reader's. The changes were read in the reader's copy, which lists them, and the reader was not changed. Each is opt-in, and Khipu's defaults are unchanged
  (`tests/station-compact.test.tsx`).
  - `panels/ListeningLog.tsx` takes an optional `aside`, set at the right of its header, which now
    wraps its title in a `div`.
  - In compact mode the panels take the reader's names: Agent Listening, Akousmata Map (and its dialog
    and expand control), Auditum Browser (numbered 4, with the shorter description) and Agent Audio
    (numbered 5). The map's compact description is the shorter one.
  - `replay/TransportBar.tsx`'s play button carries the class `transport-play`, the name the reader's
    own transport uses, so the page can style it as the one primary control.

  Not taken: the reader's `gate.permanent` (the reader has no host and no timed grant) and its rule that
  the Sound Player draws no controls in a trace with no generated sounds. Khipu can play an input
  excerpt from the memory browser in such a trace, and its controls must stay. Khipu's failure
  handling already equals the reader's.

- Taken back from the reader's copy (13 October 2026, ship E4), so that a refresh of the reader's copy no
  longer drops them. Read in the reader's copy. Each is opt-in, and Khipu's defaults are unchanged
  except for the two guards noted.
  - `panels/ListeningLog.tsx` takes an optional `lineAction`, a control rendered at the end of a line
    (the reader: play the sound the line carries).
  - `panels/SoundPlayer.tsx` takes `heard` (default false): the input excerpts the listenings kept are
    listed beside the generated sounds, each named by its memory and numbered within its role, and
    only a listed sound gets the now-playing controls. Two guards apply to every embedding: the
    now-playing block needs a sound of the current state, and a failure is shown only for one. The
    shared player can still hold a sound of another trace while a new one renders. Without `heard`,
    an input excerpt played from the memory browser keeps its controls, as above.
  - `replay/Composition.tsx`'s `CompositionPanel` takes `summary`, the drawer's title (default
    "What this trace was made of"; the reader names it "Composition and event counts").
  - `panels/SignalsPanel.tsx` in compact mode keeps the source controls only (no "Now listening"
    block). Neither the page nor the reader renders this panel today.
  - `panels/MemoryMap.tsx` gives each node `role="img"`, so its label is announced.
  - `audio/peaks.ts` holds `Peaks` and `validatePeaks`, which `audio/playback.ts` re-exports, so a
    reader can admit waveform summaries without importing playback.

- `station.css`, U7 (29 September 2026): the Station's base face is sans, and the position line and
  provenance keep mono. Khipu's own rules at the end add the page's layout after the reader's replay
  hero (two rows, compact density, the source switches in the log's header, the lead row and
  primary play button of the transport), with the reader's variable names translated onto Khipu's
  tokens. `--rule` keeps Khipu's hairline where the rows set `--line` to ink.
- Circuits (N6, 13 November 2026), additive: `text/lines.ts` has a line for
  `listening.circuit_move`, `signal.station_cooled` and `listening.window_released` (a move word
  it does not know reads as "Circuit move"), and `store/reduce.ts` names a circuit's new window's
  station as the source in use. An older copy skips these kinds; the vendored copies are not
  refreshed for them.

## The files

| Station file                       | SHA-256 at `b4a5ce4`                                               | Here                           |
| ---------------------------------- | ------------------------------------------------------------------ | ------------------------------ |
| `src/contracts/types.ts`           | `d634921745d3ec69081c13b4b3160dd3eba471ea6cf01bc9dd1fe5bd87dda4ae` | `contracts/types.ts`           |
| `src/contracts/validate.ts`        | `95f8d84ee1c88fcb62809bc76a7789e8aa804254a1f4615a094125a385f82299` | `contracts/validate.ts`        |
| `src/contracts/packageManifest.ts` | `382a1d6a0932151925c7c564f1045909bb6b7ef2f99cf63f28fcef37cc72761f` | `contracts/packageManifest.ts` |
| `src/contracts/content.ts`         | `4934b542f45243bb10591573a5e826d2744560e5e71ca1f8595ccbf96432f851` | `contracts/content.ts`         |
| `src/store/reduce.ts`              | `da38c26de10447431f93e02586766cfd65262070b25f43e1788ccf2599a8ccd7` | `store/reduce.ts`              |
| `src/store/replay.ts`              | `98c9d36c412c604a215b6303d6e202d3e7c34643f60707e64acb24a53f188b6f` | `store/replay.ts`              |
| `src/text/lines.ts`                | `252eaaea4ea7f8e9f48d8d208cc40973b806d5586104cc838d133c43ab077dbf` | `text/lines.ts`                |
| `src/replay/composition.ts`        | `22df7ec978dff7061a137b0f855036fae00cea5456ce77f1ba148b09e7761f97` | `replay/composition.ts`        |
| `src/replay/Composition.tsx`       | `2e08201fa4dc3520026221707157761648a12c8c1f8de84ff85bac0c8c5e26c8` | `replay/Composition.tsx`       |
| `src/replay/TransportBar.tsx`      | `e5ece2aefa7af4565eeb475a59899a3e2f123433edb67a845a0a7b52c94b219a` | `replay/TransportBar.tsx`      |
| `src/graph/layout.ts`              | `f46de840e18bd93db822209a98a442c8213adfb8456e578fef2e95be92ec9430` | `graph/layout.ts`              |
| `src/panels/Footer.tsx`            | `d9b34d974bd13dfe03dfb8bd1e7e727051d5201ca2ebec3394d18968602b703e` | `panels/Footer.tsx`            |
| `src/panels/Header.tsx`            | `29e417ce1a01176b0905b694a13f11622dea476cc56ad0ddfa5a5e7c5bcd9730` | `panels/Header.tsx`            |
| `src/panels/ListeningLog.tsx`      | `754b2c951268a1542a7005a9f2c4ccaabef8de42721de68cfbc1192d3daee0ba` | `panels/ListeningLog.tsx`      |
| `src/panels/MemoryBrowser.tsx`     | `bb924940d7a3e25af782dd08b63884b2d9d38e6298f702547732c5459db2a4ef` | `panels/MemoryBrowser.tsx`     |
| `src/panels/MemoryMap.tsx`         | `70e64e5a1e8b5a3488ae469bfde70aeda85ccd1c5510cac75b28af6c44779956` | `panels/MemoryMap.tsx`         |
| `src/panels/SignalsPanel.tsx`      | `52d0da17276bf1fd6c1c08f9677ff46d33130a545773fc6fb5bc179233afc776` | `panels/SignalsPanel.tsx`      |
| `src/panels/SoundPlayer.tsx`       | `352dff89092da630e41c24398ae9adbbb61e7e5cd7389ee9ad11263b8222f155` | `panels/SoundPlayer.tsx`       |
| `src/audio/Waveform.tsx`           | `e84c058b3c230e8846207fd115d328441d821f92d8d8aa6a5e86f9960e62c78b` | `audio/Waveform.tsx`           |
| `src/audio/playback.ts`            | `2e7ab4f28d6b43dfbd60d65b29dd30996864a3ba8e533d88a682ec562f875d83` | `audio/playback.ts`            |
| `src/audio/player.ts`              | `5b8a602be2a6cf0cfb46ea8fe3b53261f44e080eb2ab44ef60cd2a51d0a99a69` | `audio/player.ts`              |
| `src/audio/policy.ts`              | `b22b304a353fbcd4ff0fa60c22d424e6c0e4509669b2dc1d2701da83bfd28e9f` | `audio/policy.ts`              |
| `src/ui/format.ts`                 | `e9c364fbc7f29bdd5a4fb12632548725d2a30b27643c331a37e918dc46ddfbf2` | `ui/format.ts`                 |
| `src/framing.ts`                   | `aa6c6a6a719320bcb0fe45cdec4f04cb5a51d6d9b0e5bdd6dc9ad7ae3d9f3c7c` | `framing.ts`                   |
| `src/sources/khipu.ts`             | `4d022fb9c3d1458560ba4caf29a7e28f0b472e84ec12489a0dee65079083ec64` | `sources/khipu.ts`             |
| `src/sources/live.ts`              | `61dfb2cce11ae8a1bedd7c2289ef8db6e57a0d519d68a80ab6487a050c7c5283` | `sources/live.ts`              |
| `src/sources/history.ts`           | `33a18f211bdaaf13a13b000044ae0d5704ab50b0e52e4c6cbdff65d9e1505ca3` | `sources/history.ts`           |
| `src/sources/disclosure.ts`        | `e81d1f0b91de0310892cd9f7b7b283aab937b2d88a305fa1c05688f6fc858325` | `sources/disclosure.ts`        |
| `src/sources/package.ts`           | `13ca62c8ad80d5ad87a1c64d3d7cbd7ac8283a0a076416400d07015873cc3b78` | `sources/package.ts`           |
| `src/content/content.ts`           | `0dcca71324378b8dd340d1ad484e09f2b8001b05628d3a1de3edd2ae63a448c4` | `content/content.ts`           |
