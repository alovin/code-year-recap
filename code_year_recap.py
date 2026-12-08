#!/usr/bin/env python3
"""code-year-recap: a small, original "year in code" summary CLI.

Reads a GitHub user's public contribution calendar for one year (no
authentication required) and, optionally, their public repositories via
the GitHub REST API, then prints a plain-text, Markdown, or JSON recap.

This is an unofficial tool. It is not affiliated with GitHub.
Only the Python 3 standard library is used.
"""

from __future__ import annotations

import argparse
import datetime
import json
import math
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict

__version__ = "0.1.0"

USER_AGENT = (
    f"code-year-recap/{__version__} "
    "(+https://github.com/alovin/code-year-recap; Python-urllib)"
)

_USERNAME_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")
_ATTR_RE = re.compile(r"""([\w-]+)\s*=\s*(?:"([^"]*)"|'([^']*)')""")
_TOOLTIP_RE = re.compile(r"<tool-tip\b([^>]*)>(.*?)</tool-tip>", re.IGNORECASE | re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")
_COUNT_RE = re.compile(r"([\d,]+)\s+contributions?\b", re.IGNORECASE)

WEEKDAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
MONTH_NAMES = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)

# Power-level tiers: (minimum score, name). Checked from highest to lowest.
POWER_TIERS = (
    (90.0, "Legend"),
    (80.0, "Architect"),
    (60.0, "Craftsperson"),
    (40.0, "Builder"),
    (20.0, "Explorer"),
    (0.0, "Sprout"),
)


# --------------------------------------------------------------------------
# Contribution calendar parsing
# --------------------------------------------------------------------------

def _parse_attrs(attr_text: str) -> dict:
    attrs = {}
    for match in _ATTR_RE.finditer(attr_text):
        attrs[match.group(1).lower()] = (
            match.group(2) if match.group(2) is not None else match.group(3)
        )
    return attrs


def parse_contribution_html(html: str, year: int) -> dict:
    """Parse GitHub contribution-calendar HTML into {date: count}.

    Day cells carry ``data-date="YYYY-MM-DD"`` and an
    ``id="contribution-day-component-..."``; the matching count lives in a
    ``<tool-tip for="<that id>">N contributions on ...</tool-tip>`` element
    (or "No contributions on ..."). Only dates in ``year`` are returned.
    Cells without a tooltip (for example future days) are skipped rather
    than assumed to be zero.
    """
    id_to_date = {}
    for tag_match in _TAG_RE.finditer(html):
        tag = tag_match.group(0)
        if "data-date" not in tag or "contribution-day-component" not in tag:
            continue
        attrs = _parse_attrs(tag)
        raw_date = attrs.get("data-date", "")
        cell_id = attrs.get("id", "")
        if not raw_date or not cell_id:
            continue
        try:
            day = datetime.date.fromisoformat(raw_date)
        except ValueError:
            continue
        if day.year == year:
            id_to_date[cell_id] = day

    days = {}
    for tooltip in _TOOLTIP_RE.finditer(html):
        attrs = _parse_attrs(tooltip.group(1))
        day = id_to_date.get(attrs.get("for", ""))
        if day is None:
            continue
        text = _TAG_RE.sub("", tooltip.group(2)).strip()
        if text.lower().startswith("no contributions"):
            count = 0
        else:
            count_match = _COUNT_RE.search(text)
            if count_match is None:
                continue
            count = int(count_match.group(1).replace(",", ""))
        days[day] = count
    return days


# --------------------------------------------------------------------------
# Network fetching
# --------------------------------------------------------------------------

def _open(request, opener=None):
    if opener is not None:
        return opener(request)
    return urllib.request.urlopen(request, timeout=30)


def _drop_future(days: dict, today=None) -> dict:
    """Drop dates after today.

    GitHub's calendar includes the rest of the current year as
    zero-contribution days; keeping them would dilute the active-day
    ratio and inflate the quiet gap with days that have not happened.
    """
    cutoff = today if today is not None else datetime.date.today()
    return {day: count for day, count in days.items() if day <= cutoff}


def fetch_contributions(username: str, year: int, opener=None) -> dict:
    """Fetch and parse the public contribution calendar for one year.

    Raises RuntimeError with a human-readable message on HTTP or network
    failure, or when no calendar days could be parsed.
    """
    quoted = urllib.parse.quote(username, safe="")
    url = (
        f"https://github.com/users/{quoted}/contributions"
        f"?from={year}-01-01&to={year}-12-31"
    )
    request = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "text/html"},
    )
    try:
        with _open(request, opener) as response:
            html = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        raise RuntimeError(
            f"GitHub returned HTTP {exc.code} while fetching contributions "
            f"for '{username}' ({year}). Check that the username exists."
        ) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise RuntimeError(
            f"Could not fetch contributions for '{username}': {exc}"
        ) from exc

    days = _drop_future(parse_contribution_html(html, year))
    if not days:
        raise RuntimeError(
            f"No contribution calendar days found for '{username}' in {year}. "
            "The username may not exist, or GitHub's page format may have changed."
        )
    return days


def _next_link(link_header: str):
    """Return the rel=\"next\" URL from a GitHub Link header, or None."""
    if not link_header:
        return None
    for part in link_header.split(","):
        match = re.search(r'<([^>]+)>\s*;\s*rel="next"', part)
        if match:
            return match.group(1)
    return None


def fetch_repos(username: str, opener=None, max_pages: int = 5):
    """Fetch public owned repositories via the GitHub REST API.

    Returns ``(repos, warning)``. On any failure (including 403 rate
    limiting) returns ``(None, warning_string)`` instead of raising, so
    the contribution recap still works. An optional ``GITHUB_TOKEN``
    environment variable raises the API rate limit; it is never required
    and never printed.
    """
    quoted = urllib.parse.quote(username, safe="")
    url = (
        f"https://api.github.com/users/{quoted}/repos"
        "?per_page=100&type=owner&sort=created"
    )
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"

    repos = []
    try:
        for _ in range(max_pages):
            if not url:
                break
            request = urllib.request.Request(url, headers=headers)
            with _open(request, opener) as response:
                payload = json.loads(response.read().decode("utf-8", errors="replace"))
                link_header = ""
                if getattr(response, "headers", None) is not None:
                    link_header = response.headers.get("Link", "") or ""
            if not isinstance(payload, list):
                message = ""
                if isinstance(payload, dict):
                    message = str(payload.get("message", ""))
                return None, (
                    "Repository data unavailable: unexpected GitHub API "
                    f"response{f' ({message})' if message else ''}."
                )
            repos.extend(payload)
            url = _next_link(link_header)
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 429):
            return None, (
                f"Repository data unavailable: GitHub API rate limit or "
                f"access restriction (HTTP {exc.code}). Set GITHUB_TOKEN to "
                "raise the limit, or re-run with --no-repos."
            )
        return None, (
            f"Repository data unavailable: GitHub API returned HTTP {exc.code}."
        )
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return None, f"Repository data unavailable: {exc}"
    return repos, None


# --------------------------------------------------------------------------
# Statistics
# --------------------------------------------------------------------------

def _longest_run(sorted_days, predicate):
    """Longest run of consecutive calendar days satisfying predicate(count).

    ``sorted_days`` is a list of (date, count) sorted by date. A missing
    calendar date breaks a run. Returns (length, start_date, end_date);
    start/end are None when the length is 0.
    """
    best_len = 0
    best_start = best_end = None
    run_len = 0
    run_start = None
    previous = None
    for day, count in sorted_days:
        consecutive = previous is not None and (day - previous).days == 1
        if predicate(count):
            if consecutive and run_len > 0:
                run_len += 1
            else:
                run_len = 1
                run_start = day
            if run_len > best_len:
                best_len = run_len
                best_start = run_start
                best_end = day
        else:
            run_len = 0
            run_start = None
        previous = day
    return best_len, best_start, best_end


def power_level(total: int, active_days: int, days_observed: int,
                longest_streak: int) -> dict:
    """Transparent 0-100 power level.

    score = 50 * min(1, log1p(total) / log1p(2000))          # volume
          + 30 * (active_days / days_observed)                # consistency
          + 20 * min(1, log1p(longest_streak) / log1p(100))   # streak

    Each component is non-decreasing in its input, so the score is
    monotonic in total contributions when the other inputs are fixed.
    """
    if days_observed > 0:
        active_ratio = min(1.0, active_days / days_observed)
    else:
        active_ratio = 0.0
    volume = 50.0 * min(1.0, math.log1p(max(total, 0)) / math.log1p(2000))
    consistency = 30.0 * active_ratio
    streak = 20.0 * min(1.0, math.log1p(max(longest_streak, 0)) / math.log1p(100))
    score = round(max(0.0, min(100.0, volume + consistency + streak)), 1)
    tier = next(name for minimum, name in POWER_TIERS if score >= minimum)
    return {
        "score": score,
        "tier": tier,
        "components": {
            "volume": round(volume, 1),
            "consistency": round(consistency, 1),
            "streak": round(streak, 1),
        },
    }


def summarize_contributions(days: dict, year: int) -> dict:
    """Compute summary statistics from a {date: count} mapping."""
    sorted_days = sorted(days.items())
    total = sum(count for _, count in sorted_days)
    active_days = sum(1 for _, count in sorted_days if count > 0)

    streak_len, streak_start, streak_end = _longest_run(
        sorted_days, lambda count: count > 0
    )
    gap_len, gap_start, gap_end = _longest_run(
        sorted_days, lambda count: count == 0
    )

    if sorted_days:
        best_day_date, best_day_count = max(
            sorted_days, key=lambda item: (item[1], -item[0].toordinal())
        )
    else:
        best_day_date, best_day_count = None, 0

    monthly = {f"{year}-{month:02d}": 0 for month in range(1, 13)}
    weekday = {name: 0 for name in WEEKDAY_NAMES}
    for day, count in sorted_days:
        if day.year == year:
            monthly[f"{year}-{day.month:02d}"] += count
        weekday[WEEKDAY_NAMES[day.weekday()]] += count

    best_month_key = max(monthly, key=lambda key: monthly[key])
    best_month_number = int(best_month_key[-2:])
    weekend_total = weekday["Sat"] + weekday["Sun"]
    weekend_share = round(100.0 * weekend_total / total, 2) if total else 0.0

    return {
        "total_contributions": total,
        "active_days": active_days,
        "days_observed": len(sorted_days),
        "longest_streak": {
            "length": streak_len,
            "start": streak_start.isoformat() if streak_start else None,
            "end": streak_end.isoformat() if streak_end else None,
        },
        "longest_quiet_gap": {
            "length": gap_len,
            "start": gap_start.isoformat() if gap_start else None,
            "end": gap_end.isoformat() if gap_end else None,
        },
        "best_day": {
            "date": best_day_date.isoformat() if best_day_date else None,
            "count": best_day_count,
        },
        "best_month": {
            "month": best_month_number,
            "name": MONTH_NAMES[best_month_number - 1],
            "total": monthly[best_month_key],
        },
        "monthly_totals": monthly,
        "weekday_totals": weekday,
        "weekend_share_percent": weekend_share,
        "power_level": power_level(
            total, active_days, len(sorted_days), streak_len
        ),
    }


def compute_repo_stats(repos: list, year: int) -> dict:
    """Compute repository statistics from GitHub API repo dicts.

    Star totals and the created-in-year list count non-fork repositories
    only, so forked work is not credited as original. Top languages are
    weighted by each repository's reported size (KB) using its primary
    language field.
    """
    originals = [repo for repo in repos if not repo.get("fork")]

    def created_year(repo):
        raw = str(repo.get("created_at", ""))
        match = re.match(r"(\d{4})-", raw)
        return int(match.group(1)) if match else None

    created = sorted(
        (repo for repo in originals if created_year(repo) == year),
        key=lambda repo: str(repo.get("created_at", "")),
    )
    language_weight = Counter()
    for repo in originals:
        language = repo.get("language")
        if language:
            language_weight[language] += int(repo.get("size") or 0)
    total_weight = sum(language_weight.values())
    top_languages = [
        {
            "language": language,
            "size_weight": weight,
            "share_percent": round(100.0 * weight / total_weight, 2)
            if total_weight else 0.0,
        }
        for language, weight in language_weight.most_common(5)
    ]

    most_starred = None
    if originals:
        top = max(
            originals,
            key=lambda repo: (int(repo.get("stargazers_count") or 0),
                              str(repo.get("name", ""))),
        )
        most_starred = {
            "name": top.get("name"),
            "stars": int(top.get("stargazers_count") or 0),
            "url": top.get("html_url"),
        }

    return {
        "owned_repos_considered": len(repos),
        "original_repos": len(originals),
        "repos_created_in_year": [repo.get("name") for repo in created],
        "total_stars": sum(
            int(repo.get("stargazers_count") or 0) for repo in originals
        ),
        "stars_on_repos_created_in_year": sum(
            int(repo.get("stargazers_count") or 0) for repo in created
        ),
        "top_languages": top_languages,
        "most_starred_repo": most_starred,
    }


def build_summary(username: str, year: int, days: dict,
                  repos=None, repos_warning=None) -> dict:
    summary = {
        "username": username,
        "year": year,
        "contributions": summarize_contributions(days, year),
        "repos": compute_repo_stats(repos, year) if repos is not None else None,
        "repos_warning": repos_warning,
    }
    return summary


def compare_summaries(first: dict, second: dict) -> dict:
    """Numeric differences, first minus second."""
    a, b = first["contributions"], second["contributions"]
    diff = {
        "total_contributions": a["total_contributions"] - b["total_contributions"],
        "active_days": a["active_days"] - b["active_days"],
        "longest_streak_length": (
            a["longest_streak"]["length"] - b["longest_streak"]["length"]
        ),
        "longest_quiet_gap_length": (
            a["longest_quiet_gap"]["length"] - b["longest_quiet_gap"]["length"]
        ),
        "best_day_count": a["best_day"]["count"] - b["best_day"]["count"],
        "weekend_share_percent": round(
            a["weekend_share_percent"] - b["weekend_share_percent"], 2
        ),
        "power_score": round(
            a["power_level"]["score"] - b["power_level"]["score"], 1
        ),
    }
    if first.get("repos") is not None and second.get("repos") is not None:
        diff["total_stars"] = (
            first["repos"]["total_stars"] - second["repos"]["total_stars"]
        )
        diff["repos_created_in_year"] = (
            len(first["repos"]["repos_created_in_year"])
            - len(second["repos"]["repos_created_in_year"])
        )
    return diff


# --------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------

def _fmt_range(run: dict) -> str:
    if not run["length"]:
        return "0 days"
    return f"{run['length']} days ({run['start']} to {run['end']})"


def _repo_lines(summary: dict) -> list:
    repos = summary.get("repos")
    if repos is None:
        if summary.get("repos_warning"):
            return [f"Repositories: {summary['repos_warning']}"]
        return []
    lines = [
        f"Repositories created in {summary['year']}: "
        f"{len(repos['repos_created_in_year'])}"
        + (
            f" ({', '.join(repos['repos_created_in_year'])})"
            if repos["repos_created_in_year"] else ""
        ),
        f"Total stars (original repos): {repos['total_stars']}",
        f"Stars on repos created in {summary['year']}: "
        f"{repos['stars_on_repos_created_in_year']}",
    ]
    if repos["top_languages"]:
        lines.append(
            "Top languages (by repo size): "
            + ", ".join(
                f"{item['language']} {item['share_percent']:.1f}%"
                for item in repos["top_languages"]
            )
        )
    if repos["most_starred_repo"]:
        top = repos["most_starred_repo"]
        lines.append(f"Most-starred repo: {top['name']} ({top['stars']} stars)")
    return lines


def render_text(summary: dict) -> str:
    c = summary["contributions"]
    power = c["power_level"]
    lines = [
        f"{summary['username']} — {summary['year']} in code",
        "=" * 40,
        f"Total contributions: {c['total_contributions']}",
        f"Active days: {c['active_days']} of {c['days_observed']} observed",
        f"Longest streak: {_fmt_range(c['longest_streak'])}",
        f"Longest quiet gap: {_fmt_range(c['longest_quiet_gap'])}",
        f"Best day: {c['best_day']['date']} ({c['best_day']['count']} contributions)",
        f"Best month: {c['best_month']['name']} ({c['best_month']['total']} contributions)",
        f"Weekend share: {c['weekend_share_percent']:.1f}%",
        f"Power level: {power['score']:.1f}/100 ({power['tier']})",
        "",
        "Monthly totals:",
    ]
    peak = max(c["monthly_totals"].values(), default=0)
    for key, value in c["monthly_totals"].items():
        bar = "#" * (round(30 * value / peak) if peak else 0)
        lines.append(f"  {key}  {value:>5}  {bar}")
    lines.append("")
    lines.append(
        "Weekday totals: "
        + ", ".join(f"{name} {c['weekday_totals'][name]}" for name in WEEKDAY_NAMES)
    )
    repo_lines = _repo_lines(summary)
    if repo_lines:
        lines.append("")
        lines.extend(repo_lines)
    return "\n".join(lines)


def render_markdown(summary: dict) -> str:
    c = summary["contributions"]
    power = c["power_level"]
    lines = [
        f"## {summary['username']} — {summary['year']} in code",
        "",
        f"**Power level: {power['score']:.1f}/100 ({power['tier']})**",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        f"| Total contributions | {c['total_contributions']} |",
        f"| Active days | {c['active_days']} of {c['days_observed']} observed |",
        f"| Longest streak | {_fmt_range(c['longest_streak'])} |",
        f"| Longest quiet gap | {_fmt_range(c['longest_quiet_gap'])} |",
        f"| Best day | {c['best_day']['date']} ({c['best_day']['count']}) |",
        f"| Best month | {c['best_month']['name']} ({c['best_month']['total']}) |",
        f"| Weekend share | {c['weekend_share_percent']:.1f}% |",
    ]
    repos = summary.get("repos")
    if repos is not None:
        lines.append(
            f"| Repos created in {summary['year']} | "
            f"{len(repos['repos_created_in_year'])} |"
        )
        lines.append(f"| Total stars (original repos) | {repos['total_stars']} |")
        if repos["top_languages"]:
            lines.append(
                "| Top languages (by repo size) | "
                + ", ".join(
                    f"{item['language']} {item['share_percent']:.1f}%"
                    for item in repos["top_languages"]
                )
                + " |"
            )
        if repos["most_starred_repo"]:
            top = repos["most_starred_repo"]
            lines.append(
                f"| Most-starred repo | {top['name']} ({top['stars']} stars) |"
            )
    elif summary.get("repos_warning"):
        lines.extend(["", f"> {summary['repos_warning']}"])
    lines.extend([
        "",
        "Monthly totals: "
        + ", ".join(
            f"{key[-2:]}: {value}" for key, value in c["monthly_totals"].items()
        ),
        "",
        "_Generated with code-year-recap (unofficial; public data only)._",
    ])
    return "\n".join(lines)


def _compare_rows(first: dict, second: dict):
    a, b = first["contributions"], second["contributions"]
    rows = [
        ("Total contributions", a["total_contributions"], b["total_contributions"]),
        ("Active days", a["active_days"], b["active_days"]),
        ("Longest streak (days)", a["longest_streak"]["length"],
         b["longest_streak"]["length"]),
        ("Longest quiet gap (days)", a["longest_quiet_gap"]["length"],
         b["longest_quiet_gap"]["length"]),
        ("Best day (contributions)", a["best_day"]["count"], b["best_day"]["count"]),
        ("Weekend share %", a["weekend_share_percent"], b["weekend_share_percent"]),
        ("Power level", a["power_level"]["score"], b["power_level"]["score"]),
        ("Tier", a["power_level"]["tier"], b["power_level"]["tier"]),
    ]
    if first.get("repos") is not None and second.get("repos") is not None:
        rows.append(("Total stars", first["repos"]["total_stars"],
                     second["repos"]["total_stars"]))
        rows.append((
            f"Repos created in {first['year']}",
            len(first["repos"]["repos_created_in_year"]),
            len(second["repos"]["repos_created_in_year"]),
        ))
    return rows


def render_compare_text(first: dict, second: dict) -> str:
    rows = _compare_rows(first, second)
    width = max(len(row[0]) for row in rows)
    lines = [
        f"{first['year']} in code: {first['username']} vs {second['username']}",
        "=" * 60,
        f"{'Metric':<{width}}  {first['username']:>16}  "
        f"{second['username']:>16}  {'Difference':>12}",
    ]
    for label, a_value, b_value in rows:
        if isinstance(a_value, (int, float)) and isinstance(b_value, (int, float)):
            diff = a_value - b_value
            diff_text = f"{diff:+.1f}" if isinstance(diff, float) else f"{diff:+d}"
        else:
            diff_text = "-"
        lines.append(
            f"{label:<{width}}  {str(a_value):>16}  {str(b_value):>16}  "
            f"{diff_text:>12}"
        )
    for summary in (first, second):
        if summary.get("repos") is None and summary.get("repos_warning"):
            lines.append(f"{summary['username']}: {summary['repos_warning']}")
    return "\n".join(lines)


def render_compare_markdown(first: dict, second: dict) -> str:
    lines = [
        f"## {first['year']} in code: {first['username']} vs {second['username']}",
        "",
        f"| Metric | {first['username']} | {second['username']} | Difference |",
        "| --- | ---: | ---: | ---: |",
    ]
    for label, a_value, b_value in _compare_rows(first, second):
        if isinstance(a_value, (int, float)) and isinstance(b_value, (int, float)):
            diff = a_value - b_value
            diff_text = f"{diff:+.1f}" if isinstance(diff, float) else f"{diff:+d}"
        else:
            diff_text = "-"
        lines.append(f"| {label} | {a_value} | {b_value} | {diff_text} |")
    lines.extend([
        "",
        "_Generated with code-year-recap (unofficial; public data only)._",
    ])
    return "\n".join(lines)


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def _load_summary(username: str, year: int, *, fixture=None, no_repos=False):
    if fixture is not None:
        with open(fixture, "r", encoding="utf-8", errors="replace") as handle:
            html = handle.read()
        days = _drop_future(parse_contribution_html(html, year))
        if not days:
            raise RuntimeError(
                f"No contribution calendar days for {year} found in fixture "
                f"'{fixture}'."
            )
        return build_summary(username, year, days, repos=None)
    days = fetch_contributions(username, year)
    if no_repos:
        return build_summary(username, year, days, repos=None)
    repos, warning = fetch_repos(username)
    return build_summary(username, year, days, repos=repos, repos_warning=warning)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="code-year-recap",
        description=(
            "Summarize a GitHub user's public contributions for one year. "
            "Unofficial; not affiliated with GitHub."
        ),
    )
    parser.add_argument("username", help="GitHub username")
    parser.add_argument(
        "--year", type=int, default=datetime.date.today().year,
        help="year to summarize (default: current year)",
    )
    parser.add_argument(
        "--compare", metavar="USERNAME",
        help="also fetch this user and print a side-by-side comparison",
    )
    parser.add_argument(
        "--json", action="store_true", dest="json_output",
        help="print machine-readable JSON (takes precedence over --markdown)",
    )
    parser.add_argument(
        "--markdown", action="store_true",
        help="print a shareable Markdown card instead of plain text",
    )
    parser.add_argument(
        "--fixture", metavar="PATH",
        help="read contribution-calendar HTML from a local file instead of "
             "the network (repository data is skipped)",
    )
    parser.add_argument(
        "--no-repos", action="store_true",
        help="skip the GitHub API repository lookup",
    )
    args = parser.parse_args(argv)

    for name in (args.username, args.compare):
        if name is not None and not _USERNAME_RE.match(name):
            parser.error(f"invalid GitHub username: {name!r}")
    if not 2000 <= args.year <= 2100:
        parser.error("--year must be between 2000 and 2100")
    if args.fixture and args.compare:
        parser.error(
            "--fixture provides one user's calendar, so it cannot be "
            "combined with --compare"
        )

    try:
        summary = _load_summary(
            args.username, args.year,
            fixture=args.fixture, no_repos=args.no_repos,
        )
        other = None
        if args.compare:
            other = _load_summary(
                args.compare, args.year, no_repos=args.no_repos
            )
    except FileNotFoundError:
        print(f"Error: fixture file not found: {args.fixture}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"Error: could not read fixture: {exc}", file=sys.stderr)
        return 1
    except RuntimeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.json_output:
        if other is not None:
            payload = {
                "users": [summary, other],
                "difference_first_minus_second": compare_summaries(summary, other),
            }
        else:
            payload = summary
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    elif other is not None:
        print(
            render_compare_markdown(summary, other)
            if args.markdown else render_compare_text(summary, other)
        )
    else:
        print(render_markdown(summary) if args.markdown else render_text(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
