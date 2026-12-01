# Pools

**Status:** pools, their routes, the pool `remote` and arrival retention are **implemented and
unit-tested** (1 December 2026), on stub owners; not qualified at runtime. What a session asks of
a pool is designed with [sessions](../listening-sessions/README.md) and not implemented. Part of
[Khipu - Centaur Listening System](../../listening-system.md). Module: `src/khipu/pools.py`; the
desk's panel is in Signals ("Pools").

A **pool** is a named set of folders Khipu may listen to. A session names pools, or folders of a
pool, as its sources. Pools are kept per workspace. The pool `remote` is in every workspace and
holds what the phone sends.

## `khipu/pool/v1`

```json
{
  "contract": "khipu/pool/v1",
  "id": "field",
  "name": "Field recordings",
  "revision": 4,
  "folders": [
    {
      "id": "f_3b1c…",
      "path": "~/Music/Centaur/field/2026",
      "enabled": true,
      "log_audio": "accounts_only",
      "read_at": "2026-12-02T10:14:03Z",
      "files": 31,
      "seconds": 14820.5,
      "skipped": 2
    }
  ]
}
```

- **`id`**: 2 to 48 lowercase letters, digits or hyphens. `remote` is reserved.
- **A folder** is a directory inside the roots Khipu allows (`KHIPU_FOLDER_ROOTS`, as for folder
  sweeps today). Its `id` is the folder index's own (a digest of its path). Its `path` is local:
  it is shown on the owner's pages and never leaves the computer; anything shared carries the
  file's name at most.
- **`enabled`**: a disabled folder stays in the pool and is offered to no session.
- **Reading a folder** is the folder index's scan, with its limits: a file of at most 96 MiB, a
  scan of at most 1 GiB, 10,000 entries and 60 seconds. `files`, `seconds` and `skipped` are what
  the last scan found; `read_at` is when. A folder is read again only when asked, from the page or
  from a session's preview, never by itself.
- **A file** is a `folder:<id>` reference with its name, duration, sample rate and digest, as the
  index keeps it. Its bytes are checked against the digest before every listening; a file that
  changed is refused with "Indexed sound changed; refresh and select it again", and the session
  moves on and says so.
- **`log_audio`**: what the relay may hand of a file's sound (see the [relay](../relay/README.md)):
  `audio`, `accounts_only` (the default) or `nothing`. Its accounts follow the relay's settings.
- Saves are revisioned. A save against a stale revision is refused. `changes.folders`, when given,
  is the whole list of the pool's folders: a folder left out leaves the pool, and a folder kept
  keeps what its last read found.
- At most 64 pools in a workspace and 32 folders in a pool. Pools are kept in the workspace's
  Khipu state (`pools.sqlite3`), with the membership of each folder's last read and how often each
  file was heard there.

### Routes

| | |
|---|---|
| `GET /api/owner/pools` | the pools of the open workspace, with their folders and counts |
| `GET /api/owner/pools/{id}/files?folder=&limit=&cursor=` | the files, with when each was last heard and how often, in this workspace |
| `PUT /api/owner/pools/{id}` | create or change a pool (`changes`, `expected_revision`) |
| `POST /api/owner/pools/{id}/folders/{folder}/read` | read a folder again; answers what was found and skipped |
| `DELETE /api/owner/pools/{id}` | remove a pool; its files and records stay where they are |
| `GET`, `PUT /api/owner/arrivals/retention` | how long arrivals are kept (`khipu/arrival-retention/v1`) |

All are owner routes. A request that names an agent may read pools; it may not change them, read
a folder or set retention (403). Reading a folder is the same bounded work as the folder index's
refresh, and only one scan runs at a time (429 otherwise).

A file's `heard` (`times`, `last_at`) counts the listenings of it in this workspace through
Khipu's own listening, from the day pools exist; earlier listenings are not counted.

## The pool `remote`

- It lists the operator's arrivals: what the phone page delivered, and what an agent delivered
  with `send_arrival`. An arrival stays an arrival: its receipt, its digest, its declared sheet and
  its note are as the [arrivals contract](../arrivals/README.md) says. The pool lists it as a file
  whose reference is `arrival:<id>`.
- **Kept until removed.** By default an arrival's bytes stay until the owner removes them
  ("Dismiss": `POST /api/owner/arrivals/{id}/dismiss`, restorable for ten minutes). The other
  retention, as before this version, is a setting (`khipu/arrival-retention/v1`, kept beside the
  arrival store): `{"mode": "until_removed"}` or `{"mode": "after_last_listening", "days": 14}`
  (1 to 365). A receipt read under the first says `kept: "until_removed"` and carries no
  `retain_until`; under the second, `retain_until` is that many days after its last listening
  (or its delivery). Changing it applies at once to every arrival.
- **A meter.** The pool shows the bytes the arrivals hold against the store's limit. A send that
  would pass the limit is refused with the bytes it needs; nothing is deleted to make room.
- **Its audio on the log** follows the arrival's own release: a sound from the phone is handed
  with its audio only when its owner released it, with a default the phone page sets.
- An arrival belongs to no workspace until a listening names it, so the pool `remote` lists the
  same arrivals in every workspace; when each was heard is per workspace.

## What a session can ask of a pool

- **Every file** (`selection.mode: "all"`), in the folder's listed order or shuffled by seed.
- **So many files** (`selection.mode: "count"`), chosen by a fixed order, by seed, or by the decider
  when recursion is on (see [decisions](../decisions/README.md)).
- **How each file is heard**: whole (window after window to its end), its first window, or so many
  windows. A file heard whole is not bounded by a program's 24 steps: inside a session each window
  is one listening, and the session's own bounds apply.

## What a pool does not do

- It never reaches outside the allowed roots, never follows a link and never reads a hidden file.
- It never copies a file: the index keeps names, sizes, durations and digests; listening reads a
  copy checked against the digest and deletes it.
- It never publishes a file's path.
