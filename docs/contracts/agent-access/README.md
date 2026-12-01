# What agents may reach

**`khipu/agent-access/v2`: implemented and unit-tested, 1 December 2026** (it replaces `v1` of 30
November 2026, which held one switch, `persons_notes`). Part of
[Khipu - Centaur Listening System](../../listening-system.md). Module: `src/khipu/agent_access.py`.

What an agent may do through `khipu-mcp` is the owner's to set, per workspace, on the Connections
page (today Settings → Agents). The switches bound what an agent may order in a session; the fixed
envelope of a single listening or program (local reasoning only, no decision routing, no
generation, no Discovery, never the microphone, programs of 60 minutes by default) is unchanged
and described in [the server's page](../../agent-mcp.md).

## `khipu/agent-access/v2`

```json
{
  "contract": "khipu/agent-access/v2",
  "revision": 3,
  "sources": {"radio": true, "pools": true, "inputs": false},
  "deciders": {"local": true, "external": false},
  "generation": false,
  "discovery": false,
  "persons_notes": false,
  "sessions": {"own_word_hours": 3},
  "reports": true
}
```

| Switch | Default | On | Off: the refusal an agent reads |
|---|---|---|---|
| `sources.radio` | on | An agent's session may name stations | "Radio is off for agents in this workspace (switch sources.radio)" |
| `sources.pools` | on | Pools and their files, the pool `remote` included | "Pools are off … (switch sources.pools)" |
| `sources.inputs` | **off** | The computer's inputs (microphone, interface) | "The computer's inputs are off … (switch sources.inputs)". This is the microphone |
| `deciders.local` | on | Recursion with `akouo`, `rules` or the admitted local planner | "Local deciders are off … (switch deciders.local)" |
| `deciders.external` | **off** | Recursion with a reasoning provider that is not local (`provider:<id>`); that provider then receives the file names and station labels the moves carry | "Other deciders are off … (switch deciders.external)" |
| `generation` | **off** | Kept and shown; no agent tool reaches generation yet | |
| `discovery` | **off** | Kept and shown; no agent tool reaches Discovery yet | |
| `persons_notes` | **off** | A person's note and the account it became, marked as a person's words; also in a decider's context | Only that a note exists |
| `sessions.own_word_hours` | 3 | The longest session an agent starts on its own word, 0 to 24 | "Longer than the 3 hours an agent listens on its own word here (switch sessions.own_word_hours) …"; at 0, "Agents start no session on their own word …" |
| `reports` | on | An agent writes reports on sessions of this workspace | "Agents write no reports in this workspace (switch reports)" |

- **Longer sessions with the owner's word.** An agent's order longer than `own_word_hours` is
  refused unless it carries `approved_by_owner`, which the agent's host sets only after its owner
  approved that one order (`envelope: approved_by_owner`, as for a single listening). It still
  never passes the session ceiling (24 hours). An open session an agent starts on its own word
  ends at `own_word_hours`, and its record says so. The approval lifts the hours only, never a
  source or decider switch.
- **Checked twice:** at the preview and again when the line starts the session, so a switch
  turned off while an order waits refuses it then.
- **Only the owner sets them.** `PUT /api/owner/agents/access` with `changes` and
  `expected_revision`; a request that names an agent (`X-Khipu-Agent`) is refused (403).
- **Read on every call** that could reach what a switch guards. A switch the server cannot read is
  off.
- **Every refusal names its switch,** so the agent can tell its owner what to change; `khipu-mcp`
  passes the owner's short reason through to the agent.
- **A `v1` file** reads as `v2` with every other switch at its default.

## Whose workspace

A server of `khipu-mcp` is bound to one workspace, and `status` says which (`bound_workspace`). A
listening agent that works in two roles has two servers: one bound to its own workspace, one
bound to its owner's, where it listens as a guest when asked. The switches of each workspace apply
there. A request that belongs to another workspace is not carried out: the agent says which
workspace it needs; switching Khipu is the owner's.

## The agent's tools for sessions

| Tool | Profile | What it does |
|---|---|---|
| `pools` | read, listen | The pools and their folders, or one pool's files with when each was heard |
| `session` | read, listen | A session in detail, or the sessions this agent started |
| `session_brief` | read, listen | The brief since a mark |
| `report` | read, listen | A session's final reports and this agent's own drafts |
| `prepare_session` | listen | A session order in, the preview and its digest out; nothing starts |
| `start_session` | listen | Puts the prepared order and digest in the line, once |
| `stop_session` | listen | Stops a session this agent started, at the next boundary |
| `write_report` | listen | Writes or revises a report this agent authors |

They keep the server's rules: exact preparations, a digest, one send, no retry, `reconcile` for an
unclear outcome, attribution by `X-Khipu-Agent`. An order that names another workspace than the
one the server is bound to is refused before anything is sent, naming both.

## Qualification

`tests/test_agents.py`: the defaults, a `v1` file read as `v2`, every invalid change and a stale
revision; each switch refused by name at the session service and again through `khipu-mcp` over
the application's real routes; a switch turned off while an order waits refuses it at the line; the owner never refused; the own-word hours, the owner's approval
and the ceiling they set on an open session; who may stop what; reports (authors, drafts, cites,
revisions, answers, the basis); and an agent conducting a session from its order to its report on
stub owners. A request that names an agent cannot change a switch (`tests/test_station_feed.py`).
