"""Tests of the plan that db/seed/bulk_load.py builds before it touches the
database, on small synthetic files. No database and no network are needed.

    python3 -m unittest discover -s tests/seed -v        (or: make seed-test)
"""

import datetime as dt
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "db" / "seed"), str(ROOT / "scripts" / "lib")]

import bulk_load as bl  # noqa: E402
import pitchdb  # noqa: E402
import sources  # noqa: E402

DAY = "Sat Aug 17"


class PlanCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def source(self, *lines, season="2024-25", code="en.1", title="Test League"):
        """A synthetic match file and its description."""
        start, end = sources.season_years(season)
        path = self.root / season / f"{code}.txt"
        path.parent.mkdir(exist_ok=True)
        body = "\n".join(f"  {line}" for line in lines)
        path.write_text(
            f"= {title} {season.replace('-', '/')}\n\n"
            f"▪ Matchday 3\n{DAY} {start}\n{body}\n",
            encoding="utf-8",
        )
        return sources.SourceFile(
            path=path,
            repo="england",
            season=season,
            year_start=start,
            year_end=end,
            competition_code=code,
            country_prefix=code.split(".")[0],
            kind="league",
            tier=1,
            group=None,
            priority=1,
        )

    def plan(self, *files, aliases=None):
        return bl.build_plan(list(files), {"england": "0123456789"}, aliases)


class Matches(PlanCase):
    def test_time_is_stored_as_utc_and_a_missing_time_is_marked(self):
        # a line without a time keeps the time of the line above, so it comes first
        plan = self.plan(
            self.source("       Gamma v Delta", "12:30  Alpha v Beta  1-0 (0-0)")
        )
        untimed, timed = plan.matches
        self.assertEqual(
            timed.played_at, dt.datetime(2024, 8, 17, 12, 30, tzinfo=dt.timezone.utc)
        )
        self.assertNotIn("time_known", timed.ref)
        self.assertEqual(untimed.played_at.time(), dt.time(0, 0))
        self.assertIs(untimed.ref["time_known"], False)
        self.assertEqual((timed.matchday, timed.ref["round"]), (3, "Matchday 3"))
        self.assertEqual(timed.ref["file"], "2024-25/en.1.txt")
        self.assertEqual(timed.ref["commit"], "0123456")

    def test_the_score_is_the_one_at_the_end_of_play(self):
        plan = self.plan(self.source("Alpha v Beta  4-5 pen. 3-3 a.e.t. (2-2, 0-1)"))
        match = plan.matches[0]
        self.assertEqual((match.home_score, match.away_score), (3, 3))
        self.assertEqual(match.ref["ft"], [2, 2])
        self.assertEqual(match.ref["pens"], [4, 5])

    def test_awarded_is_finished_and_abandoned_is_cancelled(self):
        plan = self.plan(
            self.source("Alpha v Beta  3-0 [awarded]", "Gamma v Delta  1-0 [abandoned]")
        )
        self.assertEqual(
            [(m.status, m.ref["status"]) for m in plan.matches],
            [("finished", "awarded"), ("cancelled", "abandoned")],
        )

    def test_a_line_written_twice_is_loaded_once(self):
        line = "Alpha v Beta  1-0 (0-0)"
        plan = self.plan(self.source(line, line))
        self.assertEqual(len(plan.matches), 1)
        self.assertEqual(plan.count(bl.DUPLICATE), 1)

    def test_two_lines_of_one_match_that_disagree_stop_the_load(self):
        source = self.source("Alpha v Beta  1-0 (0-0)", "Alpha v Beta  2-0 (0-0)")
        with self.assertRaisesRegex(bl.PlanError, "different results"):
            self.plan(source)

    def test_a_team_not_yet_known_is_reported_and_not_loaded(self):
        plan = self.plan(self.source("Alpha v Beta", "N.N. v Gamma"))
        self.assertEqual(len(plan.matches), 1)
        self.assertEqual(plan.count(bl.NOT_KNOWN), 1)
        self.assertEqual(sorted(key for _, key in plan.clubs), ["alpha", "beta"])
        self.assertIn("england/2024-25/en.1.txt:", bl.summary(plan))


class Clubs(PlanCase):
    def test_spellings_are_one_club_with_the_latest_name(self):
        plan = self.plan(
            self.source("Arsenal v Beta", season="2023-24"),
            self.source("Arsenal FC v Beta"),
        )
        club = plan.clubs[("en", "arsenal")]
        self.assertEqual(club.name, "Arsenal FC")
        self.assertEqual(club.names, {"Arsenal", "Arsenal FC"})

    def test_two_clubs_of_one_season_stay_apart_in_every_season(self):
        plan = self.plan(
            self.source("CD Ibiza v UD Ibiza"),
            self.source("UD Ibiza v Beta", season="2023-24"),
        )
        self.assertIn(("en", "cd ibiza"), plan.clubs)
        self.assertIn(("en", "ud ibiza"), plan.clubs)
        self.assertNotIn(("en", "ibiza"), plan.clubs)

    def test_an_alias_joins_two_spellings(self):
        plan = self.plan(
            self.source("Thun v Beta", season="2023-24"),
            self.source("Thun Berner Oberland v Beta"),
            aliases={("en", "thun"): "thun berner oberland"},
        )
        self.assertEqual(len(plan.clubs), 2)
        self.assertEqual(plan.joined_by_alias(), 1)

    def test_an_alias_must_not_join_clubs_that_meet(self):
        with self.assertRaisesRegex(bl.PlanError, "stand in one season"):
            self.plan(self.source("Alpha v Beta"), aliases={("en", "alpha"): "beta"})

    def test_the_alias_file(self):
        aliases = bl.load_aliases()
        self.assertEqual(aliases[("ch", "thun")], "thun berner oberland")

    def test_chains_and_circles_of_aliases(self):
        path = self.root / "aliases.csv"
        header = "# comment\ncountry,from_key,to_key,names\n"
        path.write_text(header + "en,a,b,x\nen,b,c,x\n", encoding="utf-8")
        self.assertEqual(bl.load_aliases(path)[("en", "a")], "c")
        path.write_text(header + "en,a,b,x\nen,b,a,x\n", encoding="utf-8")
        with self.assertRaisesRegex(bl.PlanError, "circle"):
            bl.load_aliases(path)

    def test_name_matching(self):
        self.assertEqual(
            pitchdb.normalize_club_name("Bayer 04 Leverkusen"), "bayer leverkusen"
        )
        self.assertEqual(pitchdb.strict_club_key("B.93 København"), "b 93 kbenhavn")


class Subset(PlanCase):
    def full_plan(self):
        return self.plan(
            self.source("CD Ibiza v UD Ibiza", season="2023-24"),
            self.source("CD Ibiza v Beta"),
            self.source("Gamma v Delta", code="de.1"),
        )

    def test_a_part_keeps_the_keys_of_the_full_plan(self):
        part = self.full_plan().subset({"en.1"}, {"2024-25"})
        self.assertEqual(sorted(key for _, key in part.clubs), ["beta", "cd ibiza"])
        self.assertEqual(part.seasons, {("en.1", 2024, 2025)})
        self.assertEqual(list(part.competitions), ["en.1"])
        self.assertEqual(len(part.matches), 1)

    def test_an_unknown_code_or_season_is_an_error(self):
        for codes, seasons in (({"xx.1"}, set()), (set(), {"1700-01"})):
            with self.assertRaisesRegex(bl.PlanError, "no files for"):
                self.full_plan().subset(codes, seasons)


class Env(unittest.TestCase):
    def test_a_windows_env_file_is_read_without_sourcing_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".env"
            path.write_bytes(b"\xef\xbb\xbfDATA_DIR=D:\\DB\\x\r\nPW='a$b'\r\n")
            self.assertEqual(pitchdb.env_value(path, "DATA_DIR"), "D:\\DB\\x")
            self.assertEqual(pitchdb.env_value(path, "PW"), "a$b")
            self.assertIsNone(pitchdb.env_value(path, "MISSING"))


if __name__ == "__main__":
    unittest.main()
