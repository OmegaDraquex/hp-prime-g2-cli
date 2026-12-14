"""Internal shared utility functions for hpprime."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from hpprime import hpprgm


def json_safe(v: object) -> object:
    """Recursively convert Decimal and interp.Matrix values to JSON-serializable types."""
    if isinstance(v, Decimal):
        return float(v) if -307 <= v.adjusted() <= 307 else str(v)
    if type(v).__name__ == "Matrix" and hasattr(v, "rows"):
        return [[json_safe(c) for c in row] for row in getattr(v, "rows")]
    if isinstance(v, list):
        return [json_safe(x) for x in v]
    if isinstance(v, dict):
        return {str(k): json_safe(val) for k, val in v.items()}
    return v


def read_source_file(path: Path) -> str:
    """Read PPL source from a `.hpprgm` container or UTF-8/UTF-16 text file."""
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


def normalize_source(text: str) -> str:
    """Strip UTF-8 BOM and normalize line endings to LF."""
    return text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")


def split_top_level(text: str, *, keep_empty_tail: bool = False) -> list[str]:
    """Split ``text`` on top-level commas while respecting quotes and (), [], {} nesting."""
    items: list[str] = []
    cur: list[str] = []
    depth = 0
    in_str = False
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == '"':
            if in_str and i + 1 < n and text[i + 1] == '"':
                cur.append('""')
                i += 2
                continue
            in_str = not in_str
            cur.append(ch)
        elif ch == "\\" and in_str and i + 1 < n:
            cur.append(text[i : i + 2])
            i += 2
            continue
        elif not in_str:
            if ch in "({[":
                depth += 1
            elif ch in ")}]":
                depth = max(0, depth - 1)
            elif ch == "," and depth == 0:
                items.append("".join(cur).strip())
                cur = []
                i += 1
                continue
            cur.append(ch)
        else:
            cur.append(ch)
        i += 1

    tail = "".join(cur).strip()
    if tail or (keep_empty_tail and items):
        items.append(tail)
    return items


def safe_object_name(name: str) -> str:
    """Validate and return a safe single-component object/file name (no path traversal)."""
    if (
        not name
        or "\x00" in name
        or name in (".", "..")
        or "/" in name
        or "\\" in name
        or ":" in name
        or Path(name).name != name
    ):
        raise ValueError(f"Unsafe object name: {name!r}")
    return name
