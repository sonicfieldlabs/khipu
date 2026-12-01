"""Bounded metadata queries; execution evidence is loaded only on inspection."""


def read_index(db, sql, *, limit=None, text="", kind="all"):
    rows = db.execute(
        f"SELECT * FROM ({sql}) WHERE (?='all' OR kind=?) AND instr(lower(coalesce(title,'') || ' ' || kind || ' ' || id), lower(?)) > 0 ORDER BY created_at DESC, kind DESC, id DESC LIMIT ?",
        (kind, kind, text, limit if limit is not None else -1),
    )
    columns = [c[0] for c in rows.description]
    return [
        dict(
            dict(zip(columns, row, strict=True)),
            key=f"{row[columns.index('kind')]}:{row[columns.index('id')]}",
        )
        for row in rows
    ]
