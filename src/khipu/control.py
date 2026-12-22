"""Compact, durable local runs over the same owners used by Stack."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from pydantic import ValidationError

from . import execution_cards, sqlite_util
from .external_access import check_audio, check_budget, check_text, external_audio, same_source
from .generator_selection import reason as generator_reason
from .generator_selection import recheck
from .harnesses import check_listener, require_run_harnesses
from .job_status import read_generation_job, settled_job
from .operations import BudgetEnded, observe
from .owners import checked_origin
from .run_contracts import Preset as Preset
from .run_contracts import RunOptions as RunOptions
from .run_contracts import Start as Start
from .run_planning import project_preview
from .source_inputs import COSMO_SOURCES, RADIOS, owner_request, refusal
from .specialists import check_specialists
from .transport import bind_worker


def _run_card(run):
    from .model_telemetry import model_telemetry

    summary = {k: v for k, v in run.items() if k not in {"reasoning_settings", "results"}}
    results = run.get("results") or {}
    summary["results"] = {
        k: results[k] for k in ("record_id", "summary", "generation_jobs") if k in results
    }
    return [summary, model_telemetry([], [run])["model_activity"]]


def now():
    return datetime.now(UTC).isoformat()


def record_evidence(record):
    """Counts a modulated loop may read back from a retained Auditum.

    Listening and honest-absence counts are evidence about the record, not about the
    sound; they are stored so a function modulator can react to them without the
    coordinator re-reading Akousmata at every boundary.
    """
    auditum = record.get("auditum")
    auditum = auditum if isinstance(auditum, dict) else {}
    listenings = auditum.get("listenings")
    absences = auditum.get("honest_absences")
    return dict(
        listening_count=len(listenings) if isinstance(listenings, list) else 0,
        absence_count=len(absences) if isinstance(absences, list) else 0,
        record_created_at=record.get("created_at") or record.get("recorded_at") or None,
    )


def invalid_configuration(exc: ValidationError) -> str:
    """Name the failing field by its path, never by its submitted value."""
    error = exc.errors(include_input=False)[0]
    path = ".".join(str(part) for part in error.get("loc", ()))
    return "Invalid run configuration: " + (f"{path}: " if path else "") + str(error["msg"])


class Stopped(Exception):
    pass


class RunService:
    def __init__(self, root, origins, listen, situated=None):
        from .ecology import SharedAnalysis

        self.shared_analysis = SharedAnalysis()
        self.root, self.origins, self.listen = Path(root), origins, listen
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.thread = None  # last started worker; read by tests and diagnostics only
        self.threads = {}
        self.events = {}
        self.situated = situated
        self.reserved_by = None
        self.guards = {}
        self.window_leases = {}
        with self.db() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, updated TEXT, payload TEXT)"
            )
            db.execute("CREATE INDEX IF NOT EXISTS idx_runs_updated ON runs(updated)")
            db.execute("CREATE TABLE IF NOT EXISTS presets (id TEXT PRIMARY KEY, payload TEXT)")
            execution_cards.install(db, "runs", _run_card)
            for rid, payload in db.execute(
                "SELECT id,payload FROM runs WHERE id IN (SELECT id FROM runs_cards WHERE status IN ('running','stopping'))"
            ).fetchall():
                run = json.loads(payload)
                if run["status"] in {"running", "stopping"}:
                    run.update(
                        status="needs_review",
                        error="Service restarted during this run. Retained results are below; inspect owners before running it again.",
                    )
                    db.execute("UPDATE runs SET payload=? WHERE id=?", (json.dumps(run), rid))
                    execution_cards.update(db, "runs", rid, _run_card(run))

    @contextmanager
    def db(self):
        from .sqlite_util import transaction

        with transaction(self.root / "control.sqlite3", timeout=15) as db:
            yield db

    def read_db(self):
        return sqlite_util.readonly(self.root / "control.sqlite3")

    def call(self, owner, path, payload=None, **kwargs):
        if owner not in self.origins:
            raise HTTPException(503, f"Connect {owner} before running this sequence")
        return owner_request(
            self.origins[owner],
            path,
            data=json.dumps(payload).encode() if payload is not None else None,
            **kwargs,
        )

    def save(self, run):
        with self.lock, self.db() as db:
            run["updated_at"] = now()
            event = self.events.get(run["id"])
            if event is not None and event.is_set() and run["status"] == "running":
                run["status"] = "stopping"
            db.execute(
                "INSERT OR REPLACE INTO runs VALUES (?,?,?)",
                (run["id"], run["updated_at"], json.dumps(run)),
            )

            execution_cards.update(db, "runs", run["id"], _run_card(run))

    def history_get(self, identifier):
        from .history_graph import stored_file

        return stored_file(self.root / "control.sqlite3", "runs", identifier)

    def get_many(self, identifiers):
        keys = list(dict.fromkeys(identifiers))
        if not keys:
            return {}
        with self.read_db() as db:
            return {
                rid: json.loads(raw)
                for rid, raw in db.execute(
                    "SELECT id,payload FROM runs WHERE id IN (SELECT value FROM json_each(?))",
                    (json.dumps(keys),),
                )
            }

    def get(self, identifier):
        with self.read_db() as db:
            row = db.execute("SELECT payload FROM runs WHERE id=?", (identifier,)).fetchone()
        if not row:
            raise HTTPException(404, "Run not found")
        return json.loads(row[0])

    def index(self, *, limit=None, text="", kind="all"):
        from .execution_index import read_index

        with self.read_db() as db:
            return read_index(
                db,
                "SELECT id,kind,title,status,created_at,count FROM runs_cards",
                limit=limit,
                text=text,
                kind=kind,
            )

    def state(self, *, summary=False):
        with self.read_db() as db:
            presets = [json.loads(r[0]) for r in db.execute("SELECT payload FROM presets")]
            if summary:
                cards = execution_cards.recent(db, "runs", 30, _run_card)
                activity = [a for _, events in cards for a in events]
                activity.sort(key=lambda a: a.get("timestamp") or "", reverse=True)
                return dict(
                    runs=[r for r, _ in cards], presets=presets, model_activity=activity[:200]
                )
            runs = [
                json.loads(r[0])
                for r in db.execute(
                    "SELECT payload FROM runs ORDER BY updated DESC,id DESC LIMIT 30"
                )
            ]
        return dict(runs=runs, presets=presets)

    def preflight(self, options):
        require_run_harnesses(
            options, getattr(getattr(self, "situated", None), "direct_text", None)
        )
        source = options.source.model_copy()
        external = check_audio(source)
        if external:
            check_budget(self.call("oida", "/reasoning/budget"))
        controls = self.call("oida", "/listening/options")
        check_specialists(source, controls)
        if check_audio(source, controls) and not external:
            check_budget(self.call("oida", "/reasoning/budget"))
        if source.kind != "cosmic":
            route = next(
                (
                    p
                    for p in controls["route_presets"]
                    if p["id"] == source.route_preset and p["enabled_by_default"]
                ),
                None,
            )
            if route is None and source.route_preset in {"auto", "auto-speech"}:
                # Oída falls back to basic whenever the audio decision model is off or unreachable.
                route = next(
                    (
                        p
                        for p in controls["route_presets"]
                        if p["id"] == "basic" and p["enabled_by_default"]
                    ),
                    None,
                )
            if not route:
                raise HTTPException(400, "Choose an available listening model and route")
            check_listener(source, route, controls)
            if source.listening_mode and source.listening_mode not in controls["controls"]["modes"]:
                raise HTTPException(400, "Choose an available listening modality")
        if source.kind == "radio" and (reason := refusal(source.ref)):
            raise HTTPException(403, reason)
        if source.kind == "file" and source.ref.startswith("arrival:"):
            # A dismissed or expired arrival is refused here, before a run exists.
            from .arrivals import ArrivalError, store

            try:
                store().listenable(source.ref)
            except ArrivalError as exc:
                raise HTTPException(exc.status, exc.detail) from exc
        circuit = getattr(options, "circuit", None)
        for station in circuit.stations if circuit is not None else []:
            if reason := refusal(station):
                raise HTTPException(403, reason)
        if source.kind == "radio" and source.ref not in {r["id"] for r in RADIOS}:
            registered = self.call("oida", "/sources/capture/registered").get("sources", [])
            if not any(row["id"] == source.ref for row in registered):
                raise HTTPException(400, "Register this radio with source consent first")
        if source.kind in {"library", "simulated"}:
            if not re.fullmatch(r"[a-f0-9]{64}", source.ref):
                raise HTTPException(400, "Choose a library sound")
            from .listening import resolved_digest

            location = self.call(
                "germ",
                (
                    "/workspace/simulated/sources/"
                    if source.kind == "simulated"
                    else "/library/audio/"
                )
                + source.ref
                + "/resolve",
            )
            source.expected_source_sha256 = resolved_digest(location, source.expected_source_sha256)
        if source.kind == "microphone":
            devices = self.call("oida", "/inputs/devices")["devices"]
            if not any(d["id"] == source.ref for d in devices):
                raise HTTPException(400, "Choose an available Mac input")
        if source.kind == "cosmic":
            signals = self.call("cosmoaudition", "/api/signals")["signals"]
            if not any(
                s["id"] == source.ref and s.get("sourceId") in COSMO_SOURCES for s in signals
            ):
                raise HTTPException(400, "Choose an available cosmic signal")
        if options.reasoning and not options.reasoning_harness:
            catalog = self.call("oida", "/reasoning/workspace/options")
            provider = next(
                (
                    p
                    for p in catalog["providers"]
                    if p["id"] == options.provider_id and p.get("enabled")
                ),
                None,
            )
            if not provider:
                raise HTTPException(409, "Enable the reasoning provider in Stack first")
            check_text(
                source,
                options.provider_id,
                options.model_id,
                locality=provider.get("locality"),
                context=dict(
                    memories="memory" in options.reasoning_context,
                    web="web" in options.reasoning_context,
                ),
            )
        if (
            options.decision is not None
            and options.decision.enabled
            and not options.decision_harness
        ):
            # T1/§5.1: the router is selected separately from the reasoner. A
            # decision provider must be connected; "rules" is always available.
            router_options = self.call("oida", "/reasoning/workspace/routing/options")
            available = {
                provider.get("id")
                for provider in router_options.get("providers", [])
                if isinstance(provider, dict) and provider.get("available")
            }
            wanted = options.decision.provider_id
            if wanted not in available:
                raise HTTPException(409, f"Enable the {wanted} decision provider in Stack first")
            decision = options.decision.model_dump()
            for prefix in ("", "fallback_") if options.decision.fallback == "provider" else ("",):
                provider = decision[prefix + "provider_id"]
                row = next((r for r in router_options["providers"] if r.get("id") == provider), {})
                check_text(
                    source,
                    provider,
                    decision[prefix + "model_id"],
                    locality=row.get("locality"),
                    decision=decision,
                )
        if options.generation != "off":
            catalog = self.call("germ", "/workspace/capabilities")
            entry = next(
                (m for m in catalog.get("generators", []) if m["id"] == options.generation_model),
                None,
            )
            if not entry or not entry.get("available"):
                raise HTTPException(503, "The selected generation model is unavailable")
            if problem := generator_reason(entry):
                raise HTTPException(409, problem)
            operation = options.generation_edit if options.generation == "audio" else "generate"
            if operation not in entry["operations"]:
                raise HTTPException(422, "Selected generator does not support this operation")
            # T7: the deployment's own range is the authority — Khipu's UI
            # constants are previews, never proof of support.
            if not (
                float(entry.get("min_duration", 0.1))
                <= float(options.duration)
                <= float(entry.get("max_duration", 380))
            ):
                raise HTTPException(
                    422,
                    f"Duration {options.duration}s is outside {options.generation_model}'s "
                    f"admitted range ({entry.get('min_duration')}–{entry.get('max_duration')} s)",
                )
            runner = self.call("germ", "/jobs/status")
            if runner["outstanding"] >= runner["capacity"]:
                raise HTTPException(409, "Generation queue is full")

        return source.expected_source_sha256

    def _prepare_policy(self, options, policy=None):
        if not self.situated:
            return policy
        if policy is None:
            policy = deepcopy(self.situated.policy())
        if hasattr(self.situated, "prepare"):
            check_policy = deepcopy(policy or {})
            check_policy.update(
                enabled=options.reasoning,
                provider_id=options.provider_id,
                model_id=options.model_id,
                context=dict(
                    memories="memory" in options.reasoning_context,
                    web="web" in options.reasoning_context,
                ),
                decision=options.decision.model_dump() if options.decision else None,
            )
            self.situated.prepare(options.source, check_policy)
        return policy

    def preview_plan(self, options: RunOptions) -> dict:
        """Derive the exact preview of the next admitted operation without starting work or side effects."""
        refusal_reasons: list[str] = []

        try:
            self.preflight(options)
            self._prepare_policy(options)
            preflight_valid = True
        except HTTPException as exc:
            preflight_valid = False
            refusal_reasons.append(str(exc.detail))

        source = options.source
        from .retention import resolve_effective_retention

        try:
            effective_retention = resolve_effective_retention(
                options.retention_mode,
                source,
                call=lambda p, **kw: self.call("oida", p, **kw),
                buffer_ttl=options.buffer_ttl_seconds,
            )
            if (
                options.retention_mode == "preserve"
                and effective_retention.get("status") == "constrained"
            ):
                refusal_reasons.append(f"Preservation refused: {effective_retention.get('reason')}")
        except Exception as exc:
            effective_retention = {
                "contract": "centaur/effective-retention/v1",
                "effective_mode": "do_not_preserve",
                "status": "error",
                "reason": str(exc),
            }
            refusal_reasons.append(f"Retention resolution failed: {exc}")

        cloud_budget_remaining_usd = None
        if source.audio_model and external_audio(source):
            try:
                b = self.call("oida", "/reasoning/budget")
                cloud_budget_remaining_usd = b.get(
                    "remaining_usd", b.get("balance", {}).get("remaining_usd")
                )
            except Exception as exc:
                logging.getLogger(__name__).debug(
                    "control: cloud budget lookup unavailable (%s)", type(exc).__name__
                )

        preview = project_preview(
            options,
            preflight_valid=preflight_valid,
            effective_retention=effective_retention,
            refusal_reasons=refusal_reasons,
            cloud_budget_remaining_usd=cloud_budget_remaining_usd,
            timestamp=now(),
        )
        # The circuit the run carries: whether it can run as one, and what it will not do.
        preview["circuit"] = self.circuit_readiness(options)
        return preview

    def circuit_stations(self) -> dict:
        """The stations a circuit may visit, with their terms and Oída's capture sources."""
        from .circuit_view import stations

        try:
            capture = self.call("oida", "/sources/capture").get("sources", [])
        except Exception:
            capture = None
        return stations(capture)

    def circuit_readiness(self, options: RunOptions) -> dict:
        from .circuit_view import readiness

        circuit = getattr(options, "circuit", None)
        if circuit is None or not circuit.enabled:
            return readiness(options, None, None)
        try:
            policy = self.situated.policy() if self.situated else None
        except Exception:
            policy = None
        return readiness(options, policy, self.circuit_stations())

    def _admitted(self, req, owner):
        """Raise unless this run may take a Control lane right now.

        Held under `self.lock`. Returns the prior run when the request id names one,
        so a repeated submission is idempotent rather than a second lane.
        """
        if self.reserved_by and owner != self.reserved_by:
            raise HTTPException(409, "A chain or loop currently owns Control")
        try:
            previous = self.get(req.request_id)
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
        else:
            if (
                RunOptions.model_validate(previous["options"]).model_dump()
                != req.options.model_dump()
            ):
                raise HTTPException(409, "This request ID already names a different run")
            return previous
        active = sum(t.is_alive() for t in self.threads.values())
        if (
            active
            and (not owner or not self.reserved_by or not self.reserved_by.startswith("swarm-"))
            or active >= 3
        ):
            raise HTTPException(409, "The available Control lanes are occupied")
        return None

    def start(
        self,
        req,
        *,
        owner=None,
        guard=None,
        policy=None,
        comparison_ids=None,
        request_origin=None,
        window_lease=None,
    ):
        from .agent_access import require_run_access
        from .run_contracts import checked_request_origin

        request_origin = checked_request_origin(request_origin)
        require_run_access(request_origin, req.options)
        if request_origin and request_origin.get("agent"):
            previous_guard = guard

            def guard(operation=None):
                if previous_guard:
                    previous_guard(operation)
                require_run_access(request_origin, req.options)

        with self.lock:
            previous = self._admitted(req, owner)
            if previous is not None:
                return previous
        # Preflight, the situated policy and its preparation are owner reads. They
        # happen outside the service lock so a slow owner cannot stall `get`, `save`
        # or the monitoring feed; admission is then re-checked under the lock.
        if (request_origin or {}).get(
            "ingress", "loopback"
        ) != "loopback" and req.options.source.external:
            raise HTTPException(403, "Only the local operator can grant external access")
        admitted_digest = self.preflight(req.options)
        policy = self._prepare_policy(req.options, policy)
        with self.lock:
            previous = self._admitted(req, owner)
            if previous is not None:
                return previous
            require_run_access(request_origin, req.options)
            if guard:
                self.guards[req.request_id] = guard
            if window_lease is not None:
                self.window_leases[req.request_id] = deepcopy(window_lease)
            self.events[req.request_id] = threading.Event()
            initiator = (
                getattr(req, "initiator_class", None)
                or getattr(req.options, "initiator_class", None)
                or (
                    "schedule_program_dispatch"
                    if owner and "program" in owner
                    else "operator_manual"
                )
            )
            run = dict(
                id=req.request_id,
                options=req.options.model_dump(),
                **({"admitted_source_sha256": admitted_digest} if admitted_digest else {}),
                execution_owner=owner,
                initiator_class=initiator,
                # Where the order entered (loopback or the tailnet origin) and, for a queued
                # one, which device and item. Absent on runs made before this was recorded.
                **({"request_origin": request_origin} if request_origin else {}),
                comparison_ids=list(dict.fromkeys(comparison_ids or []))[-8:],
                reasoning_settings=deepcopy(policy) if policy is not None else None,
                created_at=now(),
                updated_at=now(),
                status="running",
                stage="source",
                steps=[],
                results={},
                error=None,
            )
            self.save(run)
            self.thread = threading.Thread(target=bind_worker(self.work), args=(run,), daemon=True)
            self.threads[req.request_id] = self.thread
            self.thread.start()
            return deepcopy(run)

    def is_active(self, identifier):
        with self.lock:
            thread = self.threads.get(identifier)
            return bool(thread and thread.is_alive())

    def reconcile(self, identifier):
        # Reads retained owner jobs only; never submits or repeats a generation.
        with self.lock:
            run = self.get(identifier)
            if run["status"] in {"running", "stopping"}:
                raise HTTPException(409, "Wait for this run to settle")
            tickets = run["results"].get("generation_jobs") or []
            if not tickets and run["results"].get("generation_request_id"):
                retained = self.call(
                    "germ", "/jobs/requests/" + run["results"]["generation_request_id"]
                )
                tickets = retained.get("jobs") or []
                run["results"]["generation_jobs"] = tickets
                self.save(run)
            if not tickets:
                raise HTTPException(409, "No generation job is available to reconcile")
            outputs = []
            settled = []
            for ticket in tickets:
                job = read_generation_job(lambda path: self.call("germ", path), ticket["job_id"])
                if job["status"] != "done" or not settled_job(job):
                    raise HTTPException(
                        409, "Generation has not completed; inspect its job receipt"
                    )
                settled.append({"job_id": ticket["job_id"], "status": job["status"]})
                outputs.extend(
                    self.call("germ", "/workspace/jobs/" + ticket["job_id"] + "/sounds")["items"]
                )
            if not outputs:
                raise HTTPException(409, "No generated sound is available yet")
            run["results"]["sounds"] = outputs
            run["results"]["generation_outcomes"] = settled
            authority = run["results"].get("generation_authority")
            if authority:
                authority = {**authority, "execution_state": "rendered", "updated_at": now()}
                run["results"].update(generation_authority=authority, action_authority=authority)
                for sound in outputs:
                    sound["action_authority"] = authority
            # Artifact recovery does not prove source disposal or finish an
            # outstanding retention action. Keep that uncertainty explicit.
            retained = run.get("retention_receipt") or run["results"].get("retention_receipt")
            run["results"]["recovery_retention"] = {
                "checked_at": now(),
                "generated_artifacts": len(outputs),
                "source_retention_status": (retained or {}).get("status", "unverified"),
                "source_retention_reverified": False,
            }
            if not any(s["stage"] == "generation" for s in run["steps"]):
                run["steps"].append(
                    dict(
                        stage="generation",
                        at=now(),
                        detail="Recovered completed generation from its owner receipt",
                    )
                )
            review_pending = run["options"].get("review_generation") and (
                run["results"].get("generation_review", {}).get("status") != "complete"
            )
            run.setdefault("recovery_receipts", []).append(
                {
                    "at": now(),
                    "previous_status": run["status"],
                    "previous_error": run.get("error"),
                    "artifacts_recovered": True,
                    "outstanding_stages": ["generation_review"] if review_pending else [],
                }
            )
            run.update(
                status="needs_review" if review_pending else "complete",
                stage="generation_review" if review_pending else "complete",
                error="Generated audio recovered; required review remains unconfirmed"
                if review_pending
                else None,
                reconciled_at=now(),
            )
            self.save(run)
            return run

    def stage(self, run, stage):
        from .transport import checkpoint

        checkpoint()
        if run["id"] in self.guards:
            self.guards[run["id"]](None)
        event = self.events.get(run["id"])
        if event is not None and event.is_set():
            raise Stopped()
        if run["stage"] != stage or not run.get("stage_started_at"):
            run["stage_started_at"] = now()
        run["stage"] = stage
        self.save(run)

    def done(self, run, stage, detail):
        run["steps"].append(
            dict(
                stage=stage,
                at=now(),
                detail=detail,
                latency_ms=max(
                    0,
                    round(
                        (
                            datetime.now(UTC)
                            - datetime.fromisoformat(run.get("stage_started_at", run["created_at"]))
                        ).total_seconds()
                        * 1000
                    ),
                ),
            )
        )
        self.save(run)

    def poll(self, getter, terminal, seconds=900):
        deadline = time.monotonic() + seconds
        # Read soon, then less often: a short job is seen settled within a tenth of a second, a
        # long one is read about once a second, as before.
        pause = 0.1
        while time.monotonic() < deadline:
            value = getter()
            if value and (value.get("metrics") or {}).get("execution_state") in {
                "interrupted",
                "unknown",
            }:
                raise TimeoutError(
                    "Owner process was interrupted; inspect the retained job before any new generation"
                )
            if value and value.get("status") in terminal and settled_job(value):
                return value
            # An admitted owner action finishes before a stop takes effect.
            time.sleep(pause)
            pause = min(1.0, pause * 1.6)
        raise TimeoutError(
            "Owner operation is still unconfirmed. Inspect its retained job before starting another run."
        )

    def work(self, run):
        from . import owner_timing

        profile = owner_timing.begin()
        mic = None
        uncertain = False
        resource_context = None
        try:
            options = RunOptions.model_validate(run["options"])
            require_run_harnesses(
                options, getattr(getattr(self, "situated", None), "direct_text", None)
            )
            from .retention import (
                create_retention_receipt,
                resolve_effective_retention,
            )

            effective_retention = resolve_effective_retention(
                options.retention_mode,
                options.source,
                call=lambda p, **kw: self.call("oida", p, **kw),
                buffer_ttl=options.buffer_ttl_seconds,
            )
            run["effective_retention"] = effective_retention
            run["results"]["effective_retention"] = effective_retention
            from .authority import create_action_authority, resolve_generation_authority

            run_initiator = run.get("initiator_class", "operator_manual")
            run["results"]["initial_authority"] = create_action_authority(
                operation_type="listening",
                initiator_class=run_initiator,
                execution_state="admitted",
                authority_source=run_initiator,
            )
            self.save(run)

            if (
                options.retention_mode == "preserve"
                and effective_retention.get("status") == "constrained"
            ):
                raise HTTPException(
                    409,
                    f"Preservation refused: {effective_retention.get('reason')}. Select temporary buffer or do not preserve.",
                )

            source = options.source.model_copy(
                update={
                    "expected_source_sha256": run.get("admitted_source_sha256")
                    or options.source.expected_source_sha256,
                    "retain_library_audio": effective_retention["effective_mode"] == "preserve",
                    "retention_mode": effective_retention["effective_mode"],
                    "buffer_ttl_seconds": effective_retention.get("ttl_seconds"),
                }
            )
            from .resources import listening_slot, operation_context

            def checkpoint():
                if run["id"] in self.guards:
                    self.guards[run["id"]](None)
                if self.events[run["id"]].is_set():
                    raise Stopped()

            def waiting(queued):
                if queued and not run.get("queued_at"):
                    run["queued_at"] = now()
                elif not queued and run.get("queued_at"):
                    began = run.pop("queued_at")
                    run["steps"].append(
                        dict(
                            stage="queue",
                            at=now(),
                            detail=run.get("waiting_for"),
                            latency_ms=round(
                                (datetime.now(UTC) - datetime.fromisoformat(began)).total_seconds()
                                * 1000
                            ),
                        )
                    )
                run["waiting_for"] = (
                    (
                        "Shared generation gateway"
                        if run["stage"] == "generation"
                        else "Shared listening hardware"
                    )
                    if queued
                    else None
                )
                self.save(run)

            checkpoint.paused = getattr(self.guards.get(run["id"]), "paused", lambda: False)
            resource_context = operation_context(checkpoint, waiting)
            resource_context.__enter__()
            with listening_slot():
                self.stage(run, "source")
                if source.kind == "microphone":
                    state = self.call(
                        "oida",
                        "/inputs/start",
                        dict(device_id=source.ref, device_label=source.label),
                    )
                    mic = state["id"]
                    run["results"]["microphone_session_id"] = mic
                    self.save(run)
                    deadline = time.monotonic() + 45
                    target_seconds = min(10.0, max(1.0, float(source.seconds or 10.0)))
                    while time.monotonic() < deadline:
                        self.stage(run, "source")
                        state = self.call("oida", f"/inputs/{mic}/status", {})
                        if (
                            state.get("state") == "receiving"
                            and sum(c.get("duration", 0) for c in state.get("chunks", []))
                            >= target_seconds
                        ):
                            break
                        if state.get("error") or not state.get("active"):
                            raise ValueError(state.get("error") or "Mac input did not open")
                        time.sleep(1)
                    else:
                        raise ValueError("Mac input did not provide a listening window")
                    source = same_source(source, ref=mic)
                self.done(run, "source", source.label)
                self.stage(run, "listening")
                operation_id = "control-" + hashlib.sha256(run["id"].encode()).hexdigest()[:40]
                run["results"]["listening_operation_id"] = operation_id
                self.save(run)
                uncertain = True
                if run["id"] in self.guards:
                    self.guards[run["id"]]("listening")
                from .ecology import listen_shared
                from .operations import deadline_scope

                deadline = getattr(self.guards.get(run["id"]), "deadline_at", None)
                deadline = deadline() if callable(deadline) else None
                if deadline is not None:
                    # The owner may stop this listening at the deadline; the run must
                    # know it sent one to recognise that stop as settled.
                    run["results"]["listening_deadline_at"] = deadline
                # A circuit over a live station asks Oída to hold the first window too, so the
                # loop can hear it again before it moves (a window lease, thirty minutes at most).
                from .listening import WINDOW_LEASE

                circuit_first = (
                    source.kind == "radio"
                    and options.circuit is not None
                    and options.circuit.enabled
                    and bool(options.decision and options.decision.enabled)
                )
                explicit_lease = self.window_leases.get(run["id"])
                held = WINDOW_LEASE.set(
                    explicit_lease
                    if explicit_lease is not None
                    else (
                        {
                            "seconds": min(
                                1800.0,
                                max(30.0, (deadline or time.time() + 1800.0) - time.time()),
                            )
                        }
                        if circuit_first
                        else None
                    )
                )
                try:
                    with deadline_scope(deadline):
                        result, sharing = listen_shared(self, source, run, operation_id)
                finally:
                    WINDOW_LEASE.reset(held)
                if result.get("window_lease"):
                    run["results"]["window_lease"] = result["window_lease"]
                if result.get("window"):
                    run["results"]["window"] = result["window"]
                if result.get("arrival_receipt"):
                    # The run names the arrival and its digest; the sheet its sender declared
                    # stays in the arrival's own receipt.
                    receipt = result["arrival_receipt"]
                    run["results"]["arrival"] = {
                        key: receipt[key]
                        for key in (
                            "id",
                            "sha256",
                            "start_seconds",
                            "requested_seconds",
                            "effective_seconds",
                        )
                    }
                    if receipt.get("decoded"):
                        # Oída heard a decoded excerpt of the arrival: which, and where it lies.
                        run["results"]["arrival"]["decoded"] = receipt["decoded"]
                    if account := receipt.get("note_account"):
                        # The human account's id and whether it is linked; never the note itself.
                        run["results"]["arrival"]["note_account"] = {
                            k: account[k] for k in ("status", "human_akousma_id") if k in account
                        }
                    from .arrivals import ArrivalError, store

                    try:
                        store().link_run(receipt["id"], receipt["operation_id"], run["id"])
                    except (ArrivalError, OSError, sqlite3.Error):
                        # The listening is done and recorded; the receipt's back-reference is not.
                        run["results"]["arrival"]["linked"] = False
                run["results"]["analysis_receipt"] = sharing
            raw = result.get("result", {})
            # Radio acquisitions wrap the same gateway response once more.
            if isinstance(raw.get("result"), dict):
                raw = raw["result"]
            event = raw.get("listening_event") or raw.get("event") or {}
            memory = raw.get("memory") or event.get("memory") or {}
            rid = (
                memory.get("akousma_id")
                or memory.get("record_id")
                or raw.get("akousma_id")
                or event.get("akousma_id")
            )
            if not rid:
                raise ValueError(
                    "Listening returned without a confirmed Auditum reference. Inspect Memory before repeating."
                )
            run["results"]["record_id"] = rid
            # Reasoning may replace record_id with a later re-listening account.
            # Keep the account belonging to the initial owner operation distinct.
            run["results"]["listening_record_id"] = rid
            # Keep the owner's own receipt for this pass. The per-operation
            # acoustics view reads achieved values from here; without it the
            # view reports unknown rather than a default.
            provenance = event.get("pass_provenance")
            if isinstance(provenance, list) and provenance:
                run["results"]["pass_provenance"] = provenance
            timings = raw.get("timings")
            if isinstance(timings, dict) and isinstance(timings.get("stages"), list):
                # Where the owner says the listening's time went (oida/listen-timings/v1).
                run["results"]["listening_timings"] = {
                    "contract": timings.get("contract"),
                    "total_ms": timings.get("total_ms"),
                    "stages": [
                        {"stage": str(row.get("stage"))[:40], "ms": row.get("ms")}
                        for row in timings["stages"][:24]
                        if isinstance(row, dict)
                    ],
                }
            audio_route = event.get("audio_route")
            if isinstance(audio_route, dict):
                run["results"]["audio_route"] = {
                    k: audio_route[k]
                    for k in (
                        "kind",
                        "confidence",
                        "preset",
                        "primary_ear",
                        "model",
                        "evidence_status",
                    )
                    if k in audio_route
                }
            features = event.get("features")
            if isinstance(features, dict):
                run["results"]["features"] = {
                    key: value
                    for key, value in features.items()
                    if isinstance(value, int | float | str) and not isinstance(value, bool)
                }
            self.save(run)
            self.done(run, "listening", "Listening complete")
            self.stage(run, "memory")
            record = self.call("akousmata", "/api/records/" + rid)["record"]
            run["results"].update(record_evidence(record))
            route_info = record.get("route") or (record.get("auditum") or {}).get("route")
            if isinstance(route_info, dict):
                run["results"]["route"] = {
                    k: route_info[k]
                    for k in ("primary", "secondary", "corrective", "confidence", "router")
                    if k in route_info
                }
            run["results"].update(
                summary=str(
                    record.get("summary")
                    or (event.get("aggregate") or {}).get("short_summary")
                    or ""
                )[:6000],
                record_sha256=hashlib.sha256(
                    json.dumps(
                        record,
                        sort_keys=True,
                        separators=(",", ":"),
                        ensure_ascii=False,
                    ).encode()
                ).hexdigest(),
            )
            uncertain = False
            self.done(
                run,
                "memory",
                "Auditum saved; "
                + (
                    "audio clip retained in Library"
                    if effective_retention["effective_mode"] == "preserve"
                    else (
                        f"temporary buffer available until {effective_retention.get('available_until')}"
                        if effective_retention["effective_mode"] == "temp_buffer"
                        else "no audio clip retained"
                    )
                ),
            )
            if options.acoustic_retrieval != "off":
                self.stage(run, "retrieval")
                from .ecology import retrieve

                if run["id"] in self.guards:
                    self.guards[run["id"]]("acoustic retrieval")
                run["results"]["acoustic_retrieval"] = retrieve(
                    self, source, rid, options.acoustic_retrieval
                )
                self.done(
                    run,
                    "retrieval",
                    "Acoustic candidates " + run["results"]["acoustic_retrieval"]["status"],
                )
            policy = (
                deepcopy(run.get("reasoning_settings"))
                if run.get("reasoning_settings") is not None
                else self.situated.policy()
                if self.situated
                else {}
            )
            # T3: decision routing gates independently of the language reasoner;
            # the router's decisions carry the circuit with reasoning disabled.
            decision_settings = options.decision
            routing_enabled = bool(decision_settings and decision_settings.enabled)
            if options.reasoning or routing_enabled or policy.get("relistening", {}).get("enabled"):
                self.stage(run, "reasoning")
                uncertain = True
                if self.situated is None:
                    raise ValueError("Situated reasoning is not connected")
                policy.update(
                    enabled=options.reasoning,
                    provider_id=options.provider_id,
                    model_id=options.model_id,
                )
                policy.pop("decision", None)
                if routing_enabled:
                    policy["decision"] = decision_settings.model_dump()
                    if options.circuit is not None:
                        policy["circuit"] = options.circuit.model_dump()
                policy["context"] = dict(
                    sound=options.reasoning_sound,
                    memories="memory" in options.reasoning_context,
                    web="web" in options.reasoning_context,
                )
                guard = self.guards.get(run["id"])
                if guard and hasattr(guard, "limits"):
                    local = policy.setdefault("boundaries", {})
                    external = guard.limits
                    for key in ("time_seconds", "max_operations", "max_output_tokens"):
                        local[key] = min(local.get(key, external[key]), external[key])
                    scopes = ["source", "library", "discovery"]
                    local["scope"] = scopes[
                        min(
                            scopes.index(local.get("scope", "library")),
                            scopes.index(external["scope"]),
                        )
                    ]
                if options.attention is not None:
                    policy["attention"] = options.attention
                # A re-listening the circuit admits is bounded by the same window as the first
                # listening. Outside this scope it sent no deadline and Oída applied its own
                # 120 s per pass, which cut a field-route re-listening in a 2100 s window (S11,
                # 25 September).
                from .operations import deadline_scope

                deadline = getattr(self.guards.get(run["id"]), "deadline_at", None)
                deadline = deadline() if callable(deadline) else None
                direct = {}
                if options.decision_harness or options.reasoning_harness:
                    direct = dict(
                        direct=dict(
                            reasoning=options.reasoning_harness.model_dump()
                            if options.reasoning_harness
                            else None,
                            decision=options.decision_harness.model_dump()
                            if options.decision_harness
                            else None,
                            reasoning_effort=options.reasoning_effort,
                            decision_effort=options.decision_effort,
                            question=options.question,
                        ),
                        direct_stop=self.events[run["id"]],
                    )
                with deadline_scope(deadline):
                    # A circuit that names a session is a chain of loops; any other is one loop.
                    follow = getattr(self.situated, "follow_session", None) or self.situated.follow
                    chain = follow(
                        rid,
                        source,
                        policy=policy,
                        origin="control",
                        initial_provenance=run["results"].get("pass_provenance"),
                        parent_id=run["id"],
                        budget_scope_id=run.get("execution_owner") or run["id"],
                        checkpoint=lambda: self.stage(run, "reasoning"),
                        # The run's own generation stage sounds after the loop; inside the loop only
                        # a circuit that asks for soundings may generate, and listens back.
                        allow_generation=bool(
                            routing_enabled
                            and options.circuit is not None
                            and options.circuit.enabled
                            and options.circuit.sounding
                        ),
                        acoustic_candidates=run["results"].get("acoustic_retrieval"),
                        comparison_ids=run.get("comparison_ids", []),
                        admission=self.guards.get(run["id"]),
                        retention=effective_retention,
                        window_lease=run["results"].get("window_lease"),
                        **direct,
                    )
                run["results"]["reasoning_chain"] = chain
                self.save(run)
                uncertain = chain["status"] == "needs_review"
                asked = self.events.get(run["id"])
                if chain["status"] == "stopped" and asked is not None and asked.is_set():
                    # The stop this run was asked for reached its loop: the run stopped.
                    raise Stopped()
                if chain["status"] != "complete":
                    raise ValueError(chain.get("error") or "Reasoning path did not complete")
                rid = chain["record_id"]
                record = self.call("akousmata", "/api/records/" + rid)["record"]
                run["results"].update(record_evidence(record))
                run["results"].update(
                    record_id=rid,
                    summary=str(record.get("summary") or "")[:6000],
                    record_sha256=hashlib.sha256(
                        json.dumps(
                            record,
                            sort_keys=True,
                            separators=(",", ":"),
                            ensure_ascii=False,
                        ).encode()
                    ).hexdigest(),
                )
                if chain.get("direct_inquiries"):
                    run["results"]["direct_inquiries"] = chain["direct_inquiries"]
                if chain["decisions"]:
                    decision = chain["decisions"][-1]
                    run["results"].update(
                        reasoning_decision_id=decision["id"],
                        reasoning_answer=decision["decision"]["summary"],
                        reasoner=dict(
                            provider_id=decision["provider_id"],
                            model_id=decision.get("model_id"),
                        ),
                    )
                uncertain = False
                self.done(
                    run,
                    "reasoning",
                    "Situated decision and listening path saved separately",
                )
            if options.generation != "off":
                self.stage(run, "generation")
                from .authority import resolve_generation_authority
                from .resources import generation_slot

                run_initiator = run.get("initiator_class", "operator_manual")
                auth_record = resolve_generation_authority(
                    options=options,
                    run_initiator=run_initiator,
                    chain=run["results"].get("reasoning_chain"),
                    decision_id=run["results"].get("reasoning_decision_id"),
                    decision_summary=run["results"].get("reasoning_answer"),
                    execution_state="dispatched",
                )
                run["results"]["action_authority"] = auth_record
                run["results"]["generation_authority"] = auth_record
                if auth_record.get("independent_branch"):
                    run["results"]["independent_branches"] = [
                        {
                            "branch": "generation",
                            "initiator_class": auth_record["initiator_class"],
                            "reasoning_action": (
                                auth_record.get("decision_ref", {}).get("action", "stop")
                                if auth_record.get("decision_ref")
                                else "stop"
                            ),
                            "authority_source": auth_record["authority_source"],
                            "context_linkage": auth_record["context_linkage"],
                        }
                    ]
                self.save(run)

                with generation_slot():
                    # T7: one explicit context receipt keeps prompt selection,
                    # memory conditioning and audio conditioning distinct —
                    # "demonstrated influence" is never asserted here; the
                    # mapping is what a later comparison would test.
                    prompt_source = (
                        "reasoner-composed"
                        if run["results"].get("reasoning_answer") and options.direction.strip()
                        else "operator"
                        if options.direction.strip()
                        else "code-composed"
                    )
                    generation_context = dict(
                        contract="telar/generation-context/v1",
                        prompt_recipe=options.direction[:2000] or None,
                        prompt_source=prompt_source,
                        conditioning_mode=(
                            "audio"
                            if options.generation == "audio"
                            else "memory"
                            if options.generation in {"memory", "listening"}
                            else "none"
                        ),
                        selected_records=([rid] if options.generation in {"listening"} else []),
                        audio_references=list(options.generation_audio_keys),
                        reasoning_ref=run["results"].get("reasoning_decision_id"),
                        reasoning_answer=(
                            (run["results"].get("reasoning_answer") or "")[:2000] or None
                        ),
                        parent_source=dict(
                            kind=source.kind, ref=source.ref, route_preset=source.route_preset
                        ),
                    )
                    run["results"]["generation_context"] = generation_context
                    payload = dict(
                        mode=options.generation
                        if options.generation in {"audio", "prompt"}
                        else "memory",
                        model=options.generation_model,
                        edit=options.generation_edit
                        if options.generation == "audio"
                        else "variation",
                        inpaint_ranges=options.generation_ranges
                        if options.generation == "audio" and options.generation_edit == "inpaint"
                        else [],
                        synthesis=options.generation_synthesis
                        if options.generation_model.startswith("synth-")
                        else {},
                        music=options.generation_music
                        if options.generation_model == "ace-turbo"
                        else {},
                        prompt=options.direction,
                        duration=options.duration,
                        mutation=options.mutation,
                        steps=8
                        if options.generation_model
                        in {
                            "ace-turbo",
                            "synth-additive",
                            "synth-string",
                            "synth-chirp",
                            "synth-band-noise",
                            "synth-fm",
                            "synth-pulse",
                        }
                        else options.generation_steps,
                        cfg_scale=1
                        if options.generation_model
                        in {
                            "ace-turbo",
                            "synth-additive",
                            "synth-string",
                            "synth-chirp",
                            "synth-band-noise",
                            "synth-fm",
                            "synth-pulse",
                        }
                        else options.generation_guidance,
                        seed=options.generation_seed,
                        negative_prompt=""
                        if options.generation_model
                        in {
                            "ace-turbo",
                            "synth-additive",
                            "synth-string",
                            "synth-chirp",
                            "synth-band-noise",
                            "synth-fm",
                            "synth-pulse",
                        }
                        else options.generation_negative,
                        record_ids=[rid] if options.generation == "listening" else [],
                    )
                    if options.generation == "audio" and options.generation_audio_keys:
                        payload["sound_keys"] = options.generation_audio_keys
                    elif options.generation == "audio":
                        from .situated import retained_clip

                        clip = retained_clip(self.call, rid)
                        if not clip:
                            raise ValueError("No retained audio clip was linked to this listening")
                        payload["sound_keys"] = [clip["key"]]
                    # The authority record is Khipu's, and it stays here.
                    # GERM's render contract declares what a generator needs to
                    # attribute a job: which decision was delivered to it as
                    # context, and what that decision said. It declares no field
                    # for who authorized the run, and pushing one at it made
                    # every generation in a run fail its validation — found on
                    # 15 September, when the first run with generation after the
                    # authority receipts landed was refused by GERM. The receipt
                    # is written to the run either way, a few lines above and
                    # again when the sounds come back.
                    if run["results"].get("reasoning_decision_id"):
                        payload.update(
                            reasoning_decision_id=run["results"]["reasoning_decision_id"],
                            reasoning_summary=run["results"]["reasoning_answer"],
                        )
                    payload["request_id"] = run["id"] + "_generation"
                    run["results"]["generation_request_id"] = payload["request_id"]
                    self.save(
                        run
                    )  # Stable identity precedes dispatch and a possible lost acknowledgement.
                    recheck(lambda path: self.call("germ", path), payload)
                    uncertain = True
                    if run["id"] in self.guards:
                        self.guards[run["id"]]("generation")
                    with observe(
                        "generation request",
                        owner="germ",
                        model=options.generation_model,
                        reference=run["id"],
                    ):
                        receipt = self.call("germ", "/workspace/render", payload)
                    tickets = receipt["jobs"]
                    run["results"]["generation_jobs"] = tickets
                    self.save(run)
                    if not tickets:
                        uncertain = False
                        raise ValueError("Generation did not admit a job")
                    outputs = []
                    for ticket in tickets:

                        def get_job(ticket=ticket):
                            return read_generation_job(
                                lambda path: self.call("germ", path), ticket["job_id"]
                            )

                        job = self.poll(get_job, {"done", "error", "cancelled"}, seconds=1800)
                        run["results"].setdefault("generation_outcomes", []).append(
                            {"job_id": ticket["job_id"], "status": job["status"]}
                        )
                        self.save(run)
                        uncertain = False
                        if job["status"] != "done":
                            raise ValueError(job.get("error") or "Generation did not finish")
                        outputs.extend(
                            self.call(
                                "germ",
                                "/workspace/jobs/" + ticket["job_id"] + "/sounds",
                            )["items"]
                        )
                    if not outputs:
                        raise ValueError(
                            "Generation finished but no output is available in the library"
                        )
                    auth_record["execution_state"] = "rendered"
                    auth_record["updated_at"] = now()
                    for sound in outputs:
                        sound["action_authority"] = auth_record
                    run["results"]["sounds"] = outputs
                    run["results"]["action_authority"] = auth_record
                    run["results"]["generation_authority"] = auth_record
                    self.done(run, "generation", "Generated sound saved to Library")
            if options.review_generation and run["results"].get("sounds"):
                from .ecology import review_output

                review_output(self, run, source, options)
            run.update(status="complete", stage="complete")
        except (Stopped, BudgetEnded, InterruptedError):
            run.update(
                status="stopped",
                error="Stopped between steps; completed results are retained.",
            )
        except Exception as exc:
            # A returned 409 is not by itself a cancellation acknowledgement.
            # Only reconcile an explicitly stopped listening whose exact owner
            # call has returned and whose receipt confirms no publication.
            cancellation = None
            stop_event = self.events.get(run["id"])
            operation_id = run.get("results", {}).get("listening_operation_id")
            requested = stop_event is not None and stop_event.is_set()
            deadline_sent = run.get("results", {}).get("listening_deadline_at") is not None
            if (
                run.get("stage") == "listening"
                and (requested or deadline_sent)
                and isinstance(exc, HTTPException)
                and exc.status_code == 409
                and operation_id
                and not run["results"].get("record_id")
            ):
                try:
                    radio = (run.get("options") or {}).get("source", {}).get("kind") == "radio"
                    if radio:
                        # A radio listening is an acquisition; its receipt is kept there.
                        receipt = self.call(
                            "oida", "/sources/acquisitions/" + operation_id, timeout=5
                        )
                        settled = (
                            isinstance(receipt, dict)
                            and receipt.get("id") == operation_id
                            and not requested
                            and receipt.get("status") == "expired"
                            and receipt.get("reason_code") == "deadline"
                        )
                    else:
                        receipt = self.call("oida", "/operations/" + operation_id, timeout=5)
                        settled = (
                            isinstance(receipt, dict)
                            and receipt.get("contract") == "oida/operation-receipt/v1"
                            and receipt.get("id") == operation_id
                            and receipt.get("status") == "cancelled"
                            and (requested or receipt.get("reason") == "deadline")
                        )
                    if settled and not receipt.get("akousma_id") and not receipt.get("event_id"):
                        cancellation = dict(
                            requested=requested,
                            **({} if requested else {"deadline": True}),
                            owner_receipt=receipt,
                            basis=(
                                "owner request returned; exact cancellation receipt has no publication link"
                                if requested
                                else "the deadline Khipu sent passed; the exact owner receipt says so and has no publication link"
                            ),
                        )
                except (HTTPException, OSError, ValueError):
                    pass  # Unknown owner outcome stays under review.
            if cancellation is not None:
                run["results"]["listening_cancellation"] = cancellation
            from .listening import OwnerFailed, owner_failed

            if (
                cancellation is None
                and run.get("stage") == "listening"
                and isinstance(exc, OwnerFailed)
                and owner_failed(exc.receipt)
                and not run["results"].get("record_id")
            ):
                # The owner said the listening failed and published nothing: a known end.
                uncertain = False
                run["results"]["listening_failure"] = dict(
                    owner_receipt={
                        k: exc.receipt.get(k)
                        for k in ("id", "status", "reason", "finished_at")
                        if k in exc.receipt
                    },
                    basis="the owner answered that the listening failed and published nothing",
                )
            run.update(
                status="stopped"
                if cancellation is not None
                else "needs_review"
                if uncertain
                else "failed",
                error=str(getattr(exc, "detail", str(exc)))[:800],
            )
        finally:
            if mic:
                try:
                    self.call("oida", f"/inputs/{mic}/stop", {})
                except Exception:
                    run["cleanup_note"] = (
                        "Mac input could not be confirmed stopped; inspect Stack Sources."
                    )
            try:
                from .retention import create_retention_receipt

                eff = run.get("results", {}).get("effective_retention") or {}
                mode = eff.get("effective_mode") or "do_not_preserve"
                record_id = run.get("results", {}).get("record_id")
                clip_id = None
                if run.get("status") != "complete":
                    status = "unsettled"
                    detail = (
                        f"Run ended as {run.get('status')}. In-flight audio was left to its "
                        "owner; Khipu did not confirm its disposal."
                    )
                elif mode == "preserve":
                    # Verified, not assumed: ask the owner for the managed clip.
                    try:
                        from .situated import retained_clip

                        clip = retained_clip(self.call, record_id) if record_id else None
                    except Exception:
                        clip = None
                    if clip:
                        status = "retained"
                        clip_id = clip.get("key")
                        detail = "A managed Library clip is linked to this account."
                    else:
                        status = "unverified"
                        detail = (
                            "Preservation was requested, but no managed Library clip could be "
                            "found for this account. Inspect Memory before relying on it."
                        )
                elif mode == "temp_buffer":
                    status = "declared_buffer"
                    detail = (
                        f"A temporary buffer was declared until {eff.get('available_until')}. "
                        "No owner enforces that lifetime, so this states an intention rather "
                        "than a guarantee."
                    )
                else:
                    status = "unverified"
                    detail = (
                        "No durable copy was requested. Working audio belongs to the owner, "
                        "which did not report its disposal, so no deletion is claimed here."
                    )

                receipt = create_retention_receipt(
                    effective=eff,
                    status=status,
                    detail=detail,
                    retained_clip_id=clip_id,
                )
            except Exception as retention_error:
                receipt = create_retention_receipt(
                    effective=run.get("results", {}).get("effective_retention") or {},
                    status="unsettled",
                    detail=f"The retention receipt could not be written: {retention_error}",
                    error=str(retention_error),
                )
            run["retention_receipt"] = receipt
            run["results"]["retention_receipt"] = receipt
            run["results"]["owner_calls"] = profile.end()
            self.save(run)
            if resource_context:
                resource_context.__exit__(None, None, None)
            with self.lock:
                self.guards.pop(run["id"], None)
                self.window_leases.pop(run["id"], None)
                self.threads.pop(run["id"], None)
                self.events.pop(run["id"], None)


def build_router(origins, listen, situated=None):
    origins = {k: checked_origin(v) for k, v in origins.items()}
    router = APIRouter(prefix="/api/owner/control")
    service = None
    lock = threading.Lock()

    def get_service():
        nonlocal service
        with lock:
            if service is None:
                from .state_paths import station_path

                root = station_path("control")
                if root is None:
                    raise HTTPException(503, "Configure local storage for Control")
                service = RunService(root, origins, listen, situated)
            return service

    async def body(request):
        origin = request.headers.get("origin")
        if origin and origin != str(request.base_url).rstrip("/"):
            raise HTTPException(403, "Control requires the same origin")
        raw = bytearray()
        async with asyncio.timeout(20):
            async for part in request.stream():
                raw.extend(part)
                if len(raw) > 1024 * 1024:
                    raise HTTPException(413, "Control request is too large")
        return raw

    @router.get("/state")
    def state():
        return get_service().state()

    @router.get("/runs/{identifier}")
    def detail(identifier: str):
        return get_service().get(identifier)

    @router.post("/plan/preview")
    async def preview_plan(request: Request):
        raw = await body(request)
        try:
            opts = RunOptions.model_validate_json(raw)
        except ValidationError as exc:
            raise HTTPException(422, invalid_configuration(exc)) from exc
        return await asyncio.to_thread(get_service().preview_plan, opts)

    @router.get("/circuit/stations")
    def circuit_stations():
        return get_service().circuit_stations()

    @router.post("/circuit/score")
    async def circuit_score(request: Request):
        """The run a circuit score sets (its LISTENING.md text), and its digests. Nothing starts."""
        from .circuit_score import ScoreError, compile_text, run_options

        raw = await body(request)
        try:
            text = json.loads(raw).get("text")
            if not isinstance(text, str) or not text.strip() or len(text) > 64 * 1024:
                raise ValueError
        except (ValueError, AttributeError) as exc:
            raise HTTPException(
                422, 'Send the score\'s text as {"text": …}, at most 64 KiB'
            ) from exc
        try:
            score, _orientation, digests = compile_text(text)
            options = run_options(score, digests)
        except ScoreError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {
            "contract": "khipu/circuit-score-load/v1",
            "title": score.title,
            "purpose": score.purpose,
            **digests,
            "options": options,
            # For a supervisor that drives the session from outside Khipu; Khipu does not rest.
            "memory_rest": score.memory_rest.model_dump(mode="json") if score.memory_rest else None,
        }

    @router.post("/run")
    async def run(request: Request):
        raw = await body(request)
        try:
            req = Start.model_validate_json(raw)
        except ValidationError as exc:
            raise HTTPException(422, invalid_configuration(exc)) from exc
        from .operation_policy import agent_of, ingress

        origin = {"ingress": ingress(request)}
        if agent := agent_of(request):
            # An order that names its agent is model-proposed, whatever its body claims.
            from .agent_access import check_run_options

            if refusal := check_run_options(req.options):
                raise HTTPException(403, refusal)
            origin["agent"] = agent
            req = req.model_copy(update={"initiator_class": "model_proposed_admitted"})
        return await asyncio.to_thread(get_service().start, req, request_origin=origin)

    @router.post("/stop")
    async def stop(request: Request):
        raw = await body(request)
        try:
            identifier = json.loads(raw)["id"]
            if not isinstance(identifier, str):
                raise ValueError()
        except (ValueError, KeyError, TypeError):
            raise HTTPException(400, "Run ID required")

        def request_stop():
            s = get_service()
            with s.lock:
                run = s.get(identifier)
                if run["status"] in {"running", "stopping"}:
                    event = s.events.get(identifier)
                    if event is None:
                        raise HTTPException(
                            409, "This run has no live worker; inspect its retained receipt"
                        )
                    event.set()
                    run["status"] = "stopping"
                    s.save(run)
            return run

        return await asyncio.to_thread(request_stop)

    @router.post("/runs/{identifier}/reconcile")
    async def reconcile(identifier: str, request: Request):
        await body(request)
        return await asyncio.to_thread(get_service().reconcile, identifier)

    @router.post("/presets")
    async def preset(request: Request):
        raw = await body(request)
        try:
            req = Preset.model_validate_json(raw)
        except ValidationError as exc:
            raise HTTPException(422, "Choose a name and valid preset configuration") from exc

        def store():
            with get_service().db() as db:
                db.execute(
                    "INSERT OR REPLACE INTO presets VALUES (?,?)",
                    (req.id, json.dumps(req.model_dump())),
                )

        await asyncio.to_thread(store)
        return req.model_dump()

    router.get_service = get_service
    return router
