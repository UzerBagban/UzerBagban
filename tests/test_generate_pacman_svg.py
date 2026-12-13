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

    months = [pac.MonthLabel("Jan", 0, min(4, num_weeks)), pac.MonthLabel("Dec", max(0, num_weeks - 5), min(5, num_weeks))]
    total = sum(d.count for d in days)
    return pac.ContributionCalendar("testuser", total, num_weeks, days, months)


def _assert_valid_svg(test: unittest.TestCase, svg: str) -> ET.Element:
    """Validate XML, security constraints, and strict SMIL keyTimes invariants."""
    test.assertNotIn("<script", svg.lower())
    test.assertNotIn("@import", svg)
    urls = [
        u
        for u in re.findall(r"https?://[^\s\"'<>)]+", svg)
        if u != "http://www.w3.org/2000/svg"
    ]
    test.assertEqual(urls, [])

    root = ET.fromstring(svg)
    test.assertEqual(root.attrib.get("shape-rendering"), "crispEdges")

    for el in root.iter():
        if el.tag.endswith(("animate", "animateTransform")):
            vals = [v.strip() for v in el.attrib.get("values", "").split(";") if v.strip()]
            kt = [k.strip() for k in el.attrib.get("keyTimes", "").split(";") if k.strip()]
            if kt:
                test.assertGreaterEqual(len(kt), 2, f"Single-value keyTimes in {el.attrib}")
                test.assertEqual(len(vals), len(kt))
                nums = [float(x) for x in kt]
                test.assertEqual(nums[0], 0.0)
                test.assertTrue(
                    nums[-1] == 1.0 or (len(nums) == 3 and nums[-1] == 0.985),
                    f"Unexpected keyTimes end {nums[-1]} in {el.attrib}",
                )
                test.assertTrue(all(nums[i] <= nums[i + 1] for i in range(len(nums) - 1)))
    return root


class TestPacmanSimulation(unittest.TestCase):
    """Verify deterministic maze, movement continuity, and ghost role rules."""

    def test_pacman_and_ghosts_move_continuously_without_overlap(self) -> None:
        cal = _make_sample_calendar()
        sim = pac.simulate_pacman_game(cal)

        # Pac-Man steps 1 orthogonal tile per tick and never enters a wall
        for i in range(sim.num_ticks):
            self.assertNotIn(sim.pac_positions[i], sim.walls)
            if i > 0:
                dx = abs(sim.pac_positions[i][0] - sim.pac_positions[i - 1][0])
                dy = abs(sim.pac_positions[i][1] - sim.pac_positions[i - 1][1])
                self.assertEqual(dx + dy, 1)

        # Ghosts never enter walls, obey step limits, and normal ghosts do not overlap Pac-Man
        for name in ("blinky", "pinky", "inky", "clyde"):
            pos = sim.ghost_positions[name]
            modes = sim.ghost_modes[name]
            for i in range(sim.num_ticks):
                self.assertNotIn(pos[i], sim.walls)
                if modes[i] == "normal":
                    self.assertNotEqual(
                        pos[i],
                        sim.pac_positions[i],
                        f"{name} overlapped Pac-Man in normal mode at tick {i}",
                    )
                if i > 0:
                    dx = abs(pos[i][0] - pos[i - 1][0])
                    dy = abs(pos[i][1] - pos[i - 1][1])
                    limit = 2 if (modes[i] == "eyes" or modes[i - 1] == "eyes") else 1
                    self.assertLessEqual(dx + dy, limit)

        active_count = sum(1 for d in cal.days if d.level > 0)
        self.assertEqual(len(sim.eaten_pellets), active_count)

    def test_spawn_power_pellet_frightens_all_ghosts_at_tick_zero(self) -> None:
        cal = _make_sample_calendar(active_coords=[(0, 3, 10, 4), (5, 3, 2, 1)])
        sim = pac.simulate_pacman_game(cal)
        for name in ("blinky", "pinky", "inky", "clyde"):
            self.assertEqual(sim.ghost_modes[name][0], "frightened")

    def test_zero_contribution_calendar_has_valid_smil_keyframes(self) -> None:
        cal = _make_sample_calendar(active_coords=[])
        svg = pac.render_svg(cal)
        _assert_valid_svg(self, svg)

    def test_52_weeks_dense_and_tiny_calendars(self) -> None:
        # 52-week 100%-dense calendar: no walls should be placed; too many pellets for max_ticks -> GAME OVER
        dense_coords = [(w, r, 1, (w + r) % 4 + 1) for w in range(52) for r in range(7)]
        dense_cal = _make_sample_calendar(active_coords=dense_coords, num_weeks=52)
        dense_sim = pac.simulate_pacman_game(dense_cal)
        self.assertEqual(len(dense_sim.walls), 0)
        self.assertFalse(dense_sim.won)
        dense_svg = pac.render_svg(dense_cal)
        _assert_valid_svg(self, dense_svg)
        self.assertIn("GAME OVER", dense_svg)

        # Tiny 1-week, 3-week, and early-active 53-week calendars must not spawn/overlap Pac-Man
        early_cal = _make_sample_calendar(active_coords=[(0, 3, 3, 2)], num_weeks=53)
        early_sim = pac.simulate_pacman_game(early_cal)
        for name in ("blinky", "pinky", "inky", "clyde"):
            self.assertNotEqual(early_sim.ghost_positions[name][0], early_sim.pac_positions[0])

        for nw, coords in ((1, [(0, 2, 3, 2)]), (1, [(0, 4, 5, 2)]), (3, [(0, 2, 3, 2)])):
            tiny_cal = _make_sample_calendar(active_coords=coords, num_weeks=nw)
            tiny_sim = pac.simulate_pacman_game(tiny_cal)
            for name in ("blinky", "pinky", "inky", "clyde"):
                self.assertNotEqual(tiny_sim.ghost_positions[name][0], tiny_sim.pac_positions[0])
                for i, (gx, gy) in enumerate(tiny_sim.ghost_positions[name]):
                    self.assertGreaterEqual(gx, 0)
                    self.assertLess(gx, nw)
                    self.assertGreaterEqual(gy, 0)
                    self.assertLess(gy, 7)
                    if tiny_sim.ghost_modes[name][i] == "normal":
                        self.assertNotEqual((gx, gy), tiny_sim.pac_positions[i])

    def test_late_pellets_vanish_before_respawn_and_eyes_avoid_diagonal_svg(self) -> None:
        cal = _make_sample_calendar()
        svg = pac.render_svg(cal)
        root = _assert_valid_svg(self, svg)

        # Every eaten pellet keyTime must be <= 0.9000 (before end banner & 0.9850 respawn)
        grid = root.find(".//*[@id='contribution-grid']")
        assert grid is not None
        for anim in grid.iter():
            if anim.tag.endswith("animate") and anim.attrib.get("values") == "1;0;1":
                kt = [float(x) for x in anim.attrib["keyTimes"].split(";")]
                self.assertLessEqual(kt[1], 0.9000)
                self.assertEqual(kt[2], 0.9850)

        banner = root.find(".//*[@id='end-banner']")
        self.assertIsNotNone(banner)
        self.assertIn("YOU WIN!", svg)

        # Verify no ghost keyframe step jumps diagonally across two axes in SVG output
        for name in ("blinky", "pinky", "inky", "clyde"):
            actor = root.find(f".//*[@id='ghost-{name}-actor']")
            assert actor is not None
            trans = next(el for el in actor if el.tag.endswith("animateTransform"))
            pts = [tuple(int(n) for n in p.split()) for p in trans.attrib["values"].split(";")]
            for i in range(1, len(pts)):
                dx = abs(pts[i][0] - pts[i - 1][0])
                dy = abs(pts[i][1] - pts[i - 1][1])
                self.assertTrue(dx == 0 or dy == 0, f"{name} moved diagonally at SVG frame {i}: {pts[i-1]} -> {pts[i]}")

    def test_eyes_respawn_does_not_overlap_or_skip_eyes_state(self) -> None:
        # Explicit reproduction of ghost eaten within 2 steps of ghost_home + 50 fuzz seeds
        import random

        cases: list[pac.ContributionCalendar] = [
            _make_sample_calendar(active_coords=[(0, 3, 5, 4), (3, 1, 5, 4), (6, 3, 5, 2)], num_weeks=53)
        ]
        rng = random.Random(123)
        for _ in range(50):
            coords = [
                (rng.randrange(53), rng.randrange(7), 5, 4 if rng.random() < 0.35 else 2)
                for _ in range(25)
            ]
            dedup = {(w, r): (w, r, c, l) for w, r, c, l in coords}
            cases.append(_make_sample_calendar(active_coords=list(dedup.values()), num_weeks=53))

        for cal in cases:
            sim = pac.simulate_pacman_game(cal)
            root = _assert_valid_svg(self, pac.render_svg(cal))
            for name in ("blinky", "pinky", "inky", "clyde"):
                pos = sim.ghost_positions[name]
                modes = sim.ghost_modes[name]
                for i in range(sim.num_ticks):
                    if modes[i] == "normal":
                        self.assertNotEqual(
                            pos[i],
                            sim.pac_positions[i],
                            f"{name} overlapped Pac-Man in normal mode at tick {i}",
                        )
                    if i > 0:
                        dx = abs(pos[i][0] - pos[i - 1][0])
                        dy = abs(pos[i][1] - pos[i - 1][1])
                        limit = 2 if (modes[i] == "eyes" or modes[i - 1] == "eyes") else 1
                        self.assertLessEqual(
                            dx + dy,
                            limit,
                            f"{name} jumped {dx + dy} tiles at tick {i}: {modes[i-1]}->{modes[i]}",
                        )
                actor = root.find(f".//*[@id='ghost-{name}-actor']")
                assert actor is not None
                trans = next(el for el in actor if el.tag.endswith("animateTransform"))
                pts = [tuple(int(n) for n in p.split()) for p in trans.attrib["values"].split(";")]
                for i in range(1, len(pts)):
                    dx = abs(pts[i][0] - pts[i - 1][0])
                    dy = abs(pts[i][1] - pts[i - 1][1])
                    self.assertTrue(dx == 0 or dy == 0, f"{name} diagonal SVG jump at frame {i}")


if __name__ == "__main__":
    unittest.main()
