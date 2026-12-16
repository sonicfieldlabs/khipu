"""Fresh projections and an explicitly rebuilt, content-free locator index."""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import closing
from copy import deepcopy
from uuid import uuid4

from fastapi import HTTPException

from .. import sqlite_util
from ..operations import now
from .projection import accessible, model_key, project, summarize
from .sources import digest, read_only, scan

CONTRACT = "khipu/benchmark-activity/v1"


class BenchmarkService:
    def __init__(self, root, reads, workspace=None):
        self.root, self.reads, self.workspace = root, reads, workspace
        self.lock = threading.Lock()
        self.index_lock = threading.Lock()
        self.instance = uuid4().hex
        self.inventory = {}
        self._cohort = (None, None)

    @property
    def index_path(self):
        return self.root / "benchmark" / "index.sqlite3" if self.root else None

    def status(self):
        index = {"state": "missing", "job": None, "entries": 0}
        path = self.index_path
        if path and path.is_file():
            db = None
            try:
                if not path.resolve().is_relative_to(self.root.resolve()):
                    raise ValueError("Index outside workspace")
                db = read_only(path)
                row = db.execute("SELECT payload FROM jobs ORDER BY rowid DESC LIMIT 1").fetchone()
                job = json.loads(row[0]) if row else None
                if job is not None and not isinstance(job, dict):
                    raise ValueError("Invalid index job")
                if (
                    job
                    and job.get("state") in {"queued", "running"}
                    and job.get("instance") != self.instance
                ):
                    job = {**job, "state": "interrupted"}
                if job:
                    job.pop("instance", None)
                index = dict(
                    state="ready",
                    job=job,
                    entries=db.execute("SELECT count(*) FROM entries").fetchone()[0],
                )
            except (sqlite3.Error, OSError, ValueError, TypeError):
                index = dict(state="unavailable", job=None, entries=None)
            finally:
                if db is not None:
                    db.close()
        return dict(
            contract=CONTRACT,
            workspace=self.workspace,
            index=index,
            storage="configured" if self.root else "unconfigured",
            inference_enabled=False,
            source_mode="live_read_only",
            checked_at=now(),
        )

    def collect(self):
        if not self.lock.acquire(blocking=False):
            raise HTTPException(
                429, "A benchmark receipt read is already in progress; retry shortly"
            )
        try:
            batch = scan(self.root, inventory=self.inventory)
            with self.reads.budget(20):
                allowed, withheld, deps = accessible(batch["receipts"], self.reads)
            lookup = {r["key"]: d for r, d in zip(batch["receipts"], deps, strict=True)}
            rows = [
                r["projection"] if "projection" in r else project(r, lookup[r["key"]])
                for r in allowed
            ]
            rows.sort(key=lambda r: (r["created_at"] or "", r["key"]), reverse=True)
            by_source = {s["source"]: s for s in batch["sources"]}
            for source in by_source.values():
                source.update(withheld=0, visible=0)
            for i in withheld:
                by_source[batch["receipts"][i]["source"]]["withheld"] += 1
            for row in rows:
                by_source[row["source"]]["visible"] += 1
            coverage = {k: v for k, v in batch.items() if k != "receipts"}
            coverage.update(
                state="partial"
                if withheld or any(s["state"] != "complete" for s in batch["sources"])
                else "complete",
                scope="Retained Khipu receipt tables; linked owner content is checked under current disclosure.",
                withheld=len(withheld),
                visible=len(rows),
                model_activity_complete=False,
                limitations=[
                    "Missing stores are not zero activity; unavailable or limited sources make this cohort partial.",
                    "Owner inventories outside these retained receipts are not enumerated.",
                    "Receipts can omit or truncate internal passes, attempts, usage and billing; physical model calls remain unknown.",
                    "Historical snapshots are counted as snapshots, not repeated executions or model work.",
                    "No exercise, controlled condition or quality grade is inferred from ordinary activity.",
                ],
            )
            return rows, coverage
        finally:
            self.lock.release()

    def activity(
        self, *, source="", kind="", status="", model="", text="", offset=0, limit=50, cohort=None
    ):
        rows, coverage = self.collect()
        identity = (self.workspace, tuple((r["key"], r["sha256"]) for r in rows))
        previous, revision = self._cohort
        if previous != identity:
            revision = digest(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode())
            self._cohort = (identity, revision)
        if cohort and revision != cohort:
            raise HTTPException(
                409, "The retained cohort changed; refresh before continuing pagination"
            )
        choices = dict(
            sources=sorted({r["source"] for r in rows}),
            kinds=sorted({r["kind"] for r in rows}),
            statuses=sorted({r["status"] for r in rows}),
            models=summarize(rows)["models"],
        )
        selected = [
            r
            for r in rows
            if (not source or r["source"] == source)
            and (not kind or r["kind"] == kind)
            and (not status or r["status"] == status)
            and (not model or any(model_key(a) == model for a in r["activities"]))
            and (
                not text
                or text.casefold()
                in " ".join([r["id"], r["kind"], r["status"], *r["record_ids"]]).casefold()
            )
        ]
        if model:
            selected = [
                {**r, "activities": [a for a in r["activities"] if model_key(a) == model]}
                for r in selected
            ]
        current = self.status()
        if current["index"]["state"] == "ready":
            try:
                with closing(read_only(self.index_path)) as db:
                    indexed = dict(db.execute("SELECT key,sha256 FROM entries"))
                current["index"]["comparison"] = dict(
                    matching=sum(indexed.get(r["key"]) == r["sha256"] for r in rows),
                    changed=sum(
                        r["key"] in indexed and indexed[r["key"]] != r["sha256"] for r in rows
                    ),
                    unindexed=sum(r["key"] not in indexed for r in rows),
                    no_longer_visible=len(indexed.keys() - {r["key"] for r in rows}),
                )
            except (sqlite3.Error, OSError):
                current["index"]["state"] = "unavailable"
        return dict(
            **current,
            coverage=coverage,
            cohort=revision,
            total=len(selected),
            offset=offset,
            limit=limit,
            has_more=offset + limit < len(selected),
            rows=deepcopy(selected[offset : offset + limit]),
            summary=summarize(selected),
            choices=choices,
        )

    def detail(self, key, expected=None):
        rows, coverage = self.collect()
        row = next((r for r in rows if r["key"] == key), None)
        if row is None:
            raise HTTPException(404, "Receipt is absent, withheld or currently unverifiable")
        if expected and row["sha256"] != expected:
            raise HTTPException(409, "This receipt changed; refresh its source before inspection")
        return dict(
            contract=CONTRACT,
            workspace=self.workspace,
            receipt=deepcopy(row),
            checked_at=now(),
            coverage_state=coverage["state"],
            content_policy="Metadata only; full evidence opens in History under current owner policy.",
        )

    def prepare_rebuild(self):
        if self.root is None:
            raise HTTPException(
                503, "Configure workspace storage before rebuilding the benchmark index"
            )
        if not self.index_lock.acquire(blocking=False):
            raise HTTPException(409, "A benchmark index rebuild is already active")
        try:
            path = self.index_path
            if not path.resolve().is_relative_to(self.root.resolve()):
                raise HTTPException(409, "Benchmark index must stay inside this workspace")
            path.parent.mkdir(parents=True, exist_ok=True)
            job = dict(
                id=uuid4().hex,
                state="queued",
                created_at=now(),
                instance=self.instance,
                workspace=self.workspace,
            )
            with closing(sqlite_util.connect(path, timeout=2, isolation_level="")) as db, db:
                db.execute(
                    "CREATE TABLE IF NOT EXISTS entries (key TEXT PRIMARY KEY, source TEXT, source_row INTEGER, sha256 TEXT)"
                )
                db.execute("CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, payload TEXT)")
                db.execute("INSERT INTO jobs VALUES (?, ?)", (job["id"], json.dumps(job)))
            return job
        except Exception as exc:
            self.index_lock.release()
            if isinstance(exc, (sqlite3.Error, OSError)):
                raise HTTPException(
                    409, "Benchmark index storage is locked, corrupt or unavailable"
                ) from exc
            raise

    def rebuild(self, job):
        """Only an explicit action writes locators. It never copies source content."""
        try:
            job = {**job, "state": "running", "started_at": now()}
            with (
                closing(sqlite_util.connect(self.index_path, timeout=2, isolation_level="")) as db,
                db,
            ):
                db.execute("UPDATE jobs SET payload=? WHERE id=?", (json.dumps(job), job["id"]))
            batch = scan(self.root)
            job.update(
                state="complete"
                if all(s["state"] == "complete" for s in batch["sources"])
                else "partial",
                finished_at=now(),
                entries=len(batch["receipts"]),
                sources=batch["sources"],
            )
            with (
                closing(sqlite_util.connect(self.index_path, timeout=2, isolation_level="")) as db,
                db,
            ):
                db.execute("DELETE FROM entries")
                db.executemany(
                    "INSERT INTO entries VALUES (?,?,?,?)",
                    [(r["key"], r["source"], r["rowid"], r["sha256"]) for r in batch["receipts"]],
                )
                db.execute("UPDATE jobs SET payload=? WHERE id=?", (json.dumps(job), job["id"]))
        except Exception:
            try:
                job.update(
                    state="failed",
                    finished_at=now(),
                    reason="Index rebuild failed; previous index may be retained",
                )
                with (
                    closing(
                        sqlite_util.connect(self.index_path, timeout=2, isolation_level="")
                    ) as db,
                    db,
                ):
                    db.execute("UPDATE jobs SET payload=? WHERE id=?", (json.dumps(job), job["id"]))
            except (sqlite3.Error, OSError):
                pass
        finally:
            self.index_lock.release()
