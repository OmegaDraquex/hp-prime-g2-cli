"""Offline mocked tests for USB remote control (screen, press, type) and Click CLI."""

from __future__ import annotations

from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
import zlib

from click.testing import CliRunner

from hpprime import doctor, hpprgm, numbers, remote
from hpprime.cli import main
from hpprime.protocol import HPPrimeG2


def _make_g2_16bit_grey_png(width: int, height: int, words_rgb555: list[int]) -> bytes:
    """Build a synthetic 16-bit depth-16 greyscale PNG like G2 ``0xFC 0x08`` emits."""

    def chunk(kind: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body))
            + kind
            + body
            + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)
        )

    rows = []
    for y in range(height):
        row = bytearray([0])  # PNG filter type 0
        for x in range(width):
            w = words_rgb555[y * width + x]
            row.extend((w & 0xFF, (w >> 8) & 0xFF))
        rows.append(bytes(row))
    raw = b"".join(rows)
    return (
        remote.PNG_SIG
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 16, 0, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 6))
        + chunk(b"IEND", b"")
    )


def _decode_rgb_png_pixels(png_bytes: bytes) -> tuple[int, int, bytes]:
    assert png_bytes[:8] == remote.PNG_SIG
    pos = 8
    idat = bytearray()
    w = h = 0
    while pos < len(png_bytes):
        size, kind = struct.unpack(">I4s", png_bytes[pos : pos + 8])
        body = png_bytes[pos + 8 : pos + 8 + size]
        pos += 12 + size
        if kind == b"IHDR":
            w, h, depth, color, _, _, _ = struct.unpack(">IIBBBBB", body)
            assert (depth, color) == (8, 2)
        elif kind == b"IDAT":
            idat.extend(body)
        elif kind == b"IEND":
            break
    raw = zlib.decompress(bytes(idat))
    out = bytearray()
    stride = w * 3
    for y in range(h):
        start = y * (stride + 1)
        out.extend(raw[start + 1 : start + 1 + stride])
    return w, h, bytes(out)


class _FakeHIDDevice:
    def __init__(self, rx_reports: list[bytes]) -> None:
        self.tx: list[bytes] = []
        self.rx = list(rx_reports)

    def write(self, data: bytes) -> int:
        self.tx.append(bytes(data))
        return len(data)

    def read(self, size: int, timeout_ms: int) -> bytes:
        if not self.rx:
            return b""
        return self.rx.pop(0)

    def close(self) -> None:
        pass


class TestRemoteHelpersAndProtocol(unittest.TestCase):
    def test_key_code_and_keys_for_text(self) -> None:
        self.assertEqual(remote.key_code("enter"), 30)
        self.assertEqual(remote.key_code("+"), 50)
        self.assertEqual(remote.key_code("code:43"), 43)
        self.assertEqual(remote.key_code(0), 0)
        with self.assertRaises(remote.RemoteError):
            remote.key_code("not_a_key")
        with self.assertRaises(remote.RemoteError):
            remote.key_code("code:99")

        self.assertEqual(remote.keys_for_text("12"), ["1", "2"])
        self.assertEqual(remote.keys_for_text("A"), ["alpha", "vars"])
        self.assertEqual(remote.keys_for_text("ab"), ["shift", "alpha", "vars", "shift", "alpha", "mem"])
        # Held lowercase run is shorter for 4+ chars
        self.assertEqual(
            remote.keys_for_text("abcd"),
            ["shift", "alpha", "alpha", "vars", "mem", "units", "xttn", "alpha"],
        )
        with self.assertRaises(remote.RemoteError):
            remote.keys_for_text("a+b")

    def test_g2_16bit_png_to_rgb_png(self) -> None:
        # 2x1: pure white (0x7FFF -> FF 7F), pure red (0x7C00), pure blue (0x001F) -> 3x1
        raw_png = _make_g2_16bit_grey_png(3, 1, [0x7FFF, 0x7C00, 0x001F])
        w, h, rgb_png = remote.convert_g2_screen_png(raw_png)
        self.assertEqual((w, h), (3, 1))
        dw, dh, pixels = _decode_rgb_png_pixels(rgb_png)
        self.assertEqual((dw, dh), (3, 1))
        self.assertEqual(
            pixels,
            bytes([255, 255, 255, 255, 0, 0, 0, 0, 255]),
        )

    def test_protocol_capture_screen_and_press_keys(self) -> None:
        raw_png = _make_g2_16bit_grey_png(2, 1, [0x7FFF, 0x03E0])  # white, green
        payload = b"\xaa\xbb\x08\xff\xff\xff\xff" + raw_png
        # Split into 2 legacy reports and prepend a heartbeat frame to verify skipping
        first_body = payload[:1017]
        cont_body = payload[1017:]
        r0 = (b"\x00\xfc\x03" + struct.pack(">I", len(payload)) + first_body).ljust(1024, b"\x00")
        heartbeat = b"\xfe\x01\xff".ljust(1024, b"\x00")

        rx = [heartbeat, r0]
        if cont_body:
            rx.append((b"\x01" + cont_body).ljust(1024, b"\x00"))

        calc = HPPrimeG2()
        # Inject mock device after _drain_input would consume; keep _drain_input no-op
        fake = _FakeHIDDevice(rx)
        calc._dev = fake  # type: ignore[assignment]
        with patch.object(calc, "_drain_input"):
            w, h, out_png = calc.capture_screen_png()

        self.assertEqual((w, h), (2, 1))
        _, _, pixels = _decode_rgb_png_pixels(out_png)
        self.assertEqual(pixels, bytes([255, 255, 255, 0, 255, 0]))
        self.assertEqual(fake.tx[0][:4], b"\x00\x00\xfc\x08")

        fake.tx.clear()
        codes = calc.press_keys(["2", "+", "enter"], gap=0.0)
        self.assertEqual(codes, [43, 50, 30])
        self.assertEqual(len(fake.tx), 6)
        self.assertEqual(fake.tx[0][1:9], remote.key_frame(43))
        self.assertEqual(fake.tx[1][1:2], remote.RELEASE)


class TestCLICommands(unittest.TestCase):
    def test_offline_cli_subcommands(self) -> None:
        runner = CliRunner()
        res_help = runner.invoke(main, ["--help"])
        self.assertEqual(res_help.exit_code, 0)
        for cmd in (
            "info",
            "list",
            "send",
            "pull",
            "delete",
            "screen",
            "press",
            "type",
            "eval",
            "run",
            "check",
            "compare",
            "lint",
            "doctor",
            "backup",
            "restore",
            "mcp",
            "prgm",
            "app",
            "matrix",
        ):
            self.assertIn(cmd, res_help.output)

        res_keys = runner.invoke(main, ["press", "--list"])
        self.assertEqual(res_keys.exit_code, 0)
        self.assertIn("30  enter", res_keys.output)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ppl = root / "prog.ppl"
            ppl.write_text("EXPORT ADD1(x)\nBEGIN\n  RETURN x + 1;\nEND;\n", encoding="utf-8")
            hp = root / "prog.hpprgm"

            r_write = runner.invoke(main, ["prgm", "write", str(ppl), "-o", str(hp)])
            self.assertEqual(r_write.exit_code, 0, r_write.output)
            r_verify = runner.invoke(main, ["prgm", "verify", str(hp)])
            self.assertEqual(r_verify.exit_code, 0, r_verify.output)
            r_read = runner.invoke(main, ["prgm", "read", str(hp)])
            self.assertEqual(r_read.exit_code, 0, r_read.output)
            self.assertIn("EXPORT ADD1(x)", r_read.output)

            r_run = runner.invoke(main, ["run", str(hp), "--call", "ADD1(9)"])
            self.assertEqual(r_run.exit_code, 0, r_run.output)
            self.assertIn("ADD1(9) -> 10.0", r_run.output)

            csv_p = root / "m.csv"
            csv_p.write_text("1,9\n1,10\n", encoding="utf-8")
            mat_p = root / "M9.hpmat"
            r_mw = runner.invoke(main, ["matrix", "write", str(csv_p), "-o", str(mat_p)])
            self.assertEqual(r_mw.exit_code, 0, r_mw.output)
            r_mr = runner.invoke(main, ["matrix", "read", str(mat_p)])
            self.assertEqual(r_mr.exit_code, 0, r_mr.output)
            self.assertIn("1.0,9.0", r_mr.output)

            r_cmp = runner.invoke(
                main,
                ["compare", str(ppl), "--call", "ADD1(8)", "--call", "ADD1(9)", "--mat-file", str(mat_p)],
            )
            self.assertEqual(r_cmp.exit_code, 0, r_cmp.output)
            self.assertIn("all agreeing", r_cmp.output)

            # app build & check
            r_app = runner.invoke(main, ["app", "build", "MYAPP", str(ppl), "--ppl", "-o", str(root)])
            self.assertEqual(r_app.exit_code, 0, r_app.output)
            r_chk = runner.invoke(main, ["app", "check", str(root / "MYAPP.hpappdir"), str(ppl)])
            self.assertEqual(r_chk.exit_code, 0, r_chk.output)

            # lint (passing .ppl & .hpprgm, failing file, --quiet)
            r_lint_ok = runner.invoke(main, ["lint", str(ppl), str(hp)])
            self.assertEqual(r_lint_ok.exit_code, 0, r_lint_ok.output)
            self.assertIn("0 error(s)", r_lint_ok.output)

            bad_ppl = root / "bad.ppl"
            bad_ppl.write_text(
                "EXPORT BAD()\nBEGIN\n  IF 1 THEN PRINT(1); ENDIF;\nEND;\n",
                encoding="utf-8",
            )
            r_lint_bad = runner.invoke(main, ["lint", str(bad_ppl)])
            self.assertEqual(r_lint_bad.exit_code, 2, r_lint_bad.output)
            self.assertIn("[invalid-keyword]", r_lint_bad.output)

            # send --lint aborts before opening USB on lint error
            with patch("hpprime.cli.HPPrimeG2") as mock_g2:
                r_send_lint = runner.invoke(main, ["send", str(bad_ppl), "--lint"])
                self.assertNotEqual(r_send_lint.exit_code, 0)
                self.assertIn("Lint failed", r_send_lint.output)
                mock_g2.assert_not_called()

            # doctor (mocked USB check)
            with patch(
                "hpprime.doctor.run_checks",
                return_value=[
                    doctor.CheckResult("Python", "OK", "3.14.3"),
                    doctor.CheckResult("Templates", "OK", "present"),
                ],
            ):
                r_doc = runner.invoke(main, ["doctor"])
                self.assertEqual(r_doc.exit_code, 0, r_doc.output)
                self.assertIn("[OK  ] Python", r_doc.output)


if __name__ == "__main__":
    unittest.main()
