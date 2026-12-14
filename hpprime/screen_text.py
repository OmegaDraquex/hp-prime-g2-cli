"""Deterministic 320x240 RGB565 LCD text and Syntax Error extractor for HP Prime G2."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
import re

from hpprime import remote

# Clean-room 5x7 ASCII bitmap font (MSB=left col bit 4, LSB=right col bit 0; 7 rows).
FONT_5X7: dict[str, tuple[int, ...]] = {
    " ": (0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00),
    "!": (0x04, 0x04, 0x04, 0x04, 0x04, 0x00, 0x04),
    '"': (0x0A, 0x0A, 0x00, 0x00, 0x00, 0x00, 0x00),
    "#": (0x0A, 0x1F, 0x0A, 0x0A, 0x1F, 0x0A, 0x00),
    "$": (0x04, 0x0F, 0x14, 0x0E, 0x05, 0x1E, 0x04),
    "%": (0x18, 0x19, 0x02, 0x04, 0x08, 0x13, 0x03),
    "&": (0x0C, 0x12, 0x14, 0x08, 0x15, 0x12, 0x0D),
    "'": (0x04, 0x04, 0x08, 0x00, 0x00, 0x00, 0x00),
    "(": (0x02, 0x04, 0x08, 0x08, 0x08, 0x04, 0x02),
    ")": (0x08, 0x04, 0x02, 0x02, 0x02, 0x04, 0x08),
    "*": (0x00, 0x0A, 0x04, 0x1F, 0x04, 0x0A, 0x00),
    "+": (0x00, 0x04, 0x04, 0x1F, 0x04, 0x04, 0x00),
    ",": (0x00, 0x00, 0x00, 0x00, 0x04, 0x04, 0x08),
    "-": (0x00, 0x00, 0x00, 0x1F, 0x00, 0x00, 0x00),
    ".": (0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x04),
    "/": (0x01, 0x01, 0x02, 0x04, 0x08, 0x10, 0x10),
    "0": (0x0E, 0x11, 0x13, 0x15, 0x19, 0x11, 0x0E),
    "1": (0x04, 0x0C, 0x04, 0x04, 0x04, 0x04, 0x0E),
    "2": (0x0E, 0x11, 0x01, 0x06, 0x08, 0x10, 0x1F),
    "3": (0x1F, 0x01, 0x02, 0x06, 0x01, 0x11, 0x0E),
    "4": (0x02, 0x06, 0x0A, 0x12, 0x1F, 0x02, 0x02),
    "5": (0x1F, 0x10, 0x1E, 0x01, 0x01, 0x11, 0x0E),
    "6": (0x06, 0x08, 0x10, 0x1E, 0x11, 0x11, 0x0E),
    "7": (0x1F, 0x01, 0x02, 0x04, 0x08, 0x08, 0x08),
    "8": (0x0E, 0x11, 0x11, 0x0E, 0x11, 0x11, 0x0E),
    "9": (0x0E, 0x11, 0x11, 0x0F, 0x01, 0x02, 0x0C),
    ":": (0x00, 0x04, 0x00, 0x00, 0x00, 0x04, 0x00),
    ";": (0x00, 0x04, 0x00, 0x00, 0x04, 0x04, 0x08),
    "<": (0x02, 0x04, 0x08, 0x10, 0x08, 0x04, 0x02),
    "=": (0x00, 0x00, 0x1F, 0x00, 0x1F, 0x00, 0x00),
    ">": (0x08, 0x04, 0x02, 0x01, 0x02, 0x04, 0x08),
    "?": (0x0E, 0x11, 0x01, 0x02, 0x04, 0x00, 0x04),
    "@": (0x0E, 0x11, 0x17, 0x15, 0x17, 0x10, 0x0E),
    "A": (0x0E, 0x11, 0x11, 0x1F, 0x11, 0x11, 0x11),
    "B": (0x1E, 0x11, 0x11, 0x1E, 0x11, 0x11, 0x1E),
    "C": (0x0E, 0x11, 0x10, 0x10, 0x10, 0x11, 0x0E),
    "D": (0x1C, 0x12, 0x11, 0x11, 0x11, 0x12, 0x1C),
    "E": (0x1F, 0x10, 0x10, 0x1E, 0x10, 0x10, 0x1F),
    "F": (0x1F, 0x10, 0x10, 0x1E, 0x10, 0x10, 0x10),
    "G": (0x0E, 0x11, 0x10, 0x17, 0x11, 0x11, 0x0F),
    "H": (0x11, 0x11, 0x11, 0x1F, 0x11, 0x11, 0x11),
    "I": (0x0E, 0x04, 0x04, 0x04, 0x04, 0x04, 0x0E),
    "J": (0x07, 0x02, 0x02, 0x02, 0x02, 0x12, 0x0C),
    "K": (0x11, 0x12, 0x14, 0x18, 0x14, 0x12, 0x11),
    "L": (0x10, 0x10, 0x10, 0x10, 0x10, 0x10, 0x1F),
    "M": (0x11, 0x1B, 0x15, 0x15, 0x11, 0x11, 0x11),
    "N": (0x11, 0x11, 0x19, 0x15, 0x13, 0x11, 0x11),
    "O": (0x0E, 0x11, 0x11, 0x11, 0x11, 0x11, 0x0E),
    "P": (0x1E, 0x11, 0x11, 0x1E, 0x10, 0x10, 0x10),
    "Q": (0x0E, 0x11, 0x11, 0x11, 0x15, 0x12, 0x0D),
    "R": (0x1E, 0x11, 0x11, 0x1E, 0x14, 0x12, 0x11),
    "S": (0x0F, 0x10, 0x10, 0x0E, 0x01, 0x01, 0x1E),
    "T": (0x1F, 0x04, 0x04, 0x04, 0x04, 0x04, 0x04),
    "U": (0x11, 0x11, 0x11, 0x11, 0x11, 0x11, 0x0E),
    "V": (0x11, 0x11, 0x11, 0x11, 0x11, 0x0A, 0x04),
    "W": (0x11, 0x11, 0x11, 0x15, 0x15, 0x1B, 0x11),
    "X": (0x11, 0x11, 0x0A, 0x04, 0x0A, 0x11, 0x11),
    "Y": (0x11, 0x11, 0x0A, 0x04, 0x04, 0x04, 0x04),
    "Z": (0x1F, 0x01, 0x02, 0x04, 0x08, 0x10, 0x1F),
    "[": (0x0E, 0x08, 0x08, 0x08, 0x08, 0x08, 0x0E),
    "\\": (0x10, 0x10, 0x08, 0x04, 0x02, 0x01, 0x01),
    "]": (0x0E, 0x02, 0x02, 0x02, 0x02, 0x02, 0x0E),
    "^": (0x04, 0x0A, 0x11, 0x00, 0x00, 0x00, 0x00),
    "_": (0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x1F),
    "a": (0x00, 0x00, 0x0E, 0x01, 0x0F, 0x11, 0x0F),
    "b": (0x10, 0x10, 0x16, 0x19, 0x11, 0x11, 0x1E),
    "c": (0x00, 0x00, 0x0E, 0x10, 0x10, 0x11, 0x0E),
    "d": (0x01, 0x01, 0x0D, 0x13, 0x11, 0x11, 0x0F),
    "e": (0x00, 0x00, 0x0E, 0x11, 0x1F, 0x10, 0x0E),
    "f": (0x06, 0x09, 0x08, 0x1C, 0x08, 0x08, 0x08),
    "g": (0x00, 0x0F, 0x11, 0x11, 0x0F, 0x01, 0x0E),
    "h": (0x10, 0x10, 0x16, 0x19, 0x11, 0x11, 0x11),
    "i": (0x04, 0x00, 0x0C, 0x04, 0x04, 0x04, 0x0E),
    "j": (0x02, 0x00, 0x06, 0x02, 0x02, 0x12, 0x0C),
    "k": (0x10, 0x10, 0x12, 0x14, 0x18, 0x14, 0x12),
    "l": (0x0C, 0x04, 0x04, 0x04, 0x04, 0x04, 0x0E),
    "m": (0x00, 0x00, 0x1A, 0x15, 0x15, 0x15, 0x15),
    "n": (0x00, 0x00, 0x16, 0x19, 0x11, 0x11, 0x11),
    "o": (0x00, 0x00, 0x0E, 0x11, 0x11, 0x11, 0x0E),
    "p": (0x00, 0x00, 0x1E, 0x11, 0x1E, 0x10, 0x10),
    "q": (0x00, 0x00, 0x0F, 0x11, 0x0F, 0x01, 0x01),
    "r": (0x00, 0x00, 0x16, 0x19, 0x10, 0x10, 0x10),
    "s": (0x00, 0x00, 0x0F, 0x10, 0x0E, 0x01, 0x1E),
    "t": (0x08, 0x08, 0x1C, 0x08, 0x08, 0x09, 0x06),
    "u": (0x00, 0x00, 0x11, 0x11, 0x11, 0x13, 0x0D),
    "v": (0x00, 0x00, 0x11, 0x11, 0x11, 0x0A, 0x04),
    "w": (0x00, 0x00, 0x11, 0x11, 0x15, 0x15, 0x0A),
    "x": (0x00, 0x00, 0x11, 0x0A, 0x04, 0x0A, 0x11),
    "y": (0x00, 0x00, 0x11, 0x11, 0x0F, 0x01, 0x0E),
    "z": (0x00, 0x00, 0x1F, 0x02, 0x04, 0x08, 0x1F),
    "{": (0x02, 0x04, 0x04, 0x08, 0x04, 0x04, 0x02),
    "|": (0x04, 0x04, 0x04, 0x04, 0x04, 0x04, 0x04),
    "}": (0x08, 0x04, 0x04, 0x02, 0x04, 0x04, 0x08),
    "~": (0x00, 0x00, 0x0A, 0x15, 0x00, 0x00, 0x00),
}

# Precomputed cropped template bitmaps (width, aspect, bits_7xW) for matching.
_TEMPLATE_CACHE: list[tuple[str, int, float, list[list[int]]]] = []


def _build_template_cache() -> list[tuple[str, int, float, list[list[int]]]]:
    if _TEMPLATE_CACHE:
        return _TEMPLATE_CACHE
    for ch, rows in FONT_5X7.items():
        if ch == " ":
            continue
        active_cols = [
            c for c in range(5) if any((rows[r] >> (4 - c)) & 1 for r in range(7))
        ]
        if not active_cols:
            continue
        c0, c1 = active_cols[0], active_cols[-1] + 1
        tw = c1 - c0
        grid = [
            [((rows[r] >> (4 - c)) & 1) for c in range(c0, c1)]
            for r in range(7)
        ]
        _TEMPLATE_CACHE.append((ch, tw, tw / 7.0, grid))
    return _TEMPLATE_CACHE


@dataclass(slots=True)
class DialogText:
    """Extracted modal dialog box text."""

    title: str
    lines: list[str] = field(default_factory=list)
    box: tuple[int, int, int, int] = (0, 0, 0, 0)

    def to_dict(self) -> dict[str, object]:
        return {
            "title": self.title,
            "lines": list(self.lines),
            "box": list(self.box),
        }


@dataclass(slots=True)
class SyntaxErrorInfo:
    """Structured Syntax Error detection from an HP Prime dialog or screen."""

    is_syntax_error: bool
    message: str
    line_number: int | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "is_syntax_error": self.is_syntax_error,
            "message": self.message,
            "line_number": self.line_number,
        }


@dataclass(slots=True)
class ScreenTextResult:
    """Structured deterministic text extraction from a 320x240 HP Prime screen."""

    width: int
    height: int
    title: str
    history: list[str]
    softkeys: list[str]
    dialog: DialogText | None
    syntax_error: SyntaxErrorInfo | None

    @property
    def raw_text(self) -> str:
        parts: list[str] = []
        if self.title:
            parts.append(self.title)
        parts.extend(self.history)
        if self.dialog is not None:
            if self.dialog.title:
                parts.append(f"[{self.dialog.title}]")
            parts.extend(self.dialog.lines)
        active_sk = [s for s in self.softkeys if s]
        if active_sk:
            parts.append(" | ".join(active_sk))
        return "\n".join(parts)

    def to_dict(self) -> dict[str, object]:
        return {
            "width": self.width,
            "height": self.height,
            "title": self.title,
            "history": list(self.history),
            "softkeys": list(self.softkeys),
            "dialog": self.dialog.to_dict() if self.dialog is not None else None,
            "syntax_error": (
                self.syntax_error.to_dict() if self.syntax_error is not None else None
            ),
            "raw_text": self.raw_text,
        }


def _fill_rect(
    rows: list[bytearray],
    width: int,
    height: int,
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    color: tuple[int, int, int],
) -> None:
    r, g, b = color
    for y in range(max(0, y0), min(height, y1)):
        row = rows[y]
        for x in range(max(0, x0), min(width, x1)):
            idx = 3 * x
            row[idx] = r
            row[idx + 1] = g
            row[idx + 2] = b


def render_text_to_rgb(
    rows: list[bytearray],
    width: int,
    height: int,
    x: int,
    y: int,
    text: str,
    fg: tuple[int, int, int] = (0, 0, 0),
    *,
    scale: int = 1,
) -> None:
    """Render ASCII text onto mutable RGB scanlines using ``FONT_5X7``."""
    cursor_x = x
    advance = 6 * scale
    for ch in text:
        glyph = FONT_5X7.get(ch)
        if glyph is None:
            cursor_x += advance
            continue
        for row_idx, bits in enumerate(glyph):
            for col_idx in range(5):
                if (bits >> (4 - col_idx)) & 1:
                    _fill_rect(
                        rows,
                        width,
                        height,
                        cursor_x + col_idx * scale,
                        y + row_idx * scale,
                        cursor_x + (col_idx + 1) * scale,
                        y + (row_idx + 1) * scale,
                        fg,
                    )
        cursor_x += advance


def make_fixture_screen(
    *,
    title: str = "Home",
    history: list[str] | None = None,
    softkeys: list[str] | None = None,
    dialog_title: str | None = None,
    dialog_lines: list[str] | None = None,
    width: int = 320,
    height: int = 240,
    scale: int = 1,
) -> bytes:
    """Synthesize a clean 320x240 RGB PNG fixture mimicking the HP Prime G2 LCD."""
    rows = [bytearray([255, 255, 255] * width) for _ in range(height)]

    # Title bar (y=0..18)
    _fill_rect(rows, width, height, 0, 0, width, 18, (35, 65, 115))
    if title:
        render_text_to_rgb(rows, width, height, 8, 5, title, (255, 255, 255), scale=1)

    # Home history area (y=18..218)
    y_cur = 26
    for line in history or []:
        render_text_to_rgb(rows, width, height, 8, y_cur, line, (0, 0, 0), scale=scale)
        y_cur += 11 * scale

    # Soft-menu bar (y=218..240), 6 slots
    _fill_rect(rows, width, height, 0, 218, width, height, (228, 232, 238))
    _fill_rect(rows, width, height, 0, 218, width, 219, (120, 128, 140))
    slot_w = width // 6
    for i, label in enumerate((softkeys or [])[:6]):
        sx0 = i * slot_w
        if i > 0:
            _fill_rect(rows, width, height, sx0, 219, sx0 + 1, height, (160, 168, 180))
        if label:
            render_text_to_rgb(rows, width, height, sx0 + 4, 225, label, (10, 10, 20), scale=1)

    # Optional modal dialog
    if dialog_title is not None or dialog_lines:
        dx0, dy0, dx1, dy1 = 24, 48, width - 24, 182
        _fill_rect(rows, width, height, dx0, dy0, dx1, dy1, (248, 248, 252))
        # Outer 2px dark border
        _fill_rect(rows, width, height, dx0, dy0, dx1, dy0 + 2, (30, 40, 60))
        _fill_rect(rows, width, height, dx0, dy1 - 2, dx1, dy1, (30, 40, 60))
        _fill_rect(rows, width, height, dx0, dy0, dx0 + 2, dy1, (30, 40, 60))
        _fill_rect(rows, width, height, dx1 - 2, dy0, dx1, dy1, (30, 40, 60))
        # Filled dialog title bar
        _fill_rect(rows, width, height, dx0 + 2, dy0 + 2, dx1 - 2, dy0 + 20, (40, 75, 130))
        if dialog_title:
            render_text_to_rgb(
                rows, width, height, dx0 + 8, dy0 + 7, dialog_title, (255, 255, 255), scale=1
            )
        ly = dy0 + 30
        for line in dialog_lines or []:
            render_text_to_rgb(rows, width, height, dx0 + 10, ly, line, (0, 0, 0), scale=scale)
            ly += 12 * scale

    return remote.encode_rgb_png(width, height, [bytes(r) for r in rows])


def _dominant_bg(
    rows: list[bytes], x0: int, y0: int, x1: int, y1: int
) -> tuple[int, int, int]:
    counts: Counter[tuple[int, int, int]] = Counter()
    step_y = max(1, (y1 - y0) // 24)
    step_x = max(1, (x1 - x0) // 32)
    for y in range(y0, y1, step_y):
        row = rows[y]
        for x in range(x0, x1, step_x):
            idx = 3 * x
            counts[(row[idx], row[idx + 1], row[idx + 2])] += 1
    if not counts:
        return (255, 255, 255)
    return counts.most_common(1)[0][0]


def _build_ink_mask(
    rows: list[bytes],
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    *,
    bg: tuple[int, int, int] | None = None,
    threshold: int = 85,
) -> list[list[int]]:
    bg_rgb = bg if bg is not None else _dominant_bg(rows, x0, y0, x1, y1)
    br, bg_g, bb = bg_rgb
    mask: list[list[int]] = []
    for y in range(y0, y1):
        row = rows[y]
        line_mask: list[int] = []
        for x in range(x0, x1):
            idx = 3 * x
            dist = abs(row[idx] - br) + abs(row[idx + 1] - bg_g) + abs(row[idx + 2] - bb)
            line_mask.append(1 if dist >= threshold else 0)
        mask.append(line_mask)
    return mask


def _find_line_bands(mask: list[list[int]]) -> list[tuple[int, int]]:
    h = len(mask)
    if h == 0:
        return []
    row_has = [any(r) for r in mask]
    raw_bands: list[tuple[int, int]] = []
    start: int | None = None
    for y, active in enumerate(row_has):
        if active and start is None:
            start = y
        elif not active and start is not None:
            raw_bands.append((start, y))
            start = None
    if start is not None:
        raw_bands.append((start, h))

    # Merge dot bands (e.g. 'i', 'j', ':') separated by a tiny gap from their stem.
    merged: list[tuple[int, int]] = []
    for y0, y1 in raw_bands:
        if merged:
            py0, py1 = merged[-1]
            gap = y0 - py1
            if gap <= 2 and (py1 - py0) <= 3:
                merged[-1] = (py0, y1)
                continue
        merged.append((y0, y1))
    return merged


def _match_glyph(
    mask: list[list[int]], x0: int, x1: int, y0: int, y1: int
) -> str:
    cw = max(1, x1 - x0)
    ch = max(1, y1 - y0)
    cand_aspect = cw / ch
    templates = _build_template_cache()

    best_char = "?"
    best_score = float("inf")

    for ch_sym, tw, t_aspect, tgrid in templates:
        err = 0.0
        for ty in range(7):
            sy = min(y1 - 1, y0 + int((ty + 0.5) * ch / 7.0))
            row = mask[sy]
            for tx in range(tw):
                sx = min(x1 - 1, x0 + int((tx + 0.5) * cw / tw))
                if row[sx] != tgrid[ty][tx]:
                    err += 1.0
        norm_err = err / (7.0 * tw) + 0.18 * abs(cand_aspect - t_aspect)
        if norm_err < best_score:
            best_score = norm_err
            best_char = ch_sym
    return best_char


def _extract_lines_from_box(
    rows: list[bytes],
    x0: int,
    y0: int,
    x1: int,
    y1: int,
) -> list[str]:
    if x1 <= x0 or y1 <= y0:
        return []
    mask = _build_ink_mask(rows, x0, y0, x1, y1)
    w = x1 - x0
    bands = _find_line_bands(mask)
    lines: list[str] = []

    for by0, by1 in bands:
        line_h = by1 - by0
        if line_h < 4:
            continue
        col_active = [any(mask[y][x] for y in range(by0, by1)) for x in range(w)]
        spans: list[tuple[int, int]] = []
        s: int | None = None
        for x, act in enumerate(col_active):
            if act and s is None:
                s = x
            elif not act and s is not None:
                spans.append((s, x))
                s = None
        if s is not None:
            spans.append((s, w))
        if not spans:
            continue

        # Merge split top quote prongs (e.g. '"') into one glyph span.
        scale_est = max(1, round(line_h / 7.0))
        merged_spans: list[tuple[int, int]] = []
        top_limit = by0 + max(2, line_h // 2)
        for cx0, cx1 in spans:
            if merged_spans:
                px0, px1 = merged_spans[-1]
                gap = cx0 - px1
                if gap <= scale_est and (px1 - px0) <= scale_est and (cx1 - cx0) <= scale_est:
                    prev_top_only = not any(
                        mask[y][x] for y in range(top_limit, by1) for x in range(px0, px1)
                    )
                    cur_top_only = not any(
                        mask[y][x] for y in range(top_limit, by1) for x in range(cx0, cx1)
                    )
                    if prev_top_only and cur_top_only:
                        merged_spans[-1] = (px0, cx1)
                        continue
            merged_spans.append((cx0, cx1))

        space_thresh = max(4, int(round(line_h * 0.65)))
        chars: list[str] = []
        prev_x1: int | None = None
        for cx0, cx1 in merged_spans:
            if prev_x1 is not None and (cx0 - prev_x1) >= space_thresh:
                chars.append(" ")
            chars.append(_match_glyph(mask, cx0, cx1, by0, by1))
            prev_x1 = cx1
        line_str = "".join(chars).strip()
        if line_str:
            lines.append(line_str)
    return lines


def _detect_modal_dialog(
    rows: list[bytes], width: int, y_start: int, y_end: int
) -> tuple[int, int, int, int] | None:
    """Detect a framed modal dialog box within [y_start, y_end)."""
    bg = _dominant_bg(rows, 0, y_start, width, y_end)
    br, bg_g, bb = bg

    def is_border_px(x: int, y: int) -> bool:
        row = rows[y]
        idx = 3 * x
        return (abs(row[idx] - br) + abs(row[idx + 1] - bg_g) + abs(row[idx + 2] - bb)) >= 120

    for y in range(y_start, y_end - 35):
        run_start: int | None = None
        for x in range(width):
            if is_border_px(x, y):
                if run_start is None:
                    run_start = x
            else:
                if run_start is not None and (x - run_start) >= 100:
                    dx0, dx1 = run_start, x
                    # Confirm left & right vertical border edges extend downwards >= 35 rows
                    dy1 = y + 1
                    while dy1 < y_end and is_border_px(dx0, dy1) and is_border_px(dx1 - 1, dy1):
                        dy1 += 1
                    if (dy1 - y) >= 35:
                        return (dx0, y, dx1, dy1)
                run_start = None
        if run_start is not None and (width - run_start) >= 100:
            dx0, dx1 = run_start, width
            dy1 = y + 1
            while dy1 < y_end and is_border_px(dx0, dy1) and is_border_px(dx1 - 1, dy1):
                dy1 += 1
            if (dy1 - y) >= 35:
                return (dx0, y, dx1, dy1)
    return None


def _detect_syntax_error(lines: list[str], dialog: DialogText | None) -> SyntaxErrorInfo | None:
    pool: list[str] = []
    if dialog is not None:
        if dialog.title:
            pool.append(dialog.title)
        pool.extend(dialog.lines)
    pool.extend(lines)

    joined = "\n".join(pool)
    is_syntax = bool(re.search(r"\bSyntax\s+Error\b", joined, re.I))
    has_error = is_syntax or bool(re.search(r"\bError\b", joined, re.I))
    if not has_error:
        return None

    m_line = re.search(r"\bLine\s*[:#]?\s*(\d+)\b", joined, re.I)
    line_no = int(m_line.group(1)) if m_line else None
    if dialog is not None and dialog.lines:
        msg = " ".join(dialog.lines)
    else:
        msg = next((ln for ln in pool if re.search(r"error", ln, re.I)), joined)
    return SyntaxErrorInfo(
        is_syntax_error=is_syntax,
        message=msg.strip(),
        line_number=line_no,
    )


def extract_screen_text(
    img: bytes | str | Path | tuple[int, int, list[bytes]],
) -> ScreenTextResult:
    """Deterministically extract title, history, softkeys, and dialog/Syntax Error text from a G2 LCD."""
    if isinstance(img, tuple):
        width, height, rows = img
    elif isinstance(img, (str, Path)):
        width, height, rows = remote.read_rgb_png(Path(img).read_bytes())
    else:
        width, height, rows = remote.read_rgb_png(img)

    title_y_end = min(height, max(12, round(height * 18 / 240)))
    soft_y_start = max(title_y_end, min(height, round(height * 218 / 240)))

    title_lines = _extract_lines_from_box(rows, 0, 0, width, title_y_end)
    title = " ".join(title_lines)

    softkeys: list[str] = []
    slot_w = max(1, width // 6)
    for i in range(6):
        sx0 = i * slot_w + 2
        sx1 = (i + 1) * slot_w - 2 if i < 5 else width - 2
        sk_lines = _extract_lines_from_box(rows, sx0, soft_y_start + 2, sx1, height)
        softkeys.append(" ".join(sk_lines))

    dialog_box = _detect_modal_dialog(rows, width, title_y_end, soft_y_start)
    dialog: DialogText | None = None
    history: list[str] = []

    if dialog_box is not None:
        dx0, dy0, dx1, dy1 = dialog_box
        header_end = min(dy1, dy0 + max(16, round(height * 20 / 240)))
        d_title_lines = _extract_lines_from_box(rows, dx0 + 3, dy0 + 2, dx1 - 3, header_end)
        d_body_lines = _extract_lines_from_box(rows, dx0 + 3, header_end + 1, dx1 - 3, dy1 - 3)
        dialog = DialogText(
            title=" ".join(d_title_lines),
            lines=d_body_lines,
            box=dialog_box,
        )
        # Extract any visible history rows above the modal dialog
        if dy0 > title_y_end + 4:
            history = _extract_lines_from_box(rows, 0, title_y_end, width, dy0)
    else:
        history = _extract_lines_from_box(rows, 0, title_y_end, width, soft_y_start)

    syntax_err = _detect_syntax_error(history, dialog)
    return ScreenTextResult(
        width=width,
        height=height,
        title=title,
        history=history,
        softkeys=softkeys,
        dialog=dialog,
        syntax_error=syntax_err,
    )
