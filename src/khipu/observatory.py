"""Read-only, bounded evidence projection for Khipu's visual Observatory."""

import inspect
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import UTC, datetime
from hashlib import sha256
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request

from . import direct_memory
from .library_pages import library_inventory
from .operations import now
from .source_inputs import owner_request

ACTIVE = {"running", "paused", "pausing", "stopping"}


def text(value, size=700):
    return str(value or "")[:size]


def project(parts):
    """Relationships are explicit receipts; shared-label edges are marked derived."""
    nodes, edges, trajectories = {}, {}, []
    sound_keys = {
        s.get("key"): s.get("sound_id") for s in parts.get("library", {}).get("items", [])[:100]
    }

    def node(identifier, kind, label, **data):
        if identifier not in nodes or not data.get("stub"):
            nodes[identifier] = dict(id=identifier, kind=kind, label=text(label, 200), **data)
        return identifier

    # An edge type says what kind of relation this is; the traffic type says what
    # travelled along it. A shared saved label is neither lineage nor a hearing:
    # it is our reading of two records, so it keeps its own type and is hidden
    # unless the reader asks for interpretive relations.
    EDGE_TYPE_MAP = {
        "source_asset": "source_input",
        "source_reference": "source_input",
        "source_input": "source_input",
        "requested_aperture": "operator_config",
        "requested_pack": "operator_config",
        "next_move": "operator_config",
        "modulation": "operator_config",
        "operator_config": "operator_config",
        "revision": "derivation",
        "audio_parent": "derivation",
        "retention": "derivation",
        "generated": "derivation",
        "derivation": "derivation",
        "influence": "account_context",
        "attention": "account_context",
        "compare": "account_context",
        "context": "account_context",
        "anchor": "account_context",
        "account_context": "account_context",
        "active_path": "account_context",
        "listened": "derivation",
        "discovered": "account_context",
        "reuse": "reuse",
        "relisten": "reuse",
        "execution_order": "execution_succession",
        "execution_succession": "execution_succession",
        "fork": "execution_succession",
        "shared_label": "interpretive",
    }

    TRAFFIC_TYPE_MAP = {
        "source_input": "audio",
        "derivation": "context",
        # Reusing an analysis passes a receipt, not sound. The consumer never
        # received the audio, which is the distinction the reuse edge exists for.
        "reuse": "context",
        "account_context": "context",
        "operator_config": "control",
        "execution_succession": "control",
        "interpretive": "context",
    }

    def edge(
        start,
        end,
        kind,
        reason,
        *,
        basis="recorded",
        status="complete",
        edge_type=None,
        traffic_type=None,
    ):
        if not start or not end or start == end:
            return
        etype = edge_type or EDGE_TYPE_MAP.get(kind, "derivation")
        ttype = traffic_type or TRAFFIC_TYPE_MAP.get(etype, "context")
        identifier = sha256(
            json.dumps([start, end, kind, reason, etype, ttype]).encode()
        ).hexdigest()[:24]
        edges[identifier] = dict(
            id=identifier,
            source=start,
            target=end,
            kind=kind,
            edge_type=etype,
            traffic_type=ttype,
            reason=text(reason),
            basis=basis,
            status=status,
        )

    def memory(rid):
        if not rid:
            return None
        identifier = "memory:" + rid
        if identifier not in nodes:
            node(
                identifier,
                "memory",
                "Referenced memory · " + rid[-6:],
                record_id=rid,
                stub=True,
                detail="A referenced account not included in this metadata reading. It may be newly retained or outside the archive window; the complete account remains in Memory.",
                status="retained",
                tags=[],
            )
        return identifier

    def source(value):
        if not value:
            return None
        identifier = (
            "signal:"
            + sha256(
                json.dumps([value.get("kind"), value.get("ref")], sort_keys=True).encode()
            ).hexdigest()[:20]
        )
        node(
            identifier,
            "signal",
            value.get("label") or value.get("kind"),
            status="retained",
            source_kind=value.get("kind"),
            detail="A source referenced by saved listening activity. A shared source does not imply an identical capture.",
        )
        if value.get("kind") in {"library", "simulated"} and sound_keys.get(value.get("ref")):
            edge(
                "sound:" + sound_keys[value["ref"]],
                identifier,
                "source_asset",
                "This retained Library sound was selected as the source",
            )
        return identifier

    memories = parts.get("memory", {}).get("records", [])[:80]
    for m in memories:
        rid = m.get("akousma_id")
        if not rid:
            continue
        card = {
            k: m.get(k)
            for k in (
                "akousma_id",
                "created_at",
                "summary",
                "duration_seconds",
                "listening_count",
                "distinct_listener_count",
                "auditum_contract",
                "listener_types",
                "source_type",
                "origin",
            )
        }
        for key in ("harness_id", "provider_id", "model_id"):
            if m.get(key):
                card[key] = m[key]
        if m.get("originating_app") == "oida" and "agent" in (m.get("listener_types") or []):
            card["harness_id"] = "oida"
        node(
            "memory:" + rid,
            "memory",
            m.get("summary") or rid,
            record_id=rid,
            at=m.get("created_at"),
            status="retained",
            tags=[text(t, 80) for t in m.get("tags", [])[:8] if isinstance(t, str)],
            card=card,
            model=m.get("model_id"),
            provider=m.get("provider_id"),
            detail=text(m.get("summary")),
            accounts=m.get("listening_count", 0),
            listeners=m.get("distinct_listener_count", 0),
            disagreements=m.get("disagreement_count", 0),
            absences=m.get("honest_absence_count", 0),
            source_kind=m.get("source_type") or m.get("origin"),
        )
        if m.get("revision_of"):
            edge(
                memory(m["revision_of"]),
                "memory:" + rid,
                "revision",
                "Recorded Auditum revision",
            )

    sounds = parts.get("library", {}).get("items", [])[:100]
    for sound in sounds:
        sid = sound.get("sound_id")
        if not sid:
            continue
        node(
            "sound:" + sid,
            "sound",
            sound.get("title") or sid,
            sound_id=sid,
            audio_key=sound.get("key"),
            at=sound.get("created_at"),
            status="retained",
            sound_kind=sound.get("kind"),
            model=sound.get("model"),
            provider=sound.get("provider"),
            duration=sound.get("duration"),
            tags=sound.get("tags", [])[:8],
            detail="Generated sound"
            if sound.get("kind") == "generated"
            else "Retained sound in the shared Library",
        )
    for sound in sounds:
        if not sound.get("sound_id"):
            continue
        target = "sound:" + sound["sound_id"]
        for parent in sound.get("parents", [])[:8]:
            if "sound:" + parent not in nodes:
                node(
                    "sound:" + parent,
                    "sound",
                    "Audio ancestor · " + parent[-8:],
                    status="retained",
                    stub=True,
                    detail="A recorded audio parent outside this Library window.",
                )
            edge(
                "sound:" + parent,
                target,
                "audio_parent",
                "Explicit audio parent in the sound lineage",
            )
        for rid in sound.get("memory_ids", [])[:16]:
            edge(
                memory(rid),
                target,
                "retention" if sound.get("kind") != "generated" else "influence",
                "Audio retained alongside this Auditum"
                if sound.get("kind") != "generated"
                else "Memory reference retained in generation lineage",
            )
        for influence in sound.get("memory_influences", [])[:16]:
            edge(
                memory(influence.get("record_id")),
                target,
                "influence",
                influence.get("excerpt") or "Explicit memory influence carried into generation",
            )

    paths = parts.get("attention", {}).get("chains", [])
    paths = sorted(paths, key=lambda p: p.get("status") not in ACTIVE)[:24]
    path_nodes = {}
    for p in paths:
        identifiers = set()
        src = source(p.get("source"))
        if src:
            identifiers.add(src)
        href = "/history?execution=attention:" + quote(p["id"], safe="")
        for rid in p.get("record_ids", []):
            identifiers.add(memory(rid))
        if src and p.get("record_ids"):
            edge(
                src,
                memory(p["record_ids"][0]),
                "source_reference",
                "Source retained with this attention path; the initial Auditum holds its capture provenance",
            )
        for c in p.get("comparisons", [])[:12]:
            a, b = memory(c.get("from_record_id")), memory(c.get("record_id"))
            identifiers.update(i for i in (a, b) if i)
            edge(
                a,
                b,
                "compare",
                c.get("reason") or "Recorded comparison; semantic agreement is not assumed",
            )
        for landmark in p.get("landmarks", [])[:16]:
            mid = memory(landmark.get("record_id"))
            if mid:
                nodes[mid]["landmark"] = True
        for index, inquiry in enumerate(p.get("direct_inquiries", [])[-8:]):
            pin = inquiry["requested"]
            identifiers.add(
                node(
                    f"inquiry:{p['id']}:{index}",
                    "attention",
                    "Text inquiry",
                    status="complete",
                    model=inquiry["effective_model"],
                    provider=pin["provider_id"],
                    harness_id=pin["harness_id"],
                    effort=inquiry["effort"],
                    detail="Interpretation of permitted listening accounts. No audio sent.",
                    href=href,
                )
            )
        decisions = p.get("decisions", [])[-8:]
        for d in decisions:
            result = d.get("decision") or {}
            move = result.get("next_move") or {}
            action = d.get("action") or move.get("action") or "undetermined"
            did = node(
                "attention:" + d["id"],
                "attention",
                action.replace("relisten", "Re-listen"),
                at=d.get("created_at"),
                status=d.get("status"),
                detail=text(result.get("summary")),
                reason=text(move.get("reason")),
                model=d.get("model_id"),
                provider=d.get("provider_id"),
                **(
                    dict(
                        harness_id=d["direct"]["requested"]["harness_id"],
                        effort=d["direct"]["effort"],
                    )
                    if d.get("direct")
                    else {}
                ),
                basis=text(d.get("basis")),
                href=href,
                findings=[
                    dict(kind=f.get("kind"), text=text(f.get("text")))
                    for f in result.get("findings", [])[:8]
                ],
            )
            identifiers.add(did)
            anchor = memory(d.get("record_id"))
            if anchor:
                identifiers.add(anchor)
            edge(
                anchor,
                did,
                "attention",
                "This listening record anchors the attention event",
            )
            for c in d.get("compared_records", [])[:8]:
                mid = memory(c.get("record_id"))
                if mid:
                    identifiers.add(mid)
                edge(
                    mid,
                    did,
                    "compare",
                    "The attention event explicitly compared this record",
                )
            for c in d.get("context_sources", [])[:4]:
                if c.get("kind") == "memory" and c.get("reference"):
                    mid = memory(c["reference"])
                    identifiers.add(mid)
                    edge(
                        mid,
                        did,
                        "context",
                        c.get("basis") or "Memory retrieved as context; influence is not assumed",
                    )
            if action != "stop":
                actual = next(
                    (m for m in p.get("moves", []) if m.get("decision_id") == d["id"]),
                    None,
                )
                state = actual.get("status") if actual else "proposed"
                proposed = not actual or state == "planned"
                applied = (actual or {}).get("source") or {}
                shaped = (
                    (actual or {}).get("circuit")
                    if isinstance((actual or {}).get("circuit"), dict)
                    else {}
                )
                aid = node(
                    "action:" + d["id"],
                    "action",
                    action,
                    status=state,
                    reason=text(move.get("reason")),
                    href=href,
                    model=applied.get("model_id"),
                    modality=applied.get("listening_mode") or applied.get("route_preset"),
                    detail="Proposed next move"
                    if proposed
                    else "Action retained in the listening path",
                    # A circuit's move: what it did, at which layer, with which ear, decided by whom.
                    **(
                        dict(
                            circuit_move=shaped.get("move"),
                            layer=shaped.get("layer"),
                            ear=shaped.get("primary"),
                            confidence=shaped.get("confidence"),
                            decider=shaped.get("decider"),
                            alternative_reading=text(shaped.get("alternative_reading")),
                            station=applied.get("ref") if applied.get("kind") == "radio" else None,
                            held=bool((actual or {}).get("window_lease")),
                        )
                        if shaped
                        else {}
                    ),
                )
                identifiers.add(aid)
                edge(
                    did,
                    aid,
                    "next_move",
                    move.get("reason"),
                    basis="proposed" if proposed else "recorded",
                    status=state,
                )
                if actual:
                    mid = memory(actual.get("record_id"))
                    if mid:
                        identifiers.add(mid)
                    edge(aid, mid, action, move.get("reason"), status=state)
                    # A generation move may produce audio instead of a new Auditum.
                    for sound in actual.get("sounds", []):
                        sid = "sound:" + sound["sound_id"]
                        if sid in nodes:
                            identifiers.add(sid)
                            edge(aid, sid, "generated", move.get("reason"), status=state)
        if isinstance(p.get("circuit"), dict):
            # The stations a circuit visited are signal marks; each record heard anew there is
            # tied to its station, so the map shows where the circuit went.
            for move in p.get("moves", [])[:48]:
                applied = move.get("source") or {}
                shaped = move.get("circuit") or {}
                if applied.get("kind") != "radio" or shaped.get("move") not in {
                    "switch_source",
                    "new_fragment",
                }:
                    continue
                sid = source(applied)
                mid = memory(move.get("record_id"))
                if sid and mid:
                    nodes[sid]["circuit_station"] = True
                    identifiers.update((sid, mid))
                    edge(
                        sid,
                        mid,
                        "source_input",
                        "A new window of this station, heard by the circuit",
                    )
            for move in p.get("moves", []):
                if move.get("action") == "generate" and isinstance(move.get("circuit"), dict):
                    for sound in move.get("sounds", []):
                        sid = "sound:" + sound.get("sound_id", "")
                        if sid in nodes:
                            nodes[sid]["circuit_sounding"] = True
        for index, move in enumerate(p.get("moves", [])[:24]):
            if move.get("decision_id"):
                continue
            a, b = memory(move.get("from_record_id")), memory(move.get("record_id"))
            identifiers.update(i for i in (a, b) if i)
            lid = node(
                "listening:" + p["id"] + ":" + str(index),
                "listening",
                (move.get("source") or {}).get("route_preset") or move.get("action"),
                status=move.get("status"),
                at=move.get("at"),
                model=(move.get("source") or {}).get("model_id"),
                modality=(move.get("source") or {}).get("listening_mode"),
                detail=text(move.get("detail")),
                reason=text(move.get("detail")),
                href=href,
            )
            identifiers.add(lid)
            edge(
                a,
                lid,
                move.get("action", "relisten"),
                move.get("detail"),
                status=move.get("status"),
            )
            edge(
                lid,
                b,
                "listened",
                "Record retained by this additional listening",
                status=move.get("status"),
            )
        if p.get("status") in ACTIVE:
            live = node(
                "activity:path:" + p["id"],
                "attention",
                "Active attention",
                status=p["status"],
                at=p.get("updated_at"),
                detail="This retained attention path is active",
                href=href,
            )
            identifiers.add(live)
            edge(
                memory(p.get("record_id")),
                live,
                "active_path",
                "Current record in the active attention path",
                status=p["status"],
            )
        # Forks belong to paths, not an arbitrarily chosen pair of LLM decisions.
        if p.get("parent_id") in {other["id"] for other in paths} or any(
            other.get("parent_id") == p["id"] for other in paths
        ):
            pid = node(
                "pathref:" + p["id"],
                "attention",
                "Retained attention path",
                status="retained",
                href=href,
                detail="Path identity and its recorded fork relationship",
                at=p.get("created_at"),
            )
            identifiers.add(pid)
            edge(
                pid,
                memory(p.get("record_ids", [None])[0] if p.get("record_ids") else None),
                "anchor",
                "First retained listening account in this path",
            )
        path_nodes[p["id"]] = identifiers
        trajectories.append(
            dict(
                id="attention:" + p["id"],
                label="Attention · " + text((p.get("source") or {}).get("label"), 90),
                kind="attention",
                status=p.get("status"),
                parent_id=p.get("parent_id"),
                at=p.get("created_at"),
                nodes=sorted(i for i in identifiers if i),
                href=href,
                reason=text(p.get("stopping_reason") or p.get("error")),
            )
        )

    runs = parts.get("control", {}).get("runs", [])[:30]
    run_nodes = {}
    for r in runs:
        opt, results = r.get("options", {}), r.get("results", {})
        s = opt.get("source") or {}
        src = source(s)
        lid = node(
            "listening:run:" + r["id"],
            "listening",
            s.get("route_preset") or "Listening",
            status=r.get("status"),
            at=r.get("created_at"),
            model=s.get("model_id"),
            modality=s.get("listening_mode"),
            detail=text(s.get("label")),
            stage=r.get("stage"),
            waiting_for=r.get("waiting_for"),
            href="/history?execution=run:" + quote(r["id"], safe=""),
        )
        ids = {src, lid}
        if opt.get("aperture"):
            aid = node(
                "aperture:" + r["id"],
                "aperture",
                opt["aperture"].get("mode"),
                status="requested",
                detail="Requested aperture; retained evidence holds the run-time support decision",
            )
            ids.add(aid)
            edge(aid, lid, "requested_aperture", "Explicit run option; not measured support")
        for pack in opt.get("packs", [])[:16]:
            if isinstance(pack, str):
                pid = node("pack:" + pack, "pack", pack, status="requested")
                ids.add(pid)
                edge(pid, lid, "requested_pack", "Pack selected for this run")
        edge(
            src,
            lid,
            "source",
            "Configured source for this listening run",
            status=r.get("status"),
        )
        path = results.get("reasoning_chain") or {}
        first = next(iter(path.get("record_ids", [])), None) or results.get("record_id")
        mid = memory(first)
        if mid:
            ids.add(mid)
            nodes[lid]["status"] = "complete"
            nodes[lid]["waiting_for"] = None
            edge(lid, mid, "listened", "Confirmed Auditum from this listening")
        shared = results.get("analysis_receipt") or {}
        if shared.get("reused"):
            producer = "listening:run:" + shared["producer_run_id"]
            node(producer, "listening", "Shared analysis", stub=True)
            edge(
                producer,
                lid,
                "shared_analysis",
                "Same analysis reused; not independent corroboration",
            )
            ids.add(producer)
        retrieval = results.get("acoustic_retrieval") or {}
        for candidate in retrieval.get("results", []):
            target = memory(candidate.get("record_id"))
            if not target and candidate.get("sound_id"):
                target = node(
                    "sound:" + candidate["sound_id"],
                    "sound",
                    candidate.get("title", "Acoustic candidate"),
                    stub=True,
                )
            if target:
                edge(
                    mid,
                    target,
                    "acoustic_hypothesis",
                    "CLAP resemblance; not proof of source identity",
                    basis="inferred",
                )
                ids.add(target)
        review = results.get("generation_review") or {}
        if review.get("record_id"):
            reviewed = memory(review["record_id"])
            ids.add(reviewed)
            for sound in results.get("sounds", [])[:1]:
                edge(
                    "sound:" + sound["sound_id"],
                    reviewed,
                    "generated_review",
                    "Listening to a generated descendant; not corroboration of its source",
                )
        if path.get("id"):
            ids.update(path_nodes.get(path["id"], []))
        # During reasoning, the path is saved before the run receives its final result.
        for p in paths:
            if p.get("parent_id") == r["id"]:
                ids.update(path_nodes.get(p["id"], []))
        for sound in results.get("sounds", []):
            sid = "sound:" + sound["sound_id"]
            if sid in nodes:
                ids.add(sid)
                # Carry only explicit sound / memory lineage into the process view.
                ids.update(
                    e["source"]
                    for e in edges.values()
                    if e["target"] == sid
                    and e["kind"] in {"audio_parent", "influence", "retention"}
                )
        run_nodes[r["id"]] = {i for i in ids if i}
        trajectories.append(
            dict(
                id="run:" + r["id"],
                label=text(s.get("label"), 100),
                kind="run",
                status=r.get("status"),
                at=r.get("created_at"),
                nodes=sorted(run_nodes[r["id"]]),
                href=nodes[lid]["href"],
                stage=r.get("waiting_for") or r.get("stage"),
                reason=text(r.get("error")),
            )
        )

    programs = parts.get("programs", {}).get("programs", [])
    programs = sorted(programs, key=lambda p: p.get("status") not in ACTIVE)[:24]
    all_explorations = []
    for p in programs:
        plan = p.get("plan") or {}
        ids = set()
        for rid in p.get("run_ids", []):
            ids.update(run_nodes.get(rid, []))
        if p.get("status") == "paused":
            # A coordinator paused at its checkpoint is not doing work, even if its
            # child run still has the broader lifecycle status 'running'.
            for identifier in ids:
                if identifier in nodes and nodes[identifier].get("status") == "running":
                    nodes[identifier]["status"] = "paused"
        for before, after in zip(p.get("run_ids", []), p.get("run_ids", [])[1:], strict=False):
            edge(
                "listening:run:" + before,
                "listening:run:" + after,
                "execution_order",
                "Next run in this retained chain or loop. Execution order alone does not establish influence.",
            )
        # Modulation receipts attach to the run whose options they resolved.
        events = p.get("events") or []
        modulation_events = [e for e in events if e.get("type") == "modulation"][-24:]
        run_of = {
            (e.get("cycle"), e.get("step")): e.get("run_id")
            for e in events
            if e.get("type") == "run"
        }
        for event in modulation_events:
            cycle, step = event.get("cycle"), event.get("step")
            identifier = node(
                f"modulation:{p['id']}:{cycle}:{step}",
                "modulation",
                "Modulation · cycle " + str(cycle) + " · step " + str(step),
                status="recorded",
                at=event.get("at"),
                detail=text(
                    "; ".join(
                        f"{change['destination']}: {change['from']} → {change['to']}"
                        for change in (event.get("applied") or [])[:4]
                    )
                    or "; ".join(
                        f"skipped {s['destination']}: {s['reason']}"
                        for s in (event.get("skipped") or [])[:4]
                    )
                    or "Sampled; no option changed",
                ),
                href="/history?execution="
                + plan.get("kind", "loop")
                + ":"
                + quote(p["id"], safe=""),
            )
            ids.add(identifier)
            run_id = run_of.get((cycle, step))
            if run_id:
                edge(
                    identifier,
                    "listening:run:" + run_id,
                    "modulation",
                    "Sampled control values chose this run's options",
                )
        for d in p.get("discoveries", [])[-3:] + (
            [p["discovery_current"]] if p.get("discovery_current") else []
        ):
            all_explorations.append((d, p["id"], ids))
        trajectories.append(
            dict(
                id=plan.get("kind", "loop") + ":" + p["id"],
                label=text(plan.get("name"), 100),
                kind=plan.get("kind"),
                status=p.get("status"),
                at=p.get("created_at"),
                parent_id=plan.get("parent_id"),
                swarm_id=p.get("swarm_id"),
                cycle=p.get("cycle"),
                cycles=plan.get("cycles"),
                stage=p.get("step"),
                nodes=ids,
                run_ids=p.get("run_ids", []),
                reason=text(p.get("stopping_reason")),
                href="/history?execution="
                + plan.get("kind", "loop")
                + ":"
                + quote(p["id"], safe=""),
            )
        )
    standalone = parts.get("discovery", {}).get("current")
    if standalone:
        all_explorations.append((standalone, None, set()))
    for d, parent, ids in all_explorations:
        eid = node(
            "exploration:" + d["id"],
            "attention",
            "Discovery",
            status=d.get("status"),
            at=d.get("created_at"),
            stage=d.get("waiting_for") or d.get("stage"),
            detail=text((d.get("options") or {}).get("direction") or "Open exploration"),
            reason=text(d.get("stage")),
            waiting_for=d.get("waiting_for"),
        )
        ids.add(eid)
        for c in d.get("candidates", [])[:20]:
            cid = node(
                "candidate:" + d["id"] + ":" + c["id"],
                "signal",
                c.get("title"),
                status=c.get("state"),
                source_kind=c.get("provider"),
                detail=text(c.get("description") or c.get("query")),
                at=d.get("created_at"),
            )
            ids.add(cid)
            edge(
                eid,
                cid,
                "discovered",
                c.get("query") or "Source candidate found during exploration",
            )
            heard = (c.get("listening") or {}).get("record_id")
            if heard:
                mid = memory(heard)
                ids.add(mid)
                edge(cid, mid, "listened", "Preview listening retained this Auditum")
            ids.update(path_nodes.get(c.get("reasoning_chain_id"), []))
        if not parent:
            trajectories.append(
                dict(
                    id="discovery:" + d["id"],
                    kind="discovery",
                    label="Discovery · "
                    + text(
                        (d.get("options") or {}).get("direction") or "Open exploration",
                        70,
                    ),
                    status=d.get("status"),
                    nodes=ids,
                    at=d.get("created_at"),
                    href="/stack#discovery",
                    reason=text(d.get("stage")),
                )
            )
    for t in trajectories:
        t["nodes"] = sorted(t["nodes"])
    for p in programs:
        if p.get("plan", {}).get("parent_id"):
            child = next((t for t in trajectories if t["id"].endswith(":" + p["id"])), None)
            if child:
                child["reason"] = child["reason"] or "Forked from a retained execution"

    # Adjacent records with the same saved tag form an interpretive archive topology.
    previous = {}
    for m in sorted(memories, key=lambda m: m.get("created_at") or ""):
        for tag in m.get("tags", [])[:2]:
            if isinstance(tag, str):
                mid = memory(m["akousma_id"])
                if tag in previous:
                    edge(
                        previous[tag],
                        mid,
                        "shared_label",
                        "Shared saved label: " + tag,
                        basis="derived",
                    )
                previous[tag] = mid
    for p in paths:
        if p.get("parent_id") in path_nodes:
            edge(
                "pathref:" + p["parent_id"],
                "pathref:" + p["id"],
                "fork",
                "Recorded fork of this attention path",
            )
    clean_edges = [e for e in edges.values() if e["source"] in nodes and e["target"] in nodes]
    return dict(
        nodes=list(nodes.values()),
        edges=clean_edges,
        trajectories=sorted(
            trajectories,
            key=lambda t: (t.get("status") in ACTIVE, t.get("at") or ""),
            reverse=True,
        ),
        counts=dict(
            memories=len(memories),
            sounds=len(sounds),
            listening_accounts=sum(m.get("listening_count") or 0 for m in memories),
            absences=sum(m.get("honest_absence_count") or 0 for m in memories),
            active_loops=sum(p.get("status") in ACTIVE for p in programs),
        ),
    )


class Feed:
    def __init__(self, readers):
        self.readers, self.cache, self.checked = readers, {}, {}
        self.errors, self.lock = {}, threading.Lock()
        self.observed = {}
        self.last = None
        self.last_at = 0

    def read(self, direct=()):
        with self.lock:
            tick = time.monotonic()
            if not direct and self.last and tick - self.last_at < 2:
                return deepcopy(self.last)
            due = {
                name: read
                for name, read in self.readers.items()
                if tick - self.checked.get(name, -100)
                >= (10 if name in {"memory", "library"} else 2)
            }
            with ThreadPoolExecutor(max_workers=6) as pool:
                jobs = {name: pool.submit(read) for name, read in due.items()}
                for name, job in jobs.items():
                    try:
                        result = job.result()
                        key = {
                            "memory": "records",
                            "library": "items",
                            "control": "runs",
                            "programs": "programs",
                            "attention": "chains",
                            "discovery": "runs",
                        }[name]
                        if not isinstance(result, dict) or not isinstance(result.get(key), list):
                            raise ValueError("Unexpected owner metadata")
                        # Reject malformed evidence before replacing this owner's last good reading.
                        project({name: result})
                        self.cache[name] = result
                        self.observed[name] = now()
                        self.errors.pop(name, None)
                    except Exception:
                        self.errors[name] = "unavailable"
                    self.checked[name] = tick
            inputs = self.cache
            if direct:
                local = self.cache.get("memory", {}).get("records", [])
                inputs = dict(
                    self.cache, memory={"records": direct_memory.merge_cards(local, direct, 81)}
                )
            value = project(inputs)
            value.update(
                observed_at=now(),
                parts={
                    name: dict(
                        state="stale"
                        if name in self.errors and name in self.cache
                        else "unavailable"
                        if name in self.errors
                        else "live",
                        cached=name in self.cache,
                        observed_at=self.observed.get(name),
                    )
                    for name in self.readers
                },
                window="Up to 80 recent memories, 100 sounds, 30 runs and 24 attention paths or programs. Referenced ancestors may lie outside this projection window.",
                memory_has_more=len(inputs.get("memory", {}).get("records", [])) > 80,
                attention_has_more=len(self.cache.get("attention", {}).get("chains", [])) > 24,
                programs_have_more=len(self.cache.get("programs", {}).get("programs", [])) > 24,
            )
            if not direct:
                self.last, self.last_at = value, tick
            return deepcopy(value)


def build_router(origins, get_control, get_programs, situated, get_discovery, get_transport=None):
    def call(owner, path):
        if owner not in origins:
            raise HTTPException(503, "Owner is not connected")
        return owner_request(origins[owner], path, timeout=4, response_limit=8 * 1024 * 1024)

    def state_with_limit(service, **kwargs):
        """Pass a read limit when the owner contract supports it.

        The compatibility branch is for older injected owner adapters; current
        Khipu services accept the limit and apply it in their database query.
        """
        parameters = inspect.signature(service.state).parameters
        if "limit" in parameters:
            kwargs["limit"] = 25
        return service.state(**kwargs)

    feed = Feed(
        dict(
            memory=lambda: call(
                "akousmata", "/api/records?app_filter=oida&accountable=true&limit=81"
            ),
            library=lambda: library_inventory(
                lambda path: call("germ", path), owner=origins.get("germ")
            ),
            control=lambda: get_control().state(),
            programs=lambda: state_with_limit(get_programs()),
            attention=lambda: state_with_limit(situated, recover=False),
            discovery=lambda: get_discovery().state(),
        )
    )
    router = APIRouter(prefix="/api/owner/observatory")

    @router.get("")
    def state(request: Request):
        # Never project a previously cached direct account on policy failure.
        workspace = direct_memory.reader(request)
        try:
            direct = direct_memory.recent_cards(
                lambda path: call("akousmata", path), workspace, origins, 81, request=request
            )
        except HTTPException:
            value = feed.read()
            value["parts"]["direct_memory"] = {"state": "unavailable", "cached": False}
        else:
            value = feed.read(direct) if direct else feed.read()
        if get_transport:
            store = get_transport().store
            snapshots = store.snapshots()[:64]
            entries = store.entries()[:64]
            for item in snapshots:
                value["nodes"].append(
                    dict(
                        id="snapshot:" + item["id"],
                        kind="snapshot",
                        label=item["name"],
                        status="retained",
                        at=datetime.fromtimestamp(item["created_at"], UTC).isoformat(),
                        detail="Immutable configuration revision " + str(item["revision"]),
                        href="/history",
                    )
                )
            snapshot_ids = {item["id"] for item in snapshots}
            for item in entries:
                aid = "agenda:" + item["id"]
                value["nodes"].append(
                    dict(
                        id=aid,
                        kind="agenda",
                        label=item["name"],
                        status="enabled" if item["enabled"] else "disabled",
                        detail="Pinned schedule; receipts remain in History",
                        href="/history",
                    )
                )
                if item["snapshot_id"] in snapshot_ids:
                    value["edges"].append(
                        dict(
                            id=aid + ":pin",
                            source="snapshot:" + item["snapshot_id"],
                            target=aid,
                            kind="configuration_pin",
                            basis="recorded",
                            reason="Exact snapshot revision pinned by the agenda entry",
                        )
                    )
        return value

    @router.get("/readiness-report/{identifier}")
    def readiness_report(identifier: str):
        """What a selected run would support publishing, and what it would not.

        Read-only. It publishes nothing and asks Akousmata what is granted for
        the record rather than assuming a grant exists.
        """
        from .observatory_export import ReadOnlyStore, audit_readiness

        try:
            run = get_control().get(identifier)
        except Exception:
            run = None
        if run is None:
            raise HTTPException(404, f"No retained run for {identifier!r}")

        store = None
        root = os.environ.get("AKOUSMATA_PATH")
        if root:
            try:
                store = ReadOnlyStore(root)
            except Exception:
                store = None  # an unreadable store is an unchecked grant, not a pass

        return audit_readiness(run, store=store)

    return router
