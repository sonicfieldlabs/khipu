"""App-owned, bounded discovery runs. Audio and Auditum stay with their owners."""

from __future__ import annotations

import asyncio
import hashlib
import json
import random
import re
import shutil
import subprocess
import tempfile
import threading
import wave
from contextlib import contextmanager, nullcontext
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from . import discovery_sources as sources
from . import modulation as mod
from . import sqlite_util
from .acoustics import Aperture
from .discovery_fetch import PublicFetcher, SourceHTTPError, public_url
from .library_pages import library_inventory
from .listening import Selection
from .owners import checked_origin
from .source_inputs import owner_request
from .transport import bind_worker
from .windows import WindowMode, choose_window, effective_seconds, range_modulation


def now():
    return datetime.now(UTC).isoformat()


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()


def window_request(run):
    options = run["options"]
    policy = WindowMode.model_validate(options["window"]) if options.get("window") else None
    seconds = choose_window(policy, options.get("seconds", 10.0), str(run["completed"]))
    if policy and policy.mode == "range":
        rack = range_modulation(policy, None, discovery=True)
        engine = mod.Engine(rack, steps_per_cycle=1)
        resolved, _, skipped = engine.apply_discovery(
            options, engine.sample(0, run["completed"], 0)
        )
        if skipped:
            raise ValueError("Discovery window range could not be resolved")
        seconds = min(policy.maximum, max(policy.minimum, resolved["seconds"]))
    return dict(
        seconds=effective_seconds(seconds),
        window_bounds=[policy.minimum, policy.maximum]
        if policy and policy.mode != "fixed"
        else None,
    )


class DiscoveryOptions(BaseModel):
    aperture: Aperture | None = None
    window: WindowMode | None = None
    window_modulation: mod.Modulation | None = None
    seconds: float = Field(default=10.0, ge=1, le=60)
    model_config = ConfigDict(extra="forbid", strict=True)
    count: int = Field(default=5, ge=1, le=20)
    direction: str = Field(default="", max_length=1000)
    context: str = Field(default="", max_length=2000)
    memory: bool = True
    sound: bool = True
    acoustic: bool = False
    # Deprecated: never read. Kept so stored plans and presets that carry it still validate.
    wiki: bool = False
    web: bool = True
    auto_listen: bool = False
    catalogs: list[Literal["archive", "commons", "radio", "open_mics", "web"]] = Field(
        default_factory=lambda: ["archive", "commons"], max_length=5
    )
    links: list[str] = Field(default_factory=list, max_length=8)
    streams: list[str] = Field(default_factory=list, max_length=8)
    seed_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_:-]{1,100}$")
    provider_id: str = Field(default="local_structured", max_length=100)
    model_id: str | None = Field(default=None, max_length=300)
    listening_model: str | None = Field(default=None, max_length=256)
    route_preset: str = Field(default="basic", max_length=80)
    listening_mode: str | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def window_rack(self):
        expected = (
            range_modulation(self.window, None, discovery=True)
            if self.window and self.window.mode == "range"
            else None
        )
        if self.window_modulation is not None and self.window_modulation != expected:
            raise ValueError("Discovery window rack must match its range policy")
        self.window_modulation = expected
        return self

    @field_validator("links", "streams")
    @classmethod
    def links_public(cls, values):
        return list(dict.fromkeys(public_url(v) for v in values))


class DiscoveryService:
    def __init__(self, path, origins, listen, fetcher=None, situated=None, coordinator=None):
        self.path = Path(path)
        self.path.mkdir(parents=True, exist_ok=True)
        self.origins, self.listen = origins, listen
        self.situated = situated
        self.coordinator = coordinator
        self.meters = {}
        self.fetcher = fetcher or PublicFetcher()
        self.lock = threading.RLock()
        self.cancel = threading.Event()
        self.pause = threading.Event()
        self.thread = None
        self.active = None
        self.manual_busy = False
        self.guard = None
        with self.db() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, updated TEXT, payload TEXT)"
            )
            # Never replay an inference/import whose outcome might already be saved.
            for rid, payload in db.execute("SELECT id, payload FROM runs"):
                run = json.loads(payload)
                uncertain = False
                for row in run["candidates"]:
                    if row["state"] == "listening":
                        row.update(
                            state="needs_review",
                            error="Service restarted during listening. Check Memory before starting another listening.",
                        )
                        uncertain = True
                if uncertain:
                    db.execute("UPDATE runs SET payload=? WHERE id=?", (json.dumps(run), rid))
                if run["status"] in {"running", "pausing", "paused", "stopping"}:
                    run.update(
                        status="interrupted",
                        stage="The local service restarted. Start a new exploration; completed sounds remain available.",
                    )
                    db.execute("UPDATE runs SET payload=? WHERE id=?", (json.dumps(run), rid))

    @contextmanager
    def db(self):
        connection = sqlite_util.connect(
            self.path / "discovery.sqlite3", timeout=10, isolation_level=""
        )
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def call(self, owner, path, data=None, **kwargs):
        if owner not in self.origins:
            raise HTTPException(503, f"Connect {owner} to use Discovery")
        return owner_request(
            self.origins[owner],
            path,
            data=json.dumps(data).encode() if data is not None else None,
            **kwargs,
        )

    def save(self, run):
        with self.lock, self.db() as db:
            run["updated_at"] = now()
            db.execute(
                "INSERT OR REPLACE INTO runs VALUES (?, ?, ?)",
                (run["id"], run["updated_at"], json.dumps(run)),
            )

    def history_get(self, rid):
        from .history_graph import encoded, revision, stored_file

        with self.lock:
            if self.active and self.active["id"] == rid:
                revision(self.active)
                return json.loads(encoded(self.active))
            return stored_file(self.path / "discovery.sqlite3", "runs", rid)

    def get(self, rid):
        with self.lock:
            if self.active and self.active["id"] == rid:
                return deepcopy(self.active)
            with sqlite_util.readonly(self.path / "discovery.sqlite3") as db:
                row = db.execute("SELECT payload FROM runs WHERE id=?", (rid,)).fetchone()
            if not row:
                raise HTTPException(404, "Discovery exploration not found")
            return json.loads(row[0])

    def index(self, *, limit=None, text="", kind="all"):
        from .execution_index import read_index

        with sqlite_util.readonly(self.path / "discovery.sqlite3") as db:
            return read_index(
                db,
                "SELECT id,'discovery' AS kind,coalesce(nullif(json_extract(payload,'$.options.direction'),''),'Discovery exploration') AS title,json_extract(payload,'$.status') AS status,json_extract(payload,'$.created_at') AS created_at,json_extract(payload,'$.completed') AS count FROM runs",
                limit=limit,
                text=text,
                kind=kind,
            )

    def state(self):
        with sqlite_util.readonly(self.path / "discovery.sqlite3") as db:
            rows = [
                json.loads(row[0])
                for row in db.execute("SELECT payload FROM runs ORDER BY updated DESC LIMIT 30")
            ]
            return {
                "runs": [
                    {
                        k: r[k]
                        for k in (
                            "id",
                            "created_at",
                            "updated_at",
                            "status",
                            "stage",
                            "completed",
                            "options",
                        )
                    }
                    | {"found": len(r["candidates"])}
                    for r in rows
                ],
                "current": deepcopy(self.active) if self.active else (rows[0] if rows else None),
            }

    def note(self, run, message, **data):
        with self.lock:
            run["stage"] = message
            run["history"].append({"at": now(), "message": message, **data})
            run["history"] = run["history"][-160:]
            self.save(run)

    def checkpoint(self, run):
        from .transport import checkpoint

        checkpoint()
        if self.guard:
            self.guard(None)
        meter = self.meters.get(run["id"])
        if meter:
            meter.check()
            run["budget"] = meter.snapshot()
        if self.cancel.is_set():
            raise InterruptedError()
        if self.pause.is_set():
            with self.lock:
                run["status"] = "paused"
                self.note(run, "Paused. Resume to continue from this point.")
            while self.pause.is_set():
                if meter:
                    meter.check()
                if self.cancel.wait(0.2):
                    raise InterruptedError()
            with self.lock:
                run["status"] = "running"
                self.save(run)

    def start(self, options, *, policy=None, guard=None, parent_id=None):
        with self.lock, self.coordinator.lock if self.coordinator else nullcontext():
            if self.manual_busy or self.thread and self.thread.is_alive():
                raise HTTPException(409, "Stop the current exploration before starting another")
            if self.coordinator and (
                self.coordinator.reserved_by
                or any(t.is_alive() for t in self.coordinator.threads.values())
            ):
                raise HTTPException(
                    409,
                    "An execution already owns the station. Add Discovery to its Swarm configuration or wait for it to finish.",
                )
            self.cancel.clear()
            self.pause.clear()
            self.guard = guard
            run = dict(
                id=uuid4().hex,
                created_at=now(),
                updated_at=now(),
                parent_id=parent_id,
                status="running",
                stage="Choosing a starting reference",
                options=options.model_dump(),
                seeds=[],
                candidates=[],
                history=[],
                completed=0,
                searches=0,
                current_id=None,
                seen_queries=[],
                visited_links=[],
                cooled_hosts=[],
            )
            if self.situated:
                from .operations import Budget

                run["reasoning_settings"] = deepcopy(policy) if policy else self.situated.policy()
                self.meters[run["id"]] = Budget(run["reasoning_settings"].get("boundaries"))
                territory = self.meters[run["id"]].limits.scope
                if territory != "discovery":
                    run["options"].update(web=False, links=[], streams=[])
                if territory == "source":
                    run["options"]["count"] = 1
                # One configuration source governs the model; source-search
                # Memory/Sound/Web toggles can narrow its context further.
                if run["reasoning_settings"]["enabled"]:
                    run["options"].update(
                        provider_id=run["reasoning_settings"]["provider_id"],
                        model_id=run["reasoning_settings"]["model_id"],
                    )
                else:
                    run["options"]["provider_id"] = "local_structured"
            if self.coordinator:
                self.coordinator.reserved_by = "discovery-" + run["id"]
            self.active = run
            self.save(run)
            self.thread = threading.Thread(
                target=bind_worker(self.work), args=(run,), daemon=True, name="listening-discovery"
            )
            self.thread.start()
            return deepcopy(run)

    def control(self, rid, action):
        with self.lock:
            run = self.active
            if not run or run["id"] != rid or not self.thread or not self.thread.is_alive():
                raise HTTPException(409, "This exploration is no longer running")
            if action == "pause":
                self.pause.set()
                run["status"] = "pausing"
                self.note(
                    run,
                    "Pausing after the current action. An active listening may finish saving.",
                )
            elif action == "resume":
                self.pause.clear()
                run["status"] = "running"
            elif action == "stop":
                self.cancel.set()
                self.pause.clear()
                run["status"] = "stopping"
                self.note(run, "Stopping. An active owner listening may finish saving.")
            self.save(run)
            return deepcopy(run)

    def close(self):
        self.cancel.set()
        self.pause.clear()

    def seed(self, run):
        o = run["options"]
        if not o["memory"]:
            return
        cards = self.call("akousmata", "/api/records?app_filter=oida&accountable=true&limit=60")[
            "records"
        ]
        if o["seed_id"]:
            cards = [{"akousma_id": o["seed_id"]}]
        else:
            random.shuffle(cards)
        for card in cards:
            self.checkpoint(run)
            rid = card["akousma_id"]
            value = self.call("akousmata", "/api/records/" + rid, response_limit=16 * 1024 * 1024)
            record = value["record"]
            covenants = [record.get("covenant") or {}]
            for entry in record.get("listening", {}).values():
                if isinstance(entry, dict):
                    payload = entry.get("payload") or {}
                    if isinstance(payload, dict):
                        covenants.append(
                            (payload.get("listening_context") or {}).get("covenant") or {}
                        )
            if (
                not record.get("auditum")
                or record.get("provenance", {}).get("consent_status") == "restricted"
                or any(
                    c.get(k)
                    for c in covenants
                    for k in ("withheld", "rules_applied", "commitments")
                )
            ):
                continue
            run["seeds"] = [
                {
                    "record_id": rid,
                    "sha256": digest(record),
                    "summary": str(record.get("summary") or "")[:2200],
                    "tags": card.get("tags") or value.get("card", {}).get("tags") or [],
                }
            ]
            self.note(run, "Starting from a retained listening reference", record_id=rid)
            return
        self.note(
            run,
            "No eligible memory reference; starting from your direction or a public soundscape search",
        )

    def admit(self, run, operation):
        self.checkpoint(run)
        if self.guard:
            self.guard(operation)
        meter = self.meters.get(run["id"])
        if meter:
            meter.admit(operation)
            run["budget"] = meter.snapshot()
            self.save(run)

    def query(self, run):
        o = run["options"]
        heard = (
            [
                dict(title=c["title"], summary=c["listening"]["summary"])
                for c in run["candidates"]
                if c.get("listening")
            ]
            if o["sound"]
            else []
        )
        found = [
            {k: c.get(k) for k in ("title", "tags", "year", "description")}
            for c in run["candidates"]
            if c.get("state") != "discarded"
        ][-5:]
        ctx = dict(
            direction=o["direction"],
            context=o["context"],
            memories=run["seeds"] if o["memory"] else [],
            heard=heard[-3:],
            found=found,
            previous_queries=run["seen_queries"][-8:],
        )
        if not o["memory"] and not run["seen_queries"] and not o["direction"] and not o["context"]:
            return random.choice(
                [
                    "field recording",
                    "percussion",
                    "birdsong",
                    "underwater",
                    "soundscape",
                    "experimental music",
                    "rain",
                    "city",
                    "forest",
                    "radio",
                ]
            )
        if o["provider_id"] != "local_structured":
            from .external_access import remote_text, text_locality

            locality = text_locality(o["provider_id"], lambda path: self.call("oida", path))
            if remote_text(o["provider_id"], o.get("model_id"), locality):
                raise HTTPException(403, "Discovery has no external evidence grant")
            # Provider settings decide whether the requested model is enabled.
            self.admit(run, "discovery planning")
            plan = self.call(
                "oida",
                "/reasoning/workspace/discovery/plan",
                {
                    "provider_id": o["provider_id"],
                    "model_id": o["model_id"],
                    "context": json.dumps(ctx, ensure_ascii=False)[:18000],
                },
                timeout=110,
            )
            self.note(
                run,
                plan["reason"],
                provider_id=plan["provider_id"],
                model_id=plan["model_id"],
            )
            for query in plan["queries"]:
                if query not in run["seen_queries"]:
                    return query
        # Honest metadata expansion when no reasoning model is selected.
        seeds = run["seeds"] if o["memory"] else []
        phrases = [o["direction"], o["context"]]
        phrases.extend(h["summary"] for h in heard[-2:])
        phrases.extend(t for seed in seeds for t in seed["tags"])
        phrases.extend(t for c in found for t in (c.get("tags") or []))
        phrases.extend(s["summary"] for s in seeds)
        phrases.extend(
            [
                "field recording",
                "soundscape",
                "experimental music",
                "environmental sounds",
            ]
        )
        for phrase in phrases:
            words = [
                w
                for w in re.findall(r"[\w-]+", phrase)
                if len(w) > 2
                and w.lower()
                not in {
                    "the",
                    "and",
                    "with",
                    "from",
                    "that",
                    "this",
                    "there",
                    "sound",
                    "audio",
                    "heard",
                }
            ]
            q = " ".join(words[:5])[:180]
            if q and q not in run["seen_queries"]:
                return q
        return None

    def add(self, run, rows, *, query, parent=None, depth=0):
        with self.lock:
            for row in rows:
                identity = row.get("library_key") or row.get("audio_url") or row["page_url"]
                cid = hashlib.sha256(identity.encode()).hexdigest()[:24]
                if any(c["id"] == cid for c in run["candidates"]) or len(run["candidates"]) >= 80:
                    continue
                if (
                    not run["options"]["auto_listen"]
                    and (row.get("audio_url") or row.get("library_key"))
                    and sum(
                        bool(c.get("audio_url") or c.get("library_key")) for c in run["candidates"]
                    )
                    >= run["options"]["count"]
                ):
                    continue
                cooled = row.get("audio_url") and urlsplit(row["audio_url"]).hostname in run.get(
                    "cooled_hosts", []
                )
                run["candidates"].append(
                    {
                        **row,
                        "id": cid,
                        "state": "deferred" if cooled else "found",
                        "found_at": now(),
                        "query": query,
                        "parent_id": parent,
                        "depth": depth,
                    }
                )
            self.save(run)

    def search(self, run, query):
        self.admit(run, "source search")
        o = run["options"]
        parent = run["current_id"]
        if o.get("acoustic") and o["sound"]:
            try:
                value = self.call(
                    "akousmata",
                    "/api/acoustic/query",
                    {
                        "text": query[:500],
                        "scope": "library",
                        "limit": min(30, o["count"] + 8),
                        "include_generated": False,
                    },
                    timeout=330,
                )
                self.admit(run, "acoustic retrieval result")
                self.add(
                    run,
                    [
                        dict(
                            title=r["title"],
                            description="Indexed sonic resemblance; not a new listening",
                            provider="Local CLAP",
                            library_key=r["library_key"],
                            sound_id=r.get("sound_id"),
                            page_url=None,
                            audio_url=None,
                            tags=[],
                            basis=r["basis"],
                            acoustic_evidence=dict(
                                score=r["score"], space=r["space"], segment=r["segment"]
                            ),
                            license="See original library provenance",
                        )
                        for r in value["results"]
                        if r.get("library_key")
                    ],
                    query=query,
                    parent=parent,
                )
                self.note(
                    run, "Queried local acoustic memory", query=query, found=len(value["results"])
                )
            except InterruptedError:
                raise
            except Exception as exc:
                self.note(
                    run,
                    "Acoustic retrieval unavailable; existing discovery continues",
                    detail=error_text(exc),
                )
        if not o["web"]:
            rows = library_inventory(
                lambda path: self.call("germ", path, response_limit=8 * 1024 * 1024),
                owner=getattr(self, "origins", {}).get("germ"),
            )["items"]
            terms = set(query.lower().split())
            if not o["memory"] and not run["candidates"]:
                random.shuffle(rows)
            rows.sort(
                key=lambda r: (
                    -len(
                        terms
                        & set((r["title"] + " " + " ".join(r.get("tags") or [])).lower().split())
                    )
                )
            )
            self.add(
                run,
                [
                    dict(
                        title=r["title"],
                        description="Existing audio in the shared library",
                        provider="Library",
                        library_key=r["key"],
                        sound_id=r["sound_id"],
                        page_url=None,
                        audio_url=None,
                        tags=r.get("tags") or [],
                        basis="Library metadata; not newly listened to",
                        license="See original library provenance",
                    )
                    for r in rows[: o["count"] + 8]
                ],
                query=query,
                parent=parent,
            )
            return
        # Each retrieval is bounded and cancellable. One failed catalogue does not
        # hide usable results from the other enabled locations.
        adapters = {
            "archive": sources.archive_search,
            "commons": sources.commons_search,
            "radio": sources.radio_search,
            "open_mics": sources.open_mics_search,
        }
        for name in o["catalogs"]:
            self.checkpoint(run)
            try:
                if name == "web":
                    results = self.call(
                        "oida",
                        "/reasoning/workspace/discovery/search",
                        {
                            "kind": "web",
                            "query": (query + " audio recordings stream")[:240],
                        },
                    )["sources"]
                    rows = [
                        sources.candidate(
                            title=r["title"],
                            page_url=r["url"],
                            provider="Web search",
                            description=r.get("text"),
                        )
                        for r in results
                    ]
                else:
                    rows = adapters[name](self.fetcher, query, self.cancel)
                if not o["memory"] and not run["candidates"]:
                    random.shuffle(rows)
                self.add(run, rows, query=query, parent=parent)
                self.note(
                    run,
                    f"Searched {name.replace('_', ' ')}",
                    query=query,
                    found=len(rows),
                )
            except InterruptedError:
                raise
            except Exception as exc:
                self.note(
                    run,
                    f"{name.replace('_', ' ')} search unavailable",
                    detail=error_text(exc),
                    query=query,
                )

    def resolve(self, run, row):
        if row.get("audio_url") or row.get("library_key"):
            return
        if row.get("depth", 0) >= 3 or row["page_url"] in run["visited_links"]:
            row["state"] = "page_only"
            return
        run["visited_links"].append(row["page_url"])
        rows, links = sources.inspect_link(self.fetcher, row["page_url"], self.cancel)
        self.add(run, rows, query=row["query"], parent=row["id"], depth=row["depth"] + 1)
        self.add(
            run,
            [
                sources.candidate(
                    title=link["title"] or link["url"],
                    page_url=link["url"],
                    provider=row["provider"],
                )
                for link in links
            ],
            query=row["query"],
            parent=row["id"],
            depth=row["depth"] + 1,
        )
        row["state"] = "page_only"
        self.save(run)

    def import_sound(self, run, row):
        if row.get("library_key"):
            return row["library_key"]
        if not row.get("audio_url"):
            raise HTTPException(422, "Open or explore this source page to find a playable sound")
        requested_seconds = window_request(run)["seconds"]
        # A cached ten-second derivative cannot satisfy a later thirty-second request.
        excerpt_identity = digest(dict(seconds=requested_seconds, decoder="44100-stereo-pcm16-v1"))[
            :12
        ]
        sid = (
            "discovery_"
            + row["id"]
            + "_"
            + excerpt_identity
            + ("_" + run["id"][:8] if row.get("stream") else "")
        )
        existing = library_inventory(
            lambda path: self.call("germ", path, response_limit=8 * 1024 * 1024),
            owner=getattr(self, "origins", {}).get("germ"),
        )["items"]
        for sound in existing:
            if sound["sound_id"] == sid:
                row.update(library_key=sound["key"], sound_id=sid, state="imported")
                self.save(run)
                return sound["key"]
        if urlsplit(row["audio_url"]).hostname in run.get("cooled_hosts", []):
            raise ValueError(
                "This audio host is rate limited; try a later exploration or another location"
            )
        self.note(run, "Capturing a bounded audio excerpt", candidate_id=row["id"])
        try:
            result = self.fetcher.get(
                row["audio_url"],
                limit=8 * 1024 * 1024,
                cancel=self.cancel,
                stream_seconds=min(60, window_request(run)["seconds"] + 5),
            )
        except SourceHTTPError as exc:
            if exc.status == 429:
                run.setdefault("cooled_hosts", []).append(exc.host)
                for candidate in run["candidates"]:
                    if (
                        candidate.get("audio_url")
                        and urlsplit(candidate["audio_url"]).hostname == exc.host
                        and candidate["state"] == "found"
                    ):
                        candidate.update(
                            state="deferred",
                            error="Audio host rate limited; skipped for this exploration",
                        )
                self.note(
                    run,
                    "Audio host is rate limited; continuing with other locations",
                    host=exc.host,
                )
            raise
        # Decode bytes only. ffmpeg has no network protocols, playlists, or file
        # traversal; a source page cannot make the decoder contact another host.
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise HTTPException(503, "Install ffmpeg on the Mac to capture Discovery excerpts")
        formats = {
            ".mp3": "mp3",
            ".wav": "wav",
            ".flac": "flac",
            ".ogg": "ogg",
            ".oga": "ogg",
            ".opus": "ogg",
            ".aac": "aac",
            ".m4a": "mov",
            ".aiff": "aiff",
            ".aif": "aiff",
            ".webm": "matroska",
        }
        suffix = Path(urlsplit(result.url).path).suffix.lower()
        fmt = formats.get(suffix)
        data = result.data
        if data.startswith(b"OggS"):
            fmt = "ogg"
        elif data.startswith(b"RIFF"):
            fmt = "wav"
        elif data.startswith(b"fLaC"):
            fmt = "flac"
        elif data.startswith(b"ID3"):
            fmt = "mp3"
        elif data[4:8] == b"ftyp":
            fmt = "mov"
        elif len(data) > 1 and data[0] == 255 and data[1] & 0xE0 == 0xE0:
            fmt = "aac" if data[1] & 0xF6 == 0xF0 else "mp3"
        if fmt is None:
            raise ValueError(
                "No supported direct audio stream was found; HLS and playlists need a direct audio link"
            )
        with tempfile.TemporaryDirectory(prefix="discovery-", dir=self.path) as folder:
            original, preview = Path(folder) / "source", Path(folder) / "excerpt.wav"
            original.write_bytes(data)
            proc = subprocess.run(
                [
                    ffmpeg,
                    "-nostdin",
                    "-v",
                    "error",
                    "-protocol_whitelist",
                    "file,pipe",
                    "-format_whitelist",
                    fmt,
                    "-f",
                    fmt,
                    "-i",
                    str(original),
                    "-t",
                    str(window_request(run)["seconds"]),
                    "-map",
                    "0:a:0",
                    "-vn",
                    "-ac",
                    "2",
                    "-ar",
                    "44100",
                    "-c:a",
                    "pcm_s16le",
                    str(preview),
                ],
                capture_output=True,
                timeout=35,
            )
            if proc.returncode or not preview.exists():
                raise ValueError("The source could not be decoded as a direct audio excerpt")
            with wave.open(str(preview)) as wav:
                duration = wav.getnframes() / wav.getframerate()
            if duration < 0.1:
                raise ValueError("Source returned no usable audio")
            self.checkpoint(run)
            audio = preview.read_bytes()
            provenance = {
                "type": "discovery",
                "run_id": run["id"],
                "candidate_id": row["id"],
                "page_url": row["page_url"],
                "audio_url": row["audio_url"],
                "resolved_url": result.url,
                "captured_at": now(),
                "license": row["license"],
                "creator": row.get("creator"),
                "query": row["query"],
                "seed_records": [
                    {"record_id": s["record_id"], "sha256": s["sha256"]} for s in run["seeds"]
                ],
                "excerpt_seconds": duration,
                "retrieved_bytes_sha256": hashlib.sha256(data).hexdigest(),
                "excerpt_sha256": hashlib.sha256(audio).hexdigest(),
            }
            metadata = dict(
                provider="mock",
                model="public-audio-excerpt",
                source_type="discovery",
                source=provenance,
                prompt=row["title"],
                output_name=sid,
                duration=duration,
                tags=row.get("tags") or [],
                lineage={
                    "id": sid,
                    "source_type": "discovery",
                    "operation_params": {"discovery": provenance},
                },
            )
            boundary = "Discovery" + uuid4().hex
            body = (
                f'--{boundary}\r\nContent-Disposition: form-data; name="metadata"\r\n\r\n'.encode()
                + json.dumps(metadata).encode()
                + f'\r\n--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="excerpt.wav"\r\nContent-Type: audio/wav\r\n\r\n'.encode()
                + audio
                + f"\r\n--{boundary}--\r\n".encode()
            )
            owner_request(
                self.origins["germ"],
                "/audio/import",
                data=body,
                content_type="multipart/form-data; boundary=" + boundary,
                timeout=60,
            )
        # GERM keys are derived from the preserved canonical sound_id.
        key = hashlib.sha256(sid.encode()).hexdigest()
        self.call("germ", f"/library/audio/{key}/resolve")
        row.update(library_key=key, sound_id=sid, state="imported", provenance=provenance)
        self.save(run)
        return key

    def hear(self, run, row):
        self.checkpoint(run)
        key = self.import_sound(run, row)
        self.checkpoint(run)
        run["current_id"] = row["id"]
        row["state"] = "listening"
        self.note(
            run,
            "Listening through Oída and saving a new Auditum record",
            candidate_id=row["id"],
        )
        o = run["options"]
        model = o["listening_model"]
        if not model:
            options = self.call("oida", "/listening/options")
            model = next((m["id"] for m in options["models"] if m["available"]), None)
            preset = next(
                (p for p in options.get("route_presets", []) if p["id"] == o["route_preset"]),
                None,
            )
            if model is None and preset and preset.get("moss_passes"):
                raise HTTPException(
                    409, "No available audio model for automatic listening; choose one in Listening"
                )
        try:
            self.admit(run, "listening")
            result = self.listen(
                Selection(
                    kind="library",
                    ref=key,
                    label=row["title"][:256],
                    model_id=model,
                    route_preset=o["route_preset"],
                    aperture=o.get("aperture"),
                    **window_request(run),
                    listening_mode=o["listening_mode"],
                ),
                **(
                    {"operation_id": "discovery-" + run["id"] + "-" + row["id"]}
                    if self.situated
                    else {}
                ),
            )
        except Exception:
            row["state"] = "needs_review"
            self.save(run)
            raise

        row["window"] = {
            **window_request(run),
            "policy": o.get("window"),
            "candidate_index": run["completed"],
            "owner_admission": result.get("window"),
            "modulation": o.get("window_modulation"),
        }
        raw = result.get("result") or {}
        event = raw.get("listening_event") or raw.get("event") or {}
        memory = raw.get("memory") or event.get("memory") or {}
        rid = memory.get("akousma_id") or memory.get("record_id") or raw.get("akousma_id")
        # Current gateway returns auditum identity on event.akousma_id.
        rid = rid or event.get("akousma_id")
        row["listening"] = {
            "record_id": rid,
            "event_id": event.get("id"),
            "summary": str(
                (event.get("aggregate") or {}).get("short_summary") or raw.get("summary") or ""
            )[:6000],
            "selection": result.get("selection"),
            "at": now(),
        }
        if not rid:
            row["state"] = "needs_review"
            self.note(
                run,
                "Listening returned without a confirmed saved record; inspect before retrying",
                candidate_id=row["id"],
            )
            raise ValueError("No saved Auditum identity in the listening receipt")
        row["state"] = "listened"
        run["completed"] += 1
        self.note(run, "New listening stored in Memory", record_id=rid, candidate_id=row["id"])
        if self.situated and (
            run.get("reasoning_settings", {}).get("enabled")
            or run.get("reasoning_settings", {}).get("relistening", {}).get("enabled")
        ):
            policy = deepcopy(run["reasoning_settings"])
            if (o.get("window") or {}).get("mode") == "listener_decides":
                policy.setdefault("rules", {})["adaptive_windows"] = True
            policy["context"] = dict(
                sound=policy["context"]["sound"] and o["sound"],
                memories=policy["context"]["memories"] and o["memory"],
                web=policy["context"]["web"] and o["web"],
            )

            def branch(query):
                if run["searches"] >= min(30, o["count"] * 4) or query in run["seen_queries"]:
                    return None
                self.checkpoint(run)
                run["seen_queries"].append(query)
                run["searches"] += 1
                self.search(run, query)
                candidate = next(
                    (
                        c
                        for c in run["candidates"]
                        if c["state"] == "found" and (c.get("audio_url") or c.get("library_key"))
                    ),
                    None,
                )
                if not candidate:
                    return None
                key = self.import_sound(run, candidate)
                candidate["state"] = "branched"
                return Selection(
                    kind="library",
                    ref=key,
                    label=candidate["title"][:256],
                    model_id=model,
                    route_preset=o["route_preset"],
                    aperture=o.get("aperture"),
                    **window_request(run),
                )

            chain = self.situated.follow(
                rid,
                Selection(
                    kind="library",
                    ref=key,
                    label=row["title"][:256],
                    model_id=model,
                    route_preset=o["route_preset"],
                    aperture=o.get("aperture"),
                    seconds=row["window"]["seconds"],
                    window_bounds=row["window"]["window_bounds"],
                    listening_mode=o["listening_mode"],
                ),
                policy=policy,
                origin="discovery",
                parent_id=run["id"],
                checkpoint=lambda: self.checkpoint(run),
                branch=branch,
                budget=lambda: o["count"] - run["completed"],
                admission=lambda operation: self.admit(run, operation),
            )
            run["completed"] += max(0, len(chain.get("record_ids", [])) - 1)
            row["reasoning_chain_id"] = chain.get("id")
            self.note(
                run,
                "Situated listening path retained in History",
                chain_id=chain.get("id"),
                status=chain["status"],
            )
            if chain["status"] not in {"complete", "skipped"}:
                raise ValueError(chain.get("error") or "Reasoning path needs review")
            if chain.get("decisions") and chain["decisions"][-1]["action"] == "stop":
                run["reasoning_stopped"] = True

    def work(self, run):
        from .resources import operation_context

        def waiting(queued):
            run["waiting_for"] = "Shared listening hardware" if queued else None
            self.save(run)

        def checkpoint():
            self.checkpoint(run)

        checkpoint.paused = lambda: (
            self.pause.is_set() or (self.guard and getattr(self.guard, "paused", lambda: False)())
        )
        context = operation_context(checkpoint, waiting)
        context.__enter__()
        try:
            self.seed(run)
            o = run["options"]
            if o["web"]:
                for url in o["streams"]:
                    self.add(
                        run,
                        [
                            sources.candidate(
                                title=url,
                                page_url=url,
                                audio_url=url,
                                provider="Public stream",
                                stream=True,
                            )
                        ],
                        query="Supplied stream",
                    )
                for url in o["links"]:
                    self.add(
                        run,
                        [sources.candidate(title=url, page_url=url, provider="Supplied link")],
                        query="Supplied link",
                    )
            while run["searches"] < min(30, o["count"] * 4):
                self.checkpoint(run)
                if run.get("reasoning_stopped"):
                    break
                if (
                    not o["auto_listen"]
                    and sum(
                        bool(c.get("audio_url") or c.get("library_key")) for c in run["candidates"]
                    )
                    >= o["count"]
                ):
                    break
                pending = next(
                    (
                        c
                        for c in run["candidates"]
                        if c["state"] == "found"
                        and (o["auto_listen"] or not (c.get("audio_url") or c.get("library_key")))
                    ),
                    None,
                )
                if pending and (
                    o["auto_listen"]
                    or not pending.get("audio_url")
                    and not pending.get("library_key")
                ):
                    try:
                        self.resolve(run, pending)
                        if o["auto_listen"] and (
                            pending.get("audio_url") or pending.get("library_key")
                        ):
                            self.hear(run, pending)
                    except InterruptedError:
                        raise
                    except Exception as exc:
                        pending["state"] = (
                            "failed" if pending["state"] != "needs_review" else "needs_review"
                        )
                        pending["error"] = error_text(exc)
                        self.note(
                            run,
                            "Could not complete this candidate",
                            candidate_id=pending["id"],
                            detail=error_text(exc),
                        )
                        if pending["state"] == "needs_review":
                            raise
                    if run.get("reasoning_stopped"):
                        break
                    if o["auto_listen"] and run["completed"] >= o["count"]:
                        break
                    # A heard sound steers the next search before taking another candidate.
                    if pending.get("listening"):
                        query = self.query(run)
                        if query:
                            run["seen_queries"].append(query)
                            run["searches"] += 1
                            self.search(run, query)
                    continue
                found = sum(
                    bool(c.get("audio_url") or c.get("library_key"))
                    for c in run["candidates"]
                    if c["state"] != "discarded"
                )
                if not o["auto_listen"] and found >= o["count"]:
                    break
                query = self.query(run)
                if not query:
                    break
                run["seen_queries"].append(query)
                run["searches"] += 1
                self.note(run, "Searching for new sound sources", query=query)
                self.search(run, query)
            self.checkpoint(run)
            achieved = run.get("reasoning_stopped", False) or (
                run["completed"] >= o["count"]
                if o["auto_listen"]
                else sum(
                    bool(c.get("audio_url") or c.get("library_key")) for c in run["candidates"]
                )
                >= o["count"]
            )
            run["status"] = "complete" if achieved else "exhausted"
            self.note(
                run,
                "The situated listener chose to stop. Its decision is retained in History."
                if run.get("reasoning_stopped")
                else "Exploration finished. Review the discoveries or start another direction."
                if achieved
                else "Search budget reached before the requested sound count. Try another direction or search location.",
            )
        except InterruptedError as exc:
            run["status"] = "stopped"
            self.note(
                run,
                str(exc) or "Stopped. Discovered sources and completed listenings are saved.",
            )
        except Exception as exc:
            run["status"] = "failed"
            self.note(run, "Exploration paused by an error", detail=error_text(exc))
        finally:
            context.__exit__(None, None, None)
            meter = self.meters.pop(run["id"], None)
            if meter:
                run["budget"] = meter.snapshot()
            self.save(run)
            if self.coordinator:
                with self.coordinator.lock:
                    if self.coordinator.reserved_by == "discovery-" + run["id"]:
                        self.coordinator.reserved_by = None

    def candidate_action(self, rid, cid, action):
        with self.lock:
            if self.manual_busy or self.thread and self.thread.is_alive():
                raise HTTPException(
                    409, "Stop the exploration before changing individual candidates"
                )
            run = self.get(rid)
            row = next((c for c in run["candidates"] if c["id"] == cid), None)
            if not row:
                raise HTTPException(404, "Candidate not found")
            self.manual_busy = True
            self.cancel.clear()
            self.pause.clear()
            self.guard = None
        try:
            if action == "discard":
                row["state"] = "discarded"
            elif action == "restore":
                row["state"] = "found"
            elif action in {"import", "listen"}:
                if row["state"] == "discarded":
                    raise HTTPException(409, "Restore this candidate first")
                if action == "listen" and row["state"] in {"needs_review", "listening"}:
                    raise HTTPException(
                        409,
                        "Check Memory for the previous listening before starting a new exploration",
                    )
                if action == "listen" and not row.get("listening", {}).get("record_id"):
                    self.hear(run, row)
                elif action == "import":
                    self.import_sound(run, row)
            return run
        finally:
            with self.lock:
                if self.active and self.active["id"] == rid:
                    self.active = run
                self.save(run)
                self.manual_busy = False


def error_text(exc):
    return str(exc.detail if isinstance(exc, HTTPException) else exc)[:600] or type(exc).__name__


def build_router(origins, listen, situated=None, get_control=None):
    origins = {key: checked_origin(value) for key, value in origins.items()}
    router = APIRouter(prefix="/api/owner/discovery")
    service = None
    lock = threading.Lock()

    def get_service():
        nonlocal service
        with lock:
            if service is None:
                from .compatibility import environment_value

                root = environment_value("KHIPU_DISCOVERY_PATH")
                if not root:
                    from .state_paths import station_path

                    resolved = station_path("discovery")
                    root = str(resolved) if resolved else None
                if not root or not Path(root).is_absolute():
                    raise HTTPException(503, "Configure an absolute local Discovery storage path")
                service = DiscoveryService(
                    root,
                    origins,
                    listen,
                    situated=situated,
                )
            return service

    @router.get("/state")
    def state():
        return get_service().state()

    @router.get("/runs/{rid}")
    def run(rid: str):
        return get_service().get(rid)

    @router.post("/{action}")
    async def mutate(action: str, request: Request):
        origin = request.headers.get("origin")
        if origin and origin != str(request.base_url).rstrip("/"):
            raise HTTPException(403, "Discovery requires the same origin")
        raw = bytearray()
        try:
            async with asyncio.timeout(15):
                async for chunk in request.stream():
                    raw.extend(chunk)
                    if len(raw) > 20000:
                        raise HTTPException(413, "Discovery request is too large")
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError()
            if action != "start" and any(
                not isinstance(data.get(key), str)
                or not re.fullmatch(r"[a-f0-9]{24,32}", data[key])
                for key in (
                    ["run_id", "candidate_id"]
                    if action in {"discard", "restore", "import", "listen"}
                    else ["run_id"]
                )
            ):
                raise ValueError()
            if action == "start":
                options = DiscoveryOptions.model_validate(data)
                svc = get_service()
                if get_control:
                    try:
                        svc.coordinator = get_control()
                    except HTTPException:
                        svc.coordinator = (
                            None  # Discovery storage configured without Control storage.
                        )
                return await asyncio.to_thread(svc.start, options)
            svc = get_service()
            if action in {"pause", "resume", "stop"} and set(data) == {"run_id"}:
                return svc.control(data["run_id"], action)
            if action in {"discard", "restore", "import", "listen"} and set(data) == {
                "run_id",
                "candidate_id",
            }:
                return await asyncio.to_thread(
                    svc.candidate_action, data["run_id"], data["candidate_id"], action
                )
            raise HTTPException(400, "Unknown Discovery action or invalid arguments")
        except SourceHTTPError as exc:
            raise HTTPException(429 if exc.status == 429 else 502, str(exc)) from exc
        except (ValidationError, json.JSONDecodeError, TypeError) as exc:
            raise HTTPException(422, "Invalid Discovery settings or source link") from exc
        except ValueError as exc:
            raise HTTPException(
                422, str(exc) or "Invalid Discovery settings or source link"
            ) from exc
        except TimeoutError as exc:
            raise HTTPException(408, "Discovery request timed out") from exc

    def close():
        if service:
            service.close()

    router.get_service = get_service
    router.add_event_handler("shutdown", close)
    return router
