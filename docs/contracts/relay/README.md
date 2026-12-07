# The relay

**Status: implemented and unit-tested, 1 December 2026,** for a session handed once, as one
final part, when it closes. Parts of a long session and live hand-offs are designed below and
not built: their settings are kept and refused where they would ask for them. Part of
[Khipu - Centaur Listening System](../../listening-system.md). Module: `src/khipu/relay.py`; a
stand-in receiver, `python -m khipu.relay_receiver`, keeps on disk every package it is handed.

When a session closes, Khipu can hand it to a receiver on this computer. Khipu names no site: the
receiver is whatever program the owner runs at the address they set, and that program alone
knows where a session goes next.

## `khipu/relay-settings/v1`

```json
{
  "contract": "khipu/relay-settings/v1",
  "revision": 2,
  "enabled": true,
  "address": "http://127.0.0.1:5320/sessions",
  "credential": {"keychain": "khipu-relay"},
  "reviewer_group": null,
  "hand": {
    "chains": true, "accounts": true, "moves": true, "reports": true, "persons_notes": true,
    "audio": {"radio": "never", "pools": "as_folder", "remote": "as_released", "inputs": "as_session"}
  },
  "long_sessions": {"part_every_minutes": 60},
  "live": {"allowed": false, "ceiling_per_hour": 120, "ceiling_per_day": 1500}
}
```

- **`address`** must be loopback (`127.0.0.1`, `::1` or `localhost`), plain HTTP, with a path.
  Any other host is refused when saved.
- **`credential`** is a reference to a Keychain item the owner created, never a value. Khipu sends
  it as a bearer token when the item exists, and sends none when the setting is absent.
- **`reviewer_group`**: whose grants a record's text needs to travel: an editorial grant for that
  group, or, when null, Akousmata's publication grant, exactly as for an editorial publication.
- **`hand`**: what is handed by itself. The values above are the defaults.
  - `audio.radio` is always `never` and cannot be changed: a station's audio never leaves this
    computer, whatever its terms.
  - `audio.pools` `as_folder` follows each folder's `log_audio`.
  - `audio.remote` `as_released` hands a sound from the phone with its audio only when its owner
    released it.
  - `audio.inputs` `as_session` hands an input's audio only when the session order says so. No
    order can say so yet, so in this version an input hands no audio.
  - A generated sound hands none: a listening session generates nothing.
  - A run's source label and a sound's title are never handed: they name a file as someone
    named it.
  - Each choice only narrows: a sound it lets through still needs its exact audio release, and a
    record's text its grant.
  - `persons_notes` follows the Station's own switch for a person's notes, and may only narrow it.
- A session marked `relay: "private"` is never handed, whatever the settings say.
- Saves are revisioned. Only the owner sets them, from this computer; a request that names an
  agent is refused.
- **Which sessions.** Those that close after the relay was turned on (`enabled_at`). One that
  closed while it was off is handed only by the owner's hand (`POST
  /api/owner/relay/sessions/{id}/hand`), under the settings that hold then.

## `khipu/relay/v1`

**What is handed** is the session's editorial publication, as the Station's contracts define it
(see [`../station/README.md`](../station/README.md)): the exact projection of the session under
the grants, releases and terms that govern it, with the settings above as its content and audio
choices, and the session's final reports. It is a directory: `manifest.json`, `timeline.json`,
`content.json`, `audio.json` and `audio/<sha256>.<ext>`.

**The settings are a standing decision.** An editorial publication is written today only under
an approved decision for that one session. Turning the relay on is the owner's decision for every
session that closes while those settings hold: each hand-off writes its own decision receipt,
scoped to that session, whose authority names the relay settings and their revision. A change of
the settings applies to sessions that close after it; a session already handed keeps the receipt
it was handed under. With the relay off there is no standing decision, and a session is published
only as today, one approved decision at a time.

**How:** one `POST {address}` per closed session, `Content-Type: application/json`, with the
publication's manifest, and one `PUT {address}/blobs/{sha256}` per blob the receiver says it
lacks:

```json
{
  "contract": "khipu/relay/v1",
  "session": "ses_7f3a…",
  "part": {"index": 0, "final": true},
  "manifest": {"…": "the publication's manifest, with every file's digest"},
  "idempotency_key": "ses_7f3a…:0:sha256:…"
}
```

- The receiver answers `{"received": true, "missing": ["sha256:…"]}` and, once every blob is in,
  `{"received": true, "receipt": "…"}`. A receiver that does more with the package may add
  `"woven": true`, or `"woven": false` with a `"reason"`, when what it does next failed: the
  hand-off is still done, and Khipu keeps `woven` and the reason beside the receipt and shows
  "Handed, not woven". A receiver that does not say leaves `woven` unknown.
- **One file is at most 64 MiB**, the publication's own limit for a sound
  (`station_package.AUDIO_FILE_BYTES`); Khipu checks it before sending, and a receiver keeps no
  larger blob. The POST that carries the manifest is at most 16 MiB.
- **Once.** The idempotency key is the session, the part and the manifest's digest. A hand-off
  whose answer was lost is asked again with the same key, never sent as a new one.
- **A long session** is handed in parts, one per `part_every_minutes`, the last one `final`. A
  part carries only what is new since the previous one.
- **Live,** when the settings allow it and the session asks for it, hands a part every few
  minutes, never more than the ceilings per hour and per day; past a ceiling it waits for the
  next hour and says so.
- **A receiver that is not there** leaves the hand-off `pending`; Khipu tries again with growing
  pauses for 24 hours, then marks it `failed` and keeps it for a hand-off by hand.

**State** (`khipu/relay-state/v1`): `GET /api/owner/relay` answers the settings, whether the
receiver answered last time, and each session's hand-off: `pending` (with why it waits and when it
is tried again), `handed` (with the receipt, and `woven` and `weave_reason` when the receiver said
them), `private`, `failed` (with the reason). A failed one,
or one that closed while the relay was off, is handed again by the owner's hand; the record keeps
the earlier attempt.

**On disk,** in the workspace's `station/relay/`: the settings (mode 600), the hand-offs, the
decision each one was written under (`decisions/`, mode 600) and the publications (`outbox/`).

## The stand-in receiver

`python -m khipu.relay_receiver --port 5320 --path /sessions --into <folder>` listens on this
computer only, answers as above, and keeps under `<folder>/<session>/part-<n>/<key>/` the request,
every file of the publication and the receipt it gave. It weaves nothing, so it does not say
`woven`. It refuses a request that carries an `Origin` (a browser's) and a POST that is not
JSON, writes each blob to a temporary name before renaming it, and checks a blob against its
digest again when it assembles a package. It knows no site; it is a test instrument
for this computer and for a rehearsal.

## What the relay does not do

- It never sends anywhere but the loopback address the owner set.
- It never hands a station's audio, a session marked private, or a person's notes against the
  Station's switch.
- It never holds a site's name, address or password: those belong to the receiver.
