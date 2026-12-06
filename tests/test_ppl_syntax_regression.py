"""Offline regression tests for the HP PPL linter, AST parser, and emu_driver helpers."""

from __future__ import annotations

from pathlib import Path
import unittest

try:
    from PIL import Image
except ImportError:  # pragma: no cover - optional [emu] extra
    Image = None

from tools.emu_driver import (
    build_arg_parser,
    compact_ppl_lines,
    format_numeric_input,
    has_error_icon,
    is_row_highlighted_pixel,
    is_shift_active_pixel,
    resolve_eval_out_path,
)
from tools.test_ppl_syntax import Parser, lex, validate_ppl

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
                funcs, _ = Parser(lex(src), ppl_file.name).program()
                self.assertGreaterEqual(len(funcs), 1)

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
        funcs, _ = Parser(lex(src), "casdemo.ppl").program()
        self.assertIn("ParseCAS", funcs)
        self.assertIn("CASDEMO", funcs)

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

        args_eval = parser.parse_args(["eval", "1+1", "--out", "_emu_out"])
        self.assertEqual(args_eval.cmd, "eval")
        self.assertEqual(args_eval.out, Path("_emu_out"))


if __name__ == "__main__":
    unittest.main()
