"""On-demand private evidence; numeric bytes never enter Observatory polling."""

import hashlib
import io
import re
from contextlib import contextmanager
from threading import BoundedSemaphore
from urllib.parse import quote

import numpy as np
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from . import direct_memory
from .source_inputs import owner_request

MAX_BYTES = 64 * 1024 * 1024
_SLOTS = BoundedSemaphore(2)


@contextmanager
def numeric_slot():
    if not _SLOTS.acquire(blocking=False):
        raise HTTPException(429, "Two derivative reads are already active; retry after completion")
    try:
        yield
    finally:
        _SLOTS.release()


def phase_compatibility(left, right, a, b):
    reasons = []
    for key in (
        "sampled_representation",
        "effective_rate_hz",
        "source_interval_samples",
        "channel_layout",
    ):
        if left.get(key) is None or left.get(key) != right.get(key):
            reasons.append("Different or missing " + key)
    for key in (
        "settings",
        "shape",
        "axis_order",
        "axis_units",
        "time_origin_s",
        "phase_convention",
        "reference_level",
    ):
        if a.get(key) is None or a.get(key) != b.get(key):
            reasons.append("Different or missing " + key)
    if a.get("kind") != "complex_stft" or b.get("kind") != "complex_stft":
        reasons.append("Phase requires two complex STFT views")
    return reasons


def numeric_projection(data, view, rate):
    from akousmata_app.derivatives import inspect_numeric

    actual = inspect_numeric(data)
    if any(
        actual.get(k) != view.get(k)
        for k in ("sha256", "shape", "dtype", "byte_count", "expanded_bytes")
    ):
        raise ValueError("Derivative hash or metadata mismatch")
    if view.get("kind") != "complex_stft" or view.get("axis_order") != [
        "channel",
        "frequency",
        "time",
    ]:
        raise ValueError(
            "This view has no supported channel/frequency/time projection; download the derivative"
        )
    array = np.load(io.BytesIO(data), allow_pickle=False)
    if array.ndim != 3:
        raise ValueError("Unsupported view dimensions")
    fi = np.linspace(0, array.shape[1] - 1, min(128, array.shape[1]), dtype=int)
    ti = np.linspace(0, array.shape[2] - 1, min(64, array.shape[2]), dtype=int)
    # Channel zero is explicit; no hidden channel averaging or interpolation.
    sample = array[0][np.ix_(fi, ti)]
    settings = view["settings"]
    return dict(
        values=np.abs(sample).T.tolist(),
        frequencies_hz=(fi * rate / settings["fft_length"]).tolist(),
        times_s=(ti * settings["hop"] / rate + view.get("time_origin_s", 0)).tolist(),
        channel=0,
        units="linear magnitude · " + settings["scaling"],
        reduction="At most 128 frequency bins × 64 frames, evenly selected; no interpolation",
        sha256=actual["sha256"],
    )


def build_router(origins):
    router = APIRouter(prefix="/api/owner/evidence")

    def call(path, binary=False):
        if not origins.get("akousmata"):
            raise HTTPException(503, "Akousmata is not connected")
        return owner_request(
            origins["akousmata"],
            path,
            binary=binary,
            response_limit=MAX_BYTES if binary else 2 * 1024 * 1024,
            timeout=15,
        )

    def path(identifier):
        if not re.fullmatch(r"[A-Za-z0-9_:-]{1,100}", identifier):
            raise HTTPException(400, "Invalid record identifier")
        return "/api/records/" + quote(identifier, safe="")

    def bundle(identifier):
        if identifier.startswith(direct_memory.PREFIX):
            raise HTTPException(404, "No spectral bundle retained for direct accounts")
        base = path(identifier)
        admitted = call(base + "/derivatives")
        record = call(base)["record"]
        value = record.get("extensions", {}).get("oida.spectral")
        if not value or value.get("record_ref") != identifier:
            raise HTTPException(404, "No retained spectral bundle")
        permitted = {v["view_id"] for v in admitted["views"]}
        if any(v["view_id"] not in permitted for v in value["views"]):
            raise HTTPException(409, "Derivative metadata changed; reload")
        return value

    def read_view(identifier, view_id):
        value = bundle(identifier)
        view = next((v for v in value["views"] if v["view_id"] == view_id), None)
        if not view or view["state"] != "retained":
            raise HTTPException(404, "View is not retained")
        data = call(path(identifier) + "/derivatives/" + quote(view_id, safe=""), True)
        if hashlib.sha256(data).hexdigest() != view["sha256"]:
            raise HTTPException(409, "Derivative hash changed")
        return value, view, data

    @router.get("/{identifier}")
    def metadata(identifier: str, request: Request):
        direct_memory.require_reader(request, identifier)
        record = call(path(identifier))["record"]
        if identifier.startswith(direct_memory.PREFIX):
            if not record or record.get("akousma_id") != identifier:
                raise HTTPException(404, "Listening record unavailable")
            direct_memory.bind(request, record)
        extensions = record.get("extensions", {})
        source_snapshot = (
            record.get("listening", {})
            .get("akouo.observation", {})
            .get("payload", {})
            .get("source_snapshot", {})
        )
        observation_extensions = source_snapshot.get("extensions", {})
        spectral, unavailable = None, None
        spectral_access = {"state": "unavailable", "reason": "No spectral bundle was retained."}
        if extensions.get("oida.spectral"):
            try:
                spectral = bundle(identifier)
                spectral = {
                    **spectral,
                    "views": [
                        {k: v for k, v in view.items() if k != "object_ref"}
                        for view in spectral["views"]
                    ],
                }
                spectral_access = {"state": "retained"}
            except HTTPException as exc:
                state = {
                    403: "withheld",
                    404: "unavailable",
                    410: "expired_or_revoked",
                    409: "unavailable",
                }.get(exc.status_code, "unknown")
                reasons = {
                    "withheld": "Derivative access is withheld by its retained permission.",
                    "expired_or_revoked": "Derivative retention expired or its access was revoked.",
                    "unavailable": "The retained derivative is unavailable or its metadata changed.",
                    "unknown": "The derivative could not be read; its access state is unknown.",
                }
                unavailable = reasons[state]
                spectral_access = {"state": state, "reason": unavailable}
        return dict(
            record_id=identifier,
            access={"metadata": "retained"},
            aperture=extensions.get("oida.aperture"),
            spectral=spectral,
            spectral_access=spectral_access,
            spectral_unavailable=unavailable,
            expires_at=(
                extensions.get("oida.native-policy", {}).get("expires_at")
                or (
                    extensions.get("oida.native-policy", {}).get("requested", {}).get("retention")
                    or {}
                ).get("expires_at")
            ),
            signals={"capture": record.get("capture"), "provenance": record.get("provenance")},
            packs={
                k: extensions[k]
                for k in ("akouo_workflow", "earworm_research", "earworm_generation_decision")
                if k in extensions
            },
            observation=observation_extensions.get(
                "cosmo:observation-series", extensions.get("cosmo:observation-series")
            ),
            planetary=dict(
                snapshot=observation_extensions.get(
                    "cosmo:snapshot", extensions.get("cosmo:snapshot")
                ),
                observations=source_snapshot.get("observations", []),
                mappings=source_snapshot.get("mappings", []),
                sources=source_snapshot.get("sources", []),
            ),
        )

    @router.get("/{identifier}/views/{view_id}")
    def projection(identifier: str, view_id: str):
        with numeric_slot():
            value, view, data = read_view(identifier, view_id)
            try:
                return numeric_projection(data, view, value["effective_rate_hz"])
            except ValueError as exc:
                raise HTTPException(422, str(exc))

    @router.get("/{identifier}/download/{view_id}")
    def download(identifier: str, view_id: str):
        with numeric_slot():
            _, _, data = read_view(identifier, view_id)
            return Response(
                data,
                media_type="application/x-npy",
                headers={
                    "Cache-Control": "no-store",
                    "Content-Disposition": 'attachment; filename="derivative.npy"',
                },
            )

    @router.get("/{identifier}/phase/{view_id}/{other}/{other_view}")
    def phase(identifier: str, view_id: str, other: str, other_view: str):
        with numeric_slot():
            left, a, x = read_view(identifier, view_id)
            right, b, y = read_view(other, other_view)
            reasons = phase_compatibility(left, right, a, b)
            if reasons:
                return dict(available=False, reasons=reasons)
            numeric_projection(x, a, left["effective_rate_hz"])
            numeric_projection(y, b, right["effective_rate_hz"])
            xa, ya = (
                np.load(io.BytesIO(x), allow_pickle=False),
                np.load(io.BytesIO(y), allow_pickle=False),
            )
            fi = np.linspace(0, xa.shape[1] - 1, min(128, xa.shape[1]), dtype=int)
            ti = np.linspace(0, xa.shape[2] - 1, min(64, xa.shape[2]), dtype=int)
            xs, ys = xa[0][np.ix_(fi, ti)], ya[0][np.ix_(fi, ti)]
            delta = np.angle(xs * np.conj(ys)).T
            valid = ((np.abs(xs) > 0) & (np.abs(ys) > 0)).T
            return dict(
                available=True,
                units="radians; left minus right; channel 0",
                values=[
                    [float(v) if ok else None for v, ok in zip(row, mask, strict=True)]
                    for row, mask in zip(delta, valid, strict=True)
                ],
                reduction="At most 128 bins × 64 frames; zero-magnitude phase is null",
            )

    return router
