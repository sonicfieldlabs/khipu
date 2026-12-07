"""Proposed exact-delivery owner adapter. Production admission remains closed.

The injected peer is a bounded request callable; tests use an isolated fake owner.
A matching advertised capability is not live qualification or spending authority.
"""

import base64
import copy
import logging
import math
import re
from contextlib import closing, contextmanager
from decimal import Decimal

from .. import sqlite_util
from .evaluation_store import EvaluationStore
from .evaluations import require
from .identity import workspace_id
from .imports import canonical, parse
from .sources import digest

LOGGER = logging.getLogger(__name__)

CONTRACT = "khipu/eval-owner/v1"
GATES = [
    "exact_delivery",
    "fresh_context",
    "no_fallback",
    "idempotency",
    "cancel_settlement",
    "cost_reservation",
    "input_isolation",
]


def inspect(reads, workspace):
    """Allowlisted, read-only probe; no model warming, execution or admission."""
    try:
        with reads.budget(8):
            identity = reads.call("oida", "/owner/identity", limit=65536)
            capability = reads.call("oida", "/owner/eval/capabilities", limit=131072)
        bound = bool(
            workspace
            and identity.get("workspace_id") == workspace.get("id")
            and identity.get("generation") == workspace.get("generation")
        )
        supported = capability.get("contract") == CONTRACT and all(
            capability.get("guarantees", {}).get(k) is True for k in GATES
        )
        deployments = [
            {k: d[k] for k in ("id", "provider", "model", "revision")}
            for d in capability.get("deployments", [])[:128]
            if isinstance(d, dict)
            and all(
                isinstance(d.get(k), str) and 0 < len(d[k]) <= 200
                for k in ("id", "provider", "model", "revision")
            )
        ]
        return dict(
            contract=CONTRACT,
            reachable=True,
            workspace_bound=bound,
            advertised_contract_supported=supported,
            deployments=deployments,
            execution_available=False,
            reasons=["Live owner qualification and spending admission are not installed"],
            guarantees=GATES,
        )
    except Exception:
        return dict(
            contract=CONTRACT,
            reachable=False,
            workspace_bound=False,
            advertised_contract_supported=False,
            deployments=[],
            execution_available=False,
            reasons=["Exact-delivery owner capability unavailable; no fallback"],
            guarantees=GATES,
        )


class OwnerAdapter:
    """Durable intent and budget hold precede every injected owner request.

    No HTTP execution route constructs this adapter with fixture admission. Even
    a conforming live advertisement is rejected until separately qualified.
    """

    def __init__(self, root, workspace, peer, *, fixture_admission=False, budget_usd=0):
        require(math.isfinite(budget_usd) and 0 <= budget_usd <= 100, "Invalid adapter budget")
        self.files = EvaluationStore(root, workspace)
        self.workspace, self.peer, self.fixture_admission = workspace, peer, fixture_admission
        self.budget = budget_usd

    @contextmanager
    def db(self):
        directory = self.files.path("owner_operations")
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = directory / "operations.sqlite3"
        require(
            not any(
                (directory / ("operations.sqlite3" + suffix)).is_symlink()
                for suffix in ("", "-wal", "-shm", "-journal")
            ),
            "Operation store cannot alias another path",
        )
        with closing(sqlite_util.connect(path, timeout=5, isolation_level="")) as db, db:
            db.execute(
                "PRAGMA synchronous=FULL"
            )  # a spending record: every commit reaches the disk
            db.execute(
                "CREATE TABLE IF NOT EXISTS operations(id TEXT PRIMARY KEY, workspace TEXT NOT NULL, request BLOB NOT NULL, state TEXT NOT NULL, reserved REAL NOT NULL, charged REAL, result BLOB)"
            )
            db.execute("BEGIN IMMEDIATE")
            yield db

    def admission(self):
        require(
            self.fixture_admission,
            "Live execution unavailable: owner qualification and spending admission required",
        )
        proof = self.peer("GET", "/owner/eval/capabilities", None, 5)
        require(
            proof.get("contract") == CONTRACT
            and proof.get("execution_class") == "isolated_fixture"
            and proof.get("workspace") == self.workspace
            and all(proof.get("guarantees", {}).get(k) is True for k in GATES),
            "Exact owner contract or workspace unavailable; no fallback",
        )
        return proof

    def prepare(self, audio, envelope, deployment, operation_id, timeout, maximum_cost):
        require(bool(re.fullmatch(r"[a-f0-9]{32}", operation_id)), "Invalid operation identity")
        require(
            isinstance(audio, bytes) and 0 < len(audio) <= 8 * 1024 * 1024, "Invalid bounded audio"
        )
        require(
            1 <= timeout <= 60 and math.isfinite(maximum_cost) and 0 <= maximum_cost <= self.budget,
            "Invalid timeout or cost ceiling",
        )
        require(
            set(envelope) == {"system", "user", "stage", "tools", "fresh_context", "sha256"}
            and len(canonical(envelope)) <= 65536
            and all(isinstance(envelope[k], str) for k in ("user", "stage"))
            and (envelope["system"] is None or isinstance(envelope["system"], str))
            and envelope["tools"] == []
            and envelope["fresh_context"] is True
            and digest(canonical({k: v for k, v in envelope.items() if k != "sha256"}))
            == envelope["sha256"],
            "Request envelope must bind exact isolated delivery",
        )
        proof = self.admission()
        matches = [d for d in proof.get("deployments", []) if d.get("id") == deployment]
        require(len(matches) == 1, "Selected deployment absent or ambiguous; no fallback")
        target = matches[0]
        require(
            set(target) == {"id", "provider", "model", "revision"}
            and all(isinstance(v, str) and 0 < len(v) <= 200 for v in target.values()),
            "Invalid deployment identity",
        )
        body = dict(
            contract=CONTRACT,
            workspace=self.workspace,
            operation_id=operation_id,
            deployment=copy.deepcopy(target),
            input_sha256=digest(audio),
            media_type="audio/wav",
            audio_base64=base64.b64encode(audio).decode(),
            envelope=copy.deepcopy(envelope),
            timeout_seconds=timeout,
            maximum_cost_usd=maximum_cost,
        )
        return dict(body, sha256=digest(canonical(body)))

    def execute(self, request):
        # Requests are prepared locally, not accepted from a public HTTP body.
        self.admission()
        require(
            request["workspace"] == self.workspace
            and request["contract"] == CONTRACT
            and request["sha256"]
            == digest(canonical({k: v for k, v in request.items() if k != "sha256"})),
            "Request changed",
        )
        expected = self.prepare(
            base64.b64decode(request["audio_base64"], validate=True),
            request["envelope"],
            request["deployment"]["id"],
            request["operation_id"],
            request["timeout_seconds"],
            request["maximum_cost_usd"],
        )
        require(expected == request, "Deployment revision or exact request changed")
        op = request["operation_id"]
        with self.db() as db:
            previous = db.execute(
                "SELECT workspace,request FROM operations WHERE id=?", (op,)
            ).fetchone()
            if previous:
                require(
                    previous == (str(workspace_id(self.workspace)), canonical(request)),
                    "Operation identity belongs to different input or workspace",
                )
                existing = True
            else:
                total = sum(
                    (
                        Decimal(str(row[0]))
                        for row in db.execute(
                            "SELECT CASE WHEN charged IS NULL THEN reserved ELSE charged END FROM operations"
                        )
                    ),
                    Decimal(0),
                )
                require(
                    total + Decimal(str(request["maximum_cost_usd"])) <= Decimal(str(self.budget)),
                    "Global adapter budget held or exhausted",
                )
                require(
                    db.execute("SELECT COUNT(*) FROM operations").fetchone()[0] < 2000,
                    "Operation store capacity reached",
                )
                db.execute(
                    "INSERT INTO operations VALUES(?,?,?,?,?,?,?)",
                    (
                        op,
                        str(workspace_id(self.workspace)),
                        canonical(request),
                        "unknown",
                        request["maximum_cost_usd"],
                        None,
                        None,
                    ),
                )
                existing = False
        if existing:
            return self.read(op)  # Never dispatch an uncertain or terminal ID again.
        try:
            value = self.peer("POST", "/owner/eval/execute", request, request["timeout_seconds"])
            self.settle(request, value)
        except (
            Exception
        ) as exc:  # A timeout/malformed response is unknown, with its cost hold retained.
            LOGGER.debug("benchmark: an execution's answer is unknown (%s)", type(exc).__name__)
        return self.read(op)

    def settle(self, request, result):
        require(
            isinstance(result, dict) and len(canonical(result)) <= 131072, "Unbounded owner receipt"
        )
        require(
            set(result)
            == {
                "contract",
                "operation_id",
                "request_sha256",
                "input_sha256",
                "envelope_sha256",
                "deployment",
                "workspace",
                "state",
                "text",
                "cost_usd",
                "physical_model_calls",
                "evidence_class",
                "fresh_context",
                "tools",
                "cancel_settled",
            },
            "Owner receipt schema mismatch",
        )
        require(
            result["contract"] == CONTRACT
            and result["operation_id"] == request["operation_id"]
            and result["request_sha256"] == request["sha256"]
            and result["input_sha256"] == request["input_sha256"]
            and result["envelope_sha256"] == request["envelope"]["sha256"]
            and result["deployment"] == request["deployment"]
            and result["workspace"] == request["workspace"]
            and result["fresh_context"] is True
            and result["tools"] == []
            and result["evidence_class"] == "fixture",
            "Owner delivery attestation failed; no substitution",
        )
        require(
            result["state"] in {"completed", "not_executed", "cancelled"}, "Outcome not settled"
        )
        cost, calls = result["cost_usd"], result["physical_model_calls"]
        require(
            type(cost) in (float, int)
            and math.isfinite(cost)
            and 0 <= cost <= request["maximum_cost_usd"]
            and type(calls) is int
            and calls == 0,
            "Invalid fixture cost/call attestation",
        )
        require(
            isinstance(result["text"], str) and len(result["text"].encode()) <= 65536,
            "Invalid response text",
        )
        require(
            result["state"] != "not_executed" or (not result["text"] and cost == 0),
            "Not-executed proof conflicts with output or cost",
        )
        require(
            result["state"] != "cancelled" or result["cancel_settled"] is True,
            "Cancellation not acknowledged as settled",
        )
        with self.db() as db:
            row = db.execute(
                "SELECT request,state,result FROM operations WHERE id=?", (request["operation_id"],)
            ).fetchone()
            require(row and row[0] == canonical(request), "Unknown admitted request")
            require(
                row[1] == "unknown" or row[2] == canonical(result),
                "Conflicting terminal owner receipt",
            )
            db.execute(
                "UPDATE operations SET state=?,charged=?,result=? WHERE id=?",
                (result["state"], cost, canonical(result), request["operation_id"]),
            )

    def read(self, operation_id):
        require(bool(re.fullmatch(r"[a-f0-9]{32}", operation_id)), "Invalid operation identity")
        with self.db() as db:
            row = db.execute(
                "SELECT workspace,request,state,reserved,charged,result FROM operations WHERE id=?",
                (operation_id,),
            ).fetchone()
        require(
            row and row[0] == str(workspace_id(self.workspace)),
            "Operation unavailable in this workspace",
        )
        return dict(
            operation_id=operation_id,
            request=parse(row[1]),
            state=row[2],
            reserved_usd=row[3],
            charged_usd=row[4],
            receipt=parse(row[5]) if row[5] else None,
            retry_allowed=False,
        )

    def reconcile(self, operation_id, *, cancel=False):
        self.admission()
        record = self.read(operation_id)
        request = record["request"]
        require(
            request["workspace"] == self.workspace,
            "Reactivate the original owner generation before settlement",
        )
        if record["state"] != "unknown":
            return record
        try:
            value = self.peer(
                "POST" if cancel else "GET",
                "/owner/eval/operations/" + operation_id + ("/cancel" if cancel else ""),
                {"request_sha256": request["sha256"]} if cancel else None,
                5,
            )
            self.settle(request, value)
        except Exception as exc:
            LOGGER.debug("benchmark: an operation's answer is unknown (%s)", type(exc).__name__)
        return self.read(operation_id)
