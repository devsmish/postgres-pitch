"""Which OpenFootball files hold matches, and what competition and country each is.

Everything here was read from the layout of the repositories england,
deutschland, espana, italy and europe (see DATA_SOURCES.md), not from a
specification. The loader (bulk_load.py) calls discover() and select_primary().

File layouts:

  england, deutschland, espana, italy:
      <season>/<tier>-<name>.txt   league, e.g. 2024-25/1-premierleague.txt
      <season>/cup.txt             cup (england: facup.txt and eflcup.txt)
      archive/<decade>/<season>/   england only, same names as above
  deutschland/openliga/<season>_<code>.txt   de.1, de.2, de.3, de.cup
  europe/<country>/<season>_<code>.txt       code like fr1, frcup, sco1, se3s

A season is "2024-25" or, for leagues played in a calendar year, "2025".

Not matches, so never discovered: squads/ and rsssf/ directories, .conf.txt,
README and NOTES files, and the *-full files (the same matches again, with line-ups).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

# prefix of the competition code -> (country name, code). The four British
# nations use the FIFA codes (they have no ISO 3166-1 alpha-3 code of their own);
# Kosovo has no official code, XKX is the one in common use.
COUNTRIES: dict[str, tuple[str, str]] = {
    "en": ("England", "ENG"),
    "de": ("Germany", "DEU"),
    "es": ("Spain", "ESP"),
    "it": ("Italy", "ITA"),
    "al": ("Albania", "ALB"),
    "ad": ("Andorra", "AND"),
    "am": ("Armenia", "ARM"),
    "az": ("Azerbaijan", "AZE"),
    "by": ("Belarus", "BLR"),
    "ba": ("Bosnia and Herzegovina", "BIH"),
    "bg": ("Bulgaria", "BGR"),
    "hr": ("Croatia", "HRV"),
    "cy": ("Cyprus", "CYP"),
    "cz": ("Czech Republic", "CZE"),
    "dk": ("Denmark", "DNK"),
    "ee": ("Estonia", "EST"),
    "fo": ("Faroe Islands", "FRO"),
    "fi": ("Finland", "FIN"),
    "fr": ("France", "FRA"),
    "ge": ("Georgia", "GEO"),
    "gi": ("Gibraltar", "GIB"),
    "gr": ("Greece", "GRC"),
    "hu": ("Hungary", "HUN"),
    "is": ("Iceland", "ISL"),
    "ie": ("Ireland", "IRL"),
    "kos": ("Kosovo", "XKX"),
    "lv": ("Latvia", "LVA"),
    "li": ("Liechtenstein", "LIE"),
    "lt": ("Lithuania", "LTU"),
    "lu": ("Luxembourg", "LUX"),
    "mt": ("Malta", "MLT"),
    "md": ("Moldova", "MDA"),
    "me": ("Montenegro", "MNE"),
    "nl": ("Netherlands", "NLD"),
    "mk": ("North Macedonia", "MKD"),
    "nir": ("Northern Ireland", "NIR"),
    "no": ("Norway", "NOR"),
    "pl": ("Poland", "POL"),
    "pt": ("Portugal", "PRT"),
    "ro": ("Romania", "ROU"),
    "ru": ("Russia", "RUS"),
    "sm": ("San Marino", "SMR"),
    "sco": ("Scotland", "SCO"),
    "rs": ("Serbia", "SRB"),
    "sk": ("Slovakia", "SVK"),
    "si": ("Slovenia", "SVN"),
    "se": ("Sweden", "SWE"),
    "ch": ("Switzerland", "CHE"),
    "tr": ("Turkey", "TUR"),
    "ua": ("Ukraine", "UKR"),
    "wal": ("Wales", "WAL"),
}

NATIONAL_REPOS = {"england": "en", "deutschland": "de", "espana": "es", "italy": "it"}

# lower number wins when two files hold the same competition and season
PRIORITY_MAIN = 1
PRIORITY_OPENLIGA = 2

SEASON_DIR_RE = re.compile(r"^\d{4}-\d{2}$")
NATIONAL_LEAGUE_RE = re.compile(r"^(?P<tier>\d)-(?P<name>[a-z0-9_-]+)\.txt$")
GROUP_RE = re.compile(r"^(?:regionalliga-|seriec_)(?P<group>[a-z]+)$")
NATIONAL_CUPS = {"cup.txt": "cup", "facup.txt": "facup", "eflcup.txt": "eflcup"}
OPENLIGA_RE = re.compile(r"^(?P<season>\d{4}-\d{2})_(?P<code>de\.(?:1|2|3|cup))\.txt$")
EUROPE_FILE_RE = re.compile(
    r"^(?P<season>\d{4}(?:-\d{2})?)_(?P<code>[a-z]+?(?:cup|\d+[a-z]*))\.txt$"
)
EUROPE_CODE_RE = re.compile(
    r"^(?P<cc>[a-z]+?)(?:(?P<cup>cup)|(?P<tier>\d+)(?P<group>[a-z]*))$"
)


class UnknownSourceError(ValueError):
    """A file that looks like a match file but is not in the known layout."""


@dataclass(frozen=True)
class SourceFile:
    path: Path
    repo: str
    season: str  # "2024-25" or "2025"
    year_start: int
    year_end: int
    competition_code: str  # "en.1", "de.4.bayern", "fr.cup", "se.3.s"
    country_prefix: str  # key of COUNTRIES
    kind: str  # "league" or "cup"
    tier: int | None  # None for cups
    group: str | None  # region of a Regionalliga, group of a Serie C, ...
    priority: int

    @property
    def country(self) -> tuple[str, str]:
        return COUNTRIES[self.country_prefix]


def season_years(season: str) -> tuple[int, int]:
    """(year_start, year_end) of "2024-25" -> (2024, 2025) and "2025" -> (2025, 2025)."""
    if "-" in season:
        start = int(season[:4])
        return start, start + 1
    return int(season), int(season)


def _make(
    path: Path,
    repo: str,
    season: str,
    prefix: str,
    code: str,
    kind: str,
    tier: int | None,
    group: str | None,
    priority: int,
) -> SourceFile:
    if prefix not in COUNTRIES:
        raise UnknownSourceError(
            f"{path}: the country prefix {prefix!r} is not in COUNTRIES"
        )
    start, end = season_years(season)
    return SourceFile(
        path, repo, season, start, end, code, prefix, kind, tier, group, priority
    )


def _skipped(name: str) -> bool:
    return (
        name.startswith(".")
        or name.upper().startswith(("README", "NOTES"))
        or name.endswith("-full.txt")
        or not name.endswith(".txt")
    )


def _national_season_dir(
    repo_dir: Path, season_dir: Path, repo: str, prefix: str
) -> list[SourceFile]:
    out = []
    for f in sorted(season_dir.glob("*.txt")):
        if _skipped(f.name):
            continue
        if f.name in NATIONAL_CUPS:
            out.append(
                _make(
                    f,
                    repo,
                    season_dir.name,
                    prefix,
                    f"{prefix}.{NATIONAL_CUPS[f.name]}",
                    "cup",
                    None,
                    None,
                    PRIORITY_MAIN,
                )
            )
            continue
        m = NATIONAL_LEAGUE_RE.match(f.name)
        if not m:
            raise UnknownSourceError(f"{f}: not a known file name of {repo}")
        tier = int(m["tier"])
        gm = GROUP_RE.match(m["name"])
        group = gm["group"] if gm else None
        code = f"{prefix}.{tier}" + (f".{group}" if group else "")
        out.append(
            _make(
                f,
                repo,
                season_dir.name,
                prefix,
                code,
                "league",
                tier,
                group,
                PRIORITY_MAIN,
            )
        )
    return out


def _discover_national(root: Path, repo: str, prefix: str) -> list[SourceFile]:
    repo_dir = root / repo
    out: list[SourceFile] = []
    if not repo_dir.is_dir():
        return out
    season_dirs = [
        d for d in repo_dir.iterdir() if d.is_dir() and SEASON_DIR_RE.match(d.name)
    ]
    archive = repo_dir / "archive"
    if archive.is_dir():
        season_dirs += [
            d
            for decade in archive.iterdir()
            if decade.is_dir()
            for d in decade.iterdir()
            if d.is_dir() and SEASON_DIR_RE.match(d.name)
        ]
    for season_dir in sorted(season_dirs):
        out += _national_season_dir(repo_dir, season_dir, repo, prefix)
    openliga = repo_dir / "openliga"
    if openliga.is_dir():
        for f in sorted(openliga.glob("*.txt")):
            if _skipped(f.name):
                continue
            m = OPENLIGA_RE.match(f.name)
            if not m:
                raise UnknownSourceError(f"{f}: not a known file name of openliga")
            code = m["code"]
            kind = "cup" if code.endswith("cup") else "league"
            tier = None if kind == "cup" else int(code.split(".")[1])
            out.append(
                _make(
                    f,
                    "deutschland/openliga",
                    m["season"],
                    prefix,
                    code,
                    kind,
                    tier,
                    None,
                    PRIORITY_OPENLIGA,
                )
            )
    return out


def _discover_europe(root: Path) -> list[SourceFile]:
    out: list[SourceFile] = []
    europe = root / "europe"
    if not europe.is_dir():
        return out
    for country_dir in sorted(
        d for d in europe.iterdir() if d.is_dir() and d.name != "rsssf"
    ):
        for f in sorted(country_dir.glob("*.txt")):
            if _skipped(f.name):
                continue
            fm = EUROPE_FILE_RE.match(f.name)
            if not fm:
                raise UnknownSourceError(f"{f}: not a known file name of europe")
            cm = EUROPE_CODE_RE.match(fm["code"])
            if not cm:
                raise UnknownSourceError(f"{f}: not a known competition code")
            prefix = cm["cc"]
            if cm["cup"]:
                code, kind, tier, group = f"{prefix}.cup", "cup", None, None
            else:
                tier = int(cm["tier"])
                group = cm["group"] or None
                code, kind = (
                    f"{prefix}.{tier}" + (f".{group}" if group else ""),
                    "league",
                )
            out.append(
                _make(
                    f,
                    f"europe/{country_dir.name}",
                    fm["season"],
                    prefix,
                    code,
                    kind,
                    tier,
                    group,
                    PRIORITY_MAIN,
                )
            )
    return out


def discover(root: str | Path) -> list[SourceFile]:
    """All match files below root (the directory that holds the cloned repositories)."""
    root = Path(root)
    out: list[SourceFile] = []
    for repo, prefix in NATIONAL_REPOS.items():
        out += _discover_national(root, repo, prefix)
    out += _discover_europe(root)
    return sorted(
        out, key=lambda s: (s.competition_code, s.year_start, s.priority, str(s.path))
    )


def select_primary(
    files: list[SourceFile],
) -> tuple[list[SourceFile], list[SourceFile]]:
    """One file for every (competition, season): the one with the lowest priority
    number. Returns (chosen, skipped); a tie between two files of the same
    priority is an error, because it would load a competition twice."""
    best: dict[tuple[str, str], SourceFile] = {}
    skipped: list[SourceFile] = []
    for f in files:
        key = (f.competition_code, f.season)
        cur = best.get(key)
        if cur is None:
            best[key] = f
        elif f.priority < cur.priority:
            skipped.append(cur)
            best[key] = f
        elif f.priority == cur.priority:
            raise UnknownSourceError(
                f"two files for {key[0]} {key[1]} with the same priority: {cur.path} and {f.path}"
            )
        else:
            skipped.append(f)
    chosen = sorted(best.values(), key=lambda s: (s.competition_code, s.year_start))
    return chosen, skipped
