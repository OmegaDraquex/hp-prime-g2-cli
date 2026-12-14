"""Offline unit tests for --json stdout/stderr stream separation, ANSI suppression, exit codes, and update-mode USB detection."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from click.testing import CliRunner

from hpprime import doctor, eval_usb, numbers, screen_text
from hpprime.cli import main
from hpprime.errors import EXIT_ERROR, EXIT_LINT, EXIT_OK, EXIT_USB, USBDeviceNotFoundError, USBUpdateModeError
from hpprime.files import TYPE_PROGRAM, decode_f7_message, encode_ppl_program
import hpprime.protocol as protocol_mod
from hpprime.protocol import DeviceInfo, HPPrimeG2


def _make_fake_calc(objects=None) -> MagicMock:
    calc = MagicMock()
    calc.__enter__.return_value = calc
    calc.__exit__.return_value = None
    calc.get_info.return_value = DeviceInfo(
        protocol_version=3,
        device_id="TESTG2",
        firmware_version="V2.060.650",
        serial_number="SN123456",
        build_number=15751,
    )
    calc.connect.return_value = calc.get_info.return_value
    calc.list_objects.return_value = list(objects or [])
    return calc


class TestCLIJsonAndExitCodes(unittest.TestCase):
    def test_lint_run_doctor_json_and_exit_codes(self) -> None:
        runner = CliRunner()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ok_ppl = root / "ok.ppl"
            ok_ppl.write_text("EXPORT ADD1(x)\nBEGIN\n  RETURN x + 1;\nEND;\n", encoding="utf-8")
            bad_ppl = root / "bad.ppl"
            bad_ppl.write_text("EXPORT BAD()\nBEGIN\n  IF 1 THEN PRINT(1); ENDIF;\nEND;\n", encoding="utf-8")

            r_lint = runner.invoke(main, ["lint", str(ok_ppl), "--json"])
            self.assertEqual(r_lint.exit_code, EXIT_OK, r_lint.stderr)
            self.assertNotIn("\x1b[", r_lint.stdout)
            data_ok = json.loads(r_lint.stdout)
            self.assertTrue(data_ok["ok"])
            self.assertEqual(data_ok["total_errors"], 0)

            r_lint_err = runner.invoke(main, ["lint", str(bad_ppl), "--json"])
            self.assertEqual(r_lint_err.exit_code, EXIT_LINT)
            data_bad = json.loads(r_lint_err.stdout)
            self.assertFalse(data_bad["ok"])
            self.assertGreater(data_bad["total_errors"], 0)

            r_run = runner.invoke(main, ["run", str(ok_ppl), "--call", "ADD1(4)", "--json"])
            self.assertEqual(r_run.exit_code, EXIT_OK)
            data_run = json.loads(r_run.stdout)
            self.assertTrue(data_run["ok"])
            self.assertTrue(data_run["bcd"])
            self.assertEqual(data_run["results"][0]["value"], 5.0)

            r_run_err = runner.invoke(main, ["run", str(ok_ppl), "--call", "1/0", "--json"])
            self.assertEqual(r_run_err.exit_code, EXIT_ERROR)
            self.assertFalse(json.loads(r_run_err.stdout)["ok"])

            r_send_lint = runner.invoke(main, ["send", str(bad_ppl), "--lint", "--json"])
            self.assertEqual(r_send_lint.exit_code, EXIT_LINT)
            d_send_lint = json.loads(r_send_lint.stdout)
            self.assertFalse(d_send_lint["ok"])
            self.assertEqual(d_send_lint["error_type"], "lint_error")

            # Unified check command
            r_chk_ok = runner.invoke(main, ["check", str(ok_ppl), "--call", "ADD1(4)", "--json"])
            self.assertEqual(r_chk_ok.exit_code, EXIT_OK, r_chk_ok.stderr)
            d_chk_ok = json.loads(r_chk_ok.stdout)
            self.assertTrue(d_chk_ok["ok"])
            self.assertEqual(d_chk_ok["results"][0]["value"], 5.0)

            r_chk_bad = runner.invoke(main, ["check", str(bad_ppl), "--call", "ADD1(4)", "--json"])
            self.assertEqual(r_chk_bad.exit_code, EXIT_LINT)
            d_chk_bad = json.loads(r_chk_bad.stdout)
            self.assertFalse(d_chk_bad["ok"])
            self.assertGreater(d_chk_bad["total_errors"], 0)
            self.assertEqual(d_chk_bad["results"], [])

            r_chk_rt = runner.invoke(main, ["check", str(ok_ppl), "--call", "1/0", "--json"])
            self.assertEqual(r_chk_rt.exit_code, EXIT_ERROR)
            self.assertFalse(json.loads(r_chk_rt.stdout)["ok"])

            # lint omits warning strings when errors > 0 unless --all-warnings is passed
            warn_and_err = root / "warn_err.ppl"
            warn_and_err.write_text(
                "EXPORT M0 := [[1]];\nEXPORT BAD()\nBEGIN\n  IF 1 THEN PRINT(1); ENDIF;\nEND;\n",
                encoding="utf-8",
            )
            r_lint_compact = runner.invoke(main, ["lint", str(warn_and_err), "--json"])
            self.assertEqual(r_lint_compact.exit_code, EXIT_LINT)
            d_compact = json.loads(r_lint_compact.stdout)
            self.assertGreater(d_compact["total_warnings"], 0)
            self.assertEqual(d_compact["files"][0]["warnings"], [])

            r_lint_all = runner.invoke(main, ["lint", str(warn_and_err), "--all-warnings", "--json"])
            self.assertEqual(r_lint_all.exit_code, EXIT_LINT)
            self.assertGreater(len(json.loads(r_lint_all.stdout)["files"][0]["warnings"]), 0)

    def test_usb_exit_code_3_and_update_mode_detection(self) -> None:
        runner = CliRunner()
        fake_hid_update = MagicMock()
        fake_hid_update.enumerate.side_effect = lambda vid, pid: (
            [{"path": b"fake-update"}] if pid == HPPrimeG2.PID_UPDATE else []
        )
        with patch.object(protocol_mod, "hid", fake_hid_update), patch.dict("sys.modules", {"hid": fake_hid_update}):
            with self.assertRaises(USBUpdateModeError):
                HPPrimeG2().open()

            r_info = runner.invoke(main, ["info", "--json"])
            self.assertEqual(r_info.exit_code, EXIT_USB)
            payload = json.loads(r_info.stdout)
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["error_type"], "usb_update_mode")
            self.assertEqual(payload["exit_code"], EXIT_USB)

            r_doc_json = runner.invoke(main, ["doctor", "--json"])
            self.assertEqual(r_doc_json.exit_code, EXIT_OK)
            doc_data = json.loads(r_doc_json.stdout)
            self.assertEqual(doc_data["usb_mode"], "update")
            self.assertTrue(
                any("0x2541" in c["detail"] for c in doc_data["checks"] if c["name"] == "HP Prime G2 USB")
            )

            r_doc_txt = runner.invoke(main, ["doctor"])
            self.assertEqual(r_doc_txt.exit_code, EXIT_OK)
            self.assertIn("0x2541", r_doc_txt.stdout)

        fake_hid_none = MagicMock()
        fake_hid_none.enumerate.return_value = []
        with patch.object(protocol_mod, "hid", fake_hid_none), patch.dict("sys.modules", {"hid": fake_hid_none}):
            with self.assertRaises(USBDeviceNotFoundError):
                HPPrimeG2().open()
            r_list_missing = runner.invoke(main, ["list", "--json"])
            self.assertEqual(r_list_missing.exit_code, EXIT_USB)
            self.assertEqual(json.loads(r_list_missing.stdout)["error_type"], "usb_not_found")

    def test_mocked_usb_commands_json(self) -> None:
        runner = CliRunner()
        demo_src = "EXPORT DEMO()\nBEGIN\n  RETURN 7;\nEND;\n"
        obj = decode_f7_message(encode_ppl_program("DEMO", demo_src, compress=False))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ppl = root / "DEMO.ppl"
            ppl.write_text(demo_src, encoding="utf-8")
            mat_p = root / "M9.hpmat"
            mat_p.write_bytes(numbers.write_hpmat([[1.0, 7.0]]))

            calc = _make_fake_calc(objects=[obj])
            with patch("hpprime.cli.HPPrimeG2", return_value=calc):
                r_info = runner.invoke(main, ["info", "--json"])
                self.assertEqual(r_info.exit_code, EXIT_OK)
                self.assertEqual(json.loads(r_info.stdout)["firmware_version"], "V2.060.650")

                r_list = runner.invoke(main, ["list", "--json"])
                self.assertEqual(r_list.exit_code, EXIT_OK)
                self.assertEqual(json.loads(r_list.stdout)["objects"][0]["name"], "DEMO")

                r_pull = runner.invoke(main, ["pull", "DEMO", "--json"])
                self.assertEqual(r_pull.exit_code, EXIT_OK)
                self.assertIn("RETURN 7", json.loads(r_pull.stdout)["source"])

                r_del = runner.invoke(main, ["delete", "DEMO", "--json"])
                self.assertEqual(r_del.exit_code, EXIT_OK)
                self.assertEqual(json.loads(r_del.stdout)["deleted"], ["DEMO"])

                r_cmp = runner.invoke(
                    main,
                    ["compare", str(ppl), "--call", "DEMO()", "--mat-file", str(mat_p), "--json"],
                )
                self.assertEqual(r_cmp.exit_code, EXIT_OK)
                self.assertTrue(json.loads(r_cmp.stdout)["ok"])

            with patch("hpprime.cli.HPPrimeG2", return_value=calc), patch(
                "hpprime.eval_usb.eval_on_device",
                return_value=eval_usb.EvalResult(
                    ok=True,
                    expr="1+2",
                    type_code=1,
                    type_name="integer",
                    value=3,
                    raw_text="3",
                    nonce=111111,
                ),
            ):
                r_eval = runner.invoke(main, ["eval", "1+2", "--json"])
                self.assertEqual(r_eval.exit_code, EXIT_OK)
                self.assertEqual(json.loads(r_eval.stdout)["value"], 3)

                r_send_eval = runner.invoke(
                    main, ["send", str(ppl), "--lint", "--verify", "--no-backup", "--eval", "DEMO()", "--json"]
                )
                self.assertEqual(r_send_eval.exit_code, EXIT_OK)
                d_send_eval = json.loads(r_send_eval.stdout)
                self.assertTrue(d_send_eval["ok"])
                self.assertTrue(d_send_eval["verified"])
                self.assertEqual(d_send_eval["eval"]["value"], 3)

            with patch("hpprime.cli.HPPrimeG2", return_value=calc), patch(
                "hpprime.eval_usb.eval_on_device",
                side_effect=eval_usb.EvalTimeoutError(
                    "Timed out",
                    screen_text={"syntax_error": {"line": 2}},
                ),
            ):
                r_eval_to = runner.invoke(main, ["eval", "BAD(", "--json"])
                self.assertEqual(r_eval_to.exit_code, EXIT_ERROR)
                d_to = json.loads(r_eval_to.stdout)
                self.assertEqual(d_to["error_type"], "eval_timeout")
                self.assertEqual(d_to["screen_text"]["syntax_error"]["line"], 2)


if __name__ == "__main__":
    unittest.main()
