"""Command-line interface for communicating with the HP Prime G2 over USB HID."""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Any

import click

from hpprime import (
    backup,
    compare,
    doctor,
    eval_usb,
    hpprgm,
    interp,
    lint,
    mcp_server,
    numbers,
)
from hpprime._cli_common import (
    _classify_exc,
    _detect_send_type,
    _emit_json,
    _exit_error,
    _should_disable_color,
)
from hpprime._cli_formats import register_format_commands
from hpprime._cli_remote import register_remote_commands
from hpprime._utils import json_safe, normalize_source, read_source_file
from hpprime.errors import EXIT_ERROR, EXIT_LINT, EXIT_OK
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
from hpprime.protocol import HPPrimeG2, USB_PID, USB_VID


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
@click.pass_context
def main(ctx: click.Context) -> None:
    """Send, evaluate, and inspect HP Prime G2 programs/objects over USB HID.

    Exit codes:
      0  Success
      1  General or runtime error
      2  Lint, syntax, or usage error
      3  USB device not found, locked by Connectivity Kit, or in update mode
    """
    ctx.color = not _should_disable_color()


@main.command()
@click.option("--json", "as_json", is_flag=True, help="Emit structured JSON to stdout.")
def info(as_json: bool) -> None:
    """Show connected HP Prime G2 hardware and firmware metadata."""
    try:
        with HPPrimeG2() as calc:
            dev = calc.get_info()
    except Exception as exc:
        code, etype = _classify_exc(exc)
        _exit_error(str(exc), code=code, as_json=as_json, error_type=etype)

    if as_json:
        _emit_json(
            {
                "ok": True,
                "model": "HP Prime G2",
                "vid": f"0x{USB_VID:04X}",
                "pid": f"0x{USB_PID:04X}",
                "firmware_version": dev.firmware_version,
                "build_number": dev.build_number,
                "serial_number": dev.serial_number,
                "device_id": dev.device_id,
                "protocol_version": dev.protocol_version,
            }
        )
        return

    click.echo("Model:            HP Prime G2 (VID=0x03F0, PID=0x2441)")
    click.echo(f"Firmware:         {dev.firmware_version}")
    click.echo(f"Build:            {dev.build_number}")
    click.echo(f"Serial:           {dev.serial_number}")
    click.echo(f"Device ID:        {dev.device_id}")
    click.echo(f"Protocol Version: {dev.protocol_version}")


@main.command("list")
@click.option("--all", "show_all", is_flag=True, help="Show all object types, not only PPL programs.")
@click.option("--json", "as_json", is_flag=True, help="Emit structured JSON to stdout.")
def list_cmd(show_all: bool, as_json: bool) -> None:
    """List PPL programs (or all objects) currently on the calculator."""
    try:
        with HPPrimeG2() as calc:
            calc.connect()
            objects = calc.list_objects()
    except Exception as exc:
        code, etype = _classify_exc(exc)
        _exit_error(str(exc), code=code, as_json=as_json, error_type=etype)

    if not show_all:
        objects = [obj for obj in objects if obj.file_type == TYPE_PROGRAM]

    if as_json:
        _emit_json(
            {
                "ok": True,
                "count": len(objects),
                "objects": [
                    {
                        "name": obj.name,
                        "file_type": obj.file_type,
                        "type": obj.type_name,
                        "bytes": len(obj.raw),
                        "crc_ok": obj.crc_ok,
                        "compressed": obj.compressed,
                    }
                    for obj in objects
                ],
            }
        )
        return

    if not objects:
        click.echo("No matching objects found.")
        return

    name_w = max(4, max(len(obj.name) for obj in objects))
    type_w = max(4, max(len(obj.type_name) for obj in objects))
    click.echo(f"{'Name':<{name_w}}  {'Type':<{type_w}}  {'Bytes':>7}  {'CRC':<4}  Mode")
    click.echo(f"{'-' * name_w}  {'-' * type_w}  {'-' * 7}  {'-' * 4}  ----")
    for obj in objects:
        crc_str = "OK" if obj.crc_ok else "FAIL"
        mode_str = "zlib" if obj.compressed else "raw"
        click.echo(
            f"{obj.name:<{name_w}}  {obj.type_name:<{type_w}}  {len(obj.raw):7d}  {crc_str:<4}  {mode_str}"
        )


@main.command()
@click.argument("filepath", type=click.Path(exists=True, dir_okay=True, path_type=Path))
@click.option("--name", "prog_name", default=None, help="Object name on calculator (defaults to file/folder stem).")
@click.option("--type", "obj_type", default=None, help="Object type override (program, app, matrix, list, note, ...).")
@click.option(
    "--compress/--no-compress",
    default=None,
    help="Force zlib compression on or off (default: auto when payload > 800 bytes).",
)
@click.option("--verify", is_flag=True, help="Read back from calculator via 0xF9 to verify transfer.")
@click.option("--lint", "run_lint", is_flag=True, help="Run the static PPL linter before sending; abort on errors.")
@click.option(
    "--backup/--no-backup",
    "do_backup",
    default=True,
    show_default=True,
    help="Pull and save a timestamped local backup before overwriting an existing object.",
)
@click.option(
    "--backup-dir",
    type=click.Path(file_okay=False, path_type=Path),
    default=backup.DEFAULT_BACKUP_DIR,
    show_default=True,
    help="Directory where pre-overwrite backups are stored.",
)
@click.option("--eval", "eval_expr", default=None, help="Evaluate a PPL expression on-device immediately after sending.")
@click.option("--eval-mat", type=int, default=9, show_default=True, help="Scratch matrix M0..M9 for --eval.")
@click.option("--eval-timeout", type=float, default=8.0, show_default=True, help="Execution timeout in seconds for --eval.")
@click.option("--json", "as_json", is_flag=True, help="Emit structured JSON to stdout.")
def send(
    filepath: Path,
    prog_name: str | None,
    obj_type: str | None,
    compress: bool | None,
    verify: bool,
    run_lint: bool,
    do_backup: bool,
    backup_dir: Path,
    eval_expr: str | None,
    eval_mat: int,
    eval_timeout: float,
    as_json: bool,
) -> None:
    """Send a PPL source, .hpappdir/.hpapp, .hpmat, .hplist, or note to the HP Prime G2."""
    try:
        file_type = _detect_send_type(filepath, obj_type)
    except ValueError as exc:
        _exit_error(str(exc), code=EXIT_LINT, as_json=as_json, error_type="usage_error")

    default_name = (
        filepath.name[: -len(".hpappdir")]
        if filepath.name.endswith(".hpappdir")
        else filepath.stem
    )
    name = prog_name or default_name

    source = ""
    if file_type == TYPE_PROGRAM:
        if filepath.is_dir():
            _exit_error(
                f"{filepath} is a directory; pass --type app for .hpappdir folders.",
                code=EXIT_LINT,
                as_json=as_json,
                error_type="usage_error",
            )
        try:
            source = read_source_file(filepath)
        except (UnicodeDecodeError, ValueError) as exc:
            _exit_error(f"Could not decode {filepath}: {exc}", code=EXIT_ERROR, as_json=as_json)

        if run_lint:
            errs, warns = lint.validate_ppl(source)
            for w in warns:
                click.echo(f"{filepath.name}: WARN: {w}", err=True, color=False)
            for e in errs:
                click.echo(f"{filepath.name}: ERROR: {e}", err=True, color=False)
            if errs:
                _exit_error(
                    f"Lint failed with {len(errs)} error(s); nothing sent.",
                    code=EXIT_LINT,
                    as_json=as_json,
                    error_type="lint_error",
                    extra={"errors": errs, "warnings": warns},
                )

    backup_saved: Path | None = None
    verified_crc_ok: bool | None = None
    objects = []
    eval_res: eval_usb.EvalResult | None = None

    try:
        with HPPrimeG2() as calc:
            calc.connect()
            if do_backup:
                existing_objs = calc.list_objects()
                existing = next(
                    (o for o in existing_objs if o.file_type == file_type and o.name == name),
                    None,
                )
                if existing is not None:
                    backup_saved = backup.save_pre_overwrite_backup(existing, backup_dir)
                    click.echo(
                        f"Backed up existing {name!r} to {backup_saved}.",
                        err=True,
                        color=False,
                    )

            if file_type == TYPE_PROGRAM:
                calc.send_ppl(name, source, compress=compress)
            elif file_type == TYPE_APP:
                if filepath.is_dir():
                    app_obj = load_hpappdir_for_wire(filepath, name=name)
                else:
                    app_obj = parse_hpapp_body(name, filepath.read_bytes())
                calc.send_app(app_obj, compress=True if compress is None else compress)
            elif file_type == TYPE_MATRIX:
                calc.send_matrix(name, filepath.read_bytes(), compress=compress)
            elif file_type == TYPE_LIST:
                calc.send_list(name, filepath.read_bytes(), compress=compress)
            elif file_type == TYPE_NOTE:
                note_bytes = filepath.read_bytes()
                if filepath.suffix.lower() in (".txt", ".md"):
                    note_bytes = normalize_source(note_bytes.decode("utf-8-sig")).encode("utf-16le") + b"\x00\x00"
                calc.send_object(TYPE_NOTE, name, note_bytes, compress=compress)
            else:
                calc.send_object(file_type, name, filepath.read_bytes(), compress=compress)

            if verify:
                objects = calc.list_objects()

            if eval_expr is not None:
                eval_res = eval_usb.eval_on_device(
                    calc,
                    eval_expr,
                    mat=eval_mat,
                    timeout_s=eval_timeout,
                )
    except eval_usb.EvalTimeoutError as exc:
        extra = {"screen_text": exc.screen_text} if exc.screen_text else None
        _exit_error(
            str(exc),
            code=EXIT_ERROR,
            as_json=as_json,
            error_type="eval_timeout",
            extra=extra,
        )
    except Exception as exc:
        code, etype = _classify_exc(exc)
        _exit_error(str(exc), code=code, as_json=as_json, error_type=etype)

    if verify:
        matches = [o for o in objects if o.file_type == file_type and o.name == name]
        if not matches:
            _exit_error(
                f"Verification failed: {name!r} not returned by calculator.",
                code=EXIT_ERROR,
                as_json=as_json,
                error_type="verify_error",
            )
        if file_type == TYPE_PROGRAM:
            pulled = decode_ppl_source(matches[-1])
            expected = normalize_source(source)
            if pulled != expected:
                _exit_error(
                    f"Verification failed: content mismatch for {name!r} "
                    f"(sent {len(expected)} chars, read back {len(pulled)} chars).",
                    code=EXIT_ERROR,
                    as_json=as_json,
                    error_type="verify_error",
                )
        elif not matches[-1].crc_ok:
            _exit_error(
                f"Verification failed: CRC mismatch for {name!r}.",
                code=EXIT_ERROR,
                as_json=as_json,
                error_type="verify_error",
            )
        verified_crc_ok = matches[-1].crc_ok

    if as_json:
        payload: dict[str, Any] = {
            "ok": True if eval_res is None else eval_res.ok,
            "name": name,
            "file_type": file_type,
            "source_path": str(filepath),
            "verified": verify,
            "crc_ok": verified_crc_ok,
            "backup_path": str(backup_saved) if backup_saved else None,
        }
        if eval_res is not None:
            payload["eval"] = eval_res.to_dict()
        _emit_json(payload)
        if eval_res is not None and not eval_res.ok:
            sys.exit(EXIT_ERROR)
        return

    if file_type == TYPE_PROGRAM:
        click.echo(f"Sent program {name!r} ({len(source)} chars) from {filepath}.")
    else:
        click.echo(f"Sent object {name!r} (type 0x{file_type:02x}) from {filepath}.")
    if verify:
        click.echo(f"Verified {name!r} on calculator (CRC={'OK' if verified_crc_ok else 'FAIL'}).")
    if eval_res is not None:
        click.echo(f"{eval_res.expr} -> {eval_res.raw_text} ({eval_res.type_name})")
        if not eval_res.ok:
            sys.exit(EXIT_ERROR)


@main.command()
@click.argument("name")
@click.option("-o", "--output", "out_path", type=click.Path(path_type=Path), default=None)
@click.option("--type", "obj_type", default="program", show_default=True, help="Object type (program, app, matrix, list, note, any).")
@click.option("--json", "as_json", is_flag=True, help="Emit structured JSON to stdout.")
def pull(name: str, out_path: Path | None, obj_type: str, as_json: bool) -> None:
    """Pull a program or object from the calculator to stdout or a file/folder."""
    target_type: int | None
    if obj_type.strip().lower() == "any":
        target_type = None
    else:
        try:
            target_type = parse_file_type(obj_type)
        except ValueError as exc:
            _exit_error(str(exc), code=EXIT_LINT, as_json=as_json, error_type="usage_error")

    try:
        with HPPrimeG2() as calc:
            calc.connect()
            objects = calc.list_objects()
    except Exception as exc:
        code, etype = _classify_exc(exc)
        _exit_error(str(exc), code=code, as_json=as_json, error_type=etype)

    matches = [
        o
        for o in objects
        if o.name == name and (target_type is None or o.file_type == target_type)
    ]
    if not matches:
        pool = [o for o in objects if target_type is None or o.file_type == target_type]
        available = ", ".join(o.name for o in pool) or "(none)"
        _exit_error(
            f"Object {name!r} not found. Available: {available}",
            code=EXIT_ERROR,
            as_json=as_json,
            error_type="not_found",
        )

    obj = matches[-1]
    payload: dict[str, Any] = {
        "ok": True,
        "name": obj.name,
        "file_type": obj.file_type,
        "type": obj.type_name,
        "bytes": len(obj.body),
        "crc_ok": obj.crc_ok,
    }

    if obj.file_type == TYPE_PROGRAM:
        source = decode_ppl_source(obj)
        payload["source"] = source
        if out_path is not None:
            out_path.write_text(source, encoding="utf-8")
            payload["output_path"] = str(out_path)
            if as_json:
                _emit_json(payload)
            else:
                click.echo(f"Saved {name!r} ({len(source)} chars) to {out_path}.")
        elif as_json:
            _emit_json(payload)
        else:
            sys.stdout.write(source)
            if source and not source.endswith("\n"):
                sys.stdout.write("\n")
        return

    if obj.file_type == TYPE_APP:
        app_obj = parse_hpapp_body(obj.name, obj.body)
        payload["base_app"] = app_obj.base_app_name
        payload["files"] = [f.name for f in app_obj.files]
        dest_dir = out_path or Path(".")
        written_dir = write_hpappdir_from_wire(app_obj, dest_dir)
        payload["output_path"] = str(written_dir)
        if as_json:
            _emit_json(payload)
        else:
            click.echo(f"Saved app {obj.name!r} ({len(app_obj.files)} file(s)) to {written_dir}.")
        return

    if obj.file_type == TYPE_NOTE:
        note_text = decode_note_text(obj)
        payload["text"] = note_text
        if out_path is not None:
            out_path.write_text(note_text, encoding="utf-8", newline="\n")
            payload["output_path"] = str(out_path)
        if as_json:
            _emit_json(payload)
        elif out_path is not None:
            click.echo(f"Saved note {obj.name!r} ({len(note_text)} chars) to {out_path}.")
        else:
            sys.stdout.write(note_text)
            if note_text and not note_text.endswith("\n"):
                sys.stdout.write("\n")
        return

    if obj.file_type == TYPE_MATRIX:
        payload["matrix"] = numbers.read_hpmat(obj.body)

    if out_path is not None:
        out_path.write_bytes(obj.body)
        payload["output_path"] = str(out_path)

    if as_json:
        _emit_json(payload)
    else:
        dest_note = f" -> {out_path}" if out_path else ""
        click.echo(f"Pulled {obj.name!r} ({obj.type_name}, {len(obj.body)} bytes){dest_note}.")


@main.command()
@click.argument("names", nargs=-1, required=True)
@click.option("--type", "obj_type", default="program", show_default=True, help="Object type to delete (default: program).")
@click.option("--verify", is_flag=True, help="Read back object list via 0xF9 to confirm deletion.")
@click.option("--json", "as_json", is_flag=True, help="Emit structured JSON to stdout.")
def delete(names: tuple[str, ...], obj_type: str, verify: bool, as_json: bool) -> None:
    """Delete one or more PPL programs or objects from the calculator."""
    try:
        file_type = parse_file_type(obj_type)
    except ValueError as exc:
        _exit_error(str(exc), code=EXIT_LINT, as_json=as_json, error_type="usage_error")

    try:
        with HPPrimeG2() as calc:
            calc.connect()
            for name in names:
                calc.delete_object(name, file_type=file_type)
                if not as_json:
                    click.echo(f"Deleted program {name!r}.")
            if verify:
                objects = calc.list_objects()
    except Exception as exc:
        code, etype = _classify_exc(exc)
        _exit_error(str(exc), code=code, as_json=as_json, error_type=etype)

    if verify:
        remaining = {o.name for o in objects if o.file_type == file_type}
        still_present = [n for n in names if n in remaining]
        if still_present:
            _exit_error(
                f"Verification failed: still present on calculator: {', '.join(still_present)}",
                code=EXIT_ERROR,
                as_json=as_json,
                error_type="verify_error",
            )
        if not as_json:
            click.echo(f"Verified deletion of {', '.join(repr(n) for n in names)}.")

    if as_json:
        _emit_json(
            {
                "ok": True,
                "deleted": list(names),
                "file_type": file_type,
                "verified": verify,
            }
        )


# ------------------------------------------------------------------
# PC-side PPL interpreter, unified check & comparison
# ------------------------------------------------------------------


@main.command()
@click.argument("files", nargs=-1, required=True, type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--call", "calls", multiple=True, help="PPL expression/call to evaluate (repeatable).")
@click.option("--bcd/--no-bcd", "use_bcd", default=True, show_default=True, help="Use 12-digit HP Prime BCD arithmetic parity.")
@click.option("--json", "as_json", is_flag=True, help="Emit structured JSON to stdout.")
def run(
    files: tuple[Path, ...],
    calls: tuple[str, ...],
    use_bcd: bool,
    as_json: bool,
) -> None:
    """Load and run PPL (.ppl/.txt/.hpprgm) files on the PC interpreter."""
    machine = interp.Machine(bcd=use_bcd)
    for path in files:
        try:
            machine.load_file(path)
        except (interp.PPLError, interp.Unsupported, hpprgm.UnexpectedFormat) as exc:
            code, etype = _classify_exc(exc)
            _exit_error(f"{path.name}: {exc}", code=code, as_json=as_json, error_type=etype)
        if not as_json:
            click.echo(f"loaded {path.name}")
    if not as_json:
        click.echo(f"  {len(machine.funcs)} function(s), {len(machine.globals_)} global(s)")

    results: list[dict[str, Any]] = []
    for expr in calls:
        try:
            res = interp.evaluate_expression(machine, expr)
        except (interp.PPLError, interp.Unsupported) as exc:
            code, etype = _classify_exc(exc)
            _exit_error(f"{expr} -> ERROR: {exc}", code=code, as_json=as_json, error_type=etype)
        formatted = interp.format_value(res)
        if as_json:
            results.append({"expr": expr, "value": json_safe(res), "formatted": formatted})
        else:
            click.echo(f"{expr} -> {formatted}")

    if as_json:
        _emit_json(
            {
                "ok": True,
                "bcd": use_bcd,
                "files": [str(p) for p in files],
                "functions": sorted(machine.funcs),
                "globals": sorted(machine.globals_),
                "results": results,
            }
        )


@main.command("check")
@click.argument("files", nargs=-1, required=True, type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--call", "calls", multiple=True, help="PPL expression/call to evaluate if lint and parse pass.")
@click.option("--bcd/--no-bcd", "use_bcd", default=True, show_default=True, help="Use 12-digit HP Prime BCD arithmetic parity.")
@click.option("--quiet", is_flag=True, help="Show errors only (suppress warnings).")
@click.option("--all-warnings", is_flag=True, help="Include warning strings in JSON even when errors are present.")
@click.option("--json", "as_json", is_flag=True, help="Emit structured JSON to stdout.")
def check_cmd(
    files: tuple[Path, ...],
    calls: tuple[str, ...],
    use_bcd: bool,
    quiet: bool,
    all_warnings: bool,
    as_json: bool,
) -> None:
    """Lint, parse-check, and optionally execute PPL files in a single call."""
    machine = interp.Machine(bcd=use_bcd)
    total_errors = 0
    total_warnings = 0
    raw_reports: list[dict[str, Any]] = []

    for path in files:
        try:
            source = read_source_file(path)
        except (UnicodeDecodeError, ValueError) as exc:
            _exit_error(
                f"Could not decode {path}: {exc}",
                code=EXIT_ERROR,
                as_json=as_json,
                error_type="decode_error",
            )
        errs, warns = lint.validate_ppl(source)
        all_errs = list(errs)
        try:
            machine.load(source, path.name)
        except (interp.PPLError, interp.Unsupported) as exc:
            all_errs.append(f"Parse error: {exc}")

        total_errors += len(all_errs)
        total_warnings += len(warns)
        raw_reports.append(
            {
                "file": str(path),
                "errors": all_errs,
                "warnings": warns,
                "error_count": len(all_errs),
                "warning_count": len(warns),
            }
        )

    omit_warns_json = quiet or (total_errors > 0 and not all_warnings)
    if as_json:
        file_reports = [
            {
                "file": rep["file"],
                "errors": rep["errors"],
                "warnings": [] if omit_warns_json else rep["warnings"],
                "error_count": rep["error_count"],
                "warning_count": rep["warning_count"],
            }
            for rep in raw_reports
        ]
    else:
        file_reports = raw_reports
        for rep in raw_reports:
            for e in rep["errors"]:
                click.echo(f"{rep['file']}: ERROR: {e}")
            if not quiet:
                for w in rep["warnings"]:
                    click.echo(f"{rep['file']}: WARN: {w}")

    if total_errors > 0:
        if as_json:
            _emit_json(
                {
                    "ok": False,
                    "bcd": use_bcd,
                    "files": file_reports,
                    "total_errors": total_errors,
                    "total_warnings": total_warnings,
                    "results": [],
                }
            )
        else:
            click.echo(
                f"Checked {len(files)} file(s): {total_errors} error(s), {total_warnings} warning(s)."
            )
        sys.exit(EXIT_LINT)

    results: list[dict[str, Any]] = []
    for expr in calls:
        try:
            val = interp.evaluate_expression(machine, expr)
        except (interp.PPLError, interp.Unsupported) as exc:
            code, etype = _classify_exc(exc)
            _exit_error(
                f"{expr} -> ERROR: {exc}",
                code=code,
                as_json=as_json,
                error_type=etype,
                extra={"files": file_reports} if as_json else None,
            )
        formatted = interp.format_value(val)
        if as_json:
            results.append({"expr": expr, "value": json_safe(val), "formatted": formatted})
        else:
            click.echo(f"{expr} -> {formatted}")

    if as_json:
        _emit_json(
            {
                "ok": True,
                "bcd": use_bcd,
                "files": file_reports,
                "total_errors": 0,
                "total_warnings": total_warnings,
                "results": results,
            }
        )
    else:
        click.echo(
            f"Checked {len(files)} file(s): 0 error(s), {total_warnings} warning(s)."
        )


@main.command("compare")
@click.argument("files", nargs=-1, required=False, type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--call", "calls", multiple=True, required=False, help="PPL expression/call to compare (repeatable).")
@click.option("--generate-harness", is_flag=True, help="Write an HPKCMP comparison program (.ppl or .hpprgm).")
@click.option("-o", "--output", "out_path", type=click.Path(dir_okay=False, path_type=Path), default=None, help="Output file for --generate-harness.")
@click.option("--mat-file", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None, help="Compare PC answers against an exported M<mat>.hpmat file.")
@click.option("--mat", type=int, default=9, show_default=True, help="Matrix register index 0..9 used by HPKCMP.")
@click.option("--tol", type=float, default=1e-9, show_default=True, help="Relative tolerance for numeric agreement.")
@click.option("--ref-screen", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None, help="Reference 320x240 PNG for RGB565 screen diffing.")
@click.option("--screen", "screen_path", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None, help="Actual screen PNG (omit to capture live from connected G2).")
@click.option("--diff-out", type=click.Path(dir_okay=False, path_type=Path), default=None, help="Optional magenta diff-highlight PNG output path.")
@click.option("--json", "as_json", is_flag=True, help="Emit structured JSON to stdout.")
def compare_cmd(
    files: tuple[Path, ...],
    calls: tuple[str, ...],
    generate_harness: bool,
    out_path: Path | None,
    mat_file: Path | None,
    mat: int,
    tol: float,
    ref_screen: Path | None,
    screen_path: Path | None,
    diff_out: Path | None,
    as_json: bool,
) -> None:
    """Compare PC interpreter vs .hpmat results, or diff 320x240 screens in RGB565."""
    if ref_screen is not None:
        try:
            if screen_path is not None:
                actual_img: Path | tuple[int, int, list[bytes]] = screen_path
            else:
                with HPPrimeG2() as calc:
                    calc.get_info()
                    actual_img = calc.capture_screen_rgb()
            diff = compare.diff_screens_rgb565(
                ref_screen,
                actual_img,
                make_diff_png=diff_out is not None,
            )
            if diff_out is not None and diff.diff_png is not None:
                diff_out.write_bytes(diff.diff_png)
        except Exception as exc:
            code, etype = _classify_exc(exc)
            _exit_error(str(exc), code=code, as_json=as_json, error_type=etype)

        if as_json:
            payload = diff.to_dict()
            payload["ok"] = diff.equal
            payload["diff_out"] = str(diff_out) if (diff_out and diff.diff_png) else None
            _emit_json(payload)
        else:
            status = "MATCH" if diff.equal else "DIFFER"
            click.echo(
                f"Screen compare ({diff.width}x{diff.height} RGB565): {status} "
                f"({diff.diff_pixels}/{diff.total_pixels} px, {diff.diff_percent:.2f}%)"
            )
            if diff.first_diff is not None:
                click.echo(f"  first_diff={diff.first_diff}, bbox={diff.bbox}, max_channel_diff={diff.max_channel_diff}")
            if diff_out is not None and diff.diff_png is not None:
                click.echo(f"  diff image -> {diff_out}")
        if not diff.equal:
            sys.exit(EXIT_ERROR)
        return

    if not files or not calls:
        _exit_error(
            "Provide PPL FILES and --call expressions, or specify --ref-screen for RGB565 screen diffing.",
            code=EXIT_LINT,
            as_json=as_json,
            error_type="usage_error",
        )

    if not generate_harness and mat_file is None:
        _exit_error(
            "Specify --generate-harness -o FILE (to build HPKCMP) and/or --mat-file M9.hpmat (to compare results).",
            code=EXIT_LINT,
            as_json=as_json,
            error_type="usage_error",
        )

    harness_dest: Path | None = None
    if generate_harness:
        try:
            source = compare.program_source(files, calls, mat=mat)
        except (compare.CompareError, hpprgm.UnexpectedFormat, OSError) as exc:
            _exit_error(str(exc), code=EXIT_ERROR, as_json=as_json)
        harness_dest = out_path or Path(f"{compare.NAME}.ppl")
        if harness_dest.suffix.lower() == ".hpprgm":
            tpl = hpprgm.default_template_bytes()
            harness_dest.write_bytes(hpprgm.write(tpl, hpprgm.normalize_source(source)))
        else:
            harness_dest.write_text(source, encoding="utf-8")
        if not as_json:
            click.echo(f"Wrote comparison harness {harness_dest} ({len(calls)} call(s), M{mat}).")

    if mat_file is not None:
        try:
            pc_results = compare.here(files, calls)
            calc_results = compare.read_mat_results(mat_file, calls, mat=mat)
            rows = compare.verdicts(pc_results, calc_results, tol=tol)
            report_text, bad = compare.format_report(rows)
        except (compare.CompareError, numbers.UnexpectedFormat, OSError) as exc:
            _exit_error(str(exc), code=EXIT_ERROR, as_json=as_json)

        if as_json:
            _emit_json(
                {
                    "ok": bad == 0,
                    "mismatches": bad,
                    "tol": tol,
                    "harness_path": str(harness_dest) if harness_dest else None,
                    "rows": [
                        {
                            "call": expr,
                            "pc": json_safe(pc_val),
                            "calculator": json_safe(calc_val),
                            "verdict": verdict,
                        }
                        for expr, pc_val, calc_val, verdict in rows
                    ],
                }
            )
        else:
            click.echo(report_text)
        if bad:
            sys.exit(EXIT_ERROR)
    elif as_json:
        _emit_json(
            {
                "ok": True,
                "harness_path": str(harness_dest) if harness_dest else None,
                "calls": list(calls),
                "mat": mat,
            }
        )


# ------------------------------------------------------------------
# Linting, diagnostics, backups & MCP server
# ------------------------------------------------------------------


@main.command("lint")
@click.argument("files", nargs=-1, required=True, type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--quiet", is_flag=True, help="Show errors only (suppress warnings).")
@click.option("--all-warnings", is_flag=True, help="Include warning strings in JSON even when errors are present.")
@click.option("--json", "as_json", is_flag=True, help="Emit structured JSON to stdout.")
def lint_cmd(files: tuple[Path, ...], quiet: bool, all_warnings: bool, as_json: bool) -> None:
    """Run static HP Prime G2 PPL/CAS lint checks on .ppl, .txt, or .hpprgm files."""
    total_errors = 0
    total_warnings = 0
    raw_reports: list[dict[str, Any]] = []

    for path in files:
        try:
            source = read_source_file(path)
        except (UnicodeDecodeError, ValueError) as exc:
            _exit_error(
                f"Could not decode {path}: {exc}",
                code=EXIT_ERROR,
                as_json=as_json,
                error_type="decode_error",
            )
        errs, warns = lint.validate_ppl(source)
        total_errors += len(errs)
        total_warnings += len(warns)
        raw_reports.append(
            {
                "file": str(path),
                "errors": errs,
                "warnings": warns,
                "error_count": len(errs),
                "warning_count": len(warns),
            }
        )

    omit_warns_json = quiet or (total_errors > 0 and not all_warnings)
    if as_json:
        file_reports = [
            {
                "file": rep["file"],
                "errors": rep["errors"],
                "warnings": [] if omit_warns_json else rep["warnings"],
                "error_count": rep["error_count"],
                "warning_count": rep["warning_count"],
            }
            for rep in raw_reports
        ]
        _emit_json(
            {
                "ok": total_errors == 0,
                "files": file_reports,
                "total_errors": total_errors,
                "total_warnings": total_warnings,
            }
        )
    else:
        for rep in raw_reports:
            for e in rep["errors"]:
                click.echo(f"{rep['file']}: ERROR: {e}")
            if not quiet:
                for w in rep["warnings"]:
                    click.echo(f"{rep['file']}: WARN: {w}")
        click.echo(f"Checked {len(files)} file(s): {total_errors} error(s), {total_warnings} warning(s).")
    if total_errors:
        sys.exit(EXIT_LINT)


@main.command("doctor")
@click.option("--json", "as_json", is_flag=True, help="Emit structured JSON to stdout.")
def doctor_cmd(as_json: bool) -> None:
    """Check Python environment, templates, hidapi, and HP Prime G2 USB readiness."""
    if as_json:
        report = doctor.run_checks_structured(check_usb=True)
        has_failure = bool(report["has_failure"])
        _emit_json(
            {
                "ok": not has_failure,
                "usb_mode": report["usb_mode"],
                "checks": report["checks"],
            }
        )
        if has_failure:
            sys.exit(EXIT_ERROR)
        return

    results = doctor.run_checks(check_usb=True)
    text, has_failure = doctor.format_report(results)
    click.echo(text)
    if has_failure:
        sys.exit(EXIT_ERROR)


@main.command("backup")
@click.option("-o", "--output", "out_path", required=True, type=click.Path(dir_okay=False, path_type=Path), help="Destination .zip backup archive.")
@click.option("--include-settings", is_flag=True, help="Include 0x00 Settings objects in the archive.")
@click.option("--json", "as_json", is_flag=True, help="Emit structured JSON to stdout.")
def backup_cmd(out_path: Path, include_settings: bool, as_json: bool) -> None:
    """Create a full backup ZIP archive of objects on the connected HP Prime G2."""
    try:
        with HPPrimeG2() as calc:
            dev_info = calc.connect()
            objects = calc.list_objects()
        manifest = backup.write_backup_archive(
            objects,
            out_path,
            device_info=dev_info,
            include_settings=include_settings,
        )
    except Exception as exc:
        code, etype = _classify_exc(exc)
        _exit_error(str(exc), code=code, as_json=as_json, error_type=etype)

    if as_json:
        _emit_json({"ok": True, "archive": str(out_path), **manifest})
        return
    click.echo(
        f"Saved {manifest['object_count']} object(s) ({manifest['total_bytes']} bytes) -> {out_path}"
    )


@main.command("restore")
@click.argument("archive", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--type", "type_filter", default=None, help="Restore only objects matching this type.")
@click.option("--name", "name_filter", default=None, help="Restore only the object with this exact name.")
@click.option("--include-settings", is_flag=True, help="Also restore 0x00 Settings objects if present.")
@click.option("--dry-run", is_flag=True, help="Validate archive and list objects without touching USB.")
@click.option("--json", "as_json", is_flag=True, help="Emit structured JSON to stdout.")
def restore_cmd(
    archive: Path,
    type_filter: str | None,
    name_filter: str | None,
    include_settings: bool,
    dry_run: bool,
    as_json: bool,
) -> None:
    """Restore objects from a backup ZIP archive to a connected HP Prime G2."""
    target_type: int | None = None
    if type_filter is not None:
        try:
            target_type = parse_file_type(type_filter)
        except ValueError as exc:
            _exit_error(str(exc), code=EXIT_LINT, as_json=as_json, error_type="usage_error")

    try:
        _manifest, objects = backup.read_backup_archive(archive)
    except Exception as exc:
        _exit_error(str(exc), code=EXIT_ERROR, as_json=as_json, error_type="archive_error")

    selected = [
        o
        for o in objects
        if (include_settings or o.file_type != 0x00)
        and (target_type is None or o.file_type == target_type)
        and (name_filter is None or o.name == name_filter)
    ]

    if not dry_run:
        try:
            with HPPrimeG2() as calc:
                calc.connect()
                for obj in selected:
                    calc.send_object(
                        obj.file_type,
                        obj.name,
                        obj.body,
                        compress=obj.compressed,
                    )
        except Exception as exc:
            code, etype = _classify_exc(exc)
            _exit_error(str(exc), code=code, as_json=as_json, error_type=etype)

    if as_json:
        _emit_json(
            {
                "ok": True,
                "archive": str(archive),
                "dry_run": dry_run,
                "count": len(selected),
                "objects": [
                    {"name": o.name, "file_type": o.file_type, "type": o.type_name}
                    for o in selected
                ],
            }
        )
        return
    verb = "Would restore" if dry_run else "Restored"
    click.echo(f"{verb} {len(selected)} object(s) from {archive}.")


@main.command("mcp")
def mcp_cmd() -> None:
    """Run the stdio JSON-RPC MCP server exposing hpprime tools."""
    raise SystemExit(mcp_server.MCPServer().serve())


register_remote_commands(main)
register_format_commands(main)
