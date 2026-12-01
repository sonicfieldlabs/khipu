"""Explicit tool configuration and disposable data roots for candidate checks."""

import os
import sys
from pathlib import Path


def isolated_environment(root: Path, inherited: dict[str, str], *, offline: bool) -> dict[str, str]:
    allowed = (
        "PATH",
        "HOME",
        "USER",
        "LOGNAME",
        "LANG",
        "TMPDIR",
        "UV_CACHE_DIR",
        "npm_config_cache",
    )
    env = {key: inherited[key] for key in allowed if key in inherited}
    npmrc = root / "npmrc"
    npmrc.write_text("")
    env.update(
        {
            "GIT_OPTIONAL_LOCKS": "0",
            "PYTHONDONTWRITEBYTECODE": "1",
            "UV_PYTHON": str(Path(sys.executable).resolve()),
            "UV_NO_CONFIG": "1",
            "npm_config_userconfig": str(npmrc),
            "npm_config_globalconfig": str(root / "global-npmrc"),
            "npm_config_audit": "false",
            "npm_config_fund": "false",
            "XDG_DATA_HOME": str(root / "data"),
            "XDG_CONFIG_HOME": str(root / "config"),
            "XDG_CACHE_HOME": str(root / "cache"),
            "KHIPU_WORKSPACES": str(root / "workspaces"),
            "AKOUSMATA_PATH": str(root / "akousmata"),
            "OIDA_DATA_DIR": str(root / "oida"),
            "OIDA_AUDIO_DIR": str(root / "audio"),
            "OIDA_TRIAL_DIR": str(root / "trials"),
            "GERM_OUTPUT_DIR": str(root / "germ"),
            "GERM_ACTIVE_PROVIDER": "mock",
            "HF_HOME": str(root / "hf"),
            "HF_HUB_OFFLINE": "1",
            "OIDA_ALLOW_HF_HUB": "0",
            "OIDA_MOSS_PREWARM": "0",
            "LISTENINGSTACK_RESOURCE_DIR": str(root / "resources"),
        }
    )
    if offline:
        env.update(UV_OFFLINE="1", npm_config_offline="true")
    return env


def install_runtime_guard(candidate: Path, scratch: Path, environment: dict[str, str]) -> None:
    """Inherited by Python test/replay subprocesses; owner sockets are fixture-only."""
    guard = scratch / "python-guard"
    guard.mkdir()
    (guard / "sitecustomize.py").write_text(
        "import runpy\nrunpy.run_path("
        + repr(str(candidate / "scripts/quality_network.py"))
        + ")\n"
    )
    environment["PYTHONPATH"] = str(guard) + os.pathsep + str(candidate / "tests")
    environment["PYTEST_ADDOPTS"] = "-p quality_isolation"
