"""Tests of db/seed/footballtxt.py. The text fragments are verbatim lines of the
OpenFootball files (CC0); no database and no network are needed.

    python3 -m unittest discover -s tests/seed -v        (or: make seed-test)
"""

import datetime as dt
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "db" / "seed"))

import footballtxt as ft  # noqa: E402

PREMIER_LEAGUE_2024 = """\
= English Premier League 2024/25

# Date       Fri Aug 16 2024 - Sun May 25 2025 (282d)
# Teams      20
# Matches    380



▪ Matchday 1
  Fri Aug 16 2024
    20:00  Manchester United FC    v Fulham FC                1-0 (0-0)
  Sat Aug 17
    12:30  Ipswich Town FC         v Liverpool FC             0-2 (0-0)
    15:00  Arsenal FC              v Wolverhampton Wanderers FC  2-0 (1-0)
           Everton FC              v Brighton & Hove Albion FC  0-3 (0-1)
           Newcastle United FC     v Southampton FC           1-0 (1-0)
           Nottingham Forest FC    v AFC Bournemouth          1-1 (1-0)
    17:30  West Ham United FC      v Aston Villa FC           1-2 (1-1)
"""

PREMIER_LEAGUE_2005 = """\
= English Premier League 2005/06

# Date       Sat Aug 13 2005 - Sun May 7 2006 (267d)
# Teams      20
# Matches    380



▪ Matchday 1
Sat Aug 13
  15:00  Aston Villa              2-2 (2-2)  Bolton Wanderers
         Fulham FC                0-0  Birmingham City
         Manchester City          0-0  West Bromwich Albion
         Portsmouth FC            0-2 (0-2)  Tottenham Hotspur
"""


def parse_one(line, day="Sat Aug 17 2024", title="= Test League 2024/25"):
    pf = ft.parse_text(f"{title}\n\n  {day}\n{line}\n")
    assert len(pf.matches) == 1, pf.unparsed
    return pf.matches[0]


class ResultNotation(unittest.TestCase):
    def test_plain_result_with_half_time(self):
        self.assertEqual(
            ft.parse_result("1-0 (0-0)"),
            {"ft": (1, 0), "ht": (0, 0), "et": None, "pens": None},
        )

    def test_plain_result_without_half_time(self):
        self.assertEqual(
            ft.parse_result("2-1"), {"ft": (2, 1), "ht": None, "et": None, "pens": None}
        )

    def test_extra_time_with_full_and_half_time(self):
        self.assertEqual(
            ft.parse_result("3-2 a.e.t. (1-1, 1-0)"),
            {"ft": (1, 1), "ht": (1, 0), "et": (3, 2), "pens": None},
        )

    def test_extra_time_with_one_number_in_brackets_is_the_full_time(self):
        # not the half time: checked against the JSON that OpenFootball generates from the same files
        self.assertEqual(
            ft.parse_result("0-1 a.e.t. (0-0)"),
            {"ft": (0, 0), "ht": None, "et": (0, 1), "pens": None},
        )

    def test_shoot_out_after_extra_time(self):
        self.assertEqual(
            ft.parse_result("4-2 pen. 2-1 a.e.t. (2-1, 2-0)"),
            {"ft": (2, 1), "ht": (2, 0), "et": (2, 1), "pens": (4, 2)},
        )

    def test_shoot_out_without_extra_time(self):
        self.assertEqual(
            ft.parse_result("10-9 pen. (1-1, 0-1)"),
            {"ft": (1, 1), "ht": (0, 1), "et": None, "pens": (10, 9)},
        )

    def test_shoot_out_with_one_number_in_brackets(self):
        self.assertEqual(
            ft.parse_result("3-1 pen. (0-0)"),
            {"ft": (0, 0), "ht": None, "et": None, "pens": (3, 1)},
        )

    def test_not_a_result(self):
        with self.assertRaises(ValueError):
            ft.parse_result("postponed")


class MatchLines(unittest.TestCase):
    def test_new_layout_with_time(self):
        p = ft.parse_match_line(
            "    20:00  Manchester United FC    v Fulham FC                1-0 (0-0)"
        )
        self.assertEqual(
            (p["time"], p["home"], p["away"], p["res"]),
            ("20:00", "Manchester United FC", "Fulham FC", "1-0 (0-0)"),
        )

    def test_new_layout_with_a_long_team_name_leaves_two_spaces(self):
        p = ft.parse_match_line(
            "    15:00  Arsenal FC              v Wolverhampton Wanderers FC  2-0 (1-0)"
        )
        self.assertEqual(
            (p["home"], p["away"], p["res"]),
            ("Arsenal FC", "Wolverhampton Wanderers FC", "2-0 (1-0)"),
        )

    def test_new_layout_with_a_single_space_before_the_result(self):
        # not seen in the data; the parser accepts it all the same
        p = ft.parse_match_line("    15:00  Arsenal FC v Everton FC 2-0 (1-0)")
        self.assertEqual(
            (p["home"], p["away"], p["res"]), ("Arsenal FC", "Everton FC", "2-0 (1-0)")
        )

    def test_new_layout_without_result_is_a_fixture(self):
        p = ft.parse_match_line(
            "           Stevenage FC            v Barnsley FC              [postponed]"
        )
        self.assertEqual(
            (p["home"], p["away"], p["res"], p["note"]),
            ("Stevenage FC", "Barnsley FC", None, "postponed"),
        )

    def test_old_layout_has_the_result_between_the_teams(self):
        p = ft.parse_match_line(
            "  15:00  Aston Villa              2-2 (2-2)  Bolton Wanderers"
        )
        self.assertEqual(
            (p["time"], p["home"], p["away"], p["res"]),
            ("15:00", "Aston Villa", "Bolton Wanderers", "2-2 (2-2)"),
        )

    def test_old_layout_dash_means_no_result(self):
        p = ft.parse_match_line(
            "  Dover Athletic           -  Notts County             [cancelled]"
        )
        self.assertEqual(
            (p["home"], p["away"], p["res"], p["note"]),
            ("Dover Athletic", "Notts County", None, "cancelled"),
        )

    def test_walkover(self):
        p = ft.parse_match_line("  Clapham Rovers     w/o  Hitchin            ")
        self.assertEqual(
            (p["home"], p["away"], p["res"], p["walkover"]),
            ("Clapham Rovers", "Hitchin", None, True),
        )

    def test_awarded_keeps_its_score(self):
        p = ft.parse_match_line(
            "  Bolton Wanderers         0-1  Brentford FC             [awarded]"
        )
        self.assertEqual((p["res"], p["note"]), ("0-1", "awarded"))

    def test_aet_in_brackets_after_the_teams(self):
        p = ft.parse_match_line(
            "  Gillingham              1-0 Sunderland              (aet)   "
        )
        self.assertEqual(
            (p["home"], p["away"], p["res"], p["aet"]),
            ("Gillingham", "Sunderland", "1-0", True),
        )

    def test_venue_and_attendance_and_a_team_name_that_starts_with_a_digit(self):
        p = ft.parse_match_line(
            "  18:30  1. FC Nürnberg           v SC Paderborn 07            0-0 (0-0)  @ Max-Morlock-Stadion, Nürnberg,  Att: 30716"
        )
        self.assertEqual(
            (p["home"], p["away"], p["res"]),
            ("1. FC Nürnberg", "SC Paderborn 07", "0-0 (0-0)"),
        )
        self.assertEqual(
            (p["venue"], p["attendance"]), ("Max-Morlock-Stadion, Nürnberg", 30716)
        )

    def test_extra_time_written_as_aet_is_the_same_as_a_e_t(self):
        p = ft.parse_match_line(
            "         RSV Meinerzhagen         v SpVgg Greuther Fürth       1-6 aet (1-1, 0-0)"
        )
        self.assertEqual(p["res"], "1-6 a.e.t. (1-1, 0-0)")

    def test_shoot_out_after_a_comma_is_the_same_as_pen_first(self):
        p = ft.parse_match_line(
            "         1. FC Kaiserslautern     v Jahn Regensburg            1-1 aet (1-1, 0-1), 4-5 pen"
        )
        self.assertEqual(
            (p["home"], p["away"], p["res"]),
            (
                "1. FC Kaiserslautern",
                "Jahn Regensburg",
                "4-5 pen. 1-1 a.e.t. (1-1, 0-1)",
            ),
        )

    def test_lines_that_are_not_matches(self):
        for line in (
            "             2-0  Goretzka 19'",
            "                  (Joel Roca 57';",
            "Liverpool FC: Alisson - Alexander-Arnold, Konate, Van Dijk, Robertson",
            "# note - match not fixtured",
            "",
        ):
            self.assertIsNone(ft.parse_match_line(line), line)


class Files(unittest.TestCase):
    def test_new_layout_file(self):
        pf = ft.parse_text(PREMIER_LEAGUE_2024)
        self.assertEqual(
            (pf.name, pf.year_start, pf.year_end),
            ("English Premier League", 2024, 2025),
        )
        self.assertEqual((pf.expected_matches, pf.expected_teams), (380, 20))
        self.assertEqual(len(pf.matches), 7)
        self.assertEqual(pf.unparsed, [])
        first, ipswich, arsenal, everton, *_ = pf.matches
        self.assertEqual(
            (first.date, first.time, first.home, first.away),
            (dt.date(2024, 8, 16), "20:00", "Manchester United FC", "Fulham FC"),
        )
        self.assertEqual(
            (first.status, first.ft, first.ht), ("finished", (1, 0), (0, 0))
        )
        self.assertEqual((first.heading, first.matchday), ("Matchday 1", 1))
        self.assertEqual((ipswich.date, ipswich.time), (dt.date(2024, 8, 17), "12:30"))
        self.assertEqual(
            (arsenal.time, everton.time),
            ("15:00", "15:00"),
            "a line without a time keeps the time above it",
        )
        self.assertEqual(pf.matches[-1].time, "17:30")

    def test_old_layout_file_and_a_first_date_without_a_year(self):
        pf = ft.parse_text(PREMIER_LEAGUE_2005)
        self.assertEqual(len(pf.matches), 4)
        self.assertEqual(pf.unparsed, [])
        self.assertEqual(
            pf.matches[0].date,
            dt.date(2005, 8, 13),
            "July to December belong to the first year of the season",
        )
        self.assertEqual(
            (
                pf.matches[0].home,
                pf.matches[0].away,
                pf.matches[0].ft,
                pf.matches[0].ht,
            ),
            ("Aston Villa", "Bolton Wanderers", (2, 2), (2, 2)),
        )
        self.assertEqual(pf.matches[1].time, "15:00")
        self.assertEqual(pf.matches[3].ht, (0, 2))

    def test_the_time_does_not_carry_over_to_the_next_date(self):
        pf = ft.parse_text(
            "= T 2024/25\n  Sat Aug 17 2024\n    15:00  A v B  1-0\n  Sun Aug 18\n    C v D  0-0\n"
        )
        self.assertEqual([m.time for m in pf.matches], ["15:00", None])

    def test_year_after_a_long_pause_is_the_closest_one(self):
        # the 2019-20 season restarted in June after the pause; a rule "July to December = first year" would say 2019
        pf = ft.parse_text(
            "= T 2019/20\n  Sat Jun 20 2020\n    A v B  1-0\n  Wed Jul 1\n    C v D  0-0\n"
        )
        self.assertEqual(
            [m.date for m in pf.matches], [dt.date(2020, 6, 20), dt.date(2020, 7, 1)]
        )

    def test_turn_of_the_year_and_a_match_played_earlier_than_the_one_above(self):
        pf = ft.parse_text(
            "= T 2024/25\n  Sat Dec 28 2024\n    A v B  1-0\n  Wed Jan 1\n    C v D  0-0\n  Sat Jan 11\n    E v F  0-0\n  Sat Dec 14\n    G v H  2-2\n"
        )
        self.assertEqual(
            [m.date for m in pf.matches],
            [
                dt.date(2024, 12, 28),
                dt.date(2025, 1, 1),
                dt.date(2025, 1, 11),
                dt.date(2024, 12, 14),
            ],
        )

    def test_calendar_year_season(self):
        pf = ft.parse_text(
            "= Sweden Allsvenskan 2025\n  Sat Mar 29 2025\n    15:00  Djurgårdens IF          v Malmö FF                 0-1 (0-1)\n"
        )
        self.assertEqual(
            (pf.name, pf.year_start, pf.year_end), ("Sweden Allsvenskan", 2025, 2025)
        )
        self.assertEqual(pf.matches[0].date, dt.date(2025, 3, 29))

    def test_statuses(self):
        text = """\
= T 2020/21
  Sat Aug 17 2024
    A v B  1-0
    C v D  [postponed]
    E v F
  Dover Athletic           -  Notts County             [cancelled]
  Scunthorpe United        v Wealdstone FC            [abandoned]
  Bolton Wanderers         0-1  Brentford FC             [awarded]
  Clapham Rovers     w/o  Hitchin
"""
        pf = ft.parse_text(text)
        self.assertEqual(
            [m.status for m in pf.matches],
            [
                "finished",
                "postponed",
                "scheduled",
                "cancelled",
                "abandoned",
                "awarded",
                "walkover",
            ],
        )
        self.assertEqual(pf.matches[5].ft, (0, 1), "an awarded match keeps its score")
        self.assertIsNone(pf.matches[3].ft)

    def test_cup_headings(self):
        text = "= T 2024/25\n▪ Round 2\n  Sat Aug 17 2024\n    A v B  1-0\n▪▪ Round of 16\n    C v D  0-0\n» 3. Spieltag\n    E v F  0-0\n▪ Regular Season - 5\n    G v H  0-0\n"
        pf = ft.parse_text(text)
        self.assertEqual(
            [(m.heading, m.matchday) for m in pf.matches],
            [
                ("Round 2", 2),
                ("Round of 16", None),
                ("3. Spieltag", 3),
                ("Regular Season - 5", 5),
            ],
        )

    def test_goal_lines_are_not_matches_and_are_not_lost_silently(self):
        text = "= T 2020/21\n  Sat Aug 17 2024\n    15:00  A v B  2-0 (1-0)\n             1-0  Goretzka 19'\n             2-0  Robert Lewandowski 31' (p)\n"
        pf = ft.parse_text(text)
        self.assertEqual(len(pf.matches), 1)
        self.assertEqual([no for no, _ in pf.unparsed], [4, 5])

    def test_a_match_line_before_any_date_is_not_a_match(self):
        pf = ft.parse_text("= T 2024/25\n    A v B  1-0\n")
        self.assertEqual(pf.matches, [])
        self.assertEqual(len(pf.unparsed), 1)

    def test_duplicated_lines_stay_duplicated(self):
        # the sources do contain a few (12 in england/2025-26/4-league2.txt); removing them is the loader's job
        pf = ft.parse_text(
            "= T 2025/26\n  Sat Aug 17 2025\n    A v B  1-0\n    A v B  1-0\n"
        )
        self.assertEqual(len(pf.matches), 2)

    def test_crlf_line_endings(self):
        pf = ft.parse_text(PREMIER_LEAGUE_2024.replace("\n", "\r\n"))
        self.assertEqual((len(pf.matches), pf.unparsed), (7, []))

    def test_extra_time_and_shoot_out_in_a_file(self):
        m = parse_one(
            "    19:45  Chelsea FC              v Tottenham Hotspur        4-2 pen. 2-1 a.e.t. (2-1, 2-0)"
        )
        self.assertEqual(
            (m.status, m.ft, m.ht, m.et, m.pens),
            ("finished", (2, 1), (2, 0), (2, 1), (4, 2)),
        )

    def test_aet_form_means_the_score_is_after_extra_time(self):
        m = parse_one("  Gillingham              1-0 Sunderland              (aet)   ")
        self.assertEqual((m.et, m.ft), ((1, 0), None))


if __name__ == "__main__":
    unittest.main()
