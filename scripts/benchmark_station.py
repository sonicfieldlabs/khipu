"""Disposable Station diagnostics/latency qualification; never opens the live workspace."""

from __future__ import annotations

import importlib.util
import json
import sqlite3
import statistics
import tempfile
import time
from pathlib import Path

from khipu.station_api import StationService
from khipu.station_feed import Journal, OwnerReads


def summary(values):
    ordered = sorted(values)
    return {
        "p50_ms": statistics.median(ordered),
        "p95_ms": ordered[max(0, int(len(ordered) * 0.95) - 1)],
        "max_ms": max(ordered),
    }


def main():
    fixture_path = Path(__file__).resolve().parents[1] / "tests/test_station_feed.py"
    spec = importlib.util.spec_from_file_location("station_fixture", fixture_path)
    fixture = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixture)
    result = {"scope": "disposable synthetic workspace; no live restart or playback"}
    with tempfile.TemporaryDirectory(prefix="station-phase-e-") as directory:
        root = Path(directory)
        workspace = root / "workspace"
        fixture.write_workspace(workspace, fixture.receipts())
        owners = fixture.Owners(root)
        svc = StationService(
            workspace / "station/feed",
            workspace,
            fixture.ORIGINS,
            OwnerReads(fixture.ORIGINS, owners),
        )
        svc.projector.tick(include_owners=False)
        observations, delivery, statuses = [], [], []
        for index in range(30):
            data = fixture.receipts()["runs"][2]
            data["steps"].append(
                {
                    "stage": "reasoning",
                    "at": f"2026-09-24T10:00:{index:02d}+00:00",
                    "latency_ms": index,
                }
            )
            start = time.perf_counter()
            with sqlite3.connect(workspace / "station/control/control.sqlite3") as db:
                db.execute(
                    "UPDATE runs SET updated=?, payload=? WHERE id=?",
                    (f"2026-09-24T10:00:{index:02d}", json.dumps(data), data["id"]),
                )
            svc.projector.tick(include_owners=False)
            observations.append((time.perf_counter() - start) * 1000)
            start = time.perf_counter()
            status = svc.journal.status()
            statuses.append((time.perf_counter() - start) * 1000)
            start = time.perf_counter()
            svc.journal.read(epoch=status["epoch"], after=0, limit=500)
            delivery.append((time.perf_counter() - start) * 1000)
        result.update(
            projection_observation=summary(observations),
            journal_delivery=summary(delivery),
            journal_status=summary(statuses),
        )
        before = svc.journal.connections
        svc.journal.status()
        result["connections_per_status"] = svc.journal.connections - before
        start = time.perf_counter()
        for _ in range(25):
            Journal(svc.root).status()
        result["cold_reopen_25_ms"] = (time.perf_counter() - start) * 1000
        pressure = Journal(root / "pressure")
        try:
            with pressure.db("disposable-page-limit") as db:
                pages = db.execute("PRAGMA page_count").fetchone()[0]
                db.execute(f"PRAGMA max_page_count={pages + 1}")
                db.execute(
                    "INSERT INTO events(id,family,kind,payload) VALUES ('pressure','memory','pressure',?)",
                    ("x" * 1024 * 1024,),
                )
        except sqlite3.Error:
            result["pressure_error"] = list(pressure.diagnostics)
        with svc.journal.db("disposable-checkpoint") as db:
            result["disposable_checkpoint"] = list(
                db.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone()
            )
        result["unexpected_journal_errors"] = list(svc.journal.diagnostics)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
