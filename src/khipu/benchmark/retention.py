"""Explicit, digest-bound removal of private archive copies only."""

from pydantic import Field

from .evaluations import Strict, require
from .imports import canonical
from .sources import digest


class RemoveCopies(Strict):
    package_ids: list[str] = Field(min_length=1, max_length=20)
    expected: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


class Retention:
    def __init__(self, packages):
        self.packages = packages

    def preview(self, request):
        require(
            len(set(request.package_ids)) == len(request.package_ids), "Duplicate archive selection"
        )
        copies = []
        for identifier in sorted(request.package_ids):
            path = self.packages.file(identifier)
            require(
                path.is_file() and path.stat().st_size <= 45 * 1024 * 1024,
                "Archive copy unavailable or oversized",
            )
            raw = path.read_bytes()
            copies.append(dict(id=identifier, bytes=len(raw), file_sha256=digest(raw)))
        body = dict(
            workspace=self.packages.workspace,
            copies=copies,
            logical_bytes=sum(r["bytes"] for r in copies),
            original_sources_removed=False,
            external_copies_erased=False,
        )
        return dict(plan=body, sha256=digest(canonical(body)))

    def remove(self, request):
        require(request.expected is not None, "Preview removal first")
        with self.packages.lock():
            preview = self.preview(request)
            require(
                preview["sha256"] == request.expected, "Archive selection changed; preview again"
            )
            for row in preview["plan"]["copies"]:
                self.packages.file(row["id"]).unlink()
            self.packages.path("index.sqlite3").unlink(missing_ok=True)
        return dict(status="removed", **preview["plan"])
