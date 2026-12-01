# Research context

Khipu forwards public Sonic Field discovery to the connected Oída owner. It does
not host a second research engine, read a wiki corpus, choose an audio subject,
adopt LISTENING.md or execute catalog tools. Its existing workspace binding,
private owner access, pause/stop and stale-generation checks still apply.

`GET /api/owner/sonicfield/status` reads the owner’s last-request status without
probing upstream. `POST /api/owner/sonicfield/{action}` accepts `search`, `record`,
`page` or `relations`; each is admitted as bounded work. JSON requests are limited
to 64 KiB. Oída validates exact public identities/URLs, queries, filters and
response contracts. Unsupported owner versions return unavailable routes rather
than a local-index or general-web fallback. The detailed reference/coverage
response is retained intact, with a 2 MiB host response cap and 30-second timeout.

Oída supplies `oida/research-reference/v1` and `oida/research-context/v1`. A
content-addressed reference carries exact selected text, canonical/source URLs,
source field, language and rights state, source revision/retrieval evidence and
unknown or declared ancestry. Its selected snapshot remains in the existing
reasoning turn; a bounded model packet cites `context:sfref:<sha256>`. A model
excerpt has its own digest if path/URI filtering changes the selected text.
An explicit context exposure identifies the retained subject and reference IDs.
Selection and prepared input remain separate: committed turns identify which
references fit the bounded prompt and which were withheld. Only a nonempty
prepared reference input is labelled informed context; this establishes no
causal influence, independent corroboration or new acoustic pass.

These wrappers are optional application contracts. Existing AKOÚŌ claim roles,
Earworm’s default 1.6 constructor and optional 1.7–1.9 records, historical events,
and Akousmata’s canonical research/proposal/review service are unchanged. Free
public references are not silently promoted to canonical acoustic records or
new A11 source identities. Canonical promotion requires the existing owner’s
selection/admission workflow. Do not paste these wrappers into a historical
record’s required fields or call them a new MASA wire revision.

Oída’s public API and MCP primitives are also usable independently. Khipu's
source/initial/return inspectors consume these same owner objects. Selected
local passage primitives are described below. Public availability is not a
license.

The optional selected local workflow uses `GET /api/owner/research/local/status`
and `/catalog`, `POST /api/owner/research/local/read` and `/ask`, and
`GET /api/owner/research/local/jobs/{identifier}` or `/sessions/{identifier}`.
These routes are available only on this computer. Reads and inquiries are
bounded work under the existing pause/stop and workspace admission; catalog,
status and retained inspection are read operations. Requests are limited to
64 KiB, owner responses to 4 MiB, with a 60-second timeout. Successful responses
use `Cache-Control: no-store`.

Oída alone opens explicitly catalogued source byte ranges, verifies hashes,
resolves current material uses and handles withdrawal. Its optional
`oida/local-passage/v1` snapshot preserves original text/language, edition,
printed/physical/EPUB locators, extraction limits, separately labelled editorial
prose and declared/unknown ancestry. `oida/local-context/v1` records selected,
prepared and withheld private references alongside the existing public exposure.
These private wrappers cannot be inserted into the public Discovery contract.

Every inquiry needs a fresh explicit selection; old private dialogue is never
implicitly replayed. Current uses apply to the original selected text and its
retained response on later reads. A selected-use flag plus current external
disclosure is required for an external/unknown provider. No material grants,
wiki copies, public exports, training uses or model calls arise from the catalog
or a Khipu read. Existing owner material terms remain the authority seam. See
Oída's maintained `docs/local-research-context.md` for the complete contract.
The views use those same references under the private-reader lifecycle.

## Inspecting and preparing a return

Stack → Reasoning → Research context selects a retained account explicitly.
Its record inspector (including History) has a lazy **Research accounts and
sources** disclosure. It reads the current permitted account and newest 25
permitted conversations; absence is limited to that view. Canonical relations
are fetched separately from Akousmata, in bounded cursor pages, after the
current Oída account access check. Khipu creates no relation edges or reviews.

The initial conversation snapshot stays intact when the canonical account
changes. A return can be compared with that snapshot or an earlier return from
the same conversation. Text changes are exact statement matches, earlier-only
and later-only statements. They do not establish semantic agreement, resolved
disputes, improvement or causal influence. Uncertainty and unknown ancestry
remain visible. Citations open the source retained for that particular turn,
with original language and locators, a separate editorial paraphrase and
selected/prepared/withheld context. **Check current source version** performs
a separate explicit read and leaves its result separate from the retained
version. A current private-source denial removes the old visible text too.

Manual inquiry controls support bounded public search, exact-page inspection,
one outgoing Lexicon reference-lead request and individually selected local
passages. Coverage/failure/continuation information stays visible. Leads need
a separate exact-record read. Tool catalog entries remain research leads;
there is no install or execution action. Up to five freshly inspected sources
can accompany a question. Private text is never a public search query.

The optional `comparison` in an inquiry binds the current record digest or an
exact earlier turn and its conversation/digest. Oída validates it before queue
admission and execution. This selects a display baseline; earlier dialogue is
not silently supplied to the provider. A return reasons about the retained
account and does not itself start a fresh acoustic pass. Local structured
inspection is the default. It answers from the retained account only and does
not read selected sources (a measurement found no citation of a selected source and an
unchanged answer), so the composer says so when sources are selected. Actual
model use requires the explicitly selected available provider and the owner's
existing admission. A current external use
plus the selection's explicit external flag is still required for private text.
Submission, cancellation and a status check after an unknown outcome are
explicit. No automatic resubmission is added.

Record/session/source/relations reads and selected source payloads use existing
private readers: a 30-second lease, renewal, and clearing on hidden/inactive
panels or workspace generation changes. Late responses cannot restore cleared
payloads. New drafts clear on hide/workspace change. No local/session storage,
service-worker cache or duplicate long-lived private payload state is added.

The local forwarding routes additionally include `GET /records/{identifier}`,
`GET /relations/{identifier}?cursor=…` and `POST /jobs/{identifier}/cancel` under
`/api/owner/research/local`. Retained reads are read operations; cancellation
uses the existing cancel admission. All remain local-only and no-store.

## Bounded recipes

The composer can select a bounded selected-context return or a return with one
explicit local re-listen. It previews exact question/provider/baseline/source
selection, fixed stages, capabilities, limits and stop conditions before dispatch.
Edits or lease expiry invalidate the preview. Oída binds its digest to the queued
request and rechecks current permissions/source identity. At most three explicit
public Lexicon topics and one outgoing lead page are optional UI discovery steps;
they do not select context or follow continuation automatically. Public discovery
must precede private-passage selection. Existing manual source search supports
the other public families, and the owner API supports explicitly chosen families.

The acoustic recipe requires owner-linked event/hash metadata, an explicit local
model/question and focus interval. It cannot reconstruct audio from a retained
account or accept a caller-supplied path. The clip must already be at most 60
seconds; focus does not crop it. The audio model receives the acoustic question
without theory text. Its independent result plus selected research may inform
the later reasoning return, without replacing the initial account or creating
an influence edge.

Local `GET /recipes` and `POST /recipes/preview` under the existing forwarding
prefix are read operations. Dispatch and cancellation keep the existing routes,
owner admission and pause/stop behavior. Khipu displays started stages, call
reservations, bounds, coverage and stopped/uncertain outcomes from
`oida/research-recipe-execution/v1`. Definitive admission refusals clear the
pending submission; transport/server uncertainty keeps the original request ID.
Status reads and re-opening a view never replay dispatch. Owner restart reconciles
an existing saved turn or marks work interrupted.

See Oída's maintained `docs/research-recipes.md` for exact bounds and storage
scope. To compare returns with and without selected context under declared
conditions, use Eval's [research-context studies](benchmark-system/research-evaluation.md). Its optional MCP wrapper is public-context only; it does not expose local
private passages or acoustic returns to a model host. This feature configures
no Eco/keeper/host connection. Installed cohort, live model/material, human and
scientific qualification remain separate.

Source implementation, built wheels, installed files and the loaded owner are
separate identities. These source additions do not alter the pinned companion
wheels, install a new owner, restart the stack or qualify a model. See
[dependencies](dependencies.md) and [candidate verification](candidate-verification.md).

## Uncertain submissions and review packets

Since 0.8.1, Khipu uses owner-side `/jobs/{id}/abandon` to resolve an uncertain
submission. A missing job receives an Oida abandonment receipt under the same
admission lock as `/ask`, preventing a late arrival from starting that identity.
An existing job remains inspectable and is never replaced or replayed.

Eval review packet v2 reads the exact model-facing evidence retained in the
turn audit. Prepared references with no exact projection are marked as missing
exposure evidence; their retained source text is not substituted. Re-listens
require the explicit sharing flag and the prepared observation. Historical
packets and judgments remain valid against their own sealed bytes and are not
rewritten. Acoustic facts require measured evidence; attributed source reports
remain distinct in the returned account. None of these checks establishes truth
or model quality.
