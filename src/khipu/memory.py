"""Private Auditum views from Akousmata; never mounted on the public router."""

import asyncio
import hashlib
import json
import os
import re
from pathlib import Path
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response

from . import direct_memory
from .accounts import listening_accounts
from .owners import checked_origin
from .source_inputs import owner_request


def build_router(origins):
    origins = {key: checked_origin(value) for key, value in origins.items()}
    router = APIRouter(prefix="/api/owner/memory")

    def call(path, *, owner="akousmata", response_limit=None, data=None):
        if owner not in origins:
            raise HTTPException(503, f"The local {owner} service is not connected")
        return owner_request(origins[owner], path, response_limit=response_limit, data=data)

    def current_record(identifier):
        projection = call(
            "/reasoning/workspace/routing/archive/" + identifier,
            owner="oida",
            response_limit=16 * 1024 * 1024,
        )
        view = projection.get("view") or {}
        if view.get("state") != "available":
            raise HTTPException(
                423 if view.get("state") == "withheld" else 404,
                "Auditum is not readable under current policy",
            )
        record = projection.get("record")
        if not isinstance(record, dict) or record.get("akousma_id") != identifier:
            raise HTTPException(502, "Archive returned an invalid Auditum identity")
        return record

    @router.get("/runs/{session_id}")
    def run_memory(session_id: str, request: Request):
        """A circuit's run memory as Akousmata keeps it (`earworm/run-memory/v1`), and where
        Akousmata's own Runs view shows it. That view is on loopback, so the link is given
        only to a page opened on this Mac."""
        if not re.fullmatch(r"[A-Za-z0-9._:-]{1,160}", session_id):
            raise HTTPException(400, "Invalid run memory id")
        from urllib.parse import quote

        value = call("/api/runs/" + quote(session_id, safe=""), response_limit=4 * 1024 * 1024)
        marked = getattr(request.state, "ingress", None)
        if marked is not None:
            loopback = marked == "loopback"
        else:
            client = (request.client.host if request.client else "") or ""
            loopback = client in {"127.0.0.1", "::1", "localhost", "testclient"}
        return {
            "contract": "khipu/run-memory-view/v1",
            "session_id": session_id,
            "memory": value.get("memory"),
            "steps": value.get("steps") or [],
            "navigator": (
                origins["akousmata"] + "/?" + urlencode({"tab": "runs", "run": session_id})
                if loopback and "akousmata" in origins
                else None
            ),
        }

    @router.get("")
    def records(
        request: Request,
        text: str = Query("", max_length=200),
        limit: int = Query(25, ge=1, le=100),
        offset: int = Query(0, ge=0, le=2**31 - 1),
        oldest_first: bool = False,
        source_type: str | None = Query(None, max_length=80),
        listener_type: str | None = Query(None, max_length=80),
        since: str | None = Query(None, max_length=40),
        until: str | None = Query(None, max_length=40),
    ):
        filters = {
            key: value
            for key, value in dict(
                source_type=source_type,
                listener_type=listener_type,
                since=since,
                until=until,
            ).items()
            if value
        }
        if workspace := direct_memory.reader(request):
            cards, more = direct_memory.private_page(
                call,
                workspace,
                origins,
                request,
                limit=limit,
                offset=offset,
                oldest_first=oldest_first,
                text=text,
                **filters,
            )
        else:
            value = call(
                "/api/records?"
                + urlencode(
                    dict(
                        app_filter="oida",
                        accountable="true",
                        text=text,
                        limit=limit + 1,
                        offset=offset,
                        oldest_first=str(oldest_first).lower(),
                        **filters,
                    )
                )
            )
            cards = value["records"][: limit + 1]
            more = len(cards) > limit
        ids = [
            card["akousma_id"]
            for card in cards
            if isinstance(card, dict)
            and isinstance(card.get("akousma_id"), str)
            and re.fullmatch(r"[A-Za-z0-9_:-]{1,100}", card["akousma_id"])
        ]
        visibility = call(
            "/reasoning/workspace/routing/archive/visibility",
            owner="oida",
            response_limit=16 * 1024,
            data=json.dumps({"ids": list(dict.fromkeys(ids))}).encode(),
        )
        states = visibility.get("states") if isinstance(visibility, dict) else None
        if not isinstance(states, dict):
            raise HTTPException(502, "Archive returned invalid visibility states")
        permitted = [
            card
            for card in cards[:limit]
            if isinstance(card, dict) and states.get(card.get("akousma_id")) == "available"
        ]
        permitted = list({card["akousma_id"]: card for card in permitted}.values())
        return dict(
            records=permitted[:limit],
            visibility="private",
            limit=limit,
            has_more=more,
            offset=offset,
        )

    @router.post("/export")
    async def export(request: Request):
        origin = request.headers.get("origin")
        if origin and origin != str(request.base_url).rstrip("/"):
            raise HTTPException(403, "Export requires the same origin")
        raw = bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw) > 20000:
                raise HTTPException(413, "Export selection is too large")
        try:
            payload = json.loads(raw)
            ids = payload["record_ids"]
            if (
                set(payload) != {"record_ids"}
                or not isinstance(ids, list)
                or not 1 <= len(ids) <= 128
            ):
                raise ValueError()
            if any(
                not isinstance(i, str) or not re.fullmatch(r"[A-Za-z0-9_:-]{1,100}", i) for i in ids
            ) or len(set(ids)) != len(ids):
                raise ValueError()
        except (ValueError, KeyError, TypeError):
            raise HTTPException(400, "Choose 1–128 distinct Auditum records")

        def prepare():
            configured = os.getenv("AKOUSMATA_PATH")
            if not configured or not Path(configured).is_absolute() or "akousmata" not in origins:
                raise HTTPException(503, "Local export storage is not configured")
            direct = [i for i in ids if i.startswith(direct_memory.PREFIX)]

            def checked_records():
                for rid in direct:
                    direct_memory.require_reader(request, rid)
                records = direct_memory.current_records(
                    direct_memory.reader(request), origins, direct
                )
                if len(records) != len(direct):
                    raise HTTPException(423, "Export selection is no longer available")
                return records

            before = checked_records()
            receipt = owner_request(
                origins["akousmata"],
                "/api/bundles/export",
                data=json.dumps({"record_ids": ids, "disclosure": "private"}).encode(),
            )
            path = Path(receipt["archive"]).resolve()
            root = (Path(configured) / "exports").resolve()
            if path.parent != root or not re.fullmatch(r"bundle-[a-f0-9]{24}\.zip", path.name):
                raise HTTPException(502, "Owner returned an invalid export location")
            if path.stat().st_size > 33 * 1024 * 1024:
                raise HTTPException(413, "Export archive is too large")
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() != receipt["sha256"]:
                raise HTTPException(502, "Export archive integrity check failed")
            if checked_records() != before:
                raise HTTPException(423, "Export selection changed before download")
            return Response(
                data,
                media_type="application/zip",
                headers={
                    "Content-Disposition": 'attachment; filename="auditum-records.zip"',
                    "Cache-Control": "no-store",
                },
            )

        return await asyncio.to_thread(prepare)

    @router.get("/{identifier}")
    def detail(identifier: str, request: Request):
        if not re.fullmatch(r"[A-Za-z0-9_:-]{1,100}", identifier):
            raise HTTPException(400, "Invalid memory record ID")
        # Read one canonical record on demand. Never transport the owner's
        # complete history or repeat its listening extensions in the dashboard.
        direct_memory.require_reader(request, identifier)
        record = current_record(identifier)
        direct_memory.bind(request, record)
        if not record.get("auditum"):
            raise HTTPException(404, "This record has no Auditum")
        replay = {"state": "unavailable", "reason": "GERM is not connected"}
        if "germ" in origins:
            try:
                library = call(
                    "/workspace/library/by-memory/" + identifier,
                    owner="germ",
                    response_limit=16 * 1024,
                )
                replay = linked_replay(
                    library.get("items") if isinstance(library, dict) else None, identifier
                )
            except HTTPException as exc:
                replay = {"state": "unavailable", "reason": str(exc.detail)}
        return dict(
            record=record,
            record_sha256=direct_memory.digest(record),
            accounts=listening_accounts(record),
            card={},
            visibility="private",
            replay=replay,
        )

    @router.get("/{identifier}/stack")
    def stack(identifier: str, request: Request):
        """The Auditum listening view as one stack of attributed layers.

        Read-only assembly of what the owner already retains: attributed
        interpretation passes, honest absences, disagreements, quantitative
        module outputs and lineage. No Auditum is rewritten and no new
        interpretation is added by the assembly itself.
        """
        if not re.fullmatch(r"[A-Za-z0-9_:-]{1,100}", identifier):
            raise HTTPException(400, "Invalid memory record ID")
        direct_memory.require_reader(request, identifier)
        canonical = call(
            "/reasoning/workspace/routing/archive/" + identifier,
            owner="oida",
            response_limit=16 * 1024 * 1024,
        )
        view = canonical["view"]
        if view["state"] != "available":
            return dict(
                contract="telar/auditum-stack/v1",
                record_id=identifier,
                state=view["state"],
                canonical=view,
                layers=[],
                quantitative=[],
                lineage={},
                references=[],
            )
        record = canonical["record"]
        if not isinstance(record, dict) or record.get("akousma_id") != identifier:
            raise HTTPException(502, "Archive returned an invalid Auditum identity")
        direct_memory.bind(request, record)
        if not record.get("auditum"):
            raise HTTPException(404, "This record has no Auditum")
        from datetime import UTC, datetime

        def bounds(value, limit=600):
            text = str(value or "").strip()
            return text[:limit] if text else None

        def route_label(value):
            if isinstance(value, list):
                return bounds(" · ".join(str(item) for item in value[:8]), 200)
            return bounds(value, 80)

        auditum = record["auditum"] if isinstance(record["auditum"], dict) else {}
        layers = []
        for listening in (auditum.get("listenings") or [])[:8]:
            if not isinstance(listening, dict):
                continue
            layers.append(
                dict(
                    layer="interpretation",
                    ref=listening.get("listening_id") or listening.get("listening_pass_ref"),
                    attributed_to=bounds(listening.get("listener_id")),
                    route=route_label(listening.get("route")),
                    context_policy=bounds(
                        listening.get("context_policy")
                        or (
                            "independent"
                            if listening.get("report_namespace") == direct_memory.REPORT
                            else "undetermined"
                        ),
                        80,
                    ),
                    created_at=bounds(listening.get("created_at"), 40),
                )
            )
        for disagreement in (auditum.get("disagreements") or [])[:8]:
            if not isinstance(disagreement, dict):
                continue
            layers.append(
                dict(
                    layer="contradiction",
                    ref=disagreement.get("id"),
                    attributed_to=bounds(disagreement.get("attributed_to")),
                    text=bounds(disagreement.get("note") or disagreement.get("summary")),
                )
            )
        for absence in (auditum.get("honest_absences") or [])[:8]:
            if not isinstance(absence, dict):
                continue
            layers.append(
                dict(
                    layer="absence",
                    ref=absence.get("id"),
                    attributed_to=bounds(absence.get("attributed_to")),
                    text=bounds(absence.get("note") or absence.get("subject")),
                )
            )
        modules = record.get("listening")
        quantitative = []
        if isinstance(modules, dict):
            for name, payload in list(modules.items())[:8]:
                module = payload.get("payload", payload) if isinstance(payload, dict) else {}
                summary = module.get("claim_summary") if isinstance(module, dict) else None
                measured = (summary or {}).get("measured") if isinstance(summary, dict) else None
                if isinstance(measured, list) and measured:
                    quantitative.append(
                        dict(
                            module=bounds(name, 80),
                            measured=[
                                bounds(
                                    item.get("statement") if isinstance(item, dict) else str(item),
                                    300,
                                )
                                for item in measured[:4]
                            ],
                        )
                    )
        lineage = record.get("lineage") if isinstance(record.get("lineage"), dict) else {}
        parents = lineage.get("parent_akousma_ids") or []
        reference_kinds = {str(parent): "parent" for parent in parents[:16]}
        for relation in (lineage.get("relations") or [])[:16]:
            if isinstance(relation, dict) and relation.get("target_akousma_id"):
                reference_kinds.setdefault(
                    str(relation["target_akousma_id"]), str(relation.get("type") or "relation")[:80]
                )
        revision = auditum.get("revision") if isinstance(auditum.get("revision"), dict) else {}
        if revision.get("revises_akousma_id"):
            reference_kinds.setdefault(str(revision["revises_akousma_id"]), "revision")
        references = [
            {
                "id": ref["record_ref"],
                "relation": reference_kinds.get(ref["record_ref"], "related"),
                "state": ref["state"],
                **({"receipt": ref["receipt"]} if ref.get("receipt") else {}),
            }
            for ref in view.get("references", [])
        ]
        parent_status = [
            {"id": ref["id"], "state": ref["state"]}
            for ref in references
            if ref["relation"] == "parent"
        ]
        return dict(
            contract="telar/auditum-stack/v1",
            canonical=view,
            state=view["state"],
            record_id=identifier,
            summary=bounds(record.get("summary")),
            accounts=listening_accounts(record),
            layers=layers,
            quantitative=quantitative,
            lineage=dict(
                parents=parents,
                parent_status=parent_status,
                references=references,
                operation=bounds(lineage.get("operation"), 80),
                note=(
                    "A generated descendant is not independent corroboration of its ancestor."
                    if parents
                    else None
                ),
            ),
            source=(
                "Read-only assembly of the record the owner currently exposes; "
                "no Auditum was rewritten and no interpretation was added."
            ),
            assembled_at=datetime.now(UTC).isoformat(),
        )

    return router


def linked_replay(items, record_id):
    """Resolve only explicit GERM-to-Akousmata lineage; never guess by title."""
    invalid = {"state": "unavailable", "reason": "GERM returned invalid replay lineage"}
    if not isinstance(items, list):
        return invalid
    malformed = False
    for item in items:
        if not isinstance(item, dict):
            malformed = True
            continue
        key = item.get("key")
        ids = item.get("memory_ids")
        if not isinstance(ids, list) or not all(
            isinstance(rid, str) and re.fullmatch(r"[A-Za-z0-9_:-]{1,100}", rid) for rid in ids
        ):
            malformed = True
            continue
        if isinstance(key, str) and re.fullmatch(r"[a-f0-9]{64}", key) and record_id in ids:
            return {
                "state": "retained",
                "key": key,
                "title": str(item.get("title") or "Retained listening audio")[:256],
                "basis": "explicit GERM memory_ids lineage",
            }
    if malformed:
        return invalid
    return {
        "state": "not_retained",
        "reason": "No explicitly linked Library clip was found",
    }
