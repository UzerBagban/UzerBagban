#!/usr/bin/env python3
"""Generate an animated Pac-Man GitHub contribution graph SVG.

Uses Python 3 standard library only. Fetches contribution calendar data from
GitHub's GraphQL API and renders a classic arcade Pac-Man maze with Pac-Man and
all four ghosts (Blinky, Pinky, Inky, Clyde) performing their authentic roles.
Uses SMIL animations only (no <script> tags or external URLs) for GitHub <img>
compatibility.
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
DEFAULT_OUTPUT = "assets/pacman-contributions.svg"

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

# Canvas & maze geometry (all pixel-aligned)
SVG_WIDTH = 912
SVG_HEIGHT = 248
GRID_X = 46
GRID_Y = 76
CELL_SIZE = 12
CELL_GAP = 4
CELL_STEP = CELL_SIZE + CELL_GAP  # 16 px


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


@dataclass(frozen=True)
class PathSample:
    """Single timestamped sample along Pac-Man's orthogonal maze route."""

    t: float
    week: float
    row: float
    dx: int
    dy: int
    angle: int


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
            "User-Agent": "pacman-contributions-svg-generator",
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


def _cell_xy(week: float, row: float) -> tuple[int, int]:
    """Return top-left pixel coordinates for a (week, row) grid coordinate."""
    return (
        int(round(GRID_X + week * CELL_STEP)),
        int(round(GRID_Y + row * CELL_STEP)),
    )


def _build_sprite_defs() -> str:
    """Build reusable arcade sprites: maze dots, cherry, power pellet, Pac-Man, ghosts."""
    # Level 0: Subtle dark maze dot (keeps grid structure readable)
    dot_0 = """
    <g id="dot-0">
      <rect x="5" y="5" width="2" height="2" fill="#1b222c"/>
    </g>"""

    # Level 1: Classic Pac-Dot
    dot_1 = """
    <g id="dot-1">
      <rect x="4" y="4" width="4" height="4" fill="#ffb8ae"/>
    </g>"""

    # Level 2: Golden Medium Pellet
    dot_2 = """
    <g id="dot-2">
      <rect x="3" y="4" width="6" height="4" fill="#ffd84d"/>
      <rect x="4" y="3" width="4" height="6" fill="#ffd84d"/>
      <rect x="4" y="4" width="2" height="2" fill="#fff3b0"/>
    </g>"""

    # Level 3: Classic Arcade Cherry
    dot_3 = """
    <g id="dot-3">
      <rect x="6" y="1" width="2" height="2" fill="#4ade80"/>
      <rect x="4" y="3" width="2" height="2" fill="#22c55e"/>
      <rect x="7" y="3" width="2" height="2" fill="#22c55e"/>
      <rect x="1" y="5" width="4" height="5" fill="#ef4444"/>
      <rect x="2" y="6" width="1" height="2" fill="#fecaca"/>
      <rect x="6" y="6" width="4" height="5" fill="#dc2626"/>
      <rect x="7" y="7" width="1" height="2" fill="#fecaca"/>
    </g>"""

    # Level 4: Flashing Power Pellet (Energizer)
    dot_4 = """
    <g id="dot-4">
      <g>
        <animate attributeName="opacity" values="1;0.35;1" dur="0.45s" repeatCount="indefinite"/>
        <rect x="3" y="2" width="6" height="8" fill="#ffb8ae"/>
        <rect x="2" y="3" width="8" height="6" fill="#ffb8ae"/>
        <rect x="4" y="4" width="4" height="4" fill="#ffffff"/>
      </g>
    </g>"""

    # Classic 14x14 Pac-Man sprites (oriented facing RIGHT; container rotates)
    pacman_open = """
    <g id="pacman-open">
      <rect x="4" y="0" width="6" height="1" fill="#ffff00"/>
      <rect x="2" y="1" width="10" height="1" fill="#ffff00"/>
      <rect x="1" y="2" width="12" height="1" fill="#ffff00"/>
      <rect x="1" y="3" width="10" height="1" fill="#ffff00"/>
      <rect x="0" y="4" width="9" height="1" fill="#ffff00"/>
      <rect x="0" y="5" width="7" height="1" fill="#ffff00"/>
      <rect x="0" y="6" width="5" height="2" fill="#ffff00"/>
      <rect x="0" y="8" width="7" height="1" fill="#ffff00"/>
      <rect x="0" y="9" width="9" height="1" fill="#ffff00"/>
      <rect x="1" y="10" width="10" height="1" fill="#ffff00"/>
      <rect x="1" y="11" width="12" height="1" fill="#ffff00"/>
      <rect x="2" y="12" width="10" height="1" fill="#ffff00"/>
      <rect x="4" y="13" width="6" height="1" fill="#ffff00"/>
    </g>"""

    pacman_wide = """
    <g id="pacman-wide">
      <rect x="4" y="0" width="6" height="1" fill="#ffff00"/>
      <rect x="2" y="1" width="9" height="1" fill="#ffff00"/>
      <rect x="1" y="2" width="8" height="1" fill="#ffff00"/>
      <rect x="1" y="3" width="6" height="1" fill="#ffff00"/>
      <rect x="0" y="4" width="5" height="6" fill="#ffff00"/>
      <rect x="1" y="10" width="6" height="1" fill="#ffff00"/>
      <rect x="1" y="11" width="8" height="1" fill="#ffff00"/>
      <rect x="2" y="12" width="9" height="1" fill="#ffff00"/>
      <rect x="4" y="13" width="6" height="1" fill="#ffff00"/>
    </g>"""

    pacman_closed = """
    <g id="pacman-closed">
      <rect x="4" y="0" width="6" height="14" fill="#ffff00"/>
      <rect x="2" y="1" width="10" height="12" fill="#ffff00"/>
      <rect x="1" y="2" width="12" height="10" fill="#ffff00"/>
      <rect x="0" y="4" width="14" height="6" fill="#ffff00"/>
    </g>"""

    # Ghost builder helper: 14x14 classic arcade ghost with 2-frame skirt animation
    ghost_defs: list[str] = []
    ghost_specs = [
        ("blinky", "#ff0000"),
        ("pinky", "#ffb8ff"),
        ("inky", "#00ffff"),
        ("clyde", "#ffb852"),
    ]
    for name, color in ghost_specs:
        ghost_defs.append(
            f"""
    <g id="ghost-{name}">
      <!-- Classic ghost dome & torso -->
      <rect x="5" y="0" width="4" height="1" fill="{color}"/>
      <rect x="3" y="1" width="8" height="1" fill="{color}"/>
      <rect x="2" y="2" width="10" height="1" fill="{color}"/>
      <rect x="1" y="3" width="12" height="3" fill="{color}"/>
      <rect x="0" y="6" width="14" height="6" fill="{color}"/>
      <!-- Skirt Frame A -->
      <g>
        <animate attributeName="opacity" values="1;0;1" calcMode="discrete" dur="0.32s" repeatCount="indefinite"/>
        <rect x="0" y="12" width="2" height="2" fill="{color}"/>
        <rect x="3" y="12" width="3" height="2" fill="{color}"/>
        <rect x="8" y="12" width="3" height="2" fill="{color}"/>
        <rect x="12" y="12" width="2" height="2" fill="{color}"/>
      </g>
      <!-- Skirt Frame B -->
      <g>
        <animate attributeName="opacity" values="0;1;0" calcMode="discrete" dur="0.32s" repeatCount="indefinite"/>
        <rect x="0" y="12" width="3" height="2" fill="{color}"/>
        <rect x="5" y="12" width="4" height="2" fill="{color}"/>
        <rect x="11" y="12" width="3" height="2" fill="{color}"/>
      </g>
      <!-- Classic Ghost Eyes -->
      <rect x="2" y="4" width="4" height="5" fill="#ffffff"/>
      <rect x="8" y="4" width="4" height="5" fill="#ffffff"/>
      <rect x="4" y="6" width="2" height="2" fill="#2121de"/>
      <rect x="10" y="6" width="2" height="2" fill="#2121de"/>
    </g>"""
        )

    # Frightened Blue Ghost (when Pac-Man eats a Power Pellet)
    frightened_def = """
    <g id="ghost-frightened">
      <rect x="5" y="0" width="4" height="1" fill="#2121ff"/>
      <rect x="3" y="1" width="8" height="1" fill="#2121ff"/>
      <rect x="2" y="2" width="10" height="1" fill="#2121ff"/>
      <rect x="1" y="3" width="12" height="3" fill="#2121ff"/>
      <rect x="0" y="6" width="14" height="6" fill="#2121ff"/>
      <rect x="0" y="12" width="2" height="2" fill="#2121ff"/>
      <rect x="3" y="12" width="3" height="2" fill="#2121ff"/>
      <rect x="8" y="12" width="3" height="2" fill="#2121ff"/>
      <rect x="12" y="12" width="2" height="2" fill="#2121ff"/>
      <!-- Scared square eyes & wavy mouth -->
      <rect x="3" y="5" width="2" height="2" fill="#ffb8ae"/>
      <rect x="9" y="5" width="2" height="2" fill="#ffb8ae"/>
      <rect x="2" y="9" width="2" height="1" fill="#ffb8ae"/>
      <rect x="4" y="8" width="2" height="1" fill="#ffb8ae"/>
      <rect x="6" y="9" width="2" height="1" fill="#ffb8ae"/>
      <rect x="8" y="8" width="2" height="1" fill="#ffb8ae"/>
      <rect x="10" y="9" width="2" height="1" fill="#ffb8ae"/>
    </g>"""

    return "\n".join(
        [
            dot_0,
            dot_1,
            dot_2,
            dot_3,
            dot_4,
            pacman_open,
            pacman_wide,
            pacman_closed,
            *ghost_defs,
            frightened_def,
        ]
    )


def _select_waypoints(calendar: ContributionCalendar) -> list[ContributionDay]:
    """Select key contribution targets across the year, ensuring energizers are hit."""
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

    # Pick up to 10 high-value waypoints distributed across active weeks,
    # guaranteeing top-level Power Pellets (level 4) are included.
    level4 = [d for d in active_days if d.level == 4]
    selected: list[ContributionDay] = []

    max_targets = 10
    if len(active_days) <= max_targets:
        selected = list(active_days)
    else:
        bucket_size = len(active_days) / max_targets
        for idx in range(max_targets):
            start = int(idx * bucket_size)
            end = max(start + 1, int((idx + 1) * bucket_size))
            bucket = active_days[start:end]
            best = max(bucket, key=lambda d: (d.level, d.count, -d.weekday))
            selected.append(best)

    # Ensure at least two level-4 energizers are visited if available
    seen = {(d.week_index, d.weekday) for d in selected}
    for d in level4[:2]:
        if (d.week_index, d.weekday) not in seen:
            selected.append(d)
            seen.add((d.week_index, d.weekday))

    selected.sort(key=lambda d: (d.week_index, d.weekday))
    return selected


def _build_orthogonal_route(
    waypoints: list[ContributionDay], num_weeks: int
) -> list[tuple[int, int]]:
    """Build a continuous orthogonal (Manhattan) closed-loop path through waypoints."""
    if not waypoints:
        return [(0, 3), (num_weeks - 1, 3), (0, 3)]

    route: list[tuple[int, int]] = [(0, waypoints[0].weekday)]
    for wp in waypoints:
        cur_w, cur_r = route[-1]
        if wp.week_index != cur_w:
            route.append((wp.week_index, cur_r))
        if wp.weekday != cur_r:
            route.append((wp.week_index, wp.weekday))

    # Return loop cleanly along bottom corridor (row 6) back to (0, row 0)
    last_w, last_r = route[-1]
    start_w, start_r = route[0]
    if last_r != 6:
        route.append((last_w, 6))
    if last_w != start_w:
        route.append((start_w, 6))
    if start_r != 6:
        route.append((start_w, start_r))

    # Deduplicate consecutive identical vertices
    deduped: list[tuple[int, int]] = []
    for pt in route:
        if not deduped or deduped[-1] != pt:
            deduped.append(pt)
    if len(deduped) < 2:
        deduped.append((min(num_weeks - 1, deduped[0][0] + 1), deduped[0][1]))
    return deduped


def _direction_angle(dx: int, dy: int) -> int:
    """Return Pac-Man rotation angle in degrees for an orthogonal step."""
    if dx > 0:
        return 0
    if dx < 0:
        return 180
    if dy > 0:
        return 90
    if dy < 0:
        return -90
    return 0


def _sample_pacman_timeline(
    route: list[tuple[int, int]],
    day_lookup: dict[tuple[int, int], ContributionDay],
) -> tuple[list[PathSample], dict[tuple[int, int], float], list[tuple[float, float]], float]:
    """Sample Pac-Man's constant-speed orthogonal route and record eaten cells.

    Returns:
        (samples, eaten_times, frightened_windows, total_duration_sec)
    """
    segments: list[tuple[tuple[int, int], tuple[int, int], int]] = []
    total_cells = 0
    for i in range(len(route) - 1):
        a = route[i]
        b = route[i + 1]
        dist = abs(b[0] - a[0]) + abs(b[1] - a[1])
        if dist == 0:
            continue
        segments.append((a, b, dist))
        total_cells += dist

    total_cells = max(1, total_cells)
    # ~5.5 cells per second gives crisp arcade speed
    total_dur = max(18.0, min(28.0, total_cells / 5.5))

    samples: list[PathSample] = []
    eaten_times: dict[tuple[int, int], float] = {}
    frightened_windows: list[tuple[float, float]] = []

    elapsed = 0
    for seg_idx, (a, b, dist) in enumerate(segments):
        dx = 0 if b[0] == a[0] else (1 if b[0] > a[0] else -1)
        dy = 0 if b[1] == a[1] else (1 if b[1] > a[1] else -1)
        angle = _direction_angle(dx, dy)

        for step in range(dist):
            w = a[0] + dx * step
            r = a[1] + dy * step
            t = elapsed / total_cells
            samples.append(PathSample(t=t, week=float(w), row=float(r), dx=dx, dy=dy, angle=angle))

            cell = day_lookup.get((w, r))
            if cell and cell.level > 0 and (w, r) not in eaten_times:
                eaten_times[(w, r)] = t
                if cell.level == 4:
                    frightened_windows.append((t, min(0.96, t + 0.14)))

            elapsed += 1

        if seg_idx == len(segments) - 1:
            samples.append(
                PathSample(t=1.0, week=float(b[0]), row=float(b[1]), dx=dx, dy=dy, angle=angle)
            )

    # Merge overlapping frightened windows
    merged_frightened: list[tuple[float, float]] = []
    for start, end in sorted(frightened_windows):
        if not merged_frightened or start > merged_frightened[-1][1]:
            merged_frightened.append((start, end))
        else:
            prev_s, prev_e = merged_frightened[-1]
            merged_frightened[-1] = (prev_s, max(prev_e, end))

    return samples, eaten_times, merged_frightened, total_dur


def _is_frightened(t: float, windows: list[tuple[float, float]]) -> bool:
    """Return True if t falls inside any Power Pellet frightened window."""
    return any(start <= t <= end for start, end in windows)


def _clamp_grid(week: float, row: float, num_weeks: int) -> tuple[float, float]:
    """Clamp coordinates inside the contribution maze."""
    return (
        max(0.0, min(float(num_weeks - 1), week)),
        max(0.0, min(6.0, row)),
    )


def _compute_ghost_tracks(
    samples: list[PathSample],
    frightened_windows: list[tuple[float, float]],
    num_weeks: int,
) -> dict[str, tuple[list[str], list[str], list[str], list[str]]]:
    """Compute true arcade-role trajectories for Blinky, Pinky, Inky, and Clyde."""
    n = len(samples)
    # Sample ~90 points so ghosts track maze corridors cleanly
    stride = max(1, n // 90)
    indices = list(range(0, n, stride))
    if indices[-1] != n - 1:
        indices.append(n - 1)

    tracks: dict[str, tuple[list[str], list[str], list[str], list[str]]] = {
        name: ([], [], [], []) for name in ("blinky", "pinky", "inky", "clyde")
    }

    for idx in indices:
        s = samples[idx]
        t_str = f"{s.t:.4f}"
        frightened = _is_frightened(s.t, frightened_windows)
        norm_op = "0" if frightened else "1"
        fright_op = "1" if frightened else "0"

        # 1. BLINKY (Red - Chaser): directly trails 4 steps behind Pac-Man
        blinky_idx = (idx - 4) % n
        bw, br = samples[blinky_idx].week, samples[blinky_idx].row
        if frightened:
            # Flee toward top-right corner when frightened
            bw, br = _clamp_grid(bw + 4, max(0.0, br - 2), num_weeks)
        bx, by = _cell_xy(bw, br)
        tracks["blinky"][0].append(f"{bx - 1} {by - 1}")
        tracks["blinky"][1].append(t_str)
        tracks["blinky"][2].append(norm_op)
        tracks["blinky"][3].append(fright_op)

        # 2. PINKY (Pink - Ambusher): targets 4 cells ahead of Pac-Man's heading
        pw, pr = _clamp_grid(s.week + 4 * s.dx, s.row + 4 * s.dy, num_weeks)
        if frightened:
            pw, pr = _clamp_grid(pw + 3 * -s.dx, 0.0, num_weeks)
        px, py = _cell_xy(pw, pr)
        tracks["pinky"][0].append(f"{px - 1} {py - 1}")
        tracks["pinky"][1].append(t_str)
        tracks["pinky"][2].append(norm_op)
        tracks["pinky"][3].append(fright_op)

        # 3. INKY (Cyan - Flanker): vector from Blinky doubled through 2 cells ahead
        ahead_w = s.week + 2 * s.dx
        ahead_r = s.row + 2 * s.dy
        iw, ir = _clamp_grid(2 * ahead_w - bw, 2 * ahead_r - br, num_weeks)
        if frightened:
            iw, ir = _clamp_grid(iw, 6.0, num_weeks)
        ix, iy = _cell_xy(iw, ir)
        tracks["inky"][0].append(f"{ix - 1} {iy - 1}")
        tracks["inky"][1].append(t_str)
        tracks["inky"][2].append(norm_op)
        tracks["inky"][3].append(fright_op)

        # 4. CLYDE (Orange - Shy): chases when far (>7 cells), retreats to bottom-left when close
        dist_to_pac = abs(s.week - 2.0) + abs(s.row - 6.0)
        if frightened or dist_to_pac < 8.0:
            cw, cr = 1.0, 6.0
        else:
            cw, cr = _clamp_grid(s.week - 7.0, 5.0 if s.row < 4 else 1.0, num_weeks)
        cx, cy = _cell_xy(cw, cr)
        tracks["clyde"][0].append(f"{cx - 1} {cy - 1}")
        tracks["clyde"][1].append(t_str)
        tracks["clyde"][2].append(norm_op)
        tracks["clyde"][3].append(fright_op)

    return tracks


def _build_actors_svg(
    samples: list[PathSample],
    frightened_windows: list[tuple[float, float]],
    total_dur: float,
    num_weeks: int,
) -> str:
    """Render Pac-Man and all 4 ghosts with synchronized arcade animations."""
    dur_str = f"{total_dur:.2f}s"

    # Downsample Pac-Man movement keyframes cleanly while keeping exact turn corners
    pac_xy: list[str] = []
    pac_times: list[str] = []
    pac_angles: list[str] = []

    prev_angle: int | None = None
    stride = max(1, len(samples) // 60)
    for idx, s in enumerate(samples):
        is_turn = prev_angle is not None and s.angle != prev_angle
        if idx == 0 or idx == len(samples) - 1 or is_turn or idx % stride == 0:
            x, y = _cell_xy(s.week, s.row)
            pac_xy.append(f"{x - 1} {y - 1}")
            pac_times.append(f"{s.t:.4f}")
            pac_angles.append(f"{s.angle} 7 7")
        prev_angle = s.angle

    xy_str = "; ".join(pac_xy)
    t_str = "; ".join(pac_times)
    ang_str = "; ".join(pac_angles)

    pacman_svg = f"""
    <!-- Animated Pac-Man (moves orthogonally, rotates into direction, chomps pellets) -->
    <g id="pacman-actor">
      <animateTransform
        attributeName="transform"
        type="translate"
        values="{xy_str}"
        keyTimes="{t_str}"
        dur="{dur_str}"
        repeatCount="indefinite"
      />
      <g>
        <animateTransform
          attributeName="transform"
          type="rotate"
          values="{ang_str}"
          keyTimes="{t_str}"
          calcMode="discrete"
          dur="{dur_str}"
          repeatCount="indefinite"
        />
        <use href="#pacman-closed">
          <animate attributeName="opacity" values="1;0;0;0;1" calcMode="discrete" dur="0.28s" repeatCount="indefinite"/>
        </use>
        <use href="#pacman-open">
          <animate attributeName="opacity" values="0;1;0;1;0" calcMode="discrete" dur="0.28s" repeatCount="indefinite"/>
        </use>
        <use href="#pacman-wide">
          <animate attributeName="opacity" values="0;0;1;0;0" calcMode="discrete" dur="0.28s" repeatCount="indefinite"/>
        </use>
      </g>
    </g>"""

    ghost_tracks = _compute_ghost_tracks(samples, frightened_windows, num_weeks)
    ghost_svgs: list[str] = []
    for name in ("blinky", "pinky", "inky", "clyde"):
        pos_list, t_list, norm_ops, fright_ops = ghost_tracks[name]
        g_xy = "; ".join(pos_list)
        g_t = "; ".join(t_list)
        g_norm = "; ".join(norm_ops)
        g_fright = "; ".join(fright_ops)
        ghost_svgs.append(
            f"""
    <g id="ghost-{name}-actor">
      <animateTransform
        attributeName="transform"
        type="translate"
        values="{g_xy}"
        keyTimes="{g_t}"
        dur="{dur_str}"
        repeatCount="indefinite"
      />
      <use href="#ghost-{name}">
        <animate attributeName="opacity" values="{g_norm}" keyTimes="{g_t}" calcMode="discrete" dur="{dur_str}" repeatCount="indefinite"/>
      </use>
      <use href="#ghost-frightened">
        <animate attributeName="opacity" values="{g_fright}" keyTimes="{g_t}" calcMode="discrete" dur="{dur_str}" repeatCount="indefinite"/>
      </use>
    </g>"""
        )

    return pacman_svg + "\n" + "\n".join(ghost_svgs)


def render_svg(calendar: ContributionCalendar) -> str:
    """Render the complete animated Pac-Man contribution graph SVG."""
    grid_pixel_w = calendar.num_weeks * CELL_STEP - CELL_GAP
    grid_pixel_h = 7 * CELL_STEP - CELL_GAP

    day_lookup = {(d.week_index, d.weekday): d for d in calendar.days}
    waypoints = _select_waypoints(calendar)
    route = _build_orthogonal_route(waypoints, calendar.num_weeks)
    samples, eaten_times, frightened_windows, total_dur = _sample_pacman_timeline(
        route, day_lookup
    )
    dur_str = f"{total_dur:.2f}s"

    # Month labels
    month_texts: list[str] = []
    for m in calendar.months:
        if m.total_weeks < 2 and m.week_index == 0:
            continue
        mx = GRID_X + m.week_index * CELL_STEP
        month_texts.append(
            f'<text x="{mx}" y="{GRID_Y - 14}" class="arcade-label">{escape(m.name)}</text>'
        )

    # Weekday labels
    weekday_texts = [
        f'<text x="{GRID_X - 8}" y="{GRID_Y + row * CELL_STEP + 9}" '
        f'text-anchor="end" class="arcade-label">{label}</text>'
        for row, label in ((1, "Mon"), (3, "Wed"), (5, "Fri"))
    ]

    # Contribution pellets / cherries / energizers (eaten when Pac-Man passes)
    dot_uses: list[str] = []
    for day in calendar.days:
        bx, by = _cell_xy(day.week_index, day.weekday)
        tooltip = escape(
            f"{day.count} contribution{'s' if day.count != 1 else ''} on {day.date}"
        )
        t_eat = eaten_times.get((day.week_index, day.weekday))
        if t_eat is not None and day.level > 0:
            t_on = max(0.0010, min(0.9700, t_eat))
            anim = (
                f'<animate attributeName="opacity" values="1;0;1" '
                f'keyTimes="0.0000;{t_on:.4f};0.9850" calcMode="discrete" '
                f'dur="{dur_str}" repeatCount="indefinite"/>'
            )
            dot_uses.append(
                f'<use href="#dot-{day.level}" x="{bx}" y="{by}">'
                f"<title>{tooltip}</title>{anim}</use>"
            )
        else:
            dot_uses.append(
                f'<use href="#dot-{day.level}" x="{bx}" y="{by}">'
                f"<title>{tooltip}</title></use>"
            )

    # Bottom arcade cast roles bar (left) + Less..More legend (right)
    footer_y = GRID_Y + grid_pixel_h + 24
    cast_items = [
        ("blinky", "Blinky · Chase", GRID_X),
        ("pinky", "Pinky · Ambush", GRID_X + 118),
        ("inky", "Inky · Flank", GRID_X + 242),
        ("clyde", "Clyde · Shy", GRID_X + 350),
    ]
    cast_svg_parts: list[str] = []
    for gid, label, cx in cast_items:
        cast_svg_parts.append(
            f'<g transform="translate({cx}, {footer_y - 1}) scale(0.85)">'
            f'<use href="#ghost-{gid}"/></g>'
            f'<text x="{cx + 16}" y="{footer_y + 9}" class="arcade-role">{label}</text>'
        )

    legend_start_x = SVG_WIDTH - 148
    legend_items: list[str] = [
        f'<text x="{legend_start_x - 8}" y="{footer_y + 9}" '
        f'text-anchor="end" class="arcade-label">Less</text>'
    ]
    for lvl in range(5):
        lx = legend_start_x + lvl * 16
        legend_items.append(f'<use href="#dot-{lvl}" x="{lx}" y="{footer_y}"/>')
    legend_items.append(
        f'<text x="{legend_start_x + 5 * 16 + 4}" y="{footer_y + 9}" '
        f'class="arcade-label">More</text>'
    )

    total_str = f"{calendar.total_contributions:,} contributions in the last year"
    safe_user = escape(calendar.username)

    maze_x = GRID_X - 8
    maze_y = GRID_Y - 8
    maze_w = grid_pixel_w + 16
    maze_h = grid_pixel_h + 16

    svg = f"""<svg xmlns="http://www.w3.org/2000/svg"
     viewBox="0 0 {SVG_WIDTH} {SVG_HEIGHT}"
     width="{SVG_WIDTH}"
     height="{SVG_HEIGHT}"
     shape-rendering="crispEdges"
     role="img"
     aria-label="{safe_user} Pac-Man animated contribution graph">
  <title>{safe_user} Pac-Man Contribution Arcade</title>
  <style>
    .arcade-title {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
      font-size: 14px;
      font-weight: 600;
      fill: #e6edf3;
    }}
    .arcade-score {{
      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
      font-size: 12px;
      font-weight: 700;
      fill: #ffd84d;
    }}
    .arcade-label {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
      font-size: 11px;
      fill: #8b949e;
    }}
    .arcade-role {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
      font-size: 11px;
      fill: #c9d1d9;
    }}
  </style>

  <defs>
    {_build_sprite_defs()}
  </defs>

  <!-- GitHub-dark arcade frame -->
  <rect x="0.5" y="0.5" width="{SVG_WIDTH - 1}" height="{SVG_HEIGHT - 1}" rx="6" ry="6" fill="#0d1117" stroke="#30363d" stroke-width="1"/>

  <!-- Top Arcade HUD -->
  <use href="#pacman-open" x="18" y="16"/>
  <text x="40" y="28" class="arcade-title">{escape(total_str)}</text>
  <text x="{SVG_WIDTH - 20}" y="27" text-anchor="end" class="arcade-score">1UP · {calendar.total_contributions:,} PTS</text>

  <!-- Month & weekday labels -->
  <g id="month-labels">
    {"".join(month_texts)}
  </g>
  <g id="weekday-labels">
    {"".join(weekday_texts)}
  </g>

  <!-- Classic Neon-Blue Double-Line Pac-Man Maze Border -->
  <rect x="{maze_x}" y="{maze_y}" width="{maze_w}" height="{maze_h}" rx="4" ry="4" fill="#06090f" stroke="#2121ff" stroke-width="2"/>
  <rect x="{maze_x + 3}" y="{maze_y + 3}" width="{maze_w - 6}" height="{maze_h - 6}" rx="2" ry="2" fill="none" stroke="#1919a6" stroke-width="1"/>

  <!-- Contribution Pellets, Cherries, and Power Pellets -->
  <g id="contribution-grid">
    {"".join(dot_uses)}
  </g>

  <!-- Pac-Man + All 4 Classic Ghosts -->
  {_build_actors_svg(samples, frightened_windows, total_dur, calendar.num_weeks)}

  <!-- Footer: Ghost Roles & Legend -->
  <g id="ghost-roles">
    {"".join(cast_svg_parts)}
  </g>
  <g id="legend">
    {"".join(legend_items)}
  </g>
</svg>
"""
    return svg


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(
        description="Generate an animated Pac-Man contribution graph SVG."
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
