#!/usr/bin/env python3
"""One-off initial load of the club leagues and cups of OpenFootball.

Source:  https://github.com/openfootball (england, deutschland, espana, italy,
         europe), the commits of sources.lock.
License: CC0 1.0, last checked 2026-11-11 (see DATA_SOURCES.md).

Reads the Football.TXT files (see footballtxt.py and sources.py) and writes
countries, competitions, seasons, clubs and matches. A second run on the same
commits changes nothing.

    python db/seed/bulk_load.py --fetch                 # clone/check out, then load
    python db/seed/bulk_load.py --dry-run               # only build and print the plan
    python db/seed/bulk_load.py --only en.1 --season 2024-25

Rules (decided in issue #27, see DATA_SOURCES.md):

* One source per (competition, season), the commits of sources.lock.
* A club is a country and a normalised name (normalize_club_name); its name in
  the table is the one of the latest season, the other spellings are kept in
  clubs.external_ref. Spellings the normalisation does not join are listed in
  club_aliases.csv. Two different names of one season that normalise to the same
  key are different clubs, so their names are compared strictly everywhere.
* home_score / away_score are the score at the end of play, extra time
  included. Full time, half time, the shoot-out, the round, the stadium and where
  the match came from go to matches.external_ref.
* The kick-off time of the source is stored as UTC; a match without a time is
  stored at 00:00 UTC and marked ("time_known": false). The calendar date of
  a match is therefore always the one of the source.
* Status: awarded is loaded as finished, abandoned and walkover as cancelled;
  the original is kept in external_ref.
* A match that stands twice in the source (the key season, clubs, date) is loaded
  once; two lines that disagree stop the load.

The plan is always built from all files, so that a club or a competition gets
the same key and name in a partial load as in a full one.

Not handled: a match that newer data moves to another date is loaded as a second
match (the date is part of the key, and the role cannot delete).

The load connects as etl_writer through the write endpoint (PgBouncer in
transaction mode). Every season is one transaction: an interrupted run is simply
started again.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "scripts" / "lib")]

import footballtxt  # noqa: E402
import pitchdb  # noqa: E402
import sources  # noqa: E402
from pitchdb import Counts, normalize_club_name, strict_club_key  # noqa: E402

DEFAULT_SOURCE_DIR = HERE / ".openfootball"
LOCK_FILE = HERE / "sources.lock"
ALIAS_FILE = HERE / "club_aliases.csv"
USER = "etl_writer"
CONFEDERATION = "UEFA"  # every country of these repositories is a member of UEFA

# a place for a team that is not known yet (a cup round that has not been drawn)
_PLACEHOLDER_TEAMS = frozenset({"N.N."})
# the minute of a goal: "54'"
_MINUTE = re.compile(r"\d+'")
_STATUS = {
    "finished": "finished",
    "scheduled": "scheduled",
    "postponed": "postponed",
    "cancelled": "cancelled",
    "awarded": "finished",
    "abandoned": "cancelled",
    "walkover": "cancelled",
}


class PlanError(Exception):
    """The data does not fit the rules above; nothing is loaded."""


@dataclass
class ClubPlan:
    prefix: str
    key: str
    name: str = ""
    names: set[str] = field(default_factory=set)
    latest: tuple[int, str] = (-1, "")


@dataclass
class CompetitionPlan:
    code: str
    prefix: str
    kind: str
    name: str
    latest_year: int


@dataclass
class MatchRow:
    code: str
    year_start: int
    home: tuple[str, str]  # (country prefix, club key)
    away: tuple[str, str]
    played_at: dt.datetime
    matchday: int | None
    status: str
    home_score: int | None
    away_score: int | None
    ref: dict


@dataclass(frozen=True)
class Note:
    """A line of the source that does not become a row of its own."""

    code: str
    year_start: int
    reason: str  # NOT_KNOWN, DUPLICATE or NOT_READ
    where: str  # "repo/directory/file:line"


NOT_KNOWN = "team not yet known"
DUPLICATE = "written twice in the source"
NOT_READ = "line not understood"
GOAL = "goal line"


@dataclass
class Plan:
    competitions: dict[str, CompetitionPlan] = field(default_factory=dict)
    seasons: set[tuple[str, int, int]] = field(default_factory=set)
    clubs: dict[tuple[str, str], ClubPlan] = field(default_factory=dict)
    matches: list[MatchRow] = field(default_factory=list)
    contested: dict[tuple[str, str], set[str]] = field(default_factory=dict)
    season_files: dict[tuple[str, int], str] = field(default_factory=dict)
    notes: list[Note] = field(default_factory=list)

    def joined_by_alias(self) -> int:
        """Keys of the sources that are a club of the plan only by club_aliases.csv."""
        return len(
            {
                (prefix, normalize_club_name(raw))
                for (prefix, key), club in self.clubs.items()
                if (prefix, key) not in self.contested
                for raw in club.names
                if normalize_club_name(raw) != key and strict_club_key(raw) != key
            }
        )

    def count(self, reason: str) -> int:
        return sum(n.reason == reason for n in self.notes)

    def subset(self, codes: set[str], seasons: set[str]) -> Plan:
        """The part of the plan for these competition codes and seasons
        ("2024-25" or "2025"); an empty set means all of them."""
        chosen = {
            key
            for key, season in self.season_files.items()
            if (not codes or key[0] in codes) and (not seasons or season in seasons)
        }
        missing = codes - {code for code, _ in chosen}
        missing |= seasons - {self.season_files[key] for key in chosen}
        if missing:
            raise PlanError(f"no files for: {', '.join(sorted(missing))}")
        matches = [m for m in self.matches if (m.code, m.year_start) in chosen]
        used = {m.home for m in matches} | {m.away for m in matches}
        return Plan(
            competitions={
                c: v
                for c, v in self.competitions.items()
                if c in {k for k, _ in chosen}
            },
            seasons={s for s in self.seasons if (s[0], s[1]) in chosen},
            clubs={k: v for k, v in self.clubs.items() if k in used},
            matches=matches,
            contested={
                k: v
                for k, v in self.contested.items()
                if any((k[0], strict_club_key(raw)) in used for raw in v)
            },
            season_files={k: v for k, v in self.season_files.items() if k in chosen},
            notes=[n for n in self.notes if (n.code, n.year_start) in chosen],
        )

    @property
    def countries(self) -> set[str]:
        return {c.prefix for c in self.competitions.values()}


def read_lock(path: Path = LOCK_FILE) -> dict[str, str]:
    lock: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            repo, sha = line.split()
            lock[repo] = sha
    return lock


def _git(repo_dir: Path, *args: str) -> str:
    out = subprocess.run(
        ["git", "-C", str(repo_dir), *args], capture_output=True, text=True
    )
    if out.returncode != 0:
        raise PlanError(
            f"git {' '.join(args)} failed in {repo_dir}: {out.stderr.strip()}"
        )
    return out.stdout.strip()


def fetch_sources(root: Path, lock: dict[str, str]) -> None:
    """Clone what is missing and check out the locked commits."""
    root.mkdir(parents=True, exist_ok=True)
    for repo, sha in lock.items():
        repo_dir = root / repo
        if not repo_dir.is_dir():
            print(f"cloning openfootball/{repo} ...")
            subprocess.run(
                [
                    "git",
                    "clone",
                    "-q",
                    f"https://github.com/openfootball/{repo}.git",
                    str(repo_dir),
                ],
                check=True,
            )
        if _git(repo_dir, "rev-parse", "HEAD") != sha:
            _git(repo_dir, "fetch", "-q", "origin")  # the lock may be newer
            _git(repo_dir, "checkout", "-q", sha)
        print(f"{repo}: {sha[:10]}")


def verify_sources(
    root: Path, lock: dict[str, str], allow_other: bool = False
) -> dict[str, str]:
    """The commit of every repository below root; an error if it is not the locked one."""
    commits: dict[str, str] = {}
    for repo, sha in lock.items():
        repo_dir = root / repo
        if not repo_dir.is_dir():
            raise PlanError(f"{repo_dir} does not exist (run with --fetch)")
        head = _git(repo_dir, "rev-parse", "HEAD")
        if head != sha and not allow_other:
            raise PlanError(
                f"{repo} is at {head[:10]}, the lock wants {sha[:10]} (--fetch, or --allow-other-commit)"
            )
        commits[repo] = head
    return commits


def _repo_of(f: sources.SourceFile) -> str:
    return f.repo.split("/")[0]


def load_aliases(path: Path = ALIAS_FILE) -> dict[tuple[str, str], str]:
    """club_aliases.csv: (country prefix, normalised key) -> the key to use."""
    with path.open(encoding="utf-8", newline="") as fh:
        lines = (line for line in fh if not line.startswith("#"))
        aliases = {
            (r["country"], r["from_key"]): r["to_key"] for r in csv.DictReader(lines)
        }
    for prefix, key in list(aliases):
        seen = {key}
        while (prefix, aliases[(prefix, key)]) in aliases:
            step = aliases[(prefix, key)]
            if step in seen:
                raise PlanError(
                    f"{path.name}: the aliases of {prefix} {key!r} are a circle"
                )
            seen.add(step)
            aliases[(prefix, key)] = aliases[(prefix, step)]
    return aliases


def _where(f: sources.SourceFile, line: int) -> str:
    return f"{f.repo}/{f.path.parent.name}/{f.path.name}:{line}"


def build_plan(
    files: list[sources.SourceFile],
    commits: dict[str, str],
    aliases: dict[tuple[str, str], str] | None = None,
) -> Plan:
    aliases = aliases or {}
    plan = Plan()
    parsed: list[tuple[sources.SourceFile, footballtxt.ParsedFile]] = []
    for f in files:
        pf = footballtxt.parse_file(f.path)
        known = []
        for m in pf.matches:
            if m.home in _PLACEHOLDER_TEAMS or m.away in _PLACEHOLDER_TEAMS:
                note = Note(
                    f.competition_code, f.year_start, NOT_KNOWN, _where(f, m.line)
                )
                plan.notes.append(note)
            else:
                known.append(m)
        for line, text in pf.unparsed:
            reason = GOAL if _MINUTE.search(text) else NOT_READ
            note = Note(f.competition_code, f.year_start, reason, _where(f, line))
            plan.notes.append(note)
        pf.matches = known
        parsed.append((f, pf))
        plan.season_files[(f.competition_code, f.year_start)] = f.season

    # competitions: the name of the latest season
    for f, pf in parsed:
        cur = plan.competitions.get(f.competition_code)
        if cur is None or f.year_start > cur.latest_year:
            plan.competitions[f.competition_code] = CompetitionPlan(
                f.competition_code,
                f.country_prefix,
                f.kind,
                pf.name or pf.title or f.competition_code,
                f.year_start,
            )
    seen: dict[tuple[str, str, str], str] = {}
    for c in plan.competitions.values():
        ident = (c.prefix, c.kind, c.name)
        if ident in seen:
            raise PlanError(
                f"{seen[ident]} and {c.code} have the same name {c.name!r} in {c.prefix}"
            )
        seen[ident] = c.code

    def aliased(prefix: str, raw: str) -> str:
        key = normalize_club_name(raw)
        return aliases.get((prefix, key), key)

    # Two names of one season that normalise to the same key are different clubs
    # (CD Ibiza and UD Ibiza, CSKA Sofia and CSKA 1948 Sofia). That key is
    # "contested", and the strict key is used for its names in every season.
    for f, pf in parsed:
        seen_keys: dict[str, set[str]] = {}
        for raw in {m.home for m in pf.matches} | {m.away for m in pf.matches}:
            seen_keys.setdefault(aliased(f.country_prefix, raw), set()).add(raw)
        for key, raws in seen_keys.items():
            if len(raws) == 1:
                continue
            if len({normalize_club_name(r) for r in raws}) > 1:
                raise PlanError(
                    f"{f.path}: the aliases merge {sorted(raws)}, which stand in one season"
                )
            plan.contested.setdefault((f.country_prefix, key), set()).update(raws)

    def key_of(prefix: str, raw: str) -> str:
        key = aliased(prefix, raw)
        if (prefix, key) in plan.contested:
            return strict_club_key(raw)
        return key

    # clubs: country + normalised name
    for f, pf in parsed:
        plan.seasons.add((f.competition_code, f.year_start, f.year_end))
        names = {m.home for m in pf.matches} | {m.away for m in pf.matches}
        keys: dict[str, str] = {}
        for raw in sorted(names):
            key = key_of(f.country_prefix, raw)
            if key in keys:
                raise PlanError(
                    f"{f.path}: {keys[key]!r} and {raw!r} are one club after normalising ({key!r}) but stand in one season"
                )
            keys[key] = raw
            club = plan.clubs.setdefault(
                (f.country_prefix, key), ClubPlan(f.country_prefix, key)
            )
            club.names.add(raw)
            if (f.year_start, raw) > club.latest:
                club.latest = (f.year_start, raw)
                club.name = raw

    # matches
    by_key: dict[tuple, MatchRow] = {}
    for f, pf in parsed:
        repo = _repo_of(f)
        for m in pf.matches:
            row = _match_row(f, repo, commits.get(repo, ""), m, key_of)
            key = (row.code, row.year_start, row.home, row.away, row.played_at)
            other = by_key.get(key)
            if other is not None:
                if (other.status, other.home_score, other.away_score) != (
                    row.status,
                    row.home_score,
                    row.away_score,
                ):
                    raise PlanError(
                        f"{f.path}:{m.line}: the match stands twice with different results (also line {other.ref.get('line')})"
                    )
                note = Note(row.code, row.year_start, DUPLICATE, _where(f, m.line))
                plan.notes.append(note)
                continue
            by_key[key] = row
            plan.matches.append(row)
    return plan


def _match_row(
    f: sources.SourceFile, repo: str, commit: str, m: footballtxt.ParsedMatch, key_of
) -> MatchRow:
    home = (f.country_prefix, key_of(f.country_prefix, m.home))
    away = (f.country_prefix, key_of(f.country_prefix, m.away))
    if home == away:
        raise PlanError(
            f"{f.path}:{m.line}: {m.home!r} and {m.away!r} are the same club"
        )
    time = m.time or "00:00"
    played_at = dt.datetime.combine(
        m.date, dt.time.fromisoformat(time), tzinfo=dt.timezone.utc
    )
    score = m.et or m.ft
    ref: dict = {
        "source": "openfootball",
        "repo": f.repo,
        "commit": commit[:7],
        "file": f"{f.path.parent.name}/{f.path.name}",
        "line": m.line,
    }
    if m.status != _STATUS[m.status]:
        ref["status"] = m.status
    for name, value in (("ft", m.ft), ("ht", m.ht), ("et", m.et), ("pens", m.pens)):
        if value is not None:
            ref[name] = list(value)
    if m.heading:
        ref["round"] = m.heading
    if not m.time:
        ref["time_known"] = False
    if m.venue:
        ref["venue"] = m.venue
    if m.attendance is not None:
        ref["attendance"] = m.attendance
    if m.note:
        ref["note"] = m.note
    return MatchRow(
        code=f.competition_code,
        year_start=f.year_start,
        home=home,
        away=away,
        played_at=played_at,
        matchday=m.matchday if m.matchday is not None and m.matchday < 32768 else None,
        status=_STATUS[m.status],
        home_score=score[0] if score else None,
        away_score=score[1] if score else None,
        ref=ref,
    )


def select_files(root: Path) -> list[sources.SourceFile]:
    chosen, _ = sources.select_primary(sources.discover(root))
    if not chosen:
        raise PlanError(f"no match files below {root}")
    return chosen


def summary(plan: Plan) -> str:
    by_status: dict[str, int] = {}
    for m in plan.matches:
        by_status[m.status] = by_status.get(m.status, 0) + 1
    years = [y for _, y, _ in plan.seasons]
    lines = [
        f"competitions {len(plan.competitions)}, countries {len(plan.countries)}, "
        f"seasons {len(plan.seasons)} ({min(years)}-{max(years)})",
        f"clubs {len(plan.clubs)}, matches {len(plan.matches)} "
        f"(spellings joined by club_aliases.csv: {plan.joined_by_alias()})",
        "status " + ", ".join(f"{k} {v}" for k, v in sorted(by_status.items())),
        f"not loaded: {plan.count(DUPLICATE)} duplicate lines, "
        f"{plan.count(NOT_KNOWN)} matches with a team not yet known, "
        f"{plan.count(GOAL)} goal lines, {plan.count(NOT_READ)} lines not understood",
    ]
    lines += [
        f"  {n.reason}: {n.where}"
        for n in plan.notes
        if n.reason in (NOT_KNOWN, NOT_READ)
    ]
    if plan.contested:
        lines.append(
            f"names kept apart because two of them share a key in one season "
            f"({len(plan.contested)} keys):"
        )
        for (prefix, _), raws in sorted(plan.contested.items()):
            lines.append(f"  {prefix}: " + " | ".join(sorted(raws)))
    return "\n".join(lines)


# ---------------------------------------------------------------- database


TABLES = ("countries", "competitions", "seasons", "clubs", "matches")
MATCH_UPDATE = ("matchday", "status", "home_score", "away_score", "external_ref")
MATCH_KEY = ("season_id", "home_club_id", "away_club_id", "match_date")


def load_reference(
    cur, plan: Plan, totals: dict[str, Counts]
) -> tuple[dict[tuple[str, int], int], dict[tuple[str, str], int]]:
    """Countries, competitions, seasons and clubs. Returns the ids of the
    seasons and of the clubs."""
    iso = {p: sources.COUNTRIES[p][1] for p in plan.countries}
    totals["countries"] = pitchdb.upsert(
        cur,
        "countries",
        ("name", "iso_code", "confederation"),
        [(sources.COUNTRIES[p][0], iso[p], CONFEDERATION) for p in sorted(iso)],
        ("iso_code",),
    )
    cur.execute(
        "SELECT iso_code, id FROM countries WHERE iso_code = ANY(%s)",
        (list(iso.values()),),
    )
    by_iso = dict(cur.fetchall())
    country_id = {p: by_iso[code] for p, code in iso.items()}
    ids = list(country_id.values())

    comps = sorted(plan.competitions.values(), key=lambda c: c.code)
    totals["competitions"] = pitchdb.upsert(
        cur,
        "competitions",
        ("country_id", "type", "name"),
        [(country_id[c.prefix], c.kind, c.name) for c in comps],
        ("country_id", "type", "name"),
    )
    cur.execute(
        "SELECT country_id, type::text, name, id FROM competitions WHERE country_id = ANY(%s)",
        (ids,),
    )
    found = {(c, t, n): i for c, t, n, i in cur.fetchall()}
    competition_id = {
        c.code: found[(country_id[c.prefix], c.kind, c.name)] for c in comps
    }

    totals["seasons"] = pitchdb.upsert(
        cur,
        "seasons",
        ("competition_id", "year_start", "year_end"),
        [(competition_id[c], ys, ye) for c, ys, ye in sorted(plan.seasons)],
        ("competition_id", "year_start"),
        ("year_end",),
    )
    cur.execute(
        "SELECT competition_id, year_start, id FROM seasons WHERE competition_id = ANY(%s)",
        (list(competition_id.values()),),
    )
    found = {(c, y): i for c, y, i in cur.fetchall()}
    season_id = {(c, ys): found[(competition_id[c], ys)] for c, ys, _ in plan.seasons}

    # A club that is already there is found by its key (else by its name) and
    # keeps its name; only external_ref grows.
    cur.execute(
        "SELECT country_id, name, external_ref FROM clubs WHERE country_id = ANY(%s)",
        (ids,),
    )
    by_key: dict[tuple[int, str], tuple[str, dict]] = {}
    by_name: dict[tuple[int, str], tuple[str, dict]] = {}
    for cid, name, ref in cur.fetchall():
        by_name[(cid, name)] = (name, ref or {})
        if ref and ref.get("key"):
            by_key[(cid, ref["key"])] = (name, ref)
    names: dict[tuple[str, str], str] = {}
    rows = []
    for (prefix, key), club in sorted(plan.clubs.items()):
        cid = country_id[prefix]
        name, ref = (
            by_key.get((cid, key)) or by_name.get((cid, club.name)) or (club.name, {})
        )
        names[(prefix, key)] = name
        ref = {
            **ref,
            "source": "openfootball",
            "key": key,
            "names": sorted(set(ref.get("names", [])) | club.names),
        }
        rows.append((name, cid, json.dumps(ref, ensure_ascii=False)))
    totals["clubs"] = pitchdb.upsert(
        cur,
        "clubs",
        ("name", "country_id", "external_ref"),
        rows,
        ("country_id", "name"),
        ("external_ref",),
    )
    cur.execute(
        "SELECT country_id, name, id FROM clubs WHERE country_id = ANY(%s)", (ids,)
    )
    found = {(c, n): i for c, n, i in cur.fetchall()}
    club_id = {k: found[(country_id[k[0]], name)] for k, name in names.items()}
    return season_id, club_id


def load_matches(conn, plan: Plan, season_id, club_id, total: Counts) -> None:
    """One transaction per season."""
    groups: dict[tuple[str, int], list[MatchRow]] = {}
    for m in plan.matches:
        groups.setdefault((m.code, m.year_start), []).append(m)
    for done, (key, matches) in enumerate(sorted(groups.items()), start=1):
        sid = season_id[key]
        rows = [
            (
                sid,
                club_id[m.home],
                club_id[m.away],
                m.played_at,
                m.matchday,
                m.status,
                m.home_score,
                m.away_score,
                json.dumps(m.ref, ensure_ascii=False),
            )
            for m in matches
        ]
        with conn.transaction(), conn.cursor() as cur:
            counts = pitchdb.upsert(
                cur,
                "matches",
                (*MATCH_KEY, *MATCH_UPDATE),
                rows,
                MATCH_KEY,
                MATCH_UPDATE,
            )
        total.add(counts)  # after the commit
        if done % 50 == 0 or done == len(groups):
            print(f"  seasons committed: {done}/{len(groups)}", flush=True)


def table_report(totals: dict[str, Counts]) -> str:
    lines = [f"{'table':<14}{'read':>8}{'inserted':>10}{'updated':>9}{'skipped':>9}"]
    for table, c in totals.items():
        lines.append(
            f"{table:<14}{c.read:>8}{c.inserted:>10}{c.updated:>9}{c.skipped:>9}"
        )
    return "\n".join(lines)


def load(args, plan: Plan) -> None:
    env = Path(args.env_file)
    password = os.environ.get("PGPASSWORD") or pitchdb.env_value(
        env, "ETL_WRITER_PASSWORD"
    )
    dbname = args.dbname or pitchdb.env_value(env, "POSTGRES_DB") or "postgres_pitch"
    totals = {table: Counts() for table in TABLES}
    with pitchdb.connect(args.host, args.port, dbname, USER, password) as conn:
        with conn.cursor() as cur:
            missing = pitchdb.missing_privileges(cur, TABLES)
        if missing:
            raise PlanError(
                f"{USER} cannot load, it lacks {'; '.join(missing)} (see db/seed/README.md)"
            )
        with conn.transaction(), conn.cursor() as cur:
            season_id, club_id = load_reference(cur, plan, totals)
        load_matches(conn, plan, season_id, club_id, totals["matches"])
    print(table_report(totals))


def run(args) -> None:
    root = Path(args.source_dir)
    lock = read_lock(Path(args.lock))
    if args.fetch:
        fetch_sources(root, lock)
    commits = verify_sources(root, lock, args.allow_other_commit)
    plan = build_plan(select_files(root), commits, load_aliases())
    codes = set(filter(None, (args.only or "").split(",")))
    seasons = set(filter(None, (args.season or "").split(",")))
    if codes or seasons:
        plan = plan.subset(codes, seasons)
    print(summary(plan), flush=True)
    if not args.dry_run:
        load(args, plan)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # club names on a non-UTF-8 console
        stream.reconfigure(errors="replace")
    p = argparse.ArgumentParser(
        description="Initial load of the OpenFootball club leagues and cups."
    )
    p.add_argument(
        "--source-dir",
        default=str(DEFAULT_SOURCE_DIR),
        help="where the cloned repositories are (default: db/seed/.openfootball)",
    )
    p.add_argument(
        "--lock",
        default=str(LOCK_FILE),
        help="the commits to read (default: db/seed/sources.lock)",
    )
    p.add_argument(
        "--fetch",
        action="store_true",
        help="clone what is missing and check out the locked commits",
    )
    p.add_argument(
        "--allow-other-commit",
        action="store_true",
        help="read repositories that are at another commit than the lock",
    )
    p.add_argument("--only", help="comma separated competition codes, e.g. en.1,de.1")
    p.add_argument("--season", help="comma separated seasons, e.g. 2024-25 or 2025")
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="build the plan and print it, write nothing",
    )
    p.add_argument("--host", default="localhost")
    p.add_argument(
        "--port", type=int, default=5000, help="the write endpoint of HAProxy"
    )
    p.add_argument("--dbname", help="default: POSTGRES_DB of the .env")
    p.add_argument(
        "--env-file",
        default=str(HERE.parents[1] / ".env"),
        help="the .env with ETL_WRITER_PASSWORD (or set PGPASSWORD)",
    )
    try:
        run(p.parse_args(argv))
    except (PlanError, sources.UnknownSourceError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
