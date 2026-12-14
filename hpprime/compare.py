# Adapted from JordiRigau/hp-prime-kit (MIT License, Copyright (c) 2026 Jordi Rigau)
"""Compare PC-side PPL interpreter results against HP Prime .hpmat calculator outputs."""

from __future__ import annotations

from pathlib import Path
from typing import Sequence

from hpprime import hpprgm
from hpprime.interp import Machine, evaluate_expression
from hpprime.numbers import read_hpmat

NAME = "HPKCMP"


class CompareError(Exception):
    """Raised when comparison harness generation or .hpmat comparison fails."""


def harness(calls: Sequence[str], mat: int = 9, name: str = NAME) -> str:
    """Generate a PPL wrapper function that stores numeric results in ``M<mat>``."""
    if not 0 <= mat <= 9:
        raise CompareError(f"Matrix index must be 0..9, got {mat}")
    lines = [
        f"EXPORT {name}()",
        "BEGIN",
        f"  M{mat} := MAKEMAT(0,{len(calls)},2);",
    ]
    for i, expr in enumerate(calls, 1):
        lines.append(
            f"  IFERR M{mat}({i},2) := {expr}; THEN M{mat}({i},1) := 0; "
            f"ELSE M{mat}({i},1) := 1; END;"
        )
    lines.append(f"  RETURN {len(calls)};")
    lines.append("END;")
    return "\n".join(lines) + "\n"


def _read_source(path: str | Path) -> str:
    p = Path(path)
    if p.suffix.lower() == ".hpprgm":
        return hpprgm.read(p.read_bytes())[0]
    raw = p.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16").lstrip("\ufeff")
    return raw.decode("utf-8-sig")


def program_source(
    files: Sequence[str | Path],
    calls: Sequence[str],
    mat: int = 9,
    name: str = NAME,
) -> str:
    """Combine PPL source files with the ``HPKCMP`` comparison harness."""
    parts = [_read_source(p).rstrip("\n") for p in files]
    return "\n\n".join(parts) + "\n\n" + harness(calls, mat, name)


def here(
    files: Sequence[str | Path], calls: Sequence[str]
) -> list[tuple[str, float | None, str | None]]:
    """Evaluate ``calls`` locally via the PC PPL interpreter."""
    m = Machine()
    for path in files:
        m.load_file(path)
    out: list[tuple[str, float | None, str | None]] = []
    for expr in calls:
        try:
            value = evaluate_expression(m, expr)
        except Exception as exc:
            out.append((expr, None, str(exc)))
            continue
        if isinstance(value, (float, int)) and not isinstance(value, bool):
            out.append((expr, float(value), None))
        else:
            out.append((expr, None, f"not a number: {value!r}"))
    return out


def read_mat_results(
    mat_path: str | Path, calls: Sequence[str], mat: int = 9
) -> list[tuple[float | None, str | None]]:
    """Read calculator results back from an exported ``M<mat>.hpmat`` file."""
    p = Path(mat_path)
    if not p.is_file():
        raise CompareError(f"{p} does not exist")
    rows = read_hpmat(p.read_bytes())
    if len(rows) != len(calls):
        raise CompareError(
            f"M{mat} has {len(rows)} row(s) and {len(calls)} call(s) were supplied."
        )
    out: list[tuple[float | None, str | None]] = []
    for row in rows:
        if len(row) < 2 or not row[0] or row[1] is None:
            out.append((None, "the calculator did not get a number"))
        else:
            out.append((float(row[1]), None))
    return out


def verdicts(
    pc: Sequence[tuple[str, float | None, str | None]],
    calc: Sequence[tuple[float | None, str | None]],
    tol: float = 1e-9,
) -> list[tuple[str, object, object, str]]:
    """Compare PC and calculator result lists into labeled verdict rows."""
    rows: list[tuple[str, object, object, str]] = []
    for (expr, a, ea), (b, eb) in zip(pc, calc):
        if ea and eb:
            verdict = "both refused"
        elif ea or eb:
            verdict = "ONE REFUSED"
        elif a == b:
            verdict = "same"
        else:
            assert a is not None and b is not None
            scale = max(abs(a), abs(b), 1.0)
            verdict = "same" if abs(a - b) <= tol * scale else "DIFFERENT"
        rows.append((expr, ea or a, eb or b, verdict))
    return rows


def _fmt(v: object) -> str:
    if isinstance(v, float):
        return repr(v)
    return str(v)


def format_report(
    rows: Sequence[tuple[str, object, object, str]]
) -> tuple[str, int]:
    """Render comparison verdict table -> ``(formatted_text, mismatch_count)``."""
    width = max([len(r[0]) for r in rows] + [4])
    lines = [
        "",
        f"{'call':<{width}}  {'here':<18} {'calculator':<18} ",
        f"{'-' * width}  {'-' * 18} {'-' * 18} {'-' * 12}",
    ]
    bad = 0
    for expr, a, b, verdict in rows:
        if verdict in ("DIFFERENT", "ONE REFUSED"):
            bad += 1
        lines.append(f"{expr:<{width}}  {_fmt(a):<18} {_fmt(b):<18} {verdict}")
    lines.append("")
    if bad:
        lines.append(
            f"{bad} of {len(rows)} disagree. The PC interpreter and the Prime are not the same program."
        )
    else:
        lines.append(f"{len(rows)} call(s), all agreeing.")
    return "\n".join(lines), bad
