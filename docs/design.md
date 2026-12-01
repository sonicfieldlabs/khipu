# Khipu interface specification

This file describes the views. `DESIGN.md` at the repository root defines their shared tokens, controls, states and layout rules. The interface uses light, dark and system themes, grouped navigation and a responsive shell. Manual accessibility and browser qualification remain separate from structural checks.

The shell groups navigation into Listen, Run, Stack, Observe, Records and System. Listen
holds Now (where Khipu opens: what is heard, what waits next, how the session stands),
Sessions (a session ordered from a saved order, the form or a sentence the local planner
reads, previewed and put in the line) and Line (everything waiting, with Next and Remove).
System holds Workspaces, Connections (the phone, agents' switches, the relay and Station
sharing) and Settings (Appearance and About). Run
contains Quick Setup, Discovery, Chain, Loop, Swarm and Modulation; Swarm opens
Quick Setup with its run target selected. Stack includes Sources (Radio, Pools and Inputs), Listening,
LISTENING.md, Acoustics, Memory, Routing, Reasoning, Generation and Models. These
are route-selected views of one mounted workspace. The shell carries the Run
button, a segmented run target and a
one-line reason whenever Run is disabled. The compact source knob sits in a toolbar
with its label to the right. Quick Setup and dedicated sections control the same
session settings; such controls carry a small “Shared” chip. Transient feedback appears
in the sidebar State box. Responsive layouts stack controls without changing their
order or requiring horizontal page scrolling.

Copy discipline: every section opens with its controls, not a paragraph. A qualification
that belongs to one control is a `small` line under that control, shown only when the
control applies. Longer orientation and evidence-limit language lives in a collapsed
“About …” help block at the end of the section. Status is a chip, not a sentence.
Raw JSON is always behind an “Inspect …” disclosure. Tokens are defined once (`DESIGN.md` §2);
no rule uses `!important` except `[hidden]`, print, and the Station's reduced-motion rule.

Sources' Library owns the sound jukebox and origin metadata. Generation lists generated
sounds with lineage, without a redundant origin column. Memory is a searchable,
filterable table; records and lineage open in modal dialogs. Modal interior padding
is not a dismissal target; Escape, explicit close and outside clicks provide exits.
Export lives in Listening and retains selections while browsing older record pages.

Reasoning configures situated attention rather than chat. Direction, context and
boundaries are visible settings. Re-listening shares the same saved policy. Chain,
Loop and Swarm controls expose limits and interventions; a stopped or waiting process
must not look successfully complete.

History has Executions, Records and Snapshots views for retained evidence, including
standalone Discovery, attention decisions and generated lineage. Observatory offers
Whole field, Signals & listening, Memory, Attention, Sound and Evidence lenses plus a
process map. Its animation is an interpretation of reported activity; inferred links,
absent data and uncertainty remain identified. Monitor owns transport controls,
unresolved work, runs, stages, Swarm state and recorded reuse, modulation, the
operational log, model activity, explicit service probes and capture admission.
Navigation preserves Stack's live browser session and hidden pages suspend refreshes.

Eval has Overview, Exercises, Runs, Datasets, Studies, Review, Compare, Activity, Data and Manage views. Review separates
reference curation and evaluation preparation from blind tasks, additive adjudication
and paired comparison tables. Fixture evidence remains explicitly ineligible for model ranking.
Quick Setup and workspace templates use one server-resolved, versioned preset catalogue.
Templates create ordinary project workspaces with a preset hash binding; opening follows
the existing restart lifecycle. Runs applies that binding before explicit preview/freeze/start.
Compare exposes frozen cohort configurations, score and process bars, item coverage,
exclusions and evidence drill-down. Display filters never recompute the frozen estimate.
Data separates historical AuditumSWE import from Khipu portable packages. Package export
and import require explicit previews and saves; archived scores are recomputed on open
and source-verified downloads remain private. Imported campaigns never enter the runnable
campaign list. Read-only deployment inspection reports availability and unresolved gates.
An opened package offers an explicit local release readiness check. It separates
verified reproduction from pending real-pilot evidence and disabled publication,
with expandable evidence/next steps and a revalidated private report download.
Reports clear with the existing disclosure and workspace lifecycle.
Compact URL-backed filters select
receipt source, process, status, model activity and ID text. Activity bars retain their
evidence unit and have an equivalent table; reported model time and owner wall time
use separate columns. Source coverage, unknown metrics and unscored evidence remain
visible. Receipt metadata opens on demand, with full evidence and playback through
History and Station. Index rebuilding and reviewed historical imports are explicit local actions.
Exercises exposes frozen prompts and synthetic corpus membership. References open separately
for evaluators. Runs separates preview, freeze and explicit start; conformance work has
pause/stop/reconcile controls and sealed trial detail. Live model execution and quality
ranking remain qualification gates.

Modulation is the final Run-group section in Stack, and borrows the
modular-synthesis vocabulary: sources, routes, destinations, gates, envelopes. The
sources rack holds up to eight compact cards — type label, a live value chip, a
240 × 48 SVG scope and two columns of type-specific controls — with an "Add source"
menu offering LFO, Random, Sequencer, Envelope, Cosmic signal and Function. The sequencer
editor is the same SVG editor for the drawn sequence and the drawn envelope: click or
drag to set bar heights, with ← → to move, ↑ ↓ to change (Shift for fine steps), 0–9
to set tenths, and each focused step announced through `aria-live`. The routing table
orders Source, Destination (grouped), Mapping, Options and a live Resolved column;
order matters because routes combine in declared order. A "Modulation" destination
group lists the plan's own sources' drivable parameters, depth one. The section closes
with a one-line next-step preview strip and one "About modulation" help block. Cosmic
values are labelled observations, not sound. The section header carries an "Applies
to" chip — Loop, or a Swarm agent bound from that agent's card. The function agent's
expression editor validates against the whitelisted language and offers the three
presets; Observatory renders each recorded receipt as a modulation node attached to
the run it resolved.

Screenshots and synthetic fixtures prove presentation and interaction only. They are
not evidence of neural inference, human hearing, measured sound quality or physical
interface operation.

## Acoustics section

Use a single three-way mode selector: Human reference, Beyond, Centaur. Below it show requested disjoint bands and four separately labelled limits: capture, sampled representation, analysis, model input. Distinguish supported, unsupported and undetermined in text as well as color. Unavailable Beyond support explains its missing evidence without changing mode.

Keep analysis window, display range and projection controls separate from mode. Each
native view shows route, source interval, units and losses; human projections identify
their native parent. Empty, unvalidated and ephemeral states are explicit and an
omitted object has no download. Keyboard operation and reduced-motion behavior follow
existing controls. Evidence inspection remains on demand from a selected retained
record; an unknown apparatus is never drawn as measured support.
