"""How much of a run was spent waiting on its owners, and on which calls.

On 24 September a run's reasoning step took 14 s, of which the decision took 1.5; the rest
was GERM listing its whole library, twice. Nothing in the run said so. A run now keeps a
small profile of its owner calls: counts and wall time per owner and path shape, the
identity checks that precede every state-changing call, and the slowest calls. Paths are
reduced to their shape (identifiers become ``:id``), so the profile names no record.
"""

from __future__ import annotations

import re
import threading
import time
from contextvars import ContextVar

CONTRACT = "telar/owner-call-profile/v1"

_current: ContextVar[OwnerProfile | None] = ContextVar("khipu_owner_profile", default=None)

# An identifier holds a digit and is long: akm_<ULID>, conv_<hex>, a 64-hex key, a run id.
_ID = re.compile(r"^(?=.*\d)(?:[A-Za-z]+_[A-Za-z0-9]{10,}|[A-Za-z0-9_-]{16,})$")


def shape(path: str) -> str:
    path = path.split("?", 1)[0]
    return "/".join(":id" if _ID.match(part) else part for part in path.split("/"))[:120]


class OwnerProfile:
    def __init__(self):
        self.lock = threading.Lock()
        self.rows: dict[tuple[str, str], list[float]] = {}
        self.identity_ms = 0.0
        self.identity_count = 0
        self.slowest: list[tuple[float, str, str]] = []
        self.token = None

    def observe(self, owner: str, path: str, ms: float, identity_ms: float = 0.0) -> None:
        key = (owner, shape(path))
        with self.lock:
            row = self.rows.setdefault(key, [0, 0.0])
            row[0] += 1
            row[1] += ms
            if identity_ms:
                self.identity_count += 1
                self.identity_ms += identity_ms
            self.slowest.append((ms, owner, key[1]))
            self.slowest.sort(reverse=True)
            del self.slowest[5:]

    def summary(self) -> dict:
        with self.lock:
            rows = sorted(self.rows.items(), key=lambda item: -item[1][1])
            return {
                "contract": CONTRACT,
                "count": sum(row[0] for _, row in rows),
                "total_ms": round(sum(row[1] for _, row in rows)),
                "identity_checks": self.identity_count,
                "identity_ms": round(self.identity_ms),
                "by_path": [
                    {"owner": owner, "path": path, "count": row[0], "ms": round(row[1])}
                    for (owner, path), row in rows[:12]
                ],
                "slowest": [
                    {"owner": owner, "path": path, "ms": round(ms)}
                    for ms, owner, path in self.slowest
                ],
                "basis": "Khipu wall clock per owner request, including the identity check before it",
            }

    def end(self) -> dict:
        if self.token is not None:
            _current.reset(self.token)
            self.token = None
        return self.summary()


def begin() -> OwnerProfile:
    profile = OwnerProfile()
    profile.token = _current.set(profile)
    return profile


def observe(owner: str, path: str, started: float, identity_ms: float = 0.0) -> None:
    profile = _current.get()
    if profile is not None:
        profile.observe(owner, path, (time.perf_counter() - started) * 1000, identity_ms)
