"""What Khipu shares with the Listening Station.

``telar/station-settings/v1`` lives in the workspace's Khipu state
(``station/feed/settings.json``), so each workspace shares or not on its own
terms. Sharing is off by default. Saves are revisioned: a save against a stale
revision is refused, as the routing settings are.

Pairing is retired: the Station routes follow Khipu's own peer rule. The
contract keeps its ``clients`` field, which is read, ignored and written empty,
so a file from before the change still loads and its token hash is dropped on
the next save.
"""

from __future__ import annotations

import json
import os
import threading
from copy import deepcopy
from pathlib import Path

from .operations import now

CONTRACT = "telar/station-settings/v1"
STREAMS = (
    "signal",
    "listening",
    "processing",
    "reasoning",
    "routing",
    "memory",
    "graph",
    "sounding",
    "program",
    "swarm",
    "modulation",
    "transport",
)
CONTENT = (
    "record_summaries",
    "tags",
    "source_labels",
    "decision_reasons",
    "program_names",
    "sound_titles",
    "persons_notes",
    "reports",
)
AUDIO = ("generated", "input_excerpts", "research_samples")
AUDIENCES = ("local",)

DEFAULTS = {
    "contract": CONTRACT,
    "revision": 0,
    "enabled": False,
    "audience": "local",
    "streams": {name: True for name in STREAMS},
    "content": {
        "record_summaries": True,
        "tags": True,
        "source_labels": True,
        "decision_reasons": True,
        "program_names": False,
        "sound_titles": True,
        # A person's own account of a sound (the note of an arrival becomes one). Shared, with
        # record summaries, unless the owner turns it off (eme, 30 November 2026).
        "persons_notes": True,
        # The final reports written on a listening session; a person's report also needs
        # persons_notes.
        "reports": True,
    },
    "audio": {"generated": False, "input_excerpts": False, "research_samples": False},
    "pacing": {"projector_active_seconds": 2, "projector_idle_seconds": 5},
    "clients": [],
}

UNAVAILABLE = {
    "editorial": "A live editorial audience would need exact-content approval event by event, which cannot be given. Editorial publications are exports instead: one session's exact projection under an approved decision.",
    "public": "A public audience carries no listening text and no audio under current contracts. Not implemented.",
    "radio_audio": "Radio is captured temporary-only and its audio deleted after listening, unless the capture manifest opts a station in to research samples: those are Oída's, local only, expire, and are never packaged.",
}


class SettingsConflict(ValueError):
    pass


class StationSettings:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.path = self.root / "settings.json"
        self.lock = threading.RLock()

    def read(self) -> dict:
        with self.lock:
            try:
                stored = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                stored = {}
            value = deepcopy(DEFAULTS)
            if isinstance(stored, dict) and stored.get("contract") == CONTRACT:
                for key in ("revision", "enabled", "audience"):
                    if key in stored:
                        value[key] = stored[key]
                for group in ("streams", "content", "audio", "pacing"):
                    if isinstance(stored.get(group), dict):
                        value[group].update(
                            {k: v for k, v in stored[group].items() if k in value[group]}
                        )
            return value

    def public(self) -> dict:
        """Settings for the owner UI."""
        value = self.read()
        value["unavailable"] = UNAVAILABLE
        return value

    def _write(self, value: dict) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.chmod(temporary, 0o600)
        temporary.replace(self.path)

    def update(self, changes: dict, expected_revision: int) -> dict:
        if not isinstance(changes, dict):
            raise ValueError("Expected a settings object")
        with self.lock:
            current = self.read()
            if type(expected_revision) is not int or expected_revision != current["revision"]:
                raise SettingsConflict("Station settings changed since they were read; reload them")
            value = deepcopy(current)
            if "enabled" in changes:
                if not isinstance(changes["enabled"], bool):
                    raise ValueError("enabled must be true or false")
                value["enabled"] = changes["enabled"]
            if "audience" in changes and changes["audience"] not in AUDIENCES:
                raise ValueError(f"Audience {changes['audience']!r} is not available")
            for group, names in (("streams", STREAMS), ("content", CONTENT), ("audio", AUDIO)):
                given = changes.get(group)
                if given is None:
                    continue
                if not isinstance(given, dict) or any(
                    k not in names or not isinstance(v, bool) for k, v in given.items()
                ):
                    raise ValueError(f"Unknown or non-boolean {group} setting")
                value[group].update(given)
            pacing = changes.get("pacing")
            if pacing is not None:
                if not isinstance(pacing, dict):
                    raise ValueError("pacing must be an object")
                for key, low, high in (
                    ("projector_active_seconds", 1, 60),
                    ("projector_idle_seconds", 5, 600),
                ):
                    if key in pacing:
                        if type(pacing[key]) is not int or not low <= pacing[key] <= high:
                            raise ValueError(f"{key} must be an integer from {low} to {high}")
                        value["pacing"][key] = pacing[key]
            value["revision"] = current["revision"] + 1
            value["updated_at"] = now()
            self._write(value)
            return value
