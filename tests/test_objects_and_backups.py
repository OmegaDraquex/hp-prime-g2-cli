"""Offline tests for extended G2 object codecs, .hpappdir wire transfers, pre-overwrite backups, and full backup archives."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from click.testing import CliRunner

from hpprime import appdir, backup, numbers
from hpprime.cli import main
from hpprime.errors import EXIT_OK
from hpprime.files import (
    TYPE_APP,
    TYPE_LIST,
    TYPE_MATRIX,
    TYPE_NOTE,
    TYPE_PROGRAM,
    TYPE_SETTINGS,
    decode_f7_message,
    decode_matrix_object,
    decode_note_text,
    decode_ppl_source,
    decode_real_list,
    encode_app_object,
    encode_f7_object,
    encode_list_object,
    encode_matrix_object,
    encode_note_text,
    encode_ppl_program,
    encode_real_list,
    load_hpappdir_for_wire,
    parse_hpapp_body,
    write_hpappdir_from_wire,
)
from hpprime.protocol import DeviceInfo


class TestExtendedObjectsAndBackups(unittest.TestCase):
    def test_hpappdir_wire_and_list_matrix_note_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ppl = root / "MYAPP.ppl"
            ppl.write_text("EXPORT MYAPP()\nBEGIN\n  RETURN 1;\nEND;\n", encoding="utf-8")
            folder = Path(appdir.build("MYAPP", [], base=root, quiet=True, descriptor="blank"))
            appdir.put_ppl_program(folder, "MYAPP", ppl)

            wire_app = load_hpappdir_for_wire(folder)
            wire_msg = encode_app_object(wire_app, compress=True)
            decoded = decode_f7_message(wire_msg)
            self.assertTrue(decoded.crc_ok)
            self.assertEqual(decoded.file_type, TYPE_APP)
            self.assertEqual(decoded.name, "MYAPP")

            parsed = parse_hpapp_body(decoded.name, decoded.body)
            self.assertEqual(parsed.base_app, 0x14)
            self.assertEqual(parsed.base_app_name, "Blank")
            out_dir = write_hpappdir_from_wire(parsed, root / "pulled")
            self.assertTrue((out_dir / "MYAPP.hpapp").is_file())
            self.assertTrue((out_dir / "MYAPP.hpappprgm").is_file())

            # Path traversal names must be rejected
            for bad_name in ("../escape", "sub/dir", "..\\win", "..", "."):
                parsed_bad = parse_hpapp_body("MYAPP", decoded.body)
                parsed_bad.name = bad_name
                with self.assertRaises(ValueError):
                    write_hpappdir_from_wire(parsed_bad, root / "pulled")

        # Matrix 0x04
        hpmat = numbers.write_hpmat([[1.5, -2.25], [3.0, 4.0]])
        m_obj = decode_f7_message(encode_matrix_object("M1", hpmat, compress=False))
        self.assertTrue(m_obj.crc_ok)
        self.assertEqual(decode_matrix_object(m_obj), [[1.5, -2.25], [3.0, 4.0]])

        # List 0x03
        hplist = encode_real_list([10.0, 20.5, -3.0])
        l_obj = decode_f7_message(encode_list_object("L1", hplist, compress=False))
        self.assertTrue(l_obj.crc_ok)
        self.assertEqual(decode_real_list(l_obj.body), [10.0, 20.5, -3.0])

        # Note 0x05
        n_obj = decode_f7_message(encode_f7_object(TYPE_NOTE, "N1", encode_note_text("hello prime")))
        self.assertTrue(n_obj.crc_ok)
        self.assertEqual(decode_note_text(n_obj), "hello prime")

    def test_pre_overwrite_backup_and_send_verify(self) -> None:
        old_src = "EXPORT PROG()\nBEGIN\n  RETURN 1;\nEND;\n"
        new_src = "EXPORT PROG()\nBEGIN\n  RETURN 2;\nEND;\n"
        old_obj = decode_f7_message(encode_ppl_program("PROG", old_src, compress=False))
        new_obj = decode_f7_message(encode_ppl_program("PROG", new_src, compress=False))

        runner = CliRunner()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ppl = root / "PROG.ppl"
            ppl.write_text(new_src, encoding="utf-8")
            bdir = root / "backups"

            calc = MagicMock()
            calc.__enter__.return_value = calc
            calc.__exit__.return_value = None
            calc.list_objects.side_effect = [[old_obj], [new_obj]]

            with patch("hpprime.cli.HPPrimeG2", return_value=calc):
                res = runner.invoke(
                    main,
                    ["send", str(ppl), "--verify", "--backup-dir", str(bdir), "--json"],
                )
            self.assertEqual(res.exit_code, EXIT_OK, res.stderr)
            payload = json.loads(res.stdout)
            self.assertTrue(payload["ok"])
            self.assertTrue(payload["verified"])
            bpath = Path(payload["backup_path"])
            self.assertTrue(bpath.is_file())
            self.assertEqual(bpath.read_text(encoding="utf-8"), old_src)

            # --no-backup skips initial backup pull
            calc2 = MagicMock()
            calc2.__enter__.return_value = calc2
            calc2.__exit__.return_value = None
            calc2.list_objects.return_value = [new_obj]
            with patch("hpprime.cli.HPPrimeG2", return_value=calc2):
                res2 = runner.invoke(
                    main,
                    ["send", str(ppl), "--no-backup", "--json"],
                )
            self.assertEqual(res2.exit_code, EXIT_OK)
            self.assertIsNone(json.loads(res2.stdout)["backup_path"])
            calc2.list_objects.assert_not_called()

    def test_full_backup_archive_and_restore_cli(self) -> None:
        prog_obj = decode_f7_message(encode_ppl_program("P1", "EXPORT P1() BEGIN RETURN 5; END;", compress=False))
        mat_obj = decode_f7_message(encode_matrix_object("M1", numbers.write_hpmat([[2.0, 3.0]]), compress=False))
        settings_obj = decode_f7_message(encode_f7_object(TYPE_SETTINGS, "calc.settings", b"\x01\x02", compress=False))
        dev_info = DeviceInfo(3, "TESTG2", "V2.060.650", "SN001", 15751)

        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "g2_backup.zip"
            manifest = backup.write_backup_archive(
                [prog_obj, mat_obj, settings_obj],
                archive,
                device_info=dev_info,
                include_settings=False,
            )
            self.assertEqual(manifest["object_count"], 2)
            read_manifest, restored = backup.read_backup_archive(archive)
            self.assertEqual(read_manifest["object_count"], 2)
            self.assertEqual(decode_ppl_source(restored[0]), "EXPORT P1() BEGIN RETURN 5; END;")
            self.assertEqual(decode_matrix_object(restored[1]), [[2.0, 3.0]])

            runner = CliRunner()
            calc = MagicMock()
            calc.__enter__.return_value = calc
            calc.__exit__.return_value = None
            calc.connect.return_value = dev_info
            calc.list_objects.return_value = [prog_obj, mat_obj]

            with patch("hpprime.cli.HPPrimeG2", return_value=calc):
                r_bak = runner.invoke(main, ["backup", "-o", str(archive), "--json"])
                self.assertEqual(r_bak.exit_code, EXIT_OK)
                self.assertEqual(json.loads(r_bak.stdout)["object_count"], 2)

                r_dry = runner.invoke(main, ["restore", str(archive), "--dry-run", "--json"])
                self.assertEqual(r_dry.exit_code, EXIT_OK)
                self.assertTrue(json.loads(r_dry.stdout)["dry_run"])
                calc.send_object.assert_not_called()

                r_res = runner.invoke(main, ["restore", str(archive), "--json"])
                self.assertEqual(r_res.exit_code, EXIT_OK)
                self.assertEqual(calc.send_object.call_count, 2)


if __name__ == "__main__":
    unittest.main()
