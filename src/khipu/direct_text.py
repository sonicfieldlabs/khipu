"""Local authority over text-only inquiries, comparisons and routing proposals."""

import json
import re
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Literal

from fastapi import HTTPException
from pydantic import Field

from .direct_memory import ARCHIVE, digest
from .external_access import require_access
from .harness_runtime import Interrupted, Refused, Request
from .harness_text import TextPacket
from .model_contracts import (
    Contract,
    DecisionCandidate,
    DecisionProposal,
    DecisionSettings,
    HarnessTarget,
)
from .operations import owner_deadline
from .source_inputs import owner_request
from .transport import admission_stopped


class Account(Contract):
    record_ref: str = Field(pattern=r"^[A-Za-z0-9_:-]{1,100}$")
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    event_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    origin: Literal["file", "generated", "live-input", "system-output"]
    source_sha256: str | None = Field(pattern=r"^[0-9a-f]{64}$")
    start_seconds: float | None = Field(ge=0)
    seconds: float | None = Field(gt=0)
    summary: str | None = Field(max_length=600)
    observations: list[str] = Field(max_length=6)
    limitations: list[str] = Field(max_length=3)

    def public(self, index):
        return dict(
            label=f"A{index + 1}",
            summary=self.summary,
            observations=self.observations,
            limitations=self.limitations,
        )


def accounts(origins, ids):
    if not 1 <= len(ids) <= 9 or len(set(ids)) != len(ids) or "oida" not in origins:
        raise HTTPException(409, "Select distinct accounts and connect the local policy owner")
    try:
        data = owner_request(
            origins["oida"],
            ARCHIVE + "evidence",
            data=json.dumps(dict(ids=ids)).encode(),
            timeout=10,
            response_limit=192 * 1024,
        )
        rows = [Account.model_validate(v) for v in data["accounts"]]
        if (
            data["contract"] != "oida/external-accounts/v1"
            or [r.record_ref for r in rows] != ids
            or any(not r.summary and not r.observations for r in rows)
        ):
            raise ValueError()
        return rows
    except (KeyError, ValueError, TypeError, HTTPException, OSError):
        raise HTTPException(423, "Selected listening evidence is withheld or unavailable") from None


def references(rows):
    return {row.record_ref: digest(row.model_dump()) for row in rows}


def ensure_current(origins, refs):
    if references(accounts(origins, list(refs))) != refs:
        raise HTTPException(423, "The permitted listening evidence has changed")


# Answers and rationales are never copied to the shared usage ledger, run summaries,
# generation prompts, exports or session reports. Only an operator can reopen them.
def result_path(workspace):
    root = Path(workspace.paths["station"])
    path = root / "direct-text.sqlite3"
    if root.resolve() != workspace.root / "station" or path.is_symlink():
        raise HTTPException(423, "Invalid workspace answer location")
    return path


def save(workspace, operation, refs, answer):
    path = result_path(workspace)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        path.chmod(0o600)
        db.execute("""CREATE TABLE IF NOT EXISTS results (
                   operation TEXT PRIMARY KEY, workspace TEXT, refs TEXT, report TEXT)""")
        db.execute(
            "INSERT INTO results VALUES(?,?,?,?)",
            (operation, workspace.id, json.dumps(refs), json.dumps(answer)),
        )


def read(workspace, origins, operation, request):
    if workspace and (path := result_path(workspace)).is_file():
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            row = db.execute(
                "SELECT refs, report FROM results WHERE operation=? AND workspace=?",
                (operation, workspace.id),
            ).fetchone()
        if row:
            refs = json.loads(row[0])
            ensure_current(origins, refs)
            request.state.text_records = refs
            return dict(
                operation=operation,
                accounts={f"A{i + 1}": k for i, k in enumerate(refs)},
                report=json.loads(row[1]),
            )
    raise HTTPException(404, "No retained answer for this operation")


def safe_question(value):
    # Model-generated route descriptions, library titles and filenames have no place
    # here. The operator's own inquiry still must not include a file locator or URI.
    if not value.strip() or re.search(r"(?i)(?:[a-z]+://|data:|[/\\])", value):
        raise Refused("Ask a question without paths or URLs")
    return value


def project_candidates(request, settings):
    host = request["context"]
    offered = host["candidates"]
    if not 1 <= len(offered) <= 24:
        raise Refused("Invalid number of candidates")
    allowed = set(request["allowed_actions"])
    if settings.allowed_actions:
        allowed.intersection_update(settings.allowed_actions)
    remaining = host["remaining"]
    if (
        not isinstance(remaining, dict)
        or not set(remaining) <= {"steps", "windows", "relistens", "branches", "generations"}
        or any(type(value) is not int or value < 0 for value in remaining.values())
        or remaining.get("steps", 1) == 0
        or remaining.get("windows", 1) == 0
    ):
        raise Refused("Invalid or exhausted decision budget")
    keys = {
        "relisten": "relistens",
        "analyze": "relistens",
        "branch": "branches",
        "generate": "generations",
    }
    choices = []
    seen = {"abstain"}
    for raw in offered:
        item = DecisionCandidate.model_validate(raw)
        if item.id in seen:
            raise Refused("Ambiguous routing candidate")
        seen.add(item.id)
        if item.action not in allowed or remaining.get(keys.get(item.action), 1) < 1:
            continue
        # Expose safe discriminators only, never executable arguments, source keys,
        # lease tokens, station names, library titles, account IDs or search queries.
        hints = {}
        for name in (
            "route_preset",
            "listening_mode",
            "source_kind",
            "pick",
            "generation_purpose",
            "generation_model",
            "model_id",
        ):
            v = item.arguments.get(name)
            if isinstance(v, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", v):
                hints[name] = v
        if selected := item.arguments.get("audio_model"):
            model = selected.get("model_id")
            if isinstance(model, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", model):
                hints["model_id"] = model
        tasks = item.arguments.get("analysis_tasks") or []
        if tasks and all(re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", v) for v in tasks):
            hints["analysis"] = tasks
        if item.action == "reason":
            hints["related_accounts"] = len(item.arguments.get("record_refs") or [])
        choices.append(dict(id=item.id, action=item.action, hints=hints))
    return choices


@dataclass(frozen=True)
class Admission:
    request_digest: str
    decision_digest: str
    recheck: Callable[[], None]

    def admit(self, request, decision):
        if digest(request) != self.request_digest or digest(decision) != self.decision_digest:
            raise Refused("The proposed move or decision context changed")
        self.recheck()
        return dict(
            status="admitted",
            decision_id=decision["id"],
            context_sha256=self.request_digest,
            authority="khipu",
        )


class Unconfirmed(Refused):
    """The process exited after submitting a packet with no confirmed settlement."""


class DirectText:
    def __init__(self, runtime, workspace, registry, origins):
        self.runtime, self.workspace, self.registry, self.origins = (
            runtime,
            workspace,
            registry,
            origins,
        )

    def worker(self, target, effort, *, before_capture=False):
        from .harness_api import configured

        name = target.harness_id
        worker = self.runtime.workers.get(name) if self.runtime else None
        if not worker or configured(self.workspace, self.registry).get(name) != worker:
            raise HTTPException(409, f"The {name} harness is disabled or changed")
        if not effort:
            raise HTTPException(409, f"Select an explicit {target.role} effort")
        try:
            limits = self.runtime.limits(target.provider_id)
            if limits.billing != "subscription" or limits.tokens < worker.settings.tokens_per_turn:
                raise Refused("Direct text requires sufficient subscription limits")
            if before_capture:
                self.runtime.ledger.check_text_capacity(
                    target.provider_id, limits, worker.settings.tokens_per_turn
                )
        except Refused as exc:
            raise HTTPException(409, str(exc)) from None
        return worker

    def invoke(
        self,
        source,
        target,
        effort,
        operation,
        ids,
        *,
        task,
        stopped,
        deadline=None,
        question=None,
        decision=None,
        choices=None,
        remaining=None,
        expected=None,
        verify=None,
        output_limit=None,
    ):
        from .harness_api import configured

        worker = self.worker(target, effort)
        result_path(self.workspace)
        require_access(source, "text", "speech", "memory")
        rows = accounts(self.origins, ids)
        refs = references(rows)
        if expected is not None and {r.record_ref: r.record_sha256 for r in rows} != expected:
            raise Refused("The selected account changed")
        for i, row in enumerate(rows):
            if row.origin == "system-output" and (i or source.kind not in {"radio", "microphone"}):
                raise Refused("A system-output account requires the original authorized source")
        if source.expected_source_sha256 and rows[0].source_sha256 != source.expected_source_sha256:
            raise Refused("The retained source no longer matches the listening")
        if (
            rows[0].start_seconds is not None
            and (
                abs(rows[0].start_seconds - source.start_seconds) > 0.001
                or rows[0].seconds is None
                or abs(rows[0].seconds - source.seconds) > 0.05
            )
            and expected is None
        ):
            raise Refused("The retained excerpt changed")
        data = dict(accounts=[r.public(i) for i, r in enumerate(rows)])
        if decision:
            data.update(candidates=choices, remaining=remaining)
        else:
            data.update(question=safe_question(question))
        packet = TextPacket(
            task,
            effort,
            json.dumps(data, ensure_ascii=False, separators=(",", ":")),
            decision.limits.max_output_tokens if decision else output_limit,
        )
        if len(packet.data.encode()) > 64000:
            raise Refused("Evidence exceeds the direct text packet limit")
        request = Request(
            operation=operation,
            target=target,
            audio_ms=0,
            tokens=worker.settings.tokens_per_turn,
            includes_text=True,
            includes_speech=True,
            includes_memory=True,
            uses_web=False,
        )
        options = SimpleNamespace(
            source=source,
            decision=decision,
            reasoning_context="memory",
            **{target.role + "_harness": target},
        )
        cutoff = min(
            t for t in (deadline, owner_deadline.get(), time.time() + 900) if t is not None
        )

        def cancelled():
            return (
                time.time() >= cutoff
                or admission_stopped()
                or stopped()
                or configured(self.workspace, self.registry).get(target.harness_id) != worker
            )

        def recheck():
            require_access(source, "text", "speech", "memory")
            if verify:
                verify()
            ensure_current(self.origins, refs)
            if cancelled():
                raise Interrupted("Direct text cancelled or expired")

        if cancelled():
            raise Interrupted("Direct text stopped before dispatch")
        try:
            result = self.runtime.execute(
                options, request, packet, stopped=cancelled, recheck=recheck
            )
        except (Refused, Interrupted) as exc:
            if self.runtime.ledger.status(operation) == "unknown_remote_outcome":
                raise Unconfirmed(
                    "Unknown remote outcome. Review the direct operation before continuing"
                ) from exc
            raise
        recheck()
        answer = result["report"]
        try:
            save(self.workspace, operation, refs, answer)
        except (sqlite3.Error, OSError):
            raise Refused("Text turn settled without a saved result. Do not replay") from None
        receipt = result["receipt"]
        return (
            dict(
                operation=operation,
                requested=receipt["requested"],
                effort=effort,
                effective_model=receipt["effective_model"],
                model_basis=receipt["model_basis"],
                usage=receipt["usage"],
                task=task,
                packet_sha256=receipt["text"]["packet_sha256"],
                accounts=len(refs),
            ),
            answer,
            recheck,
        )

    def route(self, source, pin, effort, request, *, stopped):
        target = HarnessTarget.model_validate(pin)
        settings = DecisionSettings.model_validate(request["settings"])
        if (
            not settings.enabled
            or not settings.allow_external_text
            or settings.fallback != "stop"
            or target.role != "decision"
            or target.provider_id != settings.provider_id
            or target.model_id != settings.model_id
            or settings.limits.max_cost_usd is not None
        ):
            raise Refused("Decision binding or external text authorization changed")
        host = request["context"]
        until = datetime.fromisoformat(host["fresh_until"])
        if until.tzinfo is None or until.timestamp() <= time.time():
            raise Refused("Decision expired")
        choices = project_candidates(request, settings)
        bound = digest(request)

        def verify():
            if digest(request) != bound:
                raise Refused("The routing context changed")

        ids = list(dict.fromkeys([request["record_id"], *request.get("comparison_ids", [])]))
        info, answer, check = self.invoke(
            source,
            target,
            effort,
            request["request_id"],
            ids,
            task="decision",
            stopped=stopped,
            deadline=min(until.timestamp(), time.time() + settings.limits.deadline_seconds),
            decision=settings,
            choices=choices,
            remaining=host["remaining"],
            verify=verify,
        )
        selected = answer["candidate_id"]
        abstained = selected == "abstain"
        item = None if abstained else next(c for c in host["candidates"] if c["id"] == selected)
        action = item["action"] if item else "stop"
        args = deepcopy(item["arguments"]) if item else {}
        result = dict(
            contract="khipu/direct-decision/v1",
            id=request["request_id"],
            chain_id=request["chain_id"],
            record_id=ids[0],
            status="complete",
            action=action,
            provider_id=target.provider_id,
            model_id=info["effective_model"],
            basis="direct_harness",
            event_type="attention",
            direct=info,
            prepared_context=dict(host_context=deepcopy(host)),
            proposal=DecisionProposal(
                candidate_id=None if abstained else selected,
                action=action,
                arguments=args,
                abstained=abstained,
                requested_model=target.model_id,
                actual_model=info["effective_model"],
                context_sha256=bound,
                input_sha256=info["packet_sha256"],
                usage_tokens=(info["usage"] or {}).get("totalTokens"),
            ).model_dump(),
            decision=dict(
                summary="Declined all moves" if abstained else f"Selected {selected}",
                next_move={
                    "action": action,
                    "reason": "Follow the selected " + action + " option",
                    **deepcopy(args),
                },
            ),
        )
        return result, Admission(bound, digest(result), check)
