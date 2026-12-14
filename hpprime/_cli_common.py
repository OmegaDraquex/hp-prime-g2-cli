"""Shared CLI helpers for hpprime commands."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
from typing import Any

import click

from hpprime import eval_usb, interp
from hpprime.errors import EXIT_ERROR, EXIT_LINT, EXIT_USB, USBDeviceError
from hpprime.files import (
    TYPE_APP,
    TYPE_LIST,
    TYPE_MATRIX,
    TYPE_NOTE,
    TYPE_PROGRAM,
    parse_file_type,
)


def _should_disable_color(as_json: bool = False) -> bool:
    if as_json or os.environ.get("NO_COLOR"):
        return True
    try:
        return not sys.stdout.isatty()
    except Exception:
        return True


def _emit_json(payload: dict[str, Any]) -> None:
    click.echo(json.dumps(payload), color=False)


def _classify_exc(exc: BaseException) -> tuple[int, str]:
    if isinstance(exc, USBDeviceError):
        return EXIT_USB, exc.error_type
    if isinstance(exc, eval_usb.EvalTimeoutError):
        return EXIT_ERROR, "eval_timeout"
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
