# code-year-recap

A small, dependency-free command-line tool that turns a GitHub user's
public contribution calendar into a "year in code" recap: total
contributions, active days, longest streak, longest quiet gap, best day
and month, monthly and weekday totals, weekend share, a transparent
0–100 power level, and (optionally) public repository statistics.

> **Unofficial:** this project is not affiliated with, endorsed by, or
> sponsored by GitHub. It only reads public data.

## Inspiration

Inspired by the Product Hunt launch
["2026 Year in Code"](https://www.producthunt.com/products/2026-year-in-code)
(#3 on 2026-12-06). This is a clean-room functional replica: all code,
text, and naming here are original, and no assets from that product are
used.

## Requirements

- Python 3.9+ (standard library only — nothing to install)

## Usage

```bash
# Plain-text recap for the current year (contributions + repositories)
python3 code_year_recap.py octocat

# A specific year, contributions only
python3 code_year_recap.py octocat --year 2025 --no-repos

# Shareable Markdown card
python3 code_year_recap.py octocat --year 2025 --markdown

# Machine-readable JSON
python3 code_year_recap.py octocat --year 2025 --json

# Side-by-side comparison (difference = first user minus second)
python3 code_year_recap.py octocat --compare torvalds --year 2025
python3 code_year_recap.py octocat --compare torvalds --markdown
python3 code_year_recap.py octocat --compare torvalds --json

# Offline: parse a saved contribution-calendar HTML file instead of
# using the network (repository data is skipped in fixture mode)
python3 code_year_recap.py octocat --year 2025 --fixture calendar.html
```

Example output (numbers will differ per user):

```text
octocat — 2025 in code
========================================
Total contributions: 812
Active days: 210 of 365 observed
Longest streak: 21 days (2025-03-01 to 2025-03-21)
Longest quiet gap: 9 days (2025-08-10 to 2025-08-18)
Best day: 2025-03-14 (42 contributions)
Best month: March (140 contributions)
Weekend share: 18.5%
Power level: 63.4/100 (Craftsperson)
...
```

`--json` takes precedence over `--markdown` when both are given.
`--fixture` cannot be combined with `--compare`, because one fixture
file only contains one user's calendar.

## How the data is obtained, and its limits

1. **Contributions (no authentication).** The tool requests
   `https://github.com/users/<username>/contributions?from=<year>-01-01&to=<year>-12-31`
   with a descriptive `User-Agent`, then parses the contribution
   calendar: day cells carry `data-date` and a
   `contribution-day-component-…` id, and the matching `<tool-tip>`
   element states the count ("N contributions on …" or
   "No contributions on …"). Only the requested year is kept, and cells
   without a tooltip (such as future days) are skipped rather than
   counted as zero.
   - Only **public** contributions are visible this way. Private
     contributions, and contributions a user has hidden from their
     profile, are not counted.
   - What counts as a "contribution" is whatever GitHub's calendar
     counts (commits, pull requests, issues, reviews, and so on, under
     GitHub's own rules). This tool does not recount them.
   - The calendar HTML is not a documented API; if GitHub changes its
     markup, parsing may break. The tool then fails with a clear error
     instead of inventing numbers.
2. **Repositories (optional).** Unless `--no-repos` or `--fixture` is
   used, the tool queries
   `https://api.github.com/users/<username>/repos?per_page=100&type=owner&sort=created`,
   following pagination for up to 5 pages (500 repositories). From that
   it reports repositories created in the year, total stars across
   original (non-fork) repositories, stars on repositories created that
   year, top languages weighted by repository size using each repo's
   primary language, and the most-starred repository.
   - Unauthenticated GitHub API requests are rate-limited (about
     60/hour per IP). On a 403/rate-limit or any other API failure the
     recap still prints, with repository data replaced by a warning.
   - Setting the `GITHUB_TOKEN` environment variable sends it as an
     `Authorization` header and raises the limit. It is never required
     and never printed.
   - Repository creation dates and star counts are current values, not
     historical snapshots; stars earned in earlier years are included
     in "stars on repos created in \<year\>".

Streaks and quiet gaps are runs of consecutive calendar dates present
in the calendar data; a missing date breaks a run. GitHub's calendar
includes the rest of the current year as zero-contribution days, so
dates after today are dropped before computing statistics — "days
observed" for the current year runs from January 1 to today, and
ratios are not diluted by future dates.

## Power level

A deliberately transparent score from 0 to 100 — no hidden weights:

```text
score = 50 * min(1, log1p(total_contributions) / log1p(2000))   # volume
      + 30 * (active_days / days_observed)                       # consistency
      + 20 * min(1, log1p(longest_streak) / log1p(100))          # streak
```

Each component is non-decreasing in its input, so the score is
monotonic in total contributions when consistency and streak are held
fixed. Tiers:

| Score | Tier |
| --- | --- |
| 90–100 | Legend |
| 80–89 | Architect |
| 60–79 | Craftsperson |
| 40–59 | Builder |
| 20–39 | Explorer |
| 0–19 | Sprout |

It is a fun summary statistic, not a measure of skill or impact.

## Tests

All tests run offline against synthetic calendar HTML and repository
data:

```bash
python3 -m unittest discover -s tests -v
```

## License

MIT — see [LICENSE](LICENSE).

---

## 简体中文说明

`code-year-recap` 是一个零依赖的命令行小工具，把 GitHub 用户公开的
贡献日历整理成一份「年度代码回顾」：总贡献数、活跃天数、最长连续
贡献、最长安静期、最佳单日与最佳月份、按月/按星期统计、周末占比，
以及一个公式完全公开的 0–100「战力值」；可选地还会汇总公开仓库
数据（当年新建仓库、原创仓库总星标、按仓库体积加权的主要语言等）。

本项目为非官方工具，与 GitHub 无隶属或背书关系，只读取公开数据。
灵感来自 Product Hunt 上的
["2026 Year in Code"](https://www.producthunt.com/products/2026-year-in-code)
（2026-12-06 当日第 3 名）；本仓库为 clean-room 功能复刻，代码、
文案与命名均为原创，未使用该产品的任何素材。

### 用法

```bash
# 当前年份的纯文本回顾（含仓库数据）
python3 code_year_recap.py octocat

# 指定年份，只看贡献
python3 code_year_recap.py octocat --year 2025 --no-repos

# 可分享的 Markdown 卡片 / 机器可读 JSON
python3 code_year_recap.py octocat --year 2025 --markdown
python3 code_year_recap.py octocat --year 2025 --json

# 两人对比（差值 = 第一个用户减第二个用户）
python3 code_year_recap.py octocat --compare torvalds --year 2025

# 离线模式：解析本地保存的贡献日历 HTML（跳过仓库数据）
python3 code_year_recap.py octocat --year 2025 --fixture calendar.html
```

### 数据来源与限制

- 贡献数据无需登录：请求 GitHub 的公开贡献日历页面并解析每个日期
  格子对应的 tooltip 计数。因此只能看到**公开**贡献，私有贡献和
  用户隐藏的贡献不计入；「贡献」的定义完全沿用 GitHub 日历的口径。
  该页面并非官方文档化 API，GitHub 若改版，解析可能失效，届时工具
  会明确报错而不是编造数字。
- 仓库数据走 GitHub REST API（最多分页 5 页、500 个仓库）。未认证
  请求有速率限制（约 60 次/小时/IP）；触发限流或请求失败时，贡献
  回顾照常输出，仓库部分改为一条警告。可选地设置环境变量
  `GITHUB_TOKEN` 可提高限额，该 token 不会被打印。星标数为当前值，
  不是历史快照。
- 战力值公式见上方英文部分：体积 50 分（对数缩放，2000 次贡献封顶）
  + 活跃率 30 分 + 最长连续 20 分（对数缩放，100 天封顶），总分
  0–100，对总贡献数单调不减。

### 测试与许可证

```bash
python3 -m unittest discover -s tests -v   # 全部离线运行
```

MIT 许可证，见 [LICENSE](LICENSE)。
