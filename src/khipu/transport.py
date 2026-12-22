"""Khipu-wide admission, owned-operation settlement and process-owned scheduling."""

import asyncio
import contextvars
import fcntl
import json
import logging
import threading
import time
from contextlib import asynccontextmanager, contextmanager
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from .operation_policy import agent_of, operation_for, require_local
from .owner_adapters import poll_owner
from .owner_operations import identity, outcome, owner_control
from .scheduling import ScheduleStore, canonical, scheduled_configuration
from .transport_lifecycle import action_update_allowed, command_transition, dispatch_failure

LOGGER = logging.getLogger(__name__)
_current = contextvars.ContextVar("station_transport", default=None)


def bind_worker(function):
    context = contextvars.copy_context()

    def run(*args, **kwargs):
        def work():
            result = None
            try:
                result = function(*args, **kwargs)
                return result
            finally:
                current = _current.get()
                value = (
                    result
                    if isinstance(result, dict)
                    else args[0]
                    if args and isinstance(args[0], dict)
                    else {}
                )
                if current and value.get("status") == "needs_review" and value.get("id"):
                    current[0].save_action(
                        dict(
                            id="execution-" + value["id"],
                            owner="station",
                            path="execution/" + value["id"],
                            created_at=current[0].store.clock(),
                            operation_id=None,
                            job_id=None,
                        ),
                        "needs_review",
                    )

        return context.run(work)

    return run


def admission_stopped():
    """Non-blocking stop check for a provider turn that cannot itself be paused."""
    current = _current.get()
    if not current:
        return False
    manager, epoch = current
    return (
        manager.closed.is_set()
        or manager.mode == "stopped"
        or manager.lease_failed
        or manager.epoch != epoch
    )


def checkpoint():
    current = _current.get()
    if current:
        current[0].checkpoint(current[1])


def tracked_request(send, origin, path, **kwargs):
    current = _current.get()
    data = kwargs.get("data")
    if not current or data is None:
        return send(origin, path, **kwargs)
    owner = next((key for key, value in current[0].origins.items() if value == origin), "unknown")
    if owner_control(owner, path):
        result = send(origin, path, **kwargs)
        if isinstance(result, dict) and result.get("stopped"):
            for action in current[0].actions():
                if action.get("capture_id") and path == f"/inputs/{action['capture_id']}/stop":
                    current[0].save_action(action, "complete")
        return result
    manager, epoch = current
    manager.checkpoint(epoch)
    return manager.owner_action(send, origin, path, kwargs, epoch)


class Transport:
    def __init__(
        self,
        root,
        origins,
        control,
        programs,
        discovery,
        situated,
        clock=time.time,
        participants=None,
    ):
        self.store = ScheduleStore(root, clock)
        from .listening_queue import ListeningQueue

        self.queue = ListeningQueue(root, clock)
        self.origins, self.control, self.programs = origins, control, programs
        self.discovery, self.situated = discovery, situated
        self.participants = participants if participants is not None else []
        self.lock = threading.RLock()
        self.condition = threading.Condition(self.lock)
        self.epoch = 0
        self.requests = 0
        self.closed = threading.Event()
        self.thread = None
        self.lease = None
        self.lease_failed = False
        self.scheduler_error = None
        with self.store.read_db() as db:
            self.mode = db.execute("SELECT mode FROM transport_state").fetchone()[0]

    @contextmanager
    def context(self, epoch=None):
        token = _current.set((self, self.epoch if epoch is None else epoch))
        try:
            yield
        finally:
            _current.reset(token)

    def actions(self):
        with self.store.read_db() as db:
            return [
                dict(json.loads(raw), status=status)
                for status, raw in db.execute(
                    "SELECT status,payload FROM station_actions WHERE status IN ('running','capturing','cancelling','needs_review')"
                )
            ]

    def active(self):
        if self.lease_failed:
            return 0
        c, p, d = self.control(), self.programs(), self.discovery()
        return (
            sum(t.is_alive() for t in c.threads.values())
            + sum(v["thread"].is_alive() for v in p.live.values())
            + int(bool(d.thread and d.thread.is_alive()))
            + sum(
                bool(v.get("thread") and v["thread"].is_alive())
                for v in self.situated.live.values()
            )
            + sum(len(p.workers()) for p in self.participants)
        )

    def state(self):
        actions = self.actions()
        mode = self.mode
        if mode == "paused":
            mode = "pausing" if any(a["status"] == "running" for a in actions) else "paused"
        if mode == "stopped" and actions:
            mode = (
                "needs_review"
                if any(a["status"] == "needs_review" for a in actions)
                else "cancelling"
            )
        return dict(
            contract="centaur/transport/v1",
            mode=mode,
            admission=self.mode,
            scheduler_error=self.scheduler_error,
            active=self.active(),
            requests=self.requests,
            actions=actions,
            unresolved_occurrences=[
                row
                for row in self.store.receipts()
                if row["status"] in {"needs_review", "dispatching", "pending", "held"}
            ],
            queue=self.queue.counts(),
            scheduler="unavailable: another process owns this Khipu instance"
            if self.lease_failed
            else "running"
            if self.thread and self.thread.is_alive()
            else "not started",
        )

    def index(self, **filters):
        return self.store.occurrence_index(**filters)

    def occurrence(self, identifier):
        return self.store.occurrence(identifier)

    def admit(self):
        from .owner_binding import workspace_ready

        if not workspace_ready():
            raise HTTPException(409, "Workspace activation is not verified")
        with self.lock:
            if self.closed.is_set() or self.lease_failed:
                raise HTTPException(503, "Khipu scheduler ownership is unavailable")
            if (
                self.mode != "running"
                or self.requests
                or any(a["status"] != "capturing" for a in self.actions())
            ):
                raise HTTPException(
                    409, "Khipu admission is held or owner work is unsettled; inspect Transport"
                )
            self.requests += 1
            return self.epoch

    def checkpoint(self, epoch):
        with self.condition:
            while self.mode == "paused" and epoch == self.epoch and not self.closed.is_set():
                self.condition.wait(0.2)
            if self.closed.is_set() or self.mode == "stopped" or epoch != self.epoch:
                raise InterruptedError("Khipu transport stopped this work")

    def persist_mode(self, mode):
        with self.store.db() as db:
            db.execute("UPDATE transport_state SET mode=?", (mode,))
            if mode == "stopped":
                db.execute("UPDATE occurrences SET status='held' WHERE status='pending'")
        self.mode = mode
        self.condition.notify_all()

    def command(self, action):
        if self.lease_failed:
            raise HTTPException(503, "Another process owns Khipu transport")
        if action == "reconcile":
            self.reconcile()
            return self.state()
        if action == "resume":
            from .control import RunOptions

            for identifier, thread in list(self.control().threads.items()):
                if thread.is_alive():
                    self.control().preflight(
                        RunOptions.model_validate(self.control().get(identifier)["options"])
                    )
        with self.condition:
            unresolved = action == "resume" and (
                any(a["status"] != "capturing" for a in self.actions())
                or any(r["status"] == "needs_review" for r in self.store.receipts())
            )
            try:
                transition = command_transition(
                    self.mode, self.epoch, action, unresolved=unresolved
                )
            except ValueError as exc:
                raise HTTPException(409 if action == "resume" else 422, str(exc)) from exc
            self.epoch = transition.epoch
            if action != "pause" or self.mode != "stopped":
                self.persist_mode(transition.mode)
        # Never hold the transport lock while taking coordinator/owner locks.
        for participant in self.participants:
            participant.transport_command(action)
        if action == "stop":
            c, p, d = self.control(), self.programs(), self.discovery()
            for event in list(c.events.values()):
                event.set()
            for identifier, live in list(p.live.items()):
                if live["thread"].is_alive():
                    try:
                        p.intervention(identifier, "stop")
                    except HTTPException:
                        pass
            if d.active and d.thread and d.thread.is_alive():
                d.control(d.active["id"], "stop")
            for identifier in list(self.situated.live):
                try:
                    self.situated.intervene(identifier, "stop")
                except HTTPException:
                    pass
            self.reconcile(cancel=True)
        return self.state()

    def save_action(self, value, status):
        with self.store.db() as db:
            prior = db.execute(
                "SELECT status FROM station_actions WHERE id=?", (value["id"],)
            ).fetchone()
            if not action_update_allowed(prior[0] if prior else None, status):
                return
            db.execute(
                "INSERT OR REPLACE INTO station_actions VALUES (?,?,?)",
                (value["id"], status, canonical(value)),
            )

    def owner_action(self, send, origin, path, kwargs, epoch):
        with self.condition:
            self.checkpoint(epoch)
            owner = next((k for k, v in self.origins.items() if v == origin), "unknown")
            value = dict(
                id=uuid4().hex,
                owner=owner,
                path=path,
                created_at=self.store.clock(),
                operation_id=None,
                job_id=None,
            )
            try:
                body = json.loads(kwargs["data"])
            except (ValueError, TypeError, UnicodeError):
                body = {}
            if isinstance(body, dict):
                if owner == "germ" and path in {"/jobs/submit", "/workspace/render"}:
                    body.setdefault("request_id", value["id"])
                    value["request_id"] = body["request_id"]
                    kwargs = {**kwargs, "data": json.dumps(body).encode()}
                value.update(identity(owner, path, body))
            else:
                value.update(identity(owner, path, {}))
            self.save_action(value, "running")
        try:
            result = send(origin, path, **kwargs)
        except HTTPException as exc:
            self.save_action(
                value,
                dispatch_failure(value, exc.status_code),
            )
            raise
        except Exception:
            self.save_action(value, "needs_review")
            raise
        # A single render can enqueue several independent owner jobs. Keep one
        # receipt per job so stop/reconcile cannot lose siblings in the batch.
        results = (
            result.get("jobs")
            if value["settlement"] == "germ" and isinstance(result, dict)
            else None
        )
        results = results if isinstance(results, list) and results else [result]
        with self.condition:
            for index, item in enumerate(results):
                action = dict(value, id=value["id"] if index == 0 else uuid4().hex)
                self.save_action(action, outcome(action, item))
        if self.mode == "stopped":
            self.reconcile(cancel=True)
        return result

    def reconcile(self, cancel=False):
        from .source_inputs import _owner_request

        actions = self.actions()
        for action in actions:
            try:
                if (
                    action.get("owner") == "germ"
                    and not action.get("job_id")
                    and action.get("request_id")
                ):
                    import hashlib
                    import re

                    request_id = action["request_id"]
                    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", request_id):
                        raise HTTPException(409, "Invalid retained request identity")
                    retained = _owner_request(
                        self.origins["germ"], "/jobs/requests/" + request_id, timeout=5
                    )
                    jobs = retained.get("jobs") if isinstance(retained, dict) else None
                    if (
                        not isinstance(retained, dict)
                        or retained.get("request_id") != request_id
                        or not isinstance(jobs, list)
                        or not 1 <= len(jobs) <= 4
                    ):
                        raise HTTPException(409, "Retained admission does not match this action")
                    identifiers = [job.get("job_id") for job in jobs if isinstance(job, dict)]
                    if (
                        len(identifiers) != len(jobs)
                        or any(
                            not isinstance(job, str)
                            or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", job)
                            for job in identifiers
                        )
                        or len(set(identifiers)) != len(jobs)
                    ):
                        raise HTTPException(409, "Invalid retained generation identities")
                    parent = dict(action)
                    for index, job in enumerate(jobs):
                        child = dict(
                            parent,
                            id=parent["id"]
                            if index == 0
                            else hashlib.sha256(
                                (parent["id"] + ":" + job["job_id"]).encode()
                            ).hexdigest(),
                        )
                        self.save_action(child, outcome(child, job))
                        if index == 0:
                            action.update(child)
                        else:
                            actions.append(child)
                # Oída checks permission and submits. Only GERM owns the worker and receipt.
                target = "germ" if action.get("settlement") == "processing" else action["owner"]
                if target not in self.origins:
                    continue
                status = poll_owner(
                    action,
                    lambda path, owner=target, **kwargs: _owner_request(
                        self.origins[owner], path, **kwargs
                    ),
                    cancel=cancel,
                    on_cancelling=lambda current=action: self.save_action(current, "cancelling"),
                )
                if status in {"complete", "needs_review"}:
                    self.save_action(action, status)
            except HTTPException:
                self.save_action(action, "needs_review")

    def dispatch(self, configuration, target, request_id):
        from .control import RunOptions, Start
        from .discovery import DiscoveryOptions
        from .programs import Submit, SwarmSubmit

        checkpoint()

        def persistent(item):
            if isinstance(item, dict):
                source = item.get("source")
                if isinstance(source, dict) and (
                    not source.get("ref") or source.get("kind") in {"microphone", "remote"}
                ):
                    raise ValueError("Scheduled work needs a current, non-ephemeral source")
                for value in item.values():
                    persistent(value)
            elif isinstance(item, list):
                for value in item:
                    persistent(value)

        persistent(configuration.get("options") if target == "quick" else configuration.get(target))
        if target == "quick":
            options = RunOptions.model_validate(configuration["options"])
            if not options.source.ref or options.source.kind in {"microphone", "remote"}:
                raise ValueError("Snapshot needs a current, non-ephemeral source")
            # A run the agenda started is not an operator's: the snapshot's options carry
            # the default operator_manual, and until 24 September the run recorded it.
            return self.control().start(
                Start(
                    request_id=request_id,
                    options=options,
                    initiator_class="schedule_program_dispatch",
                )
            )
        if target in {"chain", "loop"}:
            return self.programs().start(Submit(request_id=request_id, plan=configuration[target]))
        if target == "swarm":
            return self.programs().start_swarm(
                SwarmSubmit(request_id=request_id, agents=configuration["swarm"])
            )
        return self.discovery().start(DiscoveryOptions.model_validate(configuration["discovery"]))

    def tick(self):
        from .owner_binding import workspace_ready

        if not workspace_ready():
            return
        self.reconcile()
        # Participant callbacks take coordinator locks. Never call them while
        # holding our admission lock (campaign startup takes the opposite path).
        # Admission requests and durable actions are still checked atomically below.
        active = self.active()
        sessions = self._sessions()
        running = sessions.running() if sessions else None
        with self.lock:
            busy = bool(self.requests or active or self.actions())
            dispatch_epoch = self.epoch
            if running and not self.requests and not self.actions():
                # A session gives way to the agenda at its next boundary: what comes due is
                # recorded as pending, and dispatched once the session has yielded.
                self.store.claim_due(False, claim=False)
                ready = []
            else:
                ready = self.store.claim_due(busy)
            if ready:
                self.requests += 1
        if running and self.store.pending():
            sessions.request_yield(running["id"], "the agenda")
        for receipt in ready:
            dispatched = False
            try:
                entries = {e["id"]: e for e in self.store.entries()}
                entry = entries[receipt["entry_id"]]
                if entry.get("disabled_reason"):
                    raise ValueError(entry["disabled_reason"])
                snapshot = self.store.snapshot(entry["snapshot_id"])
                if snapshot["sha256"] != entry["snapshot_hash"]:
                    raise ValueError("Pinned snapshot changed")
                configuration = scheduled_configuration(snapshot, entry)
                with self.context(dispatch_epoch):
                    self.checkpoint(dispatch_epoch)
                    # Request IDs also protect coordinator dispatch if acknowledgement is lost.
                    request_id = uuid4().hex
                    self.store.settle(receipt, "dispatching", request_id=request_id)
                    dispatched = True
                    result = self.dispatch(configuration, entry["target"], request_id)
                self.store.settle(
                    receipt, "dispatched", execution_id=result.get("id"), request_id=request_id
                )
            except Exception as exc:
                from .operations import safe_error

                self.store.settle(
                    receipt, "needs_review" if dispatched else "refused", error=safe_error(exc)
                )
                if dispatched:
                    with self.condition:
                        self.persist_mode("stopped")
            finally:
                with self.lock:
                    self.requests -= 1
        self.line_step()

    def _sessions(self):
        """The sessions service, when the application has one and it was used."""
        for participant in self.participants:
            if getattr(participant, "is_sessions", False):
                return participant.current()
        return None

    def line_step(self):
        """The line after the agenda: what is heard next, at a boundary.

        Items marked `next` go first; a directed session that gave way to one returns before the
        other waiting items; waiting items go next; the background returns when nothing waits.
        A running session is asked to give way when something should be heard before it."""
        sessions = self._sessions()
        if sessions is None:
            return self.dispatch_queued()
        running = sessions.running()
        item = self.queue.peek()
        if running:
            if item and (running["background"] or running.get("resting") or item.get("next")):
                sessions.request_yield(running["id"], "an item of the line")
            return
        yielded = sessions.yielded()
        directed = next((y for y in yielded if not y["background"]), None)
        background = next((y for y in yielded if y["background"]), None)
        if item and item.get("next"):
            return self.dispatch_queued()
        if directed:
            return self.resume_session(sessions, directed["id"])
        if item:
            return self.dispatch_queued()
        if background and not self.store.pending():
            return self.resume_session(sessions, background["id"])

    def resume_session(self, sessions, identifier):
        """A session that yielded returns when Khipu is free and admission is running."""
        active = self.active()
        with self.lock:
            if self.mode != "running" or self.requests or active or self.actions():
                return
            epoch = self.epoch
            self.requests += 1
        try:
            with self.context(epoch):
                sessions.resume(identifier, from_yield=True)
        except Exception as exc:  # it stays yielded and says so; the next tick asks again
            LOGGER.debug("transport: resuming a yielded session failed (%s)", type(exc).__name__)
        finally:
            with self.lock:
                self.requests -= 1

    def hold_for_review(self, item, error):
        """A queued listening whose dispatch is not known to have happened or not: it is never
        dispatched again, an unresolved action says so, and admission stops until it is reviewed."""
        from .listening_queue import release_arrivals

        self.queue.settle(item["id"], "needs_review", error=error)
        release_arrivals([item])
        self.save_action(
            dict(
                id="queue-" + item["id"],
                owner="station",
                path="queue/" + item["id"],
                created_at=self.store.clock(),
                operation_id=None,
                job_id=None,
            ),
            "needs_review",
        )
        with self.condition:
            self.persist_mode("stopped")

    def _started_by(self, item):
        """Whether the execution this item names exists and was started by it:
        True, False (no such execution), "other" (the id names another), or None (unknown)."""
        if item["kind"] == "session":
            sessions = self._sessions()
            if sessions is None:
                return None
            try:
                value = sessions.get(session_id_of(item))
            except Exception as exc:
                if getattr(exc, "status", None) == 404:
                    return False
                LOGGER.debug("transport: a session's origin is unread (%s)", type(exc).__name__)
                return None
            origin = value.get("origin") if isinstance(value, dict) else None
            return (
                True
                if isinstance(origin, dict) and origin.get("queue_item") == item["id"]
                else "other"
            )
        try:
            service = self.control() if item["kind"] == "run" else self.programs()
            value = service.get(item["request_id"])
        except HTTPException as exc:
            return False if exc.status_code == 404 else None
        except Exception as exc:
            LOGGER.debug("transport: a request's origin is unread (%s)", type(exc).__name__)
            return None
        origin = value.get("request_origin") if isinstance(value, dict) else None
        return (
            True if isinstance(origin, dict) and origin.get("queue_item") == item["id"] else "other"
        )

    def _after_preflight(self, item, epoch, status, **detail):
        from .listening_queue import release_arrivals

        with self.lock:
            if self.mode != "running" or epoch != self.epoch:
                return False
            applied, expired = self.queue.after_preflight(item, status, **detail)
            if applied and status == "queued":
                self.queue_wait_until = self.store.clock() + 15.0
        release_arrivals(expired)
        if applied and status == "refused":
            release_arrivals([item])
        return applied

    def dispatch_queued(self):
        """Start the oldest queued listening when Khipu is free and admission is running.

        Once at most: the execution is born with the item's request id, which Control and the
        programs admit a single time, and `dispatching` is written before the dispatch. A held
        or paused transport leaves the queue as it is.
        """
        from .listening_queue import DEFERRALS, digest_of, iso, release_arrivals
        from .operations import safe_error

        # Participant callbacks take coordinator locks: read them before our own lock.
        active = self.active()
        with self.lock:
            if self.mode != "running" or self.requests or active or self.actions():
                return
            if self.store.clock() < getattr(self, "queue_wait_until", 0.0):
                return
            item, expired = self.queue.next()
            epoch = self.epoch
            if item:
                self.requests += 1
        release_arrivals(expired)
        if not item:
            return
        dispatched = False
        try:
            from .control import RunOptions, Start
            from .programs import Plan, Submit

            if digest_of(item["kind"], item["body"]) != item["sha256"]:
                raise ValueError("The prepared listening changed after it was queued")
            if item["kind"] == "session":
                return self._dispatch_session(item, epoch)
            if item["kind"] == "run":
                options = RunOptions.model_validate(item["body"]["options"])
                steps = [options]
            else:
                plan = Plan.model_validate(item["body"]["plan"])
                steps = plan.steps
            # Owner reads. What they refuse is known, and refused before anything is dispatched.
            from .agent_access import require_run_access

            for step in steps:
                require_run_access(item["origin"], step)
                pinned = self.control().preflight(step)
                if pinned:
                    step.source.expected_source_sha256 = pinned
            for step in steps:
                require_run_access(item["origin"], step)
            origin = dict(item["origin"], dispatched_at=iso(self.store.clock()))
            if not self._after_preflight(item, epoch, "dispatching", origin=origin):
                return
            dispatched = True
            with self.context(epoch):
                if item["kind"] == "run":
                    result = self.control().start(
                        Start(
                            request_id=item["request_id"],
                            options=options,
                            initiator_class=item.get("initiator_class") or "operator_manual",
                        ),
                        request_origin=origin,
                    )
                else:
                    result = self.programs().start(
                        Submit(request_id=item["request_id"], plan=plan), request_origin=origin
                    )
            self.queue.settle(item["id"], "dispatched", execution_id=result.get("id"))
            release_arrivals([item])
        except Exception as exc:
            error = safe_error(exc)
            if not dispatched:
                if isinstance(exc, HTTPException) and exc.status_code >= 500:
                    # An owner that did not answer is not a refusal: the item waits, and the
                    # queue asks again in a while rather than every second.
                    self._after_preflight(item, epoch, "queued", deferred=error)
                    return
                self._after_preflight(item, epoch, "refused", error=error)
                return
            started = self._started_by(item)
            status = exc.status_code if isinstance(exc, HTTPException) else None
            if started is True:
                self.queue.settle(item["id"], "dispatched", execution_id=item["request_id"])
                release_arrivals([item])
            elif started is False and status == 409 and item.get("deferrals", 0) < DEFERRALS:
                # Nothing started: Control was taken between the check and the dispatch.
                self.queue.settle(
                    item["id"], "queued", deferrals=item.get("deferrals", 0) + 1, deferred=error
                )
            elif started in (False, "other") and status is not None and 400 <= status < 500:
                self.queue.settle(item["id"], "refused", error=error)
                release_arrivals([item])
            else:
                self.hold_for_review(item, error)
        finally:
            with self.lock:
                self.requests -= 1

    def _dispatch_session(self, item, epoch):
        """A session item of the line: prepared again (what is refused is known before anything
        starts), then started under the id the item names, once."""
        from .listening_queue import iso, release_arrivals
        from .operations import safe_error
        from .sessions import SessionError

        sessions = self._sessions()
        dispatched = False
        try:
            if sessions is None:
                raise SessionError(503, "Sessions are not available in this Khipu")
            order, digest = item["body"]["order"], item["body"]["digest"]
            agent = item["origin"].get("agent")
            approved = bool(agent and item["body"].get("approved_by_owner"))
            preview = sessions.prepare(order, agent=agent, approved=approved)[0]
            if preview["digest"] != digest:
                raise SessionError(
                    409, "The session order prepares differently now; order it again"
                )
            origin = dict(item["origin"], dispatched_at=iso(self.store.clock()))
            if not self._after_preflight(item, epoch, "dispatching", origin=origin):
                return
            dispatched = True
            with self.context(epoch):
                result = sessions.start(
                    order, digest, origin={k: v for k, v in origin.items() if k != "agent"},
                    agent=agent, session_id=session_id_of(item), approved=approved,
                )  # fmt: skip
            self.queue.settle(item["id"], "dispatched", execution_id=result.get("id"))
            release_arrivals([item])
        except Exception as exc:
            error = safe_error(exc)
            status = getattr(exc, "status", None) or getattr(exc, "status_code", None)
            if not dispatched:
                if status is not None and status >= 500:
                    self._after_preflight(item, epoch, "queued", deferred=error)
                    return
                self._after_preflight(item, epoch, "refused", error=error)
                return
            started = self._started_by(item)
            if started is True:
                self.queue.settle(item["id"], "dispatched", execution_id=session_id_of(item))
                release_arrivals([item])
            elif started is False and status == 409 and item.get("deferrals", 0) < 3:
                self.queue.settle(
                    item["id"], "queued", deferrals=item.get("deferrals", 0) + 1, deferred=error
                )
            elif started in (False, "other") and status is not None and 400 <= status < 500:
                self.queue.settle(item["id"], "refused", error=error)
                release_arrivals([item])
            else:
                self.hold_for_review(item, error)

    def start(self):
        self.lease = open(self.store.path.with_suffix(".scheduler.lock"), "a")
        try:
            fcntl.flock(self.lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.lease_failed = True
            self.lease.close()
            return
        self.store.recover()
        held = self.queue.recover()
        with self.store.read_db() as db:
            self.mode = db.execute("SELECT mode FROM transport_state").fetchone()[0]
        for item in held:
            # A dispatch cut by the restart: held for review, and admission stops with it.
            self.hold_for_review(item, item["error"])

        def work():
            while not self.closed.wait(1):
                try:
                    self.tick()
                except Exception as exc:
                    from .operations import safe_error

                    self.scheduler_error = safe_error(exc)
                    # A scheduler fault holds admission; it never retries an ambiguous dispatch.
                    with self.condition:
                        self.persist_mode("stopped")

        self.thread = threading.Thread(target=work, daemon=True, name="centaur-agenda")
        self.thread.start()

    def close(self):
        self.closed.set()
        self.command("stop")
        if self.thread:
            self.thread.join(timeout=10)
        workers = list(self.control().threads.values()) + [
            v["thread"] for v in self.programs().live.values()
        ]
        discovery_thread = self.discovery().thread
        if discovery_thread:
            workers.append(discovery_thread)
        workers += [v["thread"] for v in self.situated.live.values() if v.get("thread")]
        workers += [worker for p in self.participants for worker in p.workers()]
        deadline = time.monotonic() + 10
        for worker in workers:
            if worker is not threading.current_thread() and worker.is_alive():
                worker.join(timeout=max(0, deadline - time.monotonic()))
        if self.lease and not self.lease.closed:
            if not any(w.is_alive() for w in workers) and (
                not self.thread or not self.thread.is_alive()
            ):
                fcntl.flock(self.lease, fcntl.LOCK_UN)
                self.lease.close()


def session_id_of(item) -> str:
    """The session a line item starts: born with the item's own id, so it starts once."""
    return "ses_" + item["id"].removeprefix("lq_")


def mount(app, origins, control, programs, discovery, situated):
    instance = None
    lock = threading.Lock()
    participants = []
    app.state.transport_participants = participants

    def service():
        nonlocal instance
        with lock:
            if instance is None:
                from .state_paths import station_path

                configured = station_path("control")
                if configured is None:
                    raise HTTPException(503, "Configure local storage for Khipu transport")
                instance = Transport(
                    configured,
                    origins,
                    control,
                    programs,
                    discovery,
                    situated,
                    participants=participants,
                )
            return instance

    app.state.transport = service
    router = APIRouter(prefix="/api/owner/transport")

    @router.get("/state")
    def state():
        return service().state()

    @router.post("/{action}")
    def command(action: str):
        return service().command(action)

    @router.get("/snapshots")
    def snapshots():
        return {"snapshots": service().store.snapshots()}

    @router.post("/snapshots/save")
    async def save(request: Request):
        value = await request.json()
        return await asyncio.to_thread(
            lambda: service().store.save_snapshot(value["name"], value["configuration"])
        )

    @router.get("/snapshots/{identifier}")
    def load(identifier: str):
        value = service().store.snapshot(identifier)
        return dict(
            value,
            validation_state="not_checked",
            behavior="draft_only",
            frozen=True,
            note="Inspection performs no source preflight or owner operation.",
        )

    @router.post("/snapshots/{identifier}/{action}")
    async def edit(identifier: str, action: str, request: Request):
        name = (await request.json()).get("name")
        return await asyncio.to_thread(
            lambda: service().store.edit_snapshot(identifier, action, name)
        )

    @router.get("/agenda")
    def agenda(limit: int = 200, offset: int = 0):
        if not 1 <= limit <= 200 or not 0 <= offset <= 100000:
            raise HTTPException(422, "Invalid occurrence page")
        occurrences = service().store.receipts(limit=limit + 1, offset=offset)
        return dict(
            entries=service().store.entries(),
            occurrences=occurrences[:limit],
            has_more=len(occurrences) > limit,
            offset=offset,
        )

    @router.post("/agenda/save")
    async def add(request: Request):
        value = await request.json()
        if not isinstance(value, dict):
            raise HTTPException(422, "Expected an agenda entry")
        if value.get("direct_text"):
            require_local(request)
            if agent_of(request):
                raise HTTPException(403, "Only the local operator can authorize scheduled text")
        return await asyncio.to_thread(lambda: service().store.add_entry(value))

    @router.post("/agenda/{identifier}/disable")
    def disable(identifier: str):
        with service().store.db() as db:
            row = db.execute("SELECT payload FROM agenda WHERE id=?", (identifier,)).fetchone()
            if not row:
                raise HTTPException(404, "Agenda entry missing")
            value = json.loads(row[0])
            value.update(enabled=False, disabled_reason="Disabled by operator")
            db.execute("UPDATE agenda SET payload=? WHERE id=?", (canonical(value), identifier))
            db.execute(
                "UPDATE occurrences SET status='disabled' WHERE entry_id=? AND status='pending'",
                (identifier,),
            )
        return value

    @router.post("/agenda/{identifier}/{action}")
    def edit_agenda(identifier: str, action: str, request: Request):
        from .scheduling import next_occurrence

        store = service().store
        with store.db() as db:
            row = db.execute("SELECT payload FROM agenda WHERE id=?", (identifier,)).fetchone()
            if not row:
                raise HTTPException(404, "Agenda entry missing")
            entry = json.loads(row[0])
            if action == "delete":
                db.execute("DELETE FROM agenda WHERE id=?", (identifier,))
                db.execute(
                    "UPDATE occurrences SET status='deleted' WHERE entry_id=? AND status='pending'",
                    (identifier,),
                )
                return {"status": "deleted"}
            if action != "enable":
                raise HTTPException(422, "Choose enable, disable or delete")
            if entry.get("direct_text"):
                require_local(request)
                if agent_of(request):
                    raise HTTPException(403, "Only the local operator can enable scheduled text")
            snapshot = store.snapshot(entry["snapshot_id"], db)
            if snapshot["sha256"] != entry["snapshot_hash"]:
                raise HTTPException(409, "Snapshot changed")
            nxt = next_occurrence(entry, store.clock())
            if not nxt:
                raise HTTPException(409, "This one-time schedule has finished; create a new entry")
            entry.update(enabled=True, next_occurrence=nxt[0], next_state=nxt[1])
            entry.pop("disabled_reason", None)
            db.execute("UPDATE agenda SET payload=? WHERE id=?", (canonical(entry), identifier))
            return entry

    @router.post("/actions/{identifier}/review")
    async def review(identifier: str, request: Request):
        reason = (await request.json()).get("reason")
        if not isinstance(reason, str) or not 10 <= len(reason.strip()) <= 1000:
            raise HTTPException(422, "Record how you checked the owner (10–1000 characters)")
        return await asyncio.to_thread(review_station_actions, identifier, reason)

    def review_station_actions(identifier, reason):
        with service().store.db() as db:
            row = db.execute(
                "SELECT status,payload FROM station_actions WHERE id=?", (identifier,)
            ).fetchone()
            if not row or row[0] != "needs_review":
                raise HTTPException(
                    409, "Only unresolved actions can be acknowledged after owner review"
                )
            value = json.loads(row[1])
            value.update(
                review_reason=reason.strip(),
                review_evidence="operator_attestation",
                reviewed_at=service().store.clock(),
            )
            db.execute(
                "UPDATE station_actions SET status='reviewed',payload=? WHERE id=?",
                (canonical(value), identifier),
            )
        return dict(value, status="reviewed", owner_termination_confirmed=False)

    @router.post("/occurrences/{identifier}/{scheduled}/review")
    async def review_occurrence(identifier: str, scheduled: float, request: Request):
        reason = (await request.json()).get("reason")
        if not isinstance(reason, str) or not 10 <= len(reason.strip()) <= 1000:
            raise HTTPException(
                422, "Record how you checked the execution and owner (10–1000 characters)"
            )
        return await asyncio.to_thread(review_occurrences, identifier, scheduled, reason)

    def review_occurrences(identifier, scheduled, reason):
        with service().store.db() as db:
            row = db.execute(
                "SELECT status,payload FROM occurrences WHERE entry_id=? AND scheduled_utc=?",
                (identifier, scheduled),
            ).fetchone()
            if not row or row[0] != "needs_review":
                raise HTTPException(409, "Only unresolved occurrences need operator review")
            value = json.loads(row[1])
            value.update(
                review_reason=reason.strip(),
                review_evidence="operator_attestation",
                owner_termination_confirmed=False,
            )
            db.execute(
                "UPDATE occurrences SET status='reviewed',payload=? WHERE entry_id=? AND scheduled_utc=?",
                (canonical(value), identifier, scheduled),
            )
        return dict(value, status="reviewed")

    app.include_router(router)

    @app.middleware("http")
    async def admission(request, call_next):
        path = request.url.path
        if not path.startswith("/api/owner/"):
            return await call_next(request)
        if instance and instance.lease_failed and path != "/api/owner/transport/state":
            return JSONResponse({"detail": "Another process owns this Khipu instance"}, 503)
        mutation = request.method in {"POST", "PUT", "PATCH", "DELETE"}
        if mutation and request.headers.get("origin") not in {
            None,
            str(request.base_url).rstrip("/"),
        }:
            return JSONResponse({"detail": "Khipu controls require the same origin"}, 403)
        operation = operation_for(request.method, path)
        if operation is None:
            return JSONResponse({"detail": "Owner operation is not classified"}, 404)
        try:
            if operation.local_only:
                require_local(request)
        except HTTPException as exc:
            return JSONResponse({"detail": exc.detail}, exc.status_code)
        if mutation and (
            operation.selector == "body" or operation.path.startswith("/api/owner/transport/")
        ):
            chunks, length = [], 0
            try:
                async with asyncio.timeout(20):
                    async for part in request.stream():
                        length += len(part)
                        if length > 600 * 1024:
                            return JSONResponse({"detail": "Configuration is too large"}, 413)
                        chunks.append(part)
            except TimeoutError:
                return JSONResponse({"detail": "Configuration read timed out"}, 408)
            request._body = b"".join(chunks)
        if operation.selector == "body":
            try:
                action = json.loads(request._body)["action"]
                if not isinstance(action, str):
                    raise ValueError()
                operation = operation_for(request.method, path, action)
            except (ValueError, KeyError, TypeError):
                operation = None
            if operation is None:
                return JSONResponse({"detail": "Choose a classified intervention"}, 400)
        work = operation.admission
        manager = None
        admitted = False
        try:
            if work:
                manager = service()
                admission_epoch = manager.admit()
                admitted = True
            context_manager = manager or (
                instance if operation.effect in {"cancel", "reconcile"} else None
            )
            token = (
                _current.set(
                    (context_manager, admission_epoch if manager else context_manager.epoch)
                )
                if context_manager
                else None
            )
            try:
                return await call_next(request)
            finally:
                if token:
                    _current.reset(token)
        except (ValueError, KeyError) as exc:
            return JSONResponse({"detail": str(exc)[:500]}, 422)
        except HTTPException as exc:
            return JSONResponse({"detail": exc.detail}, exc.status_code)
        finally:
            if manager and admitted:
                with manager.lock:
                    manager.requests -= 1

    previous_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application):
        async with previous_lifespan(application):
            from .state_paths import station_root

            if station_root() is not None:
                service().start()
            try:
                yield
            finally:
                if instance and instance.thread:
                    await asyncio.to_thread(instance.close)

    app.router.lifespan_context = lifespan
