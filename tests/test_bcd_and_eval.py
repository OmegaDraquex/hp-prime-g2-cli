"""Offline tests for 12-digit BCD parity, Pratt-parser edge cases, and closed-loop USB eval."""

from __future__ import annotations

from decimal import Decimal
import unittest
from unittest.mock import MagicMock

from hpprime import eval_usb, interp, lint, numbers, screen_text
from hpprime.files import TYPE_MATRIX, decode_f7_message, encode_f7_object


class TestBCDAndParserParity(unittest.TestCase):
    def test_12_digit_bcd_arithmetic_and_round(self) -> None:
        m = interp.Machine(bcd=True)
        self.assertEqual(interp.evaluate_expression(m, "0.1 + 0.2"), 0.3)
        self.assertEqual(interp.evaluate_expression(m, "(1 / 3) * 3"), 0.999999999999)
        self.assertEqual(interp.evaluate_expression(m, "1e12 + 1"), 1e12)
        self.assertEqual(interp.evaluate_expression(m, "ROUND(0.145, 2)"), 0.15)
        self.assertEqual(interp.evaluate_expression(m, "ROUND(-2.5, 0)"), -3.0)
        self.assertEqual(interp.evaluate_expression(m, "ROUND(1250, -2)"), 1300.0)

        # +/- 499 exponent bounds
        big = interp.evaluate_expression(m, "1e400 * 1e50")
        self.assertIsInstance(big, Decimal)
        self.assertEqual(big, Decimal("1E+450"))
        self.assertEqual(interp.evaluate_expression(m, "1e-499 / 10"), 0.0)
        with self.assertRaises(interp.PPLError):
            interp.evaluate_expression(m, "1e400 * 1e200")

        # --no-bcd falls back to IEEE binary float
        m_ieee = interp.Machine(bcd=False)
        self.assertNotEqual(interp.evaluate_expression(m_ieee, "0.1 + 0.2"), 0.3)

    def test_pratt_precedence_and_unicode_operators(self) -> None:
        m = interp.Machine(bcd=True)
        self.assertEqual(interp.evaluate_expression(m, "-2^2"), -4.0)
        self.assertEqual(interp.evaluate_expression(m, "2^-3"), 0.125)
        self.assertEqual(interp.evaluate_expression(m, "2^3^2"), 512.0)
        self.assertEqual(interp.evaluate_expression(m, "5!"), 120.0)
        self.assertEqual(interp.evaluate_expression(m, "-3!"), -6.0)
        self.assertEqual(interp.evaluate_expression(m, "2^3!"), 64.0)
        self.assertEqual(interp.evaluate_expression(m, "4\u00b2"), 16.0)
        self.assertEqual(interp.evaluate_expression(m, "2\u00b3"), 8.0)
        self.assertEqual(interp.evaluate_expression(m, "\u221a9"), 3.0)
        self.assertEqual(interp.evaluate_expression(m, "17 DIV 5"), 3.0)
        self.assertEqual(interp.evaluate_expression(m, "(1 XOR 0) + (1 XOR 1)"), 1.0)
        self.assertEqual(interp.evaluate_expression(m, "5 \u2260 4"), 1.0)
        self.assertEqual(interp.evaluate_expression(m, "3 \u2264 3"), 1.0)
        self.assertEqual(interp.evaluate_expression(m, "4 \u2265 5"), 0.0)
        self.assertEqual(interp.evaluate_expression(m, "10 \u2212 3"), 7.0)


class TestClosedLoopUSBEval(unittest.TestCase):
    def test_wrapper_lint_clean_and_typed_decoding(self) -> None:
        src = eval_usb.build_eval_wrapper("1+2", nonce=654321)
        errs, warns = lint.validate_ppl(src)
        self.assertEqual(errs, [])
        self.assertEqual(warns, [])

        def encode_row(ok: int, tcode: int, text: str, nonce: int = 654321) -> list[list[float]]:
            return [[float(nonce), float(ok), float(tcode)] + [float(ord(c)) for c in text]]

        r_real = eval_usb.decode_eval_matrix(encode_row(1, 0, "\u22123.5"), expected_nonce=654321)
        assert r_real is not None
        self.assertTrue(r_real.ok)
        self.assertEqual((r_real.type_name, r_real.value), ("real", -3.5))

        r_str = eval_usb.decode_eval_matrix(encode_row(1, 2, "hello"), expected_nonce=654321)
        assert r_str is not None
        self.assertEqual((r_str.type_name, r_str.value), ("string", "hello"))

        r_cplx = eval_usb.decode_eval_matrix(encode_row(1, 3, "(1,\u22122)"), expected_nonce=654321)
        assert r_cplx is not None
        self.assertEqual((r_cplx.type_name, r_cplx.value), ("complex", {"real": 1.0, "imag": -2.0}))

        r_list = eval_usb.decode_eval_matrix(encode_row(1, 6, "{1,2,3}"), expected_nonce=654321)
        assert r_list is not None
        self.assertEqual((r_list.type_name, r_list.value), ("list", [1.0, 2.0, 3.0]))

        r_mat = eval_usb.decode_eval_matrix(encode_row(1, 4, "[[1,2],[3,4]]"), expected_nonce=654321)
        assert r_mat is not None
        self.assertEqual((r_mat.type_name, r_mat.value), ("matrix", [[1.0, 2.0], [3.0, 4.0]]))

        r_err = eval_usb.decode_eval_matrix(encode_row(0, 5, "Runtime Error"), expected_nonce=654321)
        assert r_err is not None
        self.assertFalse(r_err.ok)
        self.assertEqual(r_err.type_name, "error")

        # Nonce mismatch returns None
        self.assertIsNone(eval_usb.decode_eval_matrix(encode_row(1, 0, "1"), expected_nonce=999999))

    def test_eval_on_device_restores_prior_matrix_and_cleans_wrapper(self) -> None:
        nonce = 246810
        prior_mat_bytes = numbers.write_hpmat([[99.0]])
        prior_mat_obj = decode_f7_message(encode_f7_object(TYPE_MATRIX, "M9", prior_mat_bytes, compress=False))

        text = "{10,20}"
        eval_mat_bytes = numbers.write_hpmat(
            [[float(nonce), 1.0, 6.0] + [float(ord(c)) for c in text]]
        )
        eval_mat_obj = decode_f7_message(encode_f7_object(TYPE_MATRIX, "M9", eval_mat_bytes, compress=False))

        calc = MagicMock()
        calc.list_objects.side_effect = [
            [prior_mat_obj],  # initial snapshot
            [eval_mat_obj],   # poll result
        ]

        res = eval_usb.eval_on_device(calc, "{10,20}", mat=9, nonce=nonce, poll_interval=0.0)
        self.assertTrue(res.ok)
        self.assertEqual(res.type_name, "list")
        self.assertEqual(res.value, [10.0, 20.0])

        calc.send_ppl.assert_called_once()
        calc.press_keys.assert_called_once_with(["esc", "home"])
        calc.type_text.assert_called_once_with("HPQEVAL", press_enter=True)
        calc.delete_ppl.assert_called_once_with("HPQEVAL")
        calc.send_object.assert_called_once_with(TYPE_MATRIX, "M9", prior_mat_bytes)

    def test_eval_polls_without_repeated_connect_and_captures_ocr_on_timeout(self) -> None:
        nonce = 135790
        eval_mat_bytes = numbers.write_hpmat([[float(nonce), 1.0, 1.0, float(ord("7"))]])
        eval_mat_obj = decode_f7_message(encode_f7_object(TYPE_MATRIX, "M9", eval_mat_bytes, compress=False))

        calc = MagicMock()
        calc.list_objects.side_effect = [
            [],  # initial
            [],  # poll 1 (missing)
            [],  # poll 2 (missing)
            [eval_mat_obj],  # poll 3 (ready)
        ]
        res = eval_usb.eval_on_device(calc, "3+4", mat=9, nonce=nonce, poll_interval=0.0, timeout_s=2.0)
        self.assertEqual(res.value, 7)
        # connect called for: initial, once after type_text, once in finally (NOT once per poll)
        self.assertEqual(calc.connect.call_count, 3)

        # Timeout captures LCD OCR into EvalTimeoutError.screen_text
        err_png = screen_text.make_fixture_screen(
            title="Home",
            dialog_title="Error",
            dialog_lines=["Syntax Error"],
            softkeys=["", "", "", "", "", "OK"],
        )
        calc_to = MagicMock()
        calc_to.list_objects.return_value = []
        calc_to.capture_screen_png.return_value = (320, 240, err_png)
        with self.assertRaises(eval_usb.EvalTimeoutError) as ctx:
            eval_usb.eval_on_device(calc_to, "BAD(", mat=9, nonce=nonce, poll_interval=0.0, timeout_s=0.01)
        self.assertIsNotNone(ctx.exception.screen_text)
        assert ctx.exception.screen_text is not None
        self.assertIsNotNone(ctx.exception.screen_text["syntax_error"])


if __name__ == "__main__":
    unittest.main()
