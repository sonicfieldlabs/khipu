"""Several connections opening a new store at once all reach WAL without "database is locked"."""

import threading
from contextlib import closing

from khipu import sqlite_util


def test_concurrent_first_openings_switch_to_wal_without_locking(tmp_path):
    errors = []
    for trial in range(60):
        path = tmp_path / f"store-{trial}.sqlite3"
        barrier = threading.Barrier(4)

        def write(path=path, barrier=barrier):
            barrier.wait()
            try:
                with closing(sqlite_util.connect(path, timeout=5, isolation_level="")) as db, db:
                    db.execute("CREATE TABLE IF NOT EXISTS t(x)")
                    db.execute("INSERT INTO t VALUES (1)")
            except Exception as error:  # noqa: BLE001 - collected for the assertion
                errors.append(error)

        threads = [threading.Thread(target=write) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        with closing(sqlite_util.connect(path, readonly=True)) as db:
            assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
            assert db.execute("SELECT count(*) FROM t").fetchone()[0] == 4
    assert errors == []
