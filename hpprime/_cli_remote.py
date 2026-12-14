"""USB remote control & closed-loop eval CLI commands (`screen`, `press`, `type`, `eval`)."""

from __future__ import annotations

from pathlib import Path
import sys
import time
from typing import Any

import click

from hpprime import eval_usb, remote, screen_text
from hpprime._cli_common import _classify_exc, _emit_json, _exit_error
from hpprime.errors import EXIT_ERROR, EXIT_LINT


@click.command()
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
    import hpprime.cli as _cli_mod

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
            with _cli_mod.HPPrimeG2() as calc:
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


@click.command()
@click.argument("keys", nargs=-1)
@click.option("--list", "list_keys", is_flag=True, help="List all key names and codes (0..50).")
@click.option("--json", "as_json", is_flag=True, help="Emit structured JSON to stdout.")
def press(keys: tuple[str, ...], list_keys: bool, as_json: bool) -> None:
    """Press one or more keys on the connected HP Prime G2."""
    import hpprime.cli as _cli_mod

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
        with _cli_mod.HPPrimeG2() as calc:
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


@click.command("type")
@click.argument("text")
@click.option("--enter", is_flag=True, help="Press Enter after typing TEXT.")
@click.option("--json", "as_json", is_flag=True, help="Emit structured JSON to stdout.")
def type_cmd(text: str, enter: bool, as_json: bool) -> None:
    """Type ASCII letters and digits on the connected HP Prime G2."""
    import hpprime.cli as _cli_mod

    try:
        planned = remote.keys_for_text(text)
        if enter:
            planned.append("enter")
        started = time.monotonic()
        with _cli_mod.HPPrimeG2() as calc:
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


@click.command("eval")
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
    import hpprime.cli as _cli_mod

    try:
        with _cli_mod.HPPrimeG2() as calc:
            res = eval_usb.eval_on_device(
                calc,
                expr,
                mat=mat,
                timeout_s=timeout_s,
                keep_temp=keep_temp,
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

    if as_json:
        _emit_json(res.to_dict())
    else:
        click.echo(f"{res.expr} -> {res.raw_text} ({res.type_name})")
    if not res.ok:
        sys.exit(EXIT_ERROR)


def register_remote_commands(main_group: click.Group) -> None:
    """Attach `screen`, `press`, `type`, and `eval` onto ``main_group``."""
    main_group.add_command(screen)
    main_group.add_command(press)
    main_group.add_command(type_cmd)
    main_group.add_command(eval_cmd)
