"""Bounded readers for Khipu's former environment and HTTP spellings.

Khipu was Telar (19-25 September 2026) and, before that, the Centaur Listening
Central. ``KHIPU_*`` and ``X-Khipu-*`` are canonical; the former spellings stay
readable, and two spellings with different values fail closed.
"""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from typing import Any

LEGACY_ENV_PREFIXES = ("TELAR_", "LISTENINGSTACK_")


class CompatibilityConflict(ValueError):
    """Canonical and legacy inputs were both supplied with different values."""


def _legacy_names(legacy: str | Sequence[str]) -> tuple[str, ...]:
    return (legacy,) if isinstance(legacy, str) else tuple(legacy)


def legacy_environment_names(canonical: str) -> tuple[str, ...]:
    """The former spellings of a ``KHIPU_*`` variable, most recent first."""
    if not canonical.startswith("KHIPU_"):
        raise ValueError(f"{canonical} is not a Khipu variable")
    suffix = canonical.removeprefix("KHIPU_")
    return tuple(prefix + suffix for prefix in LEGACY_ENV_PREFIXES)


def environment_value(
    canonical: str,
    legacy: str | Sequence[str] | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    default: str | None = None,
) -> str | None:
    values = os.environ if environ is None else environ
    names = legacy_environment_names(canonical) if legacy is None else _legacy_names(legacy)
    current = values.get(canonical)
    for name in names:
        former = values.get(name)
        if former is None:
            continue
        if current is None:
            current, canonical = former, name
        elif current != former:
            raise CompatibilityConflict(f"{canonical} conflicts with legacy {name}")
    return current if current is not None else default


def paired_header(
    headers: Mapping[str, Any], canonical: str, legacy: str | Sequence[str]
) -> str | None:
    def read(name: str):
        return headers.get(name) or headers.get(name.lower())

    current = read(canonical)
    for name in _legacy_names(legacy):
        former = read(name)
        if former is None:
            continue
        if current is None:
            current, canonical = former, name
        elif current != former:
            raise CompatibilityConflict(f"{canonical} conflicts with legacy {name}")
    return current


def workspace_header_values(headers: Mapping[str, Any]) -> tuple[str | None, str | None]:
    return (
        paired_header(headers, "X-Khipu-Workspace", ("X-Telar-Workspace", "X-Centaur-Workspace")),
        paired_header(
            headers, "X-Khipu-Generation", ("X-Telar-Generation", "X-Centaur-Generation")
        ),
    )


def workspace_headers(
    workspace_id: str,
    generation: str,
    binding: str | None = None,
    *,
    include_legacy: bool = True,
) -> dict[str, str]:
    result = {
        "X-Khipu-Workspace": workspace_id,
        "X-Khipu-Generation": generation,
    }
    if binding is not None:
        result["X-Khipu-Binding"] = binding
    if include_legacy:
        # The owners read the Centaur spelling; nothing outside Khipu read X-Telar-*.
        result.update(
            {
                "X-Centaur-Workspace": workspace_id,
                "X-Centaur-Generation": generation,
            }
        )
        if binding is not None:
            result["X-Centaur-Binding"] = binding
    return result
