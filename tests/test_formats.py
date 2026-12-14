"""Offline unit tests for .hpprgm, .hpmat, BCD numbers, and .hpappdir support."""

from __future__ import annotations

from pathlib import Path
import struct
import tempfile
import unittest

from hpprime import appdir, hpprgm, numbers


class TestHpprgm(unittest.TestCase):
    def test_default_template_roundtrip_and_wrapper_trap(self) -> None:
        tpl = hpprgm.default_template_bytes()
        orig_src, _lens, start, _end = hpprgm.read(tpl)
        self.assertFalse(hpprgm.has_compiled_block(tpl, start))
        self.assertTrue(len(orig_src) > 0)

        for target_src in (
            "EXPORT DEMO()\nBEGIN\n  RETURN 42;\nEND;",
            # Wrapper-trap length boundary (length mod 65536 lands in printable ASCII)
            "// " + ("A" * 32734),
            "EXPORT SPANISH()\nBEGIN\n  RETURN \"ca\u00f1\u00f3n\";\nEND;",
        ):
            with self.subTest(chars=len(target_src)):
                built = hpprgm.write(tpl, target_src)
                got_src, _, got_start, _ = hpprgm.read(built)
                self.assertEqual(got_src, target_src)
                self.assertEqual(got_start, hpprgm.HEADER_END)
                self.assertEqual(hpprgm.write(built, got_src), built)

    def test_normalize_source_and_errors(self) -> None:
        self.assertEqual(hpprgm.normalize_source("\ufeffa\r\nb\r\n"), "a\nb")
        with self.assertRaises(hpprgm.UnexpectedFormat):
            hpprgm.read(b"NOT_HPPRGM")


class TestNumbersAndHpmat(unittest.TestCase):
    def test_bcd_encode_decode_roundtrip(self) -> None:
        samples = [0.0, 1.0, -76.0, 0.0006, 123456.789012, -1e-12, 9.87654321098e45]
        for val in samples:
            with self.subTest(val=val):
                raw = numbers.encode(val)
                self.assertEqual(len(raw), 8)
                decoded = numbers.decode(raw)
                self.assertAlmostEqual(decoded, val, places=10)

        # Known doc vectors
        self.assertEqual(numbers.decode(struct.pack("<Q", 0x9760000000000001)), -76.0)
        self.assertEqual(numbers.decode(struct.pack("<Q", 0x0600000000000FFC)), 0.0006)

        # Infinities: sign nibble 6 (+inf) and 2 (-inf), exp 499, twelve 9s
        pos_inf = (6 << 60) | (int("9" * 12, 16) << 12) | 499
        neg_inf = (2 << 60) | (int("9" * 12, 16) << 12) | 499
        self.assertEqual(numbers.decode(struct.pack("<Q", pos_inf)), float("inf"))
        self.assertEqual(numbers.decode(struct.pack("<Q", neg_inf)), float("-inf"))

        with self.assertRaises(numbers.UnexpectedFormat):
            numbers.encode(float("nan"))

    def test_hpmat_roundtrip_and_rank1_vector(self) -> None:
        mat = [[1.5, -2.25], [3.0, 0.0]]
        raw = numbers.write_hpmat(mat)
        self.assertEqual(numbers.read_hpmat(raw), mat)

        # Rank-1 vector with 3 elements
        vec_raw = struct.pack("<HHIII", 1, 0x8014, 1, 1, 3) + b"".join(
            numbers.encode(v) for v in (10.0, 20.0, 30.0)
        )
        self.assertEqual(numbers.read_hpmat(vec_raw), [[10.0, 20.0, 30.0]])

        with self.assertRaises(numbers.UnexpectedFormat):
            numbers.write_hpmat([])
        with self.assertRaises(numbers.UnexpectedFormat):
            numbers.read_hpmat(struct.pack("<HHIII", 1, 0x8094, 2, 1, 1) + b"\x00" * 16)

    def test_compiled_block_symbols(self) -> None:
        tpl = hpprgm.default_template_bytes()
        src_start = hpprgm.read(tpl)[2]
        entry = numbers.symbol_entry("M_TEST", [[1.0, 2.0], [3.0, 4.0]])
        # Build a synthetic .hpprgm with a symbol entry spliced before the source record
        head = tpl[: hpprgm.HEADER_END - 8]
        #Wait: symbol_entry sits before source record header (start - 8); place after offset 56
        block = b"\x00" * (56 - 12) + entry
        body = tpl[:12] + block + tpl[src_start - 8 :]
        syms = numbers.symbols(body, first=56, end=56 + len(entry))
        self.assertEqual(len(syms), 1)
        self.assertEqual(syms[0].name, "M_TEST")
        self.assertEqual(syms[0].kind, "matrix")
        self.assertEqual(syms[0].value, [[1.0, 2.0], [3.0, 4.0]])


class TestAppdir(unittest.TestCase):
    def test_python_and_ppl_app_build_and_check(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            main_py = root / "main.py"
            main_py.write_text("import math\nimport json\nprint(math.pi)\n", encoding="utf-8")

            folder = appdir.build("MYPY", [main_py], base=root, quiet=True)
            self.assertEqual(appdir.check(folder, [main_py]), [])
            self.assertFalse(appdir.is_ppl_app(folder))

            # MicroPython import & MOUSE checks
            self.assertEqual(appdir.check_imports([main_py], []), [(main_py, "json")])
            self.assertEqual(appdir.check_imports([main_py], ["json"]), [])

            mouse_py = root / "mouse_bad.py"
            mouse_py.write_text("x = hpprime.eval('MOUSE()')\n", encoding="utf-8")
            self.assertEqual(appdir.check_mouse([mouse_py]), [(mouse_py, 1)])

            # Simulate calculator rewriting .hpapp startup view
            hpapp_file = Path(folder) / "MYPY.hpapp"
            hpapp_file.write_bytes(hpapp_file.read_bytes()[:-1] + b"\x03")
            issues = appdir.check(folder, [main_py])
            self.assertEqual(len(issues), 1)
            self.assertIn("rewrote", issues[0][1])

            # PPL app build + check
            ppl_src = root / "myapp.ppl"
            ppl_src.write_text("EXPORT MYPPL()\nBEGIN\n  RETURN 7;\nEND;\n", encoding="utf-8")
            ppl_folder = appdir.build("MYPPL", [], base=root, quiet=True, descriptor="blank")
            appdir.put_ppl_program(ppl_folder, "MYPPL", ppl_src)
            self.assertTrue(appdir.is_ppl_app(ppl_folder))
            self.assertEqual(appdir.check(ppl_folder, [], ppl_source=ppl_src), [])


if __name__ == "__main__":
    unittest.main()
