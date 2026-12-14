"""Offline unit tests for the PC-side PPL interpreter and compare module."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from hpprime import compare, hpprgm, interp, numbers


class TestPPLInterpreter(unittest.TestCase):
    def test_arithmetic_precedence_and_control_flow(self) -> None:
        src = """
EXPORT DATA := [[1, 2], [3, 4]];

EXPORT MATH_OPS(n)
BEGIN
  LOCAL s := 0, i, r;
  FOR i FROM 1 TO n DO
    s := s + i^2;
  END;
  r := 2^3 MOD 5;
  RETURN {s, r, (-9) MOD 4, 3 NTHROOT (-8), 2^3 NTHROOT 8};
END;
"""
        m = interp.Machine()
        m.load(src)
        res = m.call("MATH_OPS", 4)
        self.assertEqual(res, [30.0, 3.0, 3.0, -2.0, 4.0])

    def test_strings_lists_matrices_and_1_based_indexing(self) -> None:
        src = """
EXPORT SEQ_TEST()
BEGIN
  LOCAL L := {10, 20, 30};
  LOCAL S := "abc";
  LOCAL M := MAKEMAT(I * 10 + J, 2, 2);
  L(0) := 40;
  RETURN {L(0), L(1), MID("abcdef", 2, 3), LEFT("abcdef", 0), RIGHT("abcdef", 0), S(2), M(2,1), DET(IDENMAT(3))};
END;
"""
        m = interp.Machine()
        m.load(src)
        self.assertEqual(
            m.call("SEQ_TEST"),
            [40.0, 10.0, "bcd", "abcdef", "abcdef", 98.0, 21.0, 1.0],
        )

    def test_block_scoped_local_and_iferr(self) -> None:
        ok_src = """
EXPORT SCOPED(flag)
BEGIN
  LOCAL x := 10;
  IF flag THEN
    LOCAL x := 99;
    RETURN x;
  END;
  RETURN x;
END;

EXPORT TRY_DIV(a, b)
BEGIN
  LOCAL out := -1;
  IFERR out := a / b; THEN
    out := -999;
  END;
  RETURN out;
END;
"""
        m = interp.Machine()
        m.load(ok_src)
        self.assertEqual(m.call("SCOPED", 1), 99.0)
        self.assertEqual(m.call("SCOPED", 0), 10.0)
        self.assertEqual(m.call("TRY_DIV", 10, 2), 5.0)
        self.assertEqual(m.call("TRY_DIV", 10, 0), -999.0)

        bad_scope = """
EXPORT BAD()
BEGIN
  IF 1 THEN
    LOCAL z := 3;
  END;
  RETURN z;
END;
"""
        with self.assertRaises(interp.PPLError):
            interp.Machine().load(bad_scope)

    def test_load_hpprgm_and_unsupported_vs_error(self) -> None:
        src = "EXPORT F(x)\nBEGIN\n  PRINT(x);\n  RETURN x + 1;\nEND;"
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "F.hpprgm"
            p.write_bytes(hpprgm.write(hpprgm.default_template_bytes(), src))
            m = interp.Machine()
            m.load_file(p)
            self.assertEqual(m.call("F", 5), 6.0)
            self.assertEqual(m.io, [("PRINT", [5.0])])

        m2 = interp.Machine()
        with self.assertRaises(interp.Unsupported):
            interp.evaluate_expression(m2, "SIN(1)")
        with self.assertRaises(interp.PPLError):
            interp.evaluate_expression(m2, 'EXPR("")')


class TestCompare(unittest.TestCase):
    def test_harness_and_verdicts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ppl = root / "lib.ppl"
            ppl.write_text("EXPORT SQ(x)\nBEGIN\n  RETURN x * x;\nEND;\n", encoding="utf-8")
            calls = ["SQ(3)", "SQ(-4)", 'EXPR("")']
            src = compare.program_source([ppl], calls, mat=9)
            self.assertIn("EXPORT HPKCMP()", src)
            self.assertIn("M9 := MAKEMAT(0,3,2);", src)

            mat_path = root / "M9.hpmat"
            mat_path.write_bytes(
                numbers.write_hpmat([[1.0, 9.0], [1.0, 16.0], [0.0, 0.0]])
            )
            pc = compare.here([ppl], calls)
            calc = compare.read_mat_results(mat_path, calls, mat=9)
            rows = compare.verdicts(pc, calc)
            text, bad = compare.format_report(rows)
            self.assertEqual(bad, 0)
            self.assertIn("all agreeing", text)

            # Induce a numeric discrepancy
            mat_path.write_bytes(
                numbers.write_hpmat([[1.0, 10.0], [1.0, 16.0], [0.0, 0.0]])
            )
            rows_bad = compare.verdicts(pc, compare.read_mat_results(mat_path, calls, mat=9))
            text_bad, bad_count = compare.format_report(rows_bad)
            self.assertEqual(bad_count, 1)
            self.assertIn("DIFFERENT", text_bad)


if __name__ == "__main__":
    unittest.main()
