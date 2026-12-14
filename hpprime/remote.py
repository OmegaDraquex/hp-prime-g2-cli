# Adapted from JordiRigau/hp-prime-kit (MIT License, Copyright (c) 2026 Jordi Rigau)
"""Pure-Python key mapping, text-to-key translation, and screen PNG conversion for HP Prime G2."""

from __future__ import annotations

from collections import OrderedDict
import re
import struct
import zlib

CMD_SCREEN = 0xFC
CMD_KEY = 0xEC
SCREEN_FORMAT = 8
RELEASE = b"\x01"
KEY_GAP = 0.25
PNG_SIG = b"\x89PNG\r\n\x1a\n"

KEYS: OrderedDict[str, int] = OrderedDict(
    [
        ("apps", 0),
        ("symb", 1),
        ("up", 2),
        ("help", 3),
        ("esc", 4),
        ("home", 5),
        ("plot", 6),
        ("left", 7),
        ("right", 8),
        ("view", 9),
        ("cas", 10),
        ("num", 11),
        ("down", 12),
        ("menu", 13),
        ("vars", 14),
        ("mem", 15),
        ("units", 16),
        ("xttn", 17),
        ("frac", 18),
        ("del", 19),
        ("pow", 20),
        ("sin", 21),
        ("cos", 22),
        ("tan", 23),
        ("ln", 24),
        ("log", 25),
        ("sq", 26),
        ("neg", 27),
        ("parens", 28),
        ("eval", 29),
        ("enter", 30),
        ("eex", 31),
        ("7", 32),
        ("8", 33),
        ("9", 34),
        ("div", 35),
        ("alpha", 36),
        ("4", 37),
        ("5", 38),
        ("6", 39),
        ("mul", 40),
        ("shift", 41),
        ("1", 42),
        ("2", 43),
        ("3", 44),
        ("sub", 45),
        ("on", 46),
        ("0", 47),
        (".", 48),
        ("space", 49),
        ("add", 50),
    ]
)

MARKED = {"+": "add", "-": "sub", "*": "mul", "/": "div"}

LETTER_KEYS = (
    "vars",
    "mem",
    "units",
    "xttn",
    "frac",
    "pow",
    "sin",
    "cos",
    "tan",
    "ln",
    "log",
    "sq",
    "neg",
    "parens",
    "eval",
    "eex",
    "7",
    "8",
    "9",
    "div",
    "4",
    "5",
    "6",
    "mul",
    "1",
    "2",
)


class RemoteError(RuntimeError):
    """Raised on invalid remote key/text input or malformed screen PNG data."""


def key_code(name: str | int) -> int:
    """Resolve a key name, symbol, ``code:N``, or integer ``0..50`` to its G2 key code."""
    if isinstance(name, int) and not isinstance(name, bool):
        if 0 <= name <= 50:
            return name
        raise RemoteError(f"key code {name} out of range (0..50)")
    key = str(name).lower()
    key = MARKED.get(key, key)
    if key in KEYS:
        return KEYS[key]
    if key.startswith("code:"):
        num = key[5:]
        if num.isdigit() and int(num) <= 50:
            return int(num)
    raise RemoteError(f"{name!r} is not a key. Use `hpprime press --list` to list all keys.")


def key_frame(code: int) -> bytes:
    """Build the 8-byte HID frame header for pressing key ``code``."""
    return bytes([0x00, CMD_KEY, 0x03, 0, 0, 0, 1, code])


def keys_for_text(text: str) -> list[str]:
    """Translate ASCII letters and digits into a sequence of G2 key names."""
    if not text:
        raise RemoteError("text to type must not be empty")
    keys: list[str] = []
    for run in re.findall(r"[A-Z]+|[a-z]+|[0-9]+|.", text, re.S):
        if "0" <= run[0] <= "9":
            keys.extend(run)
        elif not ("A" <= run[0] <= "Z" or "a" <= run[0] <= "z"):
            raise RemoteError(
                f"{run!r} cannot be typed: only letters and digits are supported. "
                "Use `hpprime press` for individual keys."
            )
        else:
            small = run.islower()
            letters = [LETTER_KEYS[ord(c.upper()) - ord("A")] for c in run]
            once = ["shift", "alpha"] if small else ["alpha"]
            held = ["shift", "alpha", "alpha"] if small else ["alpha", "alpha"]
            if len(held) + len(run) + 1 < len(run) * (len(once) + 1):
                keys.extend(held)
                keys.extend(letters)
                keys.append("alpha")
            else:
                for letter in letters:
                    keys.extend(once)
                    keys.append(letter)
    return keys


def read_png(data: bytes) -> tuple[int, int, list[bytes]]:
    """Decode the 16-bit greyscale PNG returned by G2 ``0xFC 0x08`` into unfiltered scanlines."""
    if data[:8] != PNG_SIG:
        raise RemoteError("not a PNG")
    position = 8
    idat = bytearray()
    width: int | None = None
    height: int | None = None
    try:
        while position < len(data):
            size, kind = struct.unpack(">I4s", data[position : position + 8])
            chunk = data[position + 8 : position + 8 + size]
            position += 12 + size
            if kind == b"IHDR":
                width, height, depth, colour, _, _, interlace = struct.unpack(
                    ">IIBBBBB", chunk
                )
                if (depth, colour, interlace) != (16, 0, 0):
                    raise RemoteError(
                        f"a picture of depth {depth}, colour type {colour}, "
                        f"interlace {interlace}: expected depth 16, colour type 0, no interlace"
                    )
            elif kind == b"IDAT":
                idat.extend(chunk)
            elif kind == b"IEND":
                break
        raw = zlib.decompress(bytes(idat))
    except (struct.error, zlib.error) as exc:
        raise RemoteError(f"the picture is damaged: {exc}") from exc
    if width is None or height is None:
        raise RemoteError("the picture has no header")
    stride = width * 2
    if len(raw) != height * (stride + 1):
        raise RemoteError(
            f"the picture is {len(raw)} bytes, not the {height * (stride + 1)} its header says"
        )
    rows: list[bytes] = []
    previous = bytearray(stride)
    for y in range(height):
        start = y * (stride + 1)
        filter_kind = raw[start]
        row = bytearray(raw[start + 1 : start + 1 + stride])
        for i in range(stride):
            a = row[i - 2] if i >= 2 else 0
            b = previous[i]
            if filter_kind == 1:
                row[i] = (row[i] + a) & 255
            elif filter_kind == 2:
                row[i] = (row[i] + b) & 255
            elif filter_kind == 3:
                row[i] = (row[i] + (a + b) // 2) & 255
            elif filter_kind == 4:
                c = previous[i - 2] if i >= 2 else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                row[i] = (row[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        rows.append(bytes(row))
        previous = row
    return width, height, rows


def to_rgb(rows: list[bytes], width: int) -> list[bytes]:
    """Convert G2 little-endian xRRRRRGGGGGBBBBB 16-bit rows to 8-bit RGB scanlines."""
    out: list[bytes] = []
    for row in rows:
        line = bytearray(width * 3)
        for x in range(width):
            v = row[2 * x] | (row[2 * x + 1] << 8)
            line[3 * x] = ((v >> 10) & 31) * 255 // 31
            line[3 * x + 1] = ((v >> 5) & 31) * 255 // 31
            line[3 * x + 2] = (v & 31) * 255 // 31
        out.append(bytes(line))
    return out


def encode_rgb_png(width: int, height: int, rgb_rows: list[bytes]) -> bytes:
    """Encode 8-bit RGB scanlines into a standard PNG byte stream."""

    def chunk(kind: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body))
            + kind
            + body
            + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)
        )

    raw = b"".join(b"\x00" + row for row in rgb_rows)
    return (
        PNG_SIG
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 6))
        + chunk(b"IEND", b"")
    )


def convert_g2_screen_png(raw_png: bytes) -> tuple[int, int, bytes]:
    """Convert a G2 16-bit greyscale-encoded screen PNG -> ``(width, height, rgb_png_bytes)``."""
    width, height, rows = read_png(raw_png)
    rgb_rows = to_rgb(rows, width)
    return width, height, encode_rgb_png(width, height, rgb_rows)


def read_rgb_png(data: bytes) -> tuple[int, int, list[bytes]]:
    """Decode an 8-bit RGB/RGBA PNG or G2 16-bit greyscale PNG into 8-bit RGB scanlines."""
    if data[:8] != PNG_SIG:
        raise RemoteError("not a PNG")
    position = 8
    idat = bytearray()
    width: int | None = None
    height: int | None = None
    depth = colour = interlace = -1
    try:
        while position < len(data):
            size, kind = struct.unpack(">I4s", data[position : position + 8])
            chunk = data[position + 8 : position + 8 + size]
            position += 12 + size
            if kind == b"IHDR":
                width, height, depth, colour, _, _, interlace = struct.unpack(
                    ">IIBBBBB", chunk
                )
            elif kind == b"IDAT":
                idat.extend(chunk)
            elif kind == b"IEND":
                break
        if (depth, colour, interlace) == (16, 0, 0):
            w16, h16, rows16 = read_png(data)
            return w16, h16, to_rgb(rows16, w16)
        if interlace != 0 or depth != 8 or colour not in (2, 6):
            raise RemoteError(
                f"unsupported PNG format: depth={depth}, colour={colour}, interlace={interlace}"
            )
        raw = zlib.decompress(bytes(idat))
    except (struct.error, zlib.error) as exc:
        raise RemoteError(f"the picture is damaged: {exc}") from exc

    if width is None or height is None:
        raise RemoteError("the picture has no header")
    bpp = 3 if colour == 2 else 4
    stride = width * bpp
    if len(raw) != height * (stride + 1):
        raise RemoteError(
            f"the picture is {len(raw)} bytes, not the {height * (stride + 1)} its header says"
        )

    rows: list[bytes] = []
    previous = bytearray(stride)
    for y in range(height):
        start = y * (stride + 1)
        filter_kind = raw[start]
        row = bytearray(raw[start + 1 : start + 1 + stride])
        for i in range(stride):
            a = row[i - bpp] if i >= bpp else 0
            b = previous[i]
            if filter_kind == 1:
                row[i] = (row[i] + a) & 255
            elif filter_kind == 2:
                row[i] = (row[i] + b) & 255
            elif filter_kind == 3:
                row[i] = (row[i] + (a + b) // 2) & 255
            elif filter_kind == 4:
                c = previous[i - bpp] if i >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                row[i] = (row[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        if bpp == 4:
            rgb_row = bytearray(width * 3)
            for x in range(width):
                rgb_row[3 * x : 3 * x + 3] = row[4 * x : 4 * x + 3]
            rows.append(bytes(rgb_row))
        else:
            rows.append(bytes(row))
        previous = row
    return width, height, rows
