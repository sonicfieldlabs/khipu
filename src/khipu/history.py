"""Private, immutable cached signal-chain snapshots; owners stay authoritative."""

import asyncio
import hashlib
import json
import sqlite3
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Query, Request

from .owners import checked_origin
from .source_inputs import owner_request


def related_sounds(identifier, items):
    """Only explicit record and parent edges; timestamps do not imply influence."""
    selected = {
        s["sound_id"]
        for s in items
        if identifier in s.get("memory_ids", [])
        or any(m.get("record_id") == identifier for m in s.get("memory_influences", []))
    }
    ancestors = set(selected)
    while True:
        added = {
            p for s in items if s["sound_id"] in ancestors for p in s.get("parents", [])
        } - ancestors
        if not added:
            break
        ancestors.update(added)
    descendants = set(selected)
    while True:
        added = {
            s["sound_id"] for s in items if set(s.get("parents", [])) & descendants
        } - descendants
        if not added:
            break
        descendants.update(added)
    return [
        dict(
            s,
            relationship="record-linked"
            if s["sound_id"] in selected
            else "ancestor"
            if s["sound_id"] in ancestors
            else "descendant",
        )
        for s in items
        if s["sound_id"] in ancestors | descendants
    ]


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
        return db

    def call(owner, path):
        if owner not in origins:
            raise HTTPException(503, f"Connect {owner} to capture History")
        return owner_request(origins[owner], path, response_limit=16 * 1024 * 1024)

    @router.get("")
    def index():
        db = database()
        if db is None:
            return {"snapshots": [], "storage_state": "missing"}
        try:
            return {
                "snapshots": [
                    dict(id=i, captured_at=t, count=n)
                    for i, t, n in db.execute(
                        "SELECT id,captured_at,count FROM snapshots ORDER BY captured_at DESC LIMIT 100"
                    )
                ]
            }
        except sqlite3.DatabaseError as exc:
            status = 423 if "locked" in str(exc).lower() else 409
            raise HTTPException(
                status, "History storage is locked, corrupt, or unsupported"
            ) from exc
        finally:
            db.close()

    @router.get("/executions")
    def executions(
        limit: int = Query(50, ge=1, le=200),
        offset: int = Query(0, ge=0, le=100000),
        text: str = Query("", max_length=200),
        kind: str = "all",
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
        for name, service in services:
            if service is None:
                continue
            try:
                rows.extend(service.index(limit=offset + limit + 1, text=text, kind=kind))
            except (HTTPException, sqlite3.DatabaseError, OSError, ValueError) as exc:
                partial.append({"source": name, "state": "unavailable", "detail": str(exc)[:300]})
        rows.sort(key=lambda r: (r["created_at"] or "", r["kind"], r["id"]), reverse=True)
        return {
            "executions": rows[offset : offset + limit],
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

    @router.get("/{identifier}")
    def detail(identifier: str):
        db = database()
        if db is None:
            raise HTTPException(404, "Snapshot not found")
        try:
            row = db.execute("SELECT payload FROM snapshots WHERE id=?", (identifier,)).fetchone()
            if not row:
                raise HTTPException(404, "Snapshot not found")
            return json.loads(row[0])
        except (sqlite3.DatabaseError, json.JSONDecodeError) as exc:
            status = 423 if "locked" in str(exc).lower() else 409
            raise HTTPException(
                status, "History snapshot is locked, corrupt, or unsupported"
            ) from exc
        finally:
            db.close()

    def capture():
        cards = call("akousmata", "/api/records?app_filter=oida&accountable=true&limit=101")[
            "records"
        ]
        library = call("germ", "/workspace/library")["items"]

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
                sounds=related_sounds(card["akousma_id"], library),
                reasoning=[c for c in reasoning if card["akousma_id"] in c["record_ids"]],
            )

        with ThreadPoolExecutor(max_workers=4) as pool:
            chains = list(pool.map(retain, cards[:100]))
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
        payload = json.dumps(snapshot, ensure_ascii=False)
        if len(payload.encode()) > 32 * 1024 * 1024:
            raise HTTPException(413, "Snapshot exceeds 32 MiB; no partial snapshot was saved")
        db = database(create=True)
        try:
            with db:
                db.execute(
                    "INSERT INTO snapshots VALUES (?,?,?,?)",
                    (snapshot["id"], snapshot["captured_at"], len(chains), payload),
                )
        finally:
            db.close()
        return snapshot

    @router.post("")
    async def save(request: Request):
        origin = request.headers.get("origin")
        if origin and origin != str(request.base_url).rstrip("/"):
            raise HTTPException(403, "History requires the same origin")
        return await asyncio.to_thread(capture)

    return router
