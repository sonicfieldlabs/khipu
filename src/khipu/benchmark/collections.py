"""Bounded collection pages and metadata-only capacity measurements.

Paging is a locator snapshot, never a cache of source permissions. Readers still
validate the selected page against current ownership and source availability.
"""

import os
import re
import stat
import time

from fastapi import HTTPException

from .evaluation_store import KINDS
from .evaluations import require
from .imports import canonical
from .sources import digest

PUBLIC_KINDS = {
    "audio_assets",
    "datasets",
    "references",
    "evaluations",
    "reviews",
    "studies",
    "study_comparisons",
    "packages",
}
PAGE_MAX = 20


class Collections:
    def __init__(self, evaluations, studies, packages):
        self.evaluations, self.studies, self.packages = evaluations, studies, packages
        self.datasets, self.store = evaluations.datasets, evaluations.store

    def inventory(self, kind):
        require(kind in PUBLIC_KINDS, "Unknown Eval collection")
        if self.store.root is None:
            return [], []
        path = self.packages.path() if kind == "packages" else self.store.path(kind)
        if not path.exists():
            return [], []
        paths, unavailable = [], []
        with os.scandir(path) as entries:
            for entry in entries:
                if not entry.name.endswith(".json"):
                    continue
                require(len(paths) + len(unavailable) < 2000, "Collection exceeds locator bound")
                identifier = entry.name[:-5]
                try:
                    info = entry.stat(follow_symlinks=False)
                except OSError:
                    raise HTTPException(409, "Collection changed during scan; refresh") from None
                if not stat.S_ISREG(info.st_mode) or not re.fullmatch(
                    r"[a-f0-9]{64}" if kind == "packages" else r"[a-f0-9]{32}", identifier
                ):
                    unavailable.append(entry.name)
                    continue
                paths.append(
                    dict(
                        id=identifier,
                        bytes=info.st_size,
                        modified_ns=info.st_mtime_ns,
                        changed_ns=info.st_ctime_ns,
                        inode=info.st_ino,
                    )
                )
        return sorted(paths, key=lambda p: p["id"]), sorted(unavailable)

    def read(self, kind, identifier):
        if kind == "audio_assets":
            return self.datasets.asset_summary(identifier)
        if kind == "datasets":
            return self.datasets.summary(identifier)
        if kind == "studies":
            return self.studies.read(identifier)
        if kind == "study_comparisons":
            return self.studies.comparison(identifier)
        if kind == "packages":
            # Listing proves local container integrity only. Open/download replays sources.
            return self.packages.summary(self.packages.read(identifier))
        row = self.store.read(kind, identifier)
        if kind == "evaluations":
            return self.evaluations.read(identifier)
        if kind == "reviews":
            self.evaluations.read(row["body"]["evaluation_id"])
        elif row["body"].get("dataset_id"):
            self.datasets.read(row["body"]["dataset_id"])
        return row

    def page(self, kind, **options):
        with self.datasets.read_scope():
            return self._page(kind, **options)

    def _page(
        self,
        kind,
        *,
        offset=0,
        limit=20,
        cohort=None,
        dataset_id=None,
        item_id=None,
        independent=False,
    ):
        require(
            type(offset) is int
            and 0 <= offset <= 2000
            and type(limit) is int
            and 1 <= limit <= PAGE_MAX,
            "Invalid collection page",
        )
        started = time.perf_counter()
        paths, invalid = self.inventory(kind)
        snapshot = digest(
            canonical(
                [kind, self.store.workspace, paths, invalid, dataset_id, item_id, independent]
            )
        )
        candidates, discovery_unavailable, metadata_bytes = paths, 0, 0
        if dataset_id:
            require(kind == "references", "Reference filters require the references collection")
            dataset = self.datasets.read(dataset_id)
            require(
                not item_id or any(i["id"] == item_id for i in dataset["body"]["items"]),
                "Unknown dataset item",
            )
            candidates = []
            for index, entry in enumerate(paths):
                metadata_bytes += entry["bytes"]
                if metadata_bytes > 32 * 1024 * 1024:
                    discovery_unavailable += len(paths) - index
                    break
                try:
                    row = self.store.read("references", entry["id"])
                    body = row["body"]
                    if (
                        body.get("dataset_id") == dataset_id
                        and (not item_id or body.get("item_id") == item_id)
                        and (not independent or not body.get("parents"))
                    ):
                        candidates.append(entry)
                except (HTTPException, OSError, KeyError, TypeError, ValueError):
                    discovery_unavailable += 1
        require(not cohort or cohort == snapshot, "Collection changed; return to the first page")
        selected = candidates[offset : offset + limit]
        rows, unavailable, maintenance = [], 0, []
        for entry in selected:
            try:
                row = (
                    self.store.read(kind, entry["id"])
                    if dataset_id
                    else self.read(kind, entry["id"])
                )
                if kind == "datasets":
                    row = {k: v for k, v in row.items() if k != "body"} | {
                        "body": {
                            "name": row["body"]["name"],
                            "item_count": len(row["body"]["items"]),
                            "exercises": sorted({i["exercise"] for i in row["body"]["items"]}),
                        },
                        "projection": "selector_summary; sha256 identifies the full stored artifact",
                    }
                # Menus do not need repeated megabytes of frozen campaign plans/statistics.
                if kind in {"studies", "study_comparisons"}:
                    row = {k: v for k, v in row.items() if k != "body"} | {
                        "body": {"configuration": row["body"]["configuration"]}
                    }
                rows.append(row)
            except (HTTPException, OSError, KeyError, ValueError, TypeError):
                unavailable += 1
                if kind == "packages":
                    maintenance.append(
                        dict(
                            id=entry["id"],
                            bytes=entry["bytes"],
                            reason="Local archive integrity unavailable; removal only",
                        )
                    )
        require(self.inventory(kind) == (paths, invalid), "Collection changed during read; refresh")
        return dict(
            rows=rows,
            maintenance=maintenance,
            offset=offset,
            limit=limit,
            total=len(candidates),
            discovery_unavailable=discovery_unavailable,
            metadata_bytes=metadata_bytes,
            has_more=offset + len(selected) < len(candidates),
            cohort=snapshot,
            unavailable=unavailable,
            invalid_locators=len(invalid),
            checked=len(selected),
            artifact_bytes=sum(p["bytes"] for p in selected),
            elapsed_ms=round((time.perf_counter() - started) * 1000, 3),
            scope="Selected metadata and current source access checked. Audio/dataset selectors do not validate audio bytes; open evidence for deep validation. Other dependencies may add reads. No permission cache.",
        )

    def capacity(self):
        started = time.perf_counter()
        rows = []
        if self.store.root is None:
            return dict(configured=False, collections=[], elapsed_ms=0, partial=False)
        # Fixed roots, no recursive walk into arbitrary user directories or symlinks.
        for kind in sorted(KINDS - {"owner_operations"}):
            rows.append(measure(self.store.path(kind), kind, suffix=".json", count_limit=2000))
        rows.append(
            measure(
                self.store.path("audio_assets"),
                "audio_bytes",
                suffix=".wav",
                byte_limit=256 * 1024 * 1024,
            )
        )
        rows.append(
            measure(
                self.packages.path(),
                "packages",
                suffix=".json",
                count_limit=100,
                byte_limit=512 * 1024 * 1024,
            )
        )
        rows.append(
            measure(
                self.evaluations.campaigns.store.path(),
                "campaigns",
                directories=True,
                count_limit=500,
            )
        )
        rows.append(measure(self.store.path("owner_operations"), "owner_ledger", suffix=".sqlite3"))
        return dict(
            configured=True,
            collections=rows,
            partial=any(r["partial"] for r in rows),
            elapsed_ms=round((time.perf_counter() - started) * 1000, 3),
            limits=dict(
                page_rows=PAGE_MAX,
                audio_file_bytes=8 * 1024 * 1024,
                dataset_items=16,
                package_encoded_bytes=32 * 1024 * 1024,
                package_decoded_bytes=24 * 1024 * 1024,
                artifact_bytes=2 * 1024 * 1024,
                legacy_collection_scan_bytes=32 * 1024 * 1024,
            ),
            retention="No automatic deletion. Original audio, journals and evaluations remain immutable. Only explicitly selected archive copies can be removed.",
            scope="Filesystem metadata only; logical bytes, not reclaimable disk space or source permission verification",
        )


def measure(path, name, *, suffix=None, directories=False, count_limit=None, byte_limit=None):
    count, size, skipped, partial = 0, 0, 0, False
    if path.exists():
        with os.scandir(path) as entries:
            for scanned, entry in enumerate(entries):
                if scanned >= 10000:
                    partial = True
                    break
                try:
                    info = entry.stat(follow_symlinks=False)
                except OSError:
                    skipped += 1
                    continue
                if stat.S_ISLNK(info.st_mode):
                    skipped += 1
                    continue
                if directories and stat.S_ISDIR(info.st_mode):
                    count += 1
                    # Campaign bytes are their one bounded source journal, not arbitrary trees.
                    journal = path / entry.name / "events.jsonl"
                    if journal.is_symlink():
                        skipped += 1
                    else:
                        try:
                            if journal.is_file():
                                size += journal.stat().st_size
                        except OSError:
                            skipped += 1
                elif (
                    not directories
                    and stat.S_ISREG(info.st_mode)
                    and (not suffix or entry.name.endswith(suffix))
                ):
                    count += 1
                    size += info.st_size
    ratios = ([count / count_limit] if count_limit else []) + (
        [size / byte_limit] if byte_limit else []
    )
    return dict(
        kind=name,
        count=count,
        bytes=size,
        count_limit=count_limit,
        byte_limit=byte_limit,
        remaining_count=max(0, count_limit - count) if count_limit else None,
        remaining_bytes=max(0, byte_limit - size) if byte_limit else None,
        state="at_limit"
        if any(r >= 1 for r in ratios)
        else "near_limit"
        if any(r >= 0.8 for r in ratios)
        else "within_limit",
        skipped=skipped,
        partial=partial or skipped > 0,
    )
