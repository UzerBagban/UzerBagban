#!/usr/bin/env python3
"""Generate an animated pixelated Minecraft contribution graph SVG for GitHub profiles.

Uses Python 3 standard library only. Fetches contribution calendar data from
GitHub's GraphQL API and renders an SVG using SMIL animations (no <script>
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

# Canvas & grid geometry (all integer pixel coordinates for crispEdges rendering)
SVG_WIDTH = 928
SVG_HEIGHT = 248
GRID_X = 48
GRID_Y = 78
BLOCK_SIZE = 14
BLOCK_GAP = 2
CELL_STEP = BLOCK_SIZE + BLOCK_GAP  # 16 px per week/day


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
    """Build reusable 14x14 pixelated Minecraft block sprites in <defs>."""
    # Each block is 14x14 px (7x7 sub-pixels at 2x2 px each) for crisp pixel art.
    # Level 0: Dark Deepslate / Bedrock
    block_0 = """
    <g id="block-0">
      <rect width="14" height="14" fill="#161b22"/>
      <rect x="0" y="0" width="14" height="2" fill="#1d242e"/>
      <rect x="0" y="0" width="2" height="14" fill="#1a2029"/>
      <rect x="0" y="12" width="14" height="2" fill="#0f1318"/>
      <rect x="12" y="2" width="2" height="10" fill="#11151b"/>
      <rect x="4" y="4" width="2" height="2" fill="#1e2530"/>
      <rect x="8" y="8" width="2" height="2" fill="#11151b"/>
    </g>"""

    # Level 1: Coal / Stone Ore
    block_1 = """
    <g id="block-1">
      <rect width="14" height="14" fill="#3a414a"/>
      <rect x="0" y="0" width="14" height="2" fill="#4f5864"/>
      <rect x="0" y="2" width="2" height="10" fill="#47505b"/>
      <rect x="0" y="12" width="14" height="2" fill="#262b32"/>
      <rect x="12" y="2" width="2" height="10" fill="#2b3038"/>
      <rect x="4" y="2" width="4" height="2" fill="#16191d"/>
      <rect x="2" y="4" width="4" height="2" fill="#16191d"/>
      <rect x="8" y="6" width="4" height="4" fill="#16191d"/>
      <rect x="4" y="8" width="2" height="4" fill="#1d2126"/>
      <rect x="6" y="4" width="2" height="2" fill="#5b6573"/>
    </g>"""

    # Level 2: Mossy Cobblestone / Iron-Moss Block
    block_2 = """
    <g id="block-2">
      <rect width="14" height="14" fill="#2d5239"/>
      <rect x="0" y="0" width="14" height="2" fill="#437850"/>
      <rect x="0" y="2" width="2" height="10" fill="#396645"/>
      <rect x="0" y="12" width="14" height="2" fill="#1d3625"/>
      <rect x="12" y="2" width="2" height="10" fill="#23422d"/>
      <rect x="2" y="2" width="4" height="2" fill="#5ca355"/>
      <rect x="8" y="4" width="4" height="2" fill="#63b058"/>
      <rect x="4" y="6" width="4" height="2" fill="#4d5761"/>
      <rect x="2" y="8" width="2" height="2" fill="#6d7782"/>
      <rect x="8" y="8" width="4" height="4" fill="#3c7347"/>
      <rect x="4" y="10" width="4" height="2" fill="#5ca355"/>
    </g>"""

    # Level 3: Emerald Ore
    block_3 = """
    <g id="block-3">
      <rect width="14" height="14" fill="#2c343e"/>
      <rect x="0" y="0" width="14" height="2" fill="#3d4754"/>
      <rect x="0" y="2" width="2" height="10" fill="#353f4b"/>
      <rect x="0" y="12" width="14" height="2" fill="#1d232a"/>
      <rect x="12" y="2" width="2" height="10" fill="#212830"/>
      <rect x="4" y="2" width="4" height="2" fill="#16a34a"/>
      <rect x="2" y="4" width="4" height="4" fill="#22c55e"/>
      <rect x="2" y="4" width="2" height="2" fill="#86efac"/>
      <rect x="8" y="6" width="4" height="4" fill="#22c55e"/>
      <rect x="8" y="6" width="2" height="2" fill="#86efac"/>
      <rect x="6" y="10" width="4" height="2" fill="#15803d"/>
    </g>"""

    # Level 4: Diamond Ore (with animated glint)
    block_4 = """
    <g id="block-4">
      <rect width="14" height="14" fill="#28313c"/>
      <rect x="0" y="0" width="14" height="2" fill="#3b4757"/>
      <rect x="0" y="2" width="2" height="10" fill="#333e4c"/>
      <rect x="0" y="12" width="14" height="2" fill="#192028"/>
      <rect x="12" y="2" width="2" height="10" fill="#1e262f"/>
      <rect x="2" y="2" width="4" height="4" fill="#06b6d4"/>
      <rect x="2" y="2" width="2" height="2" fill="#a5f3fc"/>
      <rect x="8" y="4" width="4" height="4" fill="#22d3ee"/>
      <rect x="8" y="4" width="2" height="2" fill="#ecfeff">
        <animate attributeName="opacity" values="0.7;1;0.5;1;0.7" dur="2.6s" repeatCount="indefinite"/>
      </rect>
      <rect x="4" y="8" width="4" height="4" fill="#0891b2"/>
      <rect x="4" y="8" width="2" height="2" fill="#67e8f9"/>
      <rect x="10" y="10" width="2" height="2" fill="#22d3ee"/>
    </g>"""

    return "\n".join([block_0, block_1, block_2, block_3, block_4])


def _build_torch_defs() -> str:
    """Build pixel-art flickering cave wall torch sprite."""
    return """
    <g id="cave-torch">
      <circle cx="4" cy="4" r="14" fill="#f59e0b" opacity="0.14">
        <animate attributeName="r" values="13;16;14;15;13" dur="1.4s" repeatCount="indefinite"/>
        <animate attributeName="opacity" values="0.12;0.20;0.13;0.18;0.12" dur="1.4s" repeatCount="indefinite"/>
      </circle>
      <!-- Stick -->
      <rect x="3" y="6" width="2" height="10" fill="#7c4a21"/>
      <rect x="3" y="8" width="2" height="2" fill="#5c3515"/>
      <!-- Flame pixels -->
      <rect x="2" y="2" width="4" height="4" fill="#f97316"/>
      <rect x="3" y="0" width="2" height="4" fill="#fbbf24">
        <animate attributeName="y" values="0;1;0;-1;0" dur="0.7s" repeatCount="indefinite"/>
      </rect>
      <rect x="3" y="3" width="2" height="2" fill="#fef08a"/>
    </g>"""


def _select_steve_targets(calendar: ContributionCalendar) -> list[ContributionDay]:
    """Choose a balanced chronological set of blocks for Steve to mine."""
    active_days = [d for d in calendar.days if d.level > 0]
    active_days.sort(key=lambda d: (d.week_index, d.weekday))

    if not active_days:
        # Fallback scenic path across the cave if the account has 0 contributions
        step = max(1, calendar.num_weeks // 8)
        return [
            ContributionDay(
                date="fallback",
                weekday=(i * 2) % 7,
                count=0,
                level=0,
                week_index=min(calendar.num_weeks - 1, i * step),
            )
            for i in range(8)
        ]

    # Prefer up to 10 targets spread across the year, favoring higher-tier ores per region
    max_targets = 10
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
    """Compute synchronized SMIL keyframes for Steve, his pickaxe, and mining sparks.

    Returns:
        (duration_str, xy_values, key_times, swing_values, spark_opacity_values)
    """
    # Anchor offset: Steve sprite is 20x28 px; feet align to bottom of target block.
    # Offset places Steve slightly left of the block so his pickaxe hits the block center.
    def steve_pos(day: ContributionDay) -> tuple[int, int]:
        cx, cy = _cell_xy(day.week_index, day.weekday)
        return (cx - 12, cy - 14)

    n = len(targets)
    # Give each target equal time slice: walk -> pause & mine -> move on
    total_dur = max(12.0, n * 2.4)
    duration_str = f"{total_dur:.1f}s"

    pos_vals: list[str] = []
    times: list[str] = []
    swing_vals: list[str] = []
    spark_vals: list[str] = []

    # Build piecewise timeline across [0, 1]
    # For each target i in [0..n-1], allocate segment [i/n .. (i+1)/n]:
    #   +0.00: arrive at target[i]
    #   +0.30: pause still while swinging pickaxe down (spark on!)
    #   +0.55: pickaxe back up (spark fade)
    #   +0.78: second strike down (spark on!)
    #   +0.92: finish strike, prepare to walk to next
    first_x, first_y = steve_pos(targets[0])

    for idx, target in enumerate(targets):
        x, y = steve_pos(target)
        seg_start = idx / n
        seg_len = 1.0 / n

        t0 = seg_start
        t1 = seg_start + 0.25 * seg_len
        t2 = seg_start + 0.45 * seg_len
        t3 = seg_start + 0.65 * seg_len
        t4 = seg_start + 0.85 * seg_len

        for t, angle, spark in (
            (t0, "0 13 13", "0"),
            (t1, "-38 13 13", "0"),
            (t2, "32 13 13", "1"),
            (t3, "-32 13 13", "0.2"),
            (t4, "28 13 13", "1"),
        ):
            times.append(f"{t:.4f}")
            pos_vals.append(f"{x} {y}")
            swing_vals.append(angle)
            spark_vals.append(spark)

    # Close loop cleanly back to first target
    times.append("1.0000")
    pos_vals.append(f"{first_x} {first_y}")
    swing_vals.append("0 13 13")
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
    """Compute patrol keyframes for the Creeper following nearby Steve's path."""
    # Creeper sprite is 16x28 px; patrol slightly behind/across the grid
    patrol_points: list[tuple[int, int]] = []
    for i, day in enumerate(targets):
        week = max(0, min(num_weeks - 1, day.week_index - 3 if day.week_index >= 3 else day.week_index + 3))
        row = min(6, max(0, day.weekday + (1 if i % 2 == 0 else -1)))
        cx, cy = _cell_xy(week, row)
        patrol_points.append((cx, cy - 14))

    if not patrol_points:
        patrol_points = [(_cell_xy(10, 3)[0], _cell_xy(10, 3)[1] - 14)]

    # Reverse sweep back for smooth patrol loop
    loop_points = patrol_points + list(reversed(patrol_points[1:-1])) + [patrol_points[0]]
    total_dur = max(14.0, len(targets) * 2.4)

    pos_vals: list[str] = []
    times: list[str] = []
    flash_vals: list[str] = []

    count = len(loop_points)
    for idx, (x, y) in enumerate(loop_points):
        t = idx / max(1, count - 1)
        times.append(f"{t:.4f}")
        pos_vals.append(f"{x} {y}")
        # Brief classic Creeper hiss-flash at two patrol stops
        flash_vals.append("0.65" if idx in (2, max(3, count // 2)) else "0")

    return (
        f"{total_dur:.1f}s",
        "; ".join(pos_vals),
        "; ".join(times),
        "; ".join(flash_vals),
    )


def _build_steve_and_creeper(calendar: ContributionCalendar) -> str:
    """Render animated pixel-art Steve (with diamond pickaxe + sparks) and Creeper."""
    targets = _select_steve_targets(calendar)
    s_dur, s_xy, s_times, s_swing, s_spark = _build_steve_animation_tracks(targets)
    c_dur, c_xy, c_times, c_flash = _build_creeper_animation_tracks(
        targets, calendar.num_weeks
    )

    steve_svg = f"""
    <!-- Animated Pixel-Art Steve with Diamond Pickaxe -->
    <g id="steve-actor">
      <animateTransform
        attributeName="transform"
        type="translate"
        values="{s_xy}"
        keyTimes="{s_times}"
        dur="{s_dur}"
        repeatCount="indefinite"
      />
      <!-- Walk/mining bob -->
      <g>
        <animateTransform
          attributeName="transform"
          type="translate"
          values="0 0; 0 -2; 0 0; 0 -1; 0 0"
          dur="0.6s"
          repeatCount="indefinite"
        />
        <!-- Shadow on block -->
        <rect x="4" y="27" width="12" height="2" fill="#000000" opacity="0.45"/>

        <!-- Head (8x8 at 2px/px = 16x16, shifted right) -->
        <rect x="4" y="0" width="10" height="10" fill="#d9a074"/>
        <!-- Hair -->
        <rect x="4" y="0" width="10" height="3" fill="#472c18"/>
        <rect x="4" y="2" width="2" height="3" fill="#472c18"/>
        <!-- Eye & nose/beard facing right -->
        <rect x="10" y="4" width="2" height="2" fill="#ffffff"/>
        <rect x="12" y="4" width="2" height="2" fill="#3b369c"/>
        <rect x="10" y="8" width="4" height="2" fill="#7c4b27"/>

        <!-- Torso (teal shirt) -->
        <rect x="5" y="10" width="8" height="9" fill="#179eb3"/>
        <rect x="5" y="10" width="2" height="9" fill="#117b8c"/>
        <rect x="11" y="10" width="2" height="3" fill="#23bfd6"/>

        <!-- Legs (indigo trousers + grey boots) -->
        <rect x="5" y="19" width="4" height="6" fill="#2c398f">
          <animate attributeName="height" values="6;5;6;6" dur="0.5s" repeatCount="indefinite"/>
        </rect>
        <rect x="9" y="19" width="4" height="6" fill="#232e73">
          <animate attributeName="height" values="5;6;5;6" dur="0.5s" repeatCount="indefinite"/>
        </rect>
        <rect x="5" y="25" width="4" height="3" fill="#4e535c"/>
        <rect x="9" y="25" width="4" height="3" fill="#3a3e45"/>

        <!-- Swinging Arm + Diamond Pickaxe -->
        <g id="steve-pickaxe-arm">
          <animateTransform
            attributeName="transform"
            type="rotate"
            values="{s_swing}"
            keyTimes="{s_times}"
            dur="{s_dur}"
            repeatCount="indefinite"
          />
          <!-- Sleeve & skin arm -->
          <rect x="11" y="11" width="6" height="3" fill="#1aaec4"/>
          <rect x="15" y="11" width="4" height="3" fill="#d9a074"/>
          <!-- Wooden handle -->
          <rect x="17" y="4" width="2" height="10" fill="#7a4c25"/>
          <rect x="19" y="2" width="2" height="4" fill="#945f32"/>
          <!-- Diamond pickaxe head -->
          <rect x="15" y="0" width="8" height="2" fill="#22d3ee"/>
          <rect x="21" y="2" width="2" height="6" fill="#06b6d4"/>
          <rect x="15" y="0" width="2" height="2" fill="#a5f3fc"/>
          <rect x="21" y="6" width="2" height="2" fill="#0891b2"/>
        </g>

        <!-- Mining particle sparks -->
        <g id="mining-sparks">
          <animate
            attributeName="opacity"
            values="{s_spark}"
            keyTimes="{s_times}"
            dur="{s_dur}"
            repeatCount="indefinite"
          />
          <rect x="19" y="16" width="2" height="2" fill="#67e8f9">
            <animate attributeName="y" values="18;12;16" dur="0.45s" repeatCount="indefinite"/>
          </rect>
          <rect x="23" y="14" width="2" height="2" fill="#fef08a">
            <animate attributeName="x" values="21;26;22" dur="0.45s" repeatCount="indefinite"/>
          </rect>
          <rect x="22" y="20" width="2" height="2" fill="#4ade80">
            <animate attributeName="y" values="20;15;21" dur="0.5s" repeatCount="indefinite"/>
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

        <!-- Creeper Head (14x12 px) -->
        <rect x="1" y="0" width="14" height="12" fill="#4ea832"/>
        <rect x="1" y="0" width="4" height="2" fill="#68c947"/>
        <rect x="9" y="0" width="4" height="2" fill="#3a8523"/>
        <rect x="13" y="2" width="2" height="8" fill="#33751e"/>
        <rect x="3" y="10" width="2" height="2" fill="#3a8523"/>
        <!-- Iconic Creeper Face -->
        <rect x="3" y="3" width="3" height="3" fill="#0e140d"/>
        <rect x="10" y="3" width="3" height="3" fill="#0e140d"/>
        <rect x="6" y="6" width="4" height="2" fill="#0e140d"/>
        <rect x="4" y="8" width="2" height="3" fill="#0e140d"/>
        <rect x="10" y="8" width="2" height="3" fill="#0e140d"/>
        <rect x="6" y="8" width="4" height="2" fill="#0e140d"/>

        <!-- Torso -->
        <rect x="3" y="12" width="10" height="10" fill="#46992c"/>
        <rect x="3" y="12" width="2" height="10" fill="#5cb83d"/>
        <rect x="11" y="12" width="2" height="10" fill="#31701d"/>
        <rect x="5" y="14" width="4" height="3" fill="#3a8523"/>

        <!-- 4 Stubby Feet -->
        <rect x="2" y="22" width="5" height="5" fill="#3a8523"/>
        <rect x="9" y="22" width="5" height="5" fill="#2e6b1b"/>
        <rect x="2" y="25" width="2" height="2" fill="#1c4510"/>
        <rect x="5" y="25" width="2" height="2" fill="#1c4510"/>
        <rect x="9" y="25" width="2" height="2" fill="#1c4510"/>
        <rect x="12" y="25" width="2" height="2" fill="#1c4510"/>

        <!-- Subtle white hiss-charge flash overlay -->
        <rect x="1" y="0" width="14" height="27" fill="#ffffff" opacity="0">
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
    grid_pixel_w = calendar.num_weeks * CELL_STEP - BLOCK_GAP
    grid_pixel_h = 7 * CELL_STEP - BLOCK_GAP

    # Build cave border pixels along top & bottom edges
    cave_frame_rects: list[str] = []
    for x in range(0, SVG_WIDTH, 16):
        shade = "#121720" if (x // 16) % 2 == 0 else "#161c26"
        cave_frame_rects.append(
            f'<rect x="{x}" y="0" width="16" height="6" fill="{shade}"/>'
        )
        cave_frame_rects.append(
            f'<rect x="{x}" y="{SVG_HEIGHT - 6}" width="16" height="6" fill="{shade}"/>'
        )
    # Stalactites hanging subtly on left/right top corners
    stalactite_xs = [28, 188, 364, 556, 740, 884]
    for sx in stalactite_xs:
        cave_frame_rects.append(
            f'<rect x="{sx}" y="6" width="6" height="4" fill="#161c26"/>'
            f'<rect x="{sx + 2}" y="10" width="2" height="4" fill="#121720"/>'
        )

    # Month labels (skip overlapping very-short leading partial month if < 2 weeks)
    month_texts: list[str] = []
    for m in calendar.months:
        if m.total_weeks < 2 and m.week_index == 0:
            continue
        mx = GRID_X + m.week_index * CELL_STEP
        month_texts.append(
            f'<text x="{mx}" y="{GRID_Y - 8}" class="mc-label">{escape(m.name)}</text>'
        )

    # Weekday labels
    day_labels = [
        (1, "Mon"),
        (3, "Wed"),
        (5, "Fri"),
    ]
    weekday_texts = [
        f'<text x="{GRID_X - 8}" y="{GRID_Y + row * CELL_STEP + 11}" '
        f'text-anchor="end" class="mc-label">{label}</text>'
        for row, label in day_labels
    ]

    # Contribution block tiles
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

    # Legend blocks at bottom right
    legend_y = GRID_Y + grid_pixel_h + 24
    legend_start_x = SVG_WIDTH - 178
    legend_items: list[str] = [
        f'<text x="{legend_start_x - 8}" y="{legend_y + 11}" '
        f'text-anchor="end" class="mc-label">Less</text>'
    ]
    for lvl in range(5):
        lx = legend_start_x + lvl * 18
        legend_items.append(f'<use href="#block-{lvl}" x="{lx}" y="{legend_y}"/>')
    legend_items.append(
        f'<text x="{legend_start_x + 5 * 18 + 2}" y="{legend_y + 11}" '
        f'class="mc-label">More</text>'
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
  <title>{safe_user} Minecraft Contribution Cave</title>
  <style>
    .mc-title {{
      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Courier New", monospace;
      font-size: 13px;
      font-weight: 700;
      fill: #e6edf3;
      letter-spacing: 0.6px;
    }}
    .mc-sub {{
      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Courier New", monospace;
      font-size: 11px;
      font-weight: 600;
      fill: #7ee787;
    }}
    .mc-label {{
      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Courier New", monospace;
      font-size: 10px;
      fill: #8b949e;
    }}
    .mc-hint {{
      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Courier New", monospace;
      font-size: 10px;
      fill: #6e7681;
    }}
  </style>

  <defs>
    {_build_block_defs()}
    {_build_torch_defs()}
  </defs>

  <!-- Dark cave background blending with GitHub dark mode -->
  <rect x="0" y="0" width="{SVG_WIDTH}" height="{SVG_HEIGHT}" rx="6" ry="6" fill="#0d1117"/>
  <rect x="1" y="1" width="{SVG_WIDTH - 2}" height="{SVG_HEIGHT - 2}" rx="5" ry="5" fill="#0b0e14" stroke="#21262d" stroke-width="1"/>

  <!-- Cave ceiling & bedrock floor tiles -->
  <g id="cave-frame">
    {"".join(cave_frame_rects)}
  </g>

  <!-- Wall torches -->
  <use href="#cave-torch" x="16" y="22"/>
  <use href="#cave-torch" x="{SVG_WIDTH - 24}" y="22"/>

  <!-- Header -->
  <use href="#block-4" x="48" y="22"/>
  <text x="70" y="34" class="mc-title">{safe_user} // Contribution Cave</text>
  <text x="{SVG_WIDTH - 40}" y="34" text-anchor="end" class="mc-sub">{escape(total_str)}</text>

  <!-- Cave grid backdrop -->
  <rect x="{GRID_X - 6}" y="{GRID_Y - 6}" width="{grid_pixel_w + 12}" height="{grid_pixel_h + 12}" rx="3" fill="#0d1117" stroke="#1b222c" stroke-width="1"/>

  <!-- Month & weekday labels -->
  <g id="month-labels">
    {"".join(month_texts)}
  </g>
  <g id="weekday-labels">
    {"".join(weekday_texts)}
  </g>

  <!-- 52/53x7 Minecraft Block Contribution Grid -->
  <g id="contribution-grid">
    {"".join(block_uses)}
  </g>

  <!-- Animated Minecraft Characters -->
  {_build_steve_and_creeper(calendar)}

  <!-- Footer Legend -->
  <g id="legend">
    <text x="{GRID_X}" y="{legend_y + 11}" class="mc-hint">Deepslate · Coal · Moss · Emerald · Diamond</text>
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
