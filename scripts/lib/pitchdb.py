"""What every script that loads data into postgres-pitch needs: reading .env,
connecting through PgBouncer, upserting rows and matching club names. Used by
db/seed (initial load) and, later, by scripts/etl (recurring load).

The cluster is used as it is: transaction pooling (no server-side prepared
statements, temporary tables only inside one transaction) and a role that has
SELECT, INSERT and UPDATE only. psycopg is imported on demand, so that the name
matching and the plan of a load work without the driver.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

# words that are not part of the identity of a club
_STOP = frozenset(
    "fc afc cf sc ud cd rcd ac as us ssc acf fk sk sv tsg vfl vfb ss rc ca cfc ssd gd sd cp "
    "real club calcio de del la le the balompie futbol futebol 1".split()
)


# club names


def strict_club_key(name: str) -> str:
    """Only case, accents and punctuation are ignored: "SV Schaffhausen" stays
    different from "FC Schaffhausen". Used for the names whose normalised key
    two different clubs share."""
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return " ".join(re.sub(r"[.'’`\-]", " ", s).split())


def normalize_club_name(name: str) -> str:
    """The identity of a club: the strict key without words like FC, AFC, CF,
    SC, Real, Club, "1." and without numbers (years). "Arsenal FC" and "Arsenal"
    are one club; so are "Bayer 04 Leverkusen" and "Bayer Leverkusen"."""
    tokens = strict_club_key(name).split()
    kept = [t for t in tokens if t not in _STOP and not t.isdigit()]
    return " ".join(kept or tokens)


# connection


def env_value(path: Path, key: str) -> str | None:
    """A value of an .env file, read without sourcing it (a Windows path in it
    would be mangled)."""
    if not path.is_file():
        return None
    value = None
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        m = re.match(rf"^\s*{re.escape(key)}=(.*)$", line.rstrip("\r"))
        if m:
            value = m.group(1).strip().strip("\"'")
    return value or None


def connect(host: str, port: int, dbname: str, user: str, password: str | None):
    """A connection that works behind PgBouncer in transaction mode. It is in
    autocommit mode: every `with conn.transaction()` is a real transaction that
    is committed when the block ends."""
    import psycopg

    return psycopg.connect(
        host=host,
        port=port,
        dbname=dbname,
        user=user,
        password=password,
        autocommit=True,
        prepare_threshold=None,
    )


def missing_privileges(cur, tables: tuple[str, ...]) -> list[str]:
    """ "table: PRIVILEGE, ..." for every table the current role cannot upsert."""
    wanted = ("SELECT", "INSERT", "UPDATE")
    missing = []
    for table in tables:
        lacks = []
        for privilege in wanted:
            cur.execute(
                "SELECT has_table_privilege(current_user, %s, %s)",
                (f"public.{table}", privilege),
            )
            if not cur.fetchone()[0]:
                lacks.append(privilege)
        if lacks:
            missing.append(f"{table}: {', '.join(lacks)}")
    return missing


# upsert


@dataclass
class Counts:
    read: int = 0
    inserted: int = 0
    updated: int = 0
    skipped: int = 0  # already there with the same values

    def add(self, other: Counts) -> None:
        self.read += other.read
        self.inserted += other.inserted
        self.updated += other.updated
        self.skipped += other.skipped


def upsert(
    cur,
    table: str,
    columns: tuple[str, ...],
    rows: list[tuple],
    conflict: tuple[str, ...],
    update: tuple[str, ...] = (),
) -> Counts:
    """COPY the rows into a temporary table, then INSERT ... ON CONFLICT into
    the table. `conflict` names the columns of a unique index; the columns in
    `update` are overwritten if they differ, the others keep their value.

    Call it inside a transaction. The rows must not repeat a key. A NULL in a
    key column is not supported (the rows would be counted as new)."""
    from psycopg import sql

    if not rows:
        return Counts()

    def names(cols, prefix: str | None = None):
        ids = [sql.Identifier(prefix, c) if prefix else sql.Identifier(c) for c in cols]
        return sql.SQL(", ").join(ids)

    target = sql.Identifier(table)
    stage = sql.Identifier(f"_stage_{table}")
    cur.execute(
        sql.SQL(
            "CREATE TEMP TABLE {} ON COMMIT DROP AS SELECT {} FROM {} WITH NO DATA"
        ).format(stage, names(columns), target)
    )
    with cur.copy(sql.SQL("COPY {} FROM STDIN").format(stage)) as copy:
        for row in rows:
            copy.write_row(row)

    same_key = sql.SQL(" AND ").join(
        sql.SQL("t.{0} = s.{0}").format(sql.Identifier(c)) for c in conflict
    )
    cur.execute(
        sql.SQL(
            "SELECT count(*) FROM {} AS s WHERE EXISTS (SELECT 1 FROM {} AS t WHERE {})"
        ).format(stage, target, same_key)
    )
    existing = cur.fetchone()[0]

    action = sql.SQL("DO NOTHING")
    if update:
        action = sql.SQL("DO UPDATE SET {} WHERE ({}) IS DISTINCT FROM ({})").format(
            sql.SQL(", ").join(
                sql.SQL("{0} = excluded.{0}").format(sql.Identifier(c)) for c in update
            ),
            names(update, table),
            names(update, "excluded"),
        )
    cur.execute(
        sql.SQL("INSERT INTO {} ({}) SELECT {} FROM {} ON CONFLICT ({}) {}").format(
            target, names(columns), names(columns), stage, names(conflict), action
        )
    )
    touched = cur.rowcount
    cur.execute(sql.SQL("DROP TABLE {}").format(stage))

    inserted = len(rows) - existing
    updated = touched - inserted
    return Counts(len(rows), inserted, updated, existing - updated)
