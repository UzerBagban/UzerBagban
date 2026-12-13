#!/usr/bin/env python3
"""Generate an authentic animated Pac-Man GitHub contribution graph SVG.

Uses Python 3 standard library only. Fetches contribution calendar data from
GitHub's GraphQL API, builds a connected Pac-Man maze on empty cells, and runs
a deterministic grid-based Pac-Man simulation where Pac-Man clears all active
contribution pellets while Blinky (Chase), Pinky (Ambush), Inky (Flank), and
Clyde (Shy) execute smooth, corridor-following arcade AI without teleporting
or erratic oscillation.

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
    retreating: bool = False


@dataclass(frozen=True)
class SimulationResult:
    """Recorded frame-by-frame Pac-Man simulation timeline."""

    num_ticks: int
    duration_sec: float
    walls: frozenset[tuple[int, int]]
    pac_positions: list[tuple[int, int]]
    pac_angles: list[int]
    eaten_pellets: dict[tuple[int, int], int]  # (x, y) -> tick eaten
    ghost_positions: dict[str, list[tuple[int, int]]]
    ghost_modes: dict[str, list[str]]  # "normal" | "frightened" | "flash" | "eyes"
    ghosts_eaten_count: int
    won: bool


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


def _is_connected_without(
    candidate: tuple[int, int],
    walls: set[tuple[int, int]],
    num_weeks: int,
    anchor: tuple[int, int],
) -> bool:
    """Return True if all non-wall cells remain 1 connected component with candidate added."""
    test_walls = walls | {candidate}
    if anchor in test_walls:
        return False

    total_open = num_weeks * NUM_ROWS - len(test_walls)
    queue: deque[tuple[int, int]] = deque([anchor])
    visited: set[tuple[int, int]] = {anchor}
    while queue:
        cx, cy = queue.popleft()
        for dx, dy in DIRS:
            nx, ny = cx + dx, cy + dy
            nxt = (nx, ny)
            if _in_bounds(nx, ny, num_weeks) and nxt not in test_walls and nxt not in visited:
                visited.add(nxt)
                queue.append(nxt)
    return len(visited) == total_open


def _build_maze_walls(
    num_weeks: int,
    active_cells: set[tuple[int, int]],
    protected: set[tuple[int, int]],
) -> frozenset[tuple[int, int]]:
    """Build classic symmetric Pac-Man corridor walls on empty (level==0) cells.

    Guarantees all active contribution cells and spawns remain walkable and
    100% connected as a single maze.
    """
    walls: set[tuple[int, int]] = set()
    anchor = next(iter(protected)) if protected else (0, 0)

    # Classic horizontal arcade wall pillars on odd rows (1, 3, 5) with vertical
    # pass-through corridors every 5 columns.
    candidates: list[tuple[int, int]] = []
    for x in range(2, max(2, num_weeks - 2)):
        mod = x % 6
        if mod in (2, 3, 4):
            candidates.append((x, 1))
            candidates.append((x, 5))
        if mod in (1, 2):
            candidates.append((x, 3))

    for cell in candidates:
        if cell in active_cells or cell in protected:
            continue
        # Avoid creating dead-end 1-tile pockets by keeping every open neighbor degree >= 2
        if _is_connected_without(cell, walls, num_weeks, anchor):
            # Check no adjacent open cell becomes a dead-end
            test_walls = walls | {cell}
            creates_dead_end = False
            for dx, dy in DIRS:
                nx, ny = cell[0] + dx, cell[1] + dy
                if not _in_bounds(nx, ny, num_weeks) or (nx, ny) in test_walls:
                    continue
                deg = sum(
                    1
                    for ddx, ddy in DIRS
                    if _in_bounds(nx + ddx, ny + ddy, num_weeks)
                    and (nx + ddx, ny + ddy) not in test_walls
                )
                if deg < 2:
                    creates_dead_end = True
                    break
            if not creates_dead_end:
                walls.add(cell)

    return frozenset(walls)


def _bfs_next_step(
    start: tuple[int, int],
    goals: set[tuple[int, int]],
    blocked: set[tuple[int, int]],
    caution: set[tuple[int, int]],
    walls: frozenset[tuple[int, int]],
    num_weeks: int,
) -> tuple[int, int] | None:
    """Find first orthogonal step from start toward nearest goal avoiding walls/ghosts."""
    if not goals or start in goals:
        return None

    for avoid in (blocked | caution | walls, blocked | walls):
        queue: deque[tuple[tuple[int, int], tuple[int, int] | None]] = deque([(start, None)])
        visited: set[tuple[int, int]] = {start}
        while queue:
            pos, first_step = queue.popleft()
            for dx, dy in DIRS:
                nx, ny = pos[0] + dx, pos[1] + dy
                nxt = (nx, ny)
                if not _in_bounds(nx, ny, num_weeks) or nxt in visited:
                    continue
                if nxt in avoid:
                    continue
                step = nxt if first_step is None else first_step
                if nxt in goals:
                    return step
                visited.add(nxt)
                queue.append((nxt, step))
    return None


def _bfs_ghost_step(
    ghost: GhostState,
    target: tuple[int, int],
    walls: frozenset[tuple[int, int]],
    num_weeks: int,
    avoid_tile: tuple[int, int] | None = None,
) -> tuple[int, int]:
    """Choose the next 1-tile corridor move toward target via BFS without 180 U-turns."""
    start = (ghost.x, ghost.y)
    reverse_dir = (-ghost.dx, -ghost.dy)

    def _allowed_dirs(allow_reverse: bool, allow_avoid: bool) -> list[tuple[int, int]]:
        dirs: list[tuple[int, int]] = []
        for dx, dy in DIRS:
            nx, ny = ghost.x + dx, ghost.y + dy
            if not _in_bounds(nx, ny, num_weeks) or (nx, ny) in walls:
                continue
            if not allow_reverse and (dx, dy) == reverse_dir:
                continue
            if not allow_avoid and avoid_tile is not None and (nx, ny) == avoid_tile:
                continue
            dirs.append((dx, dy))
        return dirs

    valid_dirs = (
        _allowed_dirs(allow_reverse=False, allow_avoid=False)
        or _allowed_dirs(allow_reverse=True, allow_avoid=False)
        or _allowed_dirs(allow_reverse=False, allow_avoid=True)
        or _allowed_dirs(allow_reverse=True, allow_avoid=True)
    )

    if not valid_dirs:
        return (0, 0)

    if len(valid_dirs) == 1:
        return valid_dirs[0]

    # Run BFS from each allowed neighbor to find the shortest corridor path to target
    # (or nearest reachable tile if target itself is a wall).
    best_dir = valid_dirs[0]
    best_dist = 10**9
    for dx, dy in valid_dirs:
        first = (ghost.x + dx, ghost.y + dy)
        if first == target:
            return (dx, dy)
        queue: deque[tuple[int, int, int]] = deque([(first[0], first[1], 1)])
        visited: set[tuple[int, int]] = {start, first}
        min_to_target = (first[0] - target[0]) ** 2 + (first[1] - target[1]) ** 2 + 1000
        reached_dist: int | None = None
        while queue:
            cx, cy, dist = queue.popleft()
            if (cx, cy) == target:
                reached_dist = dist
                break
            heu = (cx - target[0]) ** 2 + (cy - target[1]) ** 2
            if heu + dist < min_to_target:
                min_to_target = heu + dist
            for ddx, ddy in DIRS:
                nx, ny = cx + ddx, cy + ddy
                if _in_bounds(nx, ny, num_weeks) and (nx, ny) not in walls and (nx, ny) not in visited:
                    visited.add((nx, ny))
                    queue.append((nx, ny, dist + 1))
        score = reached_dist if reached_dist is not None else min_to_target
        if score < best_dist:
            best_dist = score
            best_dir = (dx, dy)

    return best_dir


def _choose_pacman_move(
    px: int,
    py: int,
    pdx: int,
    pdy: int,
    pellets: dict[tuple[int, int], int],
    ghosts: list[GhostState],
    fright_timer: int,
    walls: frozenset[tuple[int, int]],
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

    # 1. If a dangerous ghost is close and a Power Pellet is nearby, grab it
    energizers = {pos for pos, lvl in pellets.items() if lvl == 4}
    nearest_danger = min(
        (abs(g.x - px) + abs(g.y - py) for g in dangerous),
        default=999,
    )
    if energizers and nearest_danger <= 5:
        step = _bfs_next_step((px, py), energizers, blocked, caution, walls, num_weeks)
        if step:
            return step[0] - px, step[1] - py

    # 2. If in Frightened Mode and a scared ghost is within 7 tiles, hunt it!
    if fright_timer > 2 and frightened:
        scared_goals = {(g.x, g.y) for g in frightened if abs(g.x - px) + abs(g.y - py) <= 7}
        if scared_goals:
            step = _bfs_next_step((px, py), scared_goals, blocked, caution, walls, num_weeks)
            if step:
                return step[0] - px, step[1] - py

    # 3. Otherwise head to the nearest uneaten contribution pellet safely
    if pellets:
        step = _bfs_next_step((px, py), set(pellets.keys()), blocked, caution, walls, num_weeks)
        if step:
            return step[0] - px, step[1] - py

    # 4. Safe fallback: move to walkable neighbor farthest from dangerous ghosts
    best_dir = (pdx, pdy)
    best_score = -10**9
    for dx, dy in DIRS:
        nx, ny = px + dx, py + dy
        if not _in_bounds(nx, ny, num_weeks) or (nx, ny) in walls:
            continue
        min_g = min((abs(g.x - nx) + abs(g.y - ny) for g in dangerous), default=20)
        forward_bonus = 1 if (dx, dy) == (pdx, pdy) else 0
        score = min_g * 10 + forward_bonus
        if score > best_score:
            best_score = score
            best_dir = (dx, dy)
    return best_dir


def _nearest_open(
    tx: int,
    ty: int,
    walls: frozenset[tuple[int, int]],
    num_weeks: int,
    exclude: set[tuple[int, int]] | None = None,
) -> tuple[int, int]:
    """Clamp (tx, ty) inside bounds and snap to nearest non-wall cell not in exclude."""
    blocked = walls | (exclude or set())
    cx = max(0, min(num_weeks - 1, tx))
    cy = max(0, min(NUM_ROWS - 1, ty))
    if (cx, cy) not in blocked:
        return (cx, cy)
    queue: deque[tuple[int, int]] = deque([(cx, cy)])
    visited: set[tuple[int, int]] = {(cx, cy)}
    while queue:
        x, y = queue.popleft()
        for dx, dy in DIRS:
            nx, ny = x + dx, y + dy
            if _in_bounds(nx, ny, num_weeks) and (nx, ny) not in visited:
                if (nx, ny) not in blocked:
                    return (nx, ny)
                visited.add((nx, ny))
                queue.append((nx, ny))
    if exclude:
        return _nearest_open(tx, ty, walls, num_weeks, exclude=None)
    return (0, 0)


def _ghost_target_tile(
    ghost: GhostState,
    px: int,
    py: int,
    pdx: int,
    pdy: int,
    ghost_home: tuple[int, int],
    walls: frozenset[tuple[int, int]],
    num_weeks: int,
) -> tuple[int, int]:
    """Compute purposeful arcade target tile for each ghost's role."""
    if ghost.mode == "eyes":
        return ghost_home

    if ghost.name == "blinky":
        # Chaser: directly pursues Pac-Man
        return (px, py)

    if ghost.name == "pinky":
        # Ambusher: cuts off 4 tiles ahead of Pac-Man's heading
        return _nearest_open(px + 4 * pdx, py + 4 * pdy, walls, num_weeks)

    if ghost.name == "inky":
        # Flanker: approaches on the parallel lane ahead of Pac-Man
        flank_y = 0 if py >= 3 else 6
        return _nearest_open(px + 2 * pdx, flank_y, walls, num_weeks)

    # Clyde (Shy): pursues until within 5 tiles, then retreats cleanly to corner
    dist = abs(ghost.x - px) + abs(ghost.y - py)
    if ghost.retreating:
        if (ghost.x, ghost.y) == ghost.scatter_target or dist >= 14:
            ghost.retreating = False
        else:
            return ghost.scatter_target
    elif dist <= 5:
        ghost.retreating = True
        return ghost.scatter_target
    return (px, py)


def _step_ghost(
    ghost: GhostState,
    target: tuple[int, int],
    px: int,
    py: int,
    walls: frozenset[tuple[int, int]],
    num_weeks: int,
) -> None:
    """Move a ghost 1 orthogonal step along maze corridors."""
    if ghost.mode == "frightened":
        reverse_dir = (-ghost.dx, -ghost.dy)
        candidates = [
            (dx, dy)
            for dx, dy in DIRS
            if _in_bounds(ghost.x + dx, ghost.y + dy, num_weeks)
            and (ghost.x + dx, ghost.y + dy) not in walls
            and (dx, dy) != reverse_dir
        ]
        if not candidates:
            candidates = [
                (dx, dy)
                for dx, dy in DIRS
                if _in_bounds(ghost.x + dx, ghost.y + dy, num_weeks)
                and (ghost.x + dx, ghost.y + dy) not in walls
            ]
        if not candidates:
            return
        dx, dy = max(
            candidates,
            key=lambda d: (ghost.x + d[0] - px) ** 2 + (ghost.y + d[1] - py) ** 2,
        )
    else:
        avoid = (px, py) if ghost.mode == "normal" else None
        dx, dy = _bfs_ghost_step(ghost, target, walls, num_weeks, avoid_tile=avoid)

    if (dx, dy) != (0, 0):
        ghost.x += dx
        ghost.y += dy
        ghost.dx = dx
        ghost.dy = dy


def _activate_frightened_mode(ghosts: list[GhostState], was_frightened: bool) -> None:
    """Switch active non-eaten ghosts to frightened mode on Power Pellet pickup."""
    for g in ghosts:
        if g.mode != "eyes":
            if not was_frightened:
                g.dx, g.dy = -g.dx, -g.dy
            g.mode = "frightened"


def simulate_pacman_game(calendar: ContributionCalendar) -> SimulationResult:
    """Run a deterministic step-by-step Pac-Man game on the contribution maze."""
    num_weeks = calendar.num_weeks
    active_cells = {
        (d.week_index, d.weekday) for d in calendar.days if d.level > 0
    }
    pellets: dict[tuple[int, int], int] = {
        (d.week_index, d.weekday): d.level
        for d in calendar.days
        if d.level > 0
    }

    if pellets:
        first_x = min(x for x, _ in pellets)
        last_x = max(x for x, _ in pellets)
        start_x = max(0, first_x - 2)
        start_y = 3
        mid_x = max(0, min(num_weeks - 1, (first_x + last_x) // 2))
    else:
        start_x, start_y = 0, 3
        mid_x = max(0, min(num_weeks - 1, num_weeks // 2))

    ghost_home = (mid_x, 3)
    protected = {
        (max(0, min(num_weeks - 1, x)), max(0, min(NUM_ROWS - 1, y)))
        for x, y in (
            (start_x, start_y),
            (num_weeks - 2, 0),
            (1, NUM_ROWS - 1),
            (mid_x - 1, 3),
            (mid_x, 3),
            (mid_x + 1, 3),
            (mid_x, 2),
            (mid_x, 4),
        )
    }
    walls = _build_maze_walls(num_weeks, active_cells, protected)

    px, py = _nearest_open(start_x, start_y, walls, num_weeks)
    pdx, pdy = 1, 0

    pac_excl = {(px, py)}
    home_seed_x = ghost_home[0] if (ghost_home[0], 3) != (px, py) else min(num_weeks - 1, px + max(1, num_weeks // 2))
    ghost_home = _nearest_open(home_seed_x, 3, walls, num_weeks, exclude=pac_excl)
    b_spawn = _nearest_open(min(num_weeks - 1, start_x + 14), 0, walls, num_weeks, exclude=pac_excl)
    p_spawn = _nearest_open(ghost_home[0] - 1, 3, walls, num_weeks, exclude=pac_excl)
    i_spawn = _nearest_open(ghost_home[0], 3, walls, num_weeks, exclude=pac_excl)
    c_spawn = _nearest_open(ghost_home[0] + 1, 3, walls, num_weeks, exclude=pac_excl)
    clyde_corner = _nearest_open(1, NUM_ROWS - 1, walls, num_weeks)

    ghosts = [
        GhostState("blinky", b_spawn[0], b_spawn[1], -1, 0, "normal", 0, (num_weeks - 1, 0)),
        GhostState("pinky", p_spawn[0], p_spawn[1], -1, 0, "normal", 2, (0, 0)),
        GhostState("inky", i_spawn[0], i_spawn[1], 1, 0, "normal", 5, (num_weeks - 1, NUM_ROWS - 1)),
        GhostState("clyde", c_spawn[0], c_spawn[1], -1, 0, "normal", 8, clyde_corner),
    ]

    fright_timer = 0
    ghosts_eaten_count = 0
    max_ticks = 180
    eaten_pellets: dict[tuple[int, int], int] = {}

    if (px, py) in pellets:
        lvl = pellets.pop((px, py))
        eaten_pellets[(px, py)] = 0
        if lvl == 4:
            fright_timer = 10
            _activate_frightened_mode(ghosts, was_frightened=False)

    pac_positions: list[tuple[int, int]] = [(px, py)]
    pac_angles: list[int] = [_direction_angle(pdx, pdy)]
    ghost_positions: dict[str, list[tuple[int, int]]] = {
        g.name: [(g.x, g.y)] for g in ghosts
    }
    ghost_modes: dict[str, list[str]] = {g.name: [g.mode] for g in ghosts}

    for tick in range(1, max_ticks + 1):
        if not pellets and fright_timer == 0:
            break

        ndx, ndy = _choose_pacman_move(
            px, py, pdx, pdy, pellets, ghosts, fright_timer, walls, num_weeks
        )
        px += ndx
        py += ndy
        pdx, pdy = ndx, ndy

        if (px, py) in pellets:
            lvl = pellets.pop((px, py))
            eaten_pellets[(px, py)] = tick
            if lvl == 4:
                was_frightened = fright_timer > 0
                fright_timer = 10
                _activate_frightened_mode(ghosts, was_frightened=was_frightened)

        just_eaten: set[str] = set()
        for g in ghosts:
            if g.mode == "frightened" and (g.x, g.y) == (px, py):
                g.mode = "eyes"
                ghosts_eaten_count += 1
                just_eaten.add(g.name)

        for g in ghosts:
            if g.name in just_eaten:
                continue
            if tick < g.release_tick:
                if (g.x, g.y) != (px, py):
                    continue
                g.release_tick = tick
            if g.mode == "eyes":
                for _ in range(2):
                    if (g.x, g.y) == ghost_home:
                        if (px, py) != ghost_home:
                            g.mode = "normal"
                            g.retreating = False
                        break
                    _step_ghost(g, ghost_home, px, py, walls, num_weeks)
                    if (g.x, g.y) == ghost_home:
                        if (px, py) != ghost_home:
                            g.mode = "normal"
                            g.retreating = False
                        break
            elif g.mode == "frightened":
                if tick % 2 == 1:
                    _step_ghost(g, (px, py), px, py, walls, num_weeks)
                    if (g.x, g.y) == (px, py):
                        g.mode = "eyes"
                        ghosts_eaten_count += 1
            else:
                target = _ghost_target_tile(
                    g, px, py, pdx, pdy, ghost_home, walls, num_weeks
                )
                _step_ghost(g, target, px, py, walls, num_weeks)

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
            if g.mode == "frightened" and fright_timer <= 3:
                ghost_modes[g.name].append("flash")
            else:
                ghost_modes[g.name].append(g.mode)

    num_ticks = len(pac_positions)
    duration_sec = max(18.0, min(34.0, num_ticks / 5.5 + 2.5))

    return SimulationResult(
        num_ticks=num_ticks,
        duration_sec=duration_sec,
        walls=walls,
        pac_positions=pac_positions,
        pac_angles=pac_angles,
        eaten_pellets=eaten_pellets,
        ghost_positions=ghost_positions,
        ghost_modes=ghost_modes,
        ghosts_eaten_count=ghosts_eaten_count,
        won=(len(pellets) == 0),
    )


def _build_sprite_defs() -> str:
    """Build reusable arcade sprites: maze walls, dots, cherry, power pellet, Pac-Man, ghosts."""
    maze_wall = """
    <g id="maze-wall">
      <rect x="0" y="0" width="12" height="12" fill="#0d1b4c"/>
      <rect x="1" y="1" width="10" height="10" fill="#070d26" stroke="#2121ff" stroke-width="1"/>
    </g>"""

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
            maze_wall,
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


def _tick_to_keytime(tick: int, num_ticks: int) -> float:
    """Map simulation tick [0..num_ticks-1] into [0.0000, 0.9000], leaving [0.905..0.985] for end banner."""
    if num_ticks <= 1:
        return 0.0
    return (tick / (num_ticks - 1)) * 0.9000


def _build_actors_svg(sim: SimulationResult) -> str:
    """Serialize simulated Pac-Man and ghost trajectories into SMIL SVG animations."""
    n = sim.num_ticks
    dur_str = f"{sim.duration_sec:.2f}s"

    # Build timeline scaled into [0.0000 .. 0.9000] plus an explicit hold frame at 1.0000.
    # Guarantees >=2 valid keyTimes even when n == 1 and leaves time for YOU WIN / GAME OVER.
    base_times = [_tick_to_keytime(i, n) for i in range(n)]
    t_vals = [f"{t:.4f}" for t in base_times] + ["1.0000"]
    t_str = "; ".join(t_vals)

    pac_coords = [f"{_cell_xy(x, y)[0] - 1} {_cell_xy(x, y)[1] - 1}" for x, y in sim.pac_positions]
    pac_xy = "; ".join(pac_coords + [pac_coords[-1]])
    pac_angs = [f"{ang} 7 7" for ang in sim.pac_angles]
    pac_ang = "; ".join(pac_angs + [pac_angs[-1]])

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

        # Insert orthogonal corner mid-step when a 2-step eyes move turns 90 degrees
        g_times_list: list[str] = []
        g_pos_list: list[str] = []
        g_modes_list: list[str] = []
        for idx, ((gx, gy), gm) in enumerate(zip(positions, modes)):
            if idx > 0 and (gm == "eyes" or modes[idx - 1] == "eyes"):
                px_prev, py_prev = positions[idx - 1]
                if abs(gx - px_prev) == 1 and abs(gy - py_prev) == 1:
                    corner = (gx, py_prev) if (gx, py_prev) not in sim.walls else (px_prev, gy)
                    t_mid = (base_times[idx - 1] + base_times[idx]) / 2.0
                    g_times_list.append(f"{t_mid:.4f}")
                    cx, cy = _cell_xy(corner[0], corner[1])
                    g_pos_list.append(f"{cx - 1} {cy - 1}")
                    g_modes_list.append("eyes" if modes[idx - 1] == "eyes" else gm)
            g_times_list.append(f"{base_times[idx]:.4f}")
            cx, cy = _cell_xy(gx, gy)
            g_pos_list.append(f"{cx - 1} {cy - 1}")
            g_modes_list.append(gm)

        # Hold final state at t=1.0000
        g_times_list.append("1.0000")
        g_pos_list.append(g_pos_list[-1])
        g_modes_list.append(g_modes_list[-1])

        g_t = "; ".join(g_times_list)
        g_xy = "; ".join(g_pos_list)
        norm_op = "; ".join("1" if m == "normal" else "0" for m in g_modes_list)
        fright_op = "; ".join("1" if m == "frightened" else "0" for m in g_modes_list)
        flash_op = "; ".join("1" if m == "flash" else "0" for m in g_modes_list)
        eyes_op = "; ".join("1" if m == "eyes" else "0" for m in g_modes_list)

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
        <animate attributeName="opacity" values="{norm_op}" keyTimes="{g_t}" calcMode="discrete" dur="{dur_str}" repeatCount="indefinite"/>
      </use>
      <use href="#ghost-frightened">
        <animate attributeName="opacity" values="{fright_op}" keyTimes="{g_t}" calcMode="discrete" dur="{dur_str}" repeatCount="indefinite"/>
      </use>
      <use href="#ghost-flash">
        <animate attributeName="opacity" values="{flash_op}" keyTimes="{g_t}" calcMode="discrete" dur="{dur_str}" repeatCount="indefinite"/>
      </use>
      <use href="#ghost-eyes">
        <animate attributeName="opacity" values="{eyes_op}" keyTimes="{g_t}" calcMode="discrete" dur="{dur_str}" repeatCount="indefinite"/>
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
        cell = (day.week_index, day.weekday)
        bx, by = _cell_xy(day.week_index, day.weekday)
        tooltip = escape(
            f"{day.count} contribution{'s' if day.count != 1 else ''} on {day.date}"
        )
        if cell in sim.walls:
            dot_uses.append(
                f'<use href="#maze-wall" x="{bx}" y="{by}"><title>{tooltip}</title></use>'
            )
            continue

        eat_tick = sim.eaten_pellets.get(cell)
        if eat_tick is not None and day.level > 0:
            t_eat = max(0.0010, _tick_to_keytime(eat_tick, sim.num_ticks))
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

    banner_label = "YOU WIN!" if sim.won else "GAME OVER"
    banner_color = "#ffff00" if sim.won else "#ff2a2a"
    banner_border = "#ffd84d" if sim.won else "#ff2a2a"
    banner_w = 188
    banner_h = 34
    banner_x = maze_x + (maze_w - banner_w) // 2
    banner_y = maze_y + (maze_h - banner_h) // 2

    maze_flash_anim = (
        f'<animate attributeName="stroke" values="#2121ff;#ffffff;#2121ff;#ffffff;#2121ff;#2121ff" '
        f'keyTimes="0.0000;0.9050;0.9250;0.9450;0.9850;1.0000" calcMode="discrete" '
        f'dur="{dur_str}" repeatCount="indefinite"/>'
        if sim.won
        else ""
    )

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
    .arcade-banner-text {{
      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
      font-size: 18px;
      font-weight: 800;
      letter-spacing: 2px;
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
  <rect x="{maze_x}" y="{maze_y}" width="{maze_w}" height="{maze_h}" rx="4" ry="4" fill="#06090f" stroke="#2121ff" stroke-width="2">
    {maze_flash_anim}
  </rect>
  <rect x="{maze_x + 3}" y="{maze_y + 3}" width="{maze_w - 6}" height="{maze_h - 6}" rx="2" ry="2" fill="none" stroke="#1919a6" stroke-width="1"/>

  <!-- Contribution Pellets, Cherries, Power Pellets, and Maze Walls -->
  <g id="contribution-grid">
    {"".join(dot_uses)}
  </g>

  <!-- Pac-Man + All 4 Classic Ghosts -->
  {_build_actors_svg(sim)}

  <!-- End-of-Round Arcade Overlay (YOU WIN! / GAME OVER) before restart -->
  <g id="end-banner" opacity="0">
    <animate attributeName="opacity" values="0;1;0" keyTimes="0.0000;0.9050;0.9850" calcMode="discrete" dur="{dur_str}" repeatCount="indefinite"/>
    <rect x="{banner_x}" y="{banner_y}" width="{banner_w}" height="{banner_h}" rx="4" ry="4" fill="#06090f" stroke="{banner_border}" stroke-width="2"/>
    <text x="{banner_x + banner_w // 2}" y="{banner_y + 23}" text-anchor="middle" fill="{banner_color}" class="arcade-banner-text">{banner_label}</text>
  </g>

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
