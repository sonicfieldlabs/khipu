"""Durable per-window evidence. Only the live session snapshot has a short tail."""

import json

FIELDS = (
    "at",
    "started_at",
    "elapsed_seconds",
    "move",
    "source",
    "window",
    "seconds",
    "listened_seconds",
    "run",
    "status",
    "record",
    "permission",
    "decision",
    "mode",
    "relisten",
    "legacy_partial",
)


def count(value):
    return max(
        sum(int(value.get(k) or 0) for k in ("windows", "failed", "skipped")),
        len(value.get("moves") or []),
        int((value.get("moves") or [{}])[-1].get("move") or 0),
    )


def install(db):
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='session_counts'"
    ).fetchone():
        db.execute("""CREATE TABLE session_counts (
            session TEXT,source TEXT,windows INTEGER NOT NULL,
            PRIMARY KEY(session,source)) WITHOUT ROWID""")
        db.execute("""INSERT INTO session_counts SELECT session,source,count(*) FROM session_records
                   WHERE status='complete' GROUP BY session,source""")
        db.execute("""CREATE TRIGGER count_completed AFTER INSERT ON session_records
                   WHEN NEW.status='complete' BEGIN
                   INSERT INTO session_counts VALUES(NEW.session,NEW.source,1)
                   ON CONFLICT(session,source) DO UPDATE SET windows=windows+1; END""")
        db.execute("""CREATE TRIGGER remove_completed AFTER DELETE ON session_records
                   WHEN OLD.status='complete' BEGIN
                   UPDATE session_counts SET windows=windows-1
                   WHERE session=OLD.session AND source=OLD.source; END""")
        db.execute("""CREATE TRIGGER update_completed AFTER UPDATE ON session_records BEGIN
                   UPDATE session_counts SET windows=windows-1
                   WHERE OLD.status='complete' AND session=OLD.session AND source=OLD.source;
                   INSERT INTO session_counts SELECT NEW.session,NEW.source,1 WHERE NEW.status='complete'
                   ON CONFLICT(session,source) DO UPDATE SET windows=windows+1; END""")
        db.execute(
            "CREATE INDEX session_recent_records ON session_records(session,seq DESC,record) WHERE record IS NOT NULL"
        )
    if db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='session_moves'"
    ).fetchone():
        return
    db.execute("""CREATE TABLE session_moves (
        session TEXT NOT NULL, seq INTEGER NOT NULL, run TEXT, payload TEXT NOT NULL,
        PRIMARY KEY(session,seq)) WITHOUT ROWID""")
    db.execute("CREATE INDEX session_moves_run ON session_moves(run) WHERE run IS NOT NULL")
    # Older snapshots only contain the final 500 moves and 2,000 run slots.
    # Align available run slots by sequence. Never guess a missing time or permission.
    for sid, raw in db.execute("SELECT id,payload FROM sessions"):
        value = json.loads(raw)
        moves = {m["move"]: m for m in value.get("moves") or [] if m.get("move")}
        runs = value.get("runs") or []
        total = count(value)
        for seq, run in enumerate(runs, total - len(runs) + 1):
            if seq > 0 and run:
                moves.setdefault(seq, {"move": seq}).setdefault("run", run)
        for seq, move in moves.items():
            if "source" in move:
                db.execute(
                    "INSERT OR IGNORE INTO session_records VALUES(?,?,?,?,?)",
                    (sid, seq, move.get("record"), move["source"], move.get("status") or ""),
                )
            db.execute(
                """INSERT INTO session_moves SELECT session,seq,?,? FROM session_records
                          WHERE session=? AND seq=?""",
                (move.get("run"), encode(dict(move, legacy_partial=True)), sid, seq),
            )


def encode(move):
    # Keep names, owner error messages, raw options and private lease handles out of the ledger.
    return json.dumps({k: move[k] for k in FIELDS if k in move}, separators=(",", ":"))


def append(db, sid, move):
    seq = int(move["move"])
    db.execute(
        "INSERT INTO session_records VALUES(?,?,?,?,?)",
        (sid, seq, move.get("record"), move.get("source") or "", move.get("status") or ""),
    )
    db.execute(
        "INSERT INTO session_moves VALUES(?,?,?,?)", (sid, seq, move.get("run"), encode(move))
    )


def page(db, sid, after, limit):
    rows = db.execute(
        """SELECT r.seq,r.record,r.source,r.status,m.payload FROM session_records r
         LEFT JOIN session_moves m ON m.session=r.session AND m.seq=r.seq
         WHERE r.session=? AND r.seq>? ORDER BY r.seq LIMIT ?""",
        (sid, after, limit + 1),
    )
    items = []
    for seq, record, source, status, raw in rows:
        if len(items) == limit:
            return dict(items=items, next_after=items[-1]["move"], has_more=True)
        info = json.loads(raw) if raw else dict(legacy_partial=True)
        items.append(dict(info, move=seq, record=record, source=source, status=status))
    return dict(items=items, next_after=None, has_more=False)


def hydrate(db, sessions, problems):
    """Project all retained windows from the same read snapshot as their sessions."""
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "session_records" not in tables:
        return
    remaining = 100000
    for session in sessions:
        sid = session["id"]
        try:
            if "session_moves" in tables:
                result = (
                    page(db, sid, 0, remaining) if remaining else {"items": [], "has_more": True}
                )
                moves = result["items"]
            else:
                moves = [
                    dict(move=n, source=s, record=r, status=t, legacy_partial=True)
                    for n, s, r, t in db.execute(
                        "SELECT seq,source,record,status FROM session_records WHERE session=? ORDER BY seq LIMIT ?",
                        (sid, remaining),
                    )
                ]
                result = {"has_more": len(moves) == remaining}
            if (
                result["has_more"]
                or len(moves) < count(session)
                or any(m.get("legacy_partial") for m in moves)
            ):
                problems.append(
                    {"locator": "session:" + sid, "reason": "partial session move evidence"}
                )
            if not moves:
                continue
            remaining -= len(moves)
            merged = {m["move"]: m for m in moves}
            for m in session.get("moves") or []:
                if m.get("move") in merged:
                    merged[m["move"]].update(m)
            session["moves"] = moves
            session["runs"] = list(
                dict.fromkeys(
                    [m["run"] for m in moves if m.get("run")] + (session.get("runs") or [])
                )
            )
        except (TypeError, ValueError, KeyError, AttributeError):
            problems.append(
                {"locator": "session:" + sid, "reason": "malformed session move evidence"}
            )
