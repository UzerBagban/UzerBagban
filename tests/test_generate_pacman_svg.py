"""Deterministic unit tests for scripts/generate_pacman_svg.py."""

from __future__ import annotations

import re
import sys
from pathlib import Path
import unittest
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import generate_pacman_svg as pac  # noqa: E402


def _make_sample_calendar(
    active_coords: list[tuple[int, int, int, int]] | None = None,
    num_weeks: int = 53,
) -> pac.ContributionCalendar:
    """Build a synthetic contribution calendar without network calls."""
    active_map: dict[tuple[int, int], tuple[int, int]] = {}
    if active_coords is None:
        active_coords = [
            (4, 2, 3, 2),
            (5, 3, 8, 4),
            (36, 1, 2, 1),
            (40, 4, 5, 3),
            (45, 2, 10, 4),
            (49, 5, 6, 3),
            (51, 1, 9, 4),
            (52, 0, 4, 2),
        ]
    for w, r, cnt, lvl in active_coords:
        active_map[(w, r)] = (cnt, lvl)

    days: list[pac.ContributionDay] = []
    for w in range(num_weeks):
        for r in range(7):
            cnt, lvl = active_map.get((w, r), (0, 0))
            days.append(
                pac.ContributionDay(
                    date=f"2026-01-{(w % 28) + 1:02d}",
                    weekday=r,
                    count=cnt,
                    level=lvl,
                    week_index=w,
                )
            )

    months = [pac.MonthLabel("Jan", 0, 4), pac.MonthLabel("Dec", 48, 5)]
    total = sum(d.count for d in days)
    return pac.ContributionCalendar("testuser", total, num_weeks, days, months)


class TestPacmanSimulation(unittest.TestCase):
    """Verify deterministic maze, movement continuity, and ghost role rules."""

    def test_pacman_and_ghosts_move_continuously_without_walls(self) -> None:
        cal = _make_sample_calendar()
        sim = pac.simulate_pacman_game(cal)

        # Pac-Man steps 1 orthogonal tile per tick and never enters a wall
        for i in range(sim.num_ticks):
            self.assertNotIn(sim.pac_positions[i], sim.walls)
            if i > 0:
                dx = abs(sim.pac_positions[i][0] - sim.pac_positions[i - 1][0])
                dy = abs(sim.pac_positions[i][1] - sim.pac_positions[i - 1][1])
                self.assertEqual(dx + dy, 1)

        # Ghosts never enter walls and obey step-speed limits
        for name in ("blinky", "pinky", "inky", "clyde"):
            pos = sim.ghost_positions[name]
            modes = sim.ghost_modes[name]
            for i in range(sim.num_ticks):
                self.assertNotIn(pos[i], sim.walls)
                if i > 0:
                    dx = abs(pos[i][0] - pos[i - 1][0])
                    dy = abs(pos[i][1] - pos[i - 1][1])
                    limit = 2 if (modes[i] == "eyes" or modes[i - 1] == "eyes") else 1
                    self.assertLessEqual(dx + dy, limit)

        # All active pellets cleared
        active_count = sum(1 for d in cal.days if d.level > 0)
        self.assertEqual(len(sim.eaten_pellets), active_count)

    def test_zero_contribution_calendar_still_renders_cleanly(self) -> None:
        cal = _make_sample_calendar(active_coords=[])
        svg = pac.render_svg(cal)
        root = ET.fromstring(svg)
        self.assertEqual(root.attrib.get("shape-rendering"), "crispEdges")

    def test_svg_security_and_smil_validity(self) -> None:
        cal = _make_sample_calendar()
        svg = pac.render_svg(cal)
        self.assertNotIn("<script", svg.lower())
        self.assertNotIn("@import", svg)
        urls = [
            u
            for u in re.findall(r"https?://[^\s\"'<>)]+", svg)
            if u != "http://www.w3.org/2000/svg"
        ]
        self.assertEqual(urls, [])

        root = ET.fromstring(svg)
        for el in root.iter():
            if el.tag.endswith(("animate", "animateTransform")):
                vals = [v.strip() for v in el.attrib.get("values", "").split(";") if v.strip()]
                kt = [k.strip() for k in el.attrib.get("keyTimes", "").split(";") if k.strip()]
                if kt:
                    self.assertEqual(len(vals), len(kt))
                    nums = [float(x) for x in kt]
                    self.assertEqual(nums[0], 0.0)
                    self.assertTrue(all(nums[i] <= nums[i + 1] for i in range(len(nums) - 1)))

        ids = {el.attrib["id"] for el in root.iter() if "id" in el.attrib}
        for required in (
            "maze-wall",
            "pacman-actor",
            "ghost-blinky-actor",
            "ghost-pinky-actor",
            "ghost-inky-actor",
            "ghost-clyde-actor",
            "ghost-frightened",
            "ghost-eyes",
        ):
            self.assertIn(required, ids)


if __name__ == "__main__":
    unittest.main()
