#!/usr/bin/env python3
"""One definition per selector (DESIGN.md §11, design plan U4).

In one context, meaning the same chain of at-rules and cascade layers, across the stylesheets
that load into one page, a selector may have one rule of its own, and no property may be set for
it by two different rules. A shared group (`.a, .b { … }`) is allowed where it sets nothing the
selector's own rule sets. A rule split in two, or a later rule quietly overriding an earlier one,
is how a stylesheet drifts. Exits 1 on either.

usage: python3 scripts/check_css.py [--list]
"""

from __future__ import annotations

import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "web" / "src"
# Stylesheets that load into the same page are checked together; the public artifact is its own.
DOCUMENTS = {
    "app": [
        "tokens.css",
        "style.css",
        "harness.css",
        "observatory.css",
        "evidence.css",
        "research.css",
        "train/train.css",
        "station/station.css",
        "remote/remote.css",
    ],
    "artifact": ["tokens.css", "artifact.css"],
}


def split_selectors(head: str) -> list[str]:
    """A selector list split on its top-level commas, not those inside :where() or :not()."""
    parts, depth, current = [], 0, ""
    for char in head:
        depth += (char in "([") - (char in ")]")
        if char == "," and depth == 0:
            parts.append(current.strip())
            current = ""
        else:
            current += char
    return [part for part in parts + [current.strip()] if part]


def rules(text: str):
    """(context, selectors, properties) for every style rule, context being its at-rule chain."""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    stack: list[str] = []
    buffer = ""
    body = ""
    for char in text:
        if char == "{":
            head = " ".join(buffer.split())
            buffer = body = ""
            stack.append(head)
        elif char == "}":
            if stack:
                head = stack.pop()
                if not head.startswith("@"):
                    context = " > ".join(h for h in stack if h.startswith("@"))
                    names = {
                        d.split(":", 1)[0].strip()
                        for d in (body + ";" + buffer).split(";")
                        if ":" in d
                    }
                    yield context, split_selectors(head), names
            buffer = body = ""
        elif char == ";":
            if stack and not stack[-1].startswith("@"):
                body += buffer + ";"
            buffer = ""
        else:
            buffer += char


def duplicates() -> dict[tuple[str, str], str]:
    found: dict[tuple[str, str], str] = {}
    for sheets in DOCUMENTS.values():
        own: dict[tuple[str, str], list[str]] = defaultdict(list)
        setters: dict[tuple[str, str, str], list[str]] = defaultdict(list)
        for name in sheets:
            for context, selectors, names in rules((ROOT / name).read_text()):
                for selector in selectors:
                    if len(selectors) == 1:
                        own[(context, selector)].append(name)
                    for prop in names:
                        setters[(context, selector, prop)].append(name)
        for (context, selector), files in own.items():
            if len(files) > 1:
                found[(context, selector)] = (
                    f"{len(files)} rules of its own ({', '.join(sorted(set(files)))})"
                )
        for (context, selector, prop), files in setters.items():
            if len(files) > 1 and (context, selector) not in found:
                found[(context, selector)] = (
                    f"{prop} set by {len(files)} rules ({', '.join(sorted(set(files)))})"
                )
    return found


def main() -> int:
    found = duplicates()
    if "--list" in sys.argv or found:
        for (context, selector), why in sorted(found.items(), key=lambda x: x[1]):
            where = f" in {context}" if context else ""
            print(f"{selector}{where}: {why}")
    if found:
        print(f"{len(found)} selectors are defined more than once", file=sys.stderr)
        return 1
    print("Every selector is defined once in its context.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
