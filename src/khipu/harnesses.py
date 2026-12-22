"""Khipu's harness boundary. Only owner observations enter resolution.

The directory is process-local and contains no discovery hooks. A saved selection
cannot enable an adapter. Neither inspection nor resolution performs I/O.
"""

from typing import TYPE_CHECKING, Protocol

from fastapi import HTTPException

from .model_contracts import (
    HARNESS_TRANSPORTS,
    AudioModel,
    HarnessCapability,
    HarnessId,
    HarnessRole,
    HarnessStatus,
    HarnessTarget,
)

if TYPE_CHECKING:
    from .listening import Selection


class Listener(Protocol):
    """Bound to one workspace. Only the selected handler receives the source."""

    def __call__(self, req: "Selection", *, operation_id: str | None = None) -> dict: ...


class Harness(Protocol):
    """An adapter describes one offer and resolves a pin against a fresh catalog."""

    def describe(
        self, role: HarnessRole, row: dict, *, provider: dict | None = None
    ) -> HarnessCapability: ...

    def resolve(
        self, target: HarnessTarget, catalog: dict, *, operations: set[str]
    ) -> HarnessCapability: ...


def _fact(value):
    return value if type(value) is bool else None


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _operations(capability):
    operations = _mapping(capability.get("controls")).get("operations")
    if isinstance(operations, list) and all(isinstance(op, str) for op in operations):
        return operations
    return None


def _audio_target(row, capability):
    selector = row.get("audio_model")
    if not selector:
        return None
    selected = AudioModel.model_validate(selector)
    identity = _mapping(capability.get("identity"))
    for key, wanted in (
        ("task", "listen"),
        ("provider", selected.provider_id),
        ("model", selected.model_id),
        ("deployment", selected.deployment_id),
    ):
        if identity.get(key, wanted) != wanted:
            raise ValueError("Audio capability and deployment identity disagree")
    # Oída resolves its configured profiles to a different registry selector
    # at inference. Preserve the legacy selector, but never publish it as a pin.
    if selected.provider_id == "oida_moss" and selected.model_id in {"instruct", "thinking"}:
        return None
    return HarnessTarget(
        harness_id="oida", transport="oida_http", role="listening", **selected.model_dump()
    )


class OidaHarness:
    def describe(self, role, row, *, provider=None):
        capability = _mapping(row.get("capability"))
        evidence = _mapping(capability.get("evidence"))
        metadata = _mapping(row.get("metadata"))
        provider = provider or {}
        inputs = row.get("capabilities")
        locality = _mapping(capability.get("usage")).get("execution") or row.get("locality")
        if provider.get("locality") == "external" or not locality:
            locality = provider.get("locality")
        # Oída exposes only provider/model selectors for text. Do not invent
        # a deployment from a provider name, a revision or an alias.
        return HarnessCapability(
            harness_id="oida",
            transport="oida_http",
            role=role,
            target=_audio_target(row, capability) if role == "listening" else None,
            provider_available=_fact(provider.get("available", row.get("provider_available"))),
            authenticated=_fact(provider.get("authenticated", row.get("authenticated"))),
            audio_input="audio" in inputs if isinstance(inputs, list) else None,
            text_input="text" in inputs if isinstance(inputs, list) else None,
            locality=locality if locality in ("local", "external") else "unknown",
            operations=_operations(capability),
            qualification=evidence.get("qualification")
            or row.get("qualification_level")
            or metadata.get("qualification_level")
            or row.get("qualification"),
            verified=_fact(evidence.get("verified")),
        )

    @staticmethod
    def unavailable(row, offer):
        if row.get("available") is not True:
            return row.get("unavailable_reason") or "Deployment unavailable"
        if (
            _mapping(_mapping(row.get("capability")).get("state")).get("available") is False
            or offer.audio_input is False
            or offer.authenticated is False
            or offer.provider_available is False
        ):
            return "Owner capability does not admit audio input"
        return None

    def resolve(self, target, catalog, *, operations):
        if target.role != "listening":
            raise HTTPException(409, "Oída cannot pin a text deployment for this role")
        offer = self.check_audio(target.audio_selector(), catalog, operations=operations)
        if offer.target != target:
            raise HTTPException(409, "Pin a registered deployment instead of a configured profile")
        if offer.audio_input is not True or offer.operations is None:
            raise HTTPException(409, "The owner did not confirm audio input and route roles")
        if offer.locality != "local":
            raise HTTPException(409, "Exact listening pins currently require a local deployment")
        return offer

    def check_audio(self, selector: AudioModel, catalog, *, operations):
        """The owner also accepts legacy selectors for configured local profiles."""
        matches = [
            row
            for row in catalog.get("models", [])
            if isinstance(row, dict)
            and _mapping(row.get("audio_model")).get("deployment_id") == selector.deployment_id
        ]
        if len(matches) != 1:
            raise HTTPException(400, "Selected audio deployment is unavailable or ambiguous")
        row = matches[0]
        try:
            offer = self.describe("listening", row)
        except ValueError as exc:
            raise HTTPException(409, "Audio deployment identity is unverified") from exc
        if row["audio_model"] != selector.model_dump():
            raise HTTPException(400, "Selected audio deployment is unavailable or changed")
        if self.unavailable(row, offer):
            raise HTTPException(400, "Selected audio deployment is unavailable")
        if offer.operations is not None and (missing := operations.difference(offer.operations)):
            raise HTTPException(
                400,
                f"{selector.model_id} does not support required roles: {', '.join(sorted(missing))}",
            )
        return offer


OIDA = OidaHarness()
_ADAPTERS: dict[HarnessId, Harness] = {"oida": OIDA}


def harness_statuses(*, oida_configured: bool, oida_answered: bool) -> list[dict]:
    """Disabled transports are never probed, even if a CLI happens to be installed."""
    return [
        HarnessStatus(
            harness_id=name,
            transport=transport,
            enabled=name in _ADAPTERS and (name != "oida" or oida_configured),
            available=oida_answered if name == "oida" and oida_configured else None,
        ).model_dump()
        for name, transport in HARNESS_TRANSPORTS.items()
    ]


def adapter_for(target: HarnessTarget | None) -> Harness:
    name = target.harness_id if target else "oida"
    if name not in _ADAPTERS:
        raise HTTPException(409, f"The {name} harness is disabled")
    return _ADAPTERS[name]


def bind_listeners(handlers: dict[HarnessId, Listener]) -> Listener:
    """Keep the owner clients bound to their router. Never fall back across transports."""
    bound = dict(handlers)

    def listen(req, *, operation_id=None):
        adapter_for(req.harness)
        name = req.harness.harness_id if req.harness else "oida"
        if name not in bound:
            raise HTTPException(409, f"The {name} listener is not connected")
        return bound[name](req, operation_id=operation_id)

    return listen


def require_run_harnesses(options, direct=None):
    """Check pinned transports before any capture, including a disabled later stage."""
    adapter_for(options.source.harness)
    for target in (options.reasoning_harness, options.decision_harness):
        if not target:
            continue
        if target.harness_id == "oida" or not direct:
            adapter_for(target).resolve(target, {}, operations=set())
            continue
        from .external_access import require_access

        direct.worker(target, getattr(options, target.role + "_effort"), before_capture=True)
        require_access(options.source, "text", "speech", "memory")
        if target.role == "decision":
            if not options.decision.allow_external_text:
                raise HTTPException(403, "Enable external text for this decision provider")
            if options.decision.limits.max_cost_usd is not None:
                raise HTTPException(409, "Use subscription limits for direct decisions")
        elif "web" in options.reasoning_context:
            raise HTTPException(409, "Direct inquiry accepts record or memory context only")
        else:
            from .direct_text import safe_question
            from .harness_runtime import Refused

            try:
                safe_question(options.question)
            except Refused as exc:
                raise HTTPException(409, str(exc)) from None


def check_listener(source, preset, controls):
    """Match Oída's exact-selector rules. A legacy named profile owns its route mapping."""
    adapter = adapter_for(source.harness)
    passes = source.explicit_passes if source.explicit_passes is not None else preset["moss_passes"]
    if not passes:
        if source.harness:
            raise HTTPException(400, "A pinned listener requires a model pass")
        return
    if source.audio_model is None:
        if source.harness or not any(
            m.get("id") == source.model_id and m.get("available") for m in controls["models"]
        ):
            raise HTTPException(400, "Choose an available audio model")
        return
    roles = {"transcribe": "transcription", "music": "music_analysis"}
    operations = {roles.get(name, "fast_perception") for name in passes}
    if source.explicit_passes is None and preset.get("direct_moss_modes"):
        operations.add("deep_perception")
    if source.harness:
        if source.harness.audio_selector() != source.audio_model:
            raise HTTPException(409, "Listening deployment changed after selection")
        adapter.resolve(source.harness, controls, operations=operations)
    else:
        OIDA.check_audio(source.audio_model, controls, operations=operations)
