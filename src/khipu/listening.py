"""Explicit listening actions using the configured owners' existing pipelines."""

import asyncio
import json
import re
import sqlite3
from contextvars import ContextVar
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from .acoustics import Aperture, require_owner
from .external_access import ExternalAccess, check_audio, check_budget, check_policy, same_source
from .folders import FolderSweep
from .harnesses import adapter_for, bind_listeners, check_listener
from .model_contracts import AudioModel, HarnessTarget
from .operations import owner_deadline
from .owners import checked_origin
from .source_inputs import (
    COSMO_SOURCES,
    RADIOS,
    lease_refusal,
    normalized_public_url,
    owner_request,
    refusal,
)
from .specialists import MAX_SPECIALISTS, ListeningTask, check_specialists, listening_options

#: The listening loop's moves that produced the next listening (earworm/listening-circuit/v1),
#: set by Khipu's circuit around one owned listening. Oída checks them and writes them on the
#: record. Carried beside the selection so the frozen Selection contract is unchanged.
DECLARED_CIRCUIT: ContextVar[dict | None] = ContextVar("declared_circuit", default=None)
# What a circuit asks of a live window: {"seconds": n} to have Oída hold the window after the
# listening (a window lease), or {"id": ..., "sha256": ...} to listen to the window it already
# holds, with nothing captured.
WINDOW_LEASE: ContextVar[dict | None] = ContextVar("window_lease", default=None)
# What Khipu states of a delivered sound beside its selection: the fields of Oída's listen
# request that carry the device its sender declared and the tag that marks it as an arrival.
# Set around one owned listening of an arrival, so the Selection contract is unchanged.
DECLARED_SOURCE: ContextVar[dict | None] = ContextVar("declared_source", default=None)
# The fields of a listening that a leased window's listening takes (Oída's LeaseListenRequest).
LEASE_LISTEN_FIELDS = frozenset(
    {
        "audio_model",
        "allow_external_audio",
        "allow_external_speech",
        "allow_external_text",
        "allow_external_memory",
        "passes",
        "context_refs",
        "focus_question",
        "max_new_tokens",
        "thinking_budget",
        "specialist_tasks",
        "specialist_deployments",
        "speech_vad",
        "speech_alignment",
        "speech_task",
        "speech_language",
        "remember",
        "route_preset",
        "response_mode",
        "model_id",
        "listening_mode",
        "declared_circuit",
    }
)


class OwnerFailed(HTTPException):
    """The owner answered that a listening failed, and its receipt names nothing it published.

    That outcome is known: the run that asked for it has failed, it is not left for review."""

    def __init__(self, receipt):
        super().__init__(503, receipt.get("reason") or "Radio capture or listening failed")
        self.receipt = receipt


def owner_failed(receipt) -> bool:
    """A finished receipt of a failed or refused listening that published no record or event."""
    return (
        isinstance(receipt, dict)
        and receipt.get("status") in {"failed", "refused"}
        and isinstance(receipt.get("finished_at"), str)
        and not receipt.get("akousma_id")
        and not receipt.get("event_id")
        and not receipt.get("record_id")
    )


class DeclaredRelation(BaseModel):
    """One typed kinship, in the akousma schema's own vocabulary."""

    model_config = ConfigDict(extra="forbid")

    type: Literal[
        "variant_of",
        "response_to",
        "same_source_as",
        "recurrence_of",
        "series_with",
        "compares_with",
        "replaces",
        "other",
    ]
    target_akousma_id: str = Field(min_length=1, max_length=256)
    note: str | None = Field(default=None, max_length=1024)


class DeclaredLineage(BaseModel):
    """What the caller states this listening descends from (finding P1-02).

    Bounded deliberately: a lineage claim is evidential, and an unbounded list of
    parents asserted by a caller is not better evidence than none.
    """

    model_config = ConfigDict(extra="forbid")

    parent_akousma_ids: list[str] = Field(default_factory=list, max_length=16)
    relations: list[DeclaredRelation] = Field(default_factory=list, max_length=16)
    operation: str | None = Field(default=None, min_length=1, max_length=64)


def resolved_digest(location, expected):
    digest = location.get("sha256")
    if not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest):
        raise HTTPException(409, "The library owner could not verify this sound")
    if expected and digest != expected:
        raise HTTPException(409, "The library sound changed after selection")
    return digest


class Selection(BaseModel):
    folder_sweep: FolderSweep | None = None
    aperture: Aperture | None = None
    window_bounds: list[float] | None = Field(default=None, min_length=2, max_length=2)
    specialist_tasks: list[ListeningTask] = Field(default_factory=list, max_length=MAX_SPECIALISTS)
    # T5: explicit specialist deployment per task — the owner's deployment
    # identity (manifest id). The T1 SpecialistSelection AudioModel envelope
    # stays the parity contract for run snapshots; this surface binds the
    # identity the owner admitted. An unknown deployment is reported
    # unavailable in its lane — never substituted, never a positive finding.
    specialist_deployments: dict[str, str | None] = Field(
        default_factory=dict, max_length=MAX_SPECIALISTS
    )
    speech_task: Literal["transcribe", "translate"] = "transcribe"
    speech_vad: bool = True
    speech_alignment: bool = False
    speech_language: Literal["English", "Spanish", "Portuguese"] | None = None
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    kind: Literal["file", "radio", "microphone", "cosmic", "library", "simulated"]
    label: str = Field(min_length=1, max_length=256)
    ref: str = Field(min_length=1, max_length=4096)
    mode: Literal["live", "fixture"] = "live"
    seconds: float = Field(default=10.0, gt=0, le=60)
    live_end_seconds: float | None = Field(default=None, gt=0, le=86400000)
    start_seconds: float = Field(default=0.0, ge=0, le=86400)
    audio_model: AudioModel | None = None
    harness: HarnessTarget | None = Field(default=None, exclude_if=lambda value: value is None)
    model_id: str | None = Field(default=None, min_length=1, max_length=256)
    route_preset: str = Field(default="basic", min_length=1, max_length=80)
    listening_mode: str | None = Field(default=None, min_length=1, max_length=100)
    retain_library_audio: bool = True
    retention_mode: Literal["preserve", "temp_buffer", "do_not_preserve"] | None = None
    buffer_ttl_seconds: float | None = Field(default=None, ge=1.0, le=86400.0)
    allow_external_audio: bool = False
    external: ExternalAccess | None = Field(default=None, exclude_if=lambda value: value is None)
    explicit_passes: list[Literal["transcribe", "events", "caption", "speech", "music"]] | None = (
        Field(default=None, max_length=5)
    )
    context_refs: list[str] | None = Field(default=None, max_length=7)
    focus_question: str | None = Field(default=None, max_length=4096)
    # Bounds on this listening's model passes, sent to Oída as they are. `max_new_tokens` is a
    # ceiling under each of Oída's recipes; `thinking_budget` is the reasoning a Thinking model
    # gets before it must answer. Absent, Oída's recipes decide.
    max_new_tokens: int | None = Field(default=None, ge=16, le=4096)
    thinking_budget: int | None = Field(default=None, ge=0, le=4096)
    expected_source_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    # Finding P1-02. What this listening descends from, when the caller knows and
    # the owner cannot observe it. A review of a generated sound is the case that
    # matters: Oída sees an ordinary capture, and only Khipu knows the sound
    # was made from an earlier account. Oída validates and records it
    # (`apply_declared_lineage`); nothing is inferred from proximity at either end.
    declared_lineage: DeclaredLineage | None = None

    @field_validator("specialist_deployments", mode="before")
    @classmethod
    def deployment_envelopes(cls, value):
        if not isinstance(value, dict):
            return value
        resolved = {}
        for task, deployment in value.items():
            if isinstance(deployment, dict):
                parsed = AudioModel.model_validate(deployment)
                if parsed.provider_id != "oida_specialists" or parsed.model_id != task:
                    raise ValueError("Specialist deployment envelope does not match its task")
                deployment = parsed.deployment_id
            resolved[task] = deployment
        return resolved

    @model_validator(mode="after")
    def bounds(self):
        if pin := self.harness:
            if pin.role != "listening" or self.kind == "cosmic":
                raise ValueError("An audio source requires a listening harness")
            if self.model_id is not None:
                raise ValueError("A listening pin cannot select a legacy profile")
            if pin.harness_id == "oida":
                selector = pin.audio_selector()
                if self.audio_model is not None and self.audio_model != selector:
                    raise ValueError("Listening pin and audio deployment disagree")
                self.audio_model = selector
            elif self.audio_model is not None:
                raise ValueError("A direct harness cannot also select an Oída deployment")
        if self.explicit_passes is not None and len(set(self.explicit_passes)) != len(
            self.explicit_passes
        ):
            raise ValueError("Duplicate explicit pass")
        if self.model_id is not None and self.audio_model is not None:
            raise ValueError("Choose model_id or audio_model, not both")
        if (
            self.max_new_tokens is not None
            and self.thinking_budget is not None
            and self.thinking_budget >= self.max_new_tokens
        ):
            raise ValueError("The thinking budget must leave room for an answer")
        if len(set(self.specialist_tasks)) != len(self.specialist_tasks):
            raise ValueError("Duplicate specialist task")
        if self.kind == "cosmic" and self.specialist_tasks:
            raise ValueError("Specialists require an audio source")
        if self.speech_task == "translate" and "transcribe" not in self.specialist_tasks:
            raise ValueError("Translation requires the transcribe specialist")
        if set(self.specialist_deployments) - set(self.specialist_tasks):
            raise ValueError("A specialist deployment names a task that was not selected")
        pattern = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
        for task, deployment in self.specialist_deployments.items():
            if deployment is not None and not pattern.fullmatch(deployment):
                raise ValueError(f"Invalid specialist deployment identity for {task}")
        if (
            self.window_bounds is not None
            and not 1 <= self.window_bounds[0] <= self.window_bounds[1] <= 60
        ):
            raise ValueError("Adaptive window bounds must be ordered within 1..60 seconds")
        if self.retention_mode is not None:
            self.retain_library_audio = self.retention_mode == "preserve"
        else:
            self.retention_mode = "preserve" if self.retain_library_audio else "do_not_preserve"
        return self


#: Ceilings on new tokens a model pass may write when a listening sets none, measured on 873
#: retained MOSS-Audio-4B passes (28 October 2026 and its rehearsals): of the 700 that ended by
#: themselves, 99.6 % wrote fewer than 640 tokens, and every informed return fewer than 512; the
#: 173 that ran to the recipes' 1,024 tokens took 9.1 hours. Speech is left to the recipes, since a
#: transcript grows with the window. `KHIPU_CALIBRATED_PASS_LIMITS=0` turns them off.
CALIBRATED_PASS_LIMITS = {
    "first": {"max_new_tokens": 640},
    "informed": {"max_new_tokens": 512},
    "thinking": {"max_new_tokens": 768, "thinking_budget": 512},
}
_SPEECH_ROUTES = {"voice", "deep"}
_SPEECH_MODES = {"transcribe", "speech", "voice-speech-listening"}


def calibrated_pass_limits(req) -> dict | None:
    """The calibrated ceilings for a listening that sets none, or None where they do not apply."""
    import os

    if os.environ.get("KHIPU_CALIBRATED_PASS_LIMITS", "1") == "0":
        return None
    if req.route_preset in _SPEECH_ROUTES or (req.listening_mode or "") in _SPEECH_MODES:
        return None
    if req.route_preset == "auto-speech":
        return None  # Oída's audio decision may choose the speech route
    model = str(
        req.model_id or (req.audio_model.model_dump() if req.audio_model is not None else "")
    ).lower()
    if "thinking" in model:
        return dict(CALIBRATED_PASS_LIMITS["thinking"])
    return dict(CALIBRATED_PASS_LIMITS["informed" if req.context_refs else "first"])


def prepare_relistening(source, policy, controls, *, budget=None, call=None):
    """Resolve the model for the whole initial/comparative sequence before capture."""
    adapter_for(source.harness)
    check_policy(source, policy, call=call)
    if check_audio(source, controls) and budget:
        check_budget(budget())
    if source.kind == "cosmic":
        return source
    modes = [source.route_preset]
    comparative = policy.get("relistening") or {}
    from .situated import compile_relistening_sequence

    try:
        steps = compile_relistening_sequence(comparative, source)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if comparative.get("enabled"):
        if steps:
            if len(steps) > 8:
                raise HTTPException(400, "Re-listening sequence supports at most 8 steps")
            modes += [s.get("route_preset", "basic") for s in steps]
        else:
            modes += comparative.get("modalities", [])
    rules = policy.get("rules") or {}
    if policy.get("enabled") and rules.get("relisten") not in {None, "never"}:
        modes.append(rules.get("relisten_route", "deep"))
    routes = {r["id"]: r for r in controls["route_presets"] if r["enabled_by_default"]}
    if any(mode not in routes for mode in modes):
        raise HTTPException(400, "Choose available initial and re-listening modalities")

    needing_model = [
        mode
        for mode in modes
        if (
            source.explicit_passes
            if source.explicit_passes is not None
            else routes[mode]["moss_passes"]
        )
    ]
    added = [mode for mode in needing_model if mode != source.route_preset]
    if needing_model:
        # A refusal that says "choose a model" when the requested route needs
        # none sends the operator to the wrong place. Name the route the
        # policy added, so the message points at the policy.
        why = (
            f"the re-listening policy adds the {', '.join(added)} route, which uses a model"
            if added
            else f"the {source.route_preset} route uses a model"
        )
        if source.audio_model is None and source.harness is None:
            from .external_access import remote_audio_row

            available = [
                m["id"] for m in controls["models"] if m["available"] and not remote_audio_row(m)
            ]
            model = source.model_id or (available[0] if available else None)
            if model not in available:
                raise HTTPException(
                    400, f"Choose an available audio model for the listening sequence: {why}"
                )
            source = source.model_copy(update={"model_id": model})

    check_listener(source, routes[source.route_preset], controls)
    for step in steps:
        try:
            selected = comparative_selection(source, step)
            if (
                check_audio(selected, controls, informed=step.get("context_policy") == "informed")
                and budget
            ):
                check_budget(budget())
            route = routes[selected.route_preset]
            if (
                selected.listening_mode
                and selected.listening_mode not in controls["controls"]["modes"]
            ):
                raise HTTPException(400, "Choose an available listening modality")
            check_listener(selected, route, controls)
        except HTTPException as exc:
            raise HTTPException(
                exc.status_code, f"Re-listening {step['id']}: {exc.detail}"
            ) from exc
        except ValueError as exc:
            raise HTTPException(400, f"Invalid re-listening selection for {step['id']}") from exc
    return source


def comparative_selection(source, step):
    """Build the same selection for preflight and execution, including inherited passes."""
    update = dict(
        route_preset=step.get("route_preset") or "basic",
        listening_mode=step.get("listening_mode"),
        focus_question=step.get("focus"),
    )
    if step.get("audio_model") is not None or step.get("model_id") is not None:
        # An explicitly selected comparative model is a separate Oída request.
        update.update(model_id=step.get("model_id"), audio_model=step.get("audio_model"))
        if source.harness and step.get("audio_model") != source.audio_model.model_dump():
            update["harness"] = None
    return Selection.model_validate({**source.model_dump(), **update})


def build_router(origins):
    origins = {k: checked_origin(v) for k, v in origins.items()}
    router = APIRouter(prefix="/api/owner/listening")

    def call(path, payload=None, *, owner="oida", timeout=60, response_limit=None, method=None):
        """One owner call. ``response_limit`` is forwarded, not dropped.

        The situated runner reaches its owners through this function and asks
        for a larger ceiling on the routes whose answers are large: a decision,
        a library listing. A signature that did not accept it turned every
        reasoning decision in a run into a TypeError, which is how it was found
        on 15 September: the listening completed, the run failed at reasoning,
        and nothing said why until the traceback was read. ``method`` is forwarded
        too: the circuit keeps its run memory with a PUT (30 October).
        """
        if owner not in origins:
            raise HTTPException(503, f"{owner} is not connected")
        return owner_request(
            origins[owner],
            path,
            data=json.dumps(payload).encode() if payload is not None else None,
            timeout=timeout,
            response_limit=response_limit,
            method=method,
        )

    @router.get("/options")
    def options():
        value = listening_options(call("/listening/options"))
        # Capture sources are optional; their absence must not disable Listening.
        try:
            capture = call("/sources/capture")
            value["radio_sources"] = capture["sources"]
            if capture.get("contract") == "oida/capture-sources/v1":
                try:
                    value["radio_sources"] += call("/sources/capture/registered").get("sources", [])
                except HTTPException:
                    pass  # Older capture owners may have no registration endpoint.
            value["capture_error"] = None
        except HTTPException as exc:
            value["radio_sources"] = []
            value["capture_error"] = str(exc.detail)
        return value

    def execute(req, *, operation_id=None):
        identifier = operation_id or "dashboard-" + uuid4().hex
        requested_seconds = req.seconds
        check_audio(req)
        if req.aperture is not None:
            require_owner(call("/sources/agent-native/capabilities"), req.aperture)
            if req.kind == "cosmic":
                raise HTTPException(
                    409, "This owner has no acoustic aperture adapter for non-audio observations"
                )
        if req.kind == "cosmic":
            signals = call("/api/signals", owner="cosmoaudition")["signals"]
            if not any(s["id"] == req.ref and s.get("sourceId") in COSMO_SOURCES for s in signals):
                raise HTTPException(400, "Choose a cosmic signal from Signals")
            result = call(
                "/sources/cosmoaudition/poll",
                dict(
                    mode=req.mode,
                    signal_id=req.ref,
                    consent_ref="dashboard-explicit-listen:" + identifier,
                    remember=True,
                    operation_id=identifier,
                ),
                timeout=900,
            )
            return dict(kind="observation", source=req.label, result=result)
        designed_receipt = None
        library_parent = None
        if req.kind in {"library", "simulated"}:
            if not re.fullmatch(r"[a-f0-9]{64}", req.ref):
                raise HTTPException(400, "Choose a sound from Library")
            location = call(
                f"/workspace/simulated/sources/{req.ref}/resolve"
                if req.kind == "simulated"
                else f"/library/audio/{req.ref}/resolve",
                owner="germ",
            )
            if req.kind == "simulated":
                designed_receipt = location["receipt"]
            library_parent = location["sound_id"]
            req = same_source(
                req,
                kind="file",
                ref=location["path"],
                expected_source_sha256=resolved_digest(location, req.expected_source_sha256),
            )
        controls = call("/listening/options")
        check_specialists(req, controls)
        preset = next(
            (
                p
                for p in controls["route_presets"]
                if p["id"] == req.route_preset and p["enabled_by_default"]
            ),
            None,
        )
        if preset is None:
            raise HTTPException(400, "Choose an available listening route")
        if (
            req.listening_mode is not None
            and req.listening_mode not in controls["controls"]["modes"]
        ):
            raise HTTPException(400, "Choose an available AKOÚŌ modality")
        check_listener(req, preset, controls)
        settings = dict(
            specialist_tasks=req.specialist_tasks,
            speech_vad=req.speech_vad,
            speech_alignment=req.speech_alignment,
            speech_language=req.speech_language,
            speech_task=req.speech_task,
            model_id=req.model_id
            if (req.explicit_passes if req.explicit_passes is not None else preset["moss_passes"])
            else None,
            route_preset=req.route_preset,
            listening_mode=req.listening_mode,
            remember=True,
            retain_library_audio=req.retain_library_audio,
            response_mode="summary",
        )
        if req.specialist_deployments:
            settings["specialist_deployments"] = {
                task: deployment
                for task, deployment in req.specialist_deployments.items()
                if deployment
            }
        if req.expected_source_sha256:
            settings["expected_source_sha256"] = req.expected_source_sha256
        # A local profile may have a cloud role in the owner settings. Never
        # pass blanket consent through a legacy or DSP-only selection.
        settings["allow_external_audio"] = False
        if check_audio(req, controls):
            check_budget(call("/reasoning/budget"))
            settings.update(
                allow_external_audio=True,
                allow_external_speech=req.external.speech,
                allow_external_text=req.external.text,
                allow_external_memory=req.external.memory,
            )
        if req.audio_model is not None and (
            req.explicit_passes if req.explicit_passes is not None else preset["moss_passes"]
        ):
            settings["audio_model"] = req.audio_model.model_dump()
        if req.explicit_passes is not None:
            settings["passes"] = req.explicit_passes
        if req.aperture is not None:
            settings["aperture"] = req.aperture.model_dump(exclude_none=True)
        if req.context_refs is not None:
            settings["context_refs"] = req.context_refs
        if req.focus_question is not None:
            settings["focus_question"] = req.focus_question
        limits = {
            name: value
            for name in ("max_new_tokens", "thinking_budget")
            if (value := getattr(req, name)) is not None
        }
        if limits:
            # An Oída that does not bound passes would ignore the fields and run its recipes'
            # own limits; refuse instead, so a record never implies a bound that was not applied.
            if not isinstance(controls.get("pass_limits"), dict):
                raise HTTPException(
                    409,
                    "This Oída does not bound a listening's passes; update it or send no limits",
                )
            settings.update(limits)
        calibrated = None
        if not limits and isinstance(controls.get("pass_limits"), dict):
            # No bound was asked for: the measured ceilings apply, and the result says so.
            calibrated = calibrated_pass_limits(req)
            if calibrated:
                settings.update(calibrated)
        circuit = DECLARED_CIRCUIT.get()
        if circuit is not None:
            settings["declared_circuit"] = circuit
        source_constraint = None
        window_lease = None
        if req.kind == "radio":
            sources = call("/sources/capture").get("sources", [])
            registered = []
            found = next((s for s in sources if s["id"] == req.ref), None)
            if found is None:
                registered = call("/sources/capture/registered").get("sources", [])
                found = next((s for s in registered if s["id"] == req.ref), None)
            if found is None:
                # A station in the packaged catalogue is a candidate, not a source.
                # Only Oída's registered capture sources carry consent and bounds,
                # so match by URL and otherwise refuse with the reason.
                station = next((s for s in RADIOS if s["id"] == req.ref), None)
                wanted = normalized_public_url(station["url"]) if station else None
                found = next(
                    (
                        source
                        for source in registered
                        if wanted
                        and normalized_public_url(source.get("url") or source.get("input"))
                        == wanted
                    ),
                    None,
                )
            if found is None:
                raise HTTPException(
                    400,
                    "This station is not a registered capture source in Oída. "
                    "Generate the workspace capture manifest to admit it.",
                )
            # The registry's reading of the station's terms decides, whatever the workspace admits.
            if reason := refusal(req.ref, found.get("url") or found.get("input")):
                raise HTTPException(403, reason)
            source_constraint = found.get("retention")
            if source_constraint == "temp_only":
                if req.aperture and req.aperture.views:
                    raise HTTPException(
                        409,
                        "This registered signal permits temporary audio only; clear retained views",
                    )
                if req.retention_mode == "preserve" or (
                    req.retention_mode is None and req.retain_library_audio
                ):
                    raise HTTPException(
                        409,
                        "This radio permits temporary capture only; choose record without audio or temporary buffer",
                    )
            elif source_constraint == "research_sample":
                if req.aperture and req.aperture.views:
                    raise HTTPException(
                        409,
                        "Research samples keep only the listened input; clear retained views",
                    )
                # Preserving a research station keeps the exact input as Oída's local
                # research sample, never as a library copy.
                settings["retain_library_audio"] = False
                if req.retention_mode == "preserve" or (
                    req.retention_mode is None and req.retain_library_audio
                ):
                    settings["retain_research_sample"] = True
            from .windows import effective_seconds

            req = req.model_copy(
                update={"seconds": effective_seconds(req.seconds, found.get("max_seconds"))}
            )
            deadline = owner_deadline.get()
            intent = WINDOW_LEASE.get() or {}
            if intent.get("id"):
                # The window Oída holds, named by its digest: nothing is captured.
                result = call(
                    f"/sources/window-leases/{intent['id']}/listen",
                    dict(
                        acquisition_id=identifier,
                        sha256=intent["sha256"],
                        **{k: v for k, v in settings.items() if k in LEASE_LISTEN_FIELDS},
                        **({"deadline_at": deadline} if deadline else {}),
                    ),
                    timeout=900,
                )
            else:
                asked = {}
                if intent.get("seconds"):
                    # Both must allow it: the registry's reading of the terms, and Oída's source.
                    why_not = lease_refusal(req.ref, found)
                    if why_not:
                        window_lease = {"status": "not_requested", "reason": why_not}
                    else:
                        asked["lease_seconds"] = min(
                            float(intent["seconds"]), float(found["lease"]["max_seconds"])
                        )
                result = call(
                    f"/sources/capture/{found['id']}/listen",
                    dict(
                        acquisition_id=identifier,
                        seconds=req.seconds,
                        **settings,
                        **asked,
                        **({"deadline_at": deadline} if deadline else {}),
                    ),
                    timeout=900,
                )
            receipt = result.get("receipt", {})
            window_lease = receipt.get("window_lease") or window_lease
            if (
                deadline
                and receipt.get("status") == "expired"
                and receipt.get("reason_code") == "deadline"
            ):
                # The owner stopped at the deadline Khipu sent and published nothing.
                raise HTTPException(
                    409, "operation deadline reached during the radio capture or its listening"
                )
            if receipt.get("status") != "complete":
                if owner_failed(receipt):
                    raise OwnerFailed(receipt)
                raise HTTPException(
                    503,
                    result.get("receipt", {}).get("reason") or "Radio capture or listening failed",
                )
            if req.mode == "live" and found.get("source_ref"):
                from .signal_directory import directory

                directory.played(found["source_ref"])
        else:
            source = dict(
                path=req.ref,
                source_type="file",
                source_label=req.label,
                raw_audio_policy="external_ref",
                **({"library_parent_sound_id": library_parent} if library_parent else {}),
                # P1-02: hand the owner the kinship it cannot observe. Oída
                # validates it against the akousma schema and refuses an
                # unrecognised relation type rather than coercing it.
                **(
                    {"declared_lineage": req.declared_lineage.model_dump(exclude_none=True)}
                    if req.declared_lineage
                    else {}
                ),
            )
            if req.kind == "file":
                source.update(DECLARED_SOURCE.get() or {})
            if req.kind == "microphone":
                if not re.fullmatch(r"[a-f0-9]{32}", req.ref):
                    raise HTTPException(400, "Invalid Mac input session")
                state = call(f"/inputs/{req.ref}/status", {})
                if not state.get("active") or state.get("state") != "receiving":
                    raise HTTPException(409, "Open the Mac input in Signals first")
                source_constraint = state.get("source_type")
                if source_constraint == "system_output":
                    if req.aperture and req.aperture.views:
                        raise HTTPException(
                            409, "System output permits temporary audio only; clear retained views"
                        )
                    if req.retention_mode == "preserve":
                        raise HTTPException(
                            409,
                            "System output permits temporary audio only; choose temporary buffer or do not preserve",
                        )
                    settings["retain_library_audio"] = False
                from .windows import effective_seconds

                buffered = sum(c.get("duration", 0) for c in state.get("chunks", []))
                if "cursor_seconds" in state and "available_start_seconds" in state:
                    end = (
                        req.live_end_seconds
                        if req.live_end_seconds is not None
                        else state["cursor_seconds"]
                    )
                    if end > state["cursor_seconds"] or end <= state["available_start_seconds"]:
                        raise HTTPException(
                            409, "Requested Mac input window is outside the retained ring"
                        )
                    buffered = end - state["available_start_seconds"]
                elif req.live_end_seconds is not None:
                    buffered = (
                        min(buffered, req.live_end_seconds) if buffered else req.live_end_seconds
                    )
                req = req.model_copy(
                    update={
                        "seconds": effective_seconds(
                            req.seconds, 20, buffered if buffered else None
                        )
                    }
                )
                capture = call(
                    "/live/capture",
                    dict(
                        session_id=state["session_id"],
                        seconds=req.seconds,
                        analyze=False,
                        **(
                            {"end_seconds": req.live_end_seconds}
                            if req.live_end_seconds is not None
                            else {}
                        ),
                    ),
                )
                source = dict(
                    path=capture["path"],
                    source_type=state.get("source_type", "live_input"),
                    source_label=state["device"]["label"],
                    device_id=state["device"]["id"],
                    raw_audio_policy="temp",
                    capture_direction="past",
                    capture_seconds=capture["segment"]["duration_ms"] / 1000,
                    capture_trigger="manual",
                    live_session_id=capture.get("session_id", state["session_id"]),
                    live_start_seconds=(capture.get("window") or {}).get("start_seconds"),
                )
            result = call(
                "/gateway/listen-window" if req.kind == "file" else "/gateway/listen",
                dict(
                    **source,
                    **settings,
                    **(
                        {"seconds": req.seconds, "start_seconds": req.start_seconds}
                        if req.kind == "file"
                        else {}
                    ),
                    privacy_mode="session",
                    operation_id=identifier,
                    **({"deadline_at": deadline} if (deadline := owner_deadline.get()) else {}),
                ),
                timeout=900,
            )
        from .retention import resolve_effective_retention

        effective_retention = resolve_effective_retention(
            req.retention_mode,
            req,
            source_constraint=source_constraint,
            buffer_ttl=req.buffer_ttl_seconds,
        )
        return dict(
            kind="audio",
            designed_source=designed_receipt,
            source=req.label,
            selection=settings,
            result=result,
            effective_retention=effective_retention,
            **({"pass_limits": dict(calibrated, source="khipu-calibrated")} if calibrated else {}),
            **({"window_lease": window_lease} if window_lease else {}),
            window=dict(
                requested_seconds=requested_seconds,
                admitted_seconds=req.seconds,
                status="admitted",
                reason="Owner receipt determines actual captured or decoded duration",
            ),
        )

    @router.post("/run")
    async def run(request: Request):
        origin = request.headers.get("origin")
        if origin and origin != str(request.base_url).rstrip("/"):
            raise HTTPException(403, "Listening requires the same origin")
        raw = bytearray()
        try:
            async with asyncio.timeout(15):
                async for chunk in request.stream():
                    raw.extend(chunk)
                    if len(raw) > 8192:
                        raise HTTPException(413, "Listening request is too large")
        except TimeoutError as exc:
            raise HTTPException(408, "Listening request timed out") from exc
        try:
            req = Selection.model_validate_json(raw)
        except ValidationError as exc:
            raise HTTPException(422, "Invalid listening selection") from exc
        adapter_for(req.harness)
        from .operation_policy import agent_of, require_local

        if req.external or req.allow_external_audio:
            require_local(request)
            if agent_of(request):
                raise HTTPException(403, "An agent cannot grant external access")
        check_audio(req)
        policy = None
        if getattr(router, "situated", None):
            policy = await asyncio.to_thread(router.situated.policy)
            req = await asyncio.to_thread(router.situated.prepare, req, policy)
        result = await asyncio.to_thread(
            router.execute_selection, req, operation_id="dashboard-" + uuid4().hex
        )
        if getattr(router, "after_listen", None):
            router.after_listen(req, result, policy)
        return result

    def link_note(arrivals, identifier, record_id):
        """The listener's note on an arrival becomes a human account linked to the first record
        a listening of it makes (Oída's `/memory/human-listening`). Only a person's note is
        linked: what an agent sent as one is never read as the listener's words
        (`arrivals.note_of`). It never becomes a heard claim, and the listening stands whatever
        happens here."""
        from .arrivals import ArrivalError

        try:
            note = arrivals.claim_note(identifier)
            if not note:
                return None
            try:
                answer = call(
                    "/memory/human-listening",
                    {"machine_akousma_id": record_id, "note": note},
                    timeout=30,
                )
                human = answer.get("human_akousma_id") if isinstance(answer, dict) else None
                if not isinstance(human, str) or not human:
                    raise ValueError("Oída answered without a human account")
                return arrivals.note_linked(identifier, record_id=record_id, human_akousma_id=human)
            except (HTTPException, OSError, ValueError) as exc:
                reason = exc.detail if isinstance(exc, HTTPException) else str(exc)
                return arrivals.note_linked(identifier, record_id=record_id, error=reason)
        except (ArrivalError, OSError, sqlite3.Error):
            return None

    def listen_arrival(req, operation_id):
        """One listening of a delivered sound: a frozen copy checked against the digest taken
        on arrival, with what its sender declared beside it. The arrival's receipt follows."""
        from .arrivals import ArrivalError, record_of, store
        from .compatibility import environment_value

        identifier = operation_id or "dashboard-" + uuid4().hex
        try:
            arrivals = store()
            row = arrivals.listenable(req.ref)
            remaining = row["measured"]["duration_seconds"] - req.start_seconds
            if remaining <= 0:
                raise ArrivalError(409, "Requested window starts beyond this sound")
            seconds = min(req.seconds, remaining)
            with arrivals.frozen(req.ref, start=req.start_seconds, seconds=seconds) as (
                path,
                row,
                excerpt,
            ):
                # A decoded window is its own file: it is heard from its start, and where it lies
                # in the arrival is kept by Khipu below.
                selected = same_source(
                    req,
                    ref=path,
                    seconds=excerpt["seconds"] if excerpt else seconds,
                    start_seconds=0.0 if excerpt else req.start_seconds,
                )
                arrivals.listening_begins(
                    row["id"],
                    identifier,
                    workspace_id=environment_value("KHIPU_WORKSPACE_ID"),
                    route_preset=req.route_preset,
                    window=dict(start_seconds=req.start_seconds, seconds=selected.seconds),
                )
                device = row["declared"].get("device_label")
                declared = DECLARED_SOURCE.set(
                    {"tags": ["arrival"], **({"device_id": device} if device else {})}
                )
                try:
                    result = execute(selected, operation_id=identifier)
                except BaseException as exc:
                    # A refusal or a failure the owner reported is known; anything else is not.
                    known = isinstance(exc, OwnerFailed) or (
                        isinstance(exc, HTTPException)
                        and exc.status_code in {400, 403, 404, 409, 413, 422, 423, 429}
                    )
                    reason = exc.detail if isinstance(exc, HTTPException) else type(exc).__name__
                    try:
                        arrivals.listening_ends(row["id"], identifier, error=reason, known=known)
                    except (ArrivalError, OSError, sqlite3.Error):
                        pass  # The run reports the owner's answer; a restart closes this entry.
                    raise
                finally:
                    DECLARED_SOURCE.reset(declared)
                record_id = record_of(result)
                arrivals.listening_ends(
                    row["id"],
                    identifier,
                    record_id=record_id,
                    error="The owner answered without a record",
                    known=False,
                )
                result["arrival_receipt"] = {
                    "id": row["id"],
                    "sha256": row["sha256"],
                    "operation_id": identifier,
                    "start_seconds": req.start_seconds,
                    "requested_seconds": req.seconds,
                    "effective_seconds": selected.seconds,
                    **({"decoded": excerpt} if excerpt else {}),
                }
                if record_id and (account := link_note(arrivals, row["id"], record_id)):
                    result["arrival_receipt"]["note_account"] = account
                return result
        except ArrivalError as exc:
            raise HTTPException(exc.status, exc.detail) from exc

    def execute_guarded(req, *, operation_id=None):
        from .operations import observe
        from .resources import listening_slot

        check_audio(req)
        with listening_slot():
            with observe(
                "listening", owner="oida", model=req.model_id, reference=operation_id
            ) as receipt:
                if req.kind == "file" and req.ref.startswith("folder:"):
                    from .folders import frozen

                    try:
                        with frozen(req.ref) as (path, indexed):
                            remaining = indexed["duration"] - req.start_seconds
                            if remaining <= 0:
                                raise ValueError("Requested window starts beyond this sound")
                            selected = same_source(
                                req, ref=path, seconds=min(req.seconds, remaining)
                            )
                            result = execute(selected, operation_id=operation_id)
                            result["folder_receipt"] = {
                                "id": indexed["id"],
                                "sha256": indexed["sha256"],
                                "requested_seconds": req.seconds,
                                "effective_seconds": selected.seconds,
                            }
                    except (ValueError, OSError) as exc:
                        raise HTTPException(409, str(exc)) from exc
                elif req.kind == "file" and req.ref.startswith("arrival:"):
                    result = listen_arrival(req, operation_id)
                else:
                    result = execute(req, operation_id=operation_id)
                if req.kind == "file" and req.ref.startswith(("folder:", "arrival:")):
                    # A file of a pool was heard in this workspace: count it for the pool's page.
                    from .arrivals import record_of
                    from .pools import note_heard

                    note_heard(req.ref, record_of(result))
                # Source label and window let the Listening Station say what was heard
                # for listens that are not runs; the label is shared only if the operator allows.
                receipt.update(
                    source_kind=req.kind,
                    modality=req.route_preset,
                    source_label=req.label[:200],
                    window_seconds=req.seconds,
                )
                return result

    # Discovery shares the exact validation, inference pipeline and concurrency gate.
    router.execute_selection = bind_listeners({"oida": execute_guarded})
    router.call = call
    router.link_note = link_note
    return router
