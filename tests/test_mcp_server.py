"""Offline unit tests for the stdio JSON-RPC MCP server (`hpprime mcp`)."""

from __future__ import annotations

import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock

from hpprime import numbers, screen_text
from hpprime.files import TYPE_MATRIX, decode_f7_message, encode_f7_object, encode_ppl_program
from hpprime.mcp_server import TOOLS, MCPServer


def _payload(resp: dict | None) -> dict:
    assert resp is not None
    result = resp["result"]
    assert "structuredContent" not in result
    return json.loads(result["content"][0]["text"])


class TestMCPServer(unittest.TestCase):
    def test_initialize_ping_and_tools_list(self) -> None:
        srv = MCPServer()
        init = srv.handle_message(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}}
        )
        assert init is not None
        self.assertEqual(init["result"]["serverInfo"]["name"], "hpprime-mcp")

        # Notifications produce no response
        notif = srv.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.assertIsNone(notif)

        ping = srv.handle_message({"jsonrpc": "2.0", "id": 2, "method": "ping"})
        assert ping is not None
        self.assertEqual(ping["result"], {})

        tlist = srv.handle_message({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
        assert tlist is not None
        names = {t["name"] for t in tlist["result"]["tools"]}
        self.assertEqual(names, {"lint", "check", "run", "send", "pull", "list", "eval", "screen"})
        self.assertEqual(len(TOOLS), 8)

    def test_lint_check_run_and_screen_offline_calls(self) -> None:
        srv = MCPServer()
        r_lint = srv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 10,
                "method": "tools/call",
                "params": {
                    "name": "lint",
                    "arguments": {"source": "EXPORT F(x)\nBEGIN\n  RETURN x + 1;\nEND;\n"},
                },
            }
        )
        assert r_lint is not None
        self.assertFalse(r_lint["result"]["isError"])
        self.assertTrue(_payload(r_lint)["ok"])

        # Lint omits warning strings when errors > 0 by default
        r_lint_err = srv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 101,
                "method": "tools/call",
                "params": {
                    "name": "lint",
                    "arguments": {
                        "source": "EXPORT M0 := [[1]];\nEXPORT BAD()\nBEGIN\n  IF 1 THEN PRINT(1); ENDIF;\nEND;\n",
                    },
                },
            }
        )
        d_lint_err = _payload(r_lint_err)
        self.assertFalse(d_lint_err["ok"])
        self.assertGreater(d_lint_err["warning_count"], 0)
        self.assertEqual(d_lint_err["warnings"], [])

        # Unified check tool
        r_chk = srv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 102,
                "method": "tools/call",
                "params": {
                    "name": "check",
                    "arguments": {
                        "source": "EXPORT F(x)\nBEGIN\n  RETURN x + 2;\nEND;\n",
                        "calls": ["F(3)"],
                    },
                },
            }
        )
        d_chk = _payload(r_chk)
        self.assertTrue(d_chk["ok"])
        self.assertEqual(d_chk["results"][0]["value"], 5.0)

        # run omits functions/globals unless include_symbols=True
        r_run = srv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 11,
                "method": "tools/call",
                "params": {
                    "name": "run",
                    "arguments": {
                        "source": "EXPORT F(x)\nBEGIN\n  RETURN 0.1 + 0.2 + x;\nEND;\n",
                        "calls": ["F(1)"],
                    },
                },
            }
        )
        assert r_run is not None
        self.assertFalse(r_run["result"]["isError"])
        d_run = _payload(r_run)
        self.assertEqual(d_run["results"][0]["value"], 1.3)
        self.assertNotIn("functions", d_run)
        self.assertNotIn("globals", d_run)

        r_run_sym = srv.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 111,
                "method": "tools/call",
                "params": {
                    "name": "run",
                    "arguments": {
                        "source": "EXPORT F(x)\nBEGIN\n  RETURN x;\nEND;\n",
                        "calls": ["F(2)"],
                        "include_symbols": True,
                    },
                },
            }
        )
        d_run_sym = _payload(r_run_sym)
        self.assertEqual(d_run_sym["functions"], ["F"])

        # screen defaults extract_text=True
        with tempfile.TemporaryDirectory() as tmp:
            png_path = Path(tmp) / "lcd.png"
            png_path.write_bytes(
                screen_text.make_fixture_screen(
                    title="Home",
                    history=["F(1)", "1.3"],
                    softkeys=["Edit", "", "", "", "", "OK"],
                )
            )
            r_scr = srv.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 12,
                    "method": "tools/call",
                    "params": {
                        "name": "screen",
                        "arguments": {"from_file": str(png_path)},
                    },
                }
            )
            sc = _payload(r_scr)
            self.assertTrue(sc["ok"])
            self.assertEqual(sc["text"]["history"], ["F(1)", "1.3"])

    def test_mocked_usb_list_send_pull_eval_and_stdio_serve(self) -> None:
        src_myf = "EXPORT MYF()\nBEGIN\n  RETURN 42;\nEND;\n"
        obj = decode_f7_message(encode_ppl_program("MYF", src_myf, compress=False))
        fake_calc = MagicMock()
        fake_calc.__enter__.return_value = fake_calc
        fake_calc.__exit__.return_value = None
        fake_calc.list_objects.return_value = [obj]

        srv = MCPServer(calc_factory=lambda: fake_calc)

        req_lines = "\n".join(
            [
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "list", "arguments": {}}}),
                json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "pull", "arguments": {"name": "MYF"}}}),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "tools/call",
                        "params": {
                            "name": "send",
                            "arguments": {"name": "MYF", "source": src_myf, "backup": False},
                        },
                    }
                ),
            ]
        ) + "\n"
        out_buf = io.StringIO()
        rc = srv.serve(stdin=io.StringIO(req_lines), stdout=out_buf)
        self.assertEqual(rc, 0)
        responses = [json.loads(line) for line in out_buf.getvalue().splitlines()]
        self.assertEqual(len(responses), 3)
        self.assertEqual(_payload(responses[0])["objects"][0]["name"], "MYF")
        self.assertIn("RETURN 42", _payload(responses[1])["source"])
        self.assertTrue(_payload(responses[2])["verified"])

        # send with eval in one call
        from unittest.mock import patch

        eval_mat_bytes = numbers.write_hpmat([[555555.0, 1.0, 1.0, float(ord("4")), float(ord("2"))]])
        eval_mat_obj = decode_f7_message(encode_f7_object(TYPE_MATRIX, "M9", eval_mat_bytes, compress=False))
        fake_calc.list_objects.side_effect = [
            [obj],          # verify after send
            [],             # eval_on_device initial snapshot
            [eval_mat_obj], # eval_on_device poll
        ]
        with patch("hpprime.eval_usb.random.randint", return_value=555555):
            r_send_eval = srv.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {
                        "name": "send",
                        "arguments": {
                            "name": "MYF",
                            "source": src_myf,
                            "backup": False,
                            "eval": "MYF()",
                        },
                    },
                }
            )
        d_se = _payload(r_send_eval)
        self.assertTrue(d_se["ok"])
        self.assertTrue(d_se["verified"])
        self.assertEqual(d_se["eval"]["value"], 42)


if __name__ == "__main__":
    unittest.main()
