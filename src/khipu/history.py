"""Private, immutable cached signal-chain snapshots; owners stay authoritative."""

import asyncio
import hashlib
import json
import sqlite3
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request

from . import direct_memory
from .accounts import listening_accounts
from .library_pages import library_inventory
from .owners import checked_origin
from .source_inputs import owner_request
from .sqlite_util import revision as store_revision


class Lineage:
    """Index explicit links once per capture and traverse only the connected edges."""

    def __init__(self, items):
        from collections import defaultdict

        self.parents = defaultdict(set)
        self.children = defaultdict(set)
        self.by_record = defaultdict(set)
        self.sounds = {}
        for i, s in enumerate(items):
            sid = s["sound_id"]
            self.sounds[sid] = (i, s)
            for parent in s.get("parents", []):
                self.parents[sid].add(parent)
                self.children[parent].add(sid)
            for record in [
                *s.get("memory_ids", []),
                *(m.get("record_id") for m in s.get("memory_influences", [])),
            ]:
                self.by_record[record].add(sid)

    def related(self, identifier):
        selected = self.by_record.get(identifier, set())

        def traverse(edges):
            pending = list(selected)
            seen = set(selected)
            while pending:
                for sid in edges.get(pending.pop(), ()):
                    if sid not in seen:
                        pending.append(sid)
                        seen.add(sid)
            return seen

        ancestors = traverse(self.parents)
        reachable = ancestors | traverse(self.children)
        return [
            dict(
                s,
                relationship="record-linked"
                if s["sound_id"] in selected
                else "ancestor"
                if s["sound_id"] in ancestors
                else "descendant",
            )
            for _, s in sorted(self.sounds[sid] for sid in reachable if sid in self.sounds)
        ]


def related_sounds(identifier, items):
    return Lineage(items).related(identifier)


def build_router(
    origins,
    get_control=None,
    get_programs=None,
    situated=None,
    get_discovery=None,
    get_transport=None,
):
    origins = {k: checked_origin(v) for k, v in origins.items()}
    router = APIRouter(prefix="/api/owner/history")

    def database(*, create=False):
        from .state_paths import station_path

        root = station_path("history")
        if root is None:
            raise HTTPException(503, "Private History storage is not configured")
        path = root / "snapshots.sqlite3"
        if not create and not path.is_file():
            return None
        if create:
            root.mkdir(parents=True, exist_ok=True)
        try:
            db = sqlite3.connect(
                path if create else path.resolve().as_uri() + "?mode=ro",
                uri=not create,
                timeout=5,
            )
        except sqlite3.OperationalError as exc:
            status = 423 if "locked" in str(exc).lower() else 409
            raise HTTPException(status, "History storage is locked or unreadable") from exc
        if create:
            db.execute(
                "CREATE TABLE IF NOT EXISTS snapshots (id TEXT PRIMARY KEY, captured_at TEXT, count INTEGER, payload TEXT)"
            )
        if create:
            db.execute(
                "CREATE INDEX IF NOT EXISTS snapshots_recent ON snapshots(captured_at DESC,id DESC,count)"
            )
        return db

    def call(owner, path):
        if owner not in origins:
            raise HTTPException(503, f"Connect {owner} to capture History")
        return owner_request(origins[owner], path, response_limit=16 * 1024 * 1024)

    @router.get("")
    def index(
        limit: int = Query(100, ge=1, le=200),
        offset: int = Query(0, ge=0, le=100000),
        revision: str | None = Query(None, max_length=64),
    ):
        db = database()
        if db is None:
            return {"snapshots": [], "storage_state": "missing"}
        try:
            db.execute("BEGIN")
            # Immutable snapshots are append-only. Bind pages to the same last insert.
            head = db.execute(
                "SELECT rowid,id FROM snapshots ORDER BY rowid DESC LIMIT 1"
            ).fetchone()
            current = hashlib.sha256(json.dumps(head).encode()).hexdigest()
            if revision and revision != current:
                raise HTTPException(409, "History changed. Refresh before continuing.")
            rows = db.execute(
                "SELECT id,captured_at,count FROM snapshots ORDER BY captured_at DESC,id DESC LIMIT ? OFFSET ?",
                (limit + 1, offset),
            ).fetchall()
            return dict(
                snapshots=[dict(id=i, captured_at=t, count=n) for i, t, n in rows[:limit]],
                has_more=len(rows) > limit,
                offset=offset,
                revision=current,
            )
        except sqlite3.DatabaseError as exc:
            status = 423 if "locked" in str(exc).lower() else 409
            raise HTTPException(
                status, "History storage is locked, corrupt, or unsupported"
            ) from exc
        finally:
            db.close()

    # One recent projection per source. Cache only metadata returned by index().
    # Receipt detail, owner checks and live execution objects are never memoized.
    cache = {}
    cache_lock = threading.Lock()

    def source_path(name, service):
        if name == "schedule":
            return getattr(getattr(service, "store", None), "path", None)
        if name == "discovery":
            path = getattr(service, "path", None)
            return Path(path) / "discovery.sqlite3" if path else None
        root = getattr(service, "root", None)
        if not root and name == "attention":
            from .state_paths import station_path

            root = station_path("situated")
        if not root:
            return None
        return (
            Path(root)
            / {
                "runs": "control.sqlite3",
                "programs": "programs.sqlite3",
                "attention": "chains.sqlite3",
            }[name]
        )

    def read_source(name, service, limit, text, kind):
        path = source_path(name, service)
        before = store_revision(path) if path else None
        key = (path, before, text, kind)
        with cache_lock:
            cached = cache.get(name)
        if before and cached and cached[0] == key and cached[1] >= limit:
            return cached[2][:limit], before
        width = max(200, limit)
        found = service.index(limit=width, text=text, kind=kind)
        after = store_revision(path) if path else None
        if before and before == after and width <= 2000:
            with cache_lock:
                cache[name] = (key, width, found)
        if not before or before != after:
            # An unstable or adapter-only source must not reuse a stale marker.
            after = hashlib.sha256(
                json.dumps(found, default=str, sort_keys=True).encode()
            ).hexdigest()
        return found[:limit], after

    @router.get("/executions")
    def executions(
        limit: int = Query(50, ge=1, le=200),
        offset: int = Query(0, ge=0, le=100000),
        text: str = Query("", max_length=200),
        kind: str = "all",
        revision: str = "",
    ):
        if not get_control:
            return {"executions": [], "has_more": False}
        services = [("runs", get_control()), ("programs", get_programs()), ("attention", situated)]
        if get_discovery:
            services.append(("discovery", get_discovery()))
        if get_transport:
            services.append(("schedule", get_transport()))
        rows = []
        partial = []
        stamps = [text, kind]
        for name, service in services:
            if service is None:
                continue
            try:
                found, stamp = read_source(name, service, offset + limit + 1, text, kind)
                stamps.append((name, stamp))
                rows.extend(found)
            except (HTTPException, sqlite3.DatabaseError, OSError, ValueError) as exc:
                partial.append({"source": name, "state": "unavailable", "detail": str(exc)[:300]})
        current = hashlib.sha256(json.dumps([stamps, partial], sort_keys=True).encode()).hexdigest()
        if revision and revision != current:
            raise HTTPException(
                409, "Execution history changed. Return to the first page to refresh."
            )
        rows.sort(key=lambda r: (r["created_at"] or "", r["kind"], r["id"]), reverse=True)
        return {
            "executions": rows[offset : offset + limit],
            "revision": current,
            "has_more": len(rows) > offset + limit,
            "offset": offset,
            "partial": partial,
        }

    @router.get("/units")
    def units():
        return {
            "units": {
                "source_asset": "Identified source or retained bytes, with segment identity stated.",
                "encounter": "Situated event/context; not necessarily one file.",
                "pass": "A performed listening operation on an admitted input.",
                "account_auditum": "Retained attributable result; may not equal one model call.",
                "listener_actor": "Attributed actor identity; not number of model weights.",
                "run_step": "Orchestration unit; can reuse work or include several owner operations.",
                "analysis": "Executed source analysis; a cache hit does not increment independent analysis.",
                "reuse": "Receipt that existing work was consumed; names the producer.",
                "render": "New sound object, whose subsequent review is a new subject.",
            }
        }

    def graph_read(service, identifier, *, swarm=False):
        method = "history_swarm" if swarm else "history_get"
        fallback = service.swarm if swarm else service.get
        return getattr(service, method, fallback)(identifier)

    @router.get("/executions/{kind}/{identifier}")
    def execution(
        request: Request,
        kind: str,
        identifier: str,
        child_limit: int = Query(50, ge=1, le=200),
        child_offset: int = Query(0, ge=0, le=100000),
        collection: str | None = Query(None, max_length=500),
        revision: str | None = Query(None, pattern=r"^[a-f0-9]{64}$"),
    ):
        from .history_graph import graph_page

        if kind == "schedule" and get_transport:
            return get_transport().occurrence(identifier)
        if kind == "discovery" and get_discovery:
            value, default = graph_read(get_discovery(), identifier), "/candidates"
        elif kind == "swarm":
            value, default = graph_read(get_programs(), identifier, swarm=True), "children"
        elif kind in {"chain", "loop"}:
            value, default = graph_read(get_programs(), identifier), "children"
        elif kind == "run":
            value, default = graph_read(get_control(), identifier), "/steps"
        elif kind == "attention" and situated:
            value, default = graph_read(situated, identifier), "/decisions"
        else:
            raise HTTPException(404, "Execution not found")
        # Older records can lack the default collection entirely.
        if default.startswith("/") and default[1:] not in value:
            default = ""
        return graph_page(
            kind,
            value,
            collection=collection if collection is not None else default,
            offset=child_offset,
            limit=child_limit,
            expected=revision,
            read_run=lambda rid: graph_read(get_control(), rid),
            request=request,
        )

    def project_snapshot(snapshot, request):
        # The immutable snapshot stores only the reference and digest for a
        # direct account. A restriction, edit, outage or forgetting wins today.
        for chain in snapshot.get("chains", []):
            if isinstance(chain.get("record"), dict):
                chain["accounts"] = listening_accounts(chain["record"])
        refs = snapshot.get("direct_refs", {})
        if not refs:
            return snapshot
        try:
            allowed = direct_memory.current_records(
                direct_memory.reader(request), origins, list(refs)
            )
        except HTTPException:
            allowed = {}
        chains = snapshot["chains"]
        for rid, record in allowed.items():
            if refs[rid] == direct_memory.digest(record):
                direct_memory.bind(request, record)
                chains.append(
                    dict(
                        card=direct_memory.direct_card(record),
                        record=record,
                        accounts=listening_accounts(record),
                        sha256=refs[rid],
                        sounds=[],
                        reasoning=[],
                    )
                )
        chains.sort(
            key=lambda row: (row["card"].get("created_at") or "", row["card"]["akousma_id"]),
            reverse=True,
        )
        snapshot.pop("direct_refs")
        snapshot["unavailable_direct_count"] = len(refs) - sum(
            1 for c in chains if c["card"]["akousma_id"] in refs
        )
        return snapshot

    @router.get("/{identifier}")
    def detail(identifier: str, request: Request):
        db = database()
        if db is None:
            raise HTTPException(404, "Snapshot not found")
        try:
            row = db.execute("SELECT payload FROM snapshots WHERE id=?", (identifier,)).fetchone()
            if not row:
                raise HTTPException(404, "Snapshot not found")
            return project_snapshot(json.loads(row[0]), request)
        except (sqlite3.DatabaseError, json.JSONDecodeError) as exc:
            status = 423 if "locked" in str(exc).lower() else 409
            raise HTTPException(
                status, "History snapshot is locked, corrupt, or unsupported"
            ) from exc
        finally:
            db.close()

    def capture(request):
        workspace = direct_memory.reader(request)
        cards = call("akousmata", "/api/records?app_filter=oida&accountable=true&limit=101")[
            "records"
        ]
        direct = direct_memory.recent_cards(
            lambda path: call("akousmata", path), workspace, origins, 101
        )
        cards = direct_memory.merge_cards(cards, direct, 101)
        direct_ids = {c["akousma_id"] for c in direct}
        selected = [c["akousma_id"] for c in cards[:100] if c["akousma_id"] in direct_ids]
        library = Lineage(
            library_inventory(lambda path: call("germ", path), owner=origins.get("germ"))["items"]
            if "germ" in origins or not selected
            else []
        )

        if situated is not None:
            reasoning = situated.state(recover=False)["chains"]
        else:
            from .situated import SituatedRunner

            reasoning = SituatedRunner(origins, None).state(recover=False)["chains"]

        def retain(card):
            record = call("akousmata", "/api/records/" + card["akousma_id"])["record"]
            return dict(
                card=card,
                record=record,
                sha256=hashlib.sha256(
                    json.dumps(
                        record,
                        sort_keys=True,
                        separators=(",", ":"),
                        ensure_ascii=False,
                    ).encode()
                ).hexdigest(),
                sounds=library.related(card["akousma_id"]),
                reasoning=[c for c in reasoning if card["akousma_id"] in c["record_ids"]],
            )

        with ThreadPoolExecutor(max_workers=4) as pool:
            chains = list(
                pool.map(retain, [c for c in cards[:100] if c["akousma_id"] not in direct_ids])
            )
        execution_page = (
            executions(limit=200, offset=0, text="", kind="all")
            if get_control
            else {"executions": [], "has_more": False}
        )
        discovery_rows = get_discovery().index(limit=31) if get_discovery else []
        snapshot = dict(
            id=uuid.uuid4().hex,
            captured_at=datetime.now(UTC).isoformat(),
            contract="listening-swarm/history/v1",
            visibility="private",
            chains=chains,
            has_more_records=len(cards) > 100,
            executions=execution_page["executions"],
            discoveries=[get_discovery().get(r["id"]) for r in discovery_rows[:30]]
            if get_discovery
            else [],
            programs=get_programs().state()["programs"] if get_programs else [],
            swarms=get_programs().swarms() if get_programs else [],
            runs=get_control().state()["runs"] if get_control else [],
            capture_window=dict(
                records=dict(limit=100, has_more=len(cards) > 100),
                executions=dict(limit=200, has_more=execution_page["has_more"]),
                discoveries=dict(limit=30, has_more=len(discovery_rows) > 30),
                programs="bounded owner summary at capture time",
                runs="bounded owner summary at capture time",
            ),
            audio_policy="Audio remains in the local library; this snapshot caches records and lineage, not audio bytes.",
        )
        if selected:
            current = direct_memory.current_records(workspace, origins, selected)
            if len(current) != len(selected):
                raise HTTPException(423, "Listening access changed during capture")
            snapshot["direct_refs"] = {rid: direct_memory.digest(r) for rid, r in current.items()}
        payload = json.dumps(snapshot, ensure_ascii=False)
        if len(payload.encode()) > 32 * 1024 * 1024:
            raise HTTPException(413, "Snapshot exceeds 32 MiB; no partial snapshot was saved")
        db = database(create=True)
        try:
            with db:
                db.execute(
                    "INSERT INTO snapshots VALUES (?,?,?,?)",
                    (snapshot["id"], snapshot["captured_at"], len(chains) + len(selected), payload),
                )
        finally:
            db.close()
        return project_snapshot(snapshot, request)

    @router.post("")
    async def save(request: Request):
        origin = request.headers.get("origin")
        if origin and origin != str(request.base_url).rstrip("/"):
            raise HTTPException(403, "History requires the same origin")
        return await asyncio.to_thread(capture, request)

    return router
