# Adapted from JordiRigau/hp-prime-kit (MIT License, Copyright (c) 2026 Jordi Rigau)
# 320x240 RGB565 screen diffing adapted from
# golba98/hp-prime-emulator (MIT License, Copyright (c) 2024 golba98).
"""Compare PC-side PPL interpreter results and 320x240 RGB565 calculator screen captures."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Sequence

from hpprime import hpprgm, remote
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
        if isinstance(value, (float, int, Decimal)) and not isinstance(value, bool):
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


# ------------------------------------------------------------------
# 320x240 RGB565 screen diffing
# Adapted from golba98/hp-prime-emulator (MIT License, Copyright (c) 2024 golba98)
# ------------------------------------------------------------------


@dataclass(slots=True)
class ScreenDiffResult:
    """Result of comparing two HP Prime screen images in RGB565 space."""

    equal: bool
    dimensions_equal: bool
    width: int
    height: int
    total_pixels: int
    diff_pixels: int
    diff_percent: float
    first_diff: tuple[int, int] | None
    bbox: tuple[int, int, int, int] | None
    max_channel_diff: int
    diff_png: bytes | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "equal": self.equal,
            "dimensions_equal": self.dimensions_equal,
            "width": self.width,
            "height": self.height,
            "total_pixels": self.total_pixels,
            "diff_pixels": self.diff_pixels,
            "diff_percent": round(self.diff_percent, 4),
            "first_diff": list(self.first_diff) if self.first_diff is not None else None,
            "bbox": list(self.bbox) if self.bbox is not None else None,
            "max_channel_diff": self.max_channel_diff,
        }


def rgb888_to_rgb565(r: int, g: int, b: int) -> int:
    """Quantize 8-bit RGB channels to 16-bit RGB565."""
    return ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)


def _as_rgb_image(
    img: bytes | str | Path | tuple[int, int, list[bytes]],
) -> tuple[int, int, list[bytes]]:
    if isinstance(img, tuple):
        return img
    if isinstance(img, (str, Path)):
        return remote.read_rgb_png(Path(img).read_bytes())
    return remote.read_rgb_png(img)


def diff_screens_rgb565(
    img_a: bytes | str | Path | tuple[int, int, list[bytes]],
    img_b: bytes | str | Path | tuple[int, int, list[bytes]],
    *,
    make_diff_png: bool = False,
) -> ScreenDiffResult:
    """Compare two calculator screenshots in exact RGB565 space and optionally render a magenta diff PNG."""
    wa, ha, rows_a = _as_rgb_image(img_a)
    wb, hb, rows_b = _as_rgb_image(img_b)

    if wa != wb or ha != hb:
        total = max(wa * ha, wb * hb)
        return ScreenDiffResult(
            equal=False,
            dimensions_equal=False,
            width=max(wa, wb),
            height=max(ha, hb),
            total_pixels=total,
            diff_pixels=total,
            diff_percent=100.0 if total else 0.0,
            first_diff=None,
            bbox=None,
            max_channel_diff=255,
            diff_png=None,
        )

    diff_pixels = 0
    first_diff: tuple[int, int] | None = None
    min_x = wa
    min_y = ha
    max_x = -1
    max_y = -1
    max_ch = 0
    diff_rows: list[bytes] = []

    for y in range(ha):
        ra_row = rows_a[y]
        rb_row = rows_b[y]
        out_row = bytearray(wa * 3) if make_diff_png else None
        for x in range(wa):
            idx = 3 * x
            r1, g1, b1 = ra_row[idx], ra_row[idx + 1], ra_row[idx + 2]
            r2, g2, b2 = rb_row[idx], rb_row[idx + 1], rb_row[idx + 2]
            if rgb888_to_rgb565(r1, g1, b1) != rgb888_to_rgb565(r2, g2, b2):
                diff_pixels += 1
                if first_diff is None:
                    first_diff = (x, y)
                if x < min_x:
                    min_x = x
                if x > max_x:
                    max_x = x
                if y < min_y:
                    min_y = y
                if y > max_y:
                    max_y = y
                ch = max(abs(r1 - r2), abs(g1 - g2), abs(b1 - b2))
                if ch > max_ch:
                    max_ch = ch
                if out_row is not None:
                    out_row[idx] = 255
                    out_row[idx + 1] = 0
                    out_row[idx + 2] = 255
            elif out_row is not None:
                lum = (r1 * 30 + g1 * 59 + b1 * 11) // 285
                out_row[idx] = lum
                out_row[idx + 1] = lum
                out_row[idx + 2] = lum
        if out_row is not None:
            diff_rows.append(bytes(out_row))

    total_pixels = wa * ha
    diff_pct = (diff_pixels / total_pixels * 100.0) if total_pixels else 0.0
    bbox = (min_x, min_y, max_x, max_y) if diff_pixels > 0 else None
    diff_png = remote.encode_rgb_png(wa, ha, diff_rows) if make_diff_png else None
    return ScreenDiffResult(
        equal=diff_pixels == 0,
        dimensions_equal=True,
        width=wa,
        height=ha,
        total_pixels=total_pixels,
        diff_pixels=diff_pixels,
        diff_percent=diff_pct,
        first_diff=first_diff,
        bbox=bbox,
        max_channel_diff=max_ch,
        diff_png=diff_png,
    )
