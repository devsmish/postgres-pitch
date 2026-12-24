"""Parser for the Football.TXT files of OpenFootball (CC0), matches only.

Pure Python, no database: the loader (bulk_load.py) takes ParsedMatch objects
from here. Everything this module knows about the format was read from the data
(and checked against the JSON files that OpenFootball generates from the same
sources), not from a specification.

A file looks like this (two layouts of a match line exist, see parse_match_line)::

    = English Premier League 2024/25

    # Date       Fri Aug 16 2024 - Sun May 25 2025 (282d)
    # Teams      20
    # Matches    380

    ▪ Matchday 1
      Fri Aug 16 2024
        20:00  Manchester United FC    v Fulham FC                1-0 (0-0)
      Sat Aug 17
        12:30  Ipswich Town FC         v Liverpool FC             0-2 (0-0)
               Everton FC              v Brighton & Hove Albion   0-3 (0-1)

Score notation. The first number pair of a result is a different thing in
different shapes:

  1-0 (0-0)                    full time 1-0, half time 0-0
  3-2 a.e.t. (1-1, 1-0)        after extra time 3-2, full time 1-1, half time 1-0
  0-1 a.e.t. (0-0)             after extra time 0-1, full time 0-0
  4-5 pen. 3-3 a.e.t. (2-2, 0-1)
                               penalty shoot-out 4-5, after extra time 3-3,
                               full time 2-2, half time 0-1
  10-9 pen. (1-1, 0-1)         shoot-out 10-9 after a draw 1-1 (half time 0-1)

so with "a.e.t." or "pen." the pair in brackets starts with the full-time score.

The year of a date is not always written. It is resolved from the previous date
(the candidate year closest to it), and for the first date from the title.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from pathlib import Path

MONTHS = {
    m: i
    for i, m in enumerate(
        (
            "jan",
            "feb",
            "mar",
            "apr",
            "may",
            "jun",
            "jul",
            "aug",
            "sep",
            "oct",
            "nov",
            "dec",
        ),
        1,
    )
}

_SCORE = r"\d+-\d+"
_RES = rf"{_SCORE}(?:\s+(?:pen\.|a\.e\.t\.))?(?:\s+{_SCORE}\s+a\.e\.t\.)?(?:\s*\(\s*{_SCORE}(?:\s*,\s*{_SCORE})?\s*\))?"

TITLE_RE = re.compile(r"^=\s*(?P<name>.*?)\s+(?P<y1>\d{4})(?:/(?P<y2>\d{2,4}))?\s*$")
COMMENT_RE = re.compile(r"^#\s*(?P<key>[A-Za-z]+)\s+(?P<value>.*?)\s*$")
HEADING_RE = re.compile(r"^\s*[▪»]+\s*(?P<text>.*?)\s*$")
DATE_RE = re.compile(
    r"^\s*(?:(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*[.,]?\s+)?"
    r"(?P<mon>Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*[ /](?P<day>\d{1,2})(?:\s+(?P<year>\d{4}))?\s*(?:#.*)?$"
)
TIME_RE = re.compile(r"^(?P<h>\d{1,2})[:.](?P<m>\d{2})\s+")
NOTE_RE = re.compile(r"\s*\[(?P<note>[^\]]*)\]\s*$")
VENUE_RE = re.compile(r"\s+@\s+(?P<venue>.+?)(?:,?\s+Att:\s*(?P<att>[\d.,]+))?\s*$")
COMMENT_TAIL_RE = re.compile(r"\s+#.*$")
AET_RE = re.compile(r"\s*\(aet\)\s*$")
# "1-1 aet (1-1, 0-1), 4-5 pen" (the cup files of deutschland/openliga) is the same as "4-5 pen. 1-1 a.e.t. (1-1, 0-1)"
ALT_AET_RE = re.compile(
    rf"(?P<s>{_SCORE})\s+aet(?P<paren>\s*\([^)]*\))?(?:\s*,\s*(?P<p>{_SCORE})\s+pen\.?)?\s*$"
)
RES_END_RE = re.compile(rf"^(?P<head>.+?)\s+(?P<res>{_RES})$")
NEW_STYLE_RE = re.compile(r"^(?P<home>.+?)\s+v\s+(?P<away>.+)$")
OLD_STYLE_RE = re.compile(
    rf"^(?P<home>\S.*?)\s{{2,}}(?P<mid>{_RES}|-|w/o)\s+(?P<away>\S.*)$"
)
RES_PARTS_RE = re.compile(
    rf"^(?P<s1>{_SCORE})(?:\s+(?P<k1>pen\.|a\.e\.t\.))?(?:\s+(?P<s2>{_SCORE})\s+(?P<k2>a\.e\.t\.))?(?:\s*\(\s*(?P<p1>{_SCORE})(?:\s*,\s*(?P<p2>{_SCORE}))?\s*\))?$"
)

_STATUS_WORDS = (
    ("cancel", "cancelled"),
    ("postpon", "postponed"),
    ("abandon", "abandoned"),
    ("award", "awarded"),
)
_MATCHDAY_RES = (
    re.compile(r"(\d+)\.\s*(?:Spieltag|Round|Runde)\b"),
    re.compile(r"\bMatchday\s+(\d+)\b"),
    re.compile(r"\bRound\s+(\d+)\b"),
    re.compile(r"\bRegular Season\s*-\s*(\d+)\b"),
)

Score = tuple[int, int]


@dataclass(frozen=True)
class ParsedMatch:
    """One match line. Scores are (home, away); status is one of finished,
    scheduled, postponed, cancelled, abandoned, awarded, walkover."""

    line: int
    date: dt.date
    time: str | None
    home: str
    away: str
    status: str
    ft: Score | None = None
    ht: Score | None = None
    et: Score | None = None
    pens: Score | None = None
    heading: str | None = None
    matchday: int | None = None
    note: str | None = None
    venue: str | None = None
    attendance: int | None = None


@dataclass
class ParsedFile:
    title: str | None = None
    name: str | None = None
    year_start: int | None = None
    year_end: int | None = None
    expected_matches: int | None = None
    expected_teams: int | None = None
    matches: list[ParsedMatch] = field(default_factory=list)
    unparsed: list[tuple[int, str]] = field(default_factory=list)
    weekday_mismatches: int = 0


def _score(text: str) -> Score:
    a, b = text.split("-")
    return int(a), int(b)


def parse_result(res: str) -> dict[str, Score | None]:
    """The ft / ht / et / pens scores of a result string (see the module docstring)."""
    m = RES_PARTS_RE.match(res.strip())
    if not m:
        raise ValueError(f"not a result: {res!r}")
    s1, k1, s2, k2 = m["s1"], m["k1"], m["s2"], m["k2"]
    paren = [_score(p) for p in (m["p1"], m["p2"]) if p]
    out: dict[str, Score | None] = {"ft": None, "ht": None, "et": None, "pens": None}
    if k1 or k2:
        if k1 == "pen.":
            out["pens"] = _score(s1)
            if k2:
                out["et"] = _score(s2)
        else:
            out["et"] = _score(s1)
        out["ft"] = paren[0] if paren else None
        out["ht"] = paren[1] if len(paren) > 1 else None
    else:
        out["ft"] = _score(s1)
        out["ht"] = paren[0] if paren else None
    return out


def matchday_from_heading(heading: str | None) -> int | None:
    if not heading:
        return None
    for rx in _MATCHDAY_RES:
        m = rx.search(heading)
        if m:
            return int(m.group(1))
    return None


def resolve_date(
    month: int,
    day: int,
    year: int | None,
    previous: dt.date | None,
    fallback_year: int | None,
) -> dt.date:
    """The date of a line. An explicit year wins. Otherwise the year closest to
    the previous date is taken (this handles the turn of the year and a match
    that was played earlier than the one above it); for the first date the
    season start in the title is used: July to December belong to the first year."""
    if year is not None:
        return dt.date(year, month, day)
    if previous is not None:
        best = None
        for y in (previous.year - 1, previous.year, previous.year + 1):
            try:
                cand = dt.date(y, month, day)
            except ValueError:
                continue
            if best is None or abs((cand - previous).days) < abs(
                (best - previous).days
            ):
                best = cand
        if best is not None:
            return best
    if fallback_year is None:
        raise ValueError("no year for the first date")
    return dt.date(fallback_year + (1 if month < 7 else 0), month, day)


def parse_match_line(text: str) -> dict | None:
    """Split a match line (time already removed or not) into its parts, or None
    if the line is not a match. Two layouts exist:

        Team A      v Team B      1-0 (0-0)     (newer files)
        Team A      1-0 (0-0)     Team B        (older files, also: "-" and "w/o")
    """
    body = COMMENT_TAIL_RE.sub("", text.strip())
    time = None
    tm = TIME_RE.match(body)
    if tm:
        time = f"{int(tm['h']):02d}:{tm['m']}"
        body = body[tm.end() :].strip()

    venue = attendance = None
    vm = VENUE_RE.search(body)
    if vm:
        venue = vm["venue"].strip() or None
        if vm["att"]:
            attendance = int(re.sub(r"[.,]", "", vm["att"]))
        body = body[: vm.start()].strip()

    note = None
    nm = NOTE_RE.search(body)
    if nm:
        note = nm["note"].strip() or None
        body = body[: nm.start()].strip()
    alt = ALT_AET_RE.search(body)
    if alt:
        canonical = (
            f"{alt['p']} pen. {alt['s']} a.e.t." if alt["p"] else f"{alt['s']} a.e.t."
        )
        body = f"{body[: alt.start()]}{canonical}{alt['paren'] or ''}".strip()
    aet = False
    am = AET_RE.search(body)
    if am:
        aet = True
        body = body[: am.start()].strip()
    if not body:
        return None

    home = away = None
    res = None
    mid = None
    if re.search(r"\s+v\s+", body):
        rm = RES_END_RE.match(body)
        head = body
        if rm:
            head, res = rm["head"], rm["res"]
        nm2 = NEW_STYLE_RE.match(head)
        if not nm2:
            return None
        home, away = nm2["home"].strip(), nm2["away"].strip()
        if "  " in away:  # a result-like tail that is not a result: not a match line
            return None
    else:
        om = OLD_STYLE_RE.match(body)
        if not om:
            return None
        home, away, mid = om["home"].strip(), om["away"].strip(), om["mid"]
        if mid not in ("-", "w/o"):
            res = mid
    if not home or not away:
        return None
    return {
        "time": time,
        "home": home,
        "away": away,
        "res": res,
        "walkover": mid == "w/o",
        "aet": aet,
        "note": note,
        "venue": venue,
        "attendance": attendance,
    }


def _status(parts: dict, scores: dict[str, Score | None]) -> str:
    note = (parts["note"] or "").lower()
    for key, status in _STATUS_WORDS:
        if key in note:
            return status
    if parts["walkover"]:
        return "walkover"
    if any(scores.values()):
        return "finished"
    return "scheduled"


def parse_text(text: str) -> ParsedFile:
    pf = ParsedFile()
    heading: str | None = None
    previous: dt.date | None = None
    current: dt.date | None = None
    current_time: str | None = None

    for no, raw in enumerate(text.splitlines(), 1):
        line = raw.rstrip("\r\n").replace("\t", " ")
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("="):
            tm = TITLE_RE.match(stripped)
            pf.title = stripped.lstrip("=").strip()
            if tm:
                pf.name = tm["name"]
                pf.year_start = int(tm["y1"])
                y2 = tm["y2"]
                pf.year_end = (
                    (int(y2) if len(y2) == 4 else pf.year_start // 100 * 100 + int(y2))
                    if y2
                    else pf.year_start
                )
                if y2 and pf.year_end < pf.year_start:
                    pf.year_end += 100
            continue
        if stripped.startswith("#"):
            cm = COMMENT_RE.match(stripped)
            if cm:
                key, value = cm["key"].lower(), cm["value"]
                if key == "matches" and value.isdigit():
                    pf.expected_matches = int(value)
                elif key == "teams" and value.isdigit():
                    pf.expected_teams = int(value)
            continue
        hm = HEADING_RE.match(line)
        if hm:
            heading = hm["text"] or None
            continue
        dm = DATE_RE.match(line)
        if dm:
            try:
                current = resolve_date(
                    MONTHS[dm["mon"].lower()],
                    int(dm["day"]),
                    int(dm["year"]) if dm["year"] else None,
                    previous,
                    pf.year_start,
                )
            except ValueError:
                pf.unparsed.append((no, stripped))
                continue
            previous = current
            current_time = None
            continue

        parts = parse_match_line(line)
        if parts is None or current is None:
            pf.unparsed.append((no, stripped))
            continue
        if parts["time"]:
            current_time = parts["time"]
        scores = {"ft": None, "ht": None, "et": None, "pens": None}
        if parts["res"]:
            scores = parse_result(parts["res"])
        if parts["aet"] and scores["ft"] is not None and scores["et"] is None:
            # "1-0 Sunderland (aet)": the score is the one after extra time
            scores["et"], scores["ft"] = scores["ft"], None
        pf.matches.append(
            ParsedMatch(
                line=no,
                date=current,
                time=current_time,
                home=parts["home"],
                away=parts["away"],
                status=_status(parts, scores),
                ft=scores["ft"],
                ht=scores["ht"],
                et=scores["et"],
                pens=scores["pens"],
                heading=heading,
                matchday=matchday_from_heading(heading),
                note=parts["note"],
                venue=parts["venue"],
                attendance=parts["attendance"],
            )
        )
    return pf


def parse_file(path: str | Path) -> ParsedFile:
    return parse_text(Path(path).read_text(encoding="utf-8"))
