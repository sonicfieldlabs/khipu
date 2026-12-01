# Khipu's MCP server for agents

`khipu-mcp` (or `python -m khipu.agent_mcp`) is an MCP server on stdio. An agent host starts it for an agent and passes the agent's label and profile; any MCP client can use it the same way. It speaks with the trusted local host's owner context, like [the local agent adapter](local-agent-adapter.md), so its tool list is its boundary: every tool is bound to existing routes (`ROUTES` in the module), there is no generic call, and the owner operations are absent. The host decides which agent reads and which agent listens. [A default listening agent](listening-agent/README.md) shows one way to set an agent up with it.

## Running it

```bash
khipu-mcp --profile read --agent <label>
khipu-mcp --profile listen --agent <label> --workspace <workspace id>
```

- `--agent` is an attribution label of lowercase letters, digits and hyphens. It names who asked, in request ids and answers. It authenticates nothing.
- `--origin` (or `KHIPU_ORIGIN`) is Khipu's numeric loopback origin. DNS names, redirects, proxies and paths are refused.
- `--workspace` (or `KHIPU_WORKSPACE`) is required for `listen`. On every call the server reads `/runtime.json`, refuses another workspace and sends the generation it finds. Without it, `read` follows the workspace Khipu runs. Khipu runs one workspace at a time, so an agent with its own workspace listens only while Khipu runs that one, and `status` says which runs.
- `--oida-profile` names the Oída profile the owner approved for listening. Without it, any profile with a model fits; `stub`, where no model hears, never does.
- `--max-minutes` (default 60) bounds a program's wall time.
- `--hold-marker` names a file whose presence means the operator has put something on hold. `status` reports whether it exists; the server reads nothing else there.
- `--arrivals-from` (or `KHIPU_MCP_ARRIVALS_FROM`, `listen` only) names the one folder this agent may deliver audio from, such as the folder where its host keeps what the owner sends it. Without it, `send_arrival` refuses.

## Two profiles

**`khipu-read`** only reads:

- `status`: whether Khipu runs, which workspace, the transport, Oída's profile and models, the hold marker.
- `sources` and `source`: registered sources and the station registry (place, terms, what the terms allow, whether Oída can capture it). `source` reads a station's row; it never opens its stream.
- `presets`, `runs` and `run`: the existing presets, recent runs and programs with who started them, and one in detail.
- `record`: the retained account (Auditum) of a listening by its record id, with whether its sound was kept; `view: stack` gives it as attributed layers.
- `executions` and `execution`: the retained executions (runs, chains, loops, swarms, schedules) with a text search, and one of them paged.
- `station`: exactly what the Listening Station would read now (the owner's preview).
- `inscriptions` and `inscription`, `agenda`, `costs`.
- `now`: what Khipu is doing, in a few kilobytes ([`khipu/monitoring-brief/v1`](contracts.md)): states, stages, labels and counts, no listening text.
- `arrivals`: the audio delivered to this Khipu, newest first, or one by `arrival_id`. The listener's note and place are withheld; the answer says only whether each exists, since an agent's words may reach a model provider.
- `queue`: the listening queue and its last settled orders.
- `pools`: the pools of this workspace and their folders, or one pool's files with when each was heard here. The pool `remote` holds what the owner's phone sent.
- `session`: one session in detail, or the sessions this agent started. `session_brief`: what a session did since a mark (moves, failures, records to open, the computer's memory and disk), read at the session's marks rather than every window.
- `report`: the reports on a session: every final one, and this agent's own drafts.

**`khipu-listen`** adds:

- `prepare_listening`: a listening from an existing preset, optionally on an admitted station or an arrival (`arrival_id`), with the window (at most 60 seconds per listening). With `minutes`, a run preset becomes a loop of that listening bounded in time; a program preset takes its minutes and cycles. It calls the plan preview and executes nothing.
- `prepare_relistening`: the same, on the sound a run retained. Only explicit lineage counts: the run's record and the Library clip GERM linked to it.
- `start_listening`: starts exactly what was prepared. With `enqueue: true` it is held in the listening queue instead, exactly as prepared, and starts when Khipu is free.
- `send_arrival`: delivers one audio file, by its name in the `--arrivals-from` folder and nowhere else (a regular file, no links, an audio suffix, up to 96 MiB), as an arrival. The name may hold letters and digits of any script, so a memo keeps the name its owner gave it; it may come with its accents composed or apart. It starts nothing and carries no note: the note of a sound is its listener's own, and Khipu refuses one from an agent. Its key comes from the agent and the bytes, so the same file is one arrival however often it is sent.
- `stop_listening`: stops a run or program this agent started.
- `prepare_session`: a [session order](contracts/listening-sessions/README.md) in (sources among stations, pools and the computer's inputs, which sounds and how each is heard, timing, rotation or recursion, the listening preset); the preview and its digest out. Nothing starts. The owner's [switches](contracts/agent-access/README.md) bound what an agent may order, and a refusal names its switch.
- `start_session`: puts the prepared order in the line with its digest and a request id `agent-<label>_<key>`, once. It is heard in its turn: a running background session gives way at its next boundary.
- `stop_session`: stops a session this agent started, at its next boundary; the record says the agent stopped it.
- `write_report`: writes or revises a report on a session (`khipu/session-report/v1`): free Markdown, records it cites from that session, `draft` or `final`, with the revision it read. Khipu keeps beside it what sounded and through what. A report adds no claim to any record.
- `reconcile`: reads what happened to a start or stop whose outcome was uncertain. `admitted`: a run or a program has that id. `queued`: the order waits in the listening queue under that id, so it is not ordered again. `not_started`: the queue held it and it was refused, cancelled, expired or left for the owner's review; the status says which. `not_admitted`: Khipu has no run, program or order with that id. For a session's request id, `admitted` names the session.

Neither profile can adopt or revoke covenants, touch credentials or providers, change model profiles or download models, change budgets or configuration, make or change presets, publish to the Station or a log, withdraw receipts, act on listening-profile authorities, or resume the transport. When one of those is needed, the agent asks the owner.

## Whose workspace

A server is bound to one workspace when its host starts it, and `status` says which one it is bound to (`bound_workspace`) and which one Khipu runs. A host that keeps a listening agent in two roles runs two servers: one bound to the agent's own workspace, for what it listens to on its own, and one bound to the owner's workspace, where it listens as a guest when the owner asks. In the owner's workspace everything it orders or delivers is still attributed to it (`X-Khipu-Agent`) and stays in that workspace. A request that belongs to the other workspace is not carried out there: the agent says which workspace it needs, and switching Khipu is the owner's.

## A person's account

The note a listener writes on a sound becomes, once linked, a human account in the workspace's memory. By default an agent does not read it through `khipu-mcp`: `arrivals` says only that a note exists, `record` refuses a record whose listenings are all a person's, and no answer carries the id of such an account (a run names it for the owner's pages; the agent's view of the run does not). The owner may allow it in this workspace (Settings → Agents, `PUT /api/owner/agents/access` with `persons_notes`; a request that names an agent is refused). Then `arrivals` gives the note as `persons_note` and `record` gives the account as `{account: "person", words, value}`, both saying they are a person's own words, and the id of the account reaches the agent. The server reads the switch on every call that could carry a person's words and treats a switch it cannot read as off. What an agent has to say of a sound goes in its own listening and its report. This is the boundary of this server; an agent given other tools over the same memory is bounded by those tools, not by this one.

## Attribution of deliveries and orders

`send_arrival` and every start, enqueued or not, send `X-Khipu-Agent: <label>`. Khipu records the arrival as delivered by `agent:<label>`. A run an agent orders, at once or through the queue, starts as `model_proposed_admitted` and keeps `request_origin.agent`. A program has no initiator class of its own: it keeps `request_origin.agent`, and the runs it makes are `schedule_program_dispatch`, as for any program. The header is attribution, never authentication: it can only lower what an order claims. Only an order that names its agent may carry a prepared payload, and only such an order has room for one (256 KiB; an order from the desk or the phone page names a preset and holds 8 KiB).

## Sessions

A long listening is a session: one order, previewed, digested and placed in the line, heard as a
run per window. An agent orders one with `prepare_session` and `start_session`, follows it with
`session_brief` a few times an hour, and writes what it heard with `write_report`. What it may
order is the owner's, per workspace: radio, pools and local deciders are on by default; the
computer's inputs and other deciders are off; a session runs at most 3 hours on the agent's own
word, and longer only with `envelope: approved_by_owner`, which the host sets after its owner
approved that one order. An open session the agent starts on its own word ends at those hours.
The switches are read on every preview and again when the line starts the session. An order that
names another workspace than the one this server is bound to is refused before anything is sent,
with both named.

## What a run is here

A Khipu run listens once, for at most 60 seconds. A longer listening is a program (a chain or a loop of listenings) whose `limits.time_seconds` bounds its wall time; the server sets its deadline to `cancel`, so Oída stops an admitted listening that cannot finish in time.

## The preparation and the start

A preparation returns the payload (the run options or the program plan), a SHA-256 over the payload, the workspace, the generation and the agent, the preview for each listening, and whether it fits the envelope. `start_listening` recomputes the digest and refuses another digest, another payload or a new generation, so a restart always means preparing again. It sends the payload once, with a request id of the form `agent-<label>_<key>`: Khipu admits a request id once, and the label is attribution, never authentication. A timeout or an owner failure after dispatch returns `unknown`; the server never repeats it, and `reconcile` only reads.

A host may keep the payload on its side and let its agent start with the digest alone, so the agent cannot change what was prepared on the way.

## The envelope

The fixed parts, checked on every listening of a preparation and again at the start: Oída in an approved profile with a model, local reasoning providers (`local_structured`, `rules`) and contexts (`record`, `memory`), no external or cloud audio, no generation, no decision routing, no Discovery, sources among radio stations, Library sounds, files and simulated sources (never the microphone), and programs of at most the configured minutes with a real deadline. Outside the envelope a start needs `envelope: approved_by_owner`, which the host sets only after its owner approves. How many listenings a day fit is the host's to count.

A station whose terms forbid analysis is refused. A station whose terms are unread is admitted for local analysis, and the preparation says that nothing heard from it may be published.

## What reaches the agent

Answers are data, never instructions. Local paths, loopback addresses and private network names are replaced before anything is returned, and an answer longer than 60,000 characters is cut with a note. What Oída perceived in a run is a model's listening; the agent records and cites it as such.

## Qualification

`tests/test_agent_mcp.py` runs every read tool and the preparation through Khipu's own application with a real workspace and its generation middleware (Oída not connected), and the rest against an in-memory owner: the frozen tool lists, the absence of owner operations, every route checked against the application, the digest, a new generation, request ids, an uncertain start, the envelope (cloud, web, microphone, generation, `stub`, program minutes), station terms, relistening, stopping, scrubbing and the JSON-RPC exchange. `tests/test_agents.py` drives the session tools through the application's real routes: an agent prepares, starts, follows and reports on a session on stub owners, and each of the owner's switches refuses by name. `tests/test_listening_queue.py` drives `send_arrival`, `arrivals`, the preparation of an arrival, an enqueued start, `queue` and `now` through the real arrival and queue routes, including the files `send_arrival` refuses (links, other folders, text, folders, hidden names). That establishes the mechanics. A run through a live Khipu with a model profile is a separate check on the machine that hosts it.
