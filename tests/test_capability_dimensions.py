"""Finding P1-04: capabilities are dimensions, not rungs of one ladder."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from khipu.capability_dimensions import (  # noqa: E402
    DIMENSIONS,
    from_owner_entry,
    record_historical_use,
)

# Shaped like the entry the Central's listening options actually returns.
LOADED_LOCAL = {
    "id": "instruct",
    "catalogued": True,
    "installed": True,
    "loaded": True,
    "available": True,
    "qualification_level": "local_runtime_detected",
    "audio_model": {
        "provider_id": "oida_moss",
        "model_id": "instruct",
        "deployment_id": "audio-f11cb3628a45decbab862043",
    },
}


def test_every_dimension_is_answered_and_dated():
    state = from_owner_entry(LOADED_LOCAL)
    assert set(state["dimensions"]) == set(DIMENSIONS)
    for name, dimension in state["dimensions"].items():
        assert dimension["observed_at"], f"{name} has no observation time"
        assert dimension["basis"], f"{name} does not say what it was read from"


def test_unloading_does_not_withdraw_a_qualification():
    """The ladder's central error. A qualification records a test that happened."""
    loaded = from_owner_entry(LOADED_LOCAL)
    unloaded = from_owner_entry({**LOADED_LOCAL, "loaded": False})

    assert loaded["dimensions"]["runtime"]["state"] == "loaded"
    assert unloaded["dimensions"]["runtime"]["state"] == "not_loaded"
    assert (
        loaded["dimensions"]["qualification"]["state"]
        == unloaded["dimensions"]["qualification"]["state"]
    ), "unloading a model withdrew a qualification it had already earned"


def test_a_cloud_model_is_not_defective_for_not_being_installed():
    cloud = from_owner_entry(
        {"id": "gemini", "catalogued": True, "available": True, "loaded": False}
    )
    provisioning = cloud["dimensions"]["provisioning"]
    assert provisioning["state"] == "not_applicable_or_unknown"
    assert "remote deployment" in provisioning["basis"]


def test_admission_is_about_a_request_not_an_installation():
    refused = from_owner_entry({**LOADED_LOCAL, "available": False})
    assert refused["dimensions"]["admission"]["state"] == "unavailable_for_request"
    # Everything else is untouched: a refusal is not an uninstall.
    assert refused["dimensions"]["provisioning"]["state"] == "installed"
    assert refused["dimensions"]["runtime"]["state"] == "loaded"


def test_a_detection_is_not_a_fixture_backed_qualification():
    """The owner says `local_runtime_detected`. That word is carried, not upgraded."""
    state = from_owner_entry(LOADED_LOCAL)
    qualification = state["dimensions"]["qualification"]
    assert qualification["state"] == "local_runtime_detected"
    assert "detection is not a fixture-backed qualification" in qualification["basis"]


def test_historical_use_is_never_inferred_from_the_catalogue():
    state = from_owner_entry(LOADED_LOCAL)
    use = state["dimensions"]["historical_use"]
    assert use["state"] == "not_established_here"
    assert "catalogue membership" in use["basis"]


def test_historical_use_requires_an_exact_deployment_and_a_receipt():
    used = record_historical_use(
        "audio-f11cb3628a45decbab862043", "op-123", receipt="run-receipt-9"
    )
    assert used["state"] == "used"
    assert "audio-f11cb3628a45decbab862043" in used["basis"]

    for bad in (
        ("", "op-123", "receipt"),
        ("deployment", "", "receipt"),
        ("deployment", "op-123", ""),
    ):
        with pytest.raises(ValueError, match="exact deployment id"):
            record_historical_use(bad[0], bad[1], receipt=bad[2])


def test_silence_from_the_owner_is_unknown_not_false():
    bare = from_owner_entry({"id": "mystery"})
    assert bare["dimensions"]["catalogue"]["state"] == "unknown"
    assert bare["dimensions"]["runtime"]["state"] == "unknown"
    assert bare["dimensions"]["admission"]["state"] == "unknown"
    assert bare["dimensions"]["qualification"]["state"] == "unqualified"
