"""Relocation regression: imports must resolve to the selected installation.

The checkout moved from ``listeningstackweb/`` to ``telar/`` (2026-09-20), and the
stale editable metadata silently degraded ``import telar`` to an empty namespace
package. It moved again, to ``khipu/``, on 2026-09-25. These tests guard that class of failure: not an assertion that legacy
strings disappear, but that the installed environment still names this tree.
"""

import json
import subprocess
import sys
import sysconfig
from importlib.metadata import distribution
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


def editable_direct_url() -> dict | None:
    """Return the installed distribution's direct_url.json, if editable."""
    try:
        dist = distribution("sonicfield-khipu")
        raw = dist.read_text("direct_url.json")
    except Exception:  # not installed at all: nothing to relocate
        return None
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except ValueError:
        return None
    return value if value.get("dir_info", {}).get("editable") else None


def test_editable_install_points_at_this_checkout():
    direct = editable_direct_url()
    if direct is None:
        pytest.skip("sonicfield-khipu is not installed editable in this environment")
    url = str(direct.get("url", ""))
    assert Path(url.removeprefix("file://")).resolve() == REPO.resolve(), (
        "Editable install resolves to another checkout; the relocation is broken"
    )


def test_editable_pth_entries_exist():
    """A stale _editable .pth is the defect that broke imports after the move."""
    purepath = Path(sysconfig.get_paths()["purelib"])
    paths = []
    for candidate in sorted(purepath.glob("*editable*sonicfield_khipu*.pth")) + sorted(
        purepath.glob("__editable__.sonicfield_khipu*.pth")
    ):
        for line in candidate.read_text().splitlines():
            for entry in line.replace("\x00", "\n").split("\n"):
                entry = entry.strip()
                if entry:
                    paths.append(Path(entry))
    if not paths:
        pytest.skip("no editable path file in this environment")
    for path in paths:
        assert path.exists(), (
            f"Editable path entry {path} does not exist; reinstall the environment "
            "at its current location instead of hand-patching"
        )


def test_import_resolves_outside_the_checkout():
    """The installed package must import with a different working directory."""
    probe = "import khipu.server; print(khipu.server.__file__)"
    result = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=REPO.parent,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr[-2000:]
    origin = result.stdout.strip()
    expected = (
        REPO / "src/khipu/server.py"
        if editable_direct_url() is not None
        else Path(distribution("sonicfield-khipu").locate_file("khipu/server.py"))
    ).resolve()
    assert origin and Path(origin).resolve() == expected, (
        f"khipu resolved outside the selected installation: {origin}; expected {expected}"
    )
