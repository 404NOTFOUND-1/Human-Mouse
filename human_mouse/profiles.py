"""Human behavior profiles controlling trajectory geometry, timing, and click cadence."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class HumanProfile:
    """Parameters defining a specific human-like mouse movement and interaction style."""

    name: str
    # Fitts's Law: T = fitts_a + fitts_b * log2(distance / target_width + 1)
    fitts_a: float
    fitts_b: float
    target_width: float
    min_duration: float
    max_duration: float
    duration_jitter: float

    # Bezier curve geometry
    curve_offset_min: float
    curve_offset_max: float
    curve_offset_cap_px: float
    s_curve_prob: float

    # Asymmetric minimum-jerk velocity profile (< 1.0 gives faster start, longer deceleration)
    asymmetry_range: tuple[float, float]

    # Overshoot & micro-correction on longer moves
    overshoot_prob: float
    overshoot_min_distance: float
    overshoot_px_range: tuple[float, float]
    correction_duration_range: tuple[float, float]

    # Hand tremor & sampling cadence
    tremor_amplitude_px: float
    sample_hz: float
    hz_jitter: float

    # Click & double-click cadence
    pre_click_pause: tuple[float, float]
    click_hold_range: tuple[float, float]
    double_click_hold_range: tuple[float, float]
    double_click_gap_range: tuple[float, float]

    # Dragging cadence
    drag_speed_factor: float
    drag_grab_pause: tuple[float, float]
    drag_release_pause: tuple[float, float]

    # Scroll wheel burst cadence
    scroll_tick_delay: tuple[float, float]
    scroll_burst_size: tuple[int, int]
    scroll_burst_pause: tuple[float, float]

    # Keyboard typing & hotkey cadence
    type_char_delay_range: tuple[float, float]
    type_hold_range: tuple[float, float]
    type_word_pause_range: tuple[float, float]
    hotkey_stagger_range: tuple[float, float]


PROFILES: dict[str, HumanProfile] = {
    "casual": HumanProfile(
        name="casual",
        fitts_a=0.14,
        fitts_b=0.135,
        target_width=32.0,
        min_duration=0.14,
        max_duration=1.60,
        duration_jitter=0.15,
        curve_offset_min=0.06,
        curve_offset_max=0.22,
        curve_offset_cap_px=170.0,
        s_curve_prob=0.28,
        asymmetry_range=(0.74, 0.94),
        overshoot_prob=0.25,
        overshoot_min_distance=150.0,
        overshoot_px_range=(7.0, 20.0),
        correction_duration_range=(0.10, 0.20),
        tremor_amplitude_px=1.2,
        sample_hz=120.0,
        hz_jitter=0.18,
        pre_click_pause=(0.03, 0.09),
        click_hold_range=(0.065, 0.145),
        double_click_hold_range=(0.045, 0.095),
        double_click_gap_range=(0.085, 0.165),
        drag_speed_factor=1.35,
        drag_grab_pause=(0.08, 0.16),
        drag_release_pause=(0.07, 0.14),
        scroll_tick_delay=(0.04, 0.095),
        scroll_burst_size=(2, 5),
        scroll_burst_pause=(0.18, 0.36),
        type_char_delay_range=(0.080, 0.190),
        type_hold_range=(0.045, 0.105),
        type_word_pause_range=(0.060, 0.160),
        hotkey_stagger_range=(0.035, 0.085),
    ),
    "normal": HumanProfile(
        name="normal",
        fitts_a=0.10,
        fitts_b=0.105,
        target_width=28.0,
        min_duration=0.10,
        max_duration=1.25,
        duration_jitter=0.12,
        curve_offset_min=0.04,
        curve_offset_max=0.18,
        curve_offset_cap_px=140.0,
        s_curve_prob=0.20,
        asymmetry_range=(0.78, 0.94),
        overshoot_prob=0.18,
        overshoot_min_distance=140.0,
        overshoot_px_range=(5.0, 16.0),
        correction_duration_range=(0.08, 0.16),
        tremor_amplitude_px=0.85,
        sample_hz=125.0,
        hz_jitter=0.15,
        pre_click_pause=(0.02, 0.065),
        click_hold_range=(0.055, 0.125),
        double_click_hold_range=(0.040, 0.085),
        double_click_gap_range=(0.070, 0.145),
        drag_speed_factor=1.25,
        drag_grab_pause=(0.06, 0.13),
        drag_release_pause=(0.05, 0.11),
        scroll_tick_delay=(0.030, 0.075),
        scroll_burst_size=(3, 6),
        scroll_burst_pause=(0.14, 0.30),
        type_char_delay_range=(0.055, 0.145),
        type_hold_range=(0.035, 0.085),
        type_word_pause_range=(0.040, 0.120),
        hotkey_stagger_range=(0.025, 0.065),
    ),
    "fast": HumanProfile(
        name="fast",
        fitts_a=0.065,
        fitts_b=0.075,
        target_width=32.0,
        min_duration=0.07,
        max_duration=0.85,
        duration_jitter=0.10,
        curve_offset_min=0.03,
        curve_offset_max=0.13,
        curve_offset_cap_px=105.0,
        s_curve_prob=0.14,
        asymmetry_range=(0.80, 0.95),
        overshoot_prob=0.22,
        overshoot_min_distance=180.0,
        overshoot_px_range=(6.0, 18.0),
        correction_duration_range=(0.06, 0.12),
        tremor_amplitude_px=0.55,
        sample_hz=140.0,
        hz_jitter=0.12,
        pre_click_pause=(0.012, 0.040),
        click_hold_range=(0.042, 0.090),
        double_click_hold_range=(0.032, 0.068),
        double_click_gap_range=(0.055, 0.115),
        drag_speed_factor=1.18,
        drag_grab_pause=(0.04, 0.09),
        drag_release_pause=(0.04, 0.085),
        scroll_tick_delay=(0.020, 0.052),
        scroll_burst_size=(4, 8),
        scroll_burst_pause=(0.10, 0.22),
        type_char_delay_range=(0.035, 0.095),
        type_hold_range=(0.025, 0.060),
        type_word_pause_range=(0.025, 0.075),
        hotkey_stagger_range=(0.018, 0.045),
    ),
    "precise": HumanProfile(
        name="precise",
        fitts_a=0.13,
        fitts_b=0.125,
        target_width=16.0,
        min_duration=0.12,
        max_duration=1.50,
        duration_jitter=0.09,
        curve_offset_min=0.02,
        curve_offset_max=0.10,
        curve_offset_cap_px=85.0,
        s_curve_prob=0.12,
        asymmetry_range=(0.72, 0.88),
        overshoot_prob=0.06,
        overshoot_min_distance=220.0,
        overshoot_px_range=(3.0, 9.0),
        correction_duration_range=(0.09, 0.17),
        tremor_amplitude_px=0.45,
        sample_hz=135.0,
        hz_jitter=0.10,
        pre_click_pause=(0.035, 0.085),
        click_hold_range=(0.060, 0.115),
        double_click_hold_range=(0.042, 0.080),
        double_click_gap_range=(0.070, 0.135),
        drag_speed_factor=1.40,
        drag_grab_pause=(0.07, 0.14),
        drag_release_pause=(0.06, 0.12),
        scroll_tick_delay=(0.035, 0.080),
        scroll_burst_size=(2, 4),
        scroll_burst_pause=(0.16, 0.32),
        type_char_delay_range=(0.065, 0.150),
        type_hold_range=(0.040, 0.090),
        type_word_pause_range=(0.050, 0.135),
        hotkey_stagger_range=(0.030, 0.070),
    ),
}


def get_profile(profile: str | HumanProfile) -> HumanProfile:
    """Resolve a profile name or return an existing HumanProfile instance."""
    if isinstance(profile, HumanProfile):
        return profile
    key = profile.strip().lower()
    if key not in PROFILES:
        available = ", ".join(sorted(PROFILES))
        raise ValueError(f"Unknown profile {profile!r}. Available profiles: {available}")
    return PROFILES[key]
