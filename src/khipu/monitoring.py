"""Read-only operational views; fixed owner probes and attributed usage only."""

import time
from concurrent.futures import ThreadPoolExecutor

from akousma.resource_admission import admission_status
from fastapi import APIRouter, HTTPException, Request

from .operation_policy import ingress
from .operations import now, recent, safe_error
from .programs import plan_summary
from .source_inputs import owner_request


def build_router(
    origins, get_control, get_programs, situated, get_transport=None, generation_ready=lambda: True
):
    router = APIRouter(prefix="/api/owner/monitoring")
    from .monitoring_events import CONTRACT
    from .monitoring_events import build_router as events_router

    events_router(origins, generation_ready, router=router)

    @router.get("/capabilities")
    def capabilities():
        def probe(item):
            owner, path = item
            try:
                value = owner_request(origins[owner], path, timeout=5, response_limit=512 * 1024)
                if (
                    not isinstance(value, dict)
                    or value.get("contract") != "listening-stack/capability-catalog/v1"
                    or value.get("owner") != owner
                ):
                    raise ValueError("Owner capability contract unavailable")
                return dict(owner=owner, status="available", catalog=value)
            except Exception as exc:
                return dict(owner=owner, status="unavailable", error=safe_error(exc))

        with ThreadPoolExecutor(max_workers=3) as pool:
            owners = list(
                pool.map(
                    probe,
                    [
                        ("oida", "/capabilities"),
                        ("germ", "/capabilities"),
                        ("akousmata", "/api/capabilities"),
                    ],
                )
            )
        return dict(owners=owners, admission=admission_status())

    @router.get("/state")
    def state(request: Request):
        control = get_control().state(summary=True)
        paths = situated.state(recover=False)["chains"]
        from .disclosure import monitoring_disclosure, without_withheld_paths

        # D-11: paths that depend on a decision Oída withholds are left out, and everything
        # computed from paths below is computed without them. If Oída cannot be asked, the
        # paths stay and monitoring_disclosure falls back to its all-or-nothing snapshot.
        filtered = without_withheld_paths(paths, origins) if "oida" in origins else None
        withheld, known = None, None
        if filtered:
            paths, decisions, dropped, known = filtered
            withheld = {"decisions": decisions, "paths": dropped}

        programs_service = get_programs()
        program_state = programs_service.state(summary=True)
        programs = program_state["programs"]
        # A service without modulation must not take the whole feed down.
        modulation = getattr(programs_service, "modulation_state", lambda: {})()
        operations = recent(120)
        swarms = programs_service.swarms(limit=10)
        run_ids = {a["run_ids"][-1] for swarm in swarms for a in swarm["agents"] if a["run_ids"]}
        runs = {}
        if run_ids:
            reader = get_control()
            if hasattr(reader, "get_many"):
                runs = reader.get_many(run_ids)
            else:
                for identifier in run_ids:
                    try:
                        runs[identifier] = reader.get(identifier)
                    except HTTPException as exc:
                        if exc.status_code != 404:
                            raise
        paths_by_parent = {}
        for position, path in enumerate(paths):
            paths_by_parent.setdefault(path.get("parent_id"), []).append(position)
        for swarm in swarms:
            for agent in swarm["agents"]:
                child = runs.get(agent["run_ids"][-1]) if agent["run_ids"] else None
                if child:
                    analysis_receipt = (child.get("results") or {}).get("analysis_receipt")
                    child = {
                        k: v
                        for k, v in child.items()
                        if k in {"id", "status", "stage", "waiting_for"}
                    }
                    if analysis_receipt:
                        child["analysis_receipt"] = analysis_receipt
                agent["current_run"] = child
                parents = set(agent["run_ids"])
                parents.update(d["id"] for d in agent.get("discoveries", []))
                if agent.get("discovery_current"):
                    parents.add(agent["discovery_current"]["id"])
                positions = sorted(i for key in parents for i in paths_by_parent.get(key, ()))
                agent["paths"] = [paths[i] for i in positions]
                # Live cards need current activity; full plans, events and evidence
                # remain in the dedicated History endpoint.
                agent.pop("reasoning_settings", None)
                agent.pop("initial_plan", None)
                agent.pop("discoveries", None)
                agent.pop("events", None)
                # A Swarm agent's plan carries a whole modulation rack; the live card
                # needs its shape, not its contents.
                agent["plan"] = plan_summary(agent["plan"])
                current = agent.get("discovery_current")
                if current:
                    agent["discovery_current"] = {
                        k: v
                        for k, v in current.items()
                        if k in {"id", "stage", "status", "waiting_for", "completed"}
                    }
            swarm.pop("request", None)
        decisions = [d for c in paths for d in c.get("decisions", [])]
        from .model_telemetry import direct_activity, model_telemetry

        telemetry = model_telemetry(paths, control["runs"])
        import sqlite3

        try:
            direct = direct_activity(request, origins)
        except (OSError, ValueError, sqlite3.Error):
            direct = []
            telemetry["direct_activity_state"] = "unavailable"
        telemetry["model_activity"] = sorted(
            telemetry["model_activity"] + control.pop("model_activity", []) + direct,
            key=lambda row: row.get("timestamp") or "",
            reverse=True,
        )[:200]
        reported = [d["usage"] for d in decisions if d.get("usage")]
        recorded_influences = []
        for swarm in swarms:
            for agent in swarm["agents"]:
                run = agent.get("current_run") or {}
                receipt = run.get("analysis_receipt") or {}
                if receipt.get("reused") and receipt.get("producer_run_id"):
                    recorded_influences.append(
                        dict(
                            swarm_id=swarm["id"],
                            source_run_id=receipt["producer_run_id"],
                            target_run_id=run.get("id"),
                            kind="shared_analysis",
                            basis="recorded",
                            reason="A retained analysis receipt records reuse; this is not independent corroboration.",
                        )
                    )
        is_loopback = ingress(request) == "loopback" or (
            getattr(request.state, "ingress", None) is None
            and ((request.client.host if request.client else "") or "")
            in {"127.0.0.1", "::1", "localhost", "testclient"}
        )
        result = dict(
            change_stream=dict(
                contract=CONTRACT, owner="oida", coverage="owner_journal", polling_required=True
            )
            if "oida" in origins and is_loopback
            else None,
            transport=get_transport().state() if get_transport else None,
            checked_at=now(),
            resource_admission=admission_status(),
            control=control,
            program_state=program_state,
            modulation=modulation,
            operations=operations,
            swarms=swarms,
            recorded_influences=recorded_influences[:100],
            programs=[
                dict(
                    id=p["id"],
                    status=p["status"],
                    name=p["plan"]["name"],
                    budget=p.get("budget"),
                    cycle=p["cycle"],
                    step=p["step"],
                    waiting_for=p.get("waiting_for"),
                )
                for p in programs
            ],
            runs=[
                dict(
                    id=r["id"],
                    status=r["status"],
                    stage=r["stage"],
                    waiting_for=r.get("waiting_for"),
                    steps=r["steps"],
                    error=r.get("error"),
                    source=r["options"]["source"],
                    record_id=r["results"].get("record_id"),
                    updated_at=r["updated_at"],
                )
                for r in control["runs"]
            ],
            paths=[
                dict(
                    id=c["id"],
                    status=c["status"],
                    origin=c["origin"],
                    record_id=c["record_id"],
                    budget=c.get("budget"),
                    error=c.get("error"),
                )
                for c in paths
            ],
            **telemetry,
            usage=dict(
                reported_decisions=len(reported),
                decisions=len(decisions),
                input_tokens=sum(u.get("input_tokens") or 0 for u in reported)
                if reported
                else None,
                output_tokens=sum(u.get("output_tokens") or 0 for u in reported)
                if reported
                else None,
                cost_usd=None,
                cost_status="Owner adapters do not report billing. Token totals cover only decisions with reported usage.",
            ),
            retention="Most recent 120 operational entries, 100 attention paths and 30 Control runs; full receipts remain in History.",
        )

        return monitoring_disclosure(
            result, origins, evidence=paths, withheld=withheld, known=known
        )

    @router.get("/diagnostics")
    def diagnostics():
        probes = [
            (owner, "/api/health" if owner == "akousmata" else "/health") for owner in origins
        ]

        def probe(item):
            owner, path = item
            start = time.monotonic()
            try:
                owner_request(origins[owner], path, timeout=4, response_limit=128 * 1024)
                return dict(
                    owner=owner,
                    status="reachable",
                    latency_ms=round((time.monotonic() - start) * 1000),
                )
            except Exception as exc:
                return dict(
                    owner=owner,
                    status="unavailable",
                    error=safe_error(exc),
                    latency_ms=round((time.monotonic() - start) * 1000),
                )

        with ThreadPoolExecutor(max_workers=4) as pool:
            return dict(
                checked_at=now(),
                probes=list(pool.map(probe, probes)),
                action="Read-only local owner checks; no models loaded or jobs retried",
            )

    return router
