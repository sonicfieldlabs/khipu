# Khipu operator guide

Start the selected workspace from a local checkout and an operator-selected config:

```sh
uv run --no-sync python scripts/stack.py --config /absolute/path/to/stack.toml start --workspace testing
```

Open the loopback address declared by that configuration.

## Experimenting beside your own Khipu

Your listening, workspaces, presets and settings live in the configuration's `operator_root`,
not in the checkout. To try a branch without opening them, keep a second configuration whose
`operator_root` and `trial_root` are a separate, disposable folder, with its own four ports,
Oída `stub`, GERM `mock` and `tailnet_origins = []`. Both stacks can run at once, each with its
own processes, receipts and workspaces.

- `scripts/stack.py` reads `scripts/stack.toml` when no `--config` is given (git ignores the
  file). Making that the experiments configuration and passing `--config` for your own means a
  command typed without one never opens your data.
- The browser checks in `scripts/` open the base URL given as their first argument, otherwise
  the Khipu port of that same configuration, and refuse when there is neither. They never assume
  a port.
- Oída keeps provider credentials in the account's Keychain under one service name, shared by
  every instance. A provider enabled in the experiments stack uses the same key as yours.
- One checkout runs one branch at a time, and both configurations run whatever it holds.
  Open your own data only from a commit you trust, after a backup. `status` names each
  checkout's branch, commit and uncommitted changes, and what each running service started
  from; these are notices, never a gate.
- Returning to `main`: commit the branch's work, `git switch main`, `uv sync --locked --group
  build`, `npm run build`, then start. A plain `uv sync --locked` removes the build tools.
- Real models in an experiment: change the experiments configuration's profiles, not yours. With
  real models, run one stack at a time for memory.

## Working at the desk

- **Quick Setup** starts with the 32 newest sounds. A saved sound outside that group is
  looked up separately. Use **Show all** to browse the full library. History and Library
  keep long tables scrollable within the page on a narrow screen.
- **Stack and Monitor** share the live transport state. The queue refreshes when its
  revision changes and checks periodically for changes to presets. **Freeze live view**
  holds a private snapshot for at most 30 seconds. It does not pause listening. Use
  **Resume live view** to see current activity and enable transport controls again.
- **Additional evidence** shows task availability, input limits and how many selected
  tasks report peak memory. The highest measured peak belongs to one deployment.
  It cannot predict the combined memory use of a run. Check Monitor for reservations.
  Retrying a generation status check reads the existing job without submitting it again.
- **Enable playback for 15 minutes** opens a temporary session. Starting another native
  preview pauses the previous one. Khipu keeps at most one previous preview ready to
  resume and releases previews when their panels close or playback locks. The Station
  mixer and microphone capture have separate controls.
- Keyboard navigation moves focus into the destination view. Press Escape to dismiss
  a confirmation. Recheck the current item if a pending action clears after a change
  in the queue, a workspace switch or a return from the background.

## Khipu Remote on a phone

`/remote` is a view of this same Khipu for a phone: what runs and at which stage, the queue and
the arrivals, sending a sound file to listen to with an existing preset, and the latest runs with
their account. It is not another server. It opens where the desk opens: on this computer, and
through the tailnet origin when one is configured. Khipu has to be running, and the computer
awake.

- **Shortcut.** Open `/remote` in Safari and add it to the Home Screen: it opens full screen with
  its own icon. Nothing of Khipu is cached on the phone.
- **Sending.** A file is delivered as an arrival (`docs/contracts/arrivals`) with its digest and
  one key per file, so sending again after a cut signal never receives it twice. Listening is
  always an order in the listening queue (`docs/contracts/listening-queue`): it starts at once
  when Khipu is free and waits, without being lost, while the transport is paused or stopped.
  An order waits a day at most. While it waits, its arrival reads "Queued" and cannot be
  dismissed; from another workspace it reads "Queued in" that workspace, and can be ordered
  again where you are. When the order starts, is cancelled or reaches its day, the arrival is
  free again by itself.
- **What to hear.** An order hears the first seconds, a window from a chosen second, or the
  whole sound as a chain of windows. Its seconds are the preset's own unless you set them, as at
  the desk; a program preset keeps each step's window.
- **Before queuing,** the page says how many passes a whole sound takes and what a preset does
  beyond the local envelope, and asks for a second tap in those cases. Stopping a run, the
  transport or an order also asks twice.
- **Runs** gathers the listenings of a program under it: a sound heard whole is one entry, and
  opening it lists its windows. An open run is in the page's address, so the back button leaves
  it. A run says who ordered it, also when an agent did; an arrival says when an agent delivered
  it, and until when its bytes are kept.
- **Recording.** Send records with the phone's microphone, asking for no echo cancellation, no
  noise suppression and no automatic gain, and keeps what the system granted in the arrival's
  sheet, beside what was asked; a run of that arrival shows both, and what the phone did not
  report is said as not reported. WAV (48 kHz, 16-bit, about 5.8 MB a minute in mono) is the
  default and AAC is offered for long takes; a take stops at the 96 MiB an arrival holds. Hiding
  the page or locking the screen ends a take: what was recorded until then is kept. A call or
  Siri takes the microphone without ending the take; the page says so, and the take goes on
  silent until the microphone comes back. A web page on iOS may record differently from Safari
  than from the Home Screen shortcut; if the shortcut does not record, the same address does in
  Safari.
- **Takes kept on the phone.** A take is kept on the phone as it is recorded, every ten seconds,
  so a page that Safari closes mid-take leaves what was recorded until then; opening Send again
  recovers it. A finished take waits, unsent, until you choose it, write its note and send it:
  nothing sends a take you have not sent. One you sent whose answer did not arrive (the signal
  dropped, the phone locked) can retry with the same key when the page opens, returns to the
  foreground or reconnects. Automatic retries run only in the original workspace. If a take
  belongs to another workspace or an older copy has no saved destination, check the destination
  in Send before choosing to send it yourself. A permanent refusal stops retries and Send
  offers to discard the take. The Home Screen shortcut and Safari keep separate lists.
- **Sending a voice memo.** In Voice Memos, share the memo and save it to Files; then choose it
  in Send. A chosen file declares when it was last modified, never a capture time.
- **While something is sent or recorded,** the other screens can be opened: the delivery goes
  on, and the Send tab shows how far it is.
- **Note and place.** A note sent with a sound becomes, after its first listening that makes a
  record, a human account linked to that record; it is never a heard claim. In Queue, "Note" on
  an arrival reads it and lets you write, correct or withdraw it until then, also on a sound an
  agent delivered; a run of the arrival shows it too. A sound heard before its note was written
  is linked when you ask. Once linked it is a record and is not changed from the page. The note
  is yours alone: an agent cannot attach one, and reads yours through Khipu only if you turn on
  Settings → Agents → "A person's notes" (off by default). The Station shares the text of a
  person's account, marked as theirs, under Settings → Station sharing → "A person's notes" (on
  by default); turn it off and the Station says only that the record exists. A place is attached only to a recorded take, only when
  asked for that take, and stays in Khipu: no package, export or page carries it.
- **Steering and reading.** Now pauses or resumes a live program and changes its four attention
  switches; each change is kept among the program's interventions. Agenda and costs are read
  only. A run of an arrival can be heard with the playback session open, and listened to again
  with another preset.
- **The device label** is a name you give the phone. It is attribution, never authentication;
  Khipu keeps it as declared.

## Roles — one control per role, everywhere

Four independent roles; changing one never changes another:

- **Listening** (Stack → Listening): the audio understanding model — MOSS 4B
  Instruct or Thinking, explicitly selectable per pass. Selecting performs no
  load, download or spend.
- **Router** (Stack → Routing): the decision core. `Rules` is the always-
  available deterministic rubric; `Jev · TypeSafe SystemOne` is shown but
  cannot be selected until the current credential passes an explicit synthetic
  protocol check. Saved on this Mac with CAS; stale saves are refused
  with a reload hint.
- **Reasoning** (Stack → Reasoning): the language reasoner (or `No LLM · local
  inspection`). On/off is a run-level toggle in Quick Setup; off means no
  reasoning or web requests anywhere.
- **Sounding** (Stack → Generation): the generator — Stable Audio trio or the
  six CPU synthesis engines. Duration is validated against the generator's
  own admitted range at run admission.

Every role row carries a *Shared* chip: the same change from Models, Quick
Setup or the Stack section is one change. Per-agent overrides stay explicit —
a Swarm agent's step is its own snapshot; Models → Per-agent overrides shows
which agents differ.

## Jev (TypeSafe) configuration

1. Routing → **TypeSafe credential** → paste the API key → *Save credential*.
   The key goes into this Mac's keychain via Oída's loopback-only store; the
   browser does not persist it after submission. Status shows configured/not configured.
2. Routing → **Check Jev protocol**. This sends three small synthetic text
   cases to the external API; it sends no Auditum or private audio. Provider
   charges may apply. A passed receipt is tied to the pinned model and current
   credential. Changing/removing the credential invalidates selection.
3. Routing → Router: select **Jev · TypeSafe SystemOne** → *Save routing
   settings*. A protocol pass is not an audio-domain accuracy qualification.
4. Flip **Permit listening text to reach an external router** — audio
   permission alone is not text permission. Without it, an external router
   refuses with a clear reason and nothing leaves the machine.
5. Pin the model (currently `jev-1.13.0`); receipts record the versioned model
   that actually answered, its usage tokens and distribution.
6. **Use decision routing in new runs** carries a snapshot of these settings
   into each new run; an active run keeps its own snapshot.

Fallback: `stop` (default) or a named provider (e.g. Rules). Every fallback
is journaled (`fallback: {from, to}`) — never a silent swap.

## Local fallback

With no Jev credential, or when the router fails, select **Rules** (the
deterministic rubric: generate → relisten → continue → stop, probabilities
recorded as absent) or a configured local text provider (visible with its own
availability; a language-model decision provider must be an enabled reasoning
provider).

## Specialist profiles

Stack → Listening → Additional evidence: tick the lanes (events, rhythm,
transcription, speech quality). When a lane has several admitted deployments a
per-task deployment select appears; task-only requests keep the owner's
configured default. DNSMOS is registered and fail-closed — it enables only
after a hash-pinned checkpoint with license review, validation receipt and
measured memory lands (never on selection).

## Reasoning off / on

Quick Setup → Reasoning toggle. Off: listening → decisions (rules) → sound →
review — this configuration requests **zero** reasoning or web calls. On:
the reasoner reads the attributed evidence packet with citations and
uncertainty; web search stays opt-in per context flag and terms/URLs are
recorded in the decision receipt.

## Generated-source feedback

Runs (or Loop/Chain/Swarm with generation permitted) can review a generated
response: the review's Auditum is confirmed *before* the generated descendant
becomes the current source; the original source stays recorded for switch
back; the loop position and the parent link are on the review move. A
generated descendant is never independent corroboration of its ancestor —
that is asserted in every related receipt.

## Inspecting a run

- Quick Setup → Run results (summary, reasoning answer with its provider,
  generated sounds with lineage), *Run configuration & receipts* for the full
  receipt dump, and History ↗ for the reasoning path.
- History's reasoning path shows, per decision: provider/model, basis,
  evidence bundle (ref · items · sha256), fallbacks and distributions.
- Memory → Auditum stack: attributed interpretation layers, contradictions,
  absences, quantitative module outputs and lineage — read-only, never
  rewritten.

## Unavailable options

Every unavailable row keeps its owner's own reason (8B pair needs a
Linux/CUDA SGLang host; specialists and CLAP are "Not provisioned and
validated" when not provisioned; research instruments may be unavailable; cloud providers
disabled or budget-gated). An unavailable selection is never silently
substituted and never becomes a positive finding.

## Persistent routing and cancellation

Stack → Routing now shows the owner queue, wait/execution times and cancellation
status. Each workspace admits at most 32 pending decisions, at most 8 per agent,
with one active router call and fair turns between agents. Requests are
idempotent by ID and payload. Restart resumes only fresh, never-started jobs
bound to the same workspace generation. Started jobs become interrupted and
are never automatically replayed: their provider may already have billed them.

Stopping a circuit requests cancellation of its active routing, reasoning,
listening and generation work. Cancellation is cooperative; it discards late
results and prevents subsequent steps, but cannot undo a committed owner action
or guarantee that an already-dispatched remote call stops billing.

## Routing budgets and receipts

Routing settings expose deadline and optional routing-dollar limits. Agents in
one Swarm share a budget scope; omitting a limit later cannot reset its existing
ceiling. Routing activity also exposes a workspace-wide ceiling, saved with a
revision check. These dollar limits cover **router attempts and fallbacks**, not
listening, reasoning, generation or protocol-check charges. Circuit operation
and elapsed-time limits remain separate.

A capped neural call needs an unexpired, operator-verified provider-enforced
per-request cost bound. No default prices are invented. Configure price bases
through `POST /api/owner/routing/costs/config`, preserving current `prices` and
sending `expected_revision` from `GET /api/owner/routing/costs`. Each price has
`provider_id`, `model_id`, `max_request_usd`, optional
`usd_per_million_tokens`, documentary `basis`, `revision`, timezone-aware
`expires_at`, and `provider_enforced_bound: true`. A guessed average is not a
hard bound. Rules require no price basis.

Unknown provider outcomes retain their reservation. Unpriced attempts block
later capped work until resolved. After the job terminates, submit an actual
billing receipt with `billed_usd` and `receipt_reference` to
`POST /api/owner/routing/costs/{attempt-id}/reconcile`. Reconciliation is audited;
usage tokens alone do not release a hold. A reported cost above its declared
bound invalidates that price revision for subsequent capped dispatches.

## Canonical memory and inquiry provenance

Memory's stack inspector uses Earworm's canonical view with current permission,
forgetting and missing-reference states. Routing can offer reasoning over an
anchor alone or explicitly selected readable relations. An inquiry includes
record and permission-view hashes, selected terms and a bounded web query;
web access still needs its own permission. Changed or newly withheld records
invalidate selection before dispatch and commit, including retrieved memories.

Generated prompts can use the selected memories and completed inquiry. Receipts
retain inquiry/answer hashes, record references and the actual bounded prompt
hash. These are interpretation provenance, not independent corroboration.
