"""Tests of db/seed/sources.py on a temporary tree whose file names are real
(the files are empty). No database and no network are needed.

    python3 -m unittest discover -s tests/seed -v        (or: make seed-test)
"""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "db" / "seed"))

import sources as S  # noqa: E402

NAMES = [
    # national repositories: leagues, cups, a Regionalliga and a Serie C group
    "england/2024-25/1-premierleague.txt",
    "england/2024-25/2-championship.txt",
    "england/2024-25/facup.txt",
    "england/2024-25/eflcup.txt",
    "england/archive/1880s/1888-89/1-footballleague.txt",
    "deutschland/2024-25/1-bundesliga.txt",
    "deutschland/2024-25/4-regionalliga-bayern.txt",
    "deutschland/2024-25/cup.txt",
    "italy/2024-25/3-seriec_a.txt",
    "espana/2024-25/1-liga.txt",
    # the same German leagues again from openliga: the main file wins, de.3 is only there
    "deutschland/openliga/2024-25_de.1.txt",
    "deutschland/openliga/2024-25_de.3.txt",
    "deutschland/openliga/2024-25_de.cup.txt",
    # europe: season and calendar-year files
    "europe/france/2024-25_fr1.txt",
    "europe/france/2024-25_frcup.txt",
    "europe/scotland/2024-25_sco1.txt",
    "europe/sweden/2025_se3s.txt",
    # never matches
    "england/2024-25/.conf.txt",
    "england/2024-25/README.md",
    "england/2024-25/1-premierleague-full.txt",
    "england/2024-25/squads/arsenal.txt",
    "europe/france/2024-25_fr1-full.txt",
    "europe/rsssf/2024-25_xx1.txt",
    "england/rsssf/1888-89.txt",
]


def make_tree(root, names):
    for n in names:
        p = Path(root) / n
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("")


class Discovery(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        make_tree(self.root, NAMES)
        self.files = S.discover(self.root)
        self.by_path = {f.path.relative_to(self.root).as_posix(): f for f in self.files}

    def test_nothing_that_is_not_a_match_file_is_found(self):
        found = set(self.by_path)
        for n in NAMES[17:]:
            self.assertNotIn(n, found, n)
        self.assertEqual(len(self.files), 17)

    def test_national_league_and_cup_codes(self):
        f = self.by_path
        self.assertEqual(
            (
                f["england/2024-25/1-premierleague.txt"].competition_code,
                f["england/2024-25/1-premierleague.txt"].tier,
            ),
            ("en.1", 1),
        )
        self.assertEqual(
            f["england/2024-25/2-championship.txt"].competition_code, "en.2"
        )
        self.assertEqual(
            (
                f["england/2024-25/facup.txt"].competition_code,
                f["england/2024-25/facup.txt"].kind,
            ),
            ("en.facup", "cup"),
        )
        self.assertEqual(f["england/2024-25/eflcup.txt"].competition_code, "en.eflcup")
        self.assertEqual(
            (
                f["deutschland/2024-25/cup.txt"].competition_code,
                f["deutschland/2024-25/cup.txt"].tier,
            ),
            ("de.cup", None),
        )
        self.assertEqual(f["espana/2024-25/1-liga.txt"].competition_code, "es.1")

    def test_groups(self):
        f = self.by_path
        self.assertEqual(
            (
                f["deutschland/2024-25/4-regionalliga-bayern.txt"].competition_code,
                f["deutschland/2024-25/4-regionalliga-bayern.txt"].group,
            ),
            ("de.4.bayern", "bayern"),
        )
        self.assertEqual(f["italy/2024-25/3-seriec_a.txt"].competition_code, "it.3.a")
        self.assertEqual(f["europe/sweden/2025_se3s.txt"].competition_code, "se.3.s")

    def test_archive_of_england(self):
        f = self.by_path["england/archive/1880s/1888-89/1-footballleague.txt"]
        self.assertEqual(
            (f.competition_code, f.season, f.year_start, f.year_end),
            ("en.1", "1888-89", 1888, 1889),
        )

    def test_europe_codes_and_countries(self):
        f = self.by_path
        self.assertEqual(f["europe/france/2024-25_fr1.txt"].competition_code, "fr.1")
        self.assertEqual(
            f["europe/france/2024-25_frcup.txt"].competition_code, "fr.cup"
        )
        self.assertEqual(
            f["europe/scotland/2024-25_sco1.txt"].country, ("Scotland", "SCO")
        )
        self.assertEqual(
            f["england/2024-25/1-premierleague.txt"].country, ("England", "ENG")
        )

    def test_calendar_year_season(self):
        f = self.by_path["europe/sweden/2025_se3s.txt"]
        self.assertEqual((f.season, f.year_start, f.year_end), ("2025", 2025, 2025))

    def test_openliga_files(self):
        f = self.by_path["deutschland/openliga/2024-25_de.3.txt"]
        self.assertEqual(
            (f.competition_code, f.tier, f.priority), ("de.3", 3, S.PRIORITY_OPENLIGA)
        )
        self.assertEqual(
            self.by_path["deutschland/openliga/2024-25_de.cup.txt"].kind, "cup"
        )


class Selection(unittest.TestCase):
    def test_the_main_file_wins_over_openliga(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_tree(tmp, NAMES)
            chosen, skipped = S.select_primary(S.discover(tmp))
        chosen_keys = {(f.competition_code, f.season): f for f in chosen}
        self.assertEqual(chosen_keys[("de.1", "2024-25")].repo, "deutschland")
        self.assertEqual(chosen_keys[("de.cup", "2024-25")].repo, "deutschland")
        self.assertEqual(chosen_keys[("de.3", "2024-25")].repo, "deutschland/openliga")
        self.assertEqual(
            sorted((f.competition_code, f.repo) for f in skipped),
            [("de.1", "deutschland/openliga"), ("de.cup", "deutschland/openliga")],
        )

    def test_one_file_per_competition_and_season(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_tree(tmp, NAMES)
            chosen, _ = S.select_primary(S.discover(tmp))
        keys = [(f.competition_code, f.season) for f in chosen]
        self.assertEqual(len(keys), len(set(keys)))

    def test_two_files_of_the_same_priority_are_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_tree(
                tmp,
                [
                    "england/2024-25/1-premierleague.txt",
                    "england/archive/2020s/2024-25/1-premier.txt",
                ],
            )
            with self.assertRaises(S.UnknownSourceError):
                S.select_primary(S.discover(tmp))


class Strictness(unittest.TestCase):
    def test_an_unknown_name_is_an_error_not_a_skip(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_tree(tmp, ["england/2024-25/surprise.txt"])
            with self.assertRaises(S.UnknownSourceError):
                S.discover(tmp)

    def test_an_unknown_country_prefix_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_tree(tmp, ["europe/atlantis/2024-25_zz1.txt"])
            with self.assertRaises(S.UnknownSourceError):
                S.discover(tmp)

    def test_a_missing_directory_gives_no_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(S.discover(tmp), [])


class Seasons(unittest.TestCase):
    def test_season_years(self):
        self.assertEqual(S.season_years("2024-25"), (2024, 2025))
        self.assertEqual(S.season_years("1999-00"), (1999, 2000))
        self.assertEqual(S.season_years("2025"), (2025, 2025))


class Countries(unittest.TestCase):
    def test_codes_are_three_letters_and_unique(self):
        codes = [code for _, code in S.COUNTRIES.values()]
        self.assertTrue(all(len(c) == 3 and c.isupper() for c in codes))
        self.assertEqual(len(codes), len(set(codes)))

    def test_british_nations_use_the_fifa_codes(self):
        self.assertEqual(
            [S.COUNTRIES[p][1] for p in ("en", "sco", "wal", "nir")],
            ["ENG", "SCO", "WAL", "NIR"],
        )


if __name__ == "__main__":
    unittest.main()
