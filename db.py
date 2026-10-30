"""Shared SQLite helpers: connection factory plus lightweight migrations."""

import sqlite3

import config


def connect(db_path: str | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path or config.DB_PATH)
    conn.row_factory = sqlite3.Row
    # Idempotent; guarantees every entry point works on a fresh or old DB.
    init_db(conn)
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    """Create the schema if needed, then apply column migrations.

    Idempotent: ``schema.sql`` uses CREATE TABLE IF NOT EXISTS, and each ALTER
    is guarded by a PRAGMA check, so this is safe to call on every run against
    a database created by an older version.
    """
    conn.executescript((config.ROOT / "schema.sql").read_text())

    columns = {row["name"] for row in conn.execute("PRAGMA table_info(jobs)")}

    # Columns added after the initial schema shipped. The existing tracker.db
    # predates these, so they are backfilled rather than recreated.
    migrations = [
        ("description", "TEXT"),
        ("date_responded", "TEXT"),
        ("responded_kind", "TEXT"),
        ("search_term", "TEXT"),
        ("contact_name", "TEXT"),
        ("contact_email", "TEXT"),
        ("date_posted", "TEXT"),
    ]
    for name, decl in migrations:
        if name not in columns:
            conn.execute(f"ALTER TABLE jobs ADD COLUMN {name} {decl}")

    # Created here rather than in schema.sql. On a database made by an older
    # schema, jobs already exists, so CREATE TABLE IF NOT EXISTS is a no-op and
    # an index declared in schema.sql would run before the ALTER above and fail
    # with "no such column". Only safe once the column is guaranteed to exist.
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_jobs_posted ON jobs(date_posted)"
    )

    conn.commit()
