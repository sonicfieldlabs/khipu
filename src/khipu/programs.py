"""Durable ordered chains and finite loops over the existing Control run service."""

import asyncio
import json
import re
import sqlite3
import threading
import time
from contextlib import closing, contextmanager
from copy import deepcopy
from urllib.parse import urlencode
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import ValidationError

from . import execution_cards, sqlite_util
from . import modulation as mod
from .discovery import DiscoveryOptions, DiscoveryService
from .operations import Budget, BudgetEnded, now, safe_error
from .program_contracts import Plan as Plan
from .program_contracts import Saved as Saved
from .program_contracts import Submit as Submit
from .program_contracts import SwarmSubmit as SwarmSubmit
from .resources import in_resource
from .run_contracts import RunOptions, Start
from .source_inputs import ANALYSABLE, COSMO_SOURCES
from .transport import bind_worker
from .windows import WindowMode, choose_window, effective_seconds

#: Choice destinations whose option lists must name something the owners offer.
CHOICE_CHECKS = {
    "listening.model_id": "listening model",
    "listening.route_preset": "listening route",
    "listening.listening_mode": "listening modality",
    "source.ref": "signal",
}


def role_policy(program):
    policy = deepcopy(program["reasoning_settings"])
    if (program["plan"].get("window") or {}).get("mode") == "listener_decides":
        policy.setdefault("rules", {})["adaptive_windows"] = True
    if program["plan"].get("role", "custom") != "custom":
        policy.setdefault("rules", {}).update(adaptive_analysis=True, adaptive_windows=True)
        policy["boundaries"] = deepcopy(program["plan"]["limits"])
    return policy


class CosmicReader:
    """Cached Cosmoaudition snapshot reads.

    A data read like Sources polling, never an admitted operation. Each signal is
    read at most every ten seconds, separately per mode — a fixture reading must
    never be served to a live source or the reverse. A failing read holds the last
    observation, annotated with how long it has been held so the modulation layer
    marks the sample stale instead of reporting it as current.
    """

    minimum_interval = 10.0

    def __init__(self, call, clock=time.monotonic):
        self.call = call
        self.clock = clock
        self._cache: dict[tuple[str, str], dict] = {}

    @staticmethod
    def _served(entry, moment):
        observation = entry["observation"]
        if observation is None or entry["ok"]:
            return observation
        return {**observation, "_held_seconds": max(0.0, moment - entry["fresh_at"])}

    def _providers(self):
        """Signal id to provider id, from Cosmoaudition's catalog, read at most every ten minutes."""
        moment = self.clock()
        cached = self._cache.get(("catalog", ""))
        if cached and moment - cached["read_at"] < 600:
            return cached["providers"]
        try:
            catalog = self.call("cosmoaudition", "/api/signals")
            providers = {
                item["id"]: item["sourceId"]
                for item in (catalog.get("signals") or [])
                if isinstance(item, dict)
                and isinstance(item.get("id"), str)
                and isinstance(item.get("sourceId"), str)
            }
        except Exception:
            providers = cached["providers"] if cached else {}
        self._cache[("catalog", "")] = dict(read_at=moment, providers=providers)
        return providers

    def __call__(self, signal_id, mode):
        moment = self.clock()
        key = (signal_id, mode)
        entry = self._cache.get(key)
        if entry and moment - entry["read_at"] < self.minimum_interval:
            return self._served(entry, moment)
        try:
            # A catalogued signal is read from its provider and matched by its own id. A
            # provider id (what plans named until 24 September) still reads that provider's
            # first signal, as before. Asking the snapshot for a signal id was refused as an
            # "unknown active source", and a provider with several signals always answered
            # with its first, whichever signal had been chosen.
            source = self._providers().get(signal_id)
            snapshot = self.call(
                "cosmoaudition",
                "/api/snapshot?" + urlencode({"mode": mode, "sources": source or signal_id}),
            )
            observation = next(
                (
                    item
                    for item in (snapshot.get("signals") or [])
                    if isinstance(item, dict)
                    and (
                        item.get("id") == signal_id if source else item.get("sourceId") == signal_id
                    )
                ),
                None,
            )
        except Exception:
            # Hold the last good reading rather than losing the source, but say so.
            if entry is not None and entry["observation"] is not None:
                entry = {**entry, "read_at": moment, "ok": False}
                self._cache[key] = entry
                return self._served(entry, moment)
            observation = None
        entry = dict(read_at=moment, fresh_at=moment, observation=observation, ok=True)
        self._cache[key] = entry
        return self._served(entry, moment)


def plan_summary(plan):
    """Enough of a plan for a live card. History keeps the whole thing.

    The feed is read every two seconds while anything runs, and a plan now holds
    sequencer arrays and routes; sending all of it to draw a status line is waste.
    """
    plan = plan or {}
    modulation = plan.get("modulation") or {}
    return dict(
        name=plan.get("name"),
        kind=plan.get("kind"),
        role=plan.get("role", "custom"),
        cycles=plan.get("cycles"),
        limits=plan.get("limits"),
        allow_generation=plan.get("allow_generation"),
        attention=plan.get("attention"),
        # Truthiness is all a card needs; the exploration's own options are its.
        discovery=bool(plan.get("discovery")),
        steps=[
            {"source": {"label": ((step.get("source") or {}).get("label"))}}
            for step in (plan.get("steps") or [])
        ],
        modulation=dict(
            enabled=bool(modulation.get("enabled")),
            sources=len(modulation.get("sources") or []),
            routes=len(modulation.get("routes") or []),
        )
        if modulation
        else None,
    )


def _program_card(value):
    return {
        **{
            k: v
            for k, v in value.items()
            if k
            in {
                "id",
                "status",
                "cycle",
                "step",
                "budget",
                "stopping_reason",
                "waiting_for",
                "updated_at",
            }
        },
        "plan": plan_summary(value.get("plan")),
    }


class ProgramService:
    def __init__(self, control):
        self.control = control
        self.root = control.root
        self.lock = threading.RLock()
        self.thread = None  # last started worker; read by tests and diagnostics only
        self.live = {}
        self.engines: dict[str, mod.Engine] = {}
        self.cosmic = CosmicReader(control.call)
        with self.db() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS programs (id TEXT PRIMARY KEY, updated TEXT, payload TEXT)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS chain_presets (id TEXT PRIMARY KEY, payload TEXT)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS modulation_presets (id TEXT PRIMARY KEY, payload TEXT)"
            )
            db.execute("CREATE TABLE IF NOT EXISTS swarms (id TEXT PRIMARY KEY, payload TEXT)")
            if not db.in_transaction:
                db.execute("BEGIN IMMEDIATE")
            execution_cards.install(db, "programs", _program_card)
            for identifier, payload in db.execute(
                "SELECT id,payload FROM programs WHERE id IN (SELECT id FROM programs_cards WHERE status IN ('running','pausing','paused','stopping'))"
            ).fetchall():
                value = json.loads(payload)
                if value["status"] in {"running", "pausing", "paused", "stopping"}:
                    value.update(
                        status="needs_review",
                        stopping_reason="Service restarted; admitted work is not replayed",
                    )
                    db.execute(
                        "UPDATE programs SET payload=? WHERE id=?",
                        (json.dumps(value), identifier),
                    )

                    execution_cards.update(db, "programs", identifier, _program_card(value))

    def read_db(self):
        return sqlite_util.readonly(self.root / "programs.sqlite3")

    @contextmanager
    def db(self):
        db = sqlite_util.connect(self.root / "programs.sqlite3", timeout=15, isolation_level="")
        try:
            with db:
                yield db
        finally:
            db.close()

    def save(self, program):
        with self.lock, self.db() as db:
            program["updated_at"] = now()
            db.execute(
                "INSERT OR REPLACE INTO programs VALUES (?,?,?)",
                (program["id"], program["updated_at"], json.dumps(program)),
            )

            execution_cards.update(db, "programs", program["id"], _program_card(program))

    def _program(self, db, identifier):
        row = db.execute("SELECT payload FROM programs WHERE id=?", (identifier,)).fetchone()
        if not row:
            raise HTTPException(404, "Chain or loop not found")
        return self._live_program(identifier, json.loads(row[0]))

    def _live_program(self, identifier, value):
        with self.lock:
            meter = self.live.get(identifier, {}).get("meter")
            if meter:
                value["budget"] = meter.snapshot()
        return value

    def history_get(self, identifier):
        from .history_graph import stored_file

        return stored_file(self.root / "programs.sqlite3", "programs", identifier)

    def history_swarm(self, identifier):
        from .history_graph import revision, stored_payload

        path = self.root / "programs.sqlite3"
        if not path.is_file():
            raise HTTPException(404, "Swarm storage is unavailable")
        with closing(
            sqlite3.connect(f"{path.absolute().as_uri()}?mode=ro", uri=True, timeout=5)
        ) as db:
            db.execute("BEGIN")  # one read snapshot for parent and agent membership
            value = stored_payload(db, "swarms", identifier)
            if len(value["agent_ids"]) > 200:
                raise HTTPException(413, "Swarm exceeds the 200-agent graph bound")
            value["agents"] = []
            for agent in value["agent_ids"]:
                try:
                    retained = stored_payload(db, "programs", agent)
                except HTTPException as exc:
                    if exc.status_code != 404:
                        raise
                    retained = {
                        "id": agent,
                        "status": "unavailable",
                        "unavailable": True,
                        "run_ids": [],
                        "discoveries": [],
                    }
                value["agents"].append(retained)
                revision(value)  # aggregate source bound, not 200 separate 8 MiB allowances
        statuses = {p["status"] for p in value["agents"]}
        value["status"] = (
            "running"
            if statuses & {"running", "pausing", "paused", "stopping"}
            else "needs_review"
            if statuses & {"needs_review", "failed", "unavailable"}
            else "stopped"
            if "stopped" in statuses
            else "complete"
        )
        return value

    def get(self, identifier):
        with self.read_db() as db:
            return self._program(db, identifier)

    def swarm(self, identifier, db=None):
        # The monitoring feed reads every swarm and every agent twice a second; one
        # connection serves the whole read instead of one per agent.
        if db is None:
            with self.read_db() as conn:
                return self.swarm(identifier, conn)
        row = db.execute("SELECT payload FROM swarms WHERE id=?", (identifier,)).fetchone()
        if not row:
            raise HTTPException(404, "Swarm not found")
        value = json.loads(row[0])
        value["agents"] = [self._program(db, i) for i in value["agent_ids"]]
        return self._swarm_status(value)

    @staticmethod
    def _swarm_status(value):
        statuses = {p["status"] for p in value["agents"]}
        value["status"] = (
            "running"
            if statuses & {"running", "pausing", "paused", "stopping"}
            else "needs_review"
            if statuses & {"needs_review", "failed"}
            else "stopped"
            if "stopped" in statuses
            else "complete"
        )
        return value

    def swarms(self, limit=None, *, summary=False, db=None):
        if db is None:
            with self.read_db() as conn:
                return self.swarms(limit, summary=summary, db=conn)
        if not db.in_transaction:
            db.execute("BEGIN")
        values = [
            json.loads(r[0])
            for r in db.execute(
                "SELECT payload FROM swarms ORDER BY rowid DESC LIMIT ?",
                (limit if limit is not None else -1,),
            )
        ]
        ids = list({i for value in values for i in value["agent_ids"]})
        if not ids:
            return [self._swarm_status(dict(value, agents=[])) for value in values]
        sql = (
            "SELECT id,status FROM programs_cards" if summary else "SELECT id,payload FROM programs"
        )
        agents = {
            key: dict(id=key, status=raw) if summary else self._live_program(key, json.loads(raw))
            for key, raw in db.execute(
                sql + " WHERE id IN (SELECT value FROM json_each(?))", (json.dumps(ids),)
            )
        }
        if len(agents) != len(ids):
            raise HTTPException(404, "Chain or loop not found")
        return [
            self._swarm_status(dict(value, agents=[agents[i].copy() for i in value["agent_ids"]]))
            for value in values
        ]

    def index(self, *, limit=None, text="", kind="all"):
        from .execution_index import read_index

        with self.read_db() as db:
            return read_index(
                db,
                """
                SELECT id,kind,title,status,created_at,count FROM programs_cards
                UNION ALL
                SELECT s.id,'swarm',json_extract(s.payload,'$.name'),
                    CASE
                      WHEN sum(p.status IN ('running','pausing','paused','stopping')) > 0 THEN 'running'
                      WHEN sum(p.status IN ('needs_review','failed')) > 0 THEN 'needs_review'
                      WHEN sum(p.status = 'stopped') > 0 THEN 'stopped'
                      ELSE 'complete' END,
                    json_extract(s.payload,'$.created_at'),count(p.id)
                FROM swarms s JOIN json_each(s.payload,'$.agent_ids') a
                    JOIN programs_cards p ON p.id=a.value GROUP BY s.id
            """,
                limit=limit,
                text=text,
                kind=kind,
            )

    def state(self, *, summary=False, limit=100):
        limit = max(1, min(int(limit), 100))
        with self.read_db() as db:
            db.execute("BEGIN")
            programs = (
                execution_cards.recent(db, "programs", limit, _program_card)
                if summary
                else [
                    json.loads(row[0])
                    for row in db.execute(
                        "SELECT payload FROM programs ORDER BY updated DESC,id DESC LIMIT ?",
                        (limit,),
                    )
                ]
            )
            return dict(
                programs=programs,
                swarms=[
                    {k: v[k] for k in ("id", "name", "status", "agent_ids")}
                    for v in self.swarms(limit=30, summary=True, db=db)
                ],
                presets=[
                    json.loads(row[0]) for row in db.execute("SELECT payload FROM chain_presets")
                ],
            )

    def _prepared_plan(self, plan, origin=None):
        from .agent_access import require_run_access

        # Pin the bytes reviewed for each later step without changing the
        # submitted plan used to recognize a retry of the same request.
        prepared = plan.model_copy(deep=True)
        for step in prepared.steps:
            require_run_access(origin, step)
            digest = self.control.preflight(step)
            if digest:
                step.source.expected_source_sha256 = digest
        self._validate_modulation(prepared)
        return prepared

    def start_swarm(self, request):
        # Owner catalog reads for every agent's every step happen before the service
        # locks; occupancy is checked again once they are held.
        identifier = "swarm-" + request.request_id
        try:
            prior = self.swarm(identifier)
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
        else:
            if SwarmSubmit.model_validate(prior["request"]).model_dump() != request.model_dump():
                raise HTTPException(409, "This request ID names a different Swarm")
            return prior
        prepared = [self._prepared_plan(plan) for plan in request.agents]
        with self.lock, self.control.lock:
            if self.control.reserved_by or any(t.is_alive() for t in self.control.threads.values()):
                raise HTTPException(
                    409, "Stop or finish the active execution before starting a Swarm"
                )
            policy = deepcopy(self.control.situated.policy()) if self.control.situated else {}
            self.control.reserved_by = identifier
            value = dict(
                id=identifier,
                name=request.name,
                created_at=now(),
                request=request.model_dump(),
                agent_ids=[],
            )
            for index, plan in enumerate(prepared):
                child = identifier + "-" + str(index + 1)
                self.start(
                    Submit(request_id=child, plan=plan),
                    owner=identifier,
                    deferred=True,
                    policy=policy,
                )
                value["agent_ids"].append(child)
            with self.db() as db:
                db.execute("INSERT INTO swarms VALUES (?,?)", (identifier, json.dumps(value)))
            for child in value["agent_ids"]:
                self.live[child]["thread"].start()
            return self.swarm(identifier)

    def _prior(self, request):
        """The program this request id already names, or None."""
        try:
            prior = self.get(request.request_id)
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            return None
        if (
            Plan.model_validate(prior.get("initial_plan", prior["plan"])).model_dump()
            != request.plan.model_dump()
        ):
            raise HTTPException(409, "This request ID names a different chain")
        return prior

    def start(self, request, *, owner=None, deferred=False, policy=None, request_origin=None):
        from .agent_access import require_run_access
        from .run_contracts import checked_request_origin

        request_origin = checked_request_origin(request_origin)
        prepared = request.plan
        if owner is None:
            # Owner reads before the service locks; a slow owner must not stall the
            # feed or another program's bookkeeping.
            prior = self._prior(request)
            if prior is not None:
                return prior
            prepared = self._prepared_plan(request.plan, request_origin)
        with self.lock, self.control.lock:
            prior = self._prior(request)
            if prior is not None:
                return prior
            if request_origin and request_origin.get("agent"):
                for step in prepared.steps:
                    require_run_access(request_origin, step)
            if owner is None:
                if self.control.reserved_by or any(
                    t.is_alive() for t in self.control.threads.values()
                ):
                    raise HTTPException(
                        409, "Control is already running; wait or stop the active work"
                    )
                if policy is None:
                    policy = (
                        deepcopy(self.control.situated.policy()) if self.control.situated else {}
                    )
                self.control.reserved_by = request.request_id
            elif owner != self.control.reserved_by or len(self.live) >= 3:
                raise HTTPException(409, "Swarm supports at most three active agents")
            program = dict(
                id=request.request_id,
                swarm_id=owner,
                **({"request_origin": request_origin} if request_origin else {}),
                plan=prepared.model_dump(),
                initial_plan=request.plan.model_dump(),
                created_at=now(),
                status="running",
                cycle=0,
                step=0,
                run_ids=[],
                events=[],
                stopping_reason=None,
                interventions=[],
                budget=None,
                relation_count=0,
                discoveries=[],
                reasoning_settings=deepcopy(policy or {}),
            )
            state = dict(
                program=program,
                cancel=threading.Event(),
                pause=threading.Event(),
                owner=owner or program["id"],
                discovery=None,
            )
            self.live[program["id"]] = state
            self.save(program)
            self._hold_arrivals(program)
            self.thread = state["thread"] = threading.Thread(
                target=bind_worker(self.work),
                args=(program,),
                daemon=True,
                name="agent-" + program["id"],
            )
            if not deferred:
                self.thread.start()
            return deepcopy(program)

    def _hold_arrivals(self, program, *, begin=True):
        """A program that listens to a delivered sound holds it from its first window to its
        last. Between two windows nothing else marks the arrival, and dismissing it there
        would refuse every window still to come. The hold ends with the program, and by
        itself once the program's time limit has passed if a restart took the program away."""
        refs = {
            str(((step or {}).get("source") or {}).get("ref") or "")
            for step in program["plan"].get("steps") or []
        }
        named = sorted(r.removeprefix("arrival:") for r in refs if r.startswith("arrival:"))
        if not named:
            return
        from .arrivals import ArrivalError, store
        from .compatibility import environment_value

        for identifier in named:
            try:
                arrivals = store()
                if begin:
                    limit = float((program["plan"].get("limits") or {}).get("time_seconds") or 0)
                    arrivals.program_begins(
                        identifier,
                        program["id"],
                        workspace_id=environment_value("KHIPU_WORKSPACE_ID"),
                        until=arrivals.clock() + max(limit, 600.0) + 600.0,
                    )
                else:
                    arrivals.program_ends(identifier, program["id"])
            except (ArrivalError, OSError, sqlite3.Error):
                pass  # The arrival is gone or no store is configured: each window says so.

    def _validate_modulation(self, plan):
        """Refuse route options the owners cannot honour, before anything is admitted.

        A modulated choice is only useful if the resolved option survives the same
        preflight a manual run passes. Checking the declared lists here turns what
        would be a failed step halfway through a loop into a refusal at submission.
        """
        modulation = getattr(plan, "modulation", None)
        # A disabled rack never resolves anything, so its draft is not held to this.
        if modulation is None or not modulation.enabled or not modulation.routes:
            return
        choices = [r for r in modulation.routes if r.options and r.destination in CHOICE_CHECKS]
        if not choices:
            return
        controls = self.control.call("oida", "/listening/options")
        allowed = {
            "listening.model_id": {
                m["id"]
                for m in controls.get("models", [])
                if isinstance(m, dict) and m.get("available")
            },
            "listening.route_preset": {
                r["id"]
                for r in controls.get("route_presets", [])
                if isinstance(r, dict) and r.get("enabled_by_default")
            },
            "listening.listening_mode": set((controls.get("controls") or {}).get("modes") or []),
        }
        for route in choices:
            if route.destination == "source.ref":
                self._validate_refs(plan, route)
                continue
            # An empty option means "leave the step's own value"; it needs no catalog.
            missing = [o for o in route.options if o and o not in allowed[route.destination]]
            if missing:
                raise HTTPException(
                    400,
                    f"Modulation route “{route.id}” names an unavailable "
                    f"{CHOICE_CHECKS[route.destination]}: " + ", ".join(sorted(missing)[:3]),
                )

    @staticmethod
    def _validate_refs(plan, route):
        """A signal route may reorder one kind of source; it may never change the kind.

        Radios and cosmic signals are fixed catalogs, so a wrong name is refused here.
        Library keys are only checked for shape: whether a retained sound still exists is
        the preflight's question, and a key that has since gone answers it at the boundary
        with a recorded refusal and the step as written.
        """
        kinds = {step.source.kind for step in plan.steps}
        if len(kinds) != 1:
            raise HTTPException(
                400, "A signal route needs every step to use the same kind of source"
            )
        kind = kinds.pop()
        if kind == "radio":
            known = {station["id"] for station in ANALYSABLE}
        elif kind == "cosmic":
            known = set(COSMO_SOURCES)
        elif kind == "library":
            known = {o for o in route.options if re.fullmatch(r"[a-f0-9]{64}", o)}
        else:
            raise HTTPException(
                400, f"A {kind} source cannot be chosen by modulation; use radio, library or cosmic"
            )
        missing = [o for o in route.options if o not in known]
        if missing:
            raise HTTPException(
                400,
                f"Modulation route “{route.id}” names an unavailable {kind} signal: "
                + ", ".join(sorted(missing)[:3]),
            )

    def intervention(self, identifier, action, attention=None):
        with self.lock:
            state = self.live.get(identifier)
            value = state["program"] if state else self.get(identifier)
            if action == "fork":
                plan = deepcopy(value["plan"])
                plan.update(name=("Fork · " + plan["name"])[:80], parent_id=identifier)
                if attention is not None:
                    plan["attention"] = deepcopy(attention)
                    for step in plan["steps"]:
                        step["attention"] = attention
                return dict(id=uuid4().hex, plan=plan)
            if not state or not state["thread"].is_alive():
                raise HTTPException(409, "This execution is finished; fork its configuration")
            if action == "pause":
                state["pause"].set()
                value["status"] = "pausing"
            elif action == "resume":
                state["pause"].clear()
                value["status"] = "running"
            elif action == "stop":
                state["cancel"].set()
                state["pause"].clear()
                for rid in value["run_ids"]:
                    if rid in self.control.events:
                        self.control.events[rid].set()
                value["status"] = "stopping"
            elif action == "redirect" and attention is not None:
                value["plan"]["attention"] = attention
                for step in value["plan"]["steps"]:
                    step["attention"] = attention
                # Also queue direction for an active attention path in the current child.
                runner = self.control.situated
                if runner and value.get("run_ids"):
                    for chain_id, entry in list(runner.live.items()):
                        if entry["chain"].get("parent_id") == value["run_ids"][-1]:
                            runner.intervene(chain_id, "redirect", attention)
            else:
                raise HTTPException(400, "Choose a valid execution intervention")
            exploration = state.get("discovery")
            if exploration and action == "redirect":
                with exploration.lock:
                    if exploration.active:
                        exploration.active["reasoning_settings"]["attention"] = attention
                        exploration.save(exploration.active)
                runner = self.control.situated
                if runner:
                    for chain_id, entry in list(runner.live.items()):
                        if entry["chain"].get("parent_id") == (exploration.active or {}).get("id"):
                            runner.intervene(chain_id, "redirect", attention)
            if (
                exploration
                and exploration.thread
                and exploration.thread.is_alive()
                and action in {"pause", "resume", "stop"}
            ):
                exploration.control(exploration.active["id"], action)
            value["interventions"].append(dict(type=action, attention=attention, at=now()))
            self.save(value)
            return deepcopy(value)

    @staticmethod
    def _last_run_evidence(last_run):
        """What the previous run leaves behind for a function modulator to read."""
        results = last_run.get("results") or {}
        steps = last_run.get("steps") or []
        latency = sum((s.get("latency_ms") or 0) for s in steps if isinstance(s, dict)) / 1000.0
        started = mod.observed_at(last_run.get("created_at"))
        ended = mod.observed_at(last_run.get("updated_at"))
        duration = (
            ended - started
            if started is not None and ended is not None and ended >= started
            else latency
        )
        recorded = mod.observed_at(results.get("record_created_at"))
        return dict(
            last_duration_seconds=duration,
            last_listening_count=results.get("listening_count") or 0,
            last_absences=results.get("absence_count") or 0,
            last_record_age_seconds=max(0.0, time.time() - recorded) if recorded else 0.0,
        )

    def _modulation_inputs(self, program, meter, cycle, index, stagnant, last_new):
        """The read-only feedback dictionary a boundary sample may use."""
        last_run = {}
        if program["run_ids"]:
            try:
                last_run = self.control.get(program["run_ids"][-1])
            except HTTPException:
                last_run = {}
        return mod.feedback(
            program=dict(
                cycle=cycle,
                step=index,
                plan=program["plan"],
                relation_count=program["relation_count"],
            ),
            budget=meter.snapshot(),
            last_run=last_run,
            extra=dict(
                stagnant_cycles=stagnant,
                relations_new_last_step=last_new,
                **self._last_run_evidence(last_run),
            ),
        )

    @staticmethod
    def _waiting_note(engine, samples):
        """The operator-facing reason a loop is holding at a closed trigger gate."""
        route = next(
            (r for r in engine.modulation.routes if r.destination == "program.trigger"), None
        )
        if route is None:
            return "Waiting for gate"
        sample = next((s for s in samples if s["source_id"] == route.source_id), None)
        if sample is None:
            return "Waiting for gate"
        detail = f"{sample['source_id']} {sample['value']:.2f} · gate {route.gate:.2f}"
        if route.edge != "level":
            return f"Waiting for {route.edge} edge · {detail}"
        return f"Waiting for gate · {detail}"

    def _modulation_gates(
        self, engine, program, meter, cycle, index, checkpoint, stagnant, last_new
    ):
        """Sample one boundary and honour the `program.*` gates.

        Returns (samples, gate_state, stop_route, seconds). While a trigger gate
        is closed the loop waits on the heartbeat — pausing, cancelling and the
        time window are honoured through `checkpoint`, and every heartbeat
        re-samples the sources. An interval waits in heartbeat slices. A stop
        gate ends the program with its recorded reason. `seconds` is the elapsed
        time of the admission itself, so slew smoothing and the receipt share one
        clock.
        """
        heartbeat = engine.modulation.clock.heartbeat_seconds

        def boundary():
            budget_state = meter.snapshot()
            samples = engine.sample(
                budget_state["elapsed_seconds"],
                cycle=cycle,
                step=index,
                inputs=self._modulation_inputs(program, meter, cycle, index, stagnant, last_new),
            )
            state = engine.gates(samples, seconds=budget_state["elapsed_seconds"])
            return samples, state, budget_state["elapsed_seconds"]

        samples, gate_state, seconds = boundary()
        if gate_state["trigger"] is False:
            program["waiting_for"] = self._waiting_note(engine, samples)
            self.save(program)
            try:
                while True:
                    time.sleep(heartbeat)
                    checkpoint()
                    samples, gate_state, seconds = boundary()
                    if gate_state["stop"]:
                        return samples, gate_state, gate_state["stop_route"], seconds
                    if gate_state["trigger"]:
                        break
            finally:
                program.pop("waiting_for", None)
                self.save(program)
        if gate_state["stop"]:
            return samples, gate_state, gate_state["stop_route"], seconds
        interval = gate_state["interval_seconds"]
        if interval:
            deadline = meter.snapshot()["elapsed_seconds"] + interval
            while True:
                remaining = deadline - meter.snapshot()["elapsed_seconds"]
                if remaining <= 0:
                    break
                time.sleep(min(heartbeat, remaining))
                checkpoint()
            seconds = meter.snapshot()["elapsed_seconds"]
        return samples, gate_state, None, seconds

    def _amend_modulation_event(self, program, applied, reason):
        """Record that the owners refused the resolved options; the step ran as written.

        The receipt keeps the sampled values and any parameter changes and moves the
        refused option changes into `skipped`, so History shows what was attempted and
        why it did not stand.
        """
        event = next(
            (e for e in reversed(program["events"]) if e.get("type") == "modulation"), None
        )
        if event is None:
            return
        event["skipped"] = [
            *(event.get("skipped") or []),
            *(
                {
                    "route_id": None,
                    "destination": change["destination"],
                    "reason": "refused by the owner preflight: " + reason,
                }
                for change in applied
            ),
        ]
        event["applied"] = [c for c in (event.get("applied") or []) if c not in applied]
        self.save(program)

    def _append_modulation_event(
        self, program, cycle, index, seconds, samples, applied, skipped, gate_state, engine
    ):
        routed = {r.destination for r in engine.modulation.routes}
        gates_event = {}
        if "program.trigger" in routed:
            gates_event["program.trigger"] = gate_state["trigger"]
        if "program.stop" in routed:
            gates_event["program.stop"] = gate_state["stop"]
        if "program.skip_step" in routed:
            gates_event["program.skip_step"] = gate_state["skip_step"]
        if "program.interval_seconds" in routed:
            gates_event["program.interval_seconds"] = gate_state["interval_seconds"]
        program["events"].append(
            dict(
                type="modulation",
                cycle=cycle + 1,
                step=index + 1,
                at=now(),
                t=round(seconds, 3),
                samples=samples,
                applied=applied,
                gates=gates_event,
                skipped=skipped,
            )
        )
        self.save(program)

    def work(self, program):
        state = self.live[program["id"]]
        meter = Budget(program["plan"]["limits"])
        state["meter"] = meter
        seen = set()
        stagnant = 0
        engine = None
        generator_range = None
        # T8: capability limits come first — the selected generator's admitted
        # range is read once from GERM when the plan permits generation, and
        # every modulation boundary validates against it.
        if program["plan"].get("allow_generation"):
            try:
                capabilities = self.control.call("germ", "/workspace/capabilities")
                entry = next(
                    (
                        g
                        for g in capabilities.get("generators", [])
                        if g["id"]
                        == next(
                            (
                                s["generation_model"]
                                for s in program["plan"].get("steps", [])
                                if s.get("generation_model")
                            ),
                            None,
                        )
                    ),
                    None,
                )
                if entry is not None:
                    generator_range = dict(
                        min_duration=entry.get("min_duration", 0.1),
                        max_duration=entry.get("max_duration", 380.0),
                    )
            except Exception:
                generator_range = None  # the range is a refinement, not a gate
        modulation_plan = program["plan"].get("modulation")
        if modulation_plan and modulation_plan.get("enabled"):
            engine = mod.Engine(
                mod.Modulation.model_validate(modulation_plan),
                program_id=program["id"],
                cosmic_reader=self.cosmic,
                steps_per_cycle=max(1, len(program["plan"].get("steps") or [1])),
            )
            self.engines[program["id"]] = engine
        last_new = 0

        last_save = {"at": 0.0, "status": None, "used": -1}

        def persist(force=False):
            # Resource waits call the checkpoint ~10x per second; only write when
            # something changed or at least a second passed.
            changed = program["status"] != last_save["status"] or meter.used != last_save["used"]
            if force or changed or time.monotonic() - last_save["at"] >= 1.0:
                program["budget"] = meter.snapshot()
                self.save(program)
                last_save.update(at=time.monotonic(), status=program["status"], used=meter.used)

        def checkpoint(operation=None):
            from .transport import checkpoint as station_checkpoint

            station_checkpoint()
            meter.check()
            if state["cancel"].is_set():
                raise InterruptedError("Operator stopped the execution")
            while state["pause"].is_set() and not in_resource():
                program["status"] = "paused"
                persist()
                meter.check()
                if state["cancel"].wait(0.2):
                    raise InterruptedError("Operator stopped the execution")
            program["status"] = "running"
            if operation:
                meter.admit(operation)
            persist(force=bool(operation))

        checkpoint.limits = meter.limits.model_dump()
        checkpoint.paused = state["pause"].is_set
        checkpoint.deadline_at = meter.deadline_at
        try:
            for cycle in range(program["plan"]["cycles"]):
                program["cycle"] = cycle + 1
                cycle_relations = set()
                if program["plan"].get("discovery"):
                    checkpoint()
                    if meter.used >= meter.limits.max_operations:
                        raise BudgetEnded(
                            "Compute operation budget reached; no further work admitted"
                        )
                    exploration = DiscoveryService(
                        self.root / "agents" / program["id"],
                        self.control.origins,
                        self.control.listen,
                        situated=self.control.situated,
                    )
                    state["discovery"] = exploration
                    policy = deepcopy(program["reasoning_settings"])
                    policy["boundaries"] = program["plan"]["limits"]
                    policy.setdefault("rules", {})["generate"] = bool(
                        policy.get("rules", {}).get("generate")
                        and program["plan"]["allow_generation"]
                    )
                    if program["plan"].get("attention"):
                        policy["attention"] = program["plan"]["attention"]
                    config = deepcopy(program["plan"]["discovery"])
                    if program["plan"].get("window"):
                        config["window"] = program["plan"]["window"]
                        config["window_modulation"] = None
                    previous = program["discoveries"][-1] if program["discoveries"] else None
                    if previous and config["memory"]:
                        heard = [
                            c["listening"]["record_id"]
                            for c in previous["candidates"]
                            if c.get("listening", {}).get("record_id")
                        ]
                        if heard:
                            config["seed_id"] = heard[-1]
                    if engine is not None:
                        samples, gate_state, stop_route, seconds = self._modulation_gates(
                            engine, program, meter, cycle, 0, checkpoint, stagnant, last_new
                        )
                        if stop_route:
                            program["stopping_reason"] = "Modulation stop condition · " + stop_route
                            break
                        if gate_state["skip_step"]:
                            self._append_modulation_event(
                                program,
                                cycle,
                                0,
                                seconds,
                                samples,
                                list(engine.last_parameter_changes),
                                [],
                                gate_state,
                                engine,
                            )
                            continue
                        config, applied, skipped = engine.apply_discovery(
                            config, samples, seconds=seconds
                        )
                        self._append_modulation_event(
                            program,
                            cycle,
                            0,
                            seconds,
                            samples,
                            [*engine.last_parameter_changes, *applied],
                            skipped,
                            gate_state,
                            engine,
                        )
                    if (program["plan"].get("window") or {}).get("mode") == "range":
                        # The program rack has already sampled this cycle.
                        config["seconds"] = min(
                            config["window"]["maximum"],
                            max(config["window"]["minimum"], config["seconds"]),
                        )
                        config["window"] = {**config["window"], "mode": "fixed"}
                        config["window_modulation"] = None
                    result = exploration.start(
                        DiscoveryOptions.model_validate(config),
                        policy=policy,
                        guard=checkpoint,
                        parent_id=program["id"],
                    )
                    # The exploration is polled five times a second; the program row is
                    # only rewritten when that poll actually says something new.
                    progress = None
                    while exploration.thread.is_alive():
                        current = exploration.get(result["id"])
                        marker = (
                            current.get("stage"),
                            current.get("status"),
                            current.get("waiting_for"),
                            current.get("completed"),
                        )
                        if marker != progress:
                            progress = marker
                            program["discovery_current"] = current
                            self.save(program)
                        time.sleep(0.2)
                    result = exploration.get(result["id"])
                    program["discoveries"].append(result)
                    program.pop("discovery_current", None)
                    self.save(program)
                    if result["status"] not in {"complete", "exhausted"}:
                        checkpoint()
                        raise ValueError("Discovery ended with " + result["status"])
                    for candidate in result["candidates"]:
                        from .ecology import relation_keys

                        path = (
                            self.control.situated.get(candidate["reasoning_chain_id"])
                            if candidate.get("reasoning_chain_id")
                            else {}
                        )
                        cycle_relations.update(relation_keys(path))
                stop_route = None
                for index in range(len(program["plan"]["steps"])):
                    checkpoint()
                    if meter.used >= meter.limits.max_operations:
                        raise BudgetEnded(
                            "Compute operation budget reached; no further work admitted"
                        )
                    options = RunOptions.model_validate(program["plan"]["steps"][index])
                    if program["plan"].get("attention"):
                        options.attention = program["plan"]["attention"]
                    if not program["plan"]["allow_generation"] and options.generation != "off":
                        raise ValueError("Generation is outside this execution's permissions")
                    samples: list = []
                    applied: list = []
                    skipped: list = []
                    gate_state: dict = {}
                    if engine is not None:
                        samples, gate_state, stop_route, seconds = self._modulation_gates(
                            engine, program, meter, cycle, index, checkpoint, stagnant, last_new
                        )
                        if stop_route:
                            program["stopping_reason"] = "Modulation stop condition · " + stop_route
                            break
                        if gate_state["skip_step"]:
                            self._append_modulation_event(
                                program,
                                cycle,
                                index,
                                seconds,
                                samples,
                                list(engine.last_parameter_changes),
                                [],
                                gate_state,
                                engine,
                            )
                            continue
                        if meter.used >= meter.limits.max_operations:
                            # A decision admitted during sampling may have spent
                            # the budget; record its receipt and stop cleanly.
                            self._append_modulation_event(
                                program,
                                cycle,
                                index,
                                seconds,
                                samples,
                                list(engine.last_parameter_changes),
                                [],
                                gate_state,
                                engine,
                            )
                            raise BudgetEnded(
                                "Compute operation budget reached; no further work admitted"
                            )
                        written_ref = options.source.ref
                        options, applied, skipped = engine.apply(
                            options,
                            samples,
                            plan={
                                **program["plan"],
                                **({"generator_range": generator_range} if generator_range else {}),
                            },
                            seconds=seconds,
                        )
                        if options.source.kind == "library" and options.source.ref != written_ref:
                            # A signal route explicitly selects a different sound.
                            # Use its own pin, or resolve it at run admission.
                            options.source.expected_source_sha256 = next(
                                (
                                    step["source"]["expected_source_sha256"]
                                    for step in program["plan"]["steps"]
                                    if step["source"]["ref"] == options.source.ref
                                    and step["source"].get("expected_source_sha256")
                                ),
                                None,
                            )
                        self._append_modulation_event(
                            program,
                            cycle,
                            index,
                            seconds,
                            samples,
                            [*engine.last_parameter_changes, *applied],
                            skipped,
                            gate_state,
                            engine,
                        )
                        if any(
                            change["destination"].startswith("attention.") for change in applied
                        ):
                            runner = self.control.situated
                            if runner and program["run_ids"]:
                                for chain_id, entry in list(runner.live.items()):
                                    if entry["chain"].get("parent_id") == program["run_ids"][-1]:
                                        runner.intervene(chain_id, "redirect", options.attention)
                    window = WindowMode.model_validate(program["plan"].get("window") or {})
                    requested = options.source.seconds
                    proposed = (
                        choose_window(window, requested, f"{cycle}:{index}")
                        if window.mode != "range"
                        else min(window.maximum, max(window.minimum, requested))
                    )
                    effective = effective_seconds(
                        proposed,
                        window.maximum if window.mode != "fixed" else None,
                        meter.limits.time_seconds - (time.monotonic() - meter.started),
                        20 if options.source.kind == "microphone" else None,
                    )
                    options.source = options.source.model_copy(
                        update={
                            "seconds": effective,
                            "window_bounds": [window.minimum, window.maximum]
                            if window.mode != "fixed"
                            else options.source.window_bounds,
                        }
                    )
                    if program["plan"].get("window") or effective != requested:
                        program["events"].append(
                            dict(
                                type="window",
                                cycle=cycle,
                                step=index,
                                requested_seconds=requested,
                                effective_seconds=effective,
                                status="provisional_admission",
                                policy=window.model_dump(),
                            )
                        )
                    if sweep := program["plan"].get("folder_sweep"):
                        from .folders import sweep_selection

                        selected = sweep_selection(
                            sweep, cycle * len(program["plan"]["steps"]) + index, effective
                        )
                        options.source = options.source.model_copy(update=selected)
                        program["events"].append(
                            dict(
                                type="folder_sweep",
                                cycle=cycle,
                                step=index,
                                seed=sweep["seed"],
                                selected=selected["ref"],
                                start_seconds=selected["start_seconds"],
                            )
                        )
                    program["step"] = index + 1
                    identifier = f"chain-{program['id']}-{cycle}-{index}"
                    comparison_ids = []
                    if program["plan"].get("role", "custom") != "custom":
                        for previous in program["run_ids"][-8:]:
                            record = self.control.get(previous)["results"].get("record_id")
                            if record:
                                comparison_ids.append(record)

                    def admit(selected, run_id=identifier, comparisons=comparison_ids):
                        return self.control.start(
                            Start(
                                request_id=run_id,
                                options=selected,
                                initiator_class="schedule_program_dispatch",
                            ),
                            owner=state["owner"],
                            guard=checkpoint,
                            request_origin=program.get("request_origin")
                            if (program.get("request_origin") or {}).get("agent")
                            else None,
                            policy=role_policy(program),
                            comparison_ids=comparisons,
                        )

                    try:
                        run = admit(options)
                    except HTTPException as exc:
                        # A modulated option the owners cannot honour falls back to the
                        # step as written; a bad modulation never ends the loop.
                        if not applied:
                            raise
                        options = RunOptions.model_validate(program["plan"]["steps"][index])
                        if program["plan"].get("attention"):
                            options.attention = program["plan"]["attention"]
                        self._amend_modulation_event(program, applied, safe_error(exc))
                        applied = []
                        run = admit(options)
                    program["run_ids"].append(identifier)
                    self.save(program)
                    # An admitted owner operation settles before the next checkpoint.
                    while self.control.is_active(identifier):
                        if state["cancel"].is_set():
                            event = self.control.events.get(identifier)
                            if event:
                                event.set()
                        time.sleep(0.1)
                    run = self.control.get(identifier)
                    program["events"].append(
                        dict(
                            type="run",
                            run_id=identifier,
                            cycle=cycle + 1,
                            step=index + 1,
                            status=run["status"],
                            record_id=run["results"].get("record_id"),
                            window=run["results"].get("window"),
                            at=now(),
                        )
                    )
                    self.save(program)
                    if run["status"] != "complete":
                        checkpoint()
                        raise ValueError(run.get("error") or "A chain step did not complete")
                    path = run["results"].get("reasoning_chain") or {}
                    from .ecology import relation_keys

                    fresh = relation_keys(path)
                    last_new = len(fresh - (seen | cycle_relations))
                    cycle_relations.update(fresh)
                if stop_route:
                    break
                novel = cycle_relations - seen
                stagnant = 0 if novel else stagnant + 1
                seen.update(novel)
                program["relation_count"] = len(seen)
                if meter.limits.stop_when_stagnant and stagnant >= meter.limits.patience:
                    program["stopping_reason"] = (
                        "No new evidenced relation within the configured patience"
                    )
                    break
            if state["cancel"].is_set():
                raise InterruptedError("Operator stopped the execution")
            program.update(
                status="complete",
                stopping_reason=program["stopping_reason"] or "Configured cycles completed",
            )
        except (BudgetEnded, InterruptedError) as exc:
            program.update(status="stopped", stopping_reason=str(exc))
        except Exception as exc:
            program.update(status="needs_review", stopping_reason=safe_error(exc))
        finally:
            program["budget"] = meter.snapshot()
            self.save(program)
            self._hold_arrivals(program, begin=False)
            with self.lock, self.control.lock:
                self.engines.pop(program["id"], None)
                self.live.pop(program["id"], None)
                if not self.live:
                    self.control.reserved_by = None
                    self.control.shared_analysis.entries.clear()

    def modulation_state(self):
        """Live engine snapshots for `/state` and the monitoring feed."""
        with self.lock:
            return {identifier: engine.snapshot() for identifier, engine in self.engines.items()}


def build_router(get_control):
    router = APIRouter(prefix="/api/owner/programs")
    instance = None
    lock = threading.Lock()

    def service():
        nonlocal instance
        with lock:
            if instance is None:
                instance = ProgramService(get_control())
        return instance

    async def body(request):
        origin = request.headers.get("origin")
        if origin and origin != str(request.base_url).rstrip("/"):
            raise HTTPException(403, "Execution controls require the same origin")
        raw = bytearray()
        async with asyncio.timeout(20):
            async for chunk in request.stream():
                raw.extend(chunk)
                if len(raw) > 4 * 1024 * 1024:
                    raise HTTPException(413, "Chain configuration is too large")
        return bytes(raw)

    @router.get("/state")
    def state():
        return service().state()

    @router.get("/{identifier}")
    def detail(identifier: str):
        return service().get(identifier)

    @router.post("/start")
    async def start(request: Request):
        try:
            value = Submit.model_validate_json(await body(request))
        except ValidationError as exc:
            raise HTTPException(422, str(exc.errors()[0]["msg"])) from exc
        from .operation_policy import agent_of, ingress

        origin = {"ingress": ingress(request)}
        if agent := agent_of(request):
            from .agent_access import check_run_options

            for step in value.plan.steps:
                if refusal := check_run_options(step):
                    raise HTTPException(403, refusal)
            origin["agent"] = agent
        return await asyncio.to_thread(service().start, value, request_origin=origin)

    @router.post("/recipes")
    async def prepare_recipes(request: Request):
        from .swarm_recipes import recipes

        try:
            options = RunOptions.model_validate_json(await body(request))
            controls = await asyncio.to_thread(service().control.call, "oida", "/listening/options")
            return {"agents": recipes(options, controls)}
        except (ValidationError, ValueError) as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.post("/swarm")
    async def swarm(request: Request):
        try:
            value = SwarmSubmit.model_validate_json(await body(request))
        except ValidationError as exc:
            raise HTTPException(422, str(exc.errors()[0]["msg"])) from exc
        if any(step.source.external for plan in value.agents for step in plan.steps):
            from .operation_policy import agent_of, require_local

            require_local(request)
            if agent_of(request):
                raise HTTPException(403, "Only the local operator can grant external access")
        return await asyncio.to_thread(service().start_swarm, value)

    @router.post("/presets")
    async def preset(request: Request):
        try:
            value = Saved.model_validate_json(await body(request))
        except ValidationError as exc:
            raise HTTPException(422, str(exc.errors()[0]["msg"])) from exc

        def store():
            with service().db() as db:
                db.execute(
                    "INSERT OR REPLACE INTO chain_presets VALUES (?,?)",
                    (value.id, value.model_dump_json()),
                )

        await asyncio.to_thread(store)
        return value.model_dump()

    @router.post("/{identifier}/intervene")
    async def intervene(identifier: str, request: Request):
        try:
            value = json.loads(await body(request))
            if set(value) - {"action", "attention"}:
                raise ValueError()
            attention = value.get("attention")
            if attention is not None and (
                set(attention)
                != {
                    "follow_patterns",
                    "seek_contrast",
                    "trace_recurrence",
                    "widen_field",
                }
                or any(type(v) is not bool for v in attention.values())
            ):
                raise ValueError()
            return await asyncio.to_thread(
                service().intervention, identifier, value["action"], attention
            )
        except (ValueError, KeyError, TypeError) as exc:
            raise HTTPException(400, "Choose a valid execution intervention") from exc

    router.get_service = service
    return router
