import copy
import io

import numpy as np
import pytest
from akousmata_app.derivatives import inspect_numeric
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from khipu import evidence
from khipu.server import create_app


def fixture():
    stream = io.BytesIO()
    np.save(stream, np.ones((1, 257, 100), dtype=np.complex64) * 1j, allow_pickle=False)
    data = stream.getvalue()
    view = dict(
        **inspect_numeric(data),
        view_id="stft",
        kind="complex_stft",
        state="retained",
        axis_order=["channel", "frequency", "time"],
        axis_units=["channel", "Hz", "s"],
        time_origin_s=0,
        phase_convention="negative FFT exponent",
        reference_level="full scale",
        settings=dict(fft_length=512, hop=128, scaling="magnitude", f_min=0, f_max=24000),
    )
    bundle = dict(
        sampled_representation="sha256:one",
        effective_rate_hz=48000,
        source_interval_samples=[0, 12800],
        channel_layout=["mono"],
        views=[view],
        record_ref="ak:one",
    )
    return bundle, view, data


def test_projection_bounded_axes_hash_and_channel():
    _, view, raw = fixture()
    value = evidence.numeric_projection(raw, view, 48000)
    assert len(value["values"]) == 64 and len(value["values"][0]) == 128
    assert value["frequencies_hz"][-1] == 24000
    assert value["times_s"][-1] == 99 * 128 / 48000
    assert value["values"][0][0] == 1
    with pytest.raises(ValueError, match="metadata"):
        evidence.numeric_projection(raw, {**view, "sha256": "0" * 64}, 48000)
    with pytest.raises(ValueError, match="projection"):
        evidence.numeric_projection(raw, {**view, "axis_order": ["time"]}, 48000)


@pytest.mark.parametrize(
    "scope,key",
    [
        ("bundle", "sampled_representation"),
        ("bundle", "effective_rate_hz"),
        ("bundle", "source_interval_samples"),
        ("bundle", "channel_layout"),
        ("view", "settings"),
        ("view", "shape"),
        ("view", "axis_order"),
        ("view", "axis_units"),
        ("view", "time_origin_s"),
        ("view", "phase_convention"),
        ("view", "reference_level"),
    ],
)
def test_phase_requires_every_clock_grid_and_convention(scope, key):
    bundle, view, _ = fixture()
    other, other_view = copy.deepcopy(bundle), copy.deepcopy(view)
    (other if scope == "bundle" else other_view).pop(key)
    assert evidence.phase_compatibility(bundle, other, view, other_view)
    assert not evidence.phase_compatibility(bundle, bundle, view, view)


def test_derivative_owner_rechecked_and_no_native_in_metadata(monkeypatch):
    bundle, view, raw = fixture()
    bundle["views"][0]["object_ref"] = "akousmata://objects/private.npy"
    revoked = False

    def send(origin, path, **kwargs):
        if "/derivatives" in path and revoked:
            raise HTTPException(403, "revoked")
        if path.endswith("/derivatives"):
            return {"views": [{"view_id": "stft"}]}
        if path.endswith("/derivatives/stft"):
            return raw
        return {"record": {"extensions": {"oida.spectral": bundle}}}

    monkeypatch.setattr(evidence, "owner_request", send)
    app = FastAPI()
    app.include_router(evidence.build_router({"akousmata": "http://127.0.0.1:1"}))
    c = TestClient(app)
    assert "object_ref" not in c.get("/api/owner/evidence/ak:one").text
    assert c.get("/api/owner/evidence/ak:one/views/stft").status_code == 200
    phase = c.get("/api/owner/evidence/ak:one/phase/stft/ak:one/stft").json()
    assert phase["available"] and phase["values"][0][0] == 0
    revoked = True
    assert c.get("/api/owner/evidence/ak:one/download/stft").status_code == 403
    denied = c.get("/api/owner/evidence/ak:one").json()
    assert denied["spectral"] is None
    assert denied["spectral_access"]["state"] == "withheld"
    assert (
        TestClient(create_app(public_only=True)).get("/api/owner/evidence/ak:one").status_code
        == 404
    )


def test_missing_retention_and_embedded_planetary_snapshot(monkeypatch):
    record = {
        "extensions": {"oida.native-policy": {"requested": {"retention": None}}},
        "listening": {
            "akouo.observation": {
                "payload": {
                    "source_snapshot": {
                        "extensions": {"cosmo:observation-series": [{"sourceId": "fixture"}]},
                        "observations": [{"field": "fixture", "freshness": {"status": "stale"}}],
                    }
                }
            }
        },
    }
    monkeypatch.setattr(evidence, "owner_request", lambda *a, **k: {"record": record})
    app = FastAPI()
    app.include_router(evidence.build_router({"akousmata": "http://127.0.0.1:1"}))
    data = TestClient(app).get("/api/owner/evidence/ak:fixture").json()
    assert data["expires_at"] is None
    assert data["observation"][0]["sourceId"] == "fixture"
    assert data["planetary"]["observations"][0]["freshness"]["status"] == "stale"


def test_numeric_concurrency_is_bounded():
    with evidence.numeric_slot(), evidence.numeric_slot():
        with pytest.raises(HTTPException) as error, evidence.numeric_slot():
            pass
        assert error.value.status_code == 429
    with evidence.numeric_slot():
        pass


def test_pack_inspector_uses_workflow_evidence_not_namespace_guessing(monkeypatch):
    extensions = {
        "akouo.agent-native": {"not_a_pack": True},
        "akouo_workflow": {"contract": "akouo/record-workflow/v0.1"},
    }
    monkeypatch.setattr(
        evidence, "owner_request", lambda *a, **k: {"record": {"extensions": extensions}}
    )
    app = FastAPI()
    app.include_router(evidence.build_router({"akousmata": "http://127.0.0.1:1"}))
    packs = TestClient(app).get("/api/owner/evidence/ak:fixture").json()["packs"]
    assert packs == {"akouo_workflow": extensions["akouo_workflow"]}
