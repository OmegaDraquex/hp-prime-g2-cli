# Adapted from JordiRigau/hp-prime-kit (MIT License, Copyright (c) 2026 Jordi Rigau)
"""HP Prime internal 8-byte BCD number format, .hpmat files, and compiled-block symbols."""

from __future__ import annotations

from pathlib import Path
import struct

from hpprime import hpprgm as program

HPMAT_REAL = 0x14
HPMAT_COMPLEX = 0x94
HPMAT_WRITE_TYPE = 0x8014

INFINITIES = {2: float("-inf"), 6: float("inf")}
INFINITY_EXP = 499

NAME_TAG = 0x0040018B
FUNCTION_TAG = 0x0040020B
PROGRAM_TAG = 0x0040008B
TYPE_TAG = 0x00800185
VALUE_TAG = 0x00C0018C
NAME_RECORD = 68
MATRIX_TYPE = 0x14


class UnexpectedFormat(Exception):
    """Raised when BCD, .hpmat, or symbol-block bytes cannot be decoded."""


def decode(data: bytes) -> float:
    """Decode an 8-byte little-endian HP Prime BCD float into a Python float."""
    if len(data) != 8:
        raise UnexpectedFormat(f"a number is 8 bytes, not {len(data)}")
    w = struct.unpack("<Q", data)[0]
    exp = w & 0xFFF
    if exp >= 0x800:
        exp -= 0x1000
    digits = "".join(f"{(w >> d) & 0xF:X}" for d in range(56, 8, -4))
    if set(digits) - set("0123456789"):
        raise UnexpectedFormat(f"mantissa that is not BCD: {digits}")
    sign = (w >> 60) & 0xF
    if sign in INFINITIES and exp == INFINITY_EXP and digits == "9" * 12:
        return INFINITIES[sign]
    if sign not in (0, 9):
        raise UnexpectedFormat(f"unexpected sign nibble: {sign:X}")
    if digits == "0" * 12:
        return 0.0
    v = float(f"{digits[0]}.{digits[1:]}E{exp}")
    return -v if sign else v


def encode(x: float) -> bytes:
    """Encode a finite Python float into 8-byte HP Prime BCD format (12 digits)."""
    x = float(x)
    if x != x or x in (float("inf"), float("-inf")):
        raise UnexpectedFormat(f"there is no way to write {x!r}")
    if x == 0.0:
        return struct.pack("<Q", 0)
    mantissa, exp_str = (f"{abs(x):.11E}").split("E")
    exp = int(exp_str)
    digits = mantissa.replace(".", "")[:12].ljust(12, "0")
    if not -2048 <= exp <= 2047:
        raise UnexpectedFormat(f"exponent {exp} is outside the 12-bit range")
    w = ((9 if x < 0 else 0) << 60) | (exp & 0xFFF)
    for k, ch in enumerate(digits):
        w |= int(ch) << (56 - 4 * k)
    return struct.pack("<Q", w)


def read_hpmat(data: bytes, strict: bool = True) -> list[list[float | None]]:
    """Decode an .hpmat file into a 2D list of floats (rank 1 vectors become 1xN)."""
    if len(data) < 16:
        raise UnexpectedFormat("an .hpmat is at least 16 bytes")
    kind, rank, rows, cols = struct.unpack_from("<2xHIII", data, 0)
    if rank not in (1, 2):
        raise UnexpectedFormat(f"rank {rank}: this is not a matrix")
    if kind & 0xFF == HPMAT_COMPLEX:
        raise UnexpectedFormat("complex matrix: not covered")
    if kind & 0xFF != HPMAT_REAL:
        raise UnexpectedFormat(f"unknown type {kind:04X}")
    needed = 16 + rows * cols * 8
    if len(data) < needed:
        raise UnexpectedFormat(
            f"bytes missing: {rows}x{cols} needs {needed}, there are {len(data)}"
        )
    out: list[list[float | None]] = []
    for i in range(rows):
        row: list[float | None] = []
        for j in range(cols):
            o = 16 + 8 * (i * cols + j)
            try:
                row.append(decode(data[o : o + 8]))
            except UnexpectedFormat:
                if strict:
                    raise
                row.append(None)
        out.append(row)
    return out


def write_hpmat(matrix: list[list[float]]) -> bytes:
    """Encode a non-empty rectangular 2D matrix of floats into .hpmat bytes."""
    rows = len(matrix)
    if not rows:
        raise UnexpectedFormat("an empty matrix cannot be written")
    cols = len(matrix[0])
    if cols == 0 or any(len(r) != cols for r in matrix):
        raise UnexpectedFormat("the rows are not all the same length")
    out = bytearray(struct.pack("<HHIII", 1, HPMAT_WRITE_TYPE, 2, rows, cols))
    for row in matrix:
        for x in row:
            out += encode(x)
    return bytes(out)


def read_csv_matrix(path: Path | str) -> list[list[float]]:
    """Read a CSV/semicolon-delimited matrix file, ignoring blank and '#' comment lines."""
    rows: list[list[float]] = []
    with open(path, encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            rows.append([float(x) for x in line.replace(";", ",").split(",")])
    return rows


class Symbol:
    """One global symbol decoded from a .hpprgm compiled block."""

    __slots__ = ("name", "offset", "kind", "rows", "cols", "value")

    def __init__(
        self,
        name: str,
        offset: int,
        kind: str,
        rows: int = 0,
        cols: int = 0,
        value: list[list[float]] | None = None,
    ) -> None:
        self.name = name
        self.offset = offset
        self.kind = kind
        self.rows = rows
        self.cols = cols
        self.value = value

    def __repr__(self) -> str:
        if self.kind == "matrix":
            return f"<{self.name} {self.rows}x{self.cols}>"
        return f"<{self.name} {self.kind}>"


def symbol_entry(name: str, matrix: list[list[float]], flag: int = 2) -> bytes:
    """Build a single compiled-block matrix symbol entry."""
    if len(name.encode("utf-16-le")) > 64:
        raise UnexpectedFormat("a symbol name is at most 32 characters")
    rows, cols = len(matrix), len(matrix[0])
    if any(len(r) != cols for r in matrix):
        raise UnexpectedFormat("the rows are not all the same length")
    body = b"".join(encode(x) for r in matrix for x in r)
    value = (
        struct.pack("<I", VALUE_TAG)
        + struct.pack("<HHIII", flag, MATRIX_TYPE, 2, rows, cols)
        + body
    )
    inner = (
        struct.pack("<II", NAME_RECORD, NAME_TAG)
        + name.encode("utf-16-le").ljust(64, b"\x00")
        + struct.pack("<III", 8, TYPE_TAG, 9)
        + struct.pack("<I", len(value))
        + value
    )
    return struct.pack("<I", len(inner)) + inner


def _entry_start(data: bytes, limit: int) -> int | None:
    for o in range(12, limit - 16):
        if (
            struct.unpack_from("<I", data, o + 4)[0] == NAME_RECORD
            and struct.unpack_from("<I", data, o + 8)[0] == NAME_TAG
        ):
            return o
    return None


def symbols(
    data: bytes, first: int | None = None, end: int | None = None
) -> list[Symbol]:
    """Decode all symbol entries in a .hpprgm's compiled block."""
    if end is None:
        _, _, src_start, _ = program.read(data)
        end = src_start - 8
    o = _entry_start(data, end) if first is None else first
    if o is None:
        return []

    def u32(k: int) -> int:
        return struct.unpack_from("<I", data, k)[0]

    out: list[Symbol] = []
    while o + 16 <= end:
        total = u32(o)
        if not 0 < total <= end - o:
            break
        head = o + 4
        if u32(head) != NAME_RECORD:
            head = o + 12
            if u32(head) != NAME_RECORD:
                break
        tag = u32(head + 4)
        if tag not in (NAME_TAG, FUNCTION_TAG, PROGRAM_TAG):
            break
        name = data[head + 8 : head + 4 + NAME_RECORD].decode("utf-16-le").rstrip("\x00")
        if tag != NAME_TAG:
            out.append(Symbol(name, o, "function" if tag == FUNCTION_TAG else "program"))
            o += 4 + total
            continue
        q = head + 4 + NAME_RECORD
        v = q + 4 + u32(q)
        kind = data[v + 10]
        if kind == MATRIX_TYPE:
            _rank, rows, cols = struct.unpack_from("<III", data, v + 12)
            body = v + 24
            try:
                value = [
                    [
                        decode(
                            data[
                                body + 8 * (i * cols + j) : body
                                + 8 * (i * cols + j)
                                + 8
                            ]
                        )
                        for j in range(cols)
                    ]
                    for i in range(rows)
                ]
            except UnexpectedFormat:
                value = None
            out.append(Symbol(name, o, "matrix", rows, cols, value))
        else:
            out.append(Symbol(name, o, f"type {kind:02X}"))
        o += 4 + total
    return out
