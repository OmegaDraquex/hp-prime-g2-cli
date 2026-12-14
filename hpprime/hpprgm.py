# Adapted from JordiRigau/hp-prime-kit (MIT License, Copyright (c) 2026 Jordi Rigau)
"""Read and write HP Prime .hpprgm container files on a PC.

A .hpprgm is a little-endian nested TLV container:

    7C 61 8A B2                        magic
    FE FF FF FF  00 00 00 00           preamble
    [u32 len][len bytes of payload]    records, nested
    ...
    <trailer>

The PPL source lives inside one of those records as UTF-16LE, with LF line
endings and a terminating NUL.
"""

from __future__ import annotations

from importlib import resources
from pathlib import Path
import struct
import unicodedata

MAGIC = b"\x7c\x61\x8a\xb2"
HEADER_END = 0x98  # 152: bare header, source starts here when no compiled block


class UnexpectedFormat(Exception):
    """Raised when a .hpprgm container does not match the expected structure."""


def _u32(data: bytes, offset: int) -> int:
    return struct.unpack_from("<I", data, offset)[0]


def _looks_like_source(raw: bytes) -> bool:
    """Return True if raw looks like a NUL-terminated UTF-16LE PPL source block."""
    if len(raw) < 8 or len(raw) % 2 or raw[-2:] != b"\x00\x00":
        return False
    try:
        txt = raw[:-2].decode("utf-16-le")
    except UnicodeDecodeError:
        return False
    if not txt:
        return False
    sample = txt[:2000]
    printable = sum(
        1 for c in sample if c in "\n\t" or unicodedata.category(c)[0] != "C"
    )
    return printable >= 0.9 * len(sample)


def _source_record(data: bytes) -> tuple[list[int], int, int]:
    """Locate the source record and all enclosing length fields to patch.

    Returns ``(length_offsets, text_start, text_end)``.
    """
    if data[:4] != MAGIC:
        raise UnexpectedFormat("does not start with the magic 7C 61 8A B2")
    n = len(data)
    cands: list[tuple[int, int]] = []
    # Scan byte-by-byte: a preceding compiled block may leave the source record unaligned.
    for o in range(0x0C, n - 12):
        if data[o + 9] != 0:
            continue
        c = data[o + 8]
        if not (c == 0x0A or 0x20 <= c < 0x7F or c >= 0xA0):
            continue
        end = o + 4 + _u32(data, o)
        if end > n or end - (o + 8) < 8:
            continue
        if not _looks_like_source(data[o + 8 : end]):
            continue
        cands.append((o, end))
    if not cands:
        raise UnexpectedFormat("no source block found (empty program?)")
    end = max(cands, key=lambda item: item[1] - item[0])[1]
    # Among candidates ending at the same offset, pick the innermost so wrapping
    # records whose length bytes happen to look like UTF-16LE text do not win.
    off = max(o for o, e in cands if e == end)
    lens = [o for o in range(0x0C, off + 1) if o + 4 + _u32(data, o) == end]
    return lens, off + 8, end


def read(data: bytes) -> tuple[str, list[int], int, int]:
    """Read a .hpprgm binary -> ``(source_text, length_offsets, text_start, text_end)``."""
    lens, start, end = _source_record(data)
    txt = data[start:end].decode("utf-16-le")
    return txt.rstrip("\0"), lens, start, end


def has_compiled_block(data: bytes, start: int) -> bool:
    """Return True if a compiled symbol block sits before the source record."""
    return start > HEADER_END


def normalize_source(txt: str) -> str:
    """Normalize source to LF line endings with no trailing newline."""
    t = txt.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    return t[:-1] if t.endswith("\n") else t


def write(template: bytes, source: str) -> bytes:
    """Replace the source inside a template .hpprgm and update all enclosing record lengths."""
    _old, lens, start, end = read(template)
    blob = (source + "\0").encode("utf-16-le")
    delta = len(blob) - (end - start)
    out = bytearray(template[:start]) + blob + template[end:]
    for off in lens:
        struct.pack_into("<I", out, off, _u32(bytes(out), off) + delta)
    return bytes(out)


def default_template_path() -> Path | None:
    """Return filesystem path to the shipped code.hpprgm template if available on disk."""
    candidate = Path(__file__).resolve().parent / "templates" / "code.hpprgm"
    return candidate if candidate.is_file() else None


def default_template_bytes() -> bytes:
    """Return raw bytes of the shipped code.hpprgm template."""
    res = resources.files("hpprime") / "templates" / "code.hpprgm"
    return res.read_bytes()
