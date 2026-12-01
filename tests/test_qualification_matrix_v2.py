"""Availability observations are neither runtime qualification nor credentials."""

import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "qualification_v2", Path(__file__).parents[1] / "scripts/generate_qualification_matrix.py"
)
matrix = importlib.util.module_from_spec(spec)
spec.loader.exec_module(matrix)


@pytest.mark.parametrize(
    "entry, expected",
    [
        ({"installed": True, "available": False}, "installed_unavailable"),
        ({"installed": None, "available": False}, "cloud_unavailable_undetermined"),
        ({"installed": False, "available": False}, "weights_not_downloaded"),
        ({"installed": True, "available": True}, "none"),
        ({"installed": True}, "availability_undetermined"),
        ({"available": "true"}, "availability_undetermined"),
    ],
)
def test_classification(entry, expected):
    assert matrix.classify(entry) == expected


@pytest.mark.parametrize("check", [False, True])
def test_missing_owner_is_not_success_and_does_not_overwrite(monkeypatch, tmp_path, check):
    out = tmp_path / "matrix.json"
    out.write_text("historical observation")
    monkeypatch.setattr(matrix, "_get", lambda *_: None)
    monkeypatch.setattr(
        "sys.argv", ["matrix", "--output", str(out)] + (["--check"] if check else [])
    )
    assert matrix.main() == 2
    assert out.read_text() == "historical observation"


def test_missing_routes_are_unknown_not_zero(monkeypatch):
    monkeypatch.setattr(
        matrix,
        "_get",
        lambda url: (
            {"legacy_models": [], "deployments": []} if url.endswith("capabilities") else None
        ),
    )
    result = matrix.build()
    assert result["observed"]
    assert result["route_surface"]["route_presets"] is None
    assert not result["observed_from"]["options_observed"]


def test_null_workspace_is_supported(monkeypatch):
    monkeypatch.setattr(
        matrix,
        "_get",
        lambda url: (
            {"legacy_models": [], "deployments": []}
            if url.endswith("capabilities")
            else {"workspace": None}
        ),
    )
    assert matrix.build()["observed_from"]["workspace"] is None


@pytest.mark.parametrize("value", [{}, [], {"legacy_models": [None]}])
def test_malformed_catalogue_is_unobserved(monkeypatch, value):
    monkeypatch.setattr(matrix, "_get", lambda *_: value)
    assert not matrix.build()["observed"]
