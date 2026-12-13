#!/usr/bin/env python3
"""Generate an authentic animated Pac-Man GitHub contribution graph SVG.

Uses Python 3 standard library only. Fetches contribution calendar data from
GitHub's GraphQL API and runs a deterministic grid-based Pac-Man simulation
where Pac-Man clears all contribution pellets while Blinky (Chase), Pinky
(Ambush), Inky (Flank), and Clyde (Shy) execute their real arcade AI roles,
including Frightened Blue mode and Ghost Eyes returning to regenerate when eaten.

Uses SMIL animations only (no <script> tags or external URLs) for GitHub <img>
compatibility.
"""

from __future__ import annotations

import argparse
from collections import deque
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
NUM_ROWS = 7

DIRS: tuple[tuple[int, int], ...] = ((1, 0), (0, 1), (-1, 0), (0, -1))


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


@dataclass
class GhostState:
    """Mutable arcade state for one ghost during deterministic simulation."""

    name: str
    x: int
    y: int
    dx: int
    dy: int
    mode: str  # "normal" | "frightened" | "eyes"
    release_tick: int
    scatter_target: tuple[int, int]


@dataclass(frozen=True)
class SimulationResult:
    """Recorded frame-by-frame Pac-Man simulation timeline."""

    num_ticks: int
    duration_sec: float
    pac_positions: list[tuple[int, int]]
    pac_angles: list[int]
    eaten_pellets: dict[tuple[int, int], int]  # (x, y) -> tick eaten
    ghost_positions: dict[str, list[tuple[int, int]]]
    ghost_modes: dict[str, list[str]]  # "normal" | "frightened" | "flash" | "eyes"
    ghosts_eaten_count: int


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


def _cell_xy(week: int, row: int) -> tuple[int, int]:
    """Return top-left pixel coordinates for a (week, row) cell."""
    return (GRID_X + week * CELL_STEP, GRID_Y + row * CELL_STEP)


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


def _in_bounds(x: int, y: int, num_weeks: int) -> bool:
    """Check whether (x, y) is inside the contribution grid."""
    return 0 <= x < num_weeks and 0 <= y < NUM_ROWS


def _bfs_next_step(
    start: tuple[int, int],
    goals: set[tuple[int, int]],
    blocked: set[tuple[int, int]],
    caution: set[tuple[int, int]],
    num_weeks: int,
) -> tuple[int, int] | None:
    """Find first orthogonal step from start toward nearest goal avoiding blocked tiles."""
    if not goals or start in goals:
        return None

    queue: deque[tuple[tuple[int, int], tuple[int, int] | None]] = deque([(start, None)])
    visited: set[tuple[int, int]] = {start}

    # First pass: avoid both blocked (ghost tile) and caution (ghost adjacent)
    while queue:
        pos, first_step = queue.popleft()
        for dx, dy in DIRS:
            nx, ny = pos[0] + dx, pos[1] + dy
            nxt = (nx, ny)
            if not _in_bounds(nx, ny, num_weeks) or nxt in visited:
                continue
            if nxt in blocked or nxt in caution:
                continue
            step = nxt if first_step is None else first_step
            if nxt in goals:
                return step
            visited.add(nxt)
            queue.append((nxt, step))

    # Fallback pass: avoid only exact ghost tiles
    queue = deque([(start, None)])
    visited = {start}
    while queue:
        pos, first_step = queue.popleft()
        for dx, dy in DIRS:
            nx, ny = pos[0] + dx, pos[1] + dy
            nxt = (nx, ny)
            if not _in_bounds(nx, ny, num_weeks) or nxt in visited:
                continue
            if nxt in blocked:
                continue
            step = nxt if first_step is None else first_step
            if nxt in goals:
                return step
            visited.add(nxt)
            queue.append((nxt, step))

    return None


def _choose_pacman_move(
    px: int,
    py: int,
    pdx: int,
    pdy: int,
    pellets: dict[tuple[int, int], int],
    ghosts: list[GhostState],
    fright_timer: int,
    num_weeks: int,
) -> tuple[int, int]:
    """Choose Pac-Man's next 1-tile orthogonal move like a skilled arcade player."""
    dangerous = [g for g in ghosts if g.mode == "normal"]
    frightened = [g for g in ghosts if g.mode == "frightened"]

    blocked = {(g.x, g.y) for g in dangerous}
    caution: set[tuple[int, int]] = set()
    for g in dangerous:
        for dx, dy in DIRS:
            ax, ay = g.x + dx, g.y + dy
            if _in_bounds(ax, ay, num_weeks):
                caution.add((ax, ay))

    # 1. If a dangerous ghost is very close (<= 3 tiles) and a Power Pellet is nearby, grab it
    energizers = {pos for pos, lvl in pellets.items() if lvl == 4}
    nearest_danger = min(
        (abs(g.x - px) + abs(g.y - py) for g in dangerous),
        default=999,
    )
    if energizers and nearest_danger <= 4:
        step = _bfs_next_step((px, py), energizers, blocked, caution, num_weeks)
        if step:
            return step[0] - px, step[1] - py

    # 2. If in Frightened Mode and a scared ghost is within 6 tiles, hunt it!
    if fright_timer > 1 and frightened:
        scared_goals = {(g.x, g.y) for g in frightened if abs(g.x - px) + abs(g.y - py) <= 6}
        if scared_goals:
            step = _bfs_next_step((px, py), scared_goals, blocked, caution, num_weeks)
            if step:
                return step[0] - px, step[1] - py

    # 3. Otherwise head to the nearest uneaten contribution pellet safely
    if pellets:
        step = _bfs_next_step((px, py), set(pellets.keys()), blocked, caution, num_weeks)
        if step:
            return step[0] - px, step[1] - py

    # 4. Safe fallback: move to neighbor farthest from dangerous ghosts, preferring forward
    best_dir = (pdx, pdy)
    best_score = -10**9
    for dx, dy in DIRS:
        nx, ny = px + dx, py + dy
        if not _in_bounds(nx, ny, num_weeks):
            continue
        min_g = min((abs(g.x - nx) + abs(g.y - ny) for g in dangerous), default=20)
        forward_bonus = 1 if (dx, dy) == (pdx, pdy) else 0
        score = min_g * 10 + forward_bonus
        if score > best_score:
            best_score = score
            best_dir = (dx, dy)
    return best_dir


def _ghost_target_tile(
    ghost: GhostState,
    px: int,
    py: int,
    pdx: int,
    pdy: int,
    blinky: GhostState,
    scatter_active: bool,
    ghost_home: tuple[int, int],
    num_weeks: int,
) -> tuple[int, int]:
    """Compute exact arcade target tile for each ghost's role."""
    if ghost.mode == "eyes":
        return ghost_home
    if scatter_active and ghost.mode == "normal":
        return ghost.scatter_target

    if ghost.name == "blinky":
        return (px, py)

    if ghost.name == "pinky":
        tx = max(0, min(num_weeks - 1, px + 4 * pdx))
        ty = max(0, min(NUM_ROWS - 1, py + 4 * pdy))
        return (tx, ty)

    if ghost.name == "inky":
        ax = px + 2 * pdx
        ay = py + 2 * pdy
        tx = max(0, min(num_weeks - 1, 2 * ax - blinky.x))
        ty = max(0, min(NUM_ROWS - 1, 2 * ay - blinky.y))
        return (tx, ty)

    # Clyde (Shy): chases when > 8 tiles away, retreats to bottom-left corner when close
    dist = abs(ghost.x - px) + abs(ghost.y - py)
    if dist > 8:
        return (px, py)
    return ghost.scatter_target


def _step_ghost(
    ghost: GhostState,
    target: tuple[int, int],
    px: int,
    py: int,
    num_weeks: int,
) -> None:
    """Move a ghost 1 orthogonal step using classic arcade no-U-turn targeting."""
    reverse_dir = (-ghost.dx, -ghost.dy)
    candidates: list[tuple[int, int]] = []
    for dx, dy in DIRS:
        nx, ny = ghost.x + dx, ghost.y + dy
        if not _in_bounds(nx, ny, num_weeks):
            continue
        if (dx, dy) == reverse_dir:
            continue
        candidates.append((dx, dy))

    if not candidates:
        for dx, dy in DIRS:
            if _in_bounds(ghost.x + dx, ghost.y + dy, num_weeks):
                candidates.append((dx, dy))

    if not candidates:
        return

    if ghost.mode == "frightened":
        # Frightened ghosts flee away from Pac-Man
        best_dx, best_dy = max(
            candidates,
            key=lambda d: (ghost.x + d[0] - px) ** 2 + (ghost.y + d[1] - py) ** 2,
        )
    else:
        best_dx, best_dy = min(
            candidates,
            key=lambda d: (ghost.x + d[0] - target[0]) ** 2
            + (ghost.y + d[1] - target[1]) ** 2,
        )

    ghost.x += best_dx
    ghost.y += best_dy
    ghost.dx = best_dx
    ghost.dy = best_dy


def simulate_pacman_game(calendar: ContributionCalendar) -> SimulationResult:
    """Run a deterministic step-by-step Pac-Man game on the contribution grid."""
    num_weeks = calendar.num_weeks
    pellets: dict[tuple[int, int], int] = {
        (d.week_index, d.weekday): d.level
        for d in calendar.days
        if d.level > 0
    }

    # Start Pac-Man near the leftmost active region (or (0, 3))
    if pellets:
        first_x = min(x for x, _ in pellets)
        start_x = max(0, first_x - 2)
        start_y = 3
    else:
        start_x, start_y = 0, 3

    px, py = start_x, start_y
    pdx, pdy = 1, 0

    ghost_home = (num_weeks // 2, 3)
    ghosts = [
        GhostState("blinky", max(0, num_weeks - 1), 0, -1, 0, "normal", 0, (num_weeks - 1, 0)),
        GhostState("pinky", ghost_home[0] - 1, 3, -1, 0, "normal", 4, (0, 0)),
        GhostState("inky", ghost_home[0], 3, 1, 0, "normal", 9, (num_weeks - 1, NUM_ROWS - 1)),
        GhostState("clyde", ghost_home[0] + 1, 3, -1, 0, "normal", 14, (0, NUM_ROWS - 1)),
    ]
    blinky = ghosts[0]

    pac_positions: list[tuple[int, int]] = [(px, py)]
    pac_angles: list[int] = [_direction_angle(pdx, pdy)]
    eaten_pellets: dict[tuple[int, int], int] = {}
    ghost_positions: dict[str, list[tuple[int, int]]] = {
        g.name: [(g.x, g.y)] for g in ghosts
    }
    ghost_modes: dict[str, list[str]] = {g.name: [g.mode] for g in ghosts}

    fright_timer = 0
    ghosts_eaten_count = 0
    max_ticks = 175

    if (px, py) in pellets:
        lvl = pellets.pop((px, py))
        eaten_pellets[(px, py)] = 0
        if lvl == 4:
            fright_timer = 14

    for tick in range(1, max_ticks + 1):
        # Stop cleanly once all pellets are cleared (plus a brief victory beat)
        if not pellets and fright_timer == 0:
            break

        # Periodic arcade scatter wave (classic Pac-Man rhythm: 7s chase, 3s scatter)
        scatter_active = (tick % 36) >= 28

        # Pac-Man moves 1 orthogonal tile
        ndx, ndy = _choose_pacman_move(
            px, py, pdx, pdy, pellets, ghosts, fright_timer, num_weeks
        )
        px += ndx
        py += ndy
        pdx, pdy = ndx, ndy

        # Check pellet consumption
        if (px, py) in pellets:
            lvl = pellets.pop((px, py))
            eaten_pellets[(px, py)] = tick
            if lvl == 4:
                fright_timer = 14
                for g in ghosts:
                    if g.mode != "eyes":
                        g.mode = "frightened"
                        # Authentic arcade direction reversal on energizer pickup
                        g.dx, g.dy = -g.dx, -g.dy

        # Check if Pac-Man eats any frightened ghost on arrival
        for g in ghosts:
            if g.mode == "frightened" and (g.x, g.y) == (px, py):
                g.mode = "eyes"
                ghosts_eaten_count += 1

        # Move ghosts according to their state & authentic arcade role
        for g in ghosts:
            if tick < g.release_tick:
                continue
            if g.mode == "eyes":
                # Eyes race back to Ghost House (2 steps per tick)
                for _ in range(2):
                    if (g.x, g.y) == ghost_home:
                        g.mode = "normal"
                        break
                    _step_ghost(g, ghost_home, px, py, num_weeks)
                    if (g.x, g.y) == ghost_home:
                        g.mode = "normal"
                        break
            elif g.mode == "frightened":
                # Frightened ghosts move at half speed (every odd tick)
                if tick % 2 == 1:
                    _step_ghost(g, (px, py), px, py, num_weeks)
                    if (g.x, g.y) == (px, py):
                        g.mode = "eyes"
                        ghosts_eaten_count += 1
            else:
                target = _ghost_target_tile(
                    g, px, py, pdx, pdy, blinky, scatter_active, ghost_home, num_weeks
                )
                _step_ghost(g, target, px, py, num_weeks)

        # Update frightened timer and flash state
        if fright_timer > 0:
            fright_timer -= 1
            if fright_timer == 0:
                for g in ghosts:
                    if g.mode == "frightened":
                        g.mode = "normal"

        pac_positions.append((px, py))
        pac_angles.append(_direction_angle(pdx, pdy))
        for g in ghosts:
            ghost_positions[g.name].append((g.x, g.y))
            if g.mode == "frightened" and fright_timer <= 4:
                ghost_modes[g.name].append("flash")
            else:
                ghost_modes[g.name].append(g.mode)

    num_ticks = len(pac_positions)
    # ~5.5 tiles/sec gives crisp classic Pac-Man pacing
    duration_sec = max(16.0, min(32.0, num_ticks / 5.5))

    return SimulationResult(
        num_ticks=num_ticks,
        duration_sec=duration_sec,
        pac_positions=pac_positions,
        pac_angles=pac_angles,
        eaten_pellets=eaten_pellets,
        ghost_positions=ghost_positions,
        ghost_modes=ghost_modes,
        ghosts_eaten_count=ghosts_eaten_count,
    )


def _build_sprite_defs() -> str:
    """Build reusable arcade sprites: maze dots, cherry, power pellet, Pac-Man, ghosts."""
    dot_0 = """
    <g id="dot-0">
      <rect x="5" y="5" width="2" height="2" fill="#1b222c"/>
    </g>"""

    dot_1 = """
    <g id="dot-1">
      <rect x="4" y="4" width="4" height="4" fill="#ffb8ae"/>
    </g>"""

    dot_2 = """
    <g id="dot-2">
      <rect x="3" y="4" width="6" height="4" fill="#ffd84d"/>
      <rect x="4" y="3" width="4" height="6" fill="#ffd84d"/>
      <rect x="4" y="4" width="2" height="2" fill="#fff3b0"/>
    </g>"""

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

    dot_4 = """
    <g id="dot-4">
      <g>
        <animate attributeName="opacity" values="1;0.35;1" dur="0.45s" repeatCount="indefinite"/>
        <rect x="3" y="2" width="6" height="8" fill="#ffb8ae"/>
        <rect x="2" y="3" width="8" height="6" fill="#ffb8ae"/>
        <rect x="4" y="4" width="4" height="4" fill="#ffffff"/>
      </g>
    </g>"""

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

    ghost_defs: list[str] = []
    for name, color in (
        ("blinky", "#ff0000"),
        ("pinky", "#ffb8ff"),
        ("inky", "#00ffff"),
        ("clyde", "#ffb852"),
    ):
        ghost_defs.append(
            f"""
    <g id="ghost-{name}">
      <rect x="5" y="0" width="4" height="1" fill="{color}"/>
      <rect x="3" y="1" width="8" height="1" fill="{color}"/>
      <rect x="2" y="2" width="10" height="1" fill="{color}"/>
      <rect x="1" y="3" width="12" height="3" fill="{color}"/>
      <rect x="0" y="6" width="14" height="6" fill="{color}"/>
      <g>
        <animate attributeName="opacity" values="1;0;1" calcMode="discrete" dur="0.3s" repeatCount="indefinite"/>
        <rect x="0" y="12" width="2" height="2" fill="{color}"/>
        <rect x="3" y="12" width="3" height="2" fill="{color}"/>
        <rect x="8" y="12" width="3" height="2" fill="{color}"/>
        <rect x="12" y="12" width="2" height="2" fill="{color}"/>
      </g>
      <g>
        <animate attributeName="opacity" values="0;1;0" calcMode="discrete" dur="0.3s" repeatCount="indefinite"/>
        <rect x="0" y="12" width="3" height="2" fill="{color}"/>
        <rect x="5" y="12" width="4" height="2" fill="{color}"/>
        <rect x="11" y="12" width="3" height="2" fill="{color}"/>
      </g>
      <rect x="2" y="4" width="4" height="5" fill="#ffffff"/>
      <rect x="8" y="4" width="4" height="5" fill="#ffffff"/>
      <rect x="4" y="6" width="2" height="2" fill="#2121de"/>
      <rect x="10" y="6" width="2" height="2" fill="#2121de"/>
    </g>"""
        )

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
      <rect x="3" y="5" width="2" height="2" fill="#ffb8ae"/>
      <rect x="9" y="5" width="2" height="2" fill="#ffb8ae"/>
      <rect x="2" y="9" width="2" height="1" fill="#ffb8ae"/>
      <rect x="4" y="8" width="2" height="1" fill="#ffb8ae"/>
      <rect x="6" y="9" width="2" height="1" fill="#ffb8ae"/>
      <rect x="8" y="8" width="2" height="1" fill="#ffb8ae"/>
      <rect x="10" y="9" width="2" height="1" fill="#ffb8ae"/>
    </g>"""

    flash_def = """
    <g id="ghost-flash">
      <rect x="5" y="0" width="4" height="1" fill="#e6edf3"/>
      <rect x="3" y="1" width="8" height="1" fill="#e6edf3"/>
      <rect x="2" y="2" width="10" height="1" fill="#e6edf3"/>
      <rect x="1" y="3" width="12" height="3" fill="#e6edf3"/>
      <rect x="0" y="6" width="14" height="6" fill="#e6edf3"/>
      <rect x="0" y="12" width="2" height="2" fill="#e6edf3"/>
      <rect x="3" y="12" width="3" height="2" fill="#e6edf3"/>
      <rect x="8" y="12" width="3" height="2" fill="#e6edf3"/>
      <rect x="12" y="12" width="2" height="2" fill="#e6edf3"/>
      <rect x="3" y="5" width="2" height="2" fill="#ef4444"/>
      <rect x="9" y="5" width="2" height="2" fill="#ef4444"/>
      <rect x="2" y="9" width="2" height="1" fill="#ef4444"/>
      <rect x="4" y="8" width="2" height="1" fill="#ef4444"/>
      <rect x="6" y="9" width="2" height="1" fill="#ef4444"/>
      <rect x="8" y="8" width="2" height="1" fill="#ef4444"/>
      <rect x="10" y="9" width="2" height="1" fill="#ef4444"/>
    </g>"""

    eyes_def = """
    <g id="ghost-eyes">
      <rect x="2" y="4" width="4" height="5" fill="#ffffff"/>
      <rect x="8" y="4" width="4" height="5" fill="#ffffff"/>
      <rect x="4" y="6" width="2" height="2" fill="#2121de"/>
      <rect x="10" y="6" width="2" height="2" fill="#2121de"/>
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
            flash_def,
            eyes_def,
        ]
    )


def _build_actors_svg(sim: SimulationResult) -> str:
    """Serialize simulated Pac-Man and ghost trajectories into SMIL SVG animations."""
    n = sim.num_ticks
    dur_str = f"{sim.duration_sec:.2f}s"
    t_vals = [f"{i / max(1, n - 1):.4f}" for i in range(n)]
    t_str = "; ".join(t_vals)

    pac_xy = "; ".join(
        f"{_cell_xy(x, y)[0] - 1} {_cell_xy(x, y)[1] - 1}"
        for x, y in sim.pac_positions
    )
    pac_ang = "; ".join(f"{ang} 7 7" for ang in sim.pac_angles)

    pacman_svg = f"""
    <g id="pacman-actor">
      <animateTransform
        attributeName="transform"
        type="translate"
        values="{pac_xy}"
        keyTimes="{t_str}"
        dur="{dur_str}"
        repeatCount="indefinite"
      />
      <g>
        <animateTransform
          attributeName="transform"
          type="rotate"
          values="{pac_ang}"
          keyTimes="{t_str}"
          calcMode="discrete"
          dur="{dur_str}"
          repeatCount="indefinite"
        />
        <use href="#pacman-closed">
          <animate attributeName="opacity" values="1;0;0;0;1" calcMode="discrete" dur="0.26s" repeatCount="indefinite"/>
        </use>
        <use href="#pacman-open">
          <animate attributeName="opacity" values="0;1;0;1;0" calcMode="discrete" dur="0.26s" repeatCount="indefinite"/>
        </use>
        <use href="#pacman-wide">
          <animate attributeName="opacity" values="0;0;1;0;0" calcMode="discrete" dur="0.26s" repeatCount="indefinite"/>
        </use>
      </g>
    </g>"""

    ghost_svgs: list[str] = []
    for name in ("blinky", "pinky", "inky", "clyde"):
        positions = sim.ghost_positions[name]
        modes = sim.ghost_modes[name]

        g_xy = "; ".join(
            f"{_cell_xy(x, y)[0] - 1} {_cell_xy(x, y)[1] - 1}"
            for x, y in positions
        )
        norm_op = "; ".join("1" if m == "normal" else "0" for m in modes)
        fright_op = "; ".join("1" if m == "frightened" else "0" for m in modes)
        flash_op = "; ".join("1" if m == "flash" else "0" for m in modes)
        eyes_op = "; ".join("1" if m == "eyes" else "0" for m in modes)

        ghost_svgs.append(
            f"""
    <g id="ghost-{name}-actor">
      <animateTransform
        attributeName="transform"
        type="translate"
        values="{g_xy}"
        keyTimes="{t_str}"
        dur="{dur_str}"
        repeatCount="indefinite"
      />
      <use href="#ghost-{name}">
        <animate attributeName="opacity" values="{norm_op}" keyTimes="{t_str}" calcMode="discrete" dur="{dur_str}" repeatCount="indefinite"/>
      </use>
      <use href="#ghost-frightened">
        <animate attributeName="opacity" values="{fright_op}" keyTimes="{t_str}" calcMode="discrete" dur="{dur_str}" repeatCount="indefinite"/>
      </use>
      <use href="#ghost-flash">
        <animate attributeName="opacity" values="{flash_op}" keyTimes="{t_str}" calcMode="discrete" dur="{dur_str}" repeatCount="indefinite"/>
      </use>
      <use href="#ghost-eyes">
        <animate attributeName="opacity" values="{eyes_op}" keyTimes="{t_str}" calcMode="discrete" dur="{dur_str}" repeatCount="indefinite"/>
      </use>
    </g>"""
        )

    return pacman_svg + "\n" + "\n".join(ghost_svgs)


def render_svg(calendar: ContributionCalendar) -> str:
    """Render the complete animated Pac-Man contribution graph SVG."""
    grid_pixel_w = calendar.num_weeks * CELL_STEP - CELL_GAP
    grid_pixel_h = NUM_ROWS * CELL_STEP - CELL_GAP

    sim = simulate_pacman_game(calendar)
    dur_str = f"{sim.duration_sec:.2f}s"
    denom = max(1, sim.num_ticks - 1)

    month_texts: list[str] = []
    for m in calendar.months:
        if m.total_weeks < 2 and m.week_index == 0:
            continue
        mx = GRID_X + m.week_index * CELL_STEP
        month_texts.append(
            f'<text x="{mx}" y="{GRID_Y - 14}" class="arcade-label">{escape(m.name)}</text>'
        )

    weekday_texts = [
        f'<text x="{GRID_X - 8}" y="{GRID_Y + row * CELL_STEP + 9}" '
        f'text-anchor="end" class="arcade-label">{label}</text>'
        for row, label in ((1, "Mon"), (3, "Wed"), (5, "Fri"))
    ]

    dot_uses: list[str] = []
    for day in calendar.days:
        bx, by = _cell_xy(day.week_index, day.weekday)
        tooltip = escape(
            f"{day.count} contribution{'s' if day.count != 1 else ''} on {day.date}"
        )
        eat_tick = sim.eaten_pellets.get((day.week_index, day.weekday))
        if eat_tick is not None and day.level > 0:
            t_eat = max(0.0010, min(0.9700, eat_tick / denom))
            anim = (
                f'<animate attributeName="opacity" values="1;0;1" '
                f'keyTimes="0.0000;{t_eat:.4f};0.9850" calcMode="discrete" '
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
  {_build_actors_svg(sim)}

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
