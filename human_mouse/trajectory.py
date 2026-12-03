"""Pure-math human-like cursor trajectory, Fitts's Law timing, and scroll rhythm generators."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass

from .profiles import HumanProfile


@dataclass(frozen=True)
class Point:
    """Integer screen coordinate."""

    x: int
    y: int


@dataclass(frozen=True)
class TrajectoryStep:
    """Single trajectory waypoint where `dt` is the wait duration before moving to `(x, y)`."""

    x: int
    y: int
    dt: float


@dataclass(frozen=True)
class ScrollStep:
    """Single scroll wheel notch with `dt` wait duration before sending `delta`."""

    delta: int
    dt: float


@dataclass(frozen=True)
class KeyStep:
    """Single keystroke with pre-key delay `dt` and press dwell `hold`."""

    char: str
    dt: float
    hold: float


def clamp_int(value: int, low: int, high: int) -> int:
    """Clamp an integer cleanly between `low` and `high`."""
    return low if value < low else high if value > high else value


def clamp_point(
    x: int,
    y: int,
    bounds: tuple[int, int, int, int] | None,
) -> Point:
    """Clamp `(x, y)` inside `(min_x, min_y, max_x, max_y)` if provided."""
    if bounds is None:
        return Point(int(x), int(y))
    min_x, min_y, max_x, max_y = bounds
    return Point(clamp_int(int(x), min_x, max_x), clamp_int(int(y), min_y, max_y))


def minimum_jerk(u: float, asymmetry: float = 1.0) -> float:
    """Evaluate an asymmetric minimum-jerk easing curve on `[0, 1]`.

    `asymmetry < 1.0` shifts peak velocity earlier so the cursor launches quickly
    and spends more time decelerating smoothly into the target.
    """
    if u <= 0.0:
        return 0.0
    if u >= 1.0:
        return 1.0
    gamma = max(0.35, min(2.5, asymmetry))
    w = u**gamma
    w3 = w * w * w
    return w3 * (10.0 + w * (-15.0 + 6.0 * w))


def estimate_duration(
    distance: float,
    profile: HumanProfile,
    rng: random.Random,
    speed: float = 1.0,
) -> float:
    """Estimate natural movement duration in seconds using Fitts's Law plus jitter."""
    if speed <= 0.0:
        raise ValueError(f"speed must be positive, got {speed}")
    if distance <= 0.0:
        return 0.0
    base = profile.fitts_a + profile.fitts_b * math.log2(
        distance / max(1.0, profile.target_width) + 1.0
    )
    jitter = 1.0 + rng.gauss(0.0, profile.duration_jitter)
    jitter = max(0.65, min(1.50, jitter))
    raw = (base * jitter) / speed
    min_d = profile.min_duration / speed
    max_d = profile.max_duration / speed
    return max(min_d, min(max_d, raw))


def sample_target_point(
    x: int,
    y: int,
    radius: float,
    rng: random.Random,
) -> Point:
    """Sample a realistic click/aim point inside a circular region around `(x, y)`."""
    if radius <= 0.0:
        return Point(int(round(x)), int(round(y)))
    sigma = radius / 2.2
    gx = rng.gauss(0.0, sigma)
    gy = rng.gauss(0.0, sigma)
    mag = math.hypot(gx, gy)
    if mag > radius:
        scale = radius / mag
        gx *= scale
        gy *= scale
    return Point(int(round(x + gx)), int(round(y + gy)))


def _cubic_bezier(
    p0: tuple[float, float],
    p1: tuple[float, float],
    p2: tuple[float, float],
    p3: tuple[float, float],
    t: float,
) -> tuple[float, float]:
    omt = 1.0 - t
    omt2 = omt * omt
    t2 = t * t
    b0 = omt2 * omt
    b1 = 3.0 * omt2 * t
    b2 = 3.0 * omt * t2
    b3 = t2 * t
    return (
        b0 * p0[0] + b1 * p1[0] + b2 * p2[0] + b3 * p3[0],
        b0 * p0[1] + b1 * p1[1] + b2 * p2[1] + b3 * p3[1],
    )


def generate_bezier_segment(
    start: tuple[float, float],
    end: tuple[float, float],
    duration: float,
    profile: HumanProfile,
    rng: random.Random,
    tremor_scale: float = 1.0,
    curve_scale: float = 1.0,
) -> list[TrajectoryStep]:
    """Generate one smooth cubic-Bezier segment with asymmetric minimum-jerk timing."""
    dx = end[0] - start[0]
    dy = end[1] - start[1]
    distance = math.hypot(dx, dy)
    end_pt = (int(round(end[0])), int(round(end[1])))

    if distance < 1.0 or duration <= 0.0:
        return [TrajectoryStep(end_pt[0], end_pt[1], 0.0)]

    ux = dx / distance
    uy = dy / distance
    nx = -uy
    ny = ux

    t1 = rng.uniform(0.20, 0.38)
    t2 = rng.uniform(0.62, 0.82)

    short_attenuation = min(1.0, distance / 80.0)
    raw_offset = distance * rng.uniform(profile.curve_offset_min, profile.curve_offset_max)
    mag1 = min(raw_offset, profile.curve_offset_cap_px) * curve_scale * short_attenuation
    sign1 = -1.0 if rng.random() < 0.5 else 1.0

    if rng.random() < profile.s_curve_prob:
        sign2 = -sign1
        mag2 = mag1 * rng.uniform(0.35, 0.65)
    else:
        sign2 = sign1
        mag2 = mag1 * rng.uniform(0.65, 1.15)

    p1 = (
        start[0] + dx * t1 + nx * sign1 * mag1,
        start[1] + dy * t1 + ny * sign1 * mag1,
    )
    p2 = (
        start[0] + dx * t2 + nx * sign2 * mag2,
        start[1] + dy * t2 + ny * sign2 * mag2,
    )

    n_steps = max(3, int(round(duration * profile.sample_hz)))
    base_dt = duration / n_steps
    raw_dts = [
        max(0.25, 1.0 + rng.uniform(-profile.hz_jitter, profile.hz_jitter)) * base_dt
        for _ in range(n_steps)
    ]
    dt_sum = sum(raw_dts)
    norm_factor = duration / dt_sum
    dts = [dt * norm_factor for dt in raw_dts]

    asymmetry = rng.uniform(*profile.asymmetry_range)

    # Low-frequency smooth hand tremor windowed by sin(pi * u) so start & end are exact.
    tremor_amp = profile.tremor_amplitude_px * tremor_scale * min(1.0, distance / 100.0)
    freq1 = rng.uniform(2.0, 3.8)
    freq2 = rng.uniform(3.9, 5.8)
    phase1 = rng.uniform(0.0, math.tau)
    phase2 = rng.uniform(0.0, math.tau)

    steps: list[TrajectoryStep] = []
    elapsed = 0.0
    for idx, dt in enumerate(dts):
        elapsed += dt
        if idx == n_steps - 1:
            steps.append(TrajectoryStep(end_pt[0], end_pt[1], dt))
            break

        u = min(1.0, elapsed / duration)
        s = minimum_jerk(u, asymmetry=asymmetry)
        bx, by = _cubic_bezier(start, p1, p2, end, s)

        if tremor_amp > 0.0:
            envelope = math.sin(math.pi * u)
            lateral_tremor = envelope * tremor_amp * (
                0.65 * math.sin(math.tau * freq1 * u + phase1)
                + 0.35 * math.sin(math.tau * freq2 * u + phase2)
            )
            bx += nx * lateral_tremor
            by += ny * lateral_tremor

        steps.append(TrajectoryStep(int(round(bx)), int(round(by)), dt))

    return steps


def generate_trajectory(
    start: Point,
    end: Point,
    profile: HumanProfile,
    rng: random.Random,
    duration: float | None = None,
    speed: float = 1.0,
    allow_overshoot: bool = True,
    bounds: tuple[int, int, int, int] | None = None,
) -> list[TrajectoryStep]:
    """Generate a full human-like trajectory from `start` to `end` with optional overshoot."""
    target = clamp_point(end.x, end.y, bounds)
    dx = target.x - start.x
    dy = target.y - start.y
    distance = math.hypot(dx, dy)

    if distance <= 1.0:
        return [TrajectoryStep(target.x, target.y, 0.0)]

    if duration is not None:
        if duration <= 0.0:
            return [TrajectoryStep(target.x, target.y, 0.0)]
        total_duration = float(duration)
    else:
        total_duration = estimate_duration(distance, profile, rng, speed=speed)

    do_overshoot = (
        allow_overshoot
        and distance >= profile.overshoot_min_distance
        and rng.random() < profile.overshoot_prob
    )

    raw_steps: list[TrajectoryStep]
    if do_overshoot:
        ux = dx / distance
        uy = dy / distance
        nx = -uy
        ny = ux
        over_dist = rng.uniform(*profile.overshoot_px_range)
        lat_jitter = rng.uniform(-4.0, 4.0)
        over_pt = clamp_point(
            int(round(target.x + ux * over_dist + nx * lat_jitter)),
            int(round(target.y + uy * over_dist + ny * lat_jitter)),
            bounds,
        )
        if math.hypot(over_pt.x - target.x, over_pt.y - target.y) >= 2.0:
            if duration is not None:
                corr_dur = min(
                    total_duration * 0.25,
                    rng.uniform(*profile.correction_duration_range) / max(0.3, speed),
                )
                main_dur = max(0.04, total_duration - corr_dur)
            else:
                main_dur = total_duration * rng.uniform(0.82, 0.88)
                corr_dur = rng.uniform(*profile.correction_duration_range) / max(
                    0.4, min(2.2, speed)
                )

            seg1 = generate_bezier_segment(
                (float(start.x), float(start.y)),
                (float(over_pt.x), float(over_pt.y)),
                main_dur,
                profile,
                rng,
                tremor_scale=1.0,
                curve_scale=1.0,
            )
            seg2 = generate_bezier_segment(
                (float(over_pt.x), float(over_pt.y)),
                (float(target.x), float(target.y)),
                corr_dur,
                profile,
                rng,
                tremor_scale=0.30,
                curve_scale=0.35,
            )
            # Slight micro-pause before corrective pullback
            if seg2:
                pause = rng.uniform(0.012, 0.032)
                seg2[0] = TrajectoryStep(seg2[0].x, seg2[0].y, seg2[0].dt + pause)
            raw_steps = seg1 + seg2
        else:
            raw_steps = generate_bezier_segment(
                (float(start.x), float(start.y)),
                (float(target.x), float(target.y)),
                total_duration,
                profile,
                rng,
            )
    else:
        raw_steps = generate_bezier_segment(
            (float(start.x), float(start.y)),
            (float(target.x), float(target.y)),
            total_duration,
            profile,
            rng,
        )

    if bounds is not None:
        clamped: list[TrajectoryStep] = []
        for idx, step in enumerate(raw_steps):
            if idx == len(raw_steps) - 1:
                clamped.append(TrajectoryStep(target.x, target.y, step.dt))
            else:
                pt = clamp_point(step.x, step.y, bounds)
                clamped.append(TrajectoryStep(pt.x, pt.y, step.dt))
        return clamped

    if raw_steps:
        last = raw_steps[-1]
        if last.x != target.x or last.y != target.y:
            raw_steps[-1] = TrajectoryStep(target.x, target.y, last.dt)
    return raw_steps


def generate_scroll_plan(
    clicks: int,
    profile: HumanProfile,
    rng: random.Random,
    wheel_delta: int = 120,
) -> list[ScrollStep]:
    """Generate natural burst-patterned wheel scroll steps totaling `clicks * wheel_delta`."""
    if clicks == 0:
        return []
    sign = 1 if clicks > 0 else -1
    remaining = abs(clicks)
    signed_delta = sign * wheel_delta
    steps: list[ScrollStep] = []

    first_burst = True
    while remaining > 0:
        burst_min, burst_max = profile.scroll_burst_size
        burst_len = min(remaining, rng.randint(burst_min, burst_max))
        remaining -= burst_len

        for i in range(burst_len):
            if i == 0:
                dt = 0.0 if first_burst else rng.uniform(*profile.scroll_burst_pause)
            else:
                base_delay = rng.uniform(*profile.scroll_tick_delay)
                # Middle notches in a finger flick are quicker; tail slows slightly
                progress = i / max(1, burst_len - 1)
                shape = 0.78 + 0.45 * abs(progress - 0.4)
                dt = base_delay * shape
            steps.append(ScrollStep(delta=signed_delta, dt=dt))

        first_burst = False

    return steps


def _char_script(ch: str) -> str:
    """Classify a single character into space, cjk, latin, or other."""
    if ch.isspace():
        return "space"
    code = ord(ch)
    if (
        0x4E00 <= code <= 0x9FFF
        or 0x3400 <= code <= 0x4DBF
        or 0xF900 <= code <= 0xFAFF
        or 0x20000 <= code <= 0x2A6DF
    ):
        return "cjk"
    if ch.isascii() and ch.isalnum():
        return "latin"
    return "other"


def generate_typing_plan(
    text: str,
    profile: HumanProfile,
    rng: random.Random,
    speed: float = 1.0,
) -> list[KeyStep]:
    """Generate human-like typing timing with pauses at spaces, punctuation, and script changes."""
    if speed <= 0.0:
        raise ValueError(f"speed must be positive, got {speed}")
    if not text:
        return []

    steps: list[KeyStep] = []
    hold_scale = max(0.3, speed)
    for idx, ch in enumerate(text):
        hold = rng.uniform(*profile.type_hold_range) / hold_scale
        if idx == 0:
            dt = 0.0
        else:
            dt = rng.uniform(*profile.type_char_delay_range) / speed
            prev_script = _char_script(text[idx - 1])
            cur_script = _char_script(ch)
            if prev_script in ("space", "other") or (
                prev_script != cur_script and cur_script != "space"
            ):
                dt += rng.uniform(*profile.type_word_pause_range) / speed
            if rng.random() < 0.08:
                dt += rng.uniform(0.04, 0.11) / speed
        steps.append(KeyStep(char=ch, dt=dt, hold=hold))
    return steps
