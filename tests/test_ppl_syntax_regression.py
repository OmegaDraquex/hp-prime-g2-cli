"""Offline regression tests for the HP PPL linter, AST parser, and emu_driver helpers."""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest

try:
    from PIL import Image
except ImportError:  # pragma: no cover - optional [emu] extra
    Image = None

from hpprime import interp, screen_text
from hpprime.lint import validate_ppl
from tools.emu_driver import (
    build_arg_parser,
    compact_ppl_lines,
    crop_lcd,
    extract_emu_lcd_text,
    find_program_row_y,
    format_numeric_input,
    has_error_icon,
    install_to_emulator,
    is_new_program_dialog,
    is_row_highlighted_pixel,
    is_shift_active_pixel,
    lcd_to_client,
    list_emulator_programs,
    pull_matrix_from_emulator,
    purge_emulator_program,
    resolve_eval_out_path,
)

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples"


def _assert_rule(
    test_case: unittest.TestCase,
    code: str,
    tag: str,
    expect_warning: bool = False,
) -> None:
    errs, warns = validate_ppl(code)
    haystack = warns if expect_warning else errs
    test_case.assertTrue(
        any(tag in msg for msg in haystack),
        f"Expected {tag} in {'warnings' if expect_warning else 'errors'}; got errs={errs}, warns={warns}",
    )


class TestPPLSyntaxRegression(unittest.TestCase):
    def test_examples_pass_cleanly(self) -> None:
        for ppl_file in sorted(EXAMPLES.glob("*.ppl")):
            with self.subTest(file=ppl_file.name):
                src = ppl_file.read_text(encoding="utf-8")
                errs, warns = validate_ppl(src)
                self.assertEqual(errs, [], f"{ppl_file.name} errors: {errs}")
                self.assertEqual(warns, [], f"{ppl_file.name} warnings: {warns}")
                m = interp.Machine()
                m.load(src, ppl_file.name)
                self.assertGreaterEqual(len(m.funcs), 1)

    def test_valid_cas_and_stats_program_passes(self) -> None:
        src = """
ParseCAS(s)
BEGIN
  RETURN EXPR("CAS(" + CHAR(34) + s + CHAR(34) + ")");
END;

EXPORT CASDEMO()
BEGIN
  LOCAL fstr, aStr, bStr, fExpr, val, x0;
  fstr := "12*x^2*(1-x)";
  aStr := "0";
  bStr := "1";
  CAS.purge(CAS.x);
  fExpr := ParseCAS(fstr);
  IF NOT(aStr == "-inf") AND NOT(bStr == "inf") AND ((aStr == "0") OR (bStr == "1")) THEN
    val := CAS.int(fExpr, CAS.x, 0, 1);
    x0 := ROUND(CAS.evalf(val), 6);
    PRINT("Result=" + STRING(SQRT(CAS.evalf(x0))) + " != check ok");
  END;
  RETURN 0;
END;
"""
        errs, warns = validate_ppl(src)
        self.assertEqual(errs, [])
        self.assertEqual(warns, [])
        m = interp.Machine()
        m.load(src, "casdemo.ppl")
        self.assertIn("ParseCAS", m.funcs)
        self.assertIn("CASDEMO", m.funcs)

    def test_multiline_expressions_and_string_delimiters(self) -> None:
        src = """
EXPORT MULTI()
BEGIN
  LOCAL s, m, total;
  s := "escaped \\"(quote)(call) [brack] {brace";
  m := [
    [1, 2],
    [3, 4]
  ];
  total := MAX(
    1,
    2,
    SIZE(m)
  );
  RETURN total;
END;
"""
        errs, warns = validate_ppl(src)
        self.assertEqual(errs, [])
        self.assertEqual(warns, [])

        bad = "EXPORT BAD()\nBEGIN\n  LOCAL x;\n  x := MAX(\n    1, 2;\nEND;\n"
        errs_bad, _ = validate_ppl(bad)
        self.assertTrue(any("Unbalanced parentheses" in e for e in errs_bad), errs_bad)

    def test_core_compiler_rules_trigger(self) -> None:
        _assert_rule(
            self,
            "EXPORT F()\nBEGIN\n  LOCAL a;\n  a := L[1];\nEND;\n",
            "[square-bracket-index]",
        )
        _assert_rule(
            self,
            "EXPORT F()\nBEGIN\n  IF x == 1 THEN\n    PRINT(1);\n  ELSEIF x == 2 THEN\n    PRINT(2);\n  END;\nEND;\n",
            "[invalid-keyword]",
        )
        _assert_rule(
            self,
            "EXPORT F()\nBEGIN\n  LOCAL a;\n  a := 1;\n  LOCAL b;\nEND;\n",
            "[local-first]",
        )
        _assert_rule(
            self,
            "EXPORT F()\nBEGIN\n  LOCAL a, b, c, d, e, f, g, h, i;\nEND;\n",
            "[local-limit]",
        )
        _assert_rule(
            self,
            "EXPORT F()\nBEGIN\n  LOCAL v;\n  v := G()(1);\nEND;\n",
            "[index-call]",
        )
        _assert_rule(
            self,
            "EXPORT F()\nBEGIN\n  LOCAL x;\n  x = 5;\nEND;\n",
            "[equality-statement]",
        )
        _assert_rule(
            self,
            "EXPORT F()\nBEGIN\n  IF 1 THEN PRINT(1); END\nEND;\n",
            "[end-semicolon]",
        )

    def test_firmware_242_cas_and_string_rules_trigger(self) -> None:
        _assert_rule(
            self,
            'EXPORT F()\nBEGIN\n  LOCAL s;\n  s := "x";\n  IF s != "-inf" THEN PRINT(1); END;\nEND;\n',
            "[string-neq]",
        )
        _assert_rule(
            self,
            'EXPORT F()\nBEGIN\n  LOCAL s;\n  s := "x";\n  IF s == "inf" OR s == "+inf" THEN PRINT(1); END;\nEND;\n',
            "[unparenthesized-string-logic]",
        )
        _assert_rule(
            self,
            "EXPORT F()\nBEGIN\n  PRINT(APPROX(CAS.evalf(1/3)));\nEND;\n",
            "[approx-typo]",
        )
        _assert_rule(
            self,
            'EXPORT F()\nBEGIN\n  LOCAL s;\n  s := "x^2";\n  PRINT(CAS(s));\nEND;\n',
            "[cas-literal-only]",
        )
        _assert_rule(
            self,
            'EXPORT F()\nBEGIN\n  LOCAL s, e;\n  s := "12*x";\n  CAS.purge(CAS.x);\n  e := EXPR(s);\nEND;\n',
            "[cas-expr-home]",
            expect_warning=True,
        )

    def test_hp_prime_kit_verified_rules_trigger(self) -> None:
        _assert_rule(
            self,
            "EXPORT v1, v2, v3, v4, v5, v6, v7, v8, v9;\nEXPORT F()\nBEGIN\n  RETURN 1;\nEND;\n",
            "[export-limit]",
        )
        _assert_rule(
            self,
            "EXPORT Z := 1;\nEXPORT F()\nBEGIN\n  RETURN Z;\nEND;\n",
            "[export-home-variable]",
        )
        _assert_rule(
            self,
            "EXPORT M0 := [[1]];\nEXPORT F()\nBEGIN\n  RETURN 1;\nEND;\n",
            "[export-home-variable]",
            expect_warning=True,
        )
        _assert_rule(
            self,
            'EXPORT F()\nBEGIN\n  RETURN EXPR("");\nEND;\n',
            "[expr-empty]",
        )
        _assert_rule(
            self,
            'EXPORT F()\nBEGIN\n  RETURN MID("abc", 0, 2);\nEND;\n',
            "[one-based]",
        )
        _assert_rule(
            self,
            "EXPORT F()\nBEGIN\n  LOCAL L := {1, 2, 3};\n  RETURN L(0);\nEND;\n",
            "[one-based]",
            expect_warning=True,
        )
        _assert_rule(
            self,
            "EXPORT F()\nBEGIN\n  RECT(10, 20, 100, 50, RGB(0, 0, 0));\n  RETURN 0;\nEND;\n",
            "[draw-units]",
            expect_warning=True,
        )

    def test_ui_and_runtime_rules_trigger_and_respect_safe_patterns(self) -> None:
        _assert_rule(
            self,
            'EXPORT F()\nBEGIN\n  TEXTOUT_P("\u25c4", G0, 0, 0, 3, 0, 100);\n  WAIT(-1);\nEND;\n',
            "[font-glyph]",
            expect_warning=True,
        )
        _assert_rule(
            self,
            'EXPORT F()\nBEGIN\n  LOCAL i, v;\n  FOR i FROM 1 TO 3 DO\n    v := EXPR("1+1");\n  END;\n  RETURN v;\nEND;\n',
            "[expr-in-loop]",
            expect_warning=True,
        )
        _assert_rule(
            self,
            "EXPORT SHOW()\nBEGIN\n  RECT_P(G0, 0, 0, 10, 10, 0, 0);\n  RETURN 0;\nEND;\n",
            "[draw-then-return]",
            expect_warning=True,
        )
        # Safe: drawing inside app hook START() or with FREEZE/WAIT should NOT warn
        errs, warns = validate_ppl(
            "EXPORT START()\nBEGIN\n  RECT_P(G0, 0, 0, 10, 10, 0, 0);\nEND;\n"
        )
        self.assertEqual(errs, [])
        self.assertEqual(warns, [])

        _assert_rule(
            self,
            "EXPORT F()\nBEGIN\n  REPEAT UNTIL GETKEY >= 0;\n  RETURN 0;\nEND;\n",
            "[wait-undrained]",
            expect_warning=True,
        )
        # Safe: draining GETKEY before waiting should NOT warn
        errs, warns = validate_ppl(
            "EXPORT F()\nBEGIN\n  REPEAT UNTIL GETKEY < 0;\n  REPEAT UNTIL GETKEY >= 0;\n  RETURN 0;\nEND;\n"
        )
        self.assertEqual(errs, [])
        self.assertEqual(warns, [])

        _assert_rule(
            self,
            "EXPORT F()\nBEGIN\n  LOCAL ev;\n  ev := WAIT(-1);\n  IF ev == 30 THEN RETURN 1; END;\n  RETURN 0;\nEND;\n",
            "[wait-touch]",
            expect_warning=True,
        )
        # Safe: checking TYPE(ev) suppresses [wait-touch]
        errs, warns = validate_ppl(
            "EXPORT F()\nBEGIN\n  LOCAL ev;\n  ev := WAIT(-1);\n  IF TYPE(ev) == 0 AND ev == 30 THEN RETURN 1; END;\n  RETURN 0;\nEND;\n"
        )
        self.assertEqual(errs, [])
        self.assertEqual(warns, [])

    def test_emu_driver_offline_helpers(self) -> None:
        raw = "// header\nEXPORT F()\nBEGIN\n  // inline comment\n  RETURN 1;\nEND;\n"
        self.assertEqual(
            compact_ppl_lines(raw),
            ["EXPORT F()", "BEGIN", "RETURN 1;", "END;"],
        )
        self.assertEqual(format_numeric_input("-1"), "0-1")
        self.assertEqual(format_numeric_input(" -2.5 "), "0-2.5")
        self.assertEqual(format_numeric_input("3"), "3")
        self.assertEqual(format_numeric_input("0"), "0")
        self.assertEqual(format_numeric_input(""), "")
        self.assertEqual(resolve_eval_out_path("_emu_out"), Path("_emu_out") / "home_eval.png")
        self.assertEqual(resolve_eval_out_path("_emu_out/x.png"), Path("_emu_out/x.png"))
        self.assertTrue(is_shift_active_pixel((0, 255, 255, 255)))
        self.assertFalse(is_shift_active_pixel((0, 60, 166, 255)))
        self.assertTrue(is_row_highlighted_pixel((173, 204, 255, 255)))
        self.assertFalse(is_row_highlighted_pixel((255, 255, 255, 255)))

        if Image is not None:
            img_ok = Image.new("RGBA", (676, 1556), (255, 255, 255, 255))
            self.assertFalse(has_error_icon(img_ok))

            img_err = Image.new("RGBA", (676, 1556), (255, 255, 255, 255))
            for y in range(280, 320):
                for x in range(180, 220):
                    img_err.putpixel((x, y), (190, 20, 20, 255))
            self.assertTrue(has_error_icon(img_err))

    def test_emu_driver_cli_parser(self) -> None:
        parser = build_arg_parser()
        args_load = parser.parse_args(["load", "foo.ppl", "--no-paste", "--no-fresh"])
        self.assertEqual(args_load.cmd, "load")
        self.assertTrue(args_load.no_paste)
        self.assertTrue(args_load.no_fresh)

        args_run = parser.parse_args(
            ["run", "MYPROG", "--menus", "4,1", "--confirm-input", "--no-capture-info"]
        )
        self.assertEqual(args_run.cmd, "run")
        self.assertEqual(args_run.menus, "4,1")
        self.assertTrue(args_run.confirm_input)
        self.assertTrue(args_run.no_capture_info)

        args_eval = parser.parse_args(["eval", "1+1", "--out", "_emu_out", "--json"])
        self.assertEqual(args_eval.cmd, "eval")
        self.assertEqual(args_eval.out, Path("_emu_out"))
        self.assertTrue(args_eval.json)

        args_load_json = parser.parse_args(["load", "foo.ppl", "--json"])
        self.assertTrue(args_load_json.json)
        args_run_json = parser.parse_args(["run", "MYPROG", "--json"])
        self.assertTrue(args_run_json.json)

        if Image is not None:
            import io

            lcd_png = screen_text.make_fixture_screen(
                title="Home",
                history=["ADD1(4)", "5"],
                softkeys=["Edit", "", "", "", "", "OK"],
            )
            lcd_img = Image.open(io.BytesIO(lcd_png))
            # Embed 2x-scaled 640x480 LCD into a 676x1556 emulator window inside LCD_CROP_TOP..BOTTOM
            scaled = lcd_img.resize((676, 565), getattr(getattr(Image, "Resampling", Image), "NEAREST"))
            canvas = Image.new("RGBA", (676, 1556), (255, 255, 255, 255))
            canvas.paste(scaled, (0, 115))
            ocr = extract_emu_lcd_text(canvas)
            self.assertEqual(ocr["history"], ["ADD1(4)", "5"])

        args_inst = parser.parse_args(["install", "demo.hpprgm", "--force"])
        self.assertEqual(args_inst.cmd, "install")
        self.assertEqual(args_inst.path, Path("demo.hpprgm"))
        self.assertTrue(args_inst.force)

        args_pull = parser.parse_args(["pull-mat", "M9", "-o", "out.hpmat"])
        self.assertEqual(args_pull.cmd, "pull-mat")
        self.assertEqual(args_pull.matrix, "M9")
        self.assertEqual(args_pull.out, Path("out.hpmat"))

    def test_emu_driver_mailbox_install_and_pull_mat(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            calc_dir = root / "Prime"
            src_prgm = root / "DEMO.hpprgm"
            src_prgm.write_bytes(b"hpprgm-bytes")
            dst_prgm = install_to_emulator(src_prgm, calc_dir, check_running=False)
            self.assertEqual(dst_prgm.read_bytes(), b"hpprgm-bytes")

            src_app = root / "MYAPP.hpappdir"
            src_app.mkdir()
            (src_app / "main.py").write_text("print(1)\n", encoding="utf-8")
            dst_app = install_to_emulator(src_app, calc_dir, check_running=False)
            self.assertTrue((dst_app / "main.py").is_file())

            (calc_dir / "M9.hpmat").write_bytes(b"hpmat-bytes")
            pulled = pull_matrix_from_emulator("9", root / "out" / "M9.hpmat", calc_dir)
            self.assertEqual(pulled.read_bytes(), b"hpmat-bytes")

            bad = root / "bad.txt"
            bad.write_text("nope", encoding="utf-8")
            with self.assertRaises(ValueError):
                install_to_emulator(bad, calc_dir, check_running=False)

    def test_emu_driver_purge_catalog_lookup_and_lcd_geometry(self) -> None:
        self.assertEqual(lcd_to_client(0, 0), (6, 140))
        self.assertEqual(lcd_to_client(160, 120), (326, 380))

        with tempfile.TemporaryDirectory() as tmp:
            calc_dir = Path(tmp) / "Prime"
            calc_dir.mkdir()
            first = calc_dir / "FLUSHALL.hpprgm"
            second = calc_dir / "BLACKJACK.hpprgm"
            first.write_bytes(b"first")
            second.write_bytes(b"second")
            os.utime(first, (1_700_000_000, 1_700_000_000))
            os.utime(second, (1_700_000_100, 1_700_000_100))

            self.assertEqual(list_emulator_programs(calc_dir), ["FLUSHALL", "BLACKJACK"])
            self.assertEqual(find_program_row_y(None, "FLUSHALL", calc_dir=calc_dir), 240)
            self.assertEqual(find_program_row_y(None, "BLACKJACK", calc_dir=calc_dir), 276)
            self.assertIsNone(find_program_row_y(None, "MISSING", calc_dir=calc_dir))

            self.assertTrue(purge_emulator_program("BLACKJACK", calc_dir))
            self.assertFalse(second.exists())
            self.assertFalse(purge_emulator_program("BLACKJACK", calc_dir))

        if Image is not None:
            full = Image.new("RGBA", (676, 1556), (16, 78, 44, 255))
            self.assertEqual(crop_lcd(full).size, (640, 480))

            # Red game banner/cards on dark green felt must not trigger has_error_icon
            for y in range(380, 420):
                for x in range(120, 300):
                    full.putpixel((x, y), (168, 34, 38, 255))
            self.assertFalse(has_error_icon(full))

            # Light blue-gray New Program modal vs white Program Editor
            dlg = Image.new("RGBA", (676, 1556), (236, 242, 248, 255))
            self.assertTrue(is_new_program_dialog(dlg))
            ed = Image.new("RGBA", (676, 1556), (255, 255, 255, 255))
            self.assertFalse(is_new_program_dialog(ed))


if __name__ == "__main__":
    unittest.main()
