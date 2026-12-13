#!/usr/bin/env python3
"""Generate an animated pixelated Minecraft contribution graph SVG for GitHub profiles.

Uses Python 3 standard library only. Fetches contribution calendar data from
GitHub's GraphQL API and renders a crisp SVG using SMIL animations (no <script>
tags or external URLs) compatible with GitHub README <img> rendering.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import os
import sys
import urllib.error
import urllib.request
from xml.sax.saxutils import escape

GITHUB_GRAPHQL_URL = "https://api.github.com/graphql"
DEFAULT_USERNAME = "UzerBagban"
DEFAULT_OUTPUT = "assets/minecraft-contributions.svg"

CONTRIBUTION_QUERY = """
query($login: String!) {
  user(login: $login) {
    contributionsCollection {
      contributionCalendar {
        totalContributions
        months {
          name
          year
          firstDay
          totalWeeks
        }
        weeks {
          contributionDays {
            contributionCount
            contributionLevel
            date
            weekday
          }
        }
      }
    }
  }
}
""".strip()

LEVEL_MAP: dict[str, int] = {
    "NONE": 0,
    "FIRST_QUARTILE": 1,
    "SECOND_QUARTILE": 2,
    "THIRD_QUARTILE": 3,
    "FOURTH_QUARTILE": 4,
}

# Canvas & grid geometry (integer pixel alignment for crisp pixel art)
SVG_WIDTH = 912
SVG_HEIGHT = 230
GRID_X = 46
GRID_Y = 78
BLOCK_SIZE = 12
BLOCK_GAP = 4
CELL_STEP = BLOCK_SIZE + BLOCK_GAP  # 16 px per column/row


@dataclass(frozen=True)
class ContributionDay:
    """Single day cell in the GitHub contribution calendar."""

    date: str
    weekday: int
    count: int
    level: int
    week_index: int


@dataclass(frozen=True)
class MonthLabel:
    """Month label positioned at its starting week column."""

    name: str
    week_index: int
    total_weeks: int


@dataclass(frozen=True)
class ContributionCalendar:
    """Normalized GitHub contribution calendar."""

    username: str
    total_contributions: int
    num_weeks: int
    days: list[ContributionDay]
    months: list[MonthLabel]


def fetch_contribution_calendar(username: str, token: str) -> ContributionCalendar:
    """Fetch the 52/53-week contribution calendar from GitHub's GraphQL API."""
    payload = json.dumps(
        {"query": CONTRIBUTION_QUERY, "variables": {"login": username}}
    ).encode("utf-8")

    request = urllib.request.Request(
        GITHUB_GRAPHQL_URL,
        data=payload,
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "minecraft-contributions-svg-generator",
        },
    )

    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            raw_body = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(
            f"GitHub GraphQL API HTTP {exc.code}: {detail}"
        ) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Network error calling GitHub API: {exc.reason}") from exc

    parsed = json.loads(raw_body)
    if parsed.get("errors"):
        raise RuntimeError(f"GitHub GraphQL API errors: {parsed['errors']}")

    user_data = (parsed.get("data") or {}).get("user")
    if not user_data:
        raise RuntimeError(f"GitHub user '{username}' not found in GraphQL response.")

    calendar = user_data["contributionsCollection"]["contributionCalendar"]
    raw_weeks = calendar["weeks"]

    days: list[ContributionDay] = []
    for week_idx, week in enumerate(raw_weeks):
        for day in week["contributionDays"]:
            level_name = day.get("contributionLevel", "NONE")
            days.append(
                ContributionDay(
                    date=day["date"],
                    weekday=int(day["weekday"]),
                    count=int(day["contributionCount"]),
                    level=LEVEL_MAP.get(level_name, 0),
                    week_index=week_idx,
                )
            )

    months: list[MonthLabel] = []
    cursor_week = 0
    for month in calendar.get("months", []):
        total_weeks = int(month["totalWeeks"])
        months.append(
            MonthLabel(
                name=month["name"],
                week_index=cursor_week,
                total_weeks=total_weeks,
            )
        )
        cursor_week += total_weeks

    return ContributionCalendar(
        username=username,
        total_contributions=int(calendar["totalContributions"]),
        num_weeks=len(raw_weeks),
        days=days,
        months=months,
    )


def _cell_xy(week_index: int, weekday: int) -> tuple[int, int]:
    """Return top-left pixel coordinates of a grid cell."""
    return (
        GRID_X + week_index * CELL_STEP,
        GRID_Y + weekday * CELL_STEP,
    )


def _build_block_defs() -> str:
    """Build reusable 12x12 (6x6 @ 2px) Minecraft block sprites in <defs>."""
    # Level 0: Calm GitHub-dark deepslate cell
    block_0 = """
    <g id="block-0">
      <rect width="12" height="12" fill="#161b22"/>
      <rect x="0" y="0" width="12" height="1" fill="#1d232c"/>
      <rect x="0" y="11" width="12" height="1" fill="#10141a"/>
    </g>"""

    # Level 1: Coal Ore
    block_1 = """
    <g id="block-1">
      <rect width="12" height="12" fill="#343b44"/>
      <rect x="0" y="0" width="12" height="2" fill="#434c57"/>
      <rect x="0" y="10" width="12" height="2" fill="#252a31"/>
      <rect x="2" y="2" width="4" height="2" fill="#14171c"/>
      <rect x="2" y="4" width="2" height="2" fill="#14171c"/>
      <rect x="6" y="6" width="4" height="4" fill="#14171c"/>
      <rect x="8" y="2" width="2" height="2" fill="#1a1e24"/>
    </g>"""

    # Level 2: Mossy Stone Block
    block_2 = """
    <g id="block-2">
      <rect width="12" height="12" fill="#23472d"/>
      <rect x="0" y="0" width="12" height="2" fill="#356e43"/>
      <rect x="0" y="10" width="12" height="2" fill="#17301e"/>
      <rect x="2" y="2" width="4" height="2" fill="#4da153"/>
      <rect x="8" y="4" width="2" height="4" fill="#4da153"/>
      <rect x="4" y="6" width="4" height="2" fill="#48525c"/>
      <rect x="2" y="8" width="4" height="2" fill="#3a7d47"/>
    </g>"""

    # Level 3: Emerald Ore
    block_3 = """
    <g id="block-3">
      <rect width="12" height="12" fill="#2b343e"/>
      <rect x="0" y="0" width="12" height="2" fill="#3a4552"/>
      <rect x="0" y="10" width="12" height="2" fill="#1d232b"/>
      <rect x="2" y="2" width="4" height="4" fill="#16a34a"/>
      <rect x="2" y="2" width="2" height="2" fill="#86efac"/>
      <rect x="6" y="6" width="4" height="4" fill="#22c55e"/>
      <rect x="6" y="6" width="2" height="2" fill="#86efac"/>
      <rect x="8" y="2" width="2" height="2" fill="#15803d"/>
    </g>"""

    # Level 4: Diamond Ore
    block_4 = """
    <g id="block-4">
      <rect width="12" height="12" fill="#252f3a"/>
      <rect x="0" y="0" width="12" height="2" fill="#344252"/>
      <rect x="0" y="10" width="12" height="2" fill="#182028"/>
      <rect x="2" y="2" width="4" height="4" fill="#06b6d4"/>
      <rect x="2" y="2" width="2" height="2" fill="#a5f3fc"/>
      <rect x="6" y="6" width="4" height="4" fill="#22d3ee"/>
      <rect x="6" y="6" width="2" height="2" fill="#ffffff">
        <animate attributeName="opacity" values="0.75;1;0.45;1;0.75" dur="3.0s" repeatCount="indefinite"/>
      </rect>
      <rect x="8" y="2" width="2" height="2" fill="#0891b2"/>
      <rect x="2" y="8" width="2" height="2" fill="#22d3ee"/>
    </g>"""

    # 16x16 pixel-art grass block icon for the header
    grass_icon = """
    <g id="grass-icon">
      <rect x="0" y="0" width="16" height="5" fill="#52a839"/>
      <rect x="0" y="0" width="16" height="2" fill="#6bc94b"/>
      <rect x="2" y="5" width="4" height="2" fill="#52a839"/>
      <rect x="10" y="5" width="4" height="2" fill="#3d8728"/>
      <rect x="0" y="5" width="16" height="11" fill="#6b4426"/>
      <rect x="2" y="5" width="4" height="2" fill="#52a839"/>
      <rect x="10" y="5" width="4" height="2" fill="#3d8728"/>
      <rect x="2" y="9" width="2" height="2" fill="#825532"/>
      <rect x="8" y="11" width="4" height="2" fill="#54341c"/>
      <rect x="12" y="8" width="2" height="2" fill="#825532"/>
    </g>"""

    return "\n".join([block_0, block_1, block_2, block_3, block_4, grass_icon])


def _select_steve_targets(calendar: ContributionCalendar) -> list[ContributionDay]:
    """Select up to 8 chronological active blocks for Steve to mine."""
    active_days = [d for d in calendar.days if d.level > 0]
    active_days.sort(key=lambda d: (d.week_index, d.weekday))

    if not active_days:
        step = max(1, calendar.num_weeks // 6)
        return [
            ContributionDay(
                date="fallback",
                weekday=(i * 2) % 7,
                count=0,
                level=0,
                week_index=min(calendar.num_weeks - 1, i * step),
            )
            for i in range(6)
        ]

    max_targets = 8
    if len(active_days) <= max_targets:
        return active_days

    bucket_size = len(active_days) / max_targets
    chosen: list[ContributionDay] = []
    for idx in range(max_targets):
        start = int(idx * bucket_size)
        end = max(start + 1, int((idx + 1) * bucket_size))
        bucket = active_days[start:end]
        best = max(bucket, key=lambda d: (d.level, d.count, -d.weekday))
        chosen.append(best)
    return chosen


def _build_steve_animation_tracks(
    targets: list[ContributionDay],
) -> tuple[str, str, str, str, str]:
    """Compute synchronized SMIL keyframes for Steve, his pickaxe, and mining sparks."""
    # Steve is 16px wide x 30px tall; feet align to bottom of target cell (cy + 12).
    def steve_pos(day: ContributionDay) -> tuple[int, int]:
        cx, cy = _cell_xy(day.week_index, day.weekday)
        return (cx - 14, cy - 18)

    n = len(targets)
    total_dur = max(14.0, n * 2.6)
    duration_str = f"{total_dur:.1f}s"

    pos_vals: list[str] = []
    times: list[str] = []
    swing_vals: list[str] = []
    spark_vals: list[str] = []

    first_x, first_y = steve_pos(targets[0])

    for idx, target in enumerate(targets):
        x, y = steve_pos(target)
        seg_start = idx / n
        seg_len = 1.0 / n

        for frac, angle, spark in (
            (0.00, "0 11 16", "0"),
            (0.25, "-36 11 16", "0"),
            (0.45, "28 11 16", "1"),
            (0.65, "-30 11 16", "0.15"),
            (0.85, "26 11 16", "1"),
        ):
            t = seg_start + frac * seg_len
            times.append(f"{t:.4f}")
            pos_vals.append(f"{x} {y}")
            swing_vals.append(angle)
            spark_vals.append(spark)

    times.append("1.0000")
    pos_vals.append(f"{first_x} {first_y}")
    swing_vals.append("0 11 16")
    spark_vals.append("0")

    return (
        duration_str,
        "; ".join(pos_vals),
        "; ".join(times),
        "; ".join(swing_vals),
        "; ".join(spark_vals),
    )


def _build_creeper_animation_tracks(
    targets: list[ContributionDay], num_weeks: int
) -> tuple[str, str, str, str]:
    """Compute patrol keyframes for the Creeper stalking behind Steve's trail."""
    patrol_points: list[tuple[int, int]] = []
    for idx, day in enumerate(targets):
        offset = -4 if day.week_index >= 4 else 3
        week = max(0, min(num_weeks - 1, day.week_index + offset))
        row = min(6, max(0, day.weekday + (1 if idx % 2 == 0 else -1)))
        cx, cy = _cell_xy(week, row)
        # Creeper is 16px wide x 28px tall; feet align to cy + 12.
        patrol_points.append((cx - 2, cy - 16))

    if not patrol_points:
        cx, cy = _cell_xy(10, 3)
        patrol_points = [(cx - 2, cy - 16)]

    loop_points = patrol_points + [patrol_points[0]]
    total_dur = max(14.0, len(targets) * 2.6)

    pos_vals: list[str] = []
    times: list[str] = []
    flash_vals: list[str] = []

    count = len(loop_points)
    for idx, (x, y) in enumerate(loop_points):
        t = idx / max(1, count - 1)
        times.append(f"{t:.4f}")
        pos_vals.append(f"{x} {y}")
        flash_vals.append("0.6" if idx in (2, max(3, count // 2)) else "0")

    return (
        f"{total_dur:.1f}s",
        "; ".join(pos_vals),
        "; ".join(times),
        "; ".join(flash_vals),
    )


def _build_steve_and_creeper(calendar: ContributionCalendar) -> str:
    """Render authentic 2px-pixel-grid Steve (with stepped diamond pickaxe) and Creeper."""
    targets = _select_steve_targets(calendar)
    s_dur, s_xy, s_times, s_swing, s_spark = _build_steve_animation_tracks(targets)
    c_dur, c_xy, c_times, c_flash = _build_creeper_animation_tracks(
        targets, calendar.num_weeks
    )

    steve_svg = f"""
    <!-- Animated Pixel-Art Steve with Stepped Diamond Pickaxe -->
    <g id="steve-actor">
      <animateTransform
        attributeName="transform"
        type="translate"
        values="{s_xy}"
        keyTimes="{s_times}"
        dur="{s_dur}"
        repeatCount="indefinite"
      />
      <g>
        <animateTransform
          attributeName="transform"
          type="translate"
          values="0 0; 0 -2; 0 0; 0 -1; 0 0"
          dur="0.65s"
          repeatCount="indefinite"
        />
        <!-- Ground shadow -->
        <rect x="2" y="29" width="12" height="2" fill="#000000" opacity="0.45"/>

        <!-- Authentic 8x7 Steve Head (16x14 px) -->
        <rect x="0" y="0" width="16" height="14" fill="#cf9368"/>
        <!-- Hair + sideburns -->
        <rect x="0" y="0" width="16" height="4" fill="#432a16"/>
        <rect x="0" y="4" width="2" height="2" fill="#432a16"/>
        <rect x="14" y="4" width="2" height="2" fill="#432a16"/>
        <!-- Iconic white+indigo eyes -->
        <rect x="2" y="6" width="2" height="2" fill="#ffffff"/>
        <rect x="4" y="6" width="2" height="2" fill="#3a3699"/>
        <rect x="10" y="6" width="2" height="2" fill="#3a3699"/>
        <rect x="12" y="6" width="2" height="2" fill="#ffffff"/>
        <!-- Nose & goatee -->
        <rect x="6" y="8" width="4" height="2" fill="#b3754d"/>
        <rect x="4" y="10" width="2" height="2" fill="#6e4225"/>
        <rect x="10" y="10" width="2" height="2" fill="#6e4225"/>
        <rect x="4" y="12" width="8" height="2" fill="#6e4225"/>

        <!-- Cyan shirt torso -->
        <rect x="3" y="14" width="10" height="8" fill="#139cb0"/>
        <rect x="3" y="14" width="2" height="8" fill="#0e7b8c"/>
        <rect x="11" y="14" width="2" height="2" fill="#1cb9cf"/>

        <!-- Indigo trousers & boots -->
        <rect x="3" y="22" width="5" height="6" fill="#2b388f">
          <animate attributeName="height" values="6;5;6;6" dur="0.55s" repeatCount="indefinite"/>
        </rect>
        <rect x="8" y="22" width="5" height="6" fill="#222c73">
          <animate attributeName="height" values="5;6;5;6" dur="0.55s" repeatCount="indefinite"/>
        </rect>
        <rect x="3" y="28" width="5" height="2" fill="#4e535c"/>
        <rect x="8" y="28" width="5" height="2" fill="#3a3e45"/>

        <!-- Swinging Arm + Stepped Minecraft Diamond Pickaxe -->
        <g id="steve-pickaxe-arm">
          <animateTransform
            attributeName="transform"
            type="rotate"
            values="{s_swing}"
            keyTimes="{s_times}"
            dur="{s_dur}"
            repeatCount="indefinite"
          />
          <rect x="10" y="15" width="4" height="3" fill="#16adc4"/>
          <rect x="14" y="15" width="3" height="3" fill="#cf9368"/>
          <!-- Diagonal wooden shaft -->
          <rect x="15" y="12" width="2" height="2" fill="#7d4d25"/>
          <rect x="17" y="10" width="2" height="2" fill="#996030"/>
          <rect x="19" y="8" width="2" height="2" fill="#7d4d25"/>
          <rect x="21" y="6" width="2" height="2" fill="#996030"/>
          <!-- Curved diamond pickaxe head -->
          <rect x="17" y="4" width="6" height="2" fill="#22d3ee"/>
          <rect x="17" y="4" width="2" height="2" fill="#a5f3fc"/>
          <rect x="23" y="6" width="2" height="6" fill="#06b6d4"/>
          <rect x="21" y="4" width="2" height="2" fill="#cffafe"/>
          <rect x="23" y="10" width="2" height="2" fill="#0891b2"/>
        </g>

        <!-- Ore sparks at pickaxe impact point -->
        <g id="mining-sparks">
          <animate
            attributeName="opacity"
            values="{s_spark}"
            keyTimes="{s_times}"
            dur="{s_dur}"
            repeatCount="indefinite"
          />
          <rect x="21" y="18" width="2" height="2" fill="#67e8f9">
            <animate attributeName="y" values="20;13;18" dur="0.45s" repeatCount="indefinite"/>
          </rect>
          <rect x="25" y="16" width="2" height="2" fill="#fef08a">
            <animate attributeName="x" values="23;28;24" dur="0.45s" repeatCount="indefinite"/>
          </rect>
          <rect x="23" y="21" width="2" height="2" fill="#4ade80">
            <animate attributeName="y" values="22;16;22" dur="0.5s" repeatCount="indefinite"/>
          </rect>
        </g>
      </g>
    </g>"""

    creeper_svg = f"""
    <!-- Animated Pixel-Art Creeper -->
    <g id="creeper-actor">
      <animateTransform
        attributeName="transform"
        type="translate"
        values="{c_xy}"
        keyTimes="{c_times}"
        dur="{c_dur}"
        repeatCount="indefinite"
      />
      <g>
        <animateTransform
          attributeName="transform"
          type="translate"
          values="0 0; 0 -2; 0 0"
          dur="0.75s"
          repeatCount="indefinite"
        />
        <!-- Ground shadow -->
        <rect x="2" y="27" width="12" height="2" fill="#000000" opacity="0.45"/>

        <!-- 8x7 Creeper Head (16x14 px) -->
        <rect x="0" y="0" width="16" height="14" fill="#4ba630"/>
        <rect x="0" y="0" width="4" height="2" fill="#62c443"/>
        <rect x="10" y="0" width="4" height="2" fill="#398523"/>
        <rect x="14" y="2" width="2" height="10" fill="#31701d"/>
        <rect x="4" y="12" width="2" height="2" fill="#398523"/>
        <!-- Iconic Creeper Face -->
        <rect x="2" y="4" width="4" height="4" fill="#0d120c"/>
        <rect x="10" y="4" width="4" height="4" fill="#0d120c"/>
        <rect x="6" y="8" width="4" height="2" fill="#0d120c"/>
        <rect x="4" y="10" width="8" height="2" fill="#0d120c"/>
        <rect x="4" y="12" width="2" height="2" fill="#0d120c"/>
        <rect x="10" y="12" width="2" height="2" fill="#0d120c"/>

        <!-- Torso -->
        <rect x="3" y="14" width="10" height="9" fill="#42942a"/>
        <rect x="3" y="14" width="2" height="9" fill="#55b538"/>
        <rect x="11" y="14" width="2" height="9" fill="#2e6e1c"/>
        <rect x="5" y="16" width="4" height="3" fill="#398523"/>

        <!-- 4 Blocky Feet -->
        <rect x="2" y="23" width="5" height="5" fill="#398523"/>
        <rect x="9" y="23" width="5" height="5" fill="#2b661a"/>
        <rect x="2" y="26" width="2" height="2" fill="#1c4510"/>
        <rect x="5" y="26" width="2" height="2" fill="#1c4510"/>
        <rect x="9" y="26" width="2" height="2" fill="#1c4510"/>
        <rect x="12" y="26" width="2" height="2" fill="#1c4510"/>

        <!-- Hiss charge flash overlay -->
        <rect x="0" y="0" width="16" height="28" fill="#ffffff" opacity="0">
          <animate
            attributeName="opacity"
            values="{c_flash}"
            keyTimes="{c_times}"
            dur="{c_dur}"
            repeatCount="indefinite"
          />
        </rect>
      </g>
    </g>"""

    return steve_svg + "\n" + creeper_svg


def render_svg(calendar: ContributionCalendar) -> str:
    """Render the complete animated Minecraft contribution graph SVG."""
    grid_pixel_h = 7 * CELL_STEP - BLOCK_GAP

    month_texts: list[str] = []
    for m in calendar.months:
        if m.total_weeks < 2 and m.week_index == 0:
            continue
        mx = GRID_X + m.week_index * CELL_STEP
        month_texts.append(
            f'<text x="{mx}" y="{GRID_Y - 26}" class="gh-label">{escape(m.name)}</text>'
        )

    weekday_texts = [
        f'<text x="{GRID_X - 8}" y="{GRID_Y + row * CELL_STEP + 10}" '
        f'text-anchor="end" class="gh-label">{label}</text>'
        for row, label in ((1, "Mon"), (3, "Wed"), (5, "Fri"))
    ]

    block_uses: list[str] = []
    for day in calendar.days:
        bx, by = _cell_xy(day.week_index, day.weekday)
        tooltip = escape(
            f"{day.count} contribution{'s' if day.count != 1 else ''} on {day.date}"
        )
        block_uses.append(
            f'<use href="#block-{day.level}" x="{bx}" y="{by}">'
            f"<title>{tooltip}</title></use>"
        )

    legend_y = GRID_Y + grid_pixel_h + 18
    legend_start_x = SVG_WIDTH - 148
    legend_items: list[str] = [
        f'<text x="{legend_start_x - 8}" y="{legend_y + 10}" '
        f'text-anchor="end" class="gh-label">Less</text>'
    ]
    for lvl in range(5):
        lx = legend_start_x + lvl * 16
        legend_items.append(f'<use href="#block-{lvl}" x="{lx}" y="{legend_y}"/>')
    legend_items.append(
        f'<text x="{legend_start_x + 5 * 16 + 4}" y="{legend_y + 10}" '
        f'class="gh-label">More</text>'
    )

    total_str = f"{calendar.total_contributions:,} contributions in the last year"
    safe_user = escape(calendar.username)

    svg = f"""<svg xmlns="http://www.w3.org/2000/svg"
     viewBox="0 0 {SVG_WIDTH} {SVG_HEIGHT}"
     width="{SVG_WIDTH}"
     height="{SVG_HEIGHT}"
     shape-rendering="crispEdges"
     role="img"
     aria-label="{safe_user} Minecraft animated contribution graph">
  <title>{safe_user} Minecraft Contribution Graph</title>
  <style>
    .gh-title {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
      font-size: 14px;
      font-weight: 600;
      fill: #e6edf3;
    }}
    .gh-label {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
      font-size: 11px;
      fill: #8b949e;
    }}
  </style>

  <defs>
    {_build_block_defs()}
  </defs>

  <!-- Clean GitHub-dark card frame -->
  <rect x="0.5" y="0.5" width="{SVG_WIDTH - 1}" height="{SVG_HEIGHT - 1}" rx="6" ry="6" fill="#0d1117" stroke="#30363d" stroke-width="1"/>

  <!-- Header -->
  <use href="#grass-icon" x="18" y="14"/>
  <text x="42" y="27" class="gh-title">{escape(total_str)}</text>

  <!-- Month & weekday labels -->
  <g id="month-labels">
    {"".join(month_texts)}
  </g>
  <g id="weekday-labels">
    {"".join(weekday_texts)}
  </g>

  <!-- Pixelated Minecraft Grid & Characters -->
  <g id="contribution-grid">
    {"".join(block_uses)}
  </g>

  {_build_steve_and_creeper(calendar)}

  <g id="legend">
    {"".join(legend_items)}
  </g>
</svg>
"""
    return svg


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(
        description="Generate an animated Minecraft contribution graph SVG."
    )
    parser.add_argument(
        "--username",
        default=os.environ.get("GITHUB_USERNAME", DEFAULT_USERNAME),
        help=f"GitHub username (default: {DEFAULT_USERNAME})",
    )
    parser.add_argument(
        "--output",
        default=DEFAULT_OUTPUT,
        help=f"Output SVG path (default: {DEFAULT_OUTPUT})",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Entry point for CLI execution."""
    args = parse_args(argv)
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        print(
            "Error: GITHUB_TOKEN environment variable is required.",
            file=sys.stderr,
        )
        return 1

    calendar = fetch_contribution_calendar(args.username, token)
    svg_content = render_svg(calendar)

    output_dir = os.path.dirname(os.path.abspath(args.output))
    if output_dir:
        os.makedirs(output_dir, exist_ok=True)

    with open(args.output, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(svg_content)

    print(
        f"Generated {args.output} for {calendar.username} "
        f"({calendar.total_contributions} contributions across {calendar.num_weeks} weeks)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
