"""Offline tests for code_year_recap. No network access is used."""

import contextlib
import datetime
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import code_year_recap as cyr


def calendar_html(entries):
    """Build synthetic contribution-calendar HTML.

    entries: list of (iso_date, count_or_None). None means no tooltip.
    """
    cells = []
    tooltips = []
    for index, (iso_date, count) in enumerate(entries):
        cell_id = f"contribution-day-component-{index}"
        cells.append(
            f'<td data-date="{iso_date}" id="{cell_id}" '
            f'data-level="1" class="ContributionCalendar-day"></td>'
        )
        if count is None:
            continue
        day = datetime.date.fromisoformat(iso_date)
        label = day.strftime("%B %-d") if os.name != "nt" else day.strftime("%B %d")
        if count == 0:
            text = f"No contributions on {label}."
        elif count == 1:
            text = f"1 contribution on {label}."
        else:
            text = f"{count:,} contributions on {label}."
        tooltips.append(
            f'<tool-tip id="tooltip-{index}" for="{cell_id}" '
            f'popover="manual">{text}</tool-tip>'
        )
    return "<table><tr>" + "".join(cells) + "</tr></table>" + "".join(tooltips)


def days_dict(start, counts):
    base = datetime.date.fromisoformat(start)
    return {base + datetime.timedelta(days=i): c for i, c in enumerate(counts)}


class ParseTests(unittest.TestCase):
    def test_parse_counts_no_contributions_and_singular(self):
        html = calendar_html([
            ("2026-01-01", 0),
            ("2026-01-02", 1),
            ("2026-01-03", 7),
        ])
        days = cyr.parse_contribution_html(html, 2026)
        self.assertEqual(days[datetime.date(2026, 1, 1)], 0)
        self.assertEqual(days[datetime.date(2026, 1, 2)], 1)
        self.assertEqual(days[datetime.date(2026, 1, 3)], 7)

    def test_parse_filters_other_years_and_skips_missing_tooltip(self):
        html = calendar_html([
            ("2025-12-31", 5),
            ("2026-01-01", 3),
            ("2026-01-02", None),  # e.g. a future day without a tooltip
            ("2027-01-01", 9),
        ])
        days = cyr.parse_contribution_html(html, 2026)
        self.assertEqual(days, {datetime.date(2026, 1, 1): 3})

    def test_parse_comma_counts_and_reversed_attribute_order(self):
        html = (
            '<td id="contribution-day-component-9" data-date="2026-06-15"></td>'
            '<tool-tip for="contribution-day-component-9">'
            "1,234 contributions on June 15th.</tool-tip>"
        )
        days = cyr.parse_contribution_html(html, 2026)
        self.assertEqual(days[datetime.date(2026, 6, 15)], 1234)


    def test_drop_future_days(self):
        days = days_dict("2026-12-07", [1, 2, 0, 0])
        kept = cyr._drop_future(days, today=datetime.date(2026, 12, 8))
        self.assertEqual(
            kept,
            {datetime.date(2026, 12, 7): 1, datetime.date(2026, 12, 8): 2},
        )


class SummaryTests(unittest.TestCase):
    def test_streak_across_month_boundary(self):
        # Jan 30, 31 and Feb 1, 2 active; Feb 3 quiet.
        days = days_dict("2026-01-29", [0, 2, 1, 4, 1, 0])
        stats = cyr.summarize_contributions(days, 2026)
        self.assertEqual(stats["longest_streak"]["length"], 4)
        self.assertEqual(stats["longest_streak"]["start"], "2026-01-30")
        self.assertEqual(stats["longest_streak"]["end"], "2026-02-02")

    def test_streak_broken_by_missing_date(self):
        days = {
            datetime.date(2026, 3, 1): 1,
            datetime.date(2026, 3, 2): 1,
            # 2026-03-03 missing entirely: breaks the run.
            datetime.date(2026, 3, 4): 1,
            datetime.date(2026, 3, 5): 1,
            datetime.date(2026, 3, 6): 1,
        }
        stats = cyr.summarize_contributions(days, 2026)
        self.assertEqual(stats["longest_streak"]["length"], 3)
        self.assertEqual(stats["longest_streak"]["start"], "2026-03-04")

    def test_longest_quiet_gap(self):
        days = days_dict("2026-05-01", [3, 0, 0, 0, 1, 0, 0, 2])
        stats = cyr.summarize_contributions(days, 2026)
        self.assertEqual(stats["longest_quiet_gap"]["length"], 3)
        self.assertEqual(stats["longest_quiet_gap"]["start"], "2026-05-02")
        self.assertEqual(stats["longest_quiet_gap"]["end"], "2026-05-04")
        self.assertEqual(stats["active_days"], 3)
        self.assertEqual(stats["total_contributions"], 6)

    def test_best_day_and_best_month(self):
        days = days_dict("2026-01-01", [1, 9, 2])          # January: 12
        days.update(days_dict("2026-02-01", [5, 5, 5]))    # February: 15
        stats = cyr.summarize_contributions(days, 2026)
        self.assertEqual(stats["best_day"], {"date": "2026-01-02", "count": 9})
        self.assertEqual(stats["best_month"]["month"], 2)
        self.assertEqual(stats["best_month"]["name"], "February")
        self.assertEqual(stats["best_month"]["total"], 15)
        self.assertEqual(stats["monthly_totals"]["2026-01"], 12)
        self.assertEqual(stats["monthly_totals"]["2026-12"], 0)

    def test_weekday_and_weekend_math(self):
        # 2024-01-01 is a Monday; Jan 6 = Saturday, Jan 7 = Sunday.
        days = days_dict("2024-01-01", [1, 2, 3, 4, 5, 10, 10])
        stats = cyr.summarize_contributions(days, 2024)
        self.assertEqual(stats["weekday_totals"]["Mon"], 1)
        self.assertEqual(stats["weekday_totals"]["Fri"], 5)
        self.assertEqual(stats["weekday_totals"]["Sat"], 10)
        self.assertEqual(stats["weekday_totals"]["Sun"], 10)
        self.assertAlmostEqual(stats["weekend_share_percent"], 100 * 20 / 35, places=2)

    def test_empty_and_all_zero(self):
        stats = cyr.summarize_contributions({}, 2026)
        self.assertEqual(stats["total_contributions"], 0)
        self.assertEqual(stats["longest_streak"]["length"], 0)
        self.assertIsNone(stats["best_day"]["date"])
        self.assertEqual(stats["weekend_share_percent"], 0.0)
        self.assertEqual(stats["power_level"]["score"], 0.0)


class PowerLevelTests(unittest.TestCase):
    def test_monotonic_in_total_and_bounded(self):
        scores = [
            cyr.power_level(total, active_days=50, days_observed=365,
                            longest_streak=10)["score"]
            for total in (0, 1, 10, 100, 500, 2000, 100000)
        ]
        self.assertEqual(scores, sorted(scores))
        self.assertGreaterEqual(scores[0], 0.0)
        self.assertLessEqual(scores[-1], 100.0)

    def test_bounds_and_tiers(self):
        self.assertEqual(cyr.power_level(0, 0, 365, 0)["tier"], "Sprout")
        top = cyr.power_level(100000, 365, 365, 365)
        self.assertEqual(top["score"], 100.0)
        self.assertEqual(top["tier"], "Legend")
        mid = cyr.power_level(300, 150, 365, 20)
        self.assertTrue(0.0 < mid["score"] < 100.0)
        self.assertIn(mid["tier"],
                      {"Sprout", "Explorer", "Builder", "Craftsperson",
                       "Architect", "Legend"})


class RepoStatsTests(unittest.TestCase):
    REPOS = [
        {"name": "alpha", "fork": False, "created_at": "2026-02-01T00:00:00Z",
         "stargazers_count": 10, "language": "Python", "size": 300,
         "html_url": "https://github.com/example/alpha"},
        {"name": "beta", "fork": False, "created_at": "2024-05-01T00:00:00Z",
         "stargazers_count": 40, "language": "Python", "size": 100,
         "html_url": "https://github.com/example/beta"},
        {"name": "gamma", "fork": False, "created_at": "2026-09-01T00:00:00Z",
         "stargazers_count": 5, "language": "Rust", "size": 100,
         "html_url": "https://github.com/example/gamma"},
        {"name": "forked", "fork": True, "created_at": "2026-03-01T00:00:00Z",
         "stargazers_count": 999, "language": "Go", "size": 10000,
         "html_url": "https://github.com/example/forked"},
        {"name": "no-lang", "fork": False, "created_at": "2026-04-01T00:00:00Z",
         "stargazers_count": 0, "language": None, "size": 50,
         "html_url": "https://github.com/example/no-lang"},
    ]

    def test_repo_stats_excludes_forks(self):
        stats = cyr.compute_repo_stats(self.REPOS, 2026)
        self.assertEqual(stats["repos_created_in_year"],
                         ["alpha", "no-lang", "gamma"])
        self.assertEqual(stats["total_stars"], 55)
        self.assertEqual(stats["stars_on_repos_created_in_year"], 15)
        self.assertEqual(stats["most_starred_repo"]["name"], "beta")
        self.assertEqual(stats["most_starred_repo"]["stars"], 40)

    def test_top_languages_weighted_by_size(self):
        stats = cyr.compute_repo_stats(self.REPOS, 2026)
        languages = stats["top_languages"]
        self.assertEqual(languages[0]["language"], "Python")
        self.assertEqual(languages[0]["size_weight"], 400)
        self.assertAlmostEqual(languages[0]["share_percent"], 80.0)
        self.assertEqual(languages[1]["language"], "Rust")
        self.assertNotIn("Go", [item["language"] for item in languages])

    def test_repo_stats_empty(self):
        stats = cyr.compute_repo_stats([], 2026)
        self.assertEqual(stats["total_stars"], 0)
        self.assertEqual(stats["repos_created_in_year"], [])
        self.assertIsNone(stats["most_starred_repo"])
        self.assertEqual(stats["top_languages"], [])


class FetchDegradationTests(unittest.TestCase):
    def test_rate_limit_degrades_to_warning(self):
        def opener(request):
            raise urllib.error.HTTPError(
                request.full_url, 403, "rate limit exceeded", hdrs=None, fp=None
            )
        repos, warning = cyr.fetch_repos("someone", opener=opener)
        self.assertIsNone(repos)
        self.assertIn("403", warning)
        self.assertIn("rate limit", warning)

    def test_network_failure_degrades_to_warning(self):
        def opener(request):
            raise urllib.error.URLError("no route to host")
        repos, warning = cyr.fetch_repos("someone", opener=opener)
        self.assertIsNone(repos)
        self.assertIn("unavailable", warning)

    def test_contribution_http_error_raises_clear_message(self):
        def opener(request):
            raise urllib.error.HTTPError(
                request.full_url, 404, "not found", hdrs=None, fp=None
            )
        with self.assertRaises(RuntimeError) as ctx:
            cyr.fetch_contributions("no-such-user-xyz", 2026, opener=opener)
        self.assertIn("404", str(ctx.exception))


class CompareAndCliTests(unittest.TestCase):
    def _summary(self, username, counts, repos=None):
        days = days_dict("2026-01-01", counts)
        return cyr.build_summary(username, 2026, days, repos=repos)

    def test_compare_diff_logic(self):
        first = self._summary("alice", [5, 5, 5], repos=RepoStatsTests.REPOS)
        second = self._summary("bob", [1, 0, 1], repos=[])
        diff = cyr.compare_summaries(first, second)
        self.assertEqual(diff["total_contributions"], 13)
        self.assertEqual(diff["active_days"], 1)
        self.assertEqual(diff["longest_streak_length"], 2)
        self.assertEqual(diff["total_stars"], 55)
        self.assertGreater(diff["power_score"], 0)

    def test_compare_render_contains_both_users(self):
        first = self._summary("alice", [5, 5])
        second = self._summary("bob", [1, 0])
        text = cyr.render_compare_text(first, second)
        self.assertIn("alice", text)
        self.assertIn("bob", text)
        markdown = cyr.render_compare_markdown(first, second)
        self.assertIn("| Metric | alice | bob | Difference |", markdown)

    def test_fixture_mode_cli_json(self):
        html = calendar_html([
            ("2026-01-01", 2),
            ("2026-01-02", 3),
            ("2026-01-03", 0),
        ])
        with tempfile.NamedTemporaryFile(
            "w", suffix=".html", delete=False, encoding="utf-8"
        ) as handle:
            handle.write(html)
            path = handle.name
        try:
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                code = cyr.main(
                    ["someone", "--year", "2026", "--fixture", path, "--json"]
                )
            self.assertEqual(code, 0)
            payload = json.loads(stdout.getvalue())
            self.assertEqual(payload["username"], "someone")
            self.assertEqual(payload["contributions"]["total_contributions"], 5)
            self.assertEqual(payload["contributions"]["active_days"], 2)
            self.assertIsNone(payload["repos"])  # skipped in fixture mode
        finally:
            os.unlink(path)

    def test_fixture_mode_cli_markdown(self):
        html = calendar_html([("2026-01-01", 4)])
        with tempfile.NamedTemporaryFile(
            "w", suffix=".html", delete=False, encoding="utf-8"
        ) as handle:
            handle.write(html)
            path = handle.name
        try:
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                code = cyr.main(
                    ["someone", "--year", "2026", "--fixture", path, "--markdown"]
                )
            self.assertEqual(code, 0)
            self.assertIn("## someone — 2026 in code", stdout.getvalue())
            self.assertIn("| Total contributions | 4 |", stdout.getvalue())
        finally:
            os.unlink(path)

    def test_missing_fixture_returns_nonzero(self):
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            code = cyr.main(
                ["someone", "--year", "2026",
                 "--fixture", "/nonexistent/definitely-missing.html"]
            )
        self.assertNotEqual(code, 0)
        self.assertIn("not found", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
