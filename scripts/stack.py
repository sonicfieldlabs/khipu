#!/usr/bin/env python3
"""Supervise one workspace-bound local development stack."""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time
import tomllib
import urllib.error
import urllib.request
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
from khipu.adoption import adopt  # noqa: E402
from khipu.build_identity import aggregate, input_manifest, verify_assets  # noqa: E402
from khipu.compatibility import environment_value  # noqa: E402
from khipu.owners import NoRedirect  # noqa: E402
from khipu.workspace import WorkspaceRegistry, _atomic_json  # noqa: E402

# What each owner implements. Oída's are its --profile choices; GERM's are the
# keys of its provider registry. Kept here so a bad value fails in the launcher
# with the list, rather than inside an owner that has already started.
# Only explicit configuration may enable specialist models or cross-owner processing.
ANALYSIS_CONFIG = {
    "specialists": ("oida", "OIDA_SPECIALISTS_CONFIG"),
    "speech": ("oida", "OIDA_SPEECH_CONFIG"),
    "deep": ("oida", "OIDA_DEEP_CONFIG"),
    "judges": ("oida", "OIDA_JUDGES_CONFIG"),
    "processing": ("germ", "GERM_PROCESSING_CONFIG"),
    "embeddings": ("oida akousmata", "AKOUSMATA_EMBEDDINGS_CONFIG"),
}
RESOURCE_LIMITS = {
    "model_budget_mib": ("LISTENINGSTACK_MODEL_BUDGET_MIB", 1),
    "model_ttl_seconds": ("LISTENINGSTACK_MODEL_TTL_SECONDS", 0),
    "heavy_residents": ("LISTENINGSTACK_HEAVY_RESIDENTS", 1),
}
OIDA_PROFILES = {"stub", "mac-mps", "cuda-server"}
STARTUP_SECONDS = 25
# Supported FFmpeg kegs, newest first. torchcodec 0.10 links against 4 to 8.
FFMPEG_FALLBACK_LIBS = (
    "/opt/homebrew/opt/ffmpeg@8/lib",
    "/opt/homebrew/opt/ffmpeg@7/lib",
    "/usr/local/opt/ffmpeg@8/lib",
    "/usr/local/opt/ffmpeg@7/lib",
)
GERM_PROVIDERS = {
    "mock",
    "research",
    "ace_step",
    "synthesis",
    "stable_audio_python",
    "stable_audio_mlx",
    "stability_api",
}


def load_config(path: Path) -> dict:
    value = tomllib.loads(path.read_text(encoding="utf-8"))

    def adopt(table: dict, canonical: str, legacies: tuple[str, ...], label: str = "") -> None:
        # Khipu was Telar and, before it, the Station: the former keys stay readable,
        # and two spellings with different values are refused.
        for legacy in legacies:
            if legacy not in table:
                continue
            if canonical in table and table[canonical] != table[legacy]:
                raise ValueError(f"{label}{canonical} conflicts with legacy {label}{legacy}")
            table[canonical] = table.pop(legacy)

    adopt(value, "khipu_checkout", ("telar_checkout", "station_checkout"))
    adopt(value, "khipu_python", ("telar_python", "station_python"))
    ports = value.get("ports", {})
    adopt(ports, "khipu", ("telar", "station"), "ports.")
    # Keep an optional planner's configuration on disk. When off, its interpreter,
    # model volume, manifest and port are not prerequisites for local listening.
    planner_enabled = value.get("planner_enabled", "planning_config" in value)
    if type(planner_enabled) is not bool:
        raise ValueError("planner_enabled must be a boolean")
    if planner_enabled and "planning_config" not in value:
        raise ValueError("planner_enabled needs planning_config")
    if value.get("planner_enabled") is False:
        for key in ("planning_config", "planner_python", "planner_checkout"):
            value.pop(key, None)
        ports.pop("planner", None)
    required = [
        "operator_root",
        "trial_root",
        "khipu_checkout",
        "oida_checkout",
        "germ_checkout",
        "akousmata_checkout",
        "python",
    ]
    for key in required:
        candidate = Path(str(value.get(key, ""))).expanduser()
        if not candidate.is_absolute():
            raise ValueError(f"{key} must be an absolute path")
        if key == "python":
            if not candidate.is_file():
                raise ValueError("python must be an existing absolute file")
            value[key] = str(candidate.absolute())
        else:
            value[key] = str(candidate.resolve())
    for key in (
        "khipu_python",
        "oida_python",
        "germ_python",
        "akousmata_python",
        "planner_python",
        "jev_python",
    ):
        if key not in value:
            continue
        candidate = Path(str(value[key])).expanduser()
        if not candidate.is_absolute() or not candidate.is_file():
            raise ValueError(f"{key} must be an existing absolute file")
        # Resolving a virtual-environment interpreter symlink bypasses the venv.
        value[key] = str(candidate.absolute())
    # The planner's admission names the worker it evaluated by its path. When Oída runs from
    # another checkout (a candidate in a worktree), the planner is still served from the
    # checkout its admission names; absent, it is Oída's own.
    if "planner_checkout" in value:
        candidate = Path(str(value["planner_checkout"])).expanduser()
        if not candidate.is_absolute() or not candidate.is_dir():
            raise ValueError("planner_checkout must be an existing absolute directory")
        value["planner_checkout"] = str(candidate.resolve())
    if (
        "planner_checkout" in value or "planner_python" in value
    ) and "planning_config" not in value:
        raise ValueError("planner_checkout and planner_python need planning_config")
    for key in ("germ_ace_config", "germ_research_config", "planning_config"):
        if key in value:
            manifest = Path(str(value[key])).expanduser()
            if not manifest.is_absolute() or not manifest.is_file():
                raise ValueError(f"{key} must be an existing absolute file")
            value[key] = str(manifest.resolve())
    # The audio decision model (Qwen-Audio-3.1-Jev-Tiny) is optional: its own interpreter, its
    # checkpoint folder and its port come together, and Oída is told where it answers.
    jev = {"jev_python", "jev_checkpoint"} & set(value)
    if jev and jev != {"jev_python", "jev_checkpoint"}:
        raise ValueError("jev_python and jev_checkpoint are configured together")
    if "jev_checkpoint" in value:
        candidate = Path(str(value["jev_checkpoint"])).expanduser()
        if not candidate.is_absolute() or not candidate.is_dir():
            raise ValueError("jev_checkpoint must be an existing absolute directory")
        value["jev_checkpoint"] = str(candidate.resolve())
    # Delivered audio is kept beside the workspaces unless the operator names another folder.
    if "arrivals_root" in value:
        candidate = Path(str(value["arrivals_root"])).expanduser()
        if not candidate.is_absolute():
            raise ValueError("arrivals_root must be an absolute path")
        value["arrivals_root"] = str(candidate.resolve())
    if value.get("germ_research_profile", "general") not in {"general", "noncommercial_research"}:
        raise ValueError("germ_research_profile must be general or noncommercial_research")
    # The four supervised services are required. `cosmoaudition` is optional and
    # is the one entry that is *connected* rather than supervised: it holds no
    # workspace data and proves no workspace binding, so it starts and stops on
    # its own. Every port still has to be a distinct integer, so a typo fails
    # here rather than inside an owner.
    required_ports = {"khipu", "oida", "germ", "akousmata"}
    optional_ports = {"cosmoaudition", "planner", "jev"}
    unknown = set(ports) - required_ports - optional_ports
    if (
        not required_ports <= set(ports)
        or unknown
        or any(type(port) is not int or not 1 <= port <= 65535 for port in ports.values())
        or len(set(ports.values())) != len(ports)
    ):
        raise ValueError(
            "configure four distinct service ports (khipu, oida, germ, akousmata) "
            "and at most the optional cosmoaudition, planner and jev ports"
        )
    # The local planner (an admitted MLX language model behind Oída's authenticated
    # loopback gateway) is optional. Configured, it needs its port, and the port must
    # be the one its deployment manifest tells Oída to call.
    if ("jev_checkpoint" in value) != ("jev" in ports):
        raise ValueError("jev_python, jev_checkpoint and ports.jev are configured together")
    if ("planning_config" in value) != ("planner" in ports):
        raise ValueError("planning_config and ports.planner are configured together")
    if "planning_config" in value:
        manifest = json.loads(Path(value["planning_config"]).read_text(encoding="utf-8"))
        base_url = str(manifest.get("base_url", "http://127.0.0.1:5194/v1"))
        if base_url.rstrip("/") != f"http://127.0.0.1:{ports['planner']}/v1":
            raise ValueError("ports.planner must match the planning manifest's base_url")
    # The launcher used to admit only the stub profiles, which meant Khipu
    # could never run a model or make a sound through its own supervisor. It now
    # admits the profiles each owner actually implements and refuses anything
    # else, so a typo still fails here rather than at load time inside the owner.
    oida_profile = value.get("profiles", {}).get("oida", "stub")
    if oida_profile not in OIDA_PROFILES:
        raise ValueError(f"oida profile must be one of {sorted(OIDA_PROFILES)}")
    germ_profile = value.get("profiles", {}).get("germ", "mock")
    if germ_profile not in GERM_PROVIDERS:
        raise ValueError(f"germ profile must be one of {sorted(GERM_PROVIDERS)}")
    analysis = value.get("analysis", {})
    if not isinstance(analysis, dict) or set(analysis) - (
        set(ANALYSIS_CONFIG)
        | {"handoff", "acoustic_library", "deep_fixtures", "noncommercial_research"}
    ):
        raise ValueError("Unknown analysis setting")
    if analysis.get("deep_fixtures") and oida_profile != "stub":
        raise ValueError("Simulated deep listening requires the stub profile")
    for key, entry in analysis.items():
        if key not in ANALYSIS_CONFIG:
            if not isinstance(entry, bool):
                raise ValueError(f"analysis.{key} must be true or false")
            continue
        path = Path(str(entry)).expanduser()
        if not path.is_absolute() or not path.is_file() or path.stat().st_size > 8 * 1024**2:
            raise ValueError(f"analysis.{key} requires a bounded absolute manifest file")
        if not isinstance(json.loads(path.read_text(encoding="utf-8")), dict):
            raise ValueError(f"analysis.{key} requires a JSON object")
        analysis[key] = str(path.resolve())
    runtime = value.get("runtime", {})
    startup = runtime.get("oida_startup_timeout_seconds", STARTUP_SECONDS)
    if type(startup) is not int or not STARTUP_SECONDS <= startup <= 300:
        raise ValueError("runtime.oida_startup_timeout_seconds must be an integer from 25 to 300")
    for key, (_, minimum) in RESOURCE_LIMITS.items():
        if key in runtime and (type(runtime[key]) is not int or runtime[key] < minimum):
            raise ValueError(f"runtime.{key} must be an integer of at least {minimum}")
    for key in ("oida_prewarm", "allow_model_downloads"):
        if key in runtime and not isinstance(runtime[key], bool):
            raise ValueError(f"runtime.{key} must be true or false")
    if runtime.get("oida_resident", "single") not in {"single", "multi"}:
        raise ValueError('runtime.oida_resident must be "single" or "multi"')
    return value


def process_token(pid: int) -> str | None:
    try:
        return (
            subprocess.check_output(
                ["ps", "-o", "lstart=", "-p", str(pid)], text=True, timeout=2
            ).strip()
            or None
        )
    except (OSError, subprocess.SubprocessError):
        return None


def alive(receipt: dict) -> bool:
    pid = int(receipt.get("pid", 0))
    if pid <= 1 or process_token(pid) != receipt.get("start_token"):
        return False
    try:
        command = subprocess.check_output(
            ["ps", "-o", "command=", "-p", str(pid)], text=True, timeout=2
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return hashlib.sha256(command.strip().encode()).hexdigest() == receipt.get("command_identity")


def port_open(port: int) -> bool:
    with socket.socket() as sock:
        sock.settimeout(0.2)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def get_json(url: str, path: str, timeout: float = 1.5, limit: int = 65536) -> dict:
    request = urllib.request.Request(url + path, headers={"Accept": "application/json"})
    with urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect()).open(
        request, timeout=timeout
    ) as response:
        raw = response.read(limit + 1)
    if len(raw) > limit:
        raise RuntimeError(f"service response exceeded {limit} bytes")
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("service response must be a JSON object")
    return value


def planner_ready(url: str, manifest_path: str) -> bool:
    """The planner gateway answers its owner credential with the models it admitted."""
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    token = Path(manifest["token_file"]).read_text(encoding="utf-8").strip()
    request = urllib.request.Request(
        url + "/v1/models", headers={"Authorization": "Bearer " + token}
    )
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect()).open(
            request, timeout=1.5
        ) as response:
            value = json.loads(response.read(65537))
    except (OSError, ValueError, urllib.error.URLError):
        return False
    admitted = {entry["id"] for entry in manifest.get("models", [])}
    return isinstance(value, dict) and {m.get("id") for m in value.get("data", [])} == admitted


def post_json(url: str, path: str, workspace: dict, body: dict | None = None) -> dict:
    request = urllib.request.Request(
        url + path,
        data=json.dumps(body or {}).encode(),
        headers={
            "Content-Type": "application/json",
            "X-Khipu-Workspace": str(workspace["id"]),
            "X-Khipu-Generation": str(workspace["generation"]),
        },
        method="POST",
    )
    with urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect()).open(
        request, timeout=5
    ) as response:
        raw = response.read(65537)
    if len(raw) > 65536:
        raise RuntimeError("service response exceeded 65536 bytes")
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("service response must be a JSON object")
    return value


def decoder_binds(
    python: str, checkout: Path, library: str | None, *, timeout: float = 120
) -> bool:
    """Whether Oída's native decoder check passes in its interpreter with this FFmpeg folder named."""
    env = {key: os.environ[key] for key in ("PATH", "HOME", "TMPDIR") if key in os.environ}
    env.update(PYTHONDONTWRITEBYTECODE="1", HF_HUB_OFFLINE="1", OIDA_ALLOW_HF_HUB="0")
    if library:
        env.update(
            OIDA_FFMPEG_LIB_DIR=str(Path(library).resolve()),
            DYLD_FALLBACK_LIBRARY_PATH=str(library),
        )
    try:
        done = subprocess.run(
            [
                python,
                "-c",
                "import json; from oida import native_decoder as n; print(json.dumps(n.probe()))",
            ],
            cwd=checkout,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return json.loads(done.stdout.strip().splitlines()[-1]).get("status") == "supported"
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return False


def checkout_state(path: Path) -> dict:
    """The branch, commit and uncommitted state of one checkout, read from git."""

    def git(*args: str) -> str | None:
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            done = subprocess.run(
                ["git", "-C", str(path), *args],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if done.returncode == 0:
                return done.stdout
        return None

    commit = git("rev-parse", "HEAD")
    if commit is None:
        return {"path": str(path), "git": False}
    status = git("status", "--porcelain")
    return {
        "path": str(path),
        "git": True,
        "branch": (git("symbolic-ref", "--short", "-q", "HEAD") or "").strip() or None,
        "commit": commit.strip(),
        "dirty": None if status is None else bool(status.strip()),
    }


class Supervisor:
    def __init__(self, config: dict, config_path: Path | None = None):
        self.config = config
        self.config_path = config_path
        self.registry = WorkspaceRegistry(Path(config["operator_root"]), Path(config["trial_root"]))
        self.registry.ensure_defaults()
        self.runtime = Path(config["operator_root"]) / "runtime"
        self.receipts = self.runtime / "processes.json"

    def startup_seconds(self, owner: str) -> int:
        # Oída can hash multi-GB specialist checkpoints before serving /owner/identity.
        if owner == "oida":
            return self.config.get("runtime", {}).get(
                "oida_startup_timeout_seconds", STARTUP_SECONDS
            )
        return STARTUP_SECONDS

    def commands(self, slug: str, generation: str) -> list[tuple[str, list[str], Path, str]]:
        c, p = self.config, self.config["ports"]
        khipu_python = c.get("khipu_python", c["python"])
        origins = {
            "akousmata": f"http://127.0.0.1:{p['akousmata']}",
            "oida": f"http://127.0.0.1:{p['oida']}",
            "germ": f"http://127.0.0.1:{p['germ']}",
        }
        if p.get("cosmoaudition"):
            # Connected, deliberately not supervised as a workspace-bound owner.
            #
            # oída, GERM and Akousmata each prove a workspace binding at
            # /owner/identity before the supervisor accepts them, because each
            # holds listening data belonging to one workspace. Cosmoaudition holds
            # none: it publishes planetary observations that are the same for every
            # workspace, under its own cosmo/signal-catalog contract. Giving it a
            # workspace binding to satisfy the supervisor would model it as
            # something it is not, and would put a workspace identity on
            # observations that have nothing to do with one.
            #
            # So it is started and stopped on its own, and Khipu is told
            # where it is. An absent observation source stays a real, reportable
            # state rather than a startup failure.
            origins["cosmoaudition"] = f"http://127.0.0.1:{p['cosmoaudition']}"
        khipu = [
            khipu_python,
            "-m",
            "khipu.server",
            "--port",
            str(p["khipu"]),
            "--owner-controls",
            "--workspace",
            slug,
            "--workspace-root",
            c["operator_root"],
            "--trial-root",
            c["trial_root"],
            "--workspace-generation",
            generation,
        ]
        if c.get("arrivals_root"):
            khipu += ["--arrivals-root", c["arrivals_root"]]
        for origin in c.get("tailnet_origins", []):
            khipu.extend(["--tailnet-origin", origin])
        return [
            (
                "akousmata",
                [
                    c.get("akousmata_python", c["python"]),
                    "-m",
                    "uvicorn",
                    "akousmata_app.server:app",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(p["akousmata"]),
                ],
                Path(c["akousmata_checkout"]),
                origins["akousmata"],
            ),
            (
                "germ",
                [
                    c.get("germ_python", c["python"]),
                    "-m",
                    "uvicorn",
                    "server.main:app",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(p["germ"]),
                ],
                Path(c["germ_checkout"]),
                origins["germ"],
            ),
            *(
                [
                    (
                        "jev",
                        [
                            c["jev_python"],
                            "-I",
                            str(Path(c["oida_checkout"]) / "scripts" / "jev_worker.py"),
                            "--checkpoint",
                            c["jev_checkpoint"],
                            "--port",
                            str(p["jev"]),
                            *[
                                arg
                                for root in self.jev_roots(slug)
                                for arg in ("--allow-root", root)
                            ],
                        ],
                        Path(c["oida_checkout"]),
                        f"http://127.0.0.1:{p['jev']}",
                    )
                ]
                if c.get("jev_checkpoint")
                else []
            ),
            (
                "oida",
                [
                    c.get("oida_python", c["python"]),
                    "-m",
                    "oida.server",
                    "--profile",
                    c.get("profiles", {}).get("oida", "stub"),
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(p["oida"]),
                ],
                Path(c["oida_checkout"]),
                origins["oida"],
            ),
            *(
                [
                    (
                        "planner",
                        [
                            c.get("planner_python", c.get("oida_python", c["python"])),
                            "-m",
                            "uvicorn",
                            "oida.reasoning.local.gateway:create_app",
                            "--factory",
                            "--host",
                            "127.0.0.1",
                            "--port",
                            str(p["planner"]),
                        ],
                        Path(c.get("planner_checkout", c["oida_checkout"])),
                        f"http://127.0.0.1:{p['planner']}",
                    )
                ]
                if c.get("planning_config")
                else []
            ),
            ("khipu", khipu, Path(c["khipu_checkout"]), f"http://127.0.0.1:{p['khipu']}"),
        ]

    def jev_roots(self, slug: str | None = None) -> list[str]:
        """The folders the audio decision model may read: where Oída hears from."""
        c = self.config
        roots = [c["operator_root"], c["trial_root"], tempfile.gettempdir()]
        if c.get("arrivals_root"):
            roots.append(c["arrivals_root"])
        else:
            roots.append(str(Path(c["operator_root"]) / "arrivals"))
        if env_arrivals := os.environ.get("KHIPU_ARRIVALS_ROOT", "").strip():
            roots.append(env_arrivals)
        roots += [
            r for r in os.environ.get("KHIPU_FOLDER_ROOTS", "").split(os.pathsep) if r.strip()
        ]
        if slug:
            with contextlib.suppress(OSError, ValueError, RuntimeError):
                manifest = self.registry.load(slug)
                for ext in manifest.get("external_roots") or []:
                    raw = ext.get("path") if isinstance(ext, dict) else ext
                    if isinstance(raw, str) and raw.strip():
                        roots.append(raw.strip())
        default_audio = Path.home() / "Documents" / "oida" / "audio"
        if default_audio.is_dir():
            roots.append(str(default_audio))
        return [str(Path(r).resolve()) for r in dict.fromkeys(roots)]

    def ffmpeg_library(self) -> str | None:
        """The FFmpeg library folder to name for Oída, or None when its decoder binds without one.

        Oída's own decoder check is run in Oída's interpreter: first with nothing named, then
        with each installed keg. The first that decodes is the answer. Under the stub profile,
        and when nothing decodes, the first installed keg is named as before, so a failure is
        reported by Oída with its real reason.
        """
        if hasattr(self, "_ffmpeg_library"):
            return self._ffmpeg_library
        installed = [c for c in FFMPEG_FALLBACK_LIBS if Path(c).is_dir()]
        chosen = installed[0] if installed else None
        if self.config.get("profiles", {}).get("oida", "stub") != "stub":
            for candidate in (None, *installed):
                if decoder_binds(
                    self.config.get("oida_python", self.config["python"]),
                    Path(self.config["oida_checkout"]),
                    candidate,
                ):
                    chosen = candidate
                    break
        self._ffmpeg_library = chosen
        return chosen

    def environment(self, slug: str, generation: str, *, owner: str) -> dict[str, str]:
        if owner not in {"oida", "germ", "akousmata", "planner", "khipu", "jev"}:
            raise ValueError("Unknown child environment owner")
        context = self.registry.context(slug)
        # Inherit process essentials only. Unknown ambient variables (including
        # generic cloud/provider credentials and Python injection paths) stay out.
        base_names = {
            "PATH",
            "HOME",
            "USER",
            "LOGNAME",
            "LANG",
            "LC_ALL",
            "LC_CTYPE",
            "TMPDIR",
            "XDG_DATA_HOME",
            "XDG_CACHE_HOME",
            "SSL_CERT_FILE",
            "SSL_CERT_DIR",
        }
        env = {key: value for key, value in os.environ.items() if key in base_names}
        p = self.config["ports"]
        runtime = self.config.get("runtime", {})
        # Weights are loaded when a listening actually needs them, not at start.
        # A prewarmed Mac holds ~10 GB resident from the moment the stack comes
        # up, whether or not anything listens; lazily, the first request pays
        # the load and the rest are warm. ``resident`` stays "single" so a
        # second model evicts the first instead of sitting beside it.
        prewarm = "1" if runtime.get("oida_prewarm", False) else "0"
        resident = str(runtime.get("oida_resident", "single"))
        # Downloading a model is an operator decision, so the hub stays closed
        # unless the configuration opens it. Opening it does not download
        # anything by itself; it only stops the refusal.
        hub = bool(runtime.get("allow_model_downloads", False))
        # Oída prefers its Keychain store (written via `security -i` with read-back
        # verification) and falls back to these environment variables when a private
        # `[credentials]` block is configured outside every repository. Values are
        # never logged and never written into a workspace.
        credentials = self.config.get("credentials", {})
        # torchcodec decodes audio for the MOSS path, and which FFmpeg it binds depends on
        # the torchcodec in Oída's environment: before 0.17 it links FFmpeg 4-8 and needs a
        # keg named when Homebrew's own is 9; from 0.17 it binds 9 by itself, and naming the
        # 8 keg then makes Oída refuse every listening, because what decoded is not what was
        # declared. So the decoder is asked (see `ffmpeg_library`); an operator's
        # `[runtime] ffmpeg_lib_dir` is taken as given.
        ffmpeg_lib = runtime.get("ffmpeg_lib_dir")
        if ffmpeg_lib is None:
            ffmpeg_lib = self.ffmpeg_library()
        env.update(
            {
                "PYTHONUNBUFFERED": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
                "HF_HUB_OFFLINE": "0" if hub else "1",
                "OIDA_ALLOW_HF_HUB": "1" if hub else "0",
                "OIDA_MOSS_PREWARM": prewarm,
                "OIDA_MOSS_RESIDENT": resident,
                "AKOUSMATA_WATCHER": "0",
                "GERM_ACTIVE_PROVIDER": str(self.config.get("profiles", {}).get("germ", "mock")),
                "AKOUSMATA_PATH": str(context.paths["akousmata"]),
                "OIDA_DATA_DIR": str(context.paths["oida"]),
                "OIDA_AUDIO_DIR": str(context.paths["oida_audio"]),
                # Oída admits capture sources from this manifest. Generate it with
                # scripts/generate_capture_manifest.py; an absent file simply means
                # no configured sources, which Oída already handles.
                **(
                    {"OIDA_CAPTURE_SOURCES": str(context.paths["oida"] / "capture-sources.json")}
                    if (context.paths["oida"] / "capture-sources.json").is_file()
                    else {}
                ),
                "OIDA_TRIAL_DIR": str(context.trial_root),
                "GERM_OUTPUT_DIR": str(context.paths["germ"]),
                "GERM_ALLOWED_INPUT_ROOTS": ",".join(
                    [
                        str(context.paths["germ"]),
                        str(context.paths["oida_audio"]),
                        str(context.paths["akousmata"]),
                    ]
                ),
                "GERM_LIBRARY_AUDIO_ROOTS": str(context.paths["oida_audio"]),
                "KHIPU_STATION_ROOT": str(context.paths["station"]),
                "KHIPU_WORKSPACE_ID": context.id,
                "KHIPU_WORKSPACE_GENERATION": generation,
                "KHIPU_OWNER_OIDA": f"http://127.0.0.1:{p['oida']}",
                "KHIPU_OWNER_GERM": f"http://127.0.0.1:{p['germ']}",
                "KHIPU_OWNER_AKOUSMATA": f"http://127.0.0.1:{p['akousmata']}",
                # Finding P1-03. Khipu has always accepted a cosmoaudition
                # owner URL; the supervisor never set one, so modulation reported
                # the observation source unavailable and 30 destinations had
                # nothing to read. Configure `[ports] cosmoaudition` to connect
                # it; leave it out and nothing changes, because an absent
                # observation source is a real state and not an error.
                **(
                    {
                        "KHIPU_OWNER_COSMOAUDITION": f"http://127.0.0.1:{p['cosmoaudition']}",
                    }
                    if p.get("cosmoaudition")
                    else {}
                ),
                "GERM_OIDA_URL": f"http://127.0.0.1:{p['oida']}",
                # ACE-Step is admitted, not merely installed: GERM's provider reads
                # a hash-pinned admission file and re-verifies every listed artifact
                # on each run. The path is optional configuration - absent, GERM
                # reports ACE unprovisioned, which is a true state and not an error.
                **(
                    {"GERM_ACE_CONFIG": str(self.config["germ_ace_config"])}
                    if self.config.get("germ_ace_config")
                    else {}
                ),
                **{
                    "KHIPU_TRAIN_" + ("ROOT" if name == "data_root" else name.upper()): str(v)
                    for name, v in self.config.get("train", {}).items()
                    if name
                    in {
                        "data_root",
                        "volume_uuid",
                        "image",
                        "min_free_bytes",
                        "min_backing_free_bytes",
                        "min_owner_free_bytes",
                        "min_memory_bytes",
                    }
                },
                "KHIPU_CONFIG": str(self.config_path) if self.config_path else "",
                **(
                    {"GERM_RESEARCH_CONFIG": str(self.config["germ_research_config"])}
                    if self.config.get("germ_research_config")
                    else {}
                ),
                "GERM_RESEARCH_PROFILE": self.config.get("germ_research_profile", "general"),
                "KHIPU_LAUNCHER": str(REPO / "scripts/stack.py"),
                # Oída asks the audio decision model here for a route chosen from the audio.
                **(
                    {"OIDA_AUDIO_DECISIONS_URL": f"http://127.0.0.1:{self.config['ports']['jev']}"}
                    if self.config.get("jev_checkpoint")
                    else {}
                ),
                # Oída registers the admitted local planner (local_ecology) from this
                # manifest; the gateway reads the same file. Absent, nothing changes.
                **(
                    {"OIDA_LOCAL_REASONING_CONFIG": str(self.config["planning_config"])}
                    if self.config.get("planning_config")
                    else {}
                ),
            }
        )
        # Derive transitional owner aliases from the same canonical values.
        for key in tuple(env):
            if key == "KHIPU_STATION_ROOT" or key.startswith(("KHIPU_WORKSPACE_", "KHIPU_OWNER_")):
                env[key.replace("KHIPU_", "LISTENINGSTACK_", 1)] = env[key]
        if ffmpeg_lib:
            env["OIDA_FFMPEG_LIB_DIR"] = str(Path(ffmpeg_lib).resolve())
            existing = env.get("DYLD_FALLBACK_LIBRARY_PATH", "")
            env["DYLD_FALLBACK_LIBRARY_PATH"] = (
                f"{ffmpeg_lib}:{existing}" if existing else str(ffmpeg_lib)
            )
        # Keep managed workspace identity and owner origins consistent, but give
        # each child only the storage/runtime settings it consumes. The planner
        # has no workspace storage; its manifest belongs only to it and Oída.
        shared = base_names | {"PYTHONUNBUFFERED", "PYTHONDONTWRITEBYTECODE"}
        if owner not in {"planner", "jev"}:
            shared |= {
                key
                for key in env
                if key.startswith(
                    (
                        "KHIPU_WORKSPACE_",
                        "LISTENINGSTACK_WORKSPACE_",
                        "KHIPU_OWNER_",
                        "LISTENINGSTACK_OWNER_",
                    )
                )
            }
            shared |= {"AKOUSMATA_PATH", "KHIPU_STATION_ROOT", "LISTENINGSTACK_STATION_ROOT"}
        allowed = {
            "oida": {
                "OIDA_DATA_DIR",
                "OIDA_AUDIO_DIR",
                "OIDA_TRIAL_DIR",
                "OIDA_CAPTURE_SOURCES",
                "OIDA_LOCAL_REASONING_CONFIG",
                "OIDA_AUDIO_DECISIONS_URL",
                "OIDA_ALLOW_HF_HUB",
                "OIDA_MOSS_PREWARM",
                "OIDA_MOSS_RESIDENT",
                "HF_HUB_OFFLINE",
                "DYLD_FALLBACK_LIBRARY_PATH",
                "OIDA_FFMPEG_LIB_DIR",
            },
            "germ": {
                "GERM_OUTPUT_DIR",
                "GERM_ALLOWED_INPUT_ROOTS",
                "GERM_LIBRARY_AUDIO_ROOTS",
                "GERM_OIDA_URL",
                "GERM_ACE_CONFIG",
                "GERM_RESEARCH_CONFIG",
                "GERM_RESEARCH_PROFILE",
                "GERM_ACTIVE_PROVIDER",
                "HF_HUB_OFFLINE",
            },
            "akousmata": {"AKOUSMATA_WATCHER", "HF_HUB_OFFLINE"},
            "planner": {"OIDA_LOCAL_REASONING_CONFIG", "HF_HUB_OFFLINE"},
            # The audio decision model reads its checkpoint and audio only; it is never online.
            "jev": {"HF_HUB_OFFLINE"},
            "khipu": {
                "KHIPU_TRAIN_ROOT",
                "KHIPU_TRAIN_VOLUME_UUID",
                "KHIPU_TRAIN_IMAGE",
                "KHIPU_TRAIN_MIN_FREE_BYTES",
                "KHIPU_TRAIN_MIN_BACKING_FREE_BYTES",
                "KHIPU_TRAIN_MIN_OWNER_FREE_BYTES",
                "KHIPU_CONFIG",
                "KHIPU_LAUNCHER",
                "OIDA_AUDIO_DIR",
                "OIDA_TRIAL_DIR",
                "GERM_OUTPUT_DIR",
                "GERM_LIBRARY_AUDIO_ROOTS",
            },
        }[owner]
        env = {key: value for key, value in env.items() if key in shared | allowed}
        if owner == "khipu":
            # Extend the browser's normal restart watch by the same extra allowance.
            env["KHIPU_RESTART_WAIT_SECONDS"] = str(
                90 + self.startup_seconds("oida") - STARTUP_SECONDS
            )
        analysis = self.config.get("analysis", {})
        for key, (owners, variable) in ANALYSIS_CONFIG.items():
            if key in analysis and owner in owners.split():
                env[variable] = analysis[key]
        if owner in {"oida", "germ", "akousmata"}:
            for key, (variable, _) in RESOURCE_LIMITS.items():
                if key in runtime:
                    env[variable] = str(runtime[key])
        if owner == "oida" and analysis.get("deep_fixtures"):
            env["OIDA_DEEP_MOCK"] = "1"
        if owner == "oida" and analysis.get("noncommercial_research"):
            env["OIDA_RESEARCH_PROFILE"] = "noncommercial_research"
        if owner == "oida" and analysis.get("handoff"):
            env["OIDA_GERM_URL"] = f"http://127.0.0.1:{p['germ']}"
            env["OIDA_GERM_OUTPUT_ROOT"] = str(context.paths["germ"])
        if owner in {"oida", "akousmata"} and analysis.get("acoustic_library"):
            env["AKOUSMATA_ACOUSTIC_GERM_URL"] = f"http://127.0.0.1:{p['germ']}"
            env["AKOUSMATA_ACOUSTIC_AUDIO_ROOTS"] = os.pathsep.join(
                str(context.paths[name]) for name in ("germ", "oida_audio")
            )
        if owner == "jev":
            # Jev reads local checkpoints and audio only; keep it offline even when
            # allow_model_downloads is enabled for Oída or GERM.
            env["HF_HUB_OFFLINE"] = "1"
        ambient = {
            "oida": {
                "HF_HOME",
                "HF_HUB_CACHE",
                "TRANSFORMERS_CACHE",
                "OIDA_AUTH_TOKEN",
                "HMM_AUTH_TOKEN",
                "AEAR_AUTH_TOKEN",
                "OIDA_TRUSTED_HOSTS",
                "OIDA_MOSS_AUDIO_REPO",
                "OIDA_MOSS_INSTRUCT_MODEL",
                "OIDA_MOSS_THINKING_MODEL",
                "OIDA_MOSS_BACKUP_MODEL",
                "OIDA_MOSS_CHUNK_SECONDS",
                "OIDA_REQUIRE_MODEL",
                "OIDA_SGLANG_BASE_URL",
                "OIDA_SGLANG_THINKING_PROCESSOR",
                "PYTORCH_ENABLE_MPS_FALLBACK",
            },
            "germ": {
                "HF_HOME",
                "HF_HUB_CACHE",
                "TRANSFORMERS_CACHE",
                "GERM_DEFAULT_MODEL",
                "GERM_DEFAULT_DEVICE",
                "GERM_OFFICIAL_REPO_DIR",
                "GERM_MLX_REPO_DIR",
                "GERM_ALLOWED_MODEL_ROOTS",
                "GERM_MLX_DECODER",
                "GERM_PROVIDER_TIMEOUT_SECONDS",
                "GERM_WORKER_SHUTDOWN_SECONDS",
                "GERM_JOB_WORKERS",
                "GERM_STABILITY_API_URL",
                "GERM_STABILITY_POLL_SECONDS",
                "GERM_OIDA_TIMEOUT_SECONDS",
                "GERM_COSMOAUDITION_URL",
                "GERM_COSMOAUDITION_TIMEOUT_SECONDS",
                "GERM_COSMOAUDITION_MAX_RESPONSE_BYTES",
                "GERM_MASA_SIDECARS",
                "GERM_MAX_UPLOAD_MB",
                "GERM_MAX_IMAGE_MB",
                "GERM_LISTENER_MAX_AUDIO_MB",
                "GERM_LISTENER_MAX_DURATION_SECONDS",
                "GERM_ENABLE_CLOUD_VISION",
                "GERM_GEMINI_MODEL",
                "GERM_ALLOWED_HOSTS",
                "PYTORCH_ENABLE_MPS_FALLBACK",
                "STABILITY_API_KEY",
                "GEMINI_API_KEY",
                "GOOGLE_API_KEY",
            },
            "akousmata": {"AKOUSMATA_CLAP_CONFIG"},
            "planner": {"HF_HOME", "HF_HUB_CACHE"},
            "jev": set(),
            "khipu": {"KHIPU_FOLDER_ROOTS"},
        }[owner]
        if hub and owner in {"germ", "oida"}:
            ambient |= {"HF_TOKEN", "HUGGINGFACE_HUB_TOKEN"}
        env.update({key: value for key, value in os.environ.items() if key in ambient})
        if owner == "oida":
            for provider, value in credentials.items():
                if not isinstance(value, str) or not value.strip():
                    raise ValueError(f"credentials.{provider} must be a non-empty string")
                name = re.sub(r"[^A-Z0-9]+", "_", provider.upper()).strip("_")
                if not name:
                    raise ValueError("Credential provider must have a name")
                env[f"OIDA_REASONING_{name}_API_KEY"] = value.strip()
        return env

    def expected_binding(self, owner: str, slug: str, generation: str) -> str:
        context = self.registry.context(slug)
        roots = {
            "akousmata": [str(context.paths["akousmata"])],
            "germ": [str(context.paths["germ"])],
            "oida": [
                str(context.paths["oida"]),
                str(context.paths["oida_audio"]),
                str(context.trial_root),
                str(context.paths["akousmata"]),
            ],
        }[owner]
        return hashlib.sha256(
            json.dumps([owner, context.id, generation, *roots], separators=(",", ":")).encode()
        ).hexdigest()

    def checkouts(self) -> dict[str, Path]:
        """The checkout each supervised service runs from, as `commands` launches it."""
        c = self.config
        paths = {
            "akousmata": Path(c["akousmata_checkout"]),
            "germ": Path(c["germ_checkout"]),
            "oida": Path(c["oida_checkout"]),
        }
        if c["ports"].get("planner"):
            paths["planner"] = Path(c.get("planner_checkout", c["oida_checkout"]))
        if c["ports"].get("jev"):
            paths["jev"] = Path(c["oida_checkout"])
        paths["khipu"] = Path(c["khipu_checkout"])
        return paths

    def read_receipts(self) -> dict:
        try:
            return json.loads(self.receipts.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"processes": []}

    def status(self) -> dict:
        value = self.read_receipts()
        active = self.registry.active()
        bindings = {}
        if active and value.get("processes"):
            bindings = {
                name: self.expected_binding(name, active["slug"], active["generation"])
                for name in ("akousmata", "oida", "germ")
            }
        return {
            "contract": "centaur/stack-status/v1",
            "active": active,
            "expected_bindings": bindings,
            "pending": self.registry.pending(),
            "external_services": [
                {
                    "name": "cosmoaudition",
                    "management": "external",
                    "health": "not_observed",
                    "workspace_bound": False,
                    "restart_authority": False,
                }
            ]
            if self.config["ports"].get("cosmoaudition")
            else [],
            "processes": [
                {"name": item.get("name"), "pid": item.get("pid"), "owned_alive": alive(item)}
                for item in value.get("processes", [])
            ],
            "ingress": {
                "configured": bool(self.config.get("tailnet_origins")),
                "second_device_verified": False,
            },
            "drift": self.drift(),
        }

    def drift(self) -> dict:
        """What the running stack serves against its checkouts. A notice, never a gate."""
        checkout = Path(self.config["khipu_checkout"])
        notices: list[str] = []
        rows = [
            [
                path.relative_to(checkout / "src/khipu").as_posix(),
                hashlib.sha256(path.read_bytes()).hexdigest(),
            ]
            for path in sorted((checkout / "src/khipu").rglob("*.py"))
        ]
        source = (
            hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()
            if rows
            else None
        )
        locked: dict[str, str] = {}
        with contextlib.suppress(OSError, tomllib.TOMLDecodeError):
            lock = tomllib.loads((checkout / "uv.lock").read_text())
            locked = {p["name"]: p["version"] for p in lock.get("package", []) if "version" in p}
        running = None
        served = None
        with contextlib.suppress(OSError, ValueError, urllib.error.URLError):
            url = f"http://127.0.0.1:{self.config['ports']['khipu']}/runtime.json"
            with urllib.request.urlopen(url, timeout=1) as response:
                runtime = json.loads(response.read(65536))
                running = runtime.get("identity")
                served = runtime.get("served_artifact")
        if running and source and running.get("source_sha256") != source:
            notices.append("The running Khipu's source differs from the checkout: restart it.")
        for name, value in ((running or {}).get("distribution_versions") or {}).items():
            if name in locked and value and value != locked[name]:
                notices.append(
                    f"{name} {value} is running; uv.lock pins {locked[name]}: uv sync --locked, then restart."
                )
        for service in ("oida", "germ", "akousmata"):
            py = self.config.get(f"{service}_python")
            if not py or not Path(py).is_file():
                continue
            with contextlib.suppress(OSError, ValueError, subprocess.SubprocessError):
                probe = subprocess.check_output(
                    [
                        py,
                        "-c",
                        "import importlib.metadata as m, json; "
                        "pkgs = ['akousma', 'akousmata', 'akouo-contract']; "
                        "out = {}; "
                        "\nfor p in pkgs:\n"
                        "  try: out[p] = m.version(p)\n"
                        "  except m.PackageNotFoundError: pass\n"
                        "print(json.dumps(out))",
                    ],
                    text=True,
                    timeout=5,
                    stderr=subprocess.DEVNULL,
                )
                installed = json.loads(probe.strip() or "{}")
                for pkg, found_ver in installed.items():
                    expected_ver = locked.get(pkg)
                    if expected_ver and found_ver != expected_ver:
                        notices.append(
                            f"{service} venv has {pkg} {found_ver}, but Khipu pins {expected_ver}: sync {service}'s environment."
                        )
        build = None
        with contextlib.suppress(OSError, ValueError):
            build = json.loads((checkout / "dist/build-info.json").read_text())
        head = None
        with contextlib.suppress(OSError, subprocess.CalledProcessError):
            head = subprocess.check_output(
                ["git", "-C", str(checkout), "rev-parse", "HEAD"],
                text=True,
                stderr=subprocess.DEVNULL,
            ).strip()
        if build is None:
            notices.append("dist/ records no build commit: npm run build.")
        inputs = None
        with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
            inputs = aggregate(input_manifest(checkout))
        assets = verify_assets(checkout / "dist")
        if build is not None:
            if not inputs or not build.get("inputs_sha256"):
                notices.append("dist/ has no verifiable declared input identity: npm run build.")
            elif build["inputs_sha256"] != inputs:
                notices.append(
                    "dist/ declared inputs differ from this checkout: npm run build, then reload."
                )
            if assets["status"] != "verified":
                notices.append("dist/ asset bytes are not verified: npm run build.")
        if served:
            if served.get("status") != "verified":
                notices.append("Running server asset bytes are not verified: rebuild and restart.")
            elif inputs and served.get("inputs_sha256") != inputs:
                notices.append(
                    "Running server assets use other inputs: rebuild and restart, then reload."
                )
        launched = {
            item.get("name"): item.get("checkout")
            for item in self.read_receipts().get("processes", [])
            if alive(item)
        }
        checkouts = {}
        for name, path in self.checkouts().items():
            now = checkout_state(path)
            started = launched.get(name)
            checkouts[name] = {**now, "running_from": started}
            if now.get("dirty"):
                notices.append(
                    f"{name} checkout has uncommitted changes: what it runs is not a commit."
                )
            if started and started.get("commit") and now.get("commit") != started["commit"]:
                notices.append(
                    f"{name} started from {started['commit'][:7]}; its checkout is now at "
                    f"{(now.get('commit') or 'no commit')[:7]}: restart it to run the checkout."
                )
        return {
            "checkouts": checkouts,
            "checkout_source_sha256": source,
            "running_source_sha256": (running or {}).get("source_sha256"),
            "running_distributions": (running or {}).get("distribution_versions"),
            "build": build,
            "head": head,
            "checkout_inputs_sha256": inputs,
            "checkout_assets": assets,
            "served_artifact": served,
            "scope": "Checkout inputs, construction-time Python identity and current server disk assets are distinct; no browser-loaded or runtime qualification proof",
            "notices": notices,
        }

    def _start(self, slug: str, generation: str) -> list[dict]:
        started = []
        context = self.registry.context(slug)
        lease = self.registry.writer_lease(slug).acquire()
        assert lease.handle is not None
        try:
            for name, command, cwd, origin in self.commands(slug, generation):
                port = int(origin.rsplit(":", 1)[1])
                if port_open(port):
                    raise RuntimeError(f"{name} port {port} is already owned by another process")
                log_path = context.paths["runtime"] / f"{name}.log"
                log_path.parent.mkdir(parents=True, exist_ok=True)
                with log_path.open("ab", buffering=0) as log:
                    process = subprocess.Popen(
                        command,
                        cwd=cwd,
                        env=self.environment(slug, generation, owner=name),
                        stdin=subprocess.DEVNULL,
                        stdout=log,
                        stderr=log,
                        start_new_session=True,
                        pass_fds=(lease.handle.fileno(),),
                    )
                token = None
                for _ in range(20):
                    token = process_token(process.pid)
                    if token:
                        break
                    time.sleep(0.05)
                actual_command = subprocess.check_output(
                    ["ps", "-o", "command=", "-p", str(process.pid)], text=True
                ).strip()
                receipt = {
                    "name": name,
                    "pid": process.pid,
                    "start_token": token,
                    "command_identity": hashlib.sha256(actual_command.encode()).hexdigest(),
                    "origin": origin,
                    "checkout": checkout_state(cwd),
                }
                started.append(receipt)
                _atomic_json(
                    self.receipts,
                    {"workspace": context.id, "generation": generation, "processes": started},
                )
                deadline = time.monotonic() + self.startup_seconds(name)
                while time.monotonic() < deadline:
                    if process.poll() is not None:
                        raise RuntimeError(f"{name} exited during startup")
                    try:
                        if name == "jev":
                            # Holds no workspace data: it is ready when its model answers.
                            if (get_json(origin, "/health") or {}).get("ready") is True:
                                break
                            time.sleep(0.2)
                            continue
                        if name == "planner":
                            # Holds no workspace data and proves no binding: it answers
                            # its own owner credential with the admitted models.
                            if planner_ready(origin, self.config["planning_config"]):
                                break
                            time.sleep(0.2)
                            continue
                        identity = get_json(
                            origin, "/runtime.json" if name == "khipu" else "/owner/identity"
                        )
                        if name == "khipu":
                            ws = identity.get("workspace") or {}
                            if ws.get("id") == context.id and ws.get("generation") == generation:
                                break
                        elif (
                            identity.get("contract") == "centaur/owner-identity/v1"
                            and identity.get("owner") == name
                            and identity.get("workspace_id") == context.id
                            and identity.get("generation") == generation
                            and identity.get("binding")
                            == self.expected_binding(name, slug, generation)
                        ):
                            break
                    except (OSError, ValueError, RuntimeError, urllib.error.URLError):
                        pass
                    time.sleep(0.2)
                else:
                    raise RuntimeError(f"{name} did not prove its workspace binding")
            return started
        except Exception:
            self._stop_items(started)
            raise
        finally:
            # A failed cleanup may leave children alive. Never unlock their lease.
            lease.transfer_to_children()

    def start(self, slug: str | None = None) -> dict:
        with self.registry.switch_lease():
            return self._start_selected(slug)

    def _start_selected(self, slug: str | None = None) -> dict:
        active = self.registry.active()
        pending = self.registry.pending()
        slug = slug or (active and active.get("slug")) or (pending and pending.get("slug"))
        if not slug:
            slug = "testing"
        if self.registry.load(slug)["archived"]:
            raise ValueError("archived workspace cannot be opened")
        if any(item["owned_alive"] for item in self.status()["processes"]):
            raise RuntimeError("owned stack is already running")
        # Every restart invalidates tabs and requests from the previous process group.
        generation = uuid.uuid4().hex
        self._start(slug, generation)
        self.registry.publish_active(slug, generation=generation)
        return self.status()

    def _stop_items(self, items: list[dict]) -> None:
        for item in reversed(items):
            if not alive(item):
                continue
            pid = int(item["pid"])
            try:
                os.killpg(pid, signal.SIGTERM)
            except ProcessLookupError:
                continue
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline and process_token(pid):
                time.sleep(0.1)
            if process_token(pid) and alive(item):
                try:
                    os.killpg(pid, signal.SIGKILL)
                except ProcessLookupError:
                    continue
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and alive(item):
                    time.sleep(0.1)
            if alive(item):
                raise RuntimeError(
                    f"{item.get('name', 'owner')} did not terminate; receipts retained"
                )

    def stop(self) -> dict:
        with self.registry.switch_lease():
            return self._stop()

    def _stop(self) -> dict:
        value = self.read_receipts()
        self._stop_items(value.get("processes", []))
        _atomic_json(
            self.receipts,
            {
                "workspace": value.get("workspace"),
                "generation": value.get("generation"),
                "processes": [],
            },
        )
        return self.status()

    def switch(self, slug: str) -> dict:
        with self.registry.switch_lease():
            previous = self.registry.active()
            self.registry.request_switch(slug)
            # A routine switch is refused while Khipu reports active work.
            running = [p for p in self.status()["processes"] if p["owned_alive"]]
            if running:
                khipu = next(
                    (
                        p
                        for p in self.read_receipts().get("processes", [])
                        if p.get("name") == "khipu"
                    ),
                    None,
                )
                if khipu:
                    if not previous:
                        raise RuntimeError("running Khipu has no verified active binding")
                    post_json(khipu["origin"], "/api/owner/transport/pause", previous)
                    state = get_json(
                        khipu["origin"],
                        "/api/owner/monitoring/state",
                        timeout=5,
                        limit=8 * 1024 * 1024,
                    )
                    transport = get_json(
                        khipu["origin"],
                        "/api/owner/transport/state",
                        timeout=5,
                        limit=8 * 1024 * 1024,
                    )
                    collections = [
                        state.get(k, []) for k in ("runs", "programs", "paths", "swarms")
                    ]
                    collections.extend(
                        [
                            transport.get("actions", []),
                            transport.get("unresolved_occurrences", []),
                            state.get("captures", []),
                            state.get("probes", []),
                            state.get("unresolved", []),
                        ]
                    )
                    if (
                        transport.get("active", 0)
                        or transport.get("requests", 0)
                        # A reviewed historical run deliberately remains
                        # ``needs_review`` as an evidential outcome. Only the
                        # transport's unresolved action/occurrence views say
                        # whether it still blocks a workspace switch.
                        or transport.get("actions")
                        or transport.get("unresolved_occurrences")
                        or any(
                            any(
                                item.get("status")
                                in {
                                    "running",
                                    "paused",
                                    "pausing",
                                    "stopping",
                                    "capturing",
                                    "dispatching",
                                    "cancelling",
                                    "pending",
                                    "held",
                                }
                                for item in values
                                if isinstance(item, dict)
                            )
                            for values in collections
                            if isinstance(values, list)
                        )
                    ):
                        raise RuntimeError("workspace switch refused while work is unsettled")
                else:
                    raise RuntimeError(
                        "owner processes are alive without Khipu; stop and recover first"
                    )
                self._stop()
            generation = uuid.uuid4().hex
            try:
                self._start(slug, generation)
                self.registry.publish_active(slug, generation=generation)
            except Exception:
                # Keep the failure visible and restore the last verified workspace cleanly.
                if previous:
                    try:
                        self._stop()
                    except Exception:
                        pass
                    try:
                        self._start(str(previous["slug"]), str(previous["generation"]))
                    except Exception:
                        pass
                raise
            return self.status()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config",
        type=Path,
        default=Path(environment_value("KHIPU_CONFIG", default=str(REPO / "scripts/stack.toml"))),
    )
    sub = parser.add_subparsers(dest="command", required=True)
    start = sub.add_parser("start")
    start.add_argument("--workspace")
    sub.add_parser("stop")
    sub.add_parser("status")
    switch = sub.add_parser("switch")
    switch.add_argument("workspace")
    adoption = sub.add_parser("adopt")
    adoption.add_argument("--into", required=True)
    adoption.add_argument("--inventory", type=Path, required=True)
    mode = adoption.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    radios = sub.add_parser("radios")
    radios.add_argument("--workspace", required=True)
    radios.add_argument("--dry-run", action="store_true", required=True)
    args = parser.parse_args()
    config_path = args.config.expanduser().resolve()
    supervisor = Supervisor(load_config(config_path), config_path=config_path)
    try:
        if args.command == "start":
            result = supervisor.start(args.workspace)
        elif args.command == "stop":
            result = supervisor.stop()
        elif args.command == "status":
            result = supervisor.status()
        elif args.command == "switch":
            result = supervisor.switch(args.workspace)
        elif args.command == "adopt":
            result = adopt(supervisor.registry, args.into, args.inventory, apply=args.apply)
        else:
            result = {
                "contract": "centaur/radio-plan/v1",
                "workspace": supervisor.registry.load(args.workspace)["id"],
                "mode": "dry_run",
                "network": "disabled",
                "generated": False,
            }
    finally:
        if args.command == "switch":
            with contextlib.suppress(FileNotFoundError):
                (supervisor.registry.root / "runtime/restart-request.json").unlink()
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
