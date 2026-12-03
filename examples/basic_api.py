"""Basic Python API demonstration for human_mouse.

Run safely without touching your cursor:
    python examples/basic_api.py --dry-run

Run live on your desktop (2s countdown, press ESC anytime to abort):
    python examples/basic_api.py
"""

from __future__ import annotations

import argparse
import sys
import time
from dataclasses import replace
from pathlib import Path

# Allow running directly from repository root without installing the package.
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from human_mouse import (
    PROFILES,
    DryRunBackend,
    FailsafeTriggered,
    HumanMouse,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="human_mouse Python API demo")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Simulate actions in memory without moving the real cursor.",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Random seed for reproducible demo output.",
    )
    args = parser.parse_args()

    backend = DryRunBackend() if args.dry_run else None

    # Customize an existing profile cleanly using dataclasses.replace
    custom_profile = replace(PROFILES["normal"], overshoot_prob=0.25)

    mouse = HumanMouse(profile=custom_profile, backend=backend, seed=args.seed)
    bounds = mouse.screen_bounds()
    cx = bounds.left + bounds.width // 2
    cy = bounds.top + bounds.height // 2

    if not args.dry_run:
        print("Starting live API demo in 2.0s... Press ESC or yank mouse to abort.")
        time.sleep(2.0)

    try:
        # 1. Curved natural moves (no clicking in demo so it won't disturb open windows)
        mouse.move_to(cx - 220, cy - 120, radius=4.0)
        mouse.pause(0.25, jitter=0.05)

        mouse.move_to(cx + 220, cy + 80, speed=1.15)
        mouse.pause(0.20, jitter=0.05)

        mouse.move_rel(-160, 60)

        # In dry-run mode, also demonstrate click, drag, and scroll safely
        if isinstance(mouse.backend, DryRunBackend):
            mouse.click(cx, cy, button="left", radius=3.0)
            mouse.double_click(cx + 40, cy, button="left")
            mouse.drag_to(cx + 260, cy + 120, start_x=cx, start_y=cy)
            mouse.scroll(-5)
            print(
                f"[DRY-RUN] Simulated {len(mouse.backend.events)} events "
                f"in {mouse.backend.sim_time:.3f}s; final pos=({mouse.position().x}, {mouse.position().y})"
            )
        else:
            print(f"Live demo completed safely at ({mouse.position().x}, {mouse.position().y}).")
    except FailsafeTriggered as exc:
        print(f"Aborted safely: {exc}")
        return 130

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
