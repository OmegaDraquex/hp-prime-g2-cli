"""Offline tests for deterministic LCD --text extraction and 320x240 RGB565 screen diffing."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from click.testing import CliRunner

from hpprime import compare, remote, screen_text
from hpprime.cli import main
from hpprime.errors import EXIT_ERROR, EXIT_OK


class TestScreenTextAndRGB565Diff(unittest.TestCase):
    def test_extract_home_history_softkeys_and_syntax_error_dialog(self) -> None:
        png_home = screen_text.make_fixture_screen(
            title="Home",
            history=["1+2", "3", 'PRINT("Hello")', "x^2 - 1"],
            softkeys=["Edit", "New", "Send", "Recv", "Info", "OK"],
            scale=1,
        )
        res_home = screen_text.extract_screen_text(png_home)
        self.assertEqual((res_home.width, res_home.height), (320, 240))
        self.assertEqual(res_home.title, "Home")
        self.assertEqual(res_home.history, ["1+2", "3", 'PRINT("Hello")', "x^2 - 1"])
        self.assertEqual(res_home.softkeys, ["Edit", "New", "Send", "Recv", "Info", "OK"])
        self.assertIsNone(res_home.dialog)
        self.assertIsNone(res_home.syntax_error)

        png_err = screen_text.make_fixture_screen(
            title="Program",
            dialog_title="Syntax Error",
            dialog_lines=["Line 14: Unexpected END"],
            softkeys=["", "", "", "", "", "OK"],
            scale=1,
        )
        res_err = screen_text.extract_screen_text(png_err)
        self.assertIsNotNone(res_err.dialog)
        assert res_err.dialog is not None
        self.assertEqual(res_err.dialog.title, "Syntax Error")
        self.assertEqual(res_err.dialog.lines, ["Line 14: Unexpected END"])
        self.assertIsNotNone(res_err.syntax_error)
        assert res_err.syntax_error is not None
        self.assertTrue(res_err.syntax_error.is_syntax_error)
        self.assertEqual(res_err.syntax_error.line_number, 14)

        runner = CliRunner()
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "err.png"
            p.write_bytes(png_err)
            r = runner.invoke(main, ["screen", "--from-file", str(p), "--text", "--json"])
            self.assertEqual(r.exit_code, EXIT_OK, r.stderr)
            payload = json.loads(r.stdout)
            self.assertEqual(payload["text"]["syntax_error"]["line_number"], 14)

    def test_rgb565_screen_diff_and_cli(self) -> None:
        # Pixels that differ in lower bits of 8-bit RGB but map to identical RGB565
        row_a = bytes([248, 252, 248] * 320)
        row_b = bytes([255, 255, 255] * 320)
        png_a = remote.encode_rgb_png(320, 240, [row_a for _ in range(240)])
        png_b = remote.encode_rgb_png(320, 240, [row_b for _ in range(240)])

        same = compare.diff_screens_rgb565(png_a, png_b)
        self.assertTrue(same.equal)
        self.assertEqual(same.diff_pixels, 0)

        # Introduce a 10x5 differing rectangle at (20, 30)..(29, 34)
        rows_c = [bytearray(row_a) for _ in range(240)]
        for y in range(30, 35):
            for x in range(20, 30):
                rows_c[y][3 * x : 3 * x + 3] = b"\x00\x00\x00"
        png_c = remote.encode_rgb_png(320, 240, [bytes(r) for r in rows_c])

        diff = compare.diff_screens_rgb565(png_a, png_c, make_diff_png=True)
        self.assertFalse(diff.equal)
        self.assertEqual(diff.diff_pixels, 50)
        self.assertEqual(diff.first_diff, (20, 30))
        self.assertEqual(diff.bbox, (20, 30, 29, 34))
        assert diff.diff_png is not None
        dw, dh, drows = remote.read_rgb_png(diff.diff_png)
        self.assertEqual((dw, dh), (320, 240))
        # Differing pixel highlighted in magenta (255, 0, 255)
        self.assertEqual(tuple(drows[30][20 * 3 : 20 * 3 + 3]), (255, 0, 255))

        runner = CliRunner()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pa = root / "ref.png"
            pc = root / "act.png"
            pd = root / "diff.png"
            pa.write_bytes(png_a)
            pc.write_bytes(png_c)
            r_diff = runner.invoke(
                main,
                ["compare", "--ref-screen", str(pa), "--screen", str(pc), "--diff-out", str(pd), "--json"],
            )
            self.assertEqual(r_diff.exit_code, EXIT_ERROR)
            out = json.loads(r_diff.stdout)
            self.assertFalse(out["ok"])
            self.assertEqual(out["diff_pixels"], 50)
            self.assertTrue(pd.is_file())


if __name__ == "__main__":
    unittest.main()
