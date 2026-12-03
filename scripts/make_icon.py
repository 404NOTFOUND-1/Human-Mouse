"""Pure-Python generator for assets/app_icon.ico (32x32 32-bit BGRA BMP-in-ICO)."""

from __future__ import annotations

import struct
from pathlib import Path


def _point_in_triangle(
    px: float,
    py: float,
    ax: float,
    ay: float,
    bx: float,
    by: float,
    cx: float,
    cy: float,
) -> bool:
    def _sign(x1: float, y1: float, x2: float, y2: float, x3: float, y3: float) -> float:
        return (x1 - x3) * (y2 - y3) - (x2 - x3) * (y1 - y3)

    d1 = _sign(px, py, ax, ay, bx, by)
    d2 = _sign(px, py, bx, by, cx, cy)
    d3 = _sign(px, py, cx, cy, ax, ay)
    has_neg = (d1 < 0) or (d2 < 0) or (d3 < 0)
    has_pos = (d1 > 0) or (d2 > 0) or (d3 > 0)
    return not (has_neg and has_pos)


def _dist_segment(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
    dx = x2 - x1
    dy = y2 - y1
    len_sq = dx * dx + dy * dy
    if len_sq == 0.0:
        return ((px - x1) ** 2 + (py - y1) ** 2) ** 0.5
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / len_sq))
    proj_x = x1 + t * dx
    proj_y = y1 + t * dy
    return ((px - proj_x) ** 2 + (py - proj_y) ** 2) ** 0.5


def build_ico_bytes(size: int = 32) -> bytes:
    """Render a 32x32 rounded blue badge with a crisp white cursor arrow as ICO bytes."""
    pixels_top_down: list[tuple[int, int, int, int]] = []
    radius = 7.0
    half = size / 2.0

    for y in range(size):
        for x in range(size):
            px = x + 0.5
            py = y + 0.5

            # Rounded rectangle signed distance
            qx = abs(px - half) - (half - 1.0 - radius)
            qy = abs(py - half) - (half - 1.0 - radius)
            outside = ((max(qx, 0.0) ** 2 + max(qy, 0.0) ** 2) ** 0.5) + min(max(qx, qy), 0.0) - radius

            if outside > 0.75:
                pixels_top_down.append((0, 0, 0, 0))
                continue

            alpha = 255 if outside < -0.5 else int(max(0.0, min(1.0, 0.75 - outside)) * 255)

            # Subtle vertical blue gradient (#3B82F6 -> #1D4ED8)
            t = y / max(1, size - 1)
            r = int(59 * (1 - t) + 29 * t)
            g = int(130 * (1 - t) + 78 * t)
            b = int(246 * (1 - t) + 216 * t)

            # Subtle dark shadow under cursor arrow
            in_shadow = _point_in_triangle(px - 1.0, py - 1.2, 10.0, 7.0, 10.0, 23.5, 22.0, 18.0) or (
                _dist_segment(px - 1.0, py - 1.2, 15.0, 18.5, 18.5, 25.5) <= 1.8
            )
            if in_shadow:
                r = int(r * 0.55)
                g = int(g * 0.55)
                b = int(b * 0.55)

            # White cursor arrow body + stem
            in_arrow = _point_in_triangle(px, py, 10.0, 7.0, 10.0, 23.5, 22.0, 18.0) or (
                _dist_segment(px, py, 15.0, 18.5, 18.5, 25.5) <= 1.7
            )
            if in_arrow:
                r, g, b = 255, 255, 255

            pixels_top_down.append((b, g, r, alpha))

    # BMP-in-ICO stores rows bottom-up
    xor_bytes = bytearray()
    for y in range(size - 1, -1, -1):
        row_start = y * size
        for b, g, r, a in pixels_top_down[row_start : row_start + size]:
            xor_bytes.extend((b, g, r, a))

    # 1-bit AND mask, 4-byte aligned rows (32 bits -> 4 bytes per row)
    and_row = bytes([0, 0, 0, 0])
    and_bytes = and_row * size

    bih = struct.pack(
        "<IIIHHIIIIII",
        40,  # biSize
        size,  # biWidth
        size * 2,  # biHeight (XOR + AND mask)
        1,  # biPlanes
        32,  # biBitCount
        0,  # biCompression (BI_RGB)
        len(xor_bytes) + len(and_bytes),
        0,
        0,
        0,
        0,
    )
    image_data = bih + bytes(xor_bytes) + and_bytes

    icondir = struct.pack("<HHH", 0, 1, 1)
    entry = struct.pack(
        "<BBBBHHII",
        size,
        size,
        0,  # color count
        0,  # reserved
        1,  # planes
        32,  # bit count
        len(image_data),
        6 + 16,  # offset right after ICONDIR + 1 ICONDIRENTRY
    )
    return icondir + entry + image_data


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    out = root / "assets" / "app_icon.ico"
    out.parent.mkdir(parents=True, exist_ok=True)
    data = build_ico_bytes(32)
    out.write_bytes(data)
    print(f"Generated {out} ({len(data)} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
