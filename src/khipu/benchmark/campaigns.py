"""Frozen conformance campaigns, durable attempts and explicit recovery."""

import base64
import copy
import logging
import threading
from collections import Counter
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..operations import now
from ..runtime_identity import snapshot
from . import catalog
from .campaign_store import TERMINAL, CampaignStore
from .executor import LIVE_GATES, ConformanceExecutor, KnownFailure, UnknownOutcome
from .identity import same_workspace
from .imports import canonical, parse
from .sources import digest

LOGGER = logging.getLogger(__name__)

EXERCISES = ["soundscape_to_text", "sound_matter", "acousmatic_contract", "fart"]


class Configuration(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    suite: str = Field(default="builtin", pattern=r"^(builtin|dataset-[a-f0-9]{32})$")
    deployment: str = Field(default="khipu-conformance-v1", min_length=1, max_length=200)
    exercises: list[
        Literal["soundscape_to_text", "sound_matter", "acousmatic_contract", "fart"]
    ] = Field(default_factory=lambda: list(EXERCISES), min_length=1, max_length=4)
    conditions: list[Literal["native", "guided", "instrumented"]] = Field(
        default_factory=lambda: ["native"], min_length=1, max_length=3
    )
    include_spontaneous: bool = True
    seed: int = Field(default=0, ge=0, le=2147483647)
    additional_repetitions: int = Field(default=0, ge=0, le=2)
    robustness_item_ids: list[str] = Field(default_factory=list, max_length=4)
    max_attempts: int = Field(default=1, ge=1, le=3)
    timeout_seconds: int = Field(default=30, ge=5, le=60)

    @model_validator(mode="after")
    def valid(self):
        for values in (self.exercises, self.conditions, self.robustness_item_ids):
            if len(set(values)) != len(values):
                raise ValueError("Duplicate selections are not allowed")
        if bool(self.additional_repetitions) != bool(self.robustness_item_ids):
            raise ValueError("Robustness repetitions need an explicit item subset")
        return self


class Freeze(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    configuration: Configuration
    expected: str = Field(pattern="^[a-f0-9]{64}$")
    idempotency_key: str = Field(pattern="^[A-Za-z0-9_-]{1,80}$")


class Campaigns:
    def __init__(self, root, workspace=None, transport=None, executor=None):
        self.store = CampaignStore(root)
        self.workspace = workspace
        self.transport = transport
        self.executor = executor or ConformanceExecutor(root)
        self.runtime_identity = snapshot()
        self.lock = threading.RLock()
        self.live = {}
        from .datasets import Datasets

        self.datasets = Datasets(root, workspace)

    def corpus(self, suite):
        return (
            catalog.document("corpus.json")
            if suite == "builtin"
            else self.datasets.corpus(suite.removeprefix("dataset-"))
        )

    def input(self, suite, item, clip):
        return (
            catalog.subject_input(item, clip)
            if suite == "builtin"
            else self.datasets.input(suite.removeprefix("dataset-"), item, clip)
        )

    def workers(self):
        with self.lock:
            return [t for t in self.live.values() if t.is_alive()]

    def qualification(self):
        return {
            "conformance": self.executor.qualification(),
            "live": {"qualified": False, "reasons": LIVE_GATES},
        }

    def preview(self, configuration):
        config = (
            configuration
            if isinstance(configuration, Configuration)
            else Configuration.model_validate(configuration)
        )
        corpus, recipes = self.corpus(config.suite), catalog.exercises()
        dataset = (
            None
            if config.suite == "builtin"
            else self.datasets.read(config.suite.removeprefix("dataset-"))
        )
        proof = self.executor.qualification(probe=True)
        reasons = (
            []
            if config.deployment == self.executor.deployment and proof["qualified"]
            else list(LIVE_GATES)
            if config.deployment != self.executor.deployment
            else [proof["reason"]]
        )
        items = [i for i in corpus["items"] if i["exercise"] in config.exercises]
        if not set(config.robustness_item_ids) <= {i["id"] for i in items}:
            raise HTTPException(422, "Robustness subset must belong to the selected items")
        if not items:
            raise HTTPException(422, "No dataset items match the selected exercises")
        trials = []
        for item in items:
            exercise = next(e for e in recipes["exercises"] if e["id"] == item["exercise"])
            for clip in item["asset_ids"]:
                blind = (
                    self.datasets.bound_input(dataset, item["id"], clip)
                    if dataset
                    else self.input(config.suite, item["id"], clip)
                )
                for variant in exercise["variants"]:
                    if variant["id"] == "spontaneous" and not config.include_spontaneous:
                        continue
                    conditions = (
                        ["direct_raw"]
                        if variant["conditions"] == ["direct_raw"]
                        else config.conditions
                    )
                    for condition in conditions:
                        measured = (
                            catalog.measurements(blind["audio"])
                            if condition == "instrumented"
                            else None
                        )
                        envelope = catalog.request_envelope(
                            item["exercise"], variant["id"], condition, measured=measured
                        )
                        repeats = (
                            config.additional_repetitions
                            if item["id"] in config.robustness_item_ids
                            else 0
                        )
                        for repetition in range(repeats + 1):
                            trials.append(
                                dict(
                                    item_id=item["id"],
                                    clip_id=clip,
                                    exercise=item["exercise"],
                                    variant=variant["id"],
                                    condition=condition,
                                    repetition=repetition,
                                    primary=variant["primary"],
                                    input_sha256=blind["sha256"],
                                    envelope=envelope,
                                    measurements=measured,
                                    passes=2 if measured else 1,
                                )
                            )
        if len(trials) > 96:
            raise HTTPException(422, "Conformance matrix exceeds 96 trials")
        trials.sort(key=lambda t: digest(canonical([config.seed, t])))
        plan = dict(
            contract="khipu/benchmark-plan/v1",
            runtime_identity=self.runtime_identity,
            configuration=config.model_dump(),
            workspace=self.workspace,
            resources_sha256=digest(catalog.ROOT.joinpath("manifest.json").read_bytes()),
            recipe_sha256=recipes["sha256"],
            corpus_sha256=digest(catalog.resource("corpus.json"))
            if config.suite == "builtin"
            else corpus["sha256"],
            qualification=proof,
            evidence_class="fixture",
            quality_eligible=False,
            trials=trials,
            subject_invocations=len(trials),
            process_passes=sum(t["passes"] for t in trials),
            physical_model_calls=0,
            maximum_cost_usd=0,
            execution_policy={
                "concurrency": 1,
                "maximum_response_bytes": 65536,
                "pause_stop_boundary": "sealed_pass",
                "subject_io": "anonymous_stdin_stdout",
                "unknown_outcome": "reconcile_without_retry",
            },
            maximum_attempts=sum(t["passes"] for t in trials) * config.max_attempts,
        )
        return {
            "plan": plan,
            "sha256": digest(canonical(plan)),
            "runnable": not reasons,
            "reasons": reasons,
        }

    def freeze(self, request):
        value = self.preview(request.configuration)
        if value["sha256"] != request.expected:
            raise HTTPException(409, "Preview changed; review the effective plan again")
        if not value["runnable"]:
            raise HTTPException(409, "Deployment is not qualified for this campaign")
        return self.project(self.store.freeze(value["plan"], request.idempotency_key))

    def project(self, state, detail=False):
        self.check_workspace(state)
        counts = dict(Counter(t["status"] for t in state["trials"].values()))
        status = state["status"]
        if status in {"running", "queued", "pausing", "stopping"} and not self.is_live(state["id"]):
            status = "needs_review"
        result = {k: state[k] for k in ("id", "contract", "created_at")}
        result.update(
            status=status,
            stored_status=state["status"],
            counts=counts,
            plan_sha256=digest(canonical(state["plan"])),
            evidence_class="fixture",
            quality_eligible=False,
            configuration=state["plan"]["configuration"],
            process_passes=state["plan"]["process_passes"],
            physical_model_calls=0,
            workspace=state["plan"]["workspace"],
            worker_active=self.is_live(state["id"]),
        )
        if detail:
            result["plan"] = state["plan"]
            result["trials"] = [
                {
                    "id": t["id"],
                    "status": t["status"],
                    "item_id": t["spec"]["item_id"],
                    "exercise": t["spec"]["exercise"],
                    "variant": t["spec"]["variant"],
                    "condition": t["spec"]["condition"],
                    "repetition": t["spec"]["repetition"],
                    "attempts": len(t["attempts"]),
                    "sealed_passes": len(t["passes"]),
                }
                for t in state["trials"].values()
            ]
        return result

    def is_live(self, identifier):
        with self.lock:
            thread = self.live.get(identifier)
            return bool(thread and thread.is_alive())

    def list(self):
        states, unavailable = self.store.list(self.project)
        return {
            "campaigns": [s for s in sorted(states, key=lambda s: s["created_at"], reverse=True)],
            "unavailable": unavailable,
        }

    def detail(self, identifier):
        state, events = self.store.read(identifier)
        return dict(
            self.project(state, detail=True),
            journal={"events": len(events), "head_sha256": events[-1]["sha256"]},
        )

    def trial(self, identifier, trial_id):
        state, _ = self.store.read(identifier)
        self.check_workspace(state)
        if trial_id not in state["trials"]:
            raise HTTPException(404, "Trial not found")
        return dict(
            contract="khipu/benchmark-trial/v1",
            campaign_id=identifier,
            evidence_class="fixture",
            quality_eligible=False,
            trial=state["trials"][trial_id],
        )

    def check_workspace(self, state):
        if not same_workspace(state["plan"]["workspace"], self.workspace):
            raise HTTPException(409, "Campaign belongs to another workspace")

    def _action(self, identifier, status):
        if self.transport:
            try:
                created_at = self.store.read(identifier)[0]["created_at"]
            except HTTPException:
                created_at = None
            self.transport().save_action(
                dict(
                    id="eval-" + identifier,
                    owner="khipu-eval",
                    path="eval/campaign/" + identifier,
                    created_at=created_at,
                    contract="khipu/benchmark-campaign-action/v1",
                    evidence_class="fixture",
                    campaign_id=identifier,
                    operation_id=None,
                    job_id=None,
                ),
                status,
            )

    def start(self, identifier):
        with self.lock:
            if self.is_live(identifier):
                return self.detail(identifier)
            prior, _ = self.store.read(identifier)
            self.check_workspace(prior)
            if prior["status"] in {"complete", "partial", "failed", "cancelled"}:
                return self.project(prior)
            lease = self.store.lease()
            manager, admitted, epoch = None, False, None
            try:
                state, _ = self.store.read(identifier)
                if state["status"] not in {"frozen", "paused"}:
                    raise HTTPException(
                        409, "Campaign is not ready to start; reconcile uncertain work first"
                    )
                current = self.preview(state["plan"]["configuration"])
                if not same_workspace(state["plan"]["workspace"], self.workspace):
                    raise HTTPException(409, "Campaign belongs to another workspace")
                # Keep the original activation in immutable experiment provenance.
                # Start still performs fresh qualification and transport admission.
                current["plan"]["workspace"] = state["plan"]["workspace"]
                if not current["runnable"] or current["plan"] != state["plan"]:
                    raise HTTPException(
                        409, "Workspace, resources or qualification changed; freeze a new campaign"
                    )
                for other in self.list()["campaigns"]:
                    if other["id"] != identifier and other["status"] == "needs_review":
                        raise HTTPException(409, "Reconcile the previous uncertain campaign first")
                manager = self.transport() if self.transport else None
                if manager:
                    epoch = manager.admit()
                    admitted = True
                with self.store.edit(identifier) as (_, append):
                    append("queued", {"campaign": {"status": "queued"}})
                self._action(identifier, "running")
                thread = threading.Thread(
                    target=self._work,
                    args=(identifier, lease, manager, epoch),
                    daemon=True,
                    name="khipu-eval-" + identifier[:8],
                )
                self.live[identifier] = thread
                thread.start()
                return self.detail(identifier)
            except BaseException:
                lease.close()
                raise
            finally:
                if manager and admitted:
                    with manager.lock:
                        manager.requests -= 1

    def command(self, identifier, action, origin="campaign"):
        if action == "resume":
            return self.start(identifier)
        if action == "reconcile":
            return self.reconcile(identifier)
        if action not in {"pause", "stop"}:
            raise HTTPException(422, "Choose pause, resume, stop or reconcile")
        with self.lock:
            live = self.is_live(identifier)
            with self.store.edit(identifier) as (state, append):
                self.check_workspace(state)
                if state["status"] in {"complete", "partial", "cancelled", "failed"}:
                    return self.project(state)
                if state["status"] == "needs_review" or (
                    not live and state["status"] in {"queued", "running", "pausing", "stopping"}
                ):
                    raise HTTPException(
                        409, "Reconcile the uncertain outcome before changing state"
                    )
                target = (
                    ("pausing" if action == "pause" else "stopping")
                    if live
                    else ("paused" if action == "pause" else "cancelled")
                )
                if not live and action == "stop":
                    for trial in list(state["trials"].values()):
                        if trial["status"] not in TERMINAL:
                            append("trial_cancelled", {"trial": dict(trial, status="cancelled")})
                append(
                    action + "_requested", {"campaign": {"status": target, "pause_origin": origin}}
                )
            if not live:
                self._action(identifier, target)
        return self.detail(identifier)

    def transport_command(self, action):
        for state in self.list()["campaigns"]:
            try:
                if action in {"pause", "stop"} and (
                    state["worker_active"] or (action == "stop" and state["status"] == "paused")
                ):
                    self.command(state["id"], action, "transport")
            except HTTPException:
                pass
        # Global resume reopens admission; campaign resume remains an explicit action.

    def reconcile(self, identifier):
        with self.lock:
            if self.is_live(identifier):
                raise HTTPException(409, "Wait for the active worker to settle")
            lease = self.store.lease()
            try:
                with self.store.edit(identifier) as (state, append):
                    self.check_workspace(state)
                    if state["status"] not in {
                        "running",
                        "queued",
                        "pausing",
                        "stopping",
                        "needs_review",
                    }:
                        return self.project(state)
                    for trial in list(state["trials"].values()):
                        if trial["status"] == "running":
                            trial = copy.deepcopy(trial)
                            trial["status"] = "unknown"
                            if trial["attempts"]:
                                trial["attempts"][-1]["status"] = "unknown"
                            append("outcome_unknown", {"trial": trial})
                    target = (
                        "paused"
                        if any(t["status"] == "planned" for t in state["trials"].values())
                        else "partial"
                    )
                    append("reconciled_without_redispatch", {"campaign": {"status": target}})
                self._action(identifier, target)
            finally:
                lease.close()
        return self.detail(identifier)

    def _work(self, identifier, lease, manager, epoch):
        try:
            while True:
                with self.store.edit(identifier) as (state, append):
                    if manager and (
                        manager.closed.is_set()
                        or manager.mode == "stopped"
                        or epoch != manager.epoch
                    ):
                        append("transport_stopped", {"campaign": {"status": "stopping"}})
                    elif (
                        manager
                        and manager.mode == "paused"
                        and state["status"] not in {"stopping", "needs_review"}
                    ):
                        append("transport_paused", {"campaign": {"status": "pausing"}})
                    if state["status"] == "needs_review":
                        break
                    if state["status"] in {"pausing", "stopping"}:
                        if state["status"] == "stopping":
                            for row in list(state["trials"].values()):
                                if row["status"] not in TERMINAL:
                                    append(
                                        "trial_cancelled", {"trial": dict(row, status="cancelled")}
                                    )
                        append(
                            "safe_boundary",
                            {
                                "campaign": {
                                    "status": "paused"
                                    if state["status"] == "pausing"
                                    else "cancelled"
                                }
                            },
                        )
                        break
                    trial = next(
                        (
                            copy.deepcopy(t)
                            for t in state["trials"].values()
                            if t["status"] == "planned"
                        ),
                        None,
                    )
                    if trial is None:
                        status = (
                            "complete"
                            if all(t["status"] == "completed" for t in state["trials"].values())
                            else "partial"
                        )
                        append("settled", {"campaign": {"status": status}})
                        break
                    spec = trial["spec"]
                    plan = state["plan"]
                    config = plan["configuration"]
                    if (
                        digest(catalog.ROOT.joinpath("manifest.json").read_bytes())
                        != plan["resources_sha256"]
                    ):
                        raise ValueError("Frozen resources changed")
                    blind = self.input(config["suite"], spec["item_id"], spec["clip_id"])
                    if blind["sha256"] != spec["input_sha256"]:
                        raise ValueError("Frozen input changed")
                    observation = trial["passes"][0]["receipt"]["text"] if trial["passes"] else None
                    envelope = catalog.request_envelope(
                        spec["exercise"],
                        spec["variant"],
                        spec["condition"],
                        measured=spec["measurements"],
                        observation=observation,
                    )
                    if not trial["passes"] and envelope != spec["envelope"]:
                        raise ValueError("Frozen request changed")
                    attempt = dict(
                        id=uuid4().hex,
                        stage=len(trial["passes"]),
                        status="dispatching",
                        started_at=now(),
                        request=envelope,
                    )
                    trial["attempts"].append(attempt)
                    trial["status"] = "running"
                    append("dispatch_intent", {"campaign": {"status": "running"}, "trial": trial})
                result = None
                try:
                    result = self.executor.execute(
                        blind["audio"],
                        envelope,
                        attempt["id"],
                        config["timeout_seconds"],
                        lease.fileno(),
                    )
                    receipt = result["receipt"]
                    if len(result["raw"]) > 65536 or parse(result["raw"]) != receipt:
                        raise UnknownOutcome("Raw response differs from parsed receipt")
                    if (
                        receipt["input_sha256"] != spec["input_sha256"]
                        or receipt["request_sha256"] != envelope["sha256"]
                        or receipt["deployment"] != config["deployment"]
                        or receipt["operation_id"] != attempt["id"]
                    ):
                        raise UnknownOutcome("Attestation differs from frozen request")
                    sealed = dict(
                        contract="khipu/benchmark-response/v1",
                        sealed_at=now(),
                        request=envelope,
                        raw_base64=base64.b64encode(result["raw"]).decode(),
                        raw_sha256=digest(result["raw"]),
                        text_sha256=digest(receipt["text"].encode()),
                        receipt=receipt,
                        process_wall_ms=result["wall_ms"],
                    )
                    sealed["sha256"] = digest(canonical(sealed))
                    trial["passes"].append(sealed)
                    trial["attempts"][-1]["status"] = "completed"
                    trial["attempts"][-1]["seal_sha256"] = sealed["sha256"]
                    trial["status"] = (
                        "completed" if len(trial["passes"]) == spec["passes"] else "planned"
                    )
                    if trial["status"] == "completed":
                        trial["selected_response_sha256"] = sealed["sha256"]
                    kind = "response_sealed"
                except KnownFailure:
                    trial["attempts"][-1]["status"] = "not_executed"
                    trial["attempts"][-1]["error_code"] = "known_not_executed"
                    count = sum(a["stage"] == attempt["stage"] for a in trial["attempts"])
                    trial["status"] = "planned" if count < config["max_attempts"] else "failed"
                    kind = "known_dispatch_failure"
                except Exception as exc:
                    # Timeouts, invalid results and ambiguous errors never resubmit.
                    trial["attempts"][-1]["status"] = "unknown"
                    trial["attempts"][-1]["error_code"] = "outcome_unknown"
                    raw = (
                        result.get("raw") if isinstance(result, dict) else getattr(exc, "raw", None)
                    )
                    if isinstance(raw, bytes) and len(raw) <= 65536:
                        trial["attempts"][-1]["unverified_response"] = {
                            "raw_base64": base64.b64encode(raw).decode(),
                            "sha256": digest(raw),
                        }
                    trial["status"] = "unknown"
                    kind = "outcome_unknown"
                with self.store.edit(identifier) as (_, append):
                    trial["attempts"][-1]["finished_at"] = now()
                    change = {"trial": trial}
                    if trial["status"] == "unknown":
                        change["campaign"] = {"status": "needs_review"}
                    append(kind, change)
        except Exception:
            try:
                with self.store.edit(identifier) as (_, append):
                    append("worker_fault", {"campaign": {"status": "needs_review"}})
            except Exception as exc:  # Corrupt journal is never repaired by overwriting evidence.
                LOGGER.warning(
                    "benchmark: a worker fault could not be journaled (%s)", type(exc).__name__
                )
        finally:
            try:
                state, _ = self.store.read(identifier)
                status = (
                    state["status"]
                    if state["status"] not in {"running", "queued", "stopping", "pausing"}
                    else "needs_review"
                )
                self._action(identifier, status)
            except Exception:
                self._action(identifier, "needs_review")
            finally:
                lease.close()
