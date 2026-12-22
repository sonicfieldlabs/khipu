"""Durable dispatch for Khipu-owned transports. No provider adapters ship enabled.

A logical call has one immutable key across workspace restarts. Hold its advisory
lock from reservation to settlement. Recovery can then distinguish a dead sender
from a concurrent process without a guess based on elapsed wall time.
"""

import fcntl
import hashlib
import json
import sqlite3
import time
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from .external_access import require_access
from .model_contracts import Contract, HarnessTarget


class Limits(Contract):
    billing: Literal["subscription", "metered"]
    calls: int = Field(ge=1, le=100_000)
    audio_ms: int = Field(ge=0, le=10**10)
    concurrency: int = Field(ge=1, le=32)
    deadline_seconds: float = Field(gt=0, le=900)
    tokens: int = Field(ge=1, le=10**10)
    # Integer millionths of USD. Never infer dollars from subscription tokens.
    cost_microusd: int | None = Field(default=None, ge=1, le=10**12)

    @model_validator(mode="after")
    def priced(self):
        if (self.billing == "metered") != (self.cost_microusd is not None):
            raise ValueError("Only metered accounts require a monetary ceiling")
        return self


class Request(Contract):
    """Constructed by a trusted adapter from the prepared packet, never from HTTP."""

    operation: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,160}$")
    target: HarnessTarget
    audio_ms: int = Field(ge=0, le=60_000)
    tokens: int = Field(ge=1, le=10**7)
    cost_microusd: int | None = Field(default=None, ge=1, le=10**10)
    includes_text: bool
    includes_speech: bool
    includes_memory: bool
    uses_web: bool

    def authorize(self, source):
        target = self.target
        if target.harness_id == "oida":
            raise ValueError("Owner requests use the Oída ledger")
        if target.role == "listening":
            if source.harness != target or not self.audio_ms:
                raise ValueError("The prepared audio does not match the listener")
        elif self.audio_ms or not self.includes_text:
            raise ValueError("Reasoning and decisions accept only text packets")
        scopes = []
        if self.audio_ms:
            scopes.extend(("audio", "speech"))
        if self.includes_speech:
            scopes.append("speech")
        if self.includes_memory or source.context_refs:
            scopes.append("memory")
        if self.uses_web:
            scopes.append("web")
        if (
            self.includes_text
            or self.includes_memory
            or self.uses_web
            or source.context_refs
            or source.focus_question
        ):
            scopes.append("text")
        require_access(source, *scopes)


class Usage(Contract):
    tokens: int | None = Field(default=None, ge=0, le=10**12)
    cost_microusd: int | None = Field(default=None, ge=0, le=10**13)


class Refused(RuntimeError):
    pass


class Interrupted(RuntimeError):
    pass


@dataclass(frozen=True)
class Settlement:
    """Separate a confirmed turn receipt from the private, transient answer."""

    receipt: dict
    result: dict | None


class Ledger:
    """One operator-owned store across workspaces, separate from Oída's API trial."""

    def __init__(self, root: Path, workspace_id=None):
        self.root = root
        self.workspace_id = workspace_id
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self.db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS calls (
                operation TEXT PRIMARY KEY, provider TEXT NOT NULL, billing TEXT NOT NULL,
                target TEXT NOT NULL, status TEXT NOT NULL, audio_ms INTEGER NOT NULL,
                token_limit INTEGER NOT NULL, cost_limit INTEGER, tokens INTEGER,
                cost_microusd INTEGER, updated REAL NOT NULL, workspace_id TEXT)""")
            if "workspace_id" not in {r["name"] for r in db.execute("PRAGMA table_info(calls)")}:
                db.execute("ALTER TABLE calls ADD COLUMN workspace_id TEXT")
            db.execute("""CREATE TABLE IF NOT EXISTS receipts (
                operation TEXT PRIMARY KEY REFERENCES calls(operation), body TEXT NOT NULL)""")
        self.recover()

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.root / "usage.sqlite3", timeout=5)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA synchronous=FULL")
            with db:
                db.execute("BEGIN IMMEDIATE")
                yield db

    @contextmanager
    def lease(self, operation):
        key = hashlib.sha256(operation.encode()).hexdigest()
        with (self.root / (key + ".lock")).open("a+b") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield

    def recover(self):
        with self.db() as db:
            for row in db.execute(
                "SELECT operation,status FROM calls WHERE status IN ('reserved','dispatching','cancelling')"
            ).fetchall():
                try:
                    with self.lease(row["operation"]):
                        status = (
                            "cancelled" if row["status"] == "reserved" else "unknown_remote_outcome"
                        )
                        db.execute(
                            "UPDATE calls SET status=?,updated=? WHERE operation=?",
                            (status, time.time(), row["operation"]),
                        )
                except BlockingIOError:
                    continue

    @staticmethod
    def _totals(db, provider, billing=None):
        return dict(
            db.execute(
                """SELECT count(*) calls,
            coalesce(sum(audio_ms),0) audio_ms, coalesce(sum(coalesce(tokens,token_limit)),0) tokens,
            sum(tokens) reported_tokens,
            coalesce(sum(CASE WHEN tokens IS NULL THEN token_limit ELSE 0 END),0) held_tokens,
            sum(coalesce(cost_microusd,cost_limit)) cost_microusd,
            sum(cost_microusd) reported_cost_microusd,
            sum(CASE WHEN cost_microusd IS NULL THEN cost_limit ELSE 0 END) held_cost_microusd,
            coalesce(sum(status IN ('reserved','dispatching','cancelling','unknown_remote_outcome')),0) in_flight,
            coalesce(sum(status='unknown_remote_outcome'),0) unknown
            FROM calls WHERE provider=? AND (? IS NULL OR billing=?) AND status!='cancelled'""",
                (provider, billing, billing),
            ).fetchone()
        )

    def summary(self):
        self.recover()
        with self.db() as db:
            return [
                dict(provider=provider, billing=billing, **self._totals(db, provider, billing))
                for provider, billing in db.execute(
                    "SELECT DISTINCT provider,billing FROM calls ORDER BY provider,billing"
                )
            ]

    def jobs(self):
        """Workspace-only index for recovery. Content and record access go through job reads."""
        for row in self.recent():
            receipt = json.loads(row["body"]) if row["body"] else {}
            yield dict(
                operation=row["operation"],
                status=row["status"],
                updated=row["updated"],
                requested=json.loads(row["target"]),
                effective_model=receipt.get("effective_model"),
                effort=receipt.get("effort"),
                task=(receipt.get("text") or {}).get("task"),
                audio_ms=row["audio_ms"],
                tokens=(receipt.get("usage") or {}).get("totalTokens"),
                remembered=receipt.get("memory_requested") is True,
            )

    def check_text_capacity(self, provider, limits, tokens):
        """Avoid starting a capture for an exhausted text stage. Reserve only at dispatch."""
        self.recover()
        with self.db() as db:
            used = self._totals(db, provider)
        if used["calls"] >= limits.calls or used["unknown"] >= limits.concurrency:
            raise Refused("Provider call limit reached or slots held by unconfirmed operations")
        if used["tokens"] + tokens > limits.tokens:
            raise Refused("Provider limit reached for tokens")

    def reserve(self, request, limits):
        provider = request.target.provider_id
        if (request.cost_microusd is None) != (limits.billing == "subscription"):
            raise Refused("A metered call requires a verified cost bound")
        with self.db() as db:
            if db.execute("SELECT 1 FROM calls WHERE operation=?", (request.operation,)).fetchone():
                raise Refused("This operation already has a receipt. Automatic replay refused")
            # Changing a billing setting must not release an outstanding hold.
            totals = self._totals(db, provider)
            if totals["calls"] >= limits.calls or totals["in_flight"] >= limits.concurrency:
                raise Refused("Provider call or concurrency limit reached")
            for key in ("audio_ms", "tokens", "cost_microusd"):
                bound = getattr(limits, key)
                if bound is not None and (totals[key] or 0) + getattr(request, key) > bound:
                    raise Refused(f"Provider limit reached for {key}")
            db.execute(
                "INSERT INTO calls VALUES(?,?,?,?,'reserved',?,?,?,NULL,NULL,?,?)",
                (
                    request.operation,
                    provider,
                    limits.billing,
                    request.target.model_dump_json(),
                    request.audio_ms,
                    request.tokens,
                    request.cost_microusd,
                    time.time(),
                    self.workspace_id,
                ),
            )

    def status(self, operation):
        with self.db() as db:
            row = db.execute("SELECT status FROM calls WHERE operation=?", (operation,)).fetchone()
            return row[0] if row else None

    def receipt(self, operation):
        self.recover()
        with self.db() as db:
            row = db.execute(
                """SELECT status,body FROM calls LEFT JOIN receipts USING(operation)
                WHERE operation=? AND workspace_id IS ?""",
                (operation, self.workspace_id),
            ).fetchone()
            if row:
                return dict(
                    status=row["status"], receipt=json.loads(row["body"]) if row["body"] else None
                )

    def recent(self, limit=100):
        """Read a bounded set of this workspace's activity, without changing job state."""
        with closing(
            sqlite3.connect(
                (self.root / "usage.sqlite3").as_uri() + "?mode=ro", uri=True, timeout=1
            )
        ) as db:
            db.row_factory = sqlite3.Row
            return db.execute(
                """SELECT operation, target, status, updated, audio_ms, body FROM calls
                LEFT JOIN receipts USING(operation) WHERE workspace_id=?
                ORDER BY updated DESC,operation LIMIT ?""",
                (self.workspace_id, limit),
            ).fetchall()

    def cancel(self, operation):
        with self.db() as db:
            return bool(
                db.execute(
                    """UPDATE calls SET status=CASE WHEN status='reserved'
                    THEN 'cancelled' ELSE 'cancelling' END,updated=?
                    WHERE operation=? AND workspace_id IS ? AND status IN ('reserved','dispatching')""",
                    (time.time(), operation, self.workspace_id),
                ).rowcount
            )

    def begin(self, operation):
        with self.db() as db:
            if not db.execute(
                "UPDATE calls SET status='dispatching',updated=? WHERE operation=? AND status='reserved'",
                (time.time(), operation),
            ).rowcount:
                raise Interrupted("Operation cancelled before submission")

    def finish(self, operation, usage=None, *, reconcile=False, receipt=None):
        """Only a confirmed final response can settle an uncertain dispatch."""
        with self.db() as db:
            row = db.execute(
                "SELECT status,billing FROM calls WHERE operation=?", (operation,)
            ).fetchone()
            allowed = ("unknown_remote_outcome",) if reconcile else ("dispatching", "cancelling")
            if not row or row["status"] not in allowed:
                raise Refused("No matching unsettled operation")
            if reconcile and usage is None:
                raise Refused("Reconciliation requires a confirmed outcome")
            if usage and row["billing"] == "subscription" and usage.cost_microusd is not None:
                raise ValueError("Subscription usage cannot be billed as an API charge")
            if usage is None:
                status = "unknown_remote_outcome"
            elif reconcile:
                status = "reconciled"
            else:
                status = "discarded" if row["status"] == "cancelling" else "complete"
            if receipt is not None:
                if status == "complete" and receipt.get("error"):
                    status = "rejected"
                db.execute("INSERT INTO receipts VALUES(?,?)", (operation, json.dumps(receipt)))
            db.execute(
                "UPDATE calls SET status=?,tokens=?,cost_microusd=?,updated=? WHERE operation=?",
                (
                    status,
                    usage.tokens if usage else None,
                    usage.cost_microusd if usage else None,
                    time.time(),
                    operation,
                ),
            )
            return status


class Runtime:
    """Only server-registered workers receive a packet. Policies cannot register code."""

    def __init__(self, root, *, workers=None, workspace_id=None):
        self.root = Path(root) / "khipu-harnesses"
        from .harness_api import ADAPTERS
        from .harness_worker import IsolatedWorker

        self.workers = dict(workers or {})
        if any(
            type(worker) is not IsolatedWorker
            and not (name in ADAPTERS and type(worker) is ADAPTERS[name][0])
            for name, worker in self.workers.items()
        ):
            raise ValueError("Only isolated protocol workers may be registered")
        self.ledger = (
            Ledger(self.root, workspace_id)
            if self.workers or (self.root / "usage.sqlite3").exists()
            else None
        )

    def limits(self, provider):
        try:
            data = json.loads((self.root / "limits.json").read_text(encoding="utf-8"))
            return Limits.model_validate(data[provider])
        except (OSError, ValueError, KeyError, TypeError):
            raise Refused("No valid operator limits for this provider") from None

    def allowances(self, current):
        """Use the same cross-workspace and cross-billing totals as admission."""
        from .harness_api import ADAPTERS

        if not self.ledger:
            return
        for name, worker in self.workers.items():
            if name not in ADAPTERS or current.get(name) != worker:
                continue
            provider = ADAPTERS[name][2]
            info = dict(
                harness_id=name, provider=provider, tokens_per_turn=worker.settings.tokens_per_turn
            )
            try:
                limits = self.limits(provider)
                if limits.billing != "subscription":
                    raise Refused("Subscription limits required")
            except Refused:
                yield dict(**info, remaining=None)
                continue
            with self.ledger.db() as db:
                used = self.ledger._totals(db, provider)
            yield dict(
                **info,
                deadline_seconds=limits.deadline_seconds,
                remaining={
                    key: max(0, getattr(limits, key) - used[key])
                    for key in ("calls", "audio_ms", "tokens")
                },
                slots=max(0, limits.concurrency - used["in_flight"]),
                held_tokens=used["held_tokens"],
                unknown=used["unknown"],
            )

    def execute(self, options, request, packet, *, stopped, memory=None, recheck=None):
        """Run once. A worker must confirm usage even if the provider omits counters."""
        from .external_access import check_text
        from .harness_listening import DirectListener

        target = request.target
        worker = self.workers.get(target.harness_id)
        if worker is None or self.ledger is None:
            raise Refused("The selected direct harness is disabled")

        def authorize():
            source = options.source
            request.authorize(source)
            if target.role == "listening":
                if isinstance(worker, DirectListener):
                    worker.check_packet(source, request, packet)
                return
            if isinstance(worker, DirectListener):
                from .harness_text import TextPacket

                if (
                    not isinstance(packet, TextPacket)
                    or (target.role == "decision") != (packet.task == "decision")
                    or not request.includes_memory
                    or not request.includes_speech
                    or request.uses_web
                    or request.tokens != worker.settings.tokens_per_turn
                    or recheck is None
                ):
                    raise Refused("Invalid direct text reservation")
            if getattr(options, target.role + "_harness") != target:
                raise Refused("Role binding changed")
            decision = options.decision.model_dump() if target.role == "decision" else None
            context = (
                {}
                if decision
                else dict(
                    memories="memory" in options.reasoning_context,
                    web="web" in options.reasoning_context,
                )
            )
            check_text(
                source, target.provider_id, target.model_id, decision=decision, context=context
            )

        authorize()
        limits = self.limits(target.provider_id)
        if isinstance(worker, DirectListener) and limits.billing != "subscription":
            raise Refused("Direct harnesses require subscription limits")
        op = request.operation
        self.ledger.recover()
        try:
            with self.ledger.lease(op):
                self.ledger.reserve(request, limits)
                deadline = time.monotonic() + limits.deadline_seconds
                dispatched = False

                def cancelled():
                    try:
                        return (
                            stopped()
                            or self.ledger.status(op) in {"cancelled", "cancelling"}
                            or self.limits(target.provider_id) != limits
                        )
                    except Refused:
                        return True

                def submit():
                    nonlocal dispatched
                    if memory is not None:
                        memory.check()
                    if recheck is not None:
                        recheck()
                    if cancelled() or time.monotonic() >= deadline:
                        raise Interrupted("Cancelled or policy changed before submission")
                    authorize()
                    self.ledger.begin(op)
                    dispatched = True

                try:
                    result, usage = worker(
                        request, packet, deadline=deadline, cancelled=cancelled, submit=submit
                    )
                    if cancelled() or time.monotonic() >= deadline:
                        self.ledger.cancel(op)
                    receipt = result.receipt if isinstance(result, Settlement) else None
                    if memory is not None and receipt is not None:
                        receipt = dict(receipt, memory_requested=True)
                    status = self.ledger.finish(op, Usage.model_validate(usage), receipt=receipt)
                except BaseException:
                    if dispatched:
                        self.ledger.finish(op)
                    else:
                        self.ledger.cancel(op)
                    raise
                if status == "rejected":
                    raise Refused(f"{target.harness_id} {target.role} rejected: {receipt['error']}")
                if status != "complete":
                    raise Interrupted("Late response discarded")
                if isinstance(result, Settlement):
                    response = dict(status=status, receipt=receipt, report=result.result)
                    # A local storage failure can never un-settle or replay the provider call.
                    if memory is not None:
                        response["record_id"] = memory.save(receipt, result.result, cancelled)
                    return response
                return result
        except BlockingIOError:
            raise Refused("Operation already in progress") from None


def mount(app, workspace, registry=None):
    """The host controls registration. Usage is global, individual jobs are workspace-bound."""
    from fastapi import HTTPException
    from fastapi import Request as HTTPRequest

    from .harness_api import configured, mount_auditions
    from .operation_policy import agent_of, require_local

    runtime = (
        Runtime(
            workspace.trial_root, workers=configured(workspace, registry), workspace_id=workspace.id
        )
        if workspace and getattr(workspace, "trial_root", None)
        else None
    )
    app.state.harness_runtime = runtime
    app.state.direct_workspace = workspace
    mount_auditions(app, runtime, workspace, registry)
    from .direct_text import DirectText
    from .harness_api import mount_text

    app.state.direct_text = DirectText(runtime, workspace, registry, app.state.disclosure_origins)
    mount_text(app, app.state.direct_text)

    @app.get("/api/owner/harnesses/usage")
    def usage(request: HTTPRequest):
        require_local(request)
        ledger = runtime.ledger if runtime else None
        if agent_of(request):
            raise HTTPException(403, "Harness inspection requires the local operator")
        providers = ledger.summary() if ledger else []
        return dict(
            scope="direct_harnesses",
            providers=providers,
            allowances=list(runtime.allowances(configured(workspace, registry)))
            if runtime and runtime.workers
            else [],
            jobs=list(ledger.jobs()) if ledger else [],
        )

    @app.get("/api/owner/harnesses/jobs/{operation}")
    def job(operation: str, request: HTTPRequest):
        require_local(request)
        ledger = runtime.ledger if runtime else None
        if agent_of(request):
            raise HTTPException(403, "Harness inspection requires the local operator")
        if ledger and (result := ledger.receipt(operation)):
            if result["status"] == "complete" and (result["receipt"] or {}).get("memory_requested"):
                from .direct_memory import current_link

                result.update(
                    current_link(workspace, app.state.disclosure_origins, result["receipt"])
                )
            return result
        raise HTTPException(404, "Unknown direct operation")

    @app.post("/api/owner/harnesses/jobs/{operation}/cancel")
    def cancel(operation: str, request: HTTPRequest):
        require_local(request)
        if agent_of(request):
            raise HTTPException(403, "Harness cancellation requires the local operator")
        ledger = runtime.ledger if runtime else None
        if not ledger or not ledger.cancel(operation):
            raise HTTPException(409, "No cancellable direct harness operation")
        return {"stop_requested": True}
