#!/usr/bin/env python3
"""Check the private source snapshot without loading models or owner data."""

from __future__ import annotations

import ast
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXCLUDED = {
    ".git",
    ".venv",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    "dist",
    "dist-artifact",
}
PRIVATE_DOCUMENT = re.compile(
    r"^(?:audit|acceptance|roadmap|plan|session)-|^(?:ROADMAP|PLAN)\.md$", re.I
)
PERSONAL_PATH = re.compile(
    r"/(?:Users|home)/(?!(?:example-operator|someone|operator|user|example|\.\.\.)(?:/|\b))[A-Za-z0-9_.-]+/"
)
PRIVATE_IP = re.compile(
    r"\b(?:10(?:\.\d{1,3}){3}|192\.168(?:\.\d{1,3}){2}|172\.(?:1[6-9]|2\d|3[01])(?:\.\d{1,3}){2}|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])(?:\.\d{1,3}){2})\b"
)
# A MagicDNS name (`<machine>.<tailnet>.ts.net`) names one operator's computer and network. The
# repository may say `*.ts.net`, `.ts.net` or that placeholder form, and may use a fictional
# name whose tailnet label, the one just before `.ts.net`, is `example` or `example-...`
# (`station-node.example-tailnet.ts.net`). Any other name before `.ts.net` is treated as real,
# a wildcard under a tailnet (`*.<tailnet>.ts.net`) included.
TAILNET_NAME = re.compile(r"((?:[A-Za-z0-9-]+\.)+)ts\.net(?![A-Za-z0-9-])", re.I)
EXAMPLE_TAILNET = re.compile(r"^example(?:-[a-z0-9-]+)?$", re.I)
KEY = re.compile(
    r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----|\bAKIA[A-Z0-9]{16}\b|\bgh[pousr]_[A-Za-z0-9]{30,}\b"
)


class PrivateNames:
    """Names the public tree must not carry, known here only by hashes of their lowercase word
    n-grams (scripts/private_names.json); the names themselves are kept outside the repository."""

    WORD = re.compile(r"[a-z0-9]+")

    def __init__(self, path: Path = ROOT / "scripts" / "private_names.json"):
        import hashlib
        import json

        value = json.loads(path.read_text())
        self.salt = value["salt"] + ":"
        self.hashes = {n["sha256"]: n["words"] for n in value["names"]}
        self.longest = max(self.hashes.values(), default=0)
        self._sha = hashlib.sha256

    def _hash(self, words) -> str:
        return self._sha((self.salt + " ".join(words)).encode()).hexdigest()

    def hits(self, text: str) -> int:
        """How many private names the text carries."""
        words = self.WORD.findall(text.lower())
        found = 0
        for length in range(1, self.longest + 1):
            if length == 1:
                found += sum(words.count(w) for w in set(words) if self._hash([w]) in self.hashes)
                continue
            for start in range(len(words) - length + 1):
                if self.hashes.get(self._hash(words[start : start + length])) == length:
                    found += 1
        return found


def real_tailnet_name(text: str) -> bool:
    for match in TAILNET_NAME.finditer(text):
        tailnet = match.group(1).rstrip(".").split(".")[-1]
        if not EXAMPLE_TAILNET.match(tailnet):
            return True
    return False


def source_files(root: Path = ROOT) -> list[Path]:
    if (root / ".git").exists():
        names = (
            subprocess.check_output(
                ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=root
            )
            .decode()
            .split("\0")
        )
        return [root / name for name in sorted(set(names)) if name and (root / name).exists()]
    return sorted(
        p
        for p in root.rglob("*")
        if p.is_file() and not EXCLUDED.intersection(p.relative_to(root).parts)
    )


def check(root: Path = ROOT) -> list[str]:
    problems = []
    names = PrivateNames()
    for path in source_files(root):
        relative = path.relative_to(root).as_posix()
        if path.is_symlink() or any(
            parent.is_symlink() for parent in path.parents if parent != root.parent
        ):
            problems.append(f"{relative}: source symlink")
            continue
        if path.name.startswith(".env") and path.name != ".env.example":
            problems.append(f"{relative}: environment material")
        if relative.startswith("docs/") and PRIVATE_DOCUMENT.search(path.name):
            problems.append(f"{relative}: private development document")
        try:
            text = path.read_text()
        except (UnicodeDecodeError, OSError):
            continue
        if relative != "scripts/private_names.json" and names.hits(path.name + "\n" + text):
            problems.append(f"{relative}: a private name")
        if path.suffix == ".py":
            try:
                ast.parse(text, filename=relative)
            except SyntaxError:
                problems.append(f"{relative}: invalid Python source")
        # Negative test cases must contain fictional examples of the rejected
        # values. They are test inputs, never an operational address or key.
        if not relative.startswith("tests/"):
            for label, pattern in [
                ("personal path", PERSONAL_PATH),
                ("private IP", PRIVATE_IP),
                ("credential material", KEY),
            ]:
                candidate = text
                if label == "private IP" and relative == "src/khipu/server.py":
                    candidate = candidate.replace(
                        '_TAILSCALE_IPV4 = ipaddress.ip_network("100.' + '64.0.0/10")', ""
                    )
                if pattern.search(candidate):
                    problems.append(f"{relative}: {label}")
            if real_tailnet_name(text):
                problems.append(f"{relative}: tailnet name")
    return problems


def check_messages(revisions: str, root: Path = ROOT) -> list[str]:
    """Commit messages in a revision range that carry a private name."""
    names = PrivateNames()
    log = subprocess.check_output(
        ["git", "log", "--format=%H%x00%B%x01", revisions], cwd=root
    ).decode()
    problems = []
    for entry in log.split("\x01"):
        commit, _, message = entry.strip().partition("\x00")
        if commit and names.hits(message):
            problems.append(f"commit {commit[:12]}: a private name in its message")
    return problems


if __name__ == "__main__":
    import sys

    if len(sys.argv) == 3 and sys.argv[1] == "--messages":
        problems = check_messages(sys.argv[2])
        for problem in problems:
            print(problem)
        print(f"{len(problems)} commit message(s) carry a private name.")
        raise SystemExit(bool(problems))
    problems = check()
    for problem in problems:
        print(problem)
    if not problems:
        print(
            "Private source syntax and bounded privacy checks passed; no runtime qualification claimed."
        )
    raise SystemExit(bool(problems))
