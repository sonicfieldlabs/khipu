"""Bounded, revision-bound views of retained execution graphs; no artifact rewrites."""

import hashlib
import json
from contextlib import closing

from fastapi import HTTPException

from .disclosure import routing_decision_ids

MAX_SOURCE_BYTES = 8 * 1024 * 1024
MAX_PAGE_BYTES = 1024 * 1024
MAX_MEMBERS = 10000


def encoded(value):
    try:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()
    except (TypeError, ValueError, RecursionError) as exc:
        raise HTTPException(409, "Execution evidence cannot be represented safely") from exc


def stored_payload(db, table, identifier):
    if table not in {"runs", "programs", "swarms", "chains"}:
        raise ValueError("Unsupported History table")
    row = db.execute(
        f"SELECT length(CAST(payload AS BLOB)), CASE WHEN length(CAST(payload AS BLOB)) <= ? THEN payload END FROM {table} WHERE id=?",
        (MAX_SOURCE_BYTES, identifier),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "Execution not found")
    if row[0] > MAX_SOURCE_BYTES:
        raise HTTPException(413, "Execution source exceeds the 8 MiB graph bound")
    try:
        return json.loads(row[1])
    except (ValueError, RecursionError) as exc:
        raise HTTPException(409, "Execution storage is malformed") from exc


def stored_file(path, table, identifier):
    import sqlite3

    if not path.is_file():
        raise HTTPException(404, "Execution storage is unavailable")
    try:
        with closing(
            sqlite3.connect(f"{path.absolute().as_uri()}?mode=ro", uri=True, timeout=5)
        ) as db:
            return stored_payload(db, table, identifier)
    except sqlite3.DatabaseError as exc:
        raise HTTPException(
            423 if "locked" in str(exc).lower() else 409,
            "Execution storage is locked or unreadable",
        ) from exc


def revision(value):
    raw = encoded(value)
    if len(raw) > MAX_SOURCE_BYTES:
        raise HTTPException(413, "Execution source exceeds the 8 MiB graph bound")
    return hashlib.sha256(raw).hexdigest()


def page(rows, offset, limit):
    if len(rows) > MAX_MEMBERS:
        raise HTTPException(413, "Execution collection exceeds 10,000 members")
    return rows[offset : offset + limit], {
        "count": len(rows),
        "offset": offset,
        "limit": limit,
        "has_more": len(rows) > offset + limit,
        "next_offset": offset + limit if len(rows) > offset + limit else None,
    }


def summary(program):
    result = {
        k: program[k]
        for k in (
            "id",
            "status",
            "created_at",
            "updated_at",
            "cycle",
            "step",
            "swarm_id",
            "stopping_reason",
        )
        if k in program
    }
    plan = program.get("plan", {})
    result["plan"] = {
        k: plan[k]
        for k in ("name", "kind", "limits", "cycles", "allow_generation", "parent_id")
        if k in plan
    }
    result["run_ids"] = []
    result["discoveries"] = []
    result["run_count"] = len(program.get("run_ids", []))
    result["discovery_count"] = len(explorations(program))
    return result


def explorations(program):
    return program.get("discoveries", []) + (
        [program["discovery_current"]] if program.get("discovery_current") else []
    )


def pointer_part(key):
    return str(key).replace("~", "~0").replace("/", "~1")


def document(value, selected, offset, limit):
    """Expand only one array. Other arrays become explicit selectable collections.

    Array positions are valid only under the response's revision. No field is
    silently shortened: oversized scalar/dictionary content is refused.
    """
    collections = {}
    items = []
    found = selected == ""
    visited = 0

    def visit(item, path="", depth=0):
        nonlocal found, items, visited
        visited += 1
        if visited > 30000 or depth > 32:
            raise HTTPException(413, "Execution graph traversal exceeds its bound")
        if isinstance(item, list):
            _, info = page(item, offset if path == selected else 0, limit)
            collections[path] = info
            if path == selected:
                found = True
                rows = [
                    visit(row, f"{path}/{index}", depth + 1)
                    for index, row in enumerate(item[offset : offset + limit], offset)
                ]
                items = rows
                return rows
            # To reach a selected nested array, traverse only its named ancestor row.
            if selected.startswith(path + "/"):
                part = selected[len(path) + 1 :].split("/", 1)[0]
                if part.isdigit() and int(part) < len(item):
                    visit(item[int(part)], path + "/" + part, depth + 1)
            return []
        if isinstance(item, dict):
            return {
                key: visit(child, path + "/" + pointer_part(key), depth + 1)
                for key, child in item.items()
            }
        return item

    projected = visit(value)
    if not found:
        raise HTTPException(404, "Execution collection is unavailable in this revision")
    return projected, collections, items


def graph_page(kind, value, *, collection, offset, limit, expected, read_run, request):
    stamp = revision(value)
    if expected and expected != stamp:
        raise HTTPException(409, "Execution changed; return to the first page")
    dependencies = set(routing_decision_ids(value))
    result = {
        "contract": "khipu/history-graph-page/v2",
        "revision": stamp,
        "collection": collection,
        "runs": [],
        "discoveries": [],
        "paths": [],
        "unavailable_children": [],
        "collections": {},
    }
    if kind in {"chain", "loop", "swarm"}:
        programs = value.get("agents", []) if kind == "swarm" else [value]
        if kind == "swarm":
            agents, _ = page(programs, 0, min(limit, 20))
            result["swarm"] = {
                k: value[k] for k in ("id", "name", "status", "created_at") if k in value
            }
            result["swarm"].update(agents=[summary(p) for p in agents], agent_count=len(programs))
        else:
            result["program"] = summary(value)
        result["child_count_complete"] = not any(p.get("unavailable") for p in programs)
        result["unavailable_children"].extend(
            {"kind": "agent", "id": p["id"], "state": "unavailable"}
            for p in programs
            if p.get("unavailable")
        )
        children = [("run", rid) for p in programs for rid in p.get("run_ids", [])]
        result["run_count_total"] = len(children)
        children += [("discovery", d) for p in programs for d in explorations(p)]
        selected, info = page(children, offset if collection == "children" else 0, limit)
        result["collections"]["children"] = info
        if collection == "children":
            page_bytes = 0
            for child_kind, child in selected:
                if child_kind == "run":
                    try:
                        run = read_run(child)
                    except HTTPException as exc:
                        if exc.status_code != 404:
                            raise
                        result["unavailable_children"].append(
                            {"kind": "run", "id": child, "state": "unavailable"}
                        )
                        continue
                    revision(run)
                    dependencies.update(routing_decision_ids(run))
                    # Details have their own collection pages; no embedded path expansion.
                    row, _, _ = document(run, "", 0, limit)
                    result["runs"].append(row)
                else:
                    row, _, _ = document(child, "", 0, limit)
                    row["candidate_count"] = len(child.get("candidates", []))
                    result["discoveries"].append(row)
                page_bytes += len(encoded(row))
                if page_bytes > MAX_PAGE_BYTES:
                    raise HTTPException(
                        413, "Execution page exceeds 1 MiB; choose a smaller collection page"
                    )
        # Named program/swarm collections (events, agents, plan steps...) are lazy.
        _, available, _ = document(value, "", 0, limit)
        result["collections"].update(available)
        if collection != "children":
            _, available, items = document(value, collection, offset, limit)
            result["collections"].update(available)
            result["collection_items"] = items
        result.update(
            child_count=len(children),
            child_offset=offset,
            child_limit=limit,
            has_more_children=info["has_more"],
            children_returned=len(selected) if collection == "children" else 0,
        )
    else:
        projected, available, items = document(value, collection, offset, limit)
        result["collections"] = available
        result["collection_items"] = items
        if kind == "discovery":
            result["discoveries"] = [projected]
        elif kind == "attention":
            result["path"] = projected
        else:
            result["runs"] = [projected]
    # Metadata and text can depend on decisions outside the selected array.
    # Carry IDs to the final response check, never an earlier grant result.
    if len(dependencies) > 2000:
        raise HTTPException(413, "Execution disclosure dependencies exceed their bound")
    request.state.routing_dependencies = dependencies
    result["page"] = result["collections"].get(
        collection,
        {"count": 0, "offset": 0, "limit": limit, "has_more": False, "next_offset": None},
    )
    if len(encoded(result)) > MAX_PAGE_BYTES:
        raise HTTPException(413, "Execution page exceeds 1 MiB; choose a smaller collection page")
    return result
