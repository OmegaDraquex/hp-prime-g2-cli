"""Offline unit tests for the stdio JSON-RPC MCP server (`hpprime mcp`)."""

from __future__ import annotations

import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock

from hpprime import screen_text
from hpprime.files import decode_f7_message, encode_ppl_program
from hpprime.mcp_server import TOOLS, MCPServer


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
        self.assertEqual(names, {"lint", "run", "send", "pull", "list", "eval", "screen"})
        self.assertEqual(len(TOOLS), 7)

    def test_lint_run_and_screen_offline_calls(self) -> None:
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
        self.assertTrue(r_lint["result"]["structuredContent"]["ok"])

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
        self.assertEqual(r_run["result"]["structuredContent"]["results"][0]["value"], 1.3)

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
                        "arguments": {"from_file": str(png_path), "extract_text": True},
                    },
                }
            )
            assert r_scr is not None
            sc = r_scr["result"]["structuredContent"]
            self.assertTrue(sc["ok"])
            self.assertEqual(sc["text"]["history"], ["F(1)", "1.3"])

    def test_mocked_usb_list_send_pull_and_stdio_serve(self) -> None:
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
        self.assertEqual(responses[0]["result"]["structuredContent"]["objects"][0]["name"], "MYF")
        self.assertIn("RETURN 42", responses[1]["result"]["structuredContent"]["source"])
        self.assertTrue(responses[2]["result"]["structuredContent"]["verified"])


if __name__ == "__main__":
    unittest.main()
