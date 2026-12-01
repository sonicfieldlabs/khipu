"""T11 — observation source connection and freshness. Finding P1-03.

A prior live check found Cosmoaudition disconnected: 54 radios, zero observation
signals. Source tests did not establish a connection, and could not, because the
reason it was disconnected was not in the modulation code at all.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from khipu.owner_binding import WORKSPACE_INDEPENDENT_OWNERS  # noqa: E402
from khipu.owners import OWNERS  # noqa: E402


def test_cosmoaudition_is_a_known_owner():
    assert "cosmoaudition" in OWNERS


def test_an_observation_source_proves_no_workspace_binding():
    """The category error that kept it disconnected.

    oída, GERM and Akousmata hold listening data belonging to one workspace, so
    the Central requires them to say which workspace and generation they serve
    before it sends work. Cosmoaudition publishes planetary observations that are
    identical for every workspace and serves its own contract, not
    centaur/owner-identity/v1.

    Requiring a binding from it meant every read of /api/signals raised 503
    before it was sent — the Central refusing to ask a question it could answer.
    """
    assert "cosmoaudition" in WORKSPACE_INDEPENDENT_OWNERS
    for bound in ("oida", "germ", "akousmata"):
        assert bound not in WORKSPACE_INDEPENDENT_OWNERS, (
            f"{bound} holds workspace data and must still prove its binding"
        )


def test_exempting_a_source_does_not_relax_origin_checking():
    """Nothing else was loosened: still validated, still loopback-only."""
    from khipu.owners import checked_origin

    assert checked_origin("http://127.0.0.1:8797") == "http://127.0.0.1:8797"
    for refused in ("http://example.com:8797", "https://8.8.8.8:8797", "ftp://127.0.0.1:8797"):
        with pytest.raises(ValueError):
            checked_origin(refused)


def test_the_supervisor_treats_the_port_as_optional():
    """A workspace without an observation source is a real state, not a failure."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("stack", ROOT / "scripts/stack.py")
    stack = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(stack)

    base = {
        "operator_root": str(ROOT),
        "trial_root": str(ROOT),
        "khipu_checkout": str(ROOT),
        "oida_checkout": str(ROOT),
        "germ_checkout": str(ROOT),
        "akousmata_checkout": str(ROOT),
        "python": sys.executable,
        "ports": {"khipu": 5288, "oida": 8865, "germ": 5278, "akousmata": 8866},
    }
    source = (ROOT / "scripts/stack.py").read_text()
    assert 'optional_ports = {"cosmoaudition", "planner", "jev"}' in source
    assert 'required_ports = {"khipu", "oida", "germ", "akousmata"}' in source
    # Widened, not removed: unknown names and duplicate ports must still fail.
    assert "unknown = set(ports) - required_ports - optional_ports" in source
    assert "len(set(ports.values())) != len(ports)" in source
    del stack, base


def test_modulation_names_an_unavailable_source_rather_than_showing_nothing():
    """An empty option list must not read as 'this owner offers nothing'."""
    source = (ROOT / "src/khipu/modulation_router.py").read_text()
    assert "unavailable.append(owner)" in source
    assert "mistaken for" in source, (
        "the reason an unavailable owner is named should stay documented"
    )
