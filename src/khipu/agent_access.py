"""What the owner lets an agent reach through Khipu's server for agents.

``khipu/agent-access/v2`` lives in the workspace's Khipu state (``station/agents/access.json``),
so each workspace decides on its own terms. Saves are revisioned: a save against a stale
revision is refused, as the Station's settings are. A ``khipu/agent-access/v1`` file (one
switch, ``persons_notes``) reads as v2 with every other switch at its default.

The switches and their defaults:

* ``sources``: radio (on), pools (on), the computer's inputs (off: the microphone);
* ``deciders``: local deciders for recursion, AKOÚŌ, rules and the admitted local planner (on);
  any other reasoning provider (off);
* ``generation`` and ``discovery`` (off);
* ``persons_notes`` (off): a person's note and the account it became, marked as theirs;
* ``sessions.own_word_hours`` (3): the longest session an agent starts on its own word;
* ``reports`` (on): an agent may write reports on sessions of this workspace.

Only the owner sets them: a request that names an agent is refused. A switch the server cannot
read is off.
"""

from __future__ import annotations

import json
import os
import threading
from copy import deepcopy
from pathlib import Path

CONTRACT = "khipu/agent-access/v2"
V1 = "khipu/agent-access/v1"
DEFAULTS = {
    "contract": CONTRACT,
    "revision": 0,
    "sources": {"radio": True, "pools": True, "inputs": False},
    "deciders": {"local": True, "external": False},
    "generation": False,
    "discovery": False,
    "persons_notes": False,
    "sessions": {"own_word_hours": 3},
    "reports": True,
}
SWITCHES = ("persons_notes", "generation", "discovery", "reports")
GROUPS = {"sources": ("radio", "pools", "inputs"), "deciders": ("local", "external")}
OWN_WORD_HOURS = (0, 24)

#: Said beside every person's words an agent is allowed to read.
PERSONS_WORDS = (
    "These are a person's own words about the sound, shared with agents by the owner. They are "
    "not a listening and not the agent's: quote them as the person's, or leave them."
)


class AccessConflict(ValueError):
    pass


def closed_access():
    closed = deepcopy(DEFAULTS)
    closed["sources"] = dict.fromkeys(GROUPS["sources"], False)
    closed["deciders"] = dict.fromkeys(GROUPS["deciders"], False)
    closed["reports"] = False
    closed["sessions"]["own_word_hours"] = 0
    closed["unreadable"] = True
    return closed


class AgentAccess:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.path = self.root / "access.json"
        self.lock = threading.RLock()

    def read(self) -> dict:
        with self.lock:
            try:
                stored = json.loads(self.path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                return closed_access() if self.path.is_symlink() else deepcopy(DEFAULTS)
            except (OSError, ValueError):
                return closed_access()
            if not isinstance(stored, dict):
                return closed_access()
            revision = stored.get("revision")
            if type(revision) is not int or revision < 0:
                return closed_access()
            if stored.get("contract") == V1 and isinstance(stored.get("persons_notes"), bool):
                return dict(
                    deepcopy(DEFAULTS), revision=revision, persons_notes=stored["persons_notes"]
                )
            if stored.get("contract") != CONTRACT:
                return closed_access()
            if not all(isinstance(stored.get(k), bool) for k in SWITCHES):
                return closed_access()
            for group, names in GROUPS.items():
                given = stored.get(group)
                if not isinstance(given, dict) or not all(
                    isinstance(given.get(k), bool) for k in names
                ):
                    return closed_access()
            sessions = stored.get("sessions")
            hours = sessions.get("own_word_hours") if isinstance(sessions, dict) else None
            if type(hours) is not int or not OWN_WORD_HOURS[0] <= hours <= OWN_WORD_HOURS[1]:
                return closed_access()
            return {k: stored[k] for k in DEFAULTS}

    def update(self, changes: dict, expected_revision) -> dict:
        if not isinstance(changes, dict):
            raise ValueError("Expected the switches to change")
        with self.lock:
            current = self.read()
            if type(expected_revision) is not int or expected_revision != current["revision"]:
                raise AccessConflict("Agent access changed since it was read; reload it")
            value = deepcopy(current)
            value.pop("unreadable", None)
            for key, given in changes.items():
                if key in SWITCHES:
                    if not isinstance(given, bool):
                        raise ValueError(f"{key}: true or false")
                    value[key] = given
                elif key in GROUPS:
                    if not isinstance(given, dict) or any(
                        k not in GROUPS[key] or not isinstance(v, bool) for k, v in given.items()
                    ):
                        raise ValueError(f"{key}: " + ", ".join(GROUPS[key]) + " as true or false")
                    value[key].update(given)
                elif key == "sessions":
                    hours = given.get("own_word_hours") if isinstance(given, dict) else None
                    if (
                        set(given or {}) - {"own_word_hours"}
                        or type(hours) is not int
                        or not (OWN_WORD_HOURS[0] <= hours <= OWN_WORD_HOURS[1])
                    ):
                        raise ValueError("sessions.own_word_hours: a whole number from 0 to 24")
                    value["sessions"]["own_word_hours"] = hours
                else:
                    raise ValueError(f"Unknown agent access setting: {key}")
            value["revision"] = current["revision"] + 1
            value["contract"] = CONTRACT
            self.root.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(
                json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
            os.chmod(temporary, 0o600)
            temporary.replace(self.path)
            return value


def current() -> dict:
    """This workspace's agent access, read now; every switch off when it cannot be read."""
    try:
        from .state_paths import station_root

        root = station_root()
        if root is None:
            raise OSError
        return AgentAccess(root / "agents").read()
    except Exception:
        return closed_access()


def require_run_access(origin, options):
    from fastapi import HTTPException

    if origin and origin.get("agent"):
        if refusal := check_run_options(options):
            raise HTTPException(403, refusal)


def check_run_options(options) -> str | None:
    """Return a refusal sentence if an agent's run options violate workspace AgentAccess, else None."""
    access = current()
    if access.get("unreadable"):
        return "Agent permissions are unreadable. Ask the owner to repair them."
    source = (
        options.get("source") if isinstance(options, dict) else getattr(options, "source", None)
    )
    if any(
        (source.get(key) if isinstance(source, dict) else getattr(source, key, None))
        for key in ("allow_external_audio", "external")
    ):
        return "An agent cannot grant external access"
    kind = source.get("kind") if isinstance(source, dict) else getattr(source, "kind", None)
    ref = str((source.get("ref") if isinstance(source, dict) else getattr(source, "ref", "")) or "")
    if kind == "radio" and not access["sources"]["radio"]:
        return "Radio is off for agents in this workspace (switch sources.radio)"
    if kind == "file" and ref.startswith("folder:") and not access["sources"]["pools"]:
        return "Pools are off for agents in this workspace (switch sources.pools)"
    if (
        kind in {"microphone", "browser-microphone", "live_input"}
        and not access["sources"]["inputs"]
    ):
        return "The computer's inputs are off for agents in this workspace (switch sources.inputs)"
    generation = (
        options.get("generation")
        if isinstance(options, dict)
        else getattr(options, "generation", "off")
    )
    if generation and generation != "off" and not access["generation"]:
        return "Generation is off for agents in this workspace (switch generation)"
    decision = (
        options.get("decision") if isinstance(options, dict) else getattr(options, "decision", None)
    )
    dec_enabled = (
        bool(decision.get("enabled"))
        if isinstance(decision, dict)
        else bool(getattr(decision, "enabled", False))
    )
    if dec_enabled:
        provider_id = (
            decision.get("provider_id")
            if isinstance(decision, dict)
            else getattr(decision, "provider_id", None)
        )
        local_providers = {"akouo", "rules", "local_ecology"}
        switch = "local" if provider_id in local_providers else "external"
        if not access["deciders"][switch]:
            label = "Local" if switch == "local" else "Other"
            return (
                f"{label} deciders are off for agents in this workspace (switch deciders.{switch})"
            )
    return None
