"""Generation-bound owner admission for workspace mode."""

from __future__ import annotations

import hashlib
import json
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

from fastapi import HTTPException

from .owners import NoRedirect

_lock = threading.Lock()
_expected: dict[str, tuple[str, str, str, str]] = {}
_workspace = None
_identity_cache: dict[tuple[str, str, str, str], tuple[float, dict[str, str]]] = {}
_IDENTITY_TTL_SECONDS = 2.0


#: Owners that hold no workspace data and therefore have no workspace binding to
#: prove (finding P1-03).
#:
#: oída, GERM and Akousmata each hold listening data belonging to one workspace,
#: so before Khipu sends them work it requires them to say which workspace
#: and generation they are serving. That check is what stops work reaching a
#: stale or wrong owner.
#:
#: Cosmoaudition is not that kind of owner. It publishes planetary observations
#: that are identical for every workspace — an emissions inventory does not belong
#: to a workspace — and it serves its own `cosmo/signal-catalog` contract rather
#: than `centaur/owner-identity/v1`.
#:
#: Requiring a binding from it was not a safety measure but a category error, and
#: it had a concrete cost: every read of /api/signals raised 503 before it was
#: sent, so modulation reported the observation source unavailable and thirty
#: destinations had nothing to read. Telar was refusing to ask a question it
#: was perfectly able to ask.
#:
#: Nothing else is relaxed. These owners still go through checked_origin, are
#: still loopback-only, and are still read-only from Khipu's side.
WORKSPACE_INDEPENDENT_OWNERS = frozenset({"cosmoaudition"})


def _fingerprint(owner, context, *roots) -> str:
    return hashlib.sha256(
        json.dumps(
            [owner, context.id, context.generation, *map(str, roots)], separators=(",", ":")
        ).encode()
    ).hexdigest()


def germ_binding(context) -> str:
    """Bind local handoffs to the same output root as GERM's owner identity."""
    if not context.id or not context.generation or context.generation == "pending":
        raise HTTPException(409, "A verified workspace generation is required")
    return _fingerprint("germ", context, context.paths["germ"].resolve())


def configure(origins: dict[str, str], context) -> None:
    global _expected, _workspace
    workspace_id = context.id if context else None
    generation = context.generation if context else None
    fingerprints = {}
    if context and generation != "pending":
        fingerprints = {
            "akousmata": _fingerprint("akousmata", context, context.paths["akousmata"]),
            "germ": germ_binding(context),
            "oida": _fingerprint(
                "oida",
                context,
                context.paths["oida"],
                context.paths["oida_audio"],
                context.trial_root,
                context.paths["akousmata"],
            ),
        }
    with _lock:
        _workspace = context
        _identity_cache.clear()
        _expected = (
            {
                origin.rstrip("/"): (owner, workspace_id, generation, fingerprints.get(owner, ""))
                for owner, origin in origins.items()
                if owner not in WORKSPACE_INDEPENDENT_OWNERS
            }
            if workspace_id and generation and generation != "pending"
            else {}
        )


def workspace_ready() -> bool:
    with _lock:
        context = _workspace
    if context is None:
        return True
    try:
        with (context.root.parent / "active.json").open("rb") as handle:
            value = json.loads(handle.read(16385))
        return (
            isinstance(value, dict)
            and value.get("id") == context.id
            and value.get("generation") == context.generation
        )
    except (OSError, ValueError):
        return False


def owner_name(origin: str) -> str:
    """The owner bound to an origin, or the origin's host and port when none is."""
    with _lock:
        expected = _expected.get(origin.rstrip("/"))
    return expected[0] if expected else origin.rstrip("/").rsplit("/", 1)[-1]


def admission_headers(origin: str, path: str) -> dict[str, str]:
    with _lock:
        expected = _expected.get(origin.rstrip("/"))
    if not expected:
        return {}
    if not workspace_ready():
        with _lock:
            _identity_cache.clear()
        raise HTTPException(409, "Workspace activation is not verified; owner work is closed")
    owner, workspace_id, generation, expected_binding = expected
    cache_key = (origin.rstrip("/"), workspace_id, generation, expected_binding)
    now = time.monotonic()
    with _lock:
        cached = _identity_cache.get(cache_key)
        if cached is not None and now - cached[0] < _IDENTITY_TTL_SECONDS:
            return dict(cached[1])
    try:
        request = Request(origin.rstrip("/") + "/owner/identity", method="GET")
        with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=2) as response:
            raw = response.read(16385)
        if len(raw) > 16384:
            raise ValueError("identity response too large")
        value = json.loads(raw)
    except (HTTPError, URLError, OSError, ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(503, "Owner identity is unavailable; workspace work is closed") from exc
    if (
        not isinstance(value, dict)
        or value.get("contract") != "centaur/owner-identity/v1"
        or value.get("owner") != owner
        or value.get("workspace_id") != workspace_id
        or value.get("generation") != generation
    ):
        raise HTTPException(
            409, "Owner workspace binding does not match the active Khipu generation"
        )
    token = value.get("binding")
    if token != expected_binding:
        raise HTTPException(409, "Owner did not provide a valid workspace binding")
    from .compatibility import workspace_headers

    headers = workspace_headers(workspace_id, generation, token)
    with _lock:
        _identity_cache[cache_key] = (time.monotonic(), dict(headers))
    return headers
