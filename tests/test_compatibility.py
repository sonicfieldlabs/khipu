import importlib
from importlib.resources import files

import pytest

from khipu.compatibility import (
    CompatibilityConflict,
    environment_value,
    workspace_header_values,
    workspace_headers,
)


@pytest.mark.parametrize("former", ["listeningstackweb", "telar"])
def test_legacy_import_shim_resolves_canonical_modules(former):
    assert importlib.import_module(former) is importlib.import_module("khipu")
    assert files(former) == files("khipu")
    old = importlib.import_module(f"{former}.server")
    current = importlib.import_module("khipu.server")
    assert old.__file__ == current.__file__
    assert old is current


@pytest.mark.parametrize("first", ["khipu", "telar", "listeningstackweb"])
def test_compatibility_shares_state_in_either_import_order(first):
    import subprocess
    import sys

    subprocess.run(
        [
            sys.executable,
            "-c",
            f'''
import importlib
importlib.import_module("{first}.owner_binding")
old = importlib.import_module("listeningstackweb.owner_binding")
former = importlib.import_module("telar.owner_binding")
new = importlib.import_module("khipu.owner_binding")
assert old is new and former is new and old._lock is new._lock
old._workspace = "shared-test"
assert new._workspace == "shared-test"
assert old.__spec__.name == "khipu.owner_binding"
assert importlib.reload(old) is new
''',
        ],
        check=True,
    )


@pytest.mark.parametrize("former", ["listeningstackweb", "telar"])
def test_legacy_module_cli_still_runs(former):
    import subprocess
    import sys

    result = subprocess.run(
        [sys.executable, "-m", f"{former}.server", "--help"],
        check=True,
        capture_output=True,
        text=True,
    )
    assert "--public-only" in result.stdout
    assert "RuntimeWarning" not in result.stderr


def test_environment_reader_accepts_every_spelling_and_refuses_conflict():
    for name in ("KHIPU_X", "TELAR_X", "LISTENINGSTACK_X"):
        assert environment_value("KHIPU_X", environ={name: "a"}) == "a"
    assert environment_value("KHIPU_X", environ={}, default="d") == "d"
    assert environment_value("KHIPU_X", environ={"KHIPU_X": "a", "TELAR_X": "a"}) == "a"
    for pair in (
        {"KHIPU_X": "a", "TELAR_X": "b"},
        {"KHIPU_X": "a", "LISTENINGSTACK_X": "b"},
        {"TELAR_X": "a", "LISTENINGSTACK_X": "b"},
    ):
        with pytest.raises(CompatibilityConflict, match="conflicts"):
            environment_value("KHIPU_X", environ=pair)
    # An explicit legacy list still works for a variable with a single former name.
    assert (
        environment_value("KHIPU_X", "LISTENINGSTACK_X", environ={"LISTENINGSTACK_X": "a"}) == "a"
    )


def test_workspace_headers_emit_canonical_and_owner_spellings_and_refuse_ambiguity():
    headers = workspace_headers("ws_a", "g1", "bound")
    assert headers["X-Khipu-Workspace"] == headers["X-Centaur-Workspace"] == "ws_a"
    assert headers["X-Khipu-Binding"] == headers["X-Centaur-Binding"] == "bound"
    assert "X-Telar-Workspace" not in headers
    assert workspace_header_values(headers) == ("ws_a", "g1")
    assert workspace_header_values({"X-Telar-Workspace": "ws_a", "X-Telar-Generation": "g1"}) == (
        "ws_a",
        "g1",
    )
    for pair in (
        {"X-Khipu-Workspace": "ws_a", "X-Telar-Workspace": "ws_b"},
        {"X-Telar-Workspace": "ws_a", "X-Centaur-Workspace": "ws_b"},
        {"X-Khipu-Workspace": "ws_a", "X-Centaur-Workspace": "ws_b"},
    ):
        with pytest.raises(CompatibilityConflict, match="conflicts"):
            workspace_header_values(pair)
