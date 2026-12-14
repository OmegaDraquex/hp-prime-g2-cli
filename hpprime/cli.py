"""Command-line interface for communicating with the HP Prime G2 over USB HID."""

from __future__ import annotations

from decimal import Decimal
import json
import os
from pathlib import Path
import sys
import time
from typing import Any

import click

from hpprime import (
    appdir,
    backup,
    compare,
    doctor,
    eval_usb,
    hpprgm,
    interp,
    lint,
    mcp_server,
    numbers,
    remote,
    screen_text,
)
from hpprime.errors import EXIT_ERROR, EXIT_LINT, EXIT_OK, EXIT_USB, USBDeviceError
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


def _should_disable_color(as_json: bool = False) -> bool:
    if as_json or os.environ.get("NO_COLOR"):
        return True
    try:
        return not sys.stdout.isatty()
    except Exception:
        return True


def _json_safe(v: object) -> object:
    if isinstance(v, Decimal):
        return float(v) if -307 <= v.adjusted() <= 307 else str(v)
    if isinstance(v, interp.Matrix):
        return [[_json_safe(c) for c in row] for row in v.rows]
    if isinstance(v, list):
        return [_json_safe(x) for x in v]
    if isinstance(v, dict):
        return {str(k): _json_safe(val) for k, val in v.items()}
    return v


def _emit_json(payload: dict[str, Any]) -> None:
    click.echo(json.dumps(payload), color=False)


def _classify_exc(exc: BaseException) -> tuple[int, str]:
    if isinstance(exc, USBDeviceError):
        return EXIT_USB, exc.error_type
    if isinstance(exc, click.UsageError):
        return EXIT_LINT, "usage_error"
    if isinstance(exc, interp.PPLError):
        msg = str(exc).lower()
        if any(
            k in msg
            for k in (
                "expected ",
                "unexpected ",
                "unterminated",
                "does not compile",
                "syntax",
            )
        ):
            return EXIT_LINT, "syntax_error"
        return EXIT_ERROR, "runtime_error"
    return EXIT_ERROR, type(exc).__name__


def _exit_error(
    message: str,
    *,
    code: int = EXIT_ERROR,
    as_json: bool = False,
    error_type: str = "error",
    extra: dict[str, Any] | None = None,
) -> None:
    if as_json:
        payload: dict[str, Any] = {
            "ok": False,
            "error": message,
            "error_type": error_type,
            "exit_code": code,
        }
        if extra:
            payload.update(extra)
        _emit_json(payload)
    else:
        click.echo(f"Error: {message}", err=True, color=False)
    sys.exit(code)


def _read_source_file(path: Path) -> str:
    if path.suffix.lower() == ".hpprgm":
        try:
            text, _, _, _ = hpprgm.read(path.read_bytes())
            return text
        except hpprgm.UnexpectedFormat as exc:
            raise ValueError(f"Could not read {path}: {exc}") from exc
    data = path.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    return data.decode("utf-8-sig")


def _normalize_source(text: str) -> str:
    return text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")


def _detect_send_type(path: Path, explicit_type: str | None) -> int:
    if explicit_type is not None:
        return parse_file_type(explicit_type)
    if path.is_dir():
        return TYPE_APP
    suf = path.suffix.lower()
    if suf in (".hpappdir", ".hpapp"):
        return TYPE_APP
    if suf == ".hpmat":
        return TYPE_MATRIX
    if suf == ".hplist":
        return TYPE_LIST
    if suf == ".hpnote":
        return TYPE_NOTE
    return TYPE_PROGRAM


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
            source = _read_source_file(filepath)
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
                    note_bytes = _normalize_source(note_bytes.decode("utf-8-sig")).encode("utf-16le") + b"\x00\x00"
                calc.send_object(TYPE_NOTE, name, note_bytes, compress=compress)
            else:
                calc.send_object(file_type, name, filepath.read_bytes(), compress=compress)

            if verify:
                objects = calc.list_objects()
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
            expected = _normalize_source(source)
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
        _emit_json(
            {
                "ok": True,
                "name": name,
                "file_type": file_type,
                "source_path": str(filepath),
                "verified": verify,
                "crc_ok": verified_crc_ok,
                "backup_path": str(backup_saved) if backup_saved else None,
            }
        )
        return

    if file_type == TYPE_PROGRAM:
        click.echo(f"Sent program {name!r} ({len(source)} chars) from {filepath}.")
    else:
        click.echo(f"Sent object {name!r} (type 0x{file_type:02x}) from {filepath}.")
    if verify:
        click.echo(f"Verified {name!r} on calculator (CRC={'OK' if verified_crc_ok else 'FAIL'}).")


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
# USB remote control & deterministic LCD extraction: screen, press, type, eval
# ------------------------------------------------------------------


@main.command()
@click.option(
    "-o",
    "--output",
    "out_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Output PNG file path (defaults to screen.png when capturing from USB).",
)
@click.option("--text", "extract_text", is_flag=True, help="Deterministically extract LCD text, softkeys, and Syntax Error info.")
@click.option(
    "--from-file",
    "from_file",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    help="Inspect an existing PNG file offline without connecting over USB.",
)
@click.option("--json", "as_json", is_flag=True, help="Emit structured JSON to stdout.")
def screen(
    out_path: Path | None,
    extract_text: bool,
    from_file: Path | None,
    as_json: bool,
) -> None:
    """Capture the connected HP Prime G2 screen (or extract text from an LCD PNG)."""
    started = time.monotonic()
    try:
        if from_file is not None:
            raw_bytes = from_file.read_bytes()
            width, height, rgb_rows = remote.read_rgb_png(raw_bytes)
            png_bytes = raw_bytes
            if out_path is not None:
                out_path.write_bytes(remote.encode_rgb_png(width, height, rgb_rows))
        else:
            dest = out_path or Path("screen.png")
            with HPPrimeG2() as calc:
                calc.get_info()
                width, height, png_bytes = calc.capture_screen_png()
            dest.write_bytes(png_bytes)
            out_path = dest
        took = time.monotonic() - started
        text_res = (
            screen_text.extract_screen_text(png_bytes) if extract_text else None
        )
    except Exception as exc:
        code, etype = _classify_exc(exc)
        _exit_error(str(exc), code=code, as_json=as_json, error_type=etype)

    if as_json:
        payload: dict[str, Any] = {
            "ok": True,
            "width": width,
            "height": height,
            "elapsed_s": round(took, 3),
            "output_path": str(out_path) if out_path is not None else None,
            "source_path": str(from_file) if from_file is not None else None,
        }
        if text_res is not None:
            payload["text"] = text_res.to_dict()
        _emit_json(payload)
        return

    if out_path is not None:
        click.echo(f"{out_path}: {width}x{height}, {took:.1f} s")
    elif from_file is not None:
        click.echo(f"{from_file}: {width}x{height}, {took:.1f} s")
    if text_res is not None:
        click.echo(text_res.raw_text)


@main.command()
@click.argument("keys", nargs=-1)
@click.option("--list", "list_keys", is_flag=True, help="List all key names and codes (0..50).")
@click.option("--json", "as_json", is_flag=True, help="Emit structured JSON to stdout.")
def press(keys: tuple[str, ...], list_keys: bool, as_json: bool) -> None:
    """Press one or more keys on the connected HP Prime G2."""
    if list_keys:
        if as_json:
            _emit_json({"ok": True, "keys": dict(remote.KEYS)})
            return
        for name, code in remote.KEYS.items():
            click.echo(f"{code:2d}  {name}")
        return
    if not keys:
        _exit_error(
            "Provide one or more key names/codes, or pass --list.",
            code=EXIT_LINT,
            as_json=as_json,
            error_type="usage_error",
        )
    try:
        codes = [remote.key_code(k) for k in keys]
        started = time.monotonic()
        with HPPrimeG2() as calc:
            calc.get_info()
            calc.press_keys(keys)
        took = time.monotonic() - started
    except Exception as exc:
        code, etype = _classify_exc(exc)
        _exit_error(str(exc), code=code, as_json=as_json, error_type=etype)

    if as_json:
        _emit_json(
            {
                "ok": True,
                "keys": list(keys),
                "codes": codes,
                "elapsed_s": round(took, 3),
            }
        )
        return
    click.echo(f"Sent {len(keys)} key(s) in {took:.1f} s: {' '.join(keys)}")


@main.command("type")
@click.argument("text")
@click.option("--enter", is_flag=True, help="Press Enter after typing TEXT.")
@click.option("--json", "as_json", is_flag=True, help="Emit structured JSON to stdout.")
def type_cmd(text: str, enter: bool, as_json: bool) -> None:
    """Type ASCII letters and digits on the connected HP Prime G2."""
    try:
        planned = remote.keys_for_text(text)
        if enter:
            planned.append("enter")
        started = time.monotonic()
        with HPPrimeG2() as calc:
            calc.get_info()
            sent = calc.type_text(text, press_enter=enter)
        took = time.monotonic() - started
    except Exception as exc:
        code, etype = _classify_exc(exc)
        _exit_error(str(exc), code=code, as_json=as_json, error_type=etype)

    if as_json:
        _emit_json(
            {
                "ok": True,
                "text": text,
                "enter": enter,
                "keys": sent,
                "elapsed_s": round(took, 3),
            }
        )
        return
    suffix = " and Enter" if enter else ""
    click.echo(f"Typed {text}{suffix}: {len(sent)} key(s) in {took:.1f} s")


@main.command("eval")
@click.argument("expr")
@click.option("--mat", type=int, default=9, show_default=True, help="Scratch matrix register M0..M9.")
@click.option("--timeout", "timeout_s", type=float, default=8.0, show_default=True, help="Execution timeout in seconds.")
@click.option("--keep-temp", is_flag=True, help="Keep temporary HPQEVAL program and M<mat> register.")
@click.option("--json", "as_json", is_flag=True, help="Emit structured JSON to stdout.")
def eval_cmd(
    expr: str,
    mat: int,
    timeout_s: float,
    keep_temp: bool,
    as_json: bool,
) -> None:
    """Execute a PPL expression or call on a connected HP Prime G2 and return the typed result."""
    try:
        with HPPrimeG2() as calc:
            res = eval_usb.eval_on_device(
                calc,
                expr,
                mat=mat,
                timeout_s=timeout_s,
                keep_temp=keep_temp,
            )
    except Exception as exc:
        code, etype = _classify_exc(exc)
        _exit_error(str(exc), code=code, as_json=as_json, error_type=etype)

    if as_json:
        _emit_json(res.to_dict())
    else:
        click.echo(f"{res.expr} -> {res.raw_text} ({res.type_name})")
    if not res.ok:
        sys.exit(EXIT_ERROR)


# ------------------------------------------------------------------
# PC-side PPL interpreter & comparison (PPL + RGB565 screen diff)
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
            results.append({"expr": expr, "value": _json_safe(res), "formatted": formatted})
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
                            "pc": _json_safe(pc_val),
                            "calculator": _json_safe(calc_val),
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
# Grouped binary format commands: prgm, app, matrix
# ------------------------------------------------------------------


@main.group()
def prgm() -> None:
    """Read, write, and verify .hpprgm binary containers."""


@prgm.command("read")
@click.argument("filepath", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", "out_path", type=click.Path(dir_okay=False, path_type=Path), default=None)
def prgm_read(filepath: Path, out_path: Path | None) -> None:
    """Extract PPL source from a .hpprgm file."""
    try:
        data = filepath.read_bytes()
        txt, _lens, start, _end = hpprgm.read(data)
    except hpprgm.UnexpectedFormat as exc:
        raise click.ClickException(str(exc)) from exc

    if out_path is not None:
        out_path.write_text(txt, encoding="utf-8", newline="\n")
        click.echo(f"{filepath.name}: {len(data)} bytes, source {len(txt)} chars -> {out_path}")
    else:
        sys.stdout.write(txt)
        if txt and not txt.endswith("\n"):
            sys.stdout.write("\n")


@prgm.command("write")
@click.argument("source_path", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", "out_path", required=True, type=click.Path(dir_okay=False, path_type=Path), help="Destination .hpprgm path.")
@click.option("-t", "--template", "template_path", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None, help="Custom .hpprgm template.")
@click.option("--force", is_flag=True, help="Allow overwriting a template that carries a compiled block.")
def prgm_write(
    source_path: Path,
    out_path: Path,
    template_path: Path | None,
    force: bool,
) -> None:
    """Package a PPL source file into a .hpprgm container."""
    try:
        tpl = template_path.read_bytes() if template_path else hpprgm.default_template_bytes()
        _, _, start, _ = hpprgm.read(tpl)
        if hpprgm.has_compiled_block(tpl, start) and not force:
            raise click.ClickException(
                f"Template carries a {start - hpprgm.HEADER_END}-byte compiled block; "
                "use a bare code template or pass --force."
            )
        source = hpprgm.normalize_source(_read_source_file(source_path))
        out = hpprgm.write(tpl, source)
        if hpprgm.read(out)[0] != source:
            raise click.ClickException("Round-trip verification failed after writing .hpprgm.")
        out_path.write_bytes(out)
    except (hpprgm.UnexpectedFormat, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(f"{source_path} -> {out_path} ({len(out)} bytes)")


@prgm.command("verify")
@click.argument("filepath", type=click.Path(exists=True, dir_okay=False, path_type=Path))
def prgm_verify(filepath: Path) -> None:
    """Verify .hpprgm container structure by round-tripping its source."""
    try:
        data = filepath.read_bytes()
        txt, _lens, _start, _end = hpprgm.read(data)
        rebuilt = hpprgm.write(data, txt)
    except hpprgm.UnexpectedFormat as exc:
        raise click.ClickException(str(exc)) from exc
    if rebuilt == data:
        click.echo(f"round-trip {filepath.name}: IDENTICAL ({len(data)} bytes)")
    else:
        raise click.ClickException(
            f"round-trip {filepath.name}: DIFFERS (original {len(data)} bytes, rebuilt {len(rebuilt)} bytes)"
        )


@main.group()
def app() -> None:
    """Build and verify .hpappdir application folders."""


@app.command("build")
@click.argument("name")
@click.argument("inputs", nargs=-1, type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--icon", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None, help="Optional icon.png file.")
@click.option("--ppl", "is_ppl", is_flag=True, help="Build a PPL app using a PPL source input.")
@click.option("-t", "--template", "template_path", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None, help="Custom .hpprgm template for --ppl.")
@click.option("--base", "descriptor", default=None, help="Base descriptor: 'python', 'blank', or a custom .hpapp path.")
@click.option("-o", "--dir", "out_dir", type=click.Path(file_okay=False, path_type=Path), default=Path("."), show_default=True, help="Parent directory for <NAME>.hpappdir.")
@click.option("--allow", default="", help="Comma-separated modules allowed outside Prime MicroPython.")
@click.option("--quiet", is_flag=True, help="Suppress per-file build output.")
def app_build(
    name: str,
    inputs: tuple[Path, ...],
    icon: Path | None,
    is_ppl: bool,
    template_path: Path | None,
    descriptor: str | None,
    out_dir: Path,
    allow: str,
    quiet: bool,
) -> None:
    """Build a <NAME>.hpappdir folder from Python modules or a PPL source."""
    modules = [p for p in inputs if p.suffix.lower() == ".py"]
    ppl_sources = [p for p in inputs if p.suffix.lower() != ".py"]
    desc = descriptor or ("blank" if is_ppl else "python")
    if is_ppl and not ppl_sources:
        raise click.UsageError("--ppl requires a PPL source file among INPUTS.")

    try:
        folder = appdir.build(
            name,
            modules,
            icon=icon,
            base=out_dir,
            quiet=quiet,
            descriptor=desc,
        )
        if is_ppl:
            written = appdir.put_ppl_program(folder, name, ppl_sources[0], template=template_path)
            if not quiet:
                click.echo(f"{Path(written).name:<24} {Path(written).stat().st_size:7d} B   from {ppl_sources[0]}")
    except (appdir.AppError, hpprgm.UnexpectedFormat) as exc:
        raise click.ClickException(str(exc)) from exc

    allowed = [x.strip() for x in allow.split(",") if x.strip()]
    for mod_path, mod_name in appdir.check_imports(modules, allowed):
        click.echo(
            f"WARNING: {Path(mod_path).name} imports {mod_name!r}, which Prime MicroPython lacks."
        )
    for mod_path, line in appdir.check_mouse(modules):
        click.echo(
            f"WARNING: {Path(mod_path).name}:{line} passes raw MOUSE to Python eval; flatten in PPL first."
        )
    if not quiet:
        click.echo(f"Built {folder}")


@app.command("check")
@click.argument("folder", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.argument("inputs", nargs=-1, type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--icon", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None, help="Expected icon.png file.")
@click.option("--base", "descriptor", default=None, help="Expected descriptor: 'python', 'blank', or .hpapp path.")
def app_check(
    folder: Path,
    inputs: tuple[Path, ...],
    icon: Path | None,
    descriptor: str | None,
) -> None:
    """Check an existing .hpappdir against its source files and templates."""
    modules = [p for p in inputs if p.suffix.lower() == ".py"]
    ppl_sources = [p for p in inputs if p.suffix.lower() != ".py"]
    ppl_src = ppl_sources[0] if ppl_sources else None
    try:
        issues = appdir.check(
            folder,
            modules,
            icon=icon,
            descriptor=descriptor,
            ppl_source=ppl_src,
        )
    except appdir.AppError as exc:
        raise click.ClickException(str(exc)) from exc

    for rel, why in issues:
        click.echo(f"{rel}: {why}")
    click.echo(f"{folder}: {len(issues)} difference(s)")
    if issues:
        sys.exit(1)


@main.group()
def matrix() -> None:
    """Read, write, and inspect .hpmat files and compiled symbol blocks."""


@matrix.command("read")
@click.argument("filepath", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", "out_path", type=click.Path(dir_okay=False, path_type=Path), default=None)
def matrix_read(filepath: Path, out_path: Path | None) -> None:
    """Read an .hpmat file to stdout or CSV."""
    try:
        mat = numbers.read_hpmat(filepath.read_bytes())
    except numbers.UnexpectedFormat as exc:
        raise click.ClickException(str(exc)) from exc

    lines = [",".join(repr(x) for x in row) for row in mat]
    if out_path is not None:
        out_path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
        click.echo(f"{filepath.name}: {len(mat)} x {len(mat[0])} -> {out_path}")
    else:
        click.echo(f"{filepath.name}: {len(mat)} x {len(mat[0])}")
        for line in lines:
            click.echo(line)


@matrix.command("write")
@click.argument("csv_path", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", "out_path", required=True, type=click.Path(dir_okay=False, path_type=Path), help="Destination .hpmat path.")
def matrix_write(csv_path: Path, out_path: Path) -> None:
    """Convert a CSV/semicolon-delimited matrix file to .hpmat."""
    try:
        mat = numbers.read_csv_matrix(csv_path)
        data = numbers.write_hpmat(mat)
    except (numbers.UnexpectedFormat, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc
    out_path.write_bytes(data)
    click.echo(f"{csv_path} -> {out_path} ({len(mat)} x {len(mat[0])}, {len(data)} bytes)")


@matrix.command("nums")
@click.argument("filepath", type=click.Path(exists=True, dir_okay=False, path_type=Path))
def matrix_nums(filepath: Path) -> None:
    """Inspect matrices and globals in a .hpprgm compiled symbol block."""
    try:
        data = filepath.read_bytes()
        _, _, start, _ = hpprgm.read(data)
        if not hpprgm.has_compiled_block(data, start):
            click.echo(f"{filepath.name} carries no compiled block")
            return
        syms = numbers.symbols(data)
    except (hpprgm.UnexpectedFormat, numbers.UnexpectedFormat) as exc:
        raise click.ClickException(str(exc)) from exc

    mats = [s for s in syms if s.kind == "matrix"]
    total_nums = sum(s.rows * s.cols for s in mats)
    click.echo(
        f"{filepath.name}: {start - hpprgm.HEADER_END}-byte block, {len(syms)} symbol(s), "
        f"{len(mats)} matrix/matrices, {total_nums} numbers"
    )
    for s in syms:
        if s.kind == "matrix":
            head = ", ".join(repr(x) for x in (s.value[0][:4] if s.value else []))
            click.echo(f"  {s.name:<24} {s.rows:5d} x {s.cols:<4d}  starts with {head}")
        else:
            click.echo(f"  {s.name:<24} {s.kind}")


# ------------------------------------------------------------------
# Linting, diagnostics, backups & MCP server
# ------------------------------------------------------------------


@main.command("lint")
@click.argument("files", nargs=-1, required=True, type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--quiet", is_flag=True, help="Show errors only (suppress warnings).")
@click.option("--json", "as_json", is_flag=True, help="Emit structured JSON to stdout.")
def lint_cmd(files: tuple[Path, ...], quiet: bool, as_json: bool) -> None:
    """Run static HP Prime G2 PPL/CAS lint checks on .ppl, .txt, or .hpprgm files."""
    total_errors = 0
    total_warnings = 0
    file_reports: list[dict[str, Any]] = []

    for path in files:
        try:
            source = _read_source_file(path)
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
        if as_json:
            file_reports.append(
                {
                    "file": str(path),
                    "errors": errs,
                    "warnings": [] if quiet else warns,
                    "error_count": len(errs),
                    "warning_count": len(warns),
                }
            )
        else:
            for e in errs:
                click.echo(f"{path}: ERROR: {e}")
            if not quiet:
                for w in warns:
                    click.echo(f"{path}: WARN: {w}")

    if as_json:
        _emit_json(
            {
                "ok": total_errors == 0,
                "files": file_reports,
                "total_errors": total_errors,
                "total_warnings": total_warnings,
            }
        )
    else:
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
