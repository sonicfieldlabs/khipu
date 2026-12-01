# Arrivals (`khipu/arrival/v1`)

An arrival is audio delivered to a running Khipu: the bytes, their SHA-256, what Khipu measured of
them, and a sheet of what the sending device declared. It is kept at the operator level, beside the
workspaces and outside all of them, and belongs to no workspace until a listening names it. The
module is `src/khipu/arrivals.py`.

Implemented in source and unit-tested. Not runtime-qualified: no arrival has been listened to by a
real model through this path.

## Delivery

`POST /api/owner/arrivals`. The request body is the audio, as it is. Khipu writes it to disk as it
comes, computes its digest on the way, and never holds it in memory.

| Header | |
|---|---|
| `Idempotency-Key` | Required. 16 to 128 characters of `A-Z a-z 0-9 _ -`, chosen by the sender for this delivery |
| `X-Khipu-Arrival` | Optional. The declared sheet: base64url of a UTF-8 JSON object, 4096 bytes at most once decoded |
| `X-Khipu-Arrival-Sha256` | Optional. The digest the sender computed. A different digest on arrival refuses the delivery |

- The effect is `configure`: a delivery is accepted while a run is active and while the transport
  is paused or stopped. Receiving never starts a listening.
- There is no limit on total time. A delivery that sends nothing for 30 seconds is abandoned, and
  nothing of it remains.
- One arrival holds 96 MiB at most. The store has a total limit (2 GiB unless configured); a
  delivery that would pass it is refused, never made room for by removing something else.
- What `ffprobe` cannot read as audio is refused and removed, and so is anything but a plain
  audio container (WAV, W64, FLAC, MP3, Ogg, AIFF, MP4/M4A, WebM, CAF, ADTS AAC): a playlist or
  a concat list would lead a later decode to other files on the machine.
- The duration is the container's own when it declares one (`duration_basis: "container"`). A
  stream written while it was recorded, such as the WebM of a browser's recorder, declares none;
  and a raw MP3 or ADTS AAC stream has no header for it, so what `ffprobe` reports is an estimate
  from the bit rate. For those Khipu reads the span of the audio packets
  (`duration_basis: "packets"`).
- The same `Idempotency-Key` answers with the receipt it produced the first time; with other bytes
  it is refused. The same bytes under another key answer with the arrival that already holds them,
  and the sheet sent the second time is not kept. `GET /api/owner/arrivals/by-key/{key}` says
  whether a key was received, so a sender can ask before sending the bytes again.

The answer is the receipt below: `201` for a new arrival, `200` for one that already existed.

## Receipt

```json
{
  "contract": "khipu/arrival/v1",
  "id": "arr_5f0c…",
  "state": "received",
  "name": "field take",
  "sha256": "…",
  "size_bytes": 1440044,
  "received_at": "2026-11-22T14:03:11Z",
  "ingress": "tailnet",
  "delivered_by": "operator",
  "measured": {"duration_seconds": 15.0, "duration_basis": "container", "sample_rate": 48000,
               "channels": 1, "container": "wav", "codec": "pcm_s16le"},
  "declared": {"basis": "declared by the sending device; not measured by Khipu", "...": "..."},
  "bytes": "present",
  "retain_until": "2026-12-06T14:03:11Z",
  "listenings": []
}
```

No receipt, list or error carries a path on disk.

`measured` is what Khipu read from the bytes. `declared` is what the device said, kept as it was
sent after validation, and always under that name:

| Declared field | Meaning |
|---|---|
| `name` | What the sender calls this sound. Shown as the source label |
| `device_label` | The label the operator gave the device. Attribution, never authentication |
| `captured_at` | When the device says it captured the sound (ISO 8601). Said of a take the device recorded |
| `file_modified_at` | When a chosen file says it was last modified. A copied or exported file was not captured then, so it is never said as a capture time |
| `original_format` | `container`, `codec`, `sample_rate`, `channels`, `bit_depth` as the device recorded |
| `microphone` | `requested` and `granted`: echo cancellation, noise suppression, automatic gain, sample rate and channel count. `granted` holds only what the microphone's own track reported; what it did not report is absent, never filled from what was asked |
| `note` | The listener's own words about the sound, 1000 characters at most, as a person's page sent them with the delivery |
| `location` | `lat`, `lon`, and optionally `accuracy_m`, `altitude_m`, `label`, `source`, `captured_at`: the akousma `location` block. Present only when the sender attached it to this one delivery |

A delivery that names an agent (`X-Khipu-Agent`) and declares a `note` or a `location` is refused:
both are the listener's own. An agent delivers the sound, and what it has to say of it belongs in
its own listening.

## The note

The note of an arrival is its listener's. It is written by a person, on a person's page, and by
nobody else.

- `PUT /api/owner/arrivals/{id}/note` with `{"note": "…"}` writes or corrects it, and with
  `{"note": null}` withdraws it. The receipt then carries `note`: `text`, `written_at`, `by` and
  `ingress`. What the device declared on delivery stays in `declared` as it was sent; the note
  that counts is the one written last, and a withdrawn note stays withdrawn.
- The note can be changed until a human account carries it. After that the account is a record,
  and this route refuses to rewrite it. It also refuses for the moment Oída is being asked to
  keep the note, so the account never carries other words than the receipt.
- It is linked at the first listening of the arrival that makes a record, as before. For a sound
  that was heard before its note was written, `POST /api/owner/arrivals/{id}/link-note` links it
  to the record of the latest listening, once, when the listener asks.
- Both routes refuse a request that names an agent. `khipu-mcp` has no tool for either.
- A receipt made before agents' deliveries were refused a note may hold one in `declared`. It is
  never linked as a human account and never read as the listener's words.

## States

`received` → `queued` → `listening` → `heard` or `failed`; `dismissed`; `expired`.

- `listening` while a listening of it is in progress, and from the first window to the last
  of a program that listens to it (a chain that hears it whole): the receipt's `programs` lists
  each, with the date its hold ends by itself if a restart took the program away. `heard` once a
  listening has returned a record; `failed` when there have been listenings and none has been
  heard.
- The receipt keeps, for each listening, the workspace, the operation, the run when there is one,
  the record, the route preset, the window and its own status: `listening`, `heard`, `failed`
  (the owner refused it or reported a failure), `interrupted` (Khipu restarted during it; its run
  says what was retained) or `unsettled` (what happened at the owner is not known). The last two
  leave the arrival `failed`, since nothing was heard, and Khipu's pages say which it was rather
  than calling it a failure.
- `queued` while an order of the listening queue holds it. The receipt's `queued` lists each
  hold: `item`, `workspace_id` (and `workspace_name` when Khipu runs with workspaces) and
  `until`, the date the order expires. A hold ends on that date by itself, so it lasts 24 hours
  at most whoever fails to release it. The queue is each workspace's and the arrival is the
  operator's: from another workspace the arrival still reads `queued` and says where. It can be
  ordered there too, and it can be dismissed once no order holds it.
- **Dismissing** marks the arrival `dismissed` and removes its bytes ten minutes later; until then
  `restore` undoes it. The receipt stays.
- **Retention** is a setting (`khipu/arrival-retention/v1`, `GET`/`PUT
  /api/owner/arrivals/retention`, the owner's only). By default (since 1 December 2026) the bytes
  are **kept until the owner removes them**, and a receipt says `kept: "until_removed"`. The other
  mode keeps them so many days (14 until then, 1 to 365) after the last listening, or after
  delivery when there has been none, and then removes them: the arrival is `expired` and its
  receipt stays. An
  arrival that is queued or being listened to is not removed.

## Listening to an arrival

A run or a listening names it as `kind: "file"`, `ref: "arrival:<id>"`. The `Selection` contract is
unchanged. Khipu resolves the reference itself: it copies the bytes to a temporary file, checks the
digest again, and gives Oída that copy; a changed or missing file refuses the listening before
Oída is asked. A window that starts beyond the sound is refused, and one that runs past its end is
shortened. The run keeps `results.arrival` with the id, the digest and the window, and nothing of
the declared sheet.

## What reaches the record

Oída writes the akousma; Khipu sends what Oída's gateway accepts today and keeps the rest.

| From the arrival | Sent to Oída as | Where it lands |
|---|---|---|
| the frozen copy | `path`, `source_type: "file"` | the listened window, with Oída's own digest of the source in `file_window` |
| a decoded window, for a container Oída's reader does not open | `path` of the excerpt, `start_seconds: 0` | Oída's file reader (libsndfile) opens WAV, W64, FLAC, MP3, Ogg, AIFF and CAF holding PCM. For anything else (MP4/M4A as Safari and Voice Memos write it, WebM, ADTS AAC, CAF holding a compressed codec), Khipu checks the copy's digest, decodes only the requested window to WAV with ffmpeg (32-bit float, the decoder's own samples, its rate and channels) and gives Oída that excerpt from its start. The record then names the excerpt and its digest, with a window at 0. The arrival receipt keeps the window's place in the arrival, and the run's `results.arrival.decoded` says which container and codec, the decoder, where the window lies and the excerpt's digest |
| `name` | `source_label` | the event's source label and the akousma's `provenance.device`, as for any file |
| `declared.device_label` | `device_id` | the source descriptor of Oída's listening event. Oída does not copy it into the akousma |
| that it is an arrival | `tags: ["arrival"]` | the akousma's `tags` |
| `declared.captured_at`, `original_format`, `microphone` | not sent | the arrival receipt. A file window's `capture` block is written by Oída (`direction: past`, the window's seconds, `trigger: manual-file-window`, the time of listening), so the device's own capture time has no field there, and the akousma has no caller-supplied extension on this path |
| the listener's note (see "The note") | `POST /memory/human-listening`, once | a human account in Akousmata, linked to the record of the first listening of the arrival that makes one (`heard_claimed: false`). The receipt's `note_account` says `linked` with the human record's id, or `failed` with the reason, and a later listening tries again. A run names the human record's id, never the note |
| `declared.location` | not sent | the arrival receipt only. Khipu Remote attaches it to a recorded take when the operator asks for that take, never by default. Placing it in the akousma's `location` block would need a change in Oída, which this version does not make |

The join between a record and the full sheet is the arrival receipt, which names the record, and
the run, which names the arrival.

## Disclosure

The declared sheet is the operator's. No device label, note or location of an arrival enters a
Station package, the Station journal, a history export or a run record. (A queued
order keeps its own origin on the run it starts, which may name the device that gave the order;
that is the order's, not the sheet's, and the exports carry none of it: see
[`listening-queue`](../listening-queue/README.md).) The
arrival routes are owner routes: they answer Khipu's own pages on loopback and through the
configured tailnet origin, and nothing else. An arrival's audio is served only through the
playback grant (`/api/owner/arrivals/audio/{id}`).

Once linked, the note is a record: Oída keeps the human account in the workspace's memory, and
its summary is the note itself. What Khipu does with that record:

- **The Station shares it by its own switch.** Station sharing has a content switch for a
  person's notes (`content.persons_notes` in the Station's settings), on by default (eme,
  30 November 2026). On, the record's summary and tags are shared as record summaries and tags
  are, under the same visibility, and the answer says `account: "person"`. Off, the Station's
  journal counts the record with no text and a reader asking for its summary or tags gets
  `not_shared`; so it is in a package. Record summaries off withholds it whatever its own switch
  says. An editorial publication follows the same switch. This holds for every record whose
  listenings are all a person's, not only for those that came from an arrival.
- **An agent reads it through `khipu-mcp` only if the owner allows it.** A second switch,
  `persons_notes` in `khipu/agent-access/v1` (`GET` and `PUT /api/owner/agents/access`, kept in
  the workspace as `station/agents/access.json`), is off by default. Off, the `record` tool
  refuses a person's account, `arrivals` says only that a note exists, and no answer to an agent
  carries the id of one. On, the note and the account are given marked as a person's words.
  Only the owner sets it: a request that names an agent is refused (403). The server reads it on
  every call that could carry a person's words, and treats a switch it cannot read as off.
- **The operator's own pages show it**, as they show any record: Memory, History and the
  Observatory are the listener's own view. A memory export the operator selects carries the
  records selected, this one included if it is chosen.
- **This is Khipu's boundary.** Whatever reads the workspace's memory directly, outside Khipu
  (Oída's own tools, Akousmata's own page), reads what is there.

## Routes

| | |
|---|---|
| `POST /api/owner/arrivals` | deliver |
| `GET /api/owner/arrivals` | receipts, newest first, with the store's use and limit |
| `GET /api/owner/arrivals/{id}` | one receipt |
| `GET /api/owner/arrivals/by-key/{key}` | the receipt a delivery key produced |
| `POST /api/owner/arrivals/{id}/dismiss`, `…/restore` | dismiss, and undo it while the bytes remain |
| `PUT /api/owner/arrivals/{id}/note` | the listener writes, corrects or withdraws the note, until it is linked |
| `POST /api/owner/arrivals/{id}/link-note` | link the note of a sound already heard to its latest record |
| `GET /api/owner/arrivals/audio/{id}` | the bytes, behind the playback grant |
