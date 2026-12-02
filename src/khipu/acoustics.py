"""Requested acoustic apertures and read-only owner capability previews."""

import asyncio
import json
from datetime import UTC, datetime
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .owners import checked_origin
from .source_inputs import owner_request

CONTRACT = "listeningstack/aperture-request/v1"


class Retention(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    derivatives_permitted: bool
    expires_at: float = Field(gt=0)
    permission_ref: str = Field(min_length=1, max_length=512)

    @model_validator(mode="after")
    def permitted(self):
        if self.derivatives_permitted is not True:
            raise ValueError("Explicit derivative permission required")
        return self


class Aperture(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    contract: Literal["listeningstack/aperture-request/v1"] = CONTRACT
    retention: Retention | None = None
    mode: Literal["centaur", "human_reference", "beyond"]
    bands_hz: list[list[float]] | None = Field(default=None, max_length=16)
    analysis_profile: Literal["pyramid-v1"] = "pyramid-v1"
    views: list[Literal["complex_stft", "nsgt", "scattering"]] = Field(
        default_factory=list, max_length=3
    )

    @model_validator(mode="after")
    def bounds(self):
        if self.bands_hz is not None:
            if not self.bands_hz or any(
                len(b) != 2 or not 0 <= b[0] < b[1] <= 96000 for b in self.bands_hz
            ):
                raise ValueError("Choose increasing frequency bands between 0 and 96000 Hz")
            if any(a[1] > b[0] for a, b in zip(self.bands_hz, self.bands_hz[1:], strict=False)):
                raise ValueError("Bands must be ordered and disjoint")
        if len(set(self.views)) != len(self.views):
            raise ValueError("Views must be unique")
        return self


def require_owner(snapshot, request):
    if not isinstance(snapshot, dict):
        raise HTTPException(409, "Owner capability response is unavailable or malformed")
    if CONTRACT not in snapshot.get("aperture_contracts", []):
        raise HTTPException(
            409,
            "Connected owner does not support Khipu aperture requests; clear the request or update the owner",
        )
    if request.analysis_profile not in snapshot.get("analysis_profiles", []):
        raise HTTPException(409, "Requested analysis profile is unavailable")
    for view in request.views:
        if snapshot.get("retained_views", {}).get(view, {}).get("status") != "available":
            raise HTTPException(409, f"Requested retained view is unavailable: {view}")


def _number(value):
    """A number the record actually carries, or None. Never a default."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return value


def resolve_four_limits(source_dict=None, recorded=None):
    """The four aperture limits, populated only from what a receipt records.

    Requested settings are not achieved evidence, and a default is not a
    measurement. Where a receipt carries no value, the register says so and
    carries no number: an absent physical calibration reads ``unknown`` even
    when a high-rate digital fixture exists, and a model input appears only
    when the owner recorded the array it received.

    ``recorded`` is read from owner receipts: ``pass_provenance`` entries,
    the decoded ``features`` block, and the admitted ``file_window``.
    """
    source_dict = source_dict or {}
    recorded = recorded or {}

    provenance = recorded.get("pass_provenance") or []
    first = provenance[0] if isinstance(provenance, list) and provenance else {}
    effective = first.get("effective_input") if isinstance(first, dict) else None
    effective = effective if isinstance(effective, dict) else {}
    features = recorded.get("features") if isinstance(recorded.get("features"), dict) else {}
    window = recorded.get("file_window") if isinstance(recorded.get("file_window"), dict) else {}

    # 1. Physical capture. Khipu records no transducer, coupling, gain or
    # calibration, so this register is unknown until an owner supplies one.
    capture = recorded.get("capture") if isinstance(recorded.get("capture"), dict) else {}
    physical = dict(
        kind="physical_capture",
        name="Physical capture",
        status="recorded" if capture else "unknown",
        reason=(
            "Recorded by the capture owner."
            if capture
            else "No transducer, coupling, filter or calibration is recorded for this operation. "
            "A sample rate is not a capture bandwidth."
        ),
    )
    for field in ("transducer", "sample_rate_hz", "channels", "filters", "calibration"):
        if capture.get(field) is not None:
            physical[field] = capture[field]

    # 2. Sampled representation, from the decoded features or the admitted window.
    rate = _number(features.get("sample_rate")) or _number(window.get("sample_rate_hz"))
    channels = _number(features.get("channels"))
    duration = _number(features.get("duration_s")) or _number(window.get("duration_seconds"))
    representation = dict(
        kind="representation",
        name="Sampled representation",
        status="recorded" if rate or duration else "unknown",
        reason=(
            "Read from the decoded representation the owner reported."
            if rate or duration
            else "No decoded representation is recorded for this operation."
        ),
    )
    if rate:
        representation["sample_rate_hz"] = rate
        representation["nyquist_hz"] = round(float(rate) / 2.0, 1)
    if channels:
        representation["channels"] = channels
    if duration is not None:
        representation["duration_s"] = round(float(duration), 3)

    # 3. The array the model actually received.
    model_rate = _number(effective.get("sample_rate_hz"))
    analysis = dict(
        kind="analysis_model",
        name="Analysis and model input",
        status="recorded" if effective else ("model_free" if provenance else "unknown"),
        reason=(
            effective.get("basis") or "Read from the pass provenance the owner recorded."
            if effective
            else (
                "This pass ran without a model; its evidence is the decoded representation above."
                if provenance
                else "No model input is recorded for this operation."
            )
        ),
    )
    if model_rate:
        analysis["sample_rate_hz"] = model_rate
        analysis["nyquist_hz"] = round(float(model_rate) / 2.0, 1)
    for source_field, target in (
        ("channels", "channels"),
        ("sample_count", "sample_count"),
        ("duration_s", "duration_s"),
        ("encoding", "encoding"),
        ("sha256", "input_sha256"),
    ):
        if effective.get(source_field) is not None:
            analysis[target] = effective[source_field]
    if isinstance(first, dict) and first.get("model"):
        analysis["model"] = first["model"]
        weights = first.get("weights") or {}
        if isinstance(weights, dict) and weights.get("sha256"):
            analysis["weights_sha256"] = weights["sha256"]
        revision = first.get("revision") or {}
        if isinstance(revision, dict):
            analysis["revision"] = revision.get("value")
            analysis["revision_basis"] = revision.get("basis")

    # 4. Human access. Never recorded here, so never asserted.
    perceptual = dict(
        kind="perceptual_access",
        name="Perceptual access",
        status="unaudited",
        reason=(
            "No human listening report is attached to this operation, and no playback chain "
            "is calibrated. Levels are relative to digital full scale."
        ),
    )

    return [physical, representation, analysis, perceptual]


def build_router(origins, control_getter=None):
    router = APIRouter(prefix="/api/owner/acoustics")

    def snapshot():
        stamp = datetime.now(UTC).isoformat()
        try:
            if "oida" not in origins:
                raise HTTPException(503, "Oída is not connected")
            owner = owner_request(
                checked_origin(origins["oida"]), "/sources/agent-native/capabilities"
            )
            if not isinstance(owner, dict):
                raise HTTPException(502, "Owner capability response is malformed")
            return dict(captured_at=stamp, owner="oida", capabilities=owner, status="available")
        except HTTPException as exc:
            return dict(
                captured_at=stamp,
                owner="oida",
                capabilities={},
                status="unavailable",
                reason=str(exc.detail),
            )

    def generation_snapshot():
        try:
            if "germ" not in origins:
                raise HTTPException(503, "GERM is not connected")
            value = owner_request(checked_origin(origins["germ"]), "/workspace/capabilities")
            capability = value.get("spectral_generation", {})
            if capability.get("contract") != "germ/spectral-generation/v1":
                raise HTTPException(503, "Connected GERM does not declare spectral generation")
            return dict(status="available", **capability)
        except HTTPException as exc:
            return dict(status="unavailable", reason=str(exc.detail))

    @router.get("/catalog")
    def catalog():
        return dict(
            contract=CONTRACT,
            snapshot=snapshot(),
            modes=["centaur", "human_reference", "beyond"],
            views=["complex_stft", "nsgt", "scattering"],
            generation=generation_snapshot(),
        )

    @router.post("/preview")
    async def preview(request: Request):
        origin = request.headers.get("origin")
        if origin and origin != str(request.base_url).rstrip("/"):
            raise HTTPException(403, "Preview requires the same origin")
        raw = bytearray()
        try:
            async with asyncio.timeout(15):
                async for part in request.stream():
                    raw.extend(part)
                    if len(raw) > 8192:
                        raise HTTPException(413, "Preview request exceeds 8 KiB")
        except TimeoutError as exc:
            raise HTTPException(408, "Preview request timed out") from exc
        try:
            body = json.loads(bytes(raw))
            source = None
            if isinstance(body, dict) and "aperture" in body:
                if set(body) - {"aperture", "source"}:
                    raise ValueError("Unknown preview fields")
                from .listening import Selection

                source = Selection.model_validate(body["source"]) if body.get("source") else None
                aperture = Aperture.model_validate(body["aperture"])
            else:
                aperture = Aperture.model_validate(body)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        captured = await asyncio.to_thread(snapshot)
        try:
            require_owner(captured["capabilities"], aperture)
            admission = dict(
                status="supported",
                reason="Request format supported; source and covenant rechecked at execution",
            )
        except HTTPException as exc:
            admission = dict(status="unsupported", reason=str(exc.detail))
        resolved = {}
        if source is not None and admission["status"] == "supported":
            try:
                payload = dict(
                    aperture=aperture.model_dump(exclude_none=True),
                    seconds=source.seconds,
                    start_seconds=source.start_seconds,
                    model_id=source.model_id,
                )
                if source.kind in {"library", "simulated"} and "germ" in origins:
                    import re

                    if not re.fullmatch(r"[a-f0-9]{64}", source.ref):
                        raise HTTPException(400, "Choose a sound from Library")
                    location = await asyncio.to_thread(
                        owner_request,
                        checked_origin(origins["germ"]),
                        f"/workspace/simulated/sources/{source.ref}/resolve"
                        if source.kind == "simulated"
                        else f"/library/audio/{source.ref}/resolve",
                    )
                    payload["path"] = location["path"]
                elif source.kind == "file":
                    payload["path"] = source.ref
                if source.kind == "cosmic":
                    raise HTTPException(
                        409, "Non-audio observations have no acoustic aperture adapter"
                    )
                if (
                    captured["capabilities"].get("aperture_preview_endpoint")
                    == "/sources/agent-native/preview"
                ):
                    if source.kind == "file" and source.ref.startswith(("folder:", "arrival:")):
                        from .arrivals import ArrivalError, store
                        from .folders import frozen

                        def folder_preview():
                            # An indexed folder sound or a delivered one: the owner sees a
                            # frozen copy, never the reference.
                            try:
                                if source.ref.startswith("arrival:"):
                                    # The window the preview is about, decoded when Oída's
                                    # reader does not open the container; then from its start.
                                    with store().frozen(
                                        source.ref,
                                        start=float(source.start_seconds or 0),
                                        seconds=float(source.seconds or 60),
                                    ) as (path, _row, excerpt):
                                        return owner_request(
                                            checked_origin(origins["oida"]),
                                            "/sources/agent-native/preview",
                                            data=json.dumps(
                                                {
                                                    **payload,
                                                    "path": path,
                                                    **({"start_seconds": 0.0} if excerpt else {}),
                                                }
                                            ).encode(),
                                        )
                                with frozen(source.ref) as (path, _):
                                    return owner_request(
                                        checked_origin(origins["oida"]),
                                        "/sources/agent-native/preview",
                                        data=json.dumps({**payload, "path": path}).encode(),
                                    )
                            except ArrivalError as exc:
                                raise HTTPException(exc.status, exc.detail) from exc
                            except (OSError, ValueError) as exc:
                                raise HTTPException(409, str(exc)) from exc

                        resolved = await asyncio.to_thread(folder_preview)
                    else:
                        resolved = await asyncio.to_thread(
                            owner_request,
                            checked_origin(origins["oida"]),
                            "/sources/agent-native/preview",
                            data=json.dumps(payload).encode(),
                        )
            except HTTPException as exc:
                admission = dict(status="undetermined", reason=str(exc.detail))
        # A preview is a request. It has no receipts, so it carries no achieved
        # values; the per-operation view is where achieved evidence appears.
        four_limits = resolve_four_limits(source.model_dump() if source else {}, None)
        return (
            dict(
                provisional=True,
                requested=aperture.model_dump(),
                snapshot=captured,
                admission=admission,
                limits=[
                    dict(
                        kind=kind,
                        status="undetermined",
                        declared=None,
                        reason="No source-bound execution evidence in this capability preview",
                    )
                    for kind in ("capture", "sampled_representation", "model_input", "human_access")
                ],
                achieved_limits=four_limits,
                evidence_priority=dict(
                    canonical=["numeric_array", "scale_coordinates", "sha256_hash"],
                    derived_views=["svg", "waterfall_canvas", "spectrogram_image"],
                ),
            )
            | resolved
        )

    @router.get("/operation/{identifier}")
    def operation_evidence(identifier: str):
        """Achieved evidence for one operation, or an honest absence.

        Reads the receipts the run retained and the record the owner stored.
        Nothing is defaulted: a register with no recorded value says unknown.
        """
        source_dict: dict = {}
        requested: dict = {}
        recorded: dict = {}
        spectral_views: list = []
        spectral_generation = None
        found = False

        service = control_getter() if control_getter else None
        if service:
            try:
                run = service.get(identifier)
            except Exception:
                run = None
            if run:
                found = True
                options = run.get("options", {})
                results = run.get("results", {})
                source_dict = options.get("source", {}) or {}
                requested = {
                    "aperture": options.get("aperture"),
                    "source": source_dict,
                    "generation": options.get("generation"),
                    "generation_model": options.get("generation_model"),
                    "retention_mode": options.get("retention_mode"),
                }
                recorded = {
                    "pass_provenance": results.get("pass_provenance"),
                    "features": results.get("features"),
                    "file_window": results.get("window"),
                }
                synthesis = options.get("generation_synthesis")
                if synthesis:
                    # Requested synthesis settings. The losses belong to the
                    # owner's receipt, which Khipu does not invent.
                    spectral_generation = {
                        "status": "requested",
                        "model": options.get("generation_model"),
                        "synthesis": synthesis,
                        "note": (
                            "Requested synthesis settings. Achieved partials, normalisation "
                            "and losses come from GERM's own receipt."
                        ),
                    }

        if not found and "akousmata" in origins:
            try:
                response = owner_request(
                    checked_origin(origins["akousmata"]),
                    f"/api/records/{quote(identifier, safe='')}",
                )
            except HTTPException:
                response = None
            if isinstance(response, dict) and isinstance(response.get("record"), dict):
                found = True
                record = response["record"]
                source_dict = record.get("source", {}) or {}
                requested = {"record_id": identifier, "source": source_dict}
                payload = record.get("selected_payload") or record.get("payload") or {}
                recorded = {
                    "pass_provenance": payload.get("pass_provenance"),
                    "features": payload.get("features"),
                    "file_window": payload.get("file_window"),
                }
                spectral = record.get("spectral")
                if isinstance(spectral, dict):
                    spectral_views = spectral.get("views", []) or []

        if not found:
            raise HTTPException(404, f"No retained evidence for {identifier!r}")

        limits = resolve_four_limits(source_dict, recorded)
        unknown = [limit["kind"] for limit in limits if limit["status"] in {"unknown", "unaudited"}]
        return dict(
            contract="centaur/aperture-evidence/v1",
            identifier=identifier,
            source=source_dict,
            requested_settings=requested,
            achieved_limits=limits,
            unrecorded_registers=unknown,
            evidence_priority=dict(
                canonical=["numeric_array", "scale_coordinates", "sha256_hash"],
                derived_views=["svg", "waterfall_canvas", "spectrogram_image"],
                note=(
                    "Arrays, axes, units and hashes are the evidence. An image of them is a view."
                ),
            ),
            spectral_views=spectral_views,
            spectral_generation=spectral_generation,
        )

    return router
