"""Tests for pure-Python + QImage slider captcha solver."""

from __future__ import annotations

import base64
import json
import random
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from PyQt5.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PyQt5.QtGui import QColor, QImage, QPainter, QPen

import captcha_solver

TEST_DOMAIN = "qt-ui"


def _encode_image(image: QImage, fmt: str) -> bytes:
    byte_array = QByteArray()
    buffer = QBuffer(byte_array)
    buffer.open(QIODevice.WriteOnly)
    ok = image.save(buffer, fmt)
    buffer.close()
    assert ok, f"Failed to encode image as {fmt}"
    return bytes(byte_array)


def _make_synthetic_captcha(
    bg_w: int, bg_h: int, gap_x: int, gap_y: int, piece_w: int = 44, piece_h: int = 44, piece_x0: int = 6
) -> tuple[bytes, bytes, int]:
    """Generate a textured JPEG background and matching RGBA PNG puzzle piece."""
    rng = random.Random(bg_w * 1000 + gap_x * 17 + gap_y)
    bg = QImage(bg_w, bg_h, QImage.Format_RGB888)
    bg.fill(QColor(40, 50, 60))
    painter = QPainter(bg)
    for _ in range(80):
        x1, y1 = rng.randint(0, bg_w), rng.randint(0, bg_h)
        x2, y2 = rng.randint(0, bg_w), rng.randint(0, bg_h)
        color = QColor(rng.randint(20, 255), rng.randint(20, 255), rng.randint(20, 255))
        painter.setPen(QPen(color, rng.randint(1, 3)))
        if rng.random() < 0.5:
            painter.setBrush(Qt.NoBrush)
            painter.drawLine(x1, y1, x2, y2)
        else:
            painter.setBrush(color)
            r = rng.randint(6, 22)
            painter.drawEllipse(x1, y1, r, rng.randint(6, 22))
    painter.end()

    crop = bg.copy(gap_x, gap_y, piece_w, piece_h).convertToFormat(QImage.Format_RGBA8888)
    slider = QImage(piece_w + piece_x0 + 8, bg_h, QImage.Format_RGBA8888)
    slider.fill(Qt.transparent)
    sp = QPainter(slider)
    sp.drawImage(piece_x0, gap_y, crop)
    sp.end()

    bp = QPainter(bg)
    bp.fillRect(gap_x, gap_y, piece_w, piece_h, QColor(0, 0, 0, 120))
    bp.end()

    expected_move_x = int(round((gap_x - piece_x0) * captcha_solver.SERVER_BG_W / bg_w))
    return _encode_image(bg, "JPG"), _encode_image(slider, "PNG"), expected_move_x


class TestCaptchaSolver(unittest.TestCase):
    def test_no_numpy_or_pillow_imports(self) -> None:
        source = Path("captcha_solver.py").read_text(encoding="utf-8")
        for forbidden in ("import numpy", "from numpy", "from PIL", "import PIL"):
            self.assertNotIn(forbidden, source)

    def test_decode_rgba_and_invalid_bytes(self) -> None:
        img = QImage(17, 9, QImage.Format_RGBA8888)
        img.fill(Qt.transparent)
        img.setPixelColor(5, 4, QColor(12, 34, 56, 200))
        decoded = captcha_solver._decode_rgba(_encode_image(img, "PNG"))
        self.assertEqual((17, 9), (decoded.width, decoded.height))
        self.assertEqual(17 * 9 * 4, len(decoded.pixels))
        offset = (4 * 17 + 5) * 4
        self.assertEqual((12, 34, 56, 200), tuple(decoded.pixels[offset : offset + 4]))

        with self.assertRaises(ValueError):
            captcha_solver._decode_rgba(b"not-an-image")
        with self.assertRaises(ValueError):
            captcha_solver._decode_rgba(b"")

    def test_piece_bbox(self) -> None:
        empty = captcha_solver.RGBAImage(width=10, height=10, pixels=bytes(10 * 10 * 4))
        self.assertIsNone(captcha_solver._piece_bbox(empty))

        pixels = bytearray(12 * 10 * 4)
        for y in (3, 7):
            for x in (2, 9):
                pixels[(y * 12 + x) * 4 + 3] = 255
        img = captcha_solver.RGBAImage(width=12, height=10, pixels=bytes(pixels))
        self.assertEqual((3, 7, 2, 9), captcha_solver._piece_bbox(img))

    def test_detect_gap_recovers_offsets_with_high_confidence(self) -> None:
        cases = (
            (260, 159, 95, 40, 6),
            (260, 159, 175, 65, 4),
            (390, 159, 240, 50, 8),
        )
        for bg_w, bg_h, gap_x, gap_y, piece_x0 in cases:
            with self.subTest(bg_w=bg_w, gap_x=gap_x):
                bg_bytes, sl_bytes, expected = _make_synthetic_captcha(
                    bg_w, bg_h, gap_x, gap_y, piece_x0=piece_x0
                )
                bg = captcha_solver._decode_rgba(bg_bytes)
                sl = captcha_solver._decode_rgba(sl_bytes)
                move_x, conf = captcha_solver.detect_gap(bg, sl)
                self.assertLessEqual(abs(move_x - expected), 1)
                self.assertGreater(conf, 0.5)

    def test_fetch_captcha_decodes_data_uris(self) -> None:
        bg_bytes, sl_bytes, _ = _make_synthetic_captcha(260, 159, 120, 48)
        response = MagicMock()
        response.json.return_value = {
            "id": "cap-123",
            "captcha": {
                "backgroundImage": "data:image/jpeg;base64," + base64.b64encode(bg_bytes).decode(),
                "sliderImage": "data:image/png;base64," + base64.b64encode(sl_bytes).decode(),
            },
        }
        session = MagicMock()
        session.get.return_value = response

        cid, bg, sl = captcha_solver.fetch_captcha(session)
        self.assertEqual("cap-123", cid)
        self.assertEqual((260, 159), (bg.width, bg.height))
        self.assertEqual(159, sl.height)
        response.raise_for_status.assert_called_once()

    def test_gen_track_and_build_yzm(self) -> None:
        track = captcha_solver.gen_track(128)
        self.assertEqual(captcha_solver.SERVER_BG_W, track["bgImageWidth"])
        self.assertEqual("down", track["trackList"][0]["type"])
        self.assertEqual("up", track["trackList"][-1]["type"])
        yzm = captcha_solver.build_yzm(track, "cid-42")
        parts = yzm.split("synjones")
        self.assertEqual(3, len(parts))
        self.assertEqual(128, json.loads(parts[0])["trackList"][-1]["x"])
        self.assertEqual("cid-42", parts[1])


if __name__ == "__main__":
    unittest.main()
