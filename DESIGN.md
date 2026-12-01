# Khipu design system

**Status: built 29–30 September 2026.** This file is the authority for how Khipu looks and
how its controls behave. `docs/design.md` keeps what each view does.

**Revised and built, 1 December 2026** (§13): the name Khipu - Centaur Listening System,
listening.md's family as the look, the two bundled typefaces, and a rail that starts with
listening. §1 to §12 describe what runs; §13 keeps the revision's drawings and its reasons.

The colour values are one JSON block (§2). `scripts/design_tokens.mjs` measures them, and
`tests/designTokens.test.ts` fails if a gate fails. The same block generates the CSS tokens, so the
document and the stylesheet cannot drift apart.

## 1. Premise

Khipu is an integrator's desk for a listening stack. It shows what the owners did, what was
retained, what is running and what is withheld. Evidence, receipts and states carry the visual
weight; it is not a dashboard of scores.

It belongs to one family with Cesta and oída, and takes from each:

- **From Cesta:** the structure. A left rail, a right inspector for the selection, open bands
  separated by hairlines, and mono metadata.
- **From oída:** one flat surface, a sans-only voice, the bottom-anchored action bar and Settings
  as a full page.
- **Its own voice:** each instrument keeps one. Cesta's is forest and oída's is charcoal. Khipu's is
  listening.md's: a lilac paper, plum titles, rose navigation and a violet action, and in dark a
  black with white ink and a lilac accent (since 1 December 2026; until then it was a blue).

The family rules:

- One surface, no cards.
- A hairline is always one-sided (`border-top` or `border-bottom`), never a box.
- One action hue.
- No success hue: full ink means fine, amber means caution, rust means failure.
- Metadata speaks in mono.

## 2. Tokens

Three themes are offered: **Light**, **Dark** and **System**, which follows
`prefers-color-scheme`. Light is the default.

| Role | Token | Light | Dark |
| --- | --- | --- | --- |
| The one surface | `--bg` | `#f5f2ff` | `#050606` |
| Controls (fields, secondary buttons) | `--ctl` | `#fdfcff` | `#111213` |
| Wells, hover wash | `--well` | `#ece7fb` | `#161718` |
| Selected, current | `--sel` | `#e4dcfa` | `#22212a` |
| Hairlines | `--line` | `#ddd3f5` | `#26262b` |
| Dividers, scrollbar thumb | `--soft` | `#a497c4` | `#55545e` |
| Field, switch and track boundary | `--edge` | `#81759e` | `#6e6c78` |
| Text | `--ink` | `#241b38` | `#ffffff` |
| Secondary text | `--muted` | `#564d69` | `#c9c6d3` |
| Micro-labels, metadata | `--faint` | `#5f5675` | `#a9a6b4` |
| Page and section titles | `--title` | `#754a7d` | `#c49ad7` |
| Navigation at rest (rail rows, the phone's tabs) | `--nav` | `#8c486c` | `#cd86a8` |
| The one action | `--primary` | `#7a52ff` | `#ffffff` |
| Text on the action | `--primary-ink` | `#ffffff` | `#050606` |
| Links, focus, current marker | `--accent` | `#5b34d9` | `#c9a9ff` |
| Caution | `--warn` | `#7f5418` | `#e0b26c` |
| Failure | `--bad` | `#9a3a30` | `#ee9184` |

Khipu shares listening.md's family: a lilac paper, plum titles, rose navigation and a violet
action in light; black with white ink, plum and rose lifted, and a lilac accent in dark. In dark,
the action inverts to white, as listening.md's black theme does, and the lilac is the accent.
Where Khipu's gates are stricter than a reading page's, the family's tones are adjusted: links,
focus and the current marker use a deeper violet (`#5b34d9`, 6.48:1 on the paper) than the action
(`#7a52ff`, which measures 4.25:1 as text but carries white at 4.69:1 as a fill); the faint grey
is darker (the reader's `#8f84a8` measures 3.15:1); navigation is a shade deeper (`#8c486c`) so it
passes on the selected surface; and fields keep an `--edge` of their own.

The measured contrast of every pair is in §12. Two choices behind these values:

- **The family's faint grey is too light.** oída's `--faint` measures 3.0:1 on its own background,
  and Cesta's committed one 3.1:1. Both fail AA for text, so Khipu's is darker in light and lighter
  in dark.
- **A field needs a boundary.** Cesta and oída tell a field from the surface by fill alone, but the
  control fill measures 1.07:1 against the background in light and 1.11:1 in dark. That is below
  WCAG 1.4.11's 3:1 for a control's boundary. Fields, switches and segmented tracks therefore carry
  a 1 px `--edge`. Buttons keep fill-only states, because their text identifies them.

Sub-well washes use `color-mix(in srgb, var(--well) N%, transparent)`, not new tokens.

<!-- tokens:begin -->
```json
{
  "themes": {
    "light": {
      "bg": "#f5f2ff", "ctl": "#fdfcff", "well": "#ece7fb", "sel": "#e4dcfa",
      "line": "#ddd3f5", "soft": "#a497c4", "edge": "#81759e",
      "ink": "#241b38", "muted": "#564d69", "faint": "#5f5675",
      "title": "#754a7d", "nav": "#8c486c",
      "primary": "#7a52ff", "primary-ink": "#ffffff", "accent": "#5b34d9",
      "warn": "#7f5418", "bad": "#9a3a30"
    },
    "dark": {
      "bg": "#050606", "ctl": "#111213", "well": "#161718", "sel": "#22212a",
      "line": "#26262b", "soft": "#55545e", "edge": "#6e6c78",
      "ink": "#ffffff", "muted": "#c9c6d3", "faint": "#a9a6b4",
      "title": "#c49ad7", "nav": "#cd86a8",
      "primary": "#ffffff", "primary-ink": "#050606", "accent": "#c9a9ff",
      "warn": "#e0b26c", "bad": "#ee9184"
    }
  },
  "owners": {
    "order": ["signals", "listening", "memory", "reasoning", "generation"],
    "light": { "signals": "#eb6834", "listening": "#1baf7a", "memory": "#2a78d6", "reasoning": "#e87ba4", "generation": "#008300" },
    "dark": { "signals": "#d95926", "listening": "#199e70", "memory": "#3987e5", "reasoning": "#d55181", "generation": "#008300" }
  },
  "gates": {
    "text": ["ink", "muted", "faint", "title", "nav", "accent", "warn", "bad"],
    "surfaces": ["bg", "ctl", "well", "sel"],
    "reserved": ["warn", "bad", "accent", "primary"]
  }
}
```
<!-- tokens:end -->

**Sizes, radii and layers:**

- **Spacing** on a 4 px base: 2, 4, 6, 8, 12, 16, 20, 24, 32, 40, 56.
- **Radii:** 7 px for compact controls, 8 px by default, 10 px for boxes that must exist (the
  inspector sheet, the run bar), 12 px for overlays, full for pills and dots.
- **Shadows:** only overlays (dialogs, menus, the inspector sheet) elevate. Light uses
  `0 12px 40px rgb(0 0 0 / 0.18)`, dark `0 14px 40px rgb(0 0 0 / 0.45)`. Content never has a shadow.
- **Layers:** `--z-rail` 30, `--z-runbar` 35, `--z-topbar` 40, `--z-sheet` 50, `--z-dialog` 100,
  `--z-toast` 150, `--z-skip` 1000.

## 3. Owner hues, and what they may do

Five hues name the stack's owners in visualisations only: Observatory, the Station's memory map and
log, Monitor's stage bars and Eval's charts. **They never colour status, text or controls.**

| Owner | Light | Dark |
| --- | --- | --- |
| Signals (sources, Cosmoaudition) | `#eb6834` | `#d95926` |
| Listening (Oída) | `#1baf7a` | `#199e70` |
| Memory (Akousmata) | `#2a78d6` | `#3987e5` |
| Reasoning (router, reasoner) | `#e87ba4` | `#d55181` |
| Generation (GERM) | `#008300` | `#008300` |

The hues are the six-hue subset of the validated reference palette in the data-visualisation
method, less its yellow and red, which sit too close to Khipu's caution and failure, and less its
violet, which sits too close to the action blue. The order is fixed, and it is the order that
passes. Measured in §12:

- **In their fixed order,** neighbours are ≥ 9.2 apart under simulated protanopia and deuteranopia,
  in both themes, and ≥ 20.9 apart under normal vision.
- **From the reserved colours,** every owner hue is ≥ 12 apart under normal vision.

Rules:

- **Order is fixed.** Stacked bars, timelines and legends list owners in the order above. A filter
  that removes an owner never repaints the others.
- **Hue never identifies alone.** Across all pairs, as happens in a graph where any two nodes can
  touch, no five hues can stay apart for every colour-vision deficiency. The method caps a palette
  at three for that form, and Khipu has five owners. So in graphs every owner mark carries its mono
  letter (**S L M R G**) or a text label, and every visualisation has a legend and an equivalent
  table.
- **Light needs labels.** Signals, listening and reasoning measure 2.44–2.90:1 against the light
  background, under the 3:1 wanted for marks. The method allows this only when marks carry visible
  labels or a table, which the previous rule already requires. In dark all five clear 3:1.
- **Text next to a mark stays in text tokens,** never in the owner hue.

## 4. Type

One sans and one mono, both bundled with the build as WOFF2 (Latin and Latin Extended), declared
with `@font-face` and `font-display: swap` in `web/src/fonts/fonts.css`, with their licences (SIL
Open Font License 1.1) beside them. They are never fetched from another origin. There is no serif.

- Sans: **Bricolage Grotesque Variable**, then `-apple-system, BlinkMacSystemFont, Inter, "Segoe UI",
  sans-serif`.
- Mono: **Geist Mono Variable**, then `ui-monospace, "SF Mono", SFMono-Regular, Menlo, monospace`.
- Page and section titles take `--title`.

| Role | Face | Size / line | Weight, tracking |
| --- | --- | --- | --- |
| Page title | sans | clamp(26 px, 2.4vw, 34 px) / 1.15 | 650, −0.02em |
| Section title | sans | 19 px / 1.3 | 650, −0.02em |
| Heading inside a section | sans | 14 px / 1.35 | 620 |
| Body | sans | 15 px / 1.55 | 400 |
| Table rows, lists | sans | 13.5 px / 1.45 | 400 |
| Secondary copy, `small` | sans | 12.5 px / 1.45 | 400, `--muted` |
| Metadata: ids, digests, times, counts, contract ids | mono | 11.5 px / 1.4 | 400, `--faint` or `--muted` |
| Micro-label (group labels, table headers, kickers) | mono | 10.5 px / 1.3 | 600, 0.08em, uppercase, `--faint` |

The rules:

- **The two voices.** Mono is the metadata voice and sans the content voice; a digest or an id is
  never set in sans.
- **Numbers** in tables and meters use `font-variant-numeric: tabular-nums`.
- **Minimum size.** Nothing is smaller than 10.5 px, and no browser-default typography is accepted
  for buttons, fields, tabs or table cells.
- **The wordmark** reads **Khipu**, sans, 19 px / 650, in `--title`, with **Centaur Listening
  System** under it in the micro-label voice; at 860 px and below the top bar shows **Khipu** alone.
  The document title and About's first line read **Khipu - Centaur Listening System** (§10).

## 5. The control grammar

Each family is defined once. Element rules in the base layer are wrapped in `:where()`, so that
they never outrank a component's own class. Khipu's global `button` rule once gave the Station's
switches a 42 px minimum height.

- **Buttons.** Heights are 34 px on desktop and 44 px at touch widths or with a coarse pointer.
  Padding is 0 14 px, radius 7 px, sans 13.5 px / 560. State is fill and focus, never a drawn
  border.
  - *Primary:* `--primary` fill with `--primary-ink` text. One per view at most: Run, Save, Start.
  - *Secondary:* `--well` fill with `--ink` text; hover `--sel`.
  - *Quiet:* transparent with `--muted` text; hover `--well` with `--ink`.
  - *Danger:* quiet with `--bad` text; hover a `--bad` wash at 10 %. A destructive action asks for
    confirmation in a dialog that names what will be lost.
  - *Disabled:* 45 % opacity, `cursor: not-allowed`. When the reason is not obvious, a disabled
    control has a one-line reason beside it (the run bar's rule).
- **Icon buttons.** 30 px square (44 px at touch), quiet, with an `aria-label` and a `title`.
- **Fields.** A text input, select or textarea has a `--ctl` fill, a 1 px `--edge` boundary, radius
  7 px and 34 px height (textareas grow). Focus adds the focus ring; it does not change the
  boundary colour. The label sits above in 12.5 px `--muted`. A field's own qualification is a
  `small` line under it, shown only when it applies.
- **Segmented control.** An inset `--well` track with a 1 px `--edge` boundary, 3 px padding and a
  `--sel` thumb, with 7 px radii. Use it for two to five mutually exclusive choices (run target,
  Station mode, History view). It is a radio group in markup.
- **Tabs.** Uppercase micro-labels with a 2 px `--ink` underline when current. Use them for a page's
  own views when there are more than five (Eval's groups).
- **Switch.** 36 × 20 px, a `--edge` track and `--muted` thumb when off, a `--accent` track and
  `--bg` thumb when on, with `role="switch"` and `aria-checked`. Never a checkbox styled as
  something else.
- **Checkbox and radio.** Native, 16 px, `accent-color: var(--accent)`.
- **Status label.** Mono 10.5 px uppercase on a `--well` pill, radius full. The words always state
  the state, so colour is never the only signal:
  - ok, complete: `--ink`;
  - caution: `--warn` text;
  - failure: `--bad` text;
  - absent, unknown or withheld: `--faint` text and an outlined pill (1 px `--soft`).
- **Table.** A mono micro-label header row with a one-sided `--line` under it. Rows are 13.5 px
  with a `--line` bottom hairline, hover `--well` and selected `--sel`. Numbers are right-aligned
  with tabular figures. Optional zebra rows use `--well` at 58 %. Long ids break anywhere; a table
  wider than its column scrolls inside its own container, never the page.
- **Disclosure.**
  - "About …" is a quiet summary with a caret, and closes a section.
  - "Inspect …" holds raw JSON in a mono `--well` block with its own scroll.
  - Neither holds a primary action.
- **Dialog.** A `--bg` surface, radius 12 px, the overlay shadow and a 30 % ink backdrop (56 % in
  dark). It traps focus and closes with Esc, an explicit close button, or a click outside; its own
  padding is not a close target. Dialogs are for lineage, confirmations and Inspect; a selection's
  detail goes to the inspector.
- **Meter and progress.** A 4 px `--line` track with an `--ink` fill; progress moves at 0.16 s
  linear and meters at 60 ms.
- **Icons.** A local inline-SVG set in `web/src/icons.tsx`, on a 24 px grid with a 1.5 px stroke,
  drawn at 16 px and inheriting `currentColor`. Icons follow the text's state; they never carry
  meaning alone.

Focus is one rule for everything interactive, including `summary`, `[role="switch"]` and
`[tabindex]`: a 2 px `--accent` outline at 2 px offset on `:focus-visible`. Sections that receive
focus programmatically, for skip links and anchors, keep `outline: none` and show nothing.

## 6. Layout and the shell

**Desktop, wider than 1100 px:**

- A left **rail** of 224 px, which a toggle can collapse.
- The **content column,** fluid with a minimum of 640 px; prose inside it is capped at 72ch.
- A right **inspector** of 340 px, present only while something is selected.

Rail and inspector scroll on their own. Hairlines separate them; there is no gutter background.

**The rail:**

- **At the top,** the wordmark.
- **Then six groups,** each under a micro-label:
  - **LISTEN:** Now, Sessions, Line. Khipu opens at Now.
  - **RUN:** Quick Setup, Discovery, Chain, Loop, Swarm, Modulation.
  - **STACK:** Sources, Inscriptions, Listening, LISTENING.md, Acoustics, Memory, Routing,
    Reasoning, Generation, Models.
  - **OBSERVE:** Monitor, Station, Observatory.
  - **RECORDS:** History, Eval, Train.
  - **SYSTEM:** Workspaces, Connections, Settings.
- **Rows** are 30 px, with an icon and a label. At rest a row is `--nav`; on hover it gets a
  `--well` wash and `--ink`. The current row has a `--sel` fill, `--ink` at weight 600,
  `aria-current="page"` and a 2 px `--accent` bar at its left edge.
- **At the foot,** the **workspace chip:** the workspace name, then ingress and the short generation
  in mono. It opens Workspaces.

**The top of the content column** holds:

- the page title;
- a mono subtitle for context;
- at the right, the **playback pill**: "Playback locked" or "Playback · 12:40 left". Its popover
  holds the Enable and End control and the full disclaimer about spectral scope and resampling.
  Nothing sits above the page title.

**The run bar** is anchored to the bottom of the content column on Stack's views. It holds:

- the primary Run;
- the run target as a segmented control;
- the one-line disabled reason;
- a status dot with "stopped · 0 active";
- Pause, Resume and Stop;
- an overflow menu for Snapshots and Agenda.

It is the bar's own live region.

**Between 860 and 1100 px,** the inspector becomes a sheet over the content from the right, with
dialog semantics.

**At 860 px and below:**

- The rail becomes a top bar: wordmark, workspace chip and a menu button that opens the rail as a
  sheet.
- The inspector becomes a bottom sheet capped at 80 % height, and the run bar stays at the bottom.
- Controls are 44 px tall, and nothing scrolls horizontally except a table inside its own container.
- The design plan also listed a bottom navigation. It is dropped here, because on Stack the bottom
  is the run bar's.

**Read-only mode,** without owner controls, shows History alone in the rail, with the existing
read-only landing.

## 7. The views

What each view does is in `docs/design.md`. This is how each is laid out.

- **Now.** One band per question: what is heard (with "Skip this audio" and "Stop session", each
  asking first), what waits next in the line, and how the session stands. With nothing running it
  says so and offers Sessions and the last session (§13.5).
- **Sessions.** The order three ways, as a segmented control: Saved, Form, In words (the sentence
  goes to the local planner, and what it assumed and could not place is shown). The order's
  summary, its expected listenings and disk, and "Put in line", the one primary action. Then the
  recent sessions.
- **Line.** What is heard, everything waiting with "Next" and "Remove" (which asks), what returns
  afterwards, what waits in other workspaces, and what settled. States are words.
- **Connections.** The phone (Khipu Remote), Agents (the switches of agent access), the Relay
  (address, the standing switch, what is handed by itself, each hand-off's state) and Station
  sharing.
- **Stack.** Each of the fifteen sections is its own view inside one mounted workspace. The URL is
  `/stack/<section>`, old `#anchors` redirect, and hidden sections stay mounted and suspend their
  refreshes. A section opens with its controls and ends with its "About …". Settings shared with
  Quick Setup keep their "Shared" status label. **Sources** (formerly Signals) has three views as a
  segmented control: Radio and Inputs open the source console at their kind, which still offers
  every kind; Pools holds the pools and the pool `remote`.
- **Monitor.** Open bands for Transport, Unresolved work, Runs, Stages, Swarms, Modulation, Model
  activity and the Log. Runs is a table; a selected run's stages and receipts open in the
  inspector. A partial snapshot is a **caution** band (`--warn` rule at its left, `--well` ground)
  that names the withheld sections. It is never the failure colour.
- **Station.** The header holds the Live, Replay and Packages segmented control and the follow-live
  control, with the cursor slider under it at full width. The four panels are hairline columns:
  four above 1100 px, two above 860, one below. The log keeps mono; titles and quotations use sans.
  This is a CSS-only restyle, because the MIT core's markup and class names are shared with an embedding that replays exported sessions.
- **Eval.** The ten views keep their `?view=` URLs, grouped as tabs:
  - Evidence: Overview, Activity;
  - Exercises;
  - Work: Runs, Datasets, Studies, Review;
  - Results: Compare;
  - Archive: Data, Manage.

  Receipt metadata, trial detail and dataset items open in the inspector. "Fixture evidence cannot
  rank models" is a persistent quiet label on Compare.
- **History.** Cesta's library pattern: a search field, the Executions, Records and Snapshots
  segmented control, filter selects, then a hairline table. The selected row opens in the inspector
  and lineage in a dialog. The duplicate "Saved execution" select goes.
- **Observatory.** The lenses are a segmented control. Canvas and SVG read tokens and owner hues, so
  both themes work. The "interpretation, not measurement" labels stay visible.
- **Workspaces.** A table. The inspector holds the manifest, adoption receipt and template binding,
  with Open, Switch and Create.
- **Settings.**
  - Appearance: Light, Dark or System.
  - About: the full name first, runtime identity, versions, the `dist` build commit and licences,
    and "Cached, unavailable and approved are distinct states."
  - Agents, the relay and Station sharing are on Connections; Playback stays in its pill.
- **Not found.** The app's own page, also for unknown paths the server now answers with JSON.

## 8. States and copy

The copy rules carry over from `docs/design.md`:

- **Controls first.** A section opens with its controls, not a paragraph.
- **One qualification per control.** It is a `small` line under that control, shown only when it
  applies.
- **Orientation last.** Orientation and the limits of the evidence go in an "About …" block at the
  end.
- **Status is a label,** not a sentence.
- **Raw JSON only behind "Inspect …".**

The states that must look different:

| State | How it looks |
| --- | --- |
| Loading | A `role="status"` line in `--muted`: "Loading listening models…", never a bare spinner |
| Empty | A written sentence saying what is absent and what would fill it |
| Unconfigured | A sentence naming the missing piece and where to set it |
| Unavailable | An `--faint` status label plus a sentence naming the owner |
| Withheld | An outlined `--faint` label, "withheld", and why; the withheld content is never hinted |
| Partial | A caution band naming what is missing |
| Refused | A `--bad` status label and the owner's reason, verbatim |
| Failed | The same, with the failing field's path when there is one |
| Stopped or paused | A caution status label; never styled like complete |
| Cached and approved | Distinct labels; cached is never presented as live |

## 9. Motion

- `color` and `background` change at 0.12 s ease. Sheets and dialogs enter in 0.16 s.
- Progress moves at 0.16 s linear and meters at 60 ms. The audio playhead moves functionally.
- `prefers-reduced-motion` removes every non-essential transition. The Observatory's animation
  stops, and keeps its "interpretation of reported activity" label.

## 10. Accessibility, print and naming

- **Structure.** A skip link, and landmarks for the rail, main content, inspector and run bar.
  `aria-current` marks the current page. Live regions announce status changes.
- **Keyboard.** Everything works from the keyboard, including the Modulation sequencer and the
  Station transport.
- **Zoom.** At 200 % the page does not scroll horizontally.
- **Contrast.** Every text token passes §12 on every surface it sits on.
- **Print.** One print stylesheet: the light tokens, no rail, inspector or run bar, and links printed
  with their target.
- **Naming.** The wordmark, the document title and About read **Khipu - Centaur Listening System**.
  The repository, the package, the command, Khipu Remote and every contract id keep their names.
  `scripts/check_khipu_naming.py` counts the full name as a current product identity, apart from
  the two names retired in September.

## 11. How it is built

The implementation follows from the rules above.

- **Cascade layers,** in order: `@layer reset, tokens, base, components, views, station;`. Token
  custom properties are generated from §2's JSON block into the `tokens` layer. `base` holds
  element rules inside `:where()`. The Station's stylesheet is its own layer, scoped under
  `.station` and reading the same tokens.
- **The theme** is `data-theme` on `<html>` (`light` or `dark`; absent means System). It is stored
  in `localStorage["khipu.theme"]`, applied by an inline script in `web/index.html` before first
  paint, and mirrored in `color-scheme` and `<meta name="theme-color">`.
- **The old tokens** were aliases while the views moved over, and are gone:

  | Old | New |
  | --- | --- |
  | `--paper` | `--bg` |
  | `--field` | `--ctl` |
  | `--panel` | `--bg` |
  | `--line-soft` | `--line` |
  | `--accent-ink` | `--accent` |
  | `--accent-soft` | `--sel` |
  | `--accent-wash` | `--well` |
  | `--alert` | `--bad` |
  | `--alert-wash` | `color-mix(in srgb, var(--bad) 8%, var(--bg))` |

  `--control-h` becomes 34 px, and `--serif` goes.
- **One definition per selector.** `npm run check:css` fails when a selector is defined twice in
  the same layer. The redesign started from 51 duplicates.
- **No hard-coded colour** in TS, TSX or CSS outside the tokens layer. The baseline is 119 hex
  colours in CSS, 47 in TS and 119 inline styles.
- **The Station core** (`web/src/station/`) keeps its markup and class names. Any change to it is
  recorded in its `ORIGIN.md`.

## 12. Measured

Measured by `node scripts/design_tokens.mjs` on 1 December 2026, with §2's block of that day:

- **Text contrast** is the WCAG ratio.
- **Owner distances** are OKLab ΔE×100, under normal vision and under simulated protanopia and
  deuteranopia (Machado, Oliveira and Fernandes 2009, severity 1.0). The script's figures match the
  data-visualisation method's own validator on the pairs compared.

| Gate | Need | Light: worst pair | Light | Dark: worst pair | Dark |
| --- | --- | --- | --- | --- | --- |
| text | 4.5 | primary-ink on primary | 4.69 | nav on sel | 5.74 |
| boundary | 3 | edge on bg | 3.83 | edge on ctl | 3.64 |
| owner normal | 15 | listening · memory | 24.04 | listening · memory | 20.94 |
| owner protan | 8 | signals · listening | 12.59 | signals · listening | 12.63 |
| owner deutan | 8 | signals · listening | 9.23 | signals · listening | 9.45 |
| owner vs reserved | 12 | memory · primary | 13.35 | signals · bad | 14.32 |
| owner mark contrast | 3 (else labels) | reasoning on bg | 2.44 | generation on bg | 4.1 |

The owner hues did not change with the revision: chosen to stay apart from a blue action, they
still pass against the violet action and the lilac accent, which joined the reserved colours.

The full table, every pair: `node scripts/design_tokens.mjs`.

These figures describe colours, not an accessibility certification. Screenshots and fixtures prove
presentation only; they are not evidence of neural inference, of human hearing, of measured sound
quality or of physical interface operation.

## 13. Revision: Khipu - Centaur Listening System

**Status: proposed 30 November 2026; built 1 December 2026.** §1, §2, §4, §6, §7, §10 and §12 now
carry it. This section keeps what was proposed, with its reasons and its drawings of Now and the
phone's Session tab. What the new pages do is in [`docs/listening-system.md`](docs/listening-system.md).

### 13.1 Name

- The wordmark reads **Khipu**, with **Centaur Listening System** under it in the micro-label
  voice. At 860 px and below the top bar shows **Khipu** alone.
- The document title is **Khipu - Centaur Listening System**, and so is About's first line.
- The repository, the package, the command, the phone page's name (Khipu Remote) and every
  contract id keep their names.

### 13.2 Voice and colour

Khipu joins listening.md's family, which the reader of Khipu's sessions shares: a lilac paper,
plum titles, rose navigation and a violet action in light; black with white ink, plum and rose
lifted, and a lilac accent in dark. The earlier blue leaves Khipu. The family rules of §1
stay: one surface, one-sided hairlines, one action hue, no success hue, mono metadata.

Two roles are added: **`title`** (page and section titles) and **`nav`** (rail rows at rest, the
phone page's tabs at rest). Both are text tokens and pass the text gate on every surface.

| Role | Key in the block | Light | Dark |
| --- | --- | --- | --- |
| The one surface | `bg` | `#f5f2ff` | `#050606` |
| Controls | `ctl` | `#fdfcff` | `#111213` |
| Wells, hover wash | `well` | `#ece7fb` | `#161718` |
| Selected, current | `sel` | `#e4dcfa` | `#22212a` |
| Hairlines | `line` | `#ddd3f5` | `#26262b` |
| Dividers, scrollbar thumb | `soft` | `#a497c4` | `#55545e` |
| Field, switch and track boundary | `edge` | `#81759e` | `#6e6c78` |
| Text | `ink` | `#241b38` | `#ffffff` |
| Secondary text | `muted` | `#564d69` | `#c9c6d3` |
| Micro-labels, metadata | `faint` | `#5f5675` | `#a9a6b4` |
| Titles | `title` | `#754a7d` | `#c49ad7` |
| Navigation at rest | `nav` | `#8c486c` | `#cd86a8` |
| The one action | `primary` | `#7a52ff` | `#ffffff` |
| Text on the action | `primary-ink` | `#ffffff` | `#050606` |
| Links, focus, current marker | `accent` | `#5b34d9` | `#c9a9ff` |
| Caution | `warn` | `#7f5418` | `#e0b26c` |
| Failure | `bad` | `#9a3a30` | `#ee9184` |

Adjusted from the family, because Khipu's gates are stricter than a reading page's:

- **Links are a deeper violet than the action.** The family's violet `#7a52ff` measures 4.25:1 as
  text on the paper; it stays as the primary button's fill (white on it measures 4.69:1) and links,
  focus and the current marker use `#5b34d9` (6.48:1 on the paper).
- **The faint grey is darker.** The reader's `#8f84a8` measures 3.15:1; `--faint` is `#5f5675`.
- **Navigation is a shade deeper** in light (`#8c486c` for the family's `#985076`), so it passes on
  the selected surface too.
- **Fields keep their edge.** The lilac hairline measures 1.29:1, right for a hairline and wrong
  for a field's boundary; `--edge` is `#81759e`.
- **In dark the action inverts to white,** as listening.md's black theme does, and the lilac is
  the accent.

The block that will replace §2's, measured by `node scripts/design_tokens.mjs` on 30 November
2026 with every gate passing:

```json
{
  "themes": {
    "light": {
      "bg": "#f5f2ff", "ctl": "#fdfcff", "well": "#ece7fb", "sel": "#e4dcfa",
      "line": "#ddd3f5", "soft": "#a497c4", "edge": "#81759e",
      "ink": "#241b38", "muted": "#564d69", "faint": "#5f5675",
      "title": "#754a7d", "nav": "#8c486c",
      "primary": "#7a52ff", "primary-ink": "#ffffff", "accent": "#5b34d9",
      "warn": "#7f5418", "bad": "#9a3a30"
    },
    "dark": {
      "bg": "#050606", "ctl": "#111213", "well": "#161718", "sel": "#22212a",
      "line": "#26262b", "soft": "#55545e", "edge": "#6e6c78",
      "ink": "#ffffff", "muted": "#c9c6d3", "faint": "#a9a6b4",
      "title": "#c49ad7", "nav": "#cd86a8",
      "primary": "#ffffff", "primary-ink": "#050606", "accent": "#c9a9ff",
      "warn": "#e0b26c", "bad": "#ee9184"
    }
  },
  "owners": "unchanged from §2",
  "gates": {
    "text": ["ink", "muted", "faint", "title", "nav", "accent", "warn", "bad"],
    "surfaces": ["bg", "ctl", "well", "sel"],
    "reserved": ["warn", "bad", "accent", "primary"]
  }
}
```

| Gate | Need | Light: worst pair | Light | Dark: worst pair | Dark |
| --- | --- | --- | --- | --- | --- |
| text | 4.5 | primary-ink on primary | 4.69 | nav on sel | 5.74 |
| boundary | 3 | edge on bg | 3.83 | edge on ctl | 3.64 |
| owner normal | 15 | listening · memory | 24.04 | listening · memory | 20.94 |
| owner protan | 8 | signals · listening | 12.59 | signals · listening | 12.63 |
| owner deutan | 8 | signals · listening | 9.23 | signals · listening | 9.45 |
| owner vs reserved | 12 | memory · primary | 13.35 | signals · bad | 14.32 |
| owner mark contrast | 3 (else labels) | reasoning on bg | 2.44 | generation on bg | 4.1 |

The owner hues do not change. They were chosen to stay apart from a blue action; measured
against the violet action and the new accent, which join the reserved colours, they still pass.
Light still needs labels on owner marks, as §3 already requires.

### 13.3 Type

- **Sans:** Bricolage Grotesque Variable, then the system stack of §4. **Mono:** Geist Mono
  Variable, then the system stack.
- Both are bundled with the build as WOFF2, with their licences (SIL Open Font License) beside
  them, declared with `@font-face` and `font-display: swap`. They are never fetched from another
  origin.
- Sizes, weights and the two voices of §4 stay. Page and section titles take `--title`.

### 13.4 The rail

```
 Khipu
 CENTAUR LISTENING SYSTEM

 LISTEN      Now · Sessions · Line
 RUN         Quick Setup · Discovery · Chain · Loop · Swarm · Modulation
 STACK       Sources · Listening · LISTENING.md · Acoustics · Memory · Routing
             Reasoning · Generation · Models
 OBSERVE     Monitor · Station · Observatory
 RECORDS     History · Eval · Train
 SYSTEM      Workspaces · Connections · Settings

 [ home · tailnet · 1a2b3c4d ]          ← the workspace chip
```

- **Listen** is the first group, and **Now** is where Khipu opens.
- **Sources** replaces Signals and has three views as a segmented control: **Radio**, **Pools**,
  **Inputs**. The arrivals' block at the end of Signals becomes the pool `remote` in Pools.
- **Line** is the queue's own page; Monitor keeps a link to it in place of its queue block.
- **Connections** holds the phone (its address and the devices that used it), Agents (the
  switches of agent access), the Relay and Station sharing. Settings keeps Appearance, Playback,
  Keyboard and About.
- Rows at rest are `--nav`; hover and the current row are as §6 says.

### 13.5 Now (desktop)

```
┌─ rail ─┬─ Now ─────────────────────────────────────────────────────┬─ inspector ─┐
│        │ Now                                    Playback · 12:40 ▾ │             │
│ LISTEN │ home · ses_7f3a · open · recursion on (this session)      │ (a selected │
│ ▌Now   │──────────────────────────────────────────────────────────│  move or    │
│  Sess. │ LISTENING                                                 │  record)    │
│  Line  │ rain-roof.wav · pool field · window 4 of 11 · 0:42 / 1:00 │             │
│        │ ▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▭▭▭▭▭▭▭▭▭▭▭▭           │             │
│ RUN    │ [ Skip this audio ]  [ Stop session ]                      │             │
│ …      │──────────────────────────────────────────────────────────│             │
│        │ NEXT IN THE LINE                                           │             │
│        │ 1  Nueva grabación 12.m4a · from pocket · waits for 0:18   │             │
│        │ 2  Three hours of the field folder · session · waiting     │             │
│        │    agenda 22:00 · Night radio                              │             │
│        │──────────────────────────────────────────────────────────│             │
│        │ THE SESSION                                                │             │
│        │ Sources   radio 3 · pool field (2 folders) · inputs off    │             │
│        │ Heard     37 sounds · 212 windows · 1:30:12 of open        │             │
│        │ Decider   akouo · declined 3 · repeated 5                  │             │
│        │ Last move near_file → rain-roof.wav  "the hiss returns…"   │             │
│        │──────────────────────────────────────────────────────────│             │
│        │ About Now ▸                                                │             │
└────────┴──────────────────────────────────────────────────────────┴─────────────┘
```

- One band per question: what is heard, what waits, how the session stands. Controls first, as
  §8 asks.
- "Skip this audio" is a quiet button with a confirmation; "Stop session" stops at the next
  boundary and says so.
- The line's items show their state as a status label, never by colour alone.
- With nothing running, the top band says so and offers the form (Sessions) and the last session.

### 13.6 The phone page: Session

Khipu Remote's tabs become **Now · Send · Line · Session · Runs**. At 390 px:

```
┌──────────────────────────────┐
│ Khipu            home ▾  ●   │
│──────────────────────────────│
│ SESSION                      │
│ [ Saved ][ Form ][ In words ]│
│                              │
│ ┌ escucha 10 audios de la  ┐ │
│ │ pool field y elige tú    │ │
│ └──────────────────────────┘ │
│ [ Read it as an order ]      │
│                              │
│ THE ORDER                    │
│ Sources   pool field         │
│ Sounds    10, chosen by the  │
│           decider            │
│ Each      heard whole        │
│ Recursion on · this session  │
│ Assumed   ends after the     │
│           tenth file         │
│ Not placed  none             │
│ Expect    ~41 / hour · 1.9GB │
│                              │
│ [ Edit ]   [ Put in line ]   │
│──────────────────────────────│
│ Now  Send  Line  Session Runs│
└──────────────────────────────┘
```

- **Saved** lists saved orders; **Form** is the same form as the desk's, one field per row;
  **In words** sends the sentence to the local planner and shows the order it became, what it
  assumed and what it could not place. Nothing starts until "Put in line", the page's one
  primary action.
- The open workspace is always in the header. An order for another workspace says it will wait.
- **Now** gains the open workspace, the sources enabled and "Skip this audio". **Line** holds the
  whole line with "Next" and "Remove".
- Controls are 44 px; nothing scrolls sideways.

### 13.7 The Station page

The Station page reads the same tokens and typefaces, so it follows both themes with no change
to the Station core's markup or class names.
