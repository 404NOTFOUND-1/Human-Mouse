"""Unit tests for trajectory generation, Fitts's Law timing, and scroll cadence."""

from __future__ import annotations

import math
import random
import unittest
from dataclasses import replace

from human_mouse.profiles import PROFILES
from human_mouse.trajectory import (
    Point,
    estimate_duration,
    generate_scroll_plan,
    generate_trajectory,
    generate_typing_plan,
    minimum_jerk,
    sample_target_point,
)


class TestTrajectory(unittest.TestCase):
    def test_minimum_jerk_boundaries_monotonic_and_asymmetry(self) -> None:
        self.assertEqual(minimum_jerk(0.0, asymmetry=0.82), 0.0)
        self.assertEqual(minimum_jerk(1.0, asymmetry=0.82), 1.0)
        self.assertEqual(minimum_jerk(-0.5), 0.0)
        self.assertEqual(minimum_jerk(1.5), 1.0)

        samples = [minimum_jerk(i / 100.0, asymmetry=0.80) for i in range(101)]
        for a, b in zip(samples, samples[1:]):
            self.assertGreaterEqual(b, a)

        # Peak velocity (max delta) occurs before midpoint when asymmetry < 1.0
        deltas = [b - a for a, b in zip(samples, samples[1:])]
        peak_idx = deltas.index(max(deltas))
        self.assertLess(peak_idx, 50)

    def test_fitts_law_duration_scaling_and_clamping(self) -> None:
        profile = PROFILES["normal"]
        rng1 = random.Random(10)
        rng2 = random.Random(10)
        short_d = estimate_duration(60.0, profile, rng1)
        long_d = estimate_duration(1200.0, profile, rng2)
        self.assertGreater(long_d, short_d)

        # Clamped cleanly within [min_duration, max_duration] at speed=1.0
        for dist in (1.0, 20.0, 400.0, 50000.0):
            d = estimate_duration(dist, profile, random.Random(7), speed=1.0)
            self.assertGreaterEqual(d, profile.min_duration)
            self.assertLessEqual(d, profile.max_duration)

        # Speed scales bounds proportionally
        fast_d = estimate_duration(500.0, profile, random.Random(7), speed=2.0)
        norm_d = estimate_duration(500.0, profile, random.Random(7), speed=1.0)
        self.assertAlmostEqual(fast_d * 2.0, norm_d, places=6)

    def test_zero_and_tiny_distance_no_nan(self) -> None:
        profile = PROFILES["normal"]
        rng = random.Random(42)
        for end in (Point(500, 500), Point(501, 500)):
            steps = generate_trajectory(Point(500, 500), end, profile, rng)
            self.assertEqual(len(steps), 1)
            self.assertEqual((steps[0].x, steps[0].y), (end.x, end.y))
            self.assertFalse(math.isnan(steps[0].dt))

    def test_curved_path_determinism_and_exact_endpoint(self) -> None:
        profile = PROFILES["normal"]
        start = Point(100, 150)
        end = Point(1100, 750)
        steps_a = generate_trajectory(start, end, profile, random.Random(1234))
        steps_b = generate_trajectory(start, end, profile, random.Random(1234))
        self.assertEqual(steps_a, steps_b)
        self.assertGreater(len(steps_a), 10)
        self.assertEqual((steps_a[-1].x, steps_a[-1].y), (end.x, end.y))

        # Check path deviates from straight line (not collinear)
        dx = end.x - start.x
        dy = end.y - start.y
        norm = math.hypot(dx, dy)
        max_perp = max(
            abs((s.x - start.x) * (-dy / norm) + (s.y - start.y) * (dx / norm))
            for s in steps_a
        )
        self.assertGreater(max_perp, 2.0)

    def test_bounds_clamping(self) -> None:
        profile = replace(PROFILES["normal"], overshoot_prob=1.0, overshoot_px_range=(25.0, 35.0))
        bounds = (0, 0, 1919, 1079)
        steps = generate_trajectory(
            start=Point(1700, 900),
            end=Point(1915, 1076),
            profile=profile,
            rng=random.Random(99),
            bounds=bounds,
        )
        for s in steps:
            self.assertGreaterEqual(s.x, 0)
            self.assertLessEqual(s.x, 1919)
            self.assertGreaterEqual(s.y, 0)
            self.assertLessEqual(s.y, 1079)
        self.assertEqual((steps[-1].x, steps[-1].y), (1915, 1076))

    def test_forced_overshoot_passes_beyond_target_then_returns(self) -> None:
        profile = replace(
            PROFILES["normal"],
            overshoot_prob=1.0,
            overshoot_min_distance=50.0,
            overshoot_px_range=(15.0, 20.0),
        )
        start = Point(200, 500)
        end = Point(800, 500)
        steps = generate_trajectory(start, end, profile, random.Random(5), allow_overshoot=True)
        max_x = max(s.x for s in steps)
        self.assertGreater(max_x, end.x + 8)
        self.assertEqual((steps[-1].x, steps[-1].y), (end.x, end.y))

    def test_sample_target_point_within_radius(self) -> None:
        rng = random.Random(77)
        for _ in range(100):
            pt = sample_target_point(400, 300, radius=10.0, rng=rng)
            self.assertLessEqual(math.hypot(pt.x - 400, pt.y - 300), 10.5)

    def test_scroll_plan_totals_and_signs(self) -> None:
        profile = PROFILES["normal"]
        up_steps = generate_scroll_plan(7, profile, random.Random(1), wheel_delta=120)
        self.assertEqual(sum(s.delta for s in up_steps), 7 * 120)
        self.assertTrue(all(s.delta == 120 for s in up_steps))
        self.assertTrue(all(s.dt > 0.0 for s in up_steps[1:]))

        down_steps = generate_scroll_plan(-9, profile, random.Random(2), wheel_delta=120)
        self.assertEqual(sum(s.delta for s in down_steps), -9 * 120)
        self.assertTrue(all(s.delta == -120 for s in down_steps))
        self.assertEqual(generate_scroll_plan(0, profile, random.Random(3)), [])

    def test_typing_plan_cjk_latin_transition_and_determinism(self) -> None:
        profile = PROFILES["normal"]
        text = "搜索antigravity"
        plan_a = generate_typing_plan(text, profile, random.Random(123))
        plan_b = generate_typing_plan(text, profile, random.Random(123))
        self.assertEqual(plan_a, plan_b)
        self.assertEqual(len(plan_a), len(text))
        self.assertEqual("".join(s.char for s in plan_a), text)
        self.assertEqual(plan_a[0].dt, 0.0)
        self.assertTrue(all(s.hold > 0.0 for s in plan_a))
        # Index 2 ('a') transitions from CJK '索' -> Latin 'a', so extra word pause applies
        min_transition = profile.type_char_delay_range[0] + profile.type_word_pause_range[0]
        self.assertGreaterEqual(plan_a[2].dt, min_transition - 1e-9)
        self.assertEqual(generate_typing_plan("", profile, random.Random(1)), [])


if __name__ == "__main__":
    unittest.main()
