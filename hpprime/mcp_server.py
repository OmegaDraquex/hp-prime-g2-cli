"""Zero-dependency stdio MCP (Model Context Protocol) server for hpprime."""

from __future__ import annotations

from collections.abc import Callable
import json
from pathlib import Path
import sys
from typing import Any, TextIO

from hpprime import __version__, backup, eval_usb, interp, lint, numbers, screen_text
from hpprime._utils import json_safe, read_source_file
from hpprime.errors import USBDeviceError
from hpprime.files import (
    TYPE_APP,
    TYPE_LIST,
    TYPE_MATRIX,
    TYPE_NOTE,
    TYPE_PROGRAM,
    decode_note_text,
    decode_ppl_source,
    load_hpappdir_for_wire,
    parse_file_type,
    parse_hpapp_body,
    write_hpappdir_from_wire,
)
from hpprime.protocol import HPPrimeG2

PROTOCOL_VERSION = "2024-11-05"

TOOLS: list[dict[str, Any]] = [
    {
        "name": "lint",
        "description": "Run static HP Prime G2 PPL/CAS lint checks on PPL source code or a file.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "source": {"type": "string", "description": "Inline PPL source code."},
                "path": {"type": "string", "description": "Path to a .ppl, .txt, or .hpprgm file."},
                "quiet": {"type": "boolean", "default": False, "description": "Omit warnings from output."},
                "include_warnings_on_error": {
                    "type": "boolean",
                    "default": False,
                    "description": "Include warning strings even when errors > 0.",
                },
            },
        },
    },
    {
        "name": "check",
        "description": "Lint, parse-check, and optionally evaluate PPL code in one call.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "files": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "List of .ppl/.txt/.hpprgm file paths to check.",
                },
                "source": {"type": "string", "description": "Optional inline PPL source to check."},
                "calls": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional PPL expressions/calls to evaluate when lint and parse pass.",
                },
                "bcd": {"type": "boolean", "default": True, "description": "Enable 12-digit BCD parity."},
                "quiet": {"type": "boolean", "default": False, "description": "Omit warnings from output."},
                "include_warnings_on_error": {
                    "type": "boolean",
                    "default": False,
                    "description": "Include warning strings even when errors > 0.",
                },
            },
        },
    },
    {
        "name": "run",
        "description": "Run pure-PPL code locally on the PC 12-digit BCD interpreter.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "files": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "List of .ppl/.hpprgm file paths to load.",
                },
                "source": {"type": "string", "description": "Optional inline PPL source to load."},
                "calls": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "PPL expressions or function calls to evaluate.",
                },
                "bcd": {"type": "boolean", "default": True, "description": "Enable 12-digit BCD parity."},
                "include_symbols": {
                    "type": "boolean",
                    "default": False,
                    "description": "Include sorted function and global symbol lists in response.",
                },
            },
            "required": ["calls"],
        },
    },
    {
        "name": "send",
        "description": "Send a PPL program, .hpappdir/.hpapp, .hpmat, .hplist, or note to a connected HP Prime G2 over USB HID, optionally running an expression via eval.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Path to file or .hpappdir folder."},
                "source": {"type": "string", "description": "Inline PPL source (requires name)."},
                "name": {"type": "string", "description": "Object name on calculator."},
                "file_type": {"type": "string", "description": "Optional object type override (program, app, matrix, list, note)."},
                "verify": {"type": "boolean", "default": True, "description": "Verify transfer via 0xF9 read-back."},
                "lint": {"type": "boolean", "default": True, "description": "Lint PPL source before sending."},
                "backup": {"type": "boolean", "default": True, "description": "Save pre-overwrite backup if object exists."},
                "backup_dir": {"type": "string", "default": ".hpprime_backups", "description": "Directory for pre-overwrite backups."},
                "compress": {"type": "boolean", "description": "Force zlib compression on or off."},
                "eval": {"type": "string", "description": "Optional PPL expression to evaluate on hardware after sending."},
                "eval_mat": {"type": "integer", "default": 9, "minimum": 0, "maximum": 9, "description": "Scratch matrix M0..M9 for eval."},
                "eval_timeout_seconds": {"type": "number", "default": 8.0, "description": "Execution timeout in seconds for eval."},
            },
        },
    },
    {
        "name": "pull",
        "description": "Pull a program, app, matrix, list, or note from the connected HP Prime G2.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Object name on calculator."},
                "file_type": {"type": "string", "default": "program", "description": "Object type (program, app, matrix, list, note, any)."},
                "output_path": {"type": "string", "description": "Optional local destination path."},
            },
            "required": ["name"],
        },
    },
    {
        "name": "list",
        "description": "List PPL programs or all stored objects on the connected HP Prime G2.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "all": {"type": "boolean", "default": False, "description": "Include all object types, not only programs."},
            },
        },
    },
    {
        "name": "eval",
        "description": "Evaluate a PPL expression or function call on a connected HP Prime G2 and return the typed result.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "expr": {"type": "string", "description": "PPL expression or call to execute on hardware."},
                "mat": {"type": "integer", "default": 9, "minimum": 0, "maximum": 9, "description": "Scratch matrix M0..M9."},
                "timeout_seconds": {"type": "number", "default": 8.0, "description": "Execution timeout in seconds."},
                "keep_temp": {"type": "boolean", "default": False, "description": "Keep temporary wrapper program and matrix."},
            },
            "required": ["expr"],
        },
    },
    {
        "name": "screen",
        "description": "Capture the connected HP Prime G2 screen (or inspect a saved PNG) and extract deterministic LCD text.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "output_path": {"type": "string", "description": "Optional PNG destination path."},
                "extract_text": {"type": "boolean", "default": True, "description": "Extract text, softkeys, and Syntax Error info."},
                "from_file": {"type": "string", "description": "Inspect an existing local PNG without USB hardware."},
            },
        },
    },
]


class MCPServer:
    """Stateless JSON-RPC 2.0 MCP server dispatching hpprime tools."""

    def __init__(self, *, calc_factory: Callable[[], HPPrimeG2] = HPPrimeG2) -> None:
        self._calc_factory = calc_factory

    def handle_message(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        req_id = msg.get("id")
        method = msg.get("method")
        params = msg.get("params") or {}

        if req_id is None:
            return None

        if method == "initialize":
            client_ver = params.get("protocolVersion") or PROTOCOL_VERSION
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": client_ver,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "hpprime-mcp", "version": __version__},
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}

        if method == "tools/call":
            name = params.get("name")
            args = params.get("arguments") or {}
            try:
                payload = self._call_tool(str(name), dict(args))
                is_err = not bool(payload.get("ok", True))
            except eval_usb.EvalTimeoutError as exc:
                payload = {
                    "ok": False,
                    "error": str(exc),
                    "error_type": "eval_timeout",
                }
                if exc.screen_text is not None:
                    payload["screen_text"] = exc.screen_text
                is_err = True
            except USBDeviceError as exc:
                payload = {"ok": False, "error": str(exc), "error_type": exc.error_type}
                is_err = True
            except Exception as exc:
                payload = {"ok": False, "error": str(exc), "error_type": type(exc).__name__}
                is_err = True
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(payload, separators=(",", ":")),
                        }
                    ],
                    "isError": is_err,
                },
            }

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    def _call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "lint":
            return self._tool_lint(args)
        if name == "check":
            return self._tool_check(args)
        if name == "run":
            return self._tool_run(args)
        if name == "send":
            return self._tool_send(args)
        if name == "pull":
            return self._tool_pull(args)
        if name == "list":
            return self._tool_list(args)
        if name == "eval":
            return self._tool_eval(args)
        if name == "screen":
            return self._tool_screen(args)
        raise ValueError(f"Unknown tool: {name}")

    def _tool_lint(self, args: dict[str, Any]) -> dict[str, Any]:
        quiet = bool(args.get("quiet", False))
        include_warns_on_err = bool(args.get("include_warnings_on_error", False))
        source = args.get("source")
        path_str = args.get("path")
        if source is None and path_str is None:
            raise ValueError("Provide either 'source' or 'path'")
        label = "<inline>"
        if source is None:
            p = Path(str(path_str))
            label = str(p)
            source = read_source_file(p)
        errs, warns = lint.validate_ppl(str(source))
        omit_warns = quiet or (len(errs) > 0 and not include_warns_on_err)
        return {
            "ok": len(errs) == 0,
            "file": label,
            "errors": errs,
            "warnings": [] if omit_warns else warns,
            "error_count": len(errs),
            "warning_count": len(warns),
        }

    def _tool_check(self, args: dict[str, Any]) -> dict[str, Any]:
        files = [Path(str(fp)) for fp in (args.get("files") or [])]
        source_arg = args.get("source")
        if not files and source_arg is None:
            raise ValueError("Provide 'files' and/or 'source'")

        use_bcd = bool(args.get("bcd", True))
        quiet = bool(args.get("quiet", False))
        include_warns_on_err = bool(args.get("include_warnings_on_error", False))

        machine = interp.Machine(bcd=use_bcd)
        total_errors = 0
        total_warnings = 0
        raw_reports: list[dict[str, Any]] = []

        inputs: list[tuple[str, str]] = [(str(p), read_source_file(p)) for p in files]
        if source_arg is not None:
            inputs.append(("<inline>", str(source_arg)))

        for label, src in inputs:
            errs, warns = lint.validate_ppl(src)
            all_errs = list(errs)
            try:
                machine.load(src, label)
            except (interp.PPLError, interp.Unsupported) as exc:
                all_errs.append(f"Parse error: {exc}")
            total_errors += len(all_errs)
            total_warnings += len(warns)
            raw_reports.append(
                {
                    "file": label,
                    "errors": all_errs,
                    "warnings": warns,
                    "error_count": len(all_errs),
                    "warning_count": len(warns),
                }
            )

        omit_warns = quiet or (total_errors > 0 and not include_warns_on_err)
        file_reports = [
            {
                "file": rep["file"],
                "errors": rep["errors"],
                "warnings": [] if omit_warns else rep["warnings"],
                "error_count": rep["error_count"],
                "warning_count": rep["warning_count"],
            }
            for rep in raw_reports
        ]

        if total_errors > 0:
            return {
                "ok": False,
                "bcd": use_bcd,
                "files": file_reports,
                "total_errors": total_errors,
                "total_warnings": total_warnings,
                "results": [],
            }

        results: list[dict[str, Any]] = []
        for expr in args.get("calls") or []:
            val = interp.evaluate_expression(machine, str(expr))
            results.append(
                {
                    "expr": str(expr),
                    "value": json_safe(val),
                    "formatted": interp.format_value(val),
                }
            )
        return {
            "ok": True,
            "bcd": use_bcd,
            "files": file_reports,
            "total_errors": 0,
            "total_warnings": total_warnings,
            "results": results,
        }

    def _tool_run(self, args: dict[str, Any]) -> dict[str, Any]:
        use_bcd = bool(args.get("bcd", True))
        include_symbols = bool(args.get("include_symbols", False))
        machine = interp.Machine(bcd=use_bcd)
        for fp in args.get("files") or []:
            machine.load_file(Path(str(fp)))
        if args.get("source") is not None:
            machine.load(str(args["source"]), "<inline>")

        results: list[dict[str, Any]] = []
        for expr in args.get("calls") or []:
            val = interp.evaluate_expression(machine, str(expr))
            results.append(
                {
                    "expr": str(expr),
                    "value": json_safe(val),
                    "formatted": interp.format_value(val),
                }
            )
        payload: dict[str, Any] = {
            "ok": True,
            "bcd": use_bcd,
            "results": results,
        }
        if include_symbols:
            payload["functions"] = sorted(machine.funcs)
            payload["globals"] = sorted(machine.globals_)
        return payload

    def _tool_list(self, args: dict[str, Any]) -> dict[str, Any]:
        show_all = bool(args.get("all", False))
        with self._calc_factory() as calc:
            calc.connect()
            objects = calc.list_objects()
        if not show_all:
            objects = [o for o in objects if o.file_type == TYPE_PROGRAM]
        return {
            "ok": True,
            "count": len(objects),
            "objects": [
                {
                    "name": o.name,
                    "file_type": o.file_type,
                    "type": o.type_name,
                    "bytes": len(o.raw),
                    "crc_ok": o.crc_ok,
                    "compressed": o.compressed,
                }
                for o in objects
            ],
        }

    def _tool_send(self, args: dict[str, Any]) -> dict[str, Any]:
        path_str = args.get("path")
        source = args.get("source")
        name = args.get("name")
        compress = args.get("compress")
        verify = bool(args.get("verify", True))
        run_lint = bool(args.get("lint", True))
        do_backup = bool(args.get("backup", True))
        backup_dir = Path(str(args.get("backup_dir") or backup.DEFAULT_BACKUP_DIR))
        eval_expr = args.get("eval")
        eval_mat = int(args.get("eval_mat", 9))
        eval_timeout_s = float(args.get("eval_timeout_seconds", 8.0))

        if path_str is None and source is None:
            raise ValueError("Provide either 'path' or 'source'")

        ftype = (
            parse_file_type(args["file_type"])
            if args.get("file_type") is not None
            else None
        )
        p = Path(str(path_str)) if path_str is not None else None

        if ftype is None:
            if p is not None:
                suf = p.suffix.lower()
                if p.is_dir() or suf == ".hpappdir" or suf == ".hpapp":
                    ftype = TYPE_APP
                elif suf == ".hpmat":
                    ftype = TYPE_MATRIX
                elif suf == ".hplist":
                    ftype = TYPE_LIST
                elif suf == ".hpnote":
                    ftype = TYPE_NOTE
                else:
                    ftype = TYPE_PROGRAM
            else:
                ftype = TYPE_PROGRAM

        if name is None:
            if p is not None:
                name = (
                    p.name[: -len(".hpappdir")]
                    if p.name.endswith(".hpappdir")
                    else p.stem
                )
            else:
                raise ValueError("'name' is required when sending inline 'source'")

        if ftype == TYPE_PROGRAM:
            if source is None:
                assert p is not None
                source = read_source_file(p)
            if run_lint:
                errs, _ = lint.validate_ppl(str(source))
                if errs:
                    return {
                        "ok": False,
                        "error": f"Lint failed with {len(errs)} error(s)",
                        "errors": errs,
                    }

        backup_path: str | None = None
        eval_res: eval_usb.EvalResult | None = None
        with self._calc_factory() as calc:
            calc.connect()
            if do_backup:
                existing_objs = calc.list_objects()
                existing = next(
                    (o for o in existing_objs if o.file_type == ftype and o.name == name),
                    None,
                )
                if existing is not None:
                    saved = backup.save_pre_overwrite_backup(existing, backup_dir)
                    backup_path = str(saved)

            if ftype == TYPE_PROGRAM:
                calc.send_ppl(name, str(source), compress=compress)
            elif ftype == TYPE_APP:
                assert p is not None
                if p.is_dir():
                    app_obj = load_hpappdir_for_wire(p, name=name)
                else:
                    app_obj = parse_hpapp_body(name, p.read_bytes())
                calc.send_app(app_obj, compress=True if compress is None else compress)
            elif ftype == TYPE_MATRIX:
                assert p is not None
                calc.send_matrix(name, p.read_bytes(), compress=compress)
            elif ftype == TYPE_LIST:
                assert p is not None
                calc.send_list(name, p.read_bytes(), compress=compress)
            else:
                assert p is not None
                calc.send_object(ftype, name, p.read_bytes(), compress=compress)

            verified = False
            if verify:
                after = calc.list_objects()
                match = next(
                    (o for o in after if o.file_type == ftype and o.name == name), None
                )
                if match is None or not match.crc_ok:
                    raise RuntimeError(f"Verification failed for {name!r}")
                verified = True

            if eval_expr is not None:
                eval_res = eval_usb.eval_on_device(
                    calc,
                    str(eval_expr),
                    mat=eval_mat,
                    timeout_s=eval_timeout_s,
                )

        payload: dict[str, Any] = {
            "ok": True if eval_res is None else eval_res.ok,
            "name": name,
            "file_type": ftype,
            "verified": verified,
            "backup_path": backup_path,
        }
        if eval_res is not None:
            payload["eval"] = eval_res.to_dict()
        return payload

    def _tool_pull(self, args: dict[str, Any]) -> dict[str, Any]:
        name = str(args["name"])
        ft_raw = str(args.get("file_type") or "program").lower()
        target_type = None if ft_raw == "any" else parse_file_type(ft_raw)
        out_path = Path(str(args["output_path"])) if args.get("output_path") else None

        with self._calc_factory() as calc:
            calc.connect()
            objects = calc.list_objects()

        matches = [
            o
            for o in objects
            if o.name == name and (target_type is None or o.file_type == target_type)
        ]
        if not matches:
            raise ValueError(f"Object {name!r} not found")
        obj = matches[-1]

        res: dict[str, Any] = {
            "ok": True,
            "name": obj.name,
            "file_type": obj.file_type,
            "type": obj.type_name,
            "bytes": len(obj.body),
            "crc_ok": obj.crc_ok,
        }
        if obj.file_type == TYPE_PROGRAM:
            src = decode_ppl_source(obj)
            res["source"] = src
            if out_path is not None:
                out_path.write_text(src, encoding="utf-8", newline="\n")
                res["output_path"] = str(out_path)
        elif obj.file_type == TYPE_NOTE:
            txt = decode_note_text(obj)
            res["text"] = txt
            if out_path is not None:
                out_path.write_text(txt, encoding="utf-8", newline="\n")
                res["output_path"] = str(out_path)
        elif obj.file_type == TYPE_MATRIX:
            mat = numbers.read_hpmat(obj.body)
            res["matrix"] = mat
            if out_path is not None:
                out_path.write_bytes(obj.body)
                res["output_path"] = str(out_path)
        elif obj.file_type == TYPE_APP:
            app_obj = parse_hpapp_body(obj.name, obj.body)
            res["base_app"] = app_obj.base_app_name
            res["files"] = [f.name for f in app_obj.files]
            if out_path is not None:
                written = write_hpappdir_from_wire(app_obj, out_path)
                res["output_path"] = str(written)
        else:
            if out_path is not None:
                out_path.write_bytes(obj.body)
                res["output_path"] = str(out_path)
        return res

    def _tool_eval(self, args: dict[str, Any]) -> dict[str, Any]:
        expr = str(args["expr"])
        mat = int(args.get("mat", 9))
        timeout_s = float(args.get("timeout_seconds", 8.0))
        keep_temp = bool(args.get("keep_temp", False))
        with self._calc_factory() as calc:
            res = eval_usb.eval_on_device(
                calc, expr, mat=mat, timeout_s=timeout_s, keep_temp=keep_temp
            )
        return res.to_dict()

    def _tool_screen(self, args: dict[str, Any]) -> dict[str, Any]:
        from_file = args.get("from_file")
        out_path = Path(str(args["output_path"])) if args.get("output_path") else None
        extract_text = bool(args.get("extract_text", True))

        if from_file is not None:
            png_bytes = Path(str(from_file)).read_bytes()
            text_res = screen_text.extract_screen_text(png_bytes)
            width, height = text_res.width, text_res.height
            payload: dict[str, Any] = {"ok": True, "width": width, "height": height}
            if extract_text:
                payload["text"] = text_res.to_dict()
            return payload

        with self._calc_factory() as calc:
            calc.get_info()
            width, height, png_bytes = calc.capture_screen_png()

        payload = {"ok": True, "width": width, "height": height}
        if out_path is not None:
            out_path.write_bytes(png_bytes)
            payload["output_path"] = str(out_path)
        if extract_text:
            payload["text"] = screen_text.extract_screen_text(png_bytes).to_dict()
        return payload

    def serve(
        self,
        stdin: TextIO | None = None,
        stdout: TextIO | None = None,
    ) -> int:
        in_stream = stdin or sys.stdin
        out_stream = stdout or sys.stdout
        for raw_line in in_stream:
            line = raw_line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError as exc:
                resp: dict[str, Any] | None = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": f"Parse error: {exc}"},
                }
            else:
                if not isinstance(msg, dict):
                    resp = {
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {"code": -32600, "message": "Invalid Request"},
                    }
                else:
                    resp = self.handle_message(msg)
            if resp is not None:
                out_stream.write(json.dumps(resp) + "\n")
                out_stream.flush()
        return 0
