"""Routes for the Listening Station, and the owner routes behind Khipu's Station section.

``/api/station/v1`` is what the Listening Station reads. Every route is GET and
follows Khipu's own peer rule, as its pages do: a loopback peer, or a trusted
Tailscale Serve peer the ingress middleware has marked. A browser request from
another site or another origin is refused, and every route is refused while
sharing is off. Pairing tokens are retired. Events carry no content; text is
resolved through ``/content`` at read time, under Oída's current visibility and
only for the kinds of content the operator has allowed. An event that depends on
a routing decision Oída does not currently disclose is withheld whole.

``/api/owner/station`` backs the Station section: settings, status, preview,
packages, publications and journal reset. It follows the other owner routes:
same origin, and workspace headers for changes.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import re
import threading
from datetime import UTC
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse

from . import station_projection as sp
from .agent_access import AgentAccess
from .operations import now, safe_error
from .station_feed import Journal, OwnerReads, Projector, ResetRequired, load_receipts
from .station_settings import StationSettings

CONTRACT_HELLO = "telar/station-hello/v1"
CONTRACT_SNAPSHOT = "telar/station-snapshot/v1"
CONTRACT_CONTENT = "telar/station-content/v1"
CONTRACT_PEAKS = "telar/station-peaks/v1"
MAX_REFS = 50
AUDIO_BYTES = 128 * 1024 * 1024
PEAK_BINS = 160

_PATH = re.compile(r"(?:/(?:Users|home|opt|private|var|Volumes)/|[A-Za-z]:\\)[^\s\"'<>]+")
_TAILNET = re.compile(r"\b[A-Za-z0-9-]+\.ts\.net\b")
_ADDRESS = re.compile(
    r"\b(?:100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])|192\.168|10)\.\d{1,3}\.\d{1,3}(?:\.\d{1,3})?\b"
)
_SECRET = re.compile(r"(?i)(bearer\s+|(?:api[_-]?key|token|password|secret)\s*[=:]\s*)[^\s,;]+")


def scrub(text, size: int = 600) -> str:
    """Local text made safe to show: paths to their leaf, hosts, addresses and secrets removed."""
    value = str(text)
    value = _PATH.sub(lambda m: sp.leaf(m.group(0)) or "[path]", value)
    value = _TAILNET.sub("[host]", value)
    value = _ADDRESS.sub("[address]", value)
    value = _SECRET.sub(r"\1[redacted]", value)
    return value[:size]


class StationService:
    def __init__(self, root: Path, workspace: Path, origins: dict, reads: OwnerReads | None = None):
        self.root = Path(root)
        self.workspace = Path(workspace)
        self.settings = StationSettings(self.root)
        self.agent_access = AgentAccess(self.workspace / "station" / "agents")
        self.journal = Journal(self.root)
        self.reads = reads or OwnerReads(origins)
        self.projector = Projector(self.journal, self.settings, self.workspace, self.reads)
        self.peak_cache: dict[tuple, dict] = {}

    # ── filtering and disclosure ────────────────────────────────────────────

    def families(self, settings: dict) -> set[str]:
        return {name for name, on in settings["streams"].items() if on}

    def disclose(self, events: list[dict]) -> list[dict]:
        """Withhold every event that depends on a routing decision Oída does not now disclose."""
        ids = sorted(
            {i for e in events for i in (e.get("refs") or {}).get("routing_decisions", [])}
        )
        if not ids:
            return events
        try:
            states = self.reads.routing_disclosed(ids)
        except Exception:
            states = {}
        out = []
        for item in events:
            needed = (item.get("refs") or {}).get("routing_decisions", [])
            if needed and not all(states.get(i) is True for i in needed):
                kept = {
                    k: item[k]
                    for k in (
                        "contract",
                        "id",
                        "family",
                        "kind",
                        "subject",
                        "basis",
                        "evidence",
                        "order_at",
                        "order_basis",
                        "clock",
                        "observed_at",
                        "seq",
                        "position",
                    )
                    if k in item
                }
                out.append(
                    {
                        **kept,
                        "status": "withheld",
                        "disclosure": "withheld: a routing decision it depends on is not currently disclosed",
                    }
                )
            else:
                out.append(item)
        return out

    def session_timeline(self, key: str, settings: dict, *, fresh_owners: bool = False) -> dict:
        """One execution's timeline as a Station reads it: workspace record numbers,
        the enabled streams only, and routing-dependent events withheld when undisclosed."""
        receipts = load_receipts(self.workspace, [])
        initial = sp.timeline(receipts, key)
        # Membership is known before record hydration. Fetch those exact records;
        # the recent global card window must never determine history completeness.
        identifiers = {b["id"] for b in initial["boundaries"] if b["kind"] == "record"}
        found, unavailable = self.reads.record_views(sorted(identifiers))
        receipts.records.extend(found[identifier] for identifier in sorted(found))
        value = sp.timeline(receipts, key)
        for boundary in value["boundaries"]:
            if boundary["kind"] == "record" and boundary["id"] in unavailable:
                boundary["reason"] = unavailable[boundary["id"]]
        ordinals = self.journal.ordinals()
        for item in value["events"]:
            if item["kind"] == "memory.record_retained" and item["subject"]["id"] in ordinals:
                item.setdefault("facts", {})["ordinal"] = ordinals[item["subject"]["id"]]
        value["events"].extend(self.input_sounds(value["events"], fresh=fresh_owners))
        families = self.families(settings)
        value["events"] = self.disclose([e for e in value["events"] if e["family"] in families])
        value["streams_shared"] = sorted(families)
        return sp.finalize_timeline(value)

    def input_sounds(self, events: list[dict], *, fresh: bool = False) -> list[dict]:
        """The retained inputs of this timeline's records, read from their owners now:
        GERM's library copies and Oída's research samples. A timeline built from receipts
        names neither, so without this a replayed memory has no input to play."""
        records = {e["subject"]["id"] for e in events if e["kind"] == "memory.record_retained"}
        if not records:
            return []
        at = {
            e["subject"]["id"]: e.get("order_at")
            for e in events
            if e["kind"] == "memory.record_retained"
        }
        out: list[dict] = []
        try:
            for item in self.reads.library(fresh=fresh) if "germ" in self.reads.origins else []:
                linked = records & set(item.get("memory_ids") or [])
                if linked and sp.sound_role(item.get("kind")) == "input":
                    out.extend(sp.sound_events(item, basis="reconstructed_from_receipt"))
        except Exception:  # GERM down: the timeline stands without its inputs
            pass
        try:
            for sample in (
                self.reads.research_samples(fresh=fresh) if "oida" in self.reads.origins else []
            ):
                if sample.get("record_id") in records:
                    out.extend(
                        sp.research_sample_events(sample, basis="reconstructed_from_receipt")
                    )
        except Exception:
            pass
        # Place each input with its record, so a replay reaches the sound when it reaches the memory.
        for item in out:
            linked = [r for r in (item.get("refs") or {}).get("records") or [] if r in at]
            when = min((at[r] for r in linked if at[r]), default=None)
            if when:
                item["order_at"] = when
                item["order_basis"] = "derived_from_related_receipt"
        return out

    # ── content, at read time ───────────────────────────────────────────────

    def _row(self, relative: str, table: str, identifier: str) -> dict | None:
        import sqlite3

        path = self.workspace / relative
        if not path.is_file():
            return None
        conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
        try:
            row = conn.execute(
                f'SELECT payload FROM "{table}" WHERE id=?', (identifier,)
            ).fetchone()
        finally:
            conn.close()
        try:
            value = json.loads(row[0]) if row else None
        except (TypeError, ValueError):
            return None
        return value if isinstance(value, dict) else None

    def content(self, ref: dict, settings: dict) -> dict:
        kind, identifier = ref.get("kind"), ref.get("id")
        allowed = settings["content"]
        out = {"ref": ref}

        def state(value, reason=None, **fields):
            return {**out, "state": value, **({"reason": reason} if reason else {}), **fields}

        if not isinstance(kind, str) or not isinstance(identifier, str) or len(identifier) > 200:
            return state("invalid", "A content reference needs a kind and an id")
        try:
            if kind == "record_summary":
                if not (allowed["record_summaries"] or allowed["tags"]):
                    return state("not_shared", "Record text is not shared by this Khipu")
                record = self.reads.record_view(identifier)
                if record is None:
                    return state("withheld", "The record is not readable under current policy")
                from .accounts import is_persons_account

                persons = is_persons_account(record)
                if persons and not allowed.get("persons_notes"):
                    # Its summary is the person's own words (the note of an arrival becomes
                    # one). With the switch off the Station says the record exists and
                    # carries none of its text.
                    return state("not_shared", "A person's own account is not shared by this Khipu")
                fields = {}
                if allowed["record_summaries"] and record.get("summary"):
                    fields["text"] = scrub(record["summary"])
                if allowed["tags"]:
                    fields["tags"] = [
                        scrub(t, 60) for t in record.get("tags") or [] if isinstance(t, str)
                    ][:12]
                if persons:
                    fields["account"] = "person"
                return state("shared", **fields)
            if kind in {"run_source", "operation_source", "candidate_title"}:
                if not allowed["source_labels"]:
                    return state("not_shared", "Source labels are not shared by this Khipu")
                if kind == "run_source":
                    run = self._row("station/control/control.sqlite3", "runs", identifier)
                    label = (((run or {}).get("options") or {}).get("source") or {}).get("label")
                elif kind == "operation_source":
                    operation = self._row(
                        "station/monitoring/operations.sqlite3", "operations", identifier
                    )
                    label = (operation or {}).get("source_label")
                else:
                    label = self._candidate(identifier, ref.get("candidate"))
                if not label:
                    return state("missing", "No label was recorded")
                return state(
                    "shared",
                    text=scrub(
                        sp.leaf(label) if "/" in str(label) and "://" not in str(label) else label,
                        200,
                    ),
                )
            if kind == "sound_title":
                if not allowed["sound_titles"]:
                    return state("not_shared", "Sound titles are not shared by this Khipu")
                sound = self.reads.sound(identifier, fresh=True)
                if sound is None:
                    return state("withheld", "GERM does not list this sound now")
                return (
                    state("shared", text=scrub(sound.get("title") or "", 200))
                    if sound.get("title")
                    else state("missing")
                )
            if kind == "decision_reason":
                if not allowed["decision_reasons"]:
                    return state("not_shared", "Decision reasons are not shared by this Khipu")
                chain = self._row("station/situated/chains.sqlite3", "chains", identifier) or {}
                decision = next(
                    (
                        d
                        for d in chain.get("decisions") or []
                        if isinstance(d, dict) and d.get("id") == ref.get("decision")
                    ),
                    None,
                )
                if decision is None:
                    return state("missing", "The decision is not in the attention store")
                routing = sp.routing_ids(decision)
                if routing and not all(self.reads.routing_disclosed(routing).values()):
                    return state(
                        "withheld", "A routing decision it depends on is not currently disclosed"
                    )
                anchor = decision.get("record_id")
                if (
                    isinstance(anchor, str)
                    and self.reads.visibility([anchor]).get(anchor) != "available"
                ):
                    return state(
                        "withheld",
                        "The record it reasons about is not readable under current policy",
                    )
                result = (
                    decision.get("decision") if isinstance(decision.get("decision"), dict) else {}
                )
                move = result.get("next_move") if isinstance(result.get("next_move"), dict) else {}
                parts = [
                    p
                    for p in (result.get("summary"), move.get("reason"))
                    if isinstance(p, str) and p
                ]
                return state("shared", text=scrub(" — ".join(parts))) if parts else state("missing")
            if kind == "circuit_reading":
                # The router's alternative reading of one circuit move (N6): its words, shared as a
                # decision's reason is, and only while the move's record is readable.
                if not allowed["decision_reasons"]:
                    return state("not_shared", "Decision reasons are not shared by this Khipu")
                chain = self._row("station/situated/chains.sqlite3", "chains", identifier) or {}
                moves = chain.get("moves") or []
                index = ref.get("move")
                move = moves[index] if isinstance(index, int) and 0 <= index < len(moves) else None
                shaped = (
                    (move or {}).get("circuit")
                    if isinstance((move or {}).get("circuit"), dict)
                    else {}
                )
                reading = shaped.get("alternative_reading")
                if not isinstance(reading, str) or not reading:
                    return state("missing", "The move kept no alternative reading")
                anchor = move.get("record_id")
                if (
                    isinstance(anchor, str)
                    and self.reads.visibility([anchor]).get(anchor) != "available"
                ):
                    return state(
                        "withheld",
                        "The record it reads is not readable under current policy",
                    )
                return state("shared", text=scrub(reading, 400))
            if kind == "session_title":
                if not allowed["program_names"]:
                    return state("not_shared", "Session titles are not shared by this Khipu")
                session = self._row("station/control/sessions.sqlite3", "sessions", identifier)
                title = (session or {}).get("title")
                return state("shared", text=scrub(title, 120)) if title else state("missing")
            if kind == "session_report":
                if not allowed.get("reports"):
                    return state("not_shared", "Reports are not shared by this Khipu")
                report = self._row("station/control/sessions.sqlite3", "reports", identifier)
                if not report or report.get("state") != "final":
                    return state("missing", "No final report has that id")
                authors = [a for a in report.get("authors") or [] if isinstance(a, dict)]
                if any(a.get("kind") == "person" for a in authors) and not allowed.get(
                    "persons_notes"
                ):
                    return state("not_shared", "A person's own report is not shared by this Khipu")
                return state(
                    "shared",
                    title=scrub(report.get("title") or "", 200),
                    text=scrub(report.get("text") or "", 64 * 1024),
                    authors=[
                        {"kind": "agent", "label": a.get("label")}
                        if a.get("kind") == "agent"
                        else {"kind": "person"}
                        for a in authors
                    ],
                    basis=report.get("basis"),
                    sha256=report.get("sha256"),
                )
            if kind == "program_name":
                if not allowed["program_names"]:
                    return state("not_shared", "Program names are not shared by this Khipu")
                program = (
                    self._row("station/control/programs.sqlite3", "programs", identifier) or {}
                )
                name = (program.get("plan") or {}).get("name")
                return state("shared", text=scrub(name, 120)) if name else state("missing")
        except HTTPException as exc:
            return state("unavailable", str(exc.detail)[:200])
        except Exception as exc:
            return state("unavailable", safe_error(exc)[:200])
        return state("not_shared", "Khipu does not share this kind of content")

    def _candidate(self, discovery: str, candidate) -> str | None:
        row = self._row("station/discovery/discovery.sqlite3", "runs", discovery)
        rows = [row] if row else []
        if not rows:
            import sqlite3

            path = self.workspace / "station/control/programs.sqlite3"
            if path.is_file():
                conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
                try:
                    for (payload,) in conn.execute("SELECT payload FROM programs"):
                        program = json.loads(payload)
                        rows.extend(
                            d for d in sp._embedded_discoveries(program) if d.get("id") == discovery
                        )
                finally:
                    conn.close()
        for item in rows:
            for c in item.get("candidates") or []:
                if isinstance(c, dict) and str(c.get("id")) == str(candidate):
                    return c.get("title")
        return None

    # ── audio ──────────────────────────────────────────────────────────────

    def audible(self, alias: str, settings: dict) -> dict:
        """The library item for an alias, if the operator's audio settings admit it."""
        try:
            sample = (
                self.reads.research(alias, fresh=True) if "oida" in self.reads.origins else None
            )
        except Exception:  # an Oída that lists no research samples has none to serve
            sample = None
        if sample is not None:
            if not settings["audio"].get("research_samples"):
                raise HTTPException(403, "Research samples are not shared by this Khipu")
            record = sample.get("record_id")
            if not isinstance(record, str):
                raise HTTPException(403, "This research sample belongs to no retained listening")
            if self.reads.visibility([record]).get(record) != "available":
                raise HTTPException(
                    423, "The listening this sample belongs to is not readable under current policy"
                )
            return {"research_sample": sample}
        sound = self.reads.sound(alias, fresh=True)
        if sound is None:
            raise HTTPException(404, "No such sound is listed now")
        role = sp.sound_role(sound.get("kind"))
        if role == "output":
            if not settings["audio"]["generated"]:
                raise HTTPException(403, "Generated sounds are not shared by this Khipu")
        elif role == "input":
            records = [m for m in sound.get("memory_ids") or [] if isinstance(m, str)]
            if not settings["audio"]["input_excerpts"]:
                raise HTTPException(403, "Input excerpts are not shared by this Khipu")
            if not records:
                raise HTTPException(403, "This sound is not the retained input of a listening")
            states = self.reads.visibility(records)
            if any(states.get(r) != "available" for r in records):
                raise HTTPException(
                    423,
                    "The listening this excerpt belongs to is not readable under current policy",
                )
        else:
            raise HTTPException(403, "This kind of sound is not shared")
        if not isinstance(sound.get("key"), str):
            raise HTTPException(404, "GERM names no audio for this sound")
        return sound

    def path(self, sound: dict) -> Path:
        if "research_sample" in sound:
            return self.research_path(sound["research_sample"])
        from .generation import resolve_library_audio

        if sound.get("contract") == "germ/audio-authorization/v1" and sound.get("path"):
            # audible() read this authorization from GERM in this same request. Asking
            # again doubled the owner's policy check: a render conditioned on 67 memories
            # took 4.8-6.0 s per request against the Station's 5 s fetch deadline
            # (24 September). The containment and suffix checks still apply.
            location = resolve_library_audio(lambda _path: sound, sound["key"])
            if location.stat().st_size > AUDIO_BYTES:
                raise HTTPException(413, "This sound is larger than the Station's audio limit")
            return location

        def call(path):
            current = self.reads.call(
                "germ", path.replace("/resolve", "/authorization"), limit=64 * 1024
            )
            if (
                current.get("contract") != "germ/audio-authorization/v1"
                or any(current.get(key) != sound.get(key) for key in ("key", "sound_id", "kind"))
                or (current.get("memory_ids") or []) != (sound.get("memory_ids") or [])
            ):
                raise HTTPException(409, "Sound authorization changed during resolution")
            return current

        # The owner rechecks policy on every resolution. A stable file is not permission.
        location = resolve_library_audio(call, sound["key"])
        if location.stat().st_size > AUDIO_BYTES:
            raise HTTPException(413, "This sound is larger than the Station's audio limit")
        return location

    def research_path(self, sample: dict) -> Path:
        """The sample's file in Oída's folder, only while its bytes are the ones Oída listed."""
        import hashlib
        from datetime import datetime

        try:
            expires = datetime.fromisoformat(sample["expires_at"].replace("Z", "+00:00"))
            if expires.tzinfo is None or expires <= datetime.now(UTC):
                raise ValueError("expired")
            current = next(
                (
                    row
                    for row in self.reads.research_samples(fresh=True)
                    if row["id"] == sample["id"]
                ),
                None,
            )
            if current != sample:
                raise ValueError("no longer listed unchanged")
        except (KeyError, TypeError, ValueError) as exc:
            raise HTTPException(410, "This research sample expired or was removed") from exc

        resolved = self.reads.call(
            "oida", f"/sources/research-samples/{sample['id']}/resolve", limit=64 * 1024
        )
        if (
            resolved.get("contract") != "oida/research-sample-location/v1"
            or resolved.get("sample") != sample
        ):
            raise HTTPException(409, "Oída's research sample changed during resolution")
        raw = Path(resolved["path"])
        location = raw.resolve()
        root = (self.workspace / "oida" / "research-samples").resolve()
        if raw.is_symlink() or location.parent != root or not location.is_file():
            raise HTTPException(404, "Research sample is outside its owner storage")
        try:
            stat = location.stat()
        except OSError as exc:
            raise HTTPException(404, "This research sample expired or was removed") from exc
        if stat.st_size > AUDIO_BYTES:
            raise HTTPException(413, "This sound is larger than the Station's audio limit")
        digest = hashlib.sha256()
        size = 0
        with location.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                size += len(chunk)
                if size > AUDIO_BYTES:
                    raise HTTPException(413, "This sound is larger than the Station's audio limit")
                digest.update(chunk)
        digest = digest.hexdigest()
        if digest != sample.get("sha256"):
            raise HTTPException(409, "This research sample no longer matches Oída's digest")
        if expires <= datetime.now(UTC):
            raise HTTPException(410, "This research sample expired during resolution")
        return location

    def peaks(self, alias: str, location: Path) -> dict:
        stat = location.stat()
        key = (alias, str(location), stat.st_mtime_ns, stat.st_size)
        if key in self.peak_cache:
            return self.peak_cache[key]
        base = {"contract": CONTRACT_PEAKS, "sound": alias, "basis": "deterministic_derived"}
        if location.suffix.lower() != ".wav":
            return {
                **base,
                "state": "unavailable",
                "reason": "Peaks are computed from WAV files only",
            }
        import numpy as np

        try:
            channels, rate, data, frames = read_wav(location, max_seconds=900)
        except (ValueError, OSError) as exc:
            return {**base, "state": "unavailable", "reason": f"Not readable as WAV: {exc}"}
        # Bin complete frames and retain extrema across every channel.
        data = data.reshape(-1, channels)
        bins = [
            [round(float(chunk.min()), 4), round(float(chunk.max()), 4)]
            if len(chunk)
            else [0.0, 0.0]
            for chunk in np.array_split(data, PEAK_BINS)
        ]
        value = {
            **base,
            "state": "derived",
            "bins": bins,
            "sample_rate": rate,
            "channels": channels,
            "duration_seconds": round(frames / rate, 3),
            "analyzed_start_seconds": 0,
            "analyzed_end_seconds": len(data) / rate,
            "partial": len(data) < frames,
            "derived_from": "the samples of the retained file, min and max per bin",
        }
        if len(self.peak_cache) > 256:
            self.peak_cache.clear()
        self.peak_cache[key] = value
        return value


def read_wav(path: Path, max_seconds: int = 900):
    """Samples of a RIFF/WAVE file as floats in [-1, 1]: integer PCM (8, 16, 24, 32 bit),
    IEEE float (32, 64 bit) and the extensible header. Returns channels, rate, samples, frames."""
    import struct

    import numpy as np

    with open(path, "rb") as stream:
        head = stream.read(12)
        if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"WAVE":
            raise ValueError("not a RIFF/WAVE file")
        fmt = None
        while True:
            chunk = stream.read(8)
            if len(chunk) < 8:
                raise ValueError("no data chunk")
            name, size = chunk[:4], struct.unpack("<I", chunk[4:])[0]
            if name == b"fmt ":
                if not 16 <= size <= 4096:
                    raise ValueError("invalid format chunk size")
                body = stream.read(size + (size & 1))
                if len(body) < size:
                    raise ValueError("truncated format chunk")
                code, channels, rate, byte_rate, alignment, bits = struct.unpack(
                    "<HHIIHH", body[:16]
                )
                if code == 0xFFFE:
                    if (
                        size < 40
                        or struct.unpack("<H", body[16:18])[0] < 22
                        or body[26:40] != bytes.fromhex("000000001000800000aa00389b71")
                    ):
                        raise ValueError("invalid extensible format")
                    code = struct.unpack("<H", body[24:26])[0]
                if not (
                    (code == 1 and bits in (8, 16, 24, 32)) or (code == 3 and bits in (32, 64))
                ):
                    raise ValueError("unsupported WAV encoding")
                if not 1 <= channels <= 32 or not 1 <= rate <= 384000:
                    raise ValueError("invalid channel count or sample rate")
                if alignment != channels * (bits // 8) or byte_rate != rate * alignment:
                    raise ValueError("inconsistent WAV format")
                fmt = (code, channels, rate, bits)
            elif name == b"data":
                if fmt is None:
                    raise ValueError("data before format")
                code, channels, rate, bits = fmt
                if not channels or not rate:
                    raise ValueError("empty format")
                width = bits // 8
                frames = size // (width * channels)
                if size % (width * channels) or size > path.stat().st_size - stream.tell():
                    raise ValueError("truncated or misaligned data chunk")
                wanted = min(frames, rate * max_seconds, (32 * 1024 * 1024) // (width * channels))
                raw = stream.read(wanted * width * channels)
                if len(raw) != wanted * width * channels:
                    raise ValueError("truncated samples")
                break
            else:
                stream.seek(size + (size & 1), 1)
    if code == 3 and bits in (32, 64):
        data = np.frombuffer(raw, dtype="<f4" if bits == 32 else "<f8").astype(np.float64)
        data = np.clip(np.nan_to_num(data), -1.0, 1.0)
    elif code == 1 and bits == 8:
        data = (np.frombuffer(raw, dtype=np.uint8).astype(np.float64) - 128) / 128
    elif code == 1 and bits == 16:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768
    elif code == 1 and bits == 24:
        triples = (
            np.frombuffer(raw[: len(raw) - len(raw) % 3], dtype=np.uint8)
            .reshape(-1, 3)
            .astype(np.int32)
        )
        ints = triples[:, 0] | (triples[:, 1] << 8) | (triples[:, 2] << 16)
        data = np.where(ints & 0x800000, ints - 0x1000000, ints).astype(np.float64) / 8388608
    elif code == 1 and bits == 32:
        data = np.frombuffer(raw, dtype="<i4").astype(np.float64) / 2147483648
    else:
        raise ValueError(f"unsupported encoding {code} at {bits} bit")
    return channels, rate, data, frames


def _admitted(request: Request) -> bool:
    """Khipu's peer rule for its pages: loopback, or a trusted Serve peer marked as tailnet."""
    if getattr(request.state, "ingress", "loopback") == "tailnet":
        return True
    host = request.client.host if request.client else ""
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _same_origin(request: Request) -> bool:
    """False for a browser request made by another site or another origin."""
    if request.headers.get("sec-fetch-site", "").lower() in {"cross-site", "same-site"}:
        return False
    origin = request.headers.get("origin")
    return not origin or origin == str(request.base_url).rstrip("/")


def build_router(origins: dict, workspace_context=None, service_factory=None):
    from .runtime_identity import snapshot as identity

    router = APIRouter()
    lock = threading.Lock()
    holder: dict = {}

    def service() -> StationService:
        with lock:
            if "service" not in holder:
                if service_factory is not None:
                    holder["service"] = service_factory()
                else:
                    from .state_paths import station_path, station_root

                    root = station_path("feed")
                    if root is None:
                        raise HTTPException(
                            503, "Configure local storage before sharing with a Listening Station"
                        )
                    holder["service"] = StationService(root, station_root().parent, origins)
            return holder["service"]

    def station(request: Request) -> tuple[StationService, dict]:
        if not _admitted(request):
            raise HTTPException(
                403,
                "The Listening Station routes answer this machine and Khipu's Serve origin only",
            )
        if not _same_origin(request):
            raise HTTPException(403, "The Listening Station routes answer Khipu's own pages only")
        svc = service()
        settings = svc.settings.read()
        if not settings["enabled"]:
            raise HTTPException(403, "Khipu is not sharing with the Listening Station")
        return svc, settings

    def hello_body(svc: StationService, settings: dict) -> dict:
        ident = identity()
        return {
            "contract": CONTRACT_HELLO,
            "server_time": now(),
            "workspace": workspace_context.public() if workspace_context is not None else None,
            **svc.journal.status(),
            "settings_revision": settings["revision"],
            "freshness_budget_seconds": max(30, settings["pacing"]["projector_idle_seconds"] * 3),
            "sharing": {k: settings[k] for k in ("audience", "streams", "content", "audio")},
            "projector": dict(svc.projector.health),
            "producer": {
                "system": "Khipu",
                "version": ident["source_version"],
                "source_sha256": ident["source_sha256"],
            },
            "limits": {"feed_page": 500, "content_refs": MAX_REFS, "audio_bytes": AUDIO_BYTES},
            "unavailable": {
                "radio_audio": "Radio is temporary by default; explicitly opted-in local research samples expire under their owner retention policy and are never packaged.",
                "editorial_or_public": "The live feed has only the local audience. Editorial publications are exports, one approved session at a time, and never a live audience.",
            },
        }

    from .station_inscriptions import mount as mount_inscriptions

    mount_inscriptions(router, service=service, station=station, origins=origins)

    # ── Station-facing ──────────────────────────────────────────────────────

    @router.get("/api/station/v1/hello")
    def hello(request: Request):
        svc, settings = station(request)
        return hello_body(svc, settings)

    @router.get("/api/station/v1/snapshot")
    def snapshot(request: Request, tail: int = Query(200, ge=1, le=1000)):
        svc, settings = station(request)
        body = hello_body(svc, settings)
        body["contract"] = CONTRACT_SNAPSHOT
        with svc.reads.budget(4):
            body["tail"] = svc.disclose(svc.journal.tail(tail, svc.families(settings)))
        return body

    @router.get("/api/station/v1/feed")
    def feed(
        request: Request,
        epoch: str | None = None,
        after: int = Query(0, ge=0),
        limit: int = Query(200, ge=1, le=500),
    ):
        svc, settings = station(request)
        try:
            page = svc.journal.read(
                epoch=epoch, after=after, limit=limit, families=svc.families(settings)
            )
        except ResetRequired as exc:
            raise HTTPException(409, str(exc)) from exc
        page["settings_revision"] = settings.get("revision")
        with svc.reads.budget(4):
            page["events"] = svc.disclose(page["events"])
        return page

    @router.get("/api/station/v1/content")
    async def content(request: Request, ref: list[str] = Query(default=[])):
        svc, settings = station(request)
        if len(ref) > MAX_REFS:
            raise HTTPException(413, f"At most {MAX_REFS} content references per request")
        items = []
        for raw in ref:
            try:
                value = json.loads(raw) if len(raw) <= 400 else None
            except ValueError:
                value = None
            items.append(value if isinstance(value, dict) else {})
        from .station_content import resolve

        return await resolve(svc, items, settings)

    @router.get("/api/station/v1/sessions")
    def sessions(
        request: Request, cursor: str | None = None, limit: int = Query(200, ge=1, le=1000)
    ):
        svc, _ = station(request)
        receipts = load_receipts(svc.workspace, [], include_operations=False)
        value = sp.sessions(receipts)
        rows = value["sessions"]
        if cursor:
            try:
                mark = json.loads(cursor)
                if (
                    not isinstance(mark, list)
                    or len(mark) != 3
                    or not all(isinstance(v, str) for v in mark)
                ):
                    raise ValueError()
            except (ValueError, TypeError) as exc:
                raise HTTPException(400, "Invalid session cursor") from exc
            rows = [
                r for r in rows if (r.get("started_at") or "", r["kind"], r["id"]) < tuple(mark)
            ]
        page = rows[:limit]
        value["sessions"] = page
        value["has_more"] = len(rows) > limit
        last = page[-1] if page else None
        value["next_cursor"] = (
            json.dumps([last.get("started_at") or "", last["kind"], last["id"]])
            if last and value["has_more"]
            else None
        )
        value["problems"] = receipts.problems
        return value

    @router.get("/api/station/v1/sessions/{kind}/{identifier}/timeline")
    def timeline(request: Request, kind: str, identifier: str):
        svc, settings = station(request)
        try:
            with svc.reads.budget(20):
                return svc.session_timeline(f"{kind}:{identifier}", settings)
        except (KeyError, ValueError) as exc:
            raise HTTPException(404, "No such session") from exc

    @router.get("/api/station/v1/audio/{alias}/authorization")
    def audio_authorization(request: Request, alias: str):
        svc, settings = station(request)
        if not re.fullmatch(r"snd_[0-9a-f]{20}", alias):
            raise HTTPException(400, "Invalid sound")
        sound = svc.audible(alias, settings)
        svc.path(sound)
        return {
            "authorized": True,
            "expires_at": (sound.get("research_sample") or {}).get("expires_at"),
        }

    @router.get("/api/station/v1/audio/{alias}")
    def audio(request: Request, alias: str):
        svc, settings = station(request)
        if not re.fullmatch(r"snd_[0-9a-f]{20}", alias):
            raise HTTPException(400, "Invalid sound")
        location = svc.path(svc.audible(alias, settings))
        return FileResponse(location, headers={"Cache-Control": "private, no-store"})

    @router.get("/api/station/v1/peaks/{alias}")
    def peaks(request: Request, alias: str):
        svc, settings = station(request)
        if not re.fullmatch(r"snd_[0-9a-f]{20}", alias):
            raise HTTPException(400, "Invalid sound")
        return svc.peaks(alias, svc.path(svc.audible(alias, settings)))

    # ── owner-facing: the Station section ────────────────────────────────────

    async def body(request: Request, limit: int = 16 * 1024) -> dict:
        origin = request.headers.get("origin")
        if origin and origin != str(request.base_url).rstrip("/"):
            raise HTTPException(403, "Station settings require the same origin")
        raw = bytearray()
        async with asyncio.timeout(10):
            async for part in request.stream():
                raw.extend(part)
                if len(raw) > limit:
                    raise HTTPException(413, "Station request is too large")
        try:
            value = json.loads(raw or b"{}")
        except ValueError as exc:
            raise HTTPException(400, "Expected JSON") from exc
        if not isinstance(value, dict):
            raise HTTPException(400, "Expected a JSON object")
        return value

    def status_body(svc: StationService) -> dict:
        return {
            "contract": "telar/station-status/v1",
            "enabled": svc.settings.read()["enabled"],
            **svc.journal.status(),
            "projector": dict(svc.projector.health),
            "journal_diagnostics": list(svc.journal.diagnostics),
        }

    @router.get("/api/owner/station/settings")
    def get_settings():
        svc = service()
        return {**svc.settings.public(), "status": status_body(svc)}

    @router.put("/api/owner/station/settings")
    async def put_settings(request: Request):
        from .station_settings import SettingsConflict

        value = await body(request)

        def _apply():
            svc = service()
            try:
                svc.settings.update(value.get("changes") or {}, value.get("expected_revision"))
            except SettingsConflict as exc:
                raise HTTPException(409, str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
            svc.projector.start()
            return {**svc.settings.public(), "status": status_body(svc)}

        return await asyncio.to_thread(_apply)

    @router.get("/api/owner/agents/access")
    def get_agent_access():
        return service().agent_access.read()

    @router.put("/api/owner/agents/access")
    async def put_agent_access(request: Request):
        from .agent_access import AccessConflict
        from .operation_policy import agent_of

        if agent_of(request):
            raise HTTPException(
                403, "What an agent may reach is the owner's to set, not an agent's"
            )
        value = await body(request)

        def _update():
            try:
                return service().agent_access.update(
                    value.get("changes") or {}, value.get("expected_revision")
                )
            except AccessConflict as exc:
                raise HTTPException(409, str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc

        return await asyncio.to_thread(_update)

    @router.get("/api/owner/station/status")
    def status():
        return status_body(service())

    @router.get("/api/owner/station/preview")
    def preview(request: Request):
        import copy

        from .agent_access import current as current_agent_access
        from .operation_policy import agent_of

        svc = service()
        settings = copy.deepcopy(svc.settings.read())
        if agent_of(request) and not current_agent_access().get("persons_notes"):
            settings.setdefault("content", {})["persons_notes"] = False
        tail = svc.disclose(svc.journal.tail(20, svc.families(settings)))
        refs = [e["content_ref"] for e in tail if e.get("content_ref")][:5]
        return {
            "hello": hello_body(svc, settings),
            "tail": tail,
            "content": [svc.content(r, settings) for r in refs],
            "note": "Exactly what the Station would read now, including content it may resolve.",
        }

    @router.get("/api/owner/station/sessions")
    def owner_sessions():
        return sp.sessions(load_receipts(service().workspace, [], include_operations=False))

    @router.get("/api/owner/station/packages")
    def owner_packages(verify_files: bool = False):
        from .station_package import PackageError, read_manifest, verify

        root = service().root / "packages"
        rows = []
        for directory in sorted(root.iterdir() if root.is_dir() else [], reverse=True):
            if not directory.is_dir() or directory.name.startswith("."):
                continue
            try:
                manifest = verify(directory) if verify_files else read_manifest(directory)
                rows.append(
                    {
                        "name": directory.name,
                        "state": "verified" if verify_files else "awaiting_verification",
                        "session": manifest["session"],
                        "created_at": manifest["created_at"],
                        "counts": manifest["counts"],
                    }
                )
            except (PackageError, OSError, ValueError, KeyError) as exc:
                rows.append({"name": directory.name, "state": "invalid", "reason": str(exc)[:200]})
        return {"packages": rows}

    @router.api_route("/api/owner/station/packages/{name}/{file:path}", methods=["GET", "HEAD"])
    def owner_package_file(request: Request, name: str, file: str):
        """One file of one package: its manifest, or a file the manifest lists. Read only."""
        from fastapi.responses import Response, StreamingResponse

        from .station_package import PackageError, open_package_file

        if not _same_origin(request):
            raise HTTPException(403, "Station packages answer Khipu's own pages only")
        try:
            handle, size, media = open_package_file(service().root / "packages", name, file)
        except (PackageError, OSError, ValueError) as exc:
            raise HTTPException(404, "No such package file") from exc
        headers = {
            "Content-Length": str(size),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        }
        if request.method == "HEAD":
            handle.close()
            return Response(status_code=200, media_type=media, headers=headers)

        def chunks():
            with handle:
                sent = 0
                while sent < size and (chunk := handle.read(min(1024 * 1024, size - sent))):
                    sent += len(chunk)
                    yield chunk

        return StreamingResponse(chunks(), media_type=media, headers=headers)

    @router.post("/api/owner/station/packages")
    async def owner_package(request: Request):
        from datetime import UTC, datetime

        from .station_package import PackageError, build, slug

        value = await body(request)
        key = value.get("session")
        if not isinstance(key, str) or ":" not in key or len(key) > 200:
            raise HTTPException(400, "Name a session as <kind>:<id>")
        svc = service()
        root = svc.root / "packages"
        root.mkdir(parents=True, exist_ok=True)
        from uuid import uuid4

        name = f"{slug(key)}-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}-{uuid4().hex}"
        ident = identity()
        try:
            manifest = await asyncio.to_thread(
                build,
                svc,
                key,
                root / name,
                include_audio=bool(value.get("include_audio")),
                workspace=workspace_context.public() if workspace_context is not None else None,
                producer={
                    "system": "Khipu",
                    "version": ident["source_version"],
                    "source_sha256": ident["source_sha256"],
                },
            )
        except PackageError as exc:
            raise HTTPException(409, str(exc)) from exc
        return {
            "name": name,
            "counts": manifest["counts"],
            "files": len(manifest["files"]),
            "note": "Written inside Khipu's Station state; copy it with scripts/export_station_package.py.",
        }

    def publication_request(value: dict) -> tuple[str, str | None, bool]:
        key = value.get("session")
        if not isinstance(key, str) or ":" not in key or len(key) > 200:
            raise HTTPException(400, "Name a session as <kind>:<id>")
        group = value.get("reviewer_group")
        if group is not None and (
            not isinstance(group, str) or not group.strip() or len(group) > 200
        ):
            raise HTTPException(400, "reviewer_group must be an exact reviewer-group identity")
        audio = value.get("include_audio", True)
        if type(audio) is not bool:
            raise HTTPException(400, "include_audio must be true or false")
        return key, group, audio

    @router.post("/api/owner/station/publications/prepare")
    async def owner_publication_prepare(request: Request):
        """The unapproved editorial decision for one session's exact projection. Writes nothing."""
        from .station_publication import PublicationError, prepare

        key, group, audio = publication_request(await body(request))
        try:
            return await asyncio.to_thread(
                prepare, service(), key, reviewer_group=group, include_audio=audio
            )
        except PublicationError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.post("/api/owner/station/publications")
    async def owner_publication(request: Request):
        """Write an editorial publication under an approved decision (`telar/station-publication/v1`)."""
        from datetime import UTC, datetime

        from .station_package import slug
        from .station_publication import PublicationError, build, producer

        # A decision carries its scope (every record and sound digest), so allow more than 16 KiB.
        value = await body(request, limit=1024 * 1024)
        key, group, audio = publication_request(value)
        decision = value.get("decision")
        if not isinstance(decision, dict):
            raise HTTPException(400, "An editorial publication needs its approved decision")
        svc = service()
        root = svc.root / "publications"
        root.mkdir(parents=True, exist_ok=True)
        from uuid import uuid4

        name = f"{slug(key)}-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}-{uuid4().hex}"
        ident = identity()
        try:
            manifest = await asyncio.to_thread(
                build,
                svc,
                key,
                root / name,
                decision=decision,
                reviewer_group=group,
                include_audio=audio,
                workspace=workspace_context.public() if workspace_context is not None else None,
                producer_value=producer(ident["source_version"], ident["source_sha256"]),
            )
        except PublicationError as exc:
            raise HTTPException(409, str(exc)) from exc
        return {
            "name": name,
            "counts": manifest["counts"],
            "files": len(manifest["files"]),
            "note": "Written inside Khipu's Station state; copy it with scripts/export_station_publication.py.",
        }

    @router.get("/api/owner/station/publications")
    def owner_publications():
        from .station_publication import PublicationError, verify_publication

        root = service().root / "publications"
        rows = []
        for directory in sorted(root.iterdir() if root.is_dir() else [], reverse=True):
            if not directory.is_dir() or directory.name.startswith("."):
                continue
            try:
                manifest = verify_publication(directory)
                rows.append(
                    {
                        "name": directory.name,
                        "state": "verified",
                        "session": manifest["session"],
                        "created_at": manifest["created_at"],
                        "counts": manifest["counts"],
                    }
                )
            except (PublicationError, OSError, ValueError, KeyError) as exc:
                rows.append({"name": directory.name, "state": "invalid", "reason": str(exc)[:200]})
        return {"publications": rows}

    def auditum_owner(request):
        from .operation_policy import agent_of, require_local

        require_local(request)
        if not _same_origin(request) or agent_of(request) is not None:
            raise HTTPException(403, "Local owner and same origin required")
        svc = service()
        if workspace_context is not None and (
            workspace_context.paths["akousmata"] != svc.workspace / "akousmata"
            or workspace_context.paths["station"] != svc.workspace / "station"
        ):
            raise HTTPException(409, "Active workspace mismatch")
        return svc

    def _auditum_stream(payload: bytes, *, media_type: str, headers: dict[str, str]):
        from fastapi.responses import StreamingResponse

        def chunks():
            chunk_size = 1024 * 1024
            for offset in range(0, len(payload), chunk_size):
                yield payload[offset : offset + chunk_size]

        return StreamingResponse(
            chunks(),
            media_type=media_type,
            headers={"Content-Length": str(len(payload)), **headers},
        )

    def _auditum_binary_headers(result: dict, filename: str) -> dict[str, str]:
        return {
            "Content-Length": str(result["archive_bytes"]),
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "X-Auditum-Genesis-Id": result["genesis_id"],
            "X-Auditum-Archive-Sha256": result["archive_sha256"],
            "X-Auditum-Audience": result["audience"],
            "X-Auditum-Projection": result["projection"],
            "X-Auditum-Verified": "true" if result["verified"] else "false",
        }

    @router.post("/api/owner/station/auditum/export")
    async def owner_auditum_export(request: Request):
        from .auditum_station import create_export
        from .station_package import slug

        svc = auditum_owner(request)
        options = await body(request, limit=256 * 1024)
        response_format = options.pop("format", "metadata")
        if response_format not in ("metadata", "binary"):
            raise HTTPException(400, "Expected metadata or binary")
        result, export_name = await asyncio.to_thread(
            create_export, svc, options, persist=response_format == "metadata"
        )
        akousma_id = result["akousma_id"]
        if response_format == "binary":
            payload = result["bytes"] or b""
            filename = f"{slug(akousma_id)}.auditum"
            return _auditum_stream(
                payload,
                media_type="application/vnd.auditum+zip",
                headers=_auditum_binary_headers(result, filename),
            )
        return {
            "contract": result["contract"],
            "name": export_name,
            "akousma_id": result["akousma_id"],
            "genesis_id": result["genesis_id"],
            "head_ids": result["head_ids"],
            "profiles": result["profiles"],
            "projection": result["projection"],
            "audience": result["audience"],
            "audio_included": result["audio_included"],
            "media": result["media"],
            "audio_refusal_reason": result["audio_refusal_reason"],
            "research_sample": result["research_sample"],
            "lineage_attestation_count": result["lineage_attestation_count"],
            "archive_sha256": result["archive_sha256"],
            "archive_bytes": result["archive_bytes"],
            "verified": result["verified"],
            "download_url": f"/api/owner/station/auditum/{export_name}",
        }

    @router.api_route(
        "/api/owner/station/auditum/records/{akousma_id}",
        methods=["GET", "HEAD"],
    )
    async def owner_auditum_record_fast_path(
        request: Request,
        akousma_id: str,
        audience: str = "editorial",
        projection: str = "redacted",
        include_audio: bool = True,
        require_audio_release: bool = False,
    ):
        from fastapi.responses import Response

        from .auditum_station import create_export
        from .station_package import slug

        svc = auditum_owner(request)
        options = {
            "akousma_id": akousma_id,
            "audience": audience,
            "projection": projection,
            "include_audio": include_audio,
            "require_audio_release": require_audio_release,
        }
        result, _ = await asyncio.to_thread(create_export, svc, options, persist=False)
        headers = _auditum_binary_headers(result, f"{slug(result['akousma_id'])}.auditum")
        if request.method == "HEAD":
            return Response(media_type="application/vnd.auditum+zip", headers=headers)
        return _auditum_stream(
            result["bytes"] or b"",
            media_type="application/vnd.auditum+zip",
            headers=headers,
        )

    @router.post("/api/owner/station/auditum/session-weave")
    async def owner_auditum_session_weave(request: Request):
        from .auditum_station import create_session_weave
        from .station_package import slug

        svc = auditum_owner(request)
        options = await body(request, limit=1024 * 1024)
        response_format = options.pop("format", "metadata")
        if response_format not in ("metadata", "collection"):
            raise HTTPException(400, "Expected metadata or collection")
        result = await asyncio.to_thread(create_session_weave, svc, options)
        if response_format == "collection":
            payload = json.dumps(
                result["collection"],
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
            ).encode("utf-8")
            filename = f"{slug(result['session_id'])}.auditum-collection.json"
            return _auditum_stream(
                payload,
                media_type="application/json",
                headers={
                    "Content-Disposition": f'attachment; filename="{filename}"',
                    "Cache-Control": "no-store",
                    "X-Content-Type-Options": "nosniff",
                    "X-Auditum-Collection-Schema": "auditum.collection/1",
                    "X-Auditum-Audience": result["audience"],
                    "X-Auditum-Projection": result["projection"],
                },
            )
        return result

    @router.post("/api/owner/station/auditum/germ-handoff")
    async def owner_auditum_germ_handoff(request: Request):
        from .auditum_station import send_to_germ
        from .compatibility import workspace_headers
        from .owner_binding import germ_binding

        svc = auditum_owner(request)
        options = await body(request, limit=1024 * 1024)
        body_token = options.pop("germ_token", None)
        header_token = request.headers.get("x-germ-authorization")
        germ_token = header_token if header_token is not None else body_token
        if workspace_context is not None:
            forwarded_workspace = workspace_headers(
                workspace_context.id,
                workspace_context.generation,
                germ_binding(workspace_context),
                include_legacy=False,
            )
            for name, expected in forwarded_workspace.items():
                for prefix in ("X-Khipu-", "X-Telar-", "X-Centaur-"):
                    values = request.headers.getlist(prefix + name.removeprefix("X-Khipu-"))
                    if any(value != expected for value in values):
                        raise HTTPException(409, "GERM workspace binding mismatch")
        else:
            forwarded_workspace = {
                name: request.headers[name]
                for name in ("X-Khipu-Workspace", "X-Khipu-Generation", "X-Khipu-Binding")
                if name in request.headers
            }
        return await asyncio.to_thread(
            send_to_germ,
            svc,
            options,
            germ_token=germ_token,
            workspace_headers=forwarded_workspace,
        )

    @router.api_route("/api/owner/station/auditum/{name}", methods=["GET", "HEAD"])
    def owner_auditum_file(request: Request, name: str):
        from contextlib import ExitStack

        from fastapi.responses import Response, StreamingResponse
        from starlette.background import BackgroundTask

        from .auditum_station import admitted_download

        with ExitStack() as stack:
            handle, size = stack.enter_context(admitted_download(auditum_owner(request), name))
            headers = {
                "Content-Length": str(size),
                "Content-Disposition": f'attachment; filename="{name}"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            }
            if request.method == "HEAD":
                return Response(media_type="application/vnd.auditum+zip", headers=headers)

            def chunks():
                try:
                    remaining = size
                    while remaining and (chunk := handle.read(min(1024 * 1024, remaining))):
                        remaining -= len(chunk)
                        yield chunk
                finally:
                    opened.close()

            opened = stack.pop_all()
            return StreamingResponse(
                chunks(),
                media_type="application/vnd.auditum+zip",
                headers=headers,
                background=BackgroundTask(opened.close),
            )

    @router.post("/api/owner/station/journal/reset")
    async def reset(request: Request):
        value = await body(request)

        def _reset():
            svc = service()
            with svc.projector.lock:
                if value.get("expected_epoch") != svc.journal.epoch:
                    raise HTTPException(
                        409, "The journal changed since it was read; reload before resetting"
                    )
                epoch = svc.journal.reset()
                svc.projector.first_pass = True
                svc.projector.owner_at = 0
            return {
                "epoch": epoch,
                "note": "Events and marks cleared; record numbers are kept and never reused.",
            }

        return await asyncio.to_thread(_reset)

    def start():
        try:
            service().projector.start()
        except HTTPException:
            pass  # no local storage: nothing to project, and the routes say so

    def stop():
        if "service" in holder:
            holder["service"].projector.stop()

    router.add_event_handler("startup", start)
    router.add_event_handler("shutdown", stop)
    router.station_service = service
    return router
