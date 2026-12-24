# -*- coding: utf-8 -*-
"""Sports venue booking slider captcha solver.

The server cuts a puzzle piece out of the background image and returns
both the background (JPEG) and the cut piece (PNG RGBA). The client must
detect the gap position and submit a simulated slider track.

Algorithm: edge-NCC (normalized cross-correlation on binary edge maps),
implemented with PyQt5 QImage + Python stdlib to avoid numpy/Pillow.
"""

from __future__ import annotations

import base64
import json
import math
import random
import sys
import time as _time_module
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import requests
from PyQt5.QtGui import QImage

from app.venues.venue import VenueUtil

BASE = VenueUtil.BASE_URL
SERVER_BG_W = 260
CHECK_URL_SUFFIX = f"{VenueUtil.PAY_BASE_URL}:8071"


@dataclass(frozen=True)
class RGBAImage:
    """Tightly packed RGBA8888 image buffer."""

    width: int
    height: int
    pixels: bytes


def _decode_rgba(raw_bytes: bytes) -> RGBAImage:
    """Decode JPEG/PNG bytes into a tightly packed RGBA8888 image."""
    image = QImage.fromData(raw_bytes)
    if image.isNull():
        raise ValueError("Failed to decode captcha image")
    rgba = image.convertToFormat(QImage.Format_RGBA8888)
    width = rgba.width()
    height = rgba.height()
    bytes_per_line = rgba.bytesPerLine()
    row_bytes = width * 4
    ptr = rgba.constBits()
    ptr.setsize(rgba.sizeInBytes())
    buf = bytes(ptr)
    if bytes_per_line == row_bytes:
        pixels = buf[: row_bytes * height]
    else:
        pixels = b"".join(
            buf[y * bytes_per_line : y * bytes_per_line + row_bytes]
            for y in range(height)
        )
    return RGBAImage(width=width, height=height, pixels=pixels)


# ---------------------------------------------------------------------------
# Fetch captcha
# ---------------------------------------------------------------------------

def fetch_captcha(session: requests.Session | None = None) -> tuple[str, RGBAImage, RGBAImage]:
    """GET /gen and return (captcha_id, bg_rgba, slider_rgba)."""
    s = session or requests
    r = s.get(f"{BASE}/gen", timeout=12)
    r.raise_for_status()
    data = r.json()
    cap = data["captcha"]
    bg = _decode_rgba(base64.b64decode(cap["backgroundImage"].split(",", 1)[-1]))
    sl = _decode_rgba(base64.b64decode(cap["sliderImage"].split(",", 1)[-1]))
    return data["id"], bg, sl


# ---------------------------------------------------------------------------
# Gap detection
# ---------------------------------------------------------------------------

def _piece_bbox(slider_rgba: RGBAImage, thr: int = 50) -> tuple[int, int, int, int] | None:
    """Find piece bounding box from alpha channel -> (y0, y1, x0, x1)."""
    width = slider_rgba.width
    height = slider_rgba.height
    pixels = slider_rgba.pixels
    y0, y1 = height, -1
    x0, x1 = width, -1
    row_stride = width * 4
    for y in range(height):
        alpha_offset = y * row_stride + 3
        for x in range(width):
            if pixels[alpha_offset + x * 4] > thr:
                if y < y0:
                    y0 = y
                if y > y1:
                    y1 = y
                if x < x0:
                    x0 = x
                if x > x1:
                    x1 = x
    if y1 < y0:
        return None
    return y0, y1, x0, x1


def _rgb_to_gray(
    img: RGBAImage,
    x0: int = 0,
    y0: int = 0,
    x1: int | None = None,
    y1: int | None = None,
) -> list[list[float]]:
    """Convert an RGBA image (or inclusive bbox) to 2D float grayscale."""
    if x1 is None:
        x1 = img.width - 1
    if y1 is None:
        y1 = img.height - 1
    pixels = img.pixels
    row_stride = img.width * 4
    inv3 = 1.0 / 3.0
    gray: list[list[float]] = []
    for y in range(y0, y1 + 1):
        base = y * row_stride
        gray.append([
            (pixels[base + x * 4] + pixels[base + x * 4 + 1] + pixels[base + x * 4 + 2]) * inv3
            for x in range(x0, x1 + 1)
        ])
    return gray


def _sobel(img: list[list[float]]) -> list[list[float]]:
    """Pure Python Sobel gradient magnitude with edge-clamp padding."""
    height = len(img)
    width = len(img[0])
    out: list[list[float]] = []
    for y in range(height):
        r0 = img[y - 1 if y > 0 else 0]
        r1 = img[y]
        r2 = img[y + 1 if y + 1 < height else height - 1]
        row: list[float] = []
        for x in range(width):
            xm = x - 1 if x > 0 else 0
            xp = x + 1 if x + 1 < width else width - 1
            gx = (
                (r0[xp] - r0[xm])
                + 2.0 * (r1[xp] - r1[xm])
                + (r2[xp] - r2[xm])
            )
            gy = (
                (r0[xm] + 2.0 * r0[x] + r0[xp])
                - (r2[xm] + 2.0 * r2[x] + r2[xp])
            )
            row.append(math.hypot(gx, gy))
        out.append(row)
    return out


def _binarize_edges(edge: list[list[float]]) -> list[list[int]]:
    """Threshold edge map at mean + 0.6 * population_std."""
    count = len(edge) * len(edge[0])
    mean = sum(sum(row) for row in edge) / count
    var = sum((val - mean) ** 2 for row in edge for val in row) / count
    threshold = mean + math.sqrt(var) * 0.6
    return [[1 if val > threshold else 0 for val in row] for row in edge]


def detect_gap(bg_rgba: RGBAImage, slider_rgba: RGBAImage) -> tuple[int, float]:
    """Detect gap, return (move_x, confidence).

    move_x is the slider displacement in server coordinate space (0-260).
    """
    bg_w = bg_rgba.width
    bbox = _piece_bbox(slider_rgba)
    if bbox is None:
        return 0, 0.0
    y0, y1, x0, x1 = bbox

    piece_gray = _rgb_to_gray(slider_rgba, x0, y0, x1, y1)
    bg_gray = _rgb_to_gray(bg_rgba)

    bg_bin = _binarize_edges(_sobel(bg_gray))
    pe_bin = _binarize_edges(_sobel(piece_gray))

    band = bg_bin[y0 : y1 + 1]
    ph = len(pe_bin)
    pw = len(pe_bin[0])
    width = len(band[0])
    n = ph * pw

    pe_ones = [
        (dy, dx)
        for dy, row in enumerate(pe_bin)
        for dx, val in enumerate(row)
        if val
    ]
    pe_sum = len(pe_ones)
    pe_mean = pe_sum / n
    tmpl_norm = math.sqrt(max(pe_sum * (1.0 - pe_mean), 0.0)) + 1e-6

    col_prefix = [0] * (width + 1)
    running = 0
    for col in range(width):
        running += sum(band[dy][col] for dy in range(ph))
        col_prefix[col + 1] = running

    best_ncc, best_x = -1e9, 0
    for x in range(width - pw + 1):
        overlap = sum(band[dy][x + dx] for dy, dx in pe_ones)
        win_sum = col_prefix[x + pw] - col_prefix[x]
        win_var = max(win_sum * (1.0 - win_sum / n), 0.0)
        ncc = (overlap - pe_mean * win_sum) / (tmpl_norm * (math.sqrt(win_var) + 1e-6))
        if ncc > best_ncc:
            best_ncc, best_x = ncc, x

    # move_x in 260-based server coordinate space
    move_x = (best_x - x0) * SERVER_BG_W / bg_w
    return int(round(max(move_x, 0.0))), float(best_ncc)


# ---------------------------------------------------------------------------
# Track generation
# ---------------------------------------------------------------------------

def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def gen_track(move_x: int) -> dict:
    """Generate human-like slider track mimicking real mouse drag."""
    start_t = random.randint(800, 1500)
    track: list[dict] = [{"x": 0, "y": 0, "type": "down", "t": start_t}]

    target = float(move_x)
    t = start_t + random.randint(100, 200)
    # ~60fps, easeOutCubic, no overshoot (matches HAR pattern)
    duration = random.randint(1000, 1400)
    steps = max(duration // 16, 20)
    for i in range(1, steps + 1):
        progress = i / steps
        eased = 1 - (1 - progress) ** 3  # easeOutCubic
        x = round(target * eased)
        y = random.randint(-2, 2)
        track.append({"x": x, "y": y, "type": "move", "t": t})
        t += random.randint(12, 20)

    # pause before release (HAR shows ~500ms)
    t += random.randint(400, 600)
    track.append({"x": int(round(target)), "y": random.randint(-3, 0),
                  "type": "up", "t": t})

    now = datetime.now(timezone.utc)
    start_dt = now - timedelta(milliseconds=(t - start_t))
    return {
        "bgImageWidth": SERVER_BG_W,
        "bgImageHeight": 0,
        "sliderImageWidth": 0,
        "sliderImageHeight": 159,
        "startSlidingTime": _iso(start_dt),
        "entSlidingTime": _iso(now),
        "trackList": track,
    }


def build_yzm(track: dict, captcha_id: str) -> str:
    """Build yzm string: ``{track JSON}synjones{captchaId}synjones{url}``"""
    track_json = json.dumps(track, separators=(",", ":"))
    return f"{track_json}synjones{captcha_id}synjones{CHECK_URL_SUFFIX}"


# ---------------------------------------------------------------------------
# One-shot solve
# ---------------------------------------------------------------------------

def solve(session: requests.Session | None = None):
    """Fetch captcha, detect gap, generate track. Returns (yzm, track, cid, conf)."""
    cid, bg, sl = fetch_captcha(session)
    move_x, conf = detect_gap(bg, sl)
    track = gen_track(move_x)
    return build_yzm(track, cid), track, cid, conf


def verify(track: dict, captcha_id: str,
           session: requests.Session | None = None) -> bool:
    """Verify track via /check endpoint (self-test only)."""
    s = session or requests
    track_json = json.dumps(track, separators=(",", ":"))
    r = s.post(f"{BASE}/check?id={captcha_id}",
               data=track_json,
               headers={"Content-Type": "application/json"}, timeout=10)
    return r.text.strip().lower() == "true"


# ---------------------------------------------------------------------------
# CLI batch test
# ---------------------------------------------------------------------------

def main(n: int = 80):
    ok = fail = 0
    for i in range(n):
        try:
            _, track, cid, conf = solve()
            success = verify(track, cid)
            if success:
                ok += 1
            else:
                fail += 1
            print(f"[{i:02d}] conf={conf:.3f} {'OK' if success else 'FAIL'}")
        except Exception as e:
            print(f"[{i:02d}] ERR {e}")
        _time_module.sleep(0.25)
    total = ok + fail
    rate = ok / total * 100 if total else 0.0
    print(f"\n=== n={total} ok={ok} fail={fail} rate={rate:.1f}% ===")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 80)
