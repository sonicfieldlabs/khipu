"""Small, indexed execution projections. The original receipts remain authoritative."""

import json


def install(db, table, project):
    # Legacy writers can still replace a receipt. Its previous projection must
    # never survive an update, even when both writes have the same timestamp.
    cards = table + "_cards"
    new = (
        db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (cards,)).fetchone()
        is None
    )
    db.execute(f"""CREATE TABLE IF NOT EXISTS {cards} (
        id TEXT PRIMARY KEY, updated TEXT, kind TEXT, title TEXT, status TEXT,
        created_at TEXT, count INTEGER, route TEXT, summary TEXT)""")
    db.execute(f"CREATE INDEX IF NOT EXISTS {cards}_recent ON {cards}(updated DESC,id DESC)")
    db.execute(
        f"CREATE INDEX IF NOT EXISTS {cards}_history ON {cards}(created_at DESC,kind DESC,id DESC)"
    )
    db.execute(
        f"CREATE INDEX IF NOT EXISTS {cards}_duration ON {cards}(route,status,updated DESC,created_at)"
    )
    db.execute(f"""CREATE TRIGGER IF NOT EXISTS {cards}_remove AFTER DELETE ON {table}
                   BEGIN DELETE FROM {cards} WHERE id=OLD.id; END""")
    columns = (
        "'run', json_extract(NEW.payload,'$.options.source.label'), "
        "json_extract(NEW.payload,'$.status'), json_extract(NEW.payload,'$.created_at'), "
        "1,json_extract(NEW.payload,'$.options.source.route_preset')"
        if table == "runs"
        else "json_extract(NEW.payload,'$.plan.kind'), json_extract(NEW.payload,'$.plan.name'), "
        "json_extract(NEW.payload,'$.status'), json_extract(NEW.payload,'$.created_at'), "
        "json_array_length(NEW.payload,'$.run_ids'), NULL"
    )
    for event in ("INSERT", "UPDATE"):
        cleanup = f"DELETE FROM {cards} WHERE id=OLD.id;" if event == "UPDATE" else ""
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS {cards}_{event} AFTER {event} ON {table}
            BEGIN {cleanup}
            INSERT OR REPLACE INTO {cards} VALUES (NEW.id,NEW.updated,{columns},NULL); END""")
    db.execute(f"CREATE INDEX IF NOT EXISTS {cards}_pending ON {cards}(id) WHERE summary IS NULL")
    # Migrate pre-existing receipts without rewriting their payloads or rowids.
    if new:
        db.execute(f"""INSERT OR IGNORE INTO {cards}
        SELECT r.id,r.updated,{columns.replace("NEW.", "r.")},NULL FROM {table} r
        WHERE NOT EXISTS(SELECT 1 FROM {cards} c WHERE c.id=r.id)""")
    while True:
        rows = db.execute(f"""SELECT c.id,r.payload FROM {cards} c JOIN {table} r
                            ON r.id=c.id WHERE c.summary IS NULL LIMIT 32""").fetchall()
        if not rows:
            break
        for key, raw in rows:
            update(db, table, key, project(json.loads(raw)))


def update(db, table, key, projection):
    db.execute(
        f"UPDATE {table}_cards SET summary=? WHERE id=?",
        (json.dumps(projection, separators=(",", ":")), key),
    )


def recent(db, table, limit, project):
    # A direct legacy insert has metadata but no compact payload yet. Only
    # fetch that receipt, never the entire page of detailed executions.
    return [
        json.loads(raw) if raw is not None else project(json.loads(fallback))
        for raw, fallback in db.execute(
            f"""
        SELECT summary, CASE WHEN summary IS NULL THEN
           (SELECT payload FROM {table} WHERE id=c.id) END
        FROM {table}_cards c ORDER BY updated DESC,id DESC LIMIT ?""",
            (limit,),
        )
    ]
