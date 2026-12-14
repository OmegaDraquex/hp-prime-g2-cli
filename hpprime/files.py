# Extended object types, .hpapp/.hpappdir codecs, and backup framing adapted from
# BeatSkip/PrimeDev (MIT License, Copyright (c) 2022 Oscar Spierings).
"""Encoding and decoding for HP Prime 0xF7 objects (programs, apps, lists, matrices, notes, backups)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
import struct
import zlib

from hpprime import numbers
from hpprime._utils import safe_object_name
from hpprime.crc import compute_v3_object_crc, verify_f7_raw

TYPE_SETTINGS = 0x00
TYPE_APP = 0x02
TYPE_LIST = 0x03
TYPE_MATRIX = 0x04
TYPE_NOTE = 0x05
TYPE_PROGRAM = 0x06
TYPE_APP_NOTE = 0x07
TYPE_APP_PROGRAM = 0x08
TYPE_COMPLEX = 0x09
TYPE_REAL = 0x0A
TYPE_CUSTOM = 0x0B
TYPE_TEST_MODE = 0x0B

FILE_TYPE_NAMES: dict[int, str] = {
    TYPE_SETTINGS: "Settings",
    TYPE_APP: "App",
    TYPE_LIST: "List",
    TYPE_MATRIX: "Matrix",
    TYPE_NOTE: "Note",
    TYPE_PROGRAM: "Program",
    TYPE_APP_NOTE: "AppNote",
    TYPE_APP_PROGRAM: "AppProgram",
    TYPE_COMPLEX: "Complex",
    TYPE_REAL: "Real",
    TYPE_CUSTOM: "Custom",
}

FILE_TYPE_ALIASES: dict[str, int] = {
    "settings": TYPE_SETTINGS,
    "app": TYPE_APP,
    "hpapp": TYPE_APP,
    "hpappdir": TYPE_APP,
    "list": TYPE_LIST,
    "hplist": TYPE_LIST,
    "matrix": TYPE_MATRIX,
    "hpmat": TYPE_MATRIX,
    "note": TYPE_NOTE,
    "hpnote": TYPE_NOTE,
    "program": TYPE_PROGRAM,
    "prgm": TYPE_PROGRAM,
    "ppl": TYPE_PROGRAM,
    "hpprgm": TYPE_PROGRAM,
    "appnote": TYPE_APP_NOTE,
    "app_note": TYPE_APP_NOTE,
    "hpappnote": TYPE_APP_NOTE,
    "appprogram": TYPE_APP_PROGRAM,
    "app_program": TYPE_APP_PROGRAM,
    "appprgm": TYPE_APP_PROGRAM,
    "hpappprgm": TYPE_APP_PROGRAM,
    "complex": TYPE_COMPLEX,
    "real": TYPE_REAL,
    "custom": TYPE_CUSTOM,
    "testmode": TYPE_TEST_MODE,
    "test_mode": TYPE_TEST_MODE,
}

BASE_APPS: dict[int, str] = {
    0x00: "Function",
    0x01: "Spreadsheet",
    0x02: "Statistics 1Var",
    0x03: "Statistics 2Var",
    0x04: "Inference",
    0x05: "Parametric",
    0x06: "Polar",
    0x07: "Sequence",
    0x08: "Finance",
    0x09: "Linear Solver",
    0x0A: "Triangle Solver",
    0x0E: "Data Streamer",
    0x0F: "Geometry",
    0x10: "Solve",
    0x11: "Advanced Graphing",
    0x12: "Graph 3D",
    0x13: "Explorer",
    0x14: "Blank",
    0x15: "Python",
}

DEFAULT_COMPRESS_THRESHOLD = 800


def parse_file_type(spec: str | int) -> int:
    """Resolve an object type name, hex code, or integer into its 0xF7 type byte."""
    if isinstance(spec, int) and not isinstance(spec, bool):
        if 0 <= spec <= 0xFF:
            return spec
        raise ValueError(f"Object file_type out of range (0..255): {spec}")
    cleaned = str(spec).strip().lower()
    if cleaned in FILE_TYPE_ALIASES:
        return FILE_TYPE_ALIASES[cleaned]
    if cleaned.startswith("0x"):
        val = int(cleaned, 16)
        if 0 <= val <= 0xFF:
            return val
    if cleaned.isdigit():
        val = int(cleaned, 10)
        if 0 <= val <= 0xFF:
            return val
    raise ValueError(f"Unknown HP Prime object type: {spec!r}")


@dataclass(slots=True)
class PrimeObject:
    """Decoded 0xF7 object transferred to or from an HP Prime calculator."""

    file_type: int
    name: str
    raw: bytes
    body: bytes
    crc_ok: bool
    compressed: bool

    @property
    def type_name(self) -> str:
        return FILE_TYPE_NAMES.get(self.file_type, f"0x{self.file_type:02x}")


@dataclass(slots=True)
class PrimeAppFile:
    """Single file entry inside a wire 0x02 (.hpapp) directory payload."""

    name: str
    data: bytes


@dataclass(slots=True)
class PrimeAppObject:
    """Parsed HP Prime 0x02 application directory object."""

    name: str
    base_app: int = 0x15
    is_system: bool = False
    note: str = ""
    files: list[PrimeAppFile] = field(default_factory=list)
    header: bytes = b""
    note_raw: bytes = b""
    splitter: bytes = b"\x00\x00"

    @property
    def base_app_name(self) -> str:
        return BASE_APPS.get(self.base_app, f"0x{self.base_app:02x}")

    @property
    def wire_name(self) -> str:
        return f"&{self.name}" if self.is_system and not self.name.startswith("&") else self.name


def _build_raw_object(cmd: int, file_type: int, name: str, body: bytes = b"") -> bytes:
    """Build a raw V3 object payload with its embedded CRC-16 header."""
    if not name:
        raise ValueError("Object name must be non-empty")

    name_bytes = name.encode("utf-16le")
    if len(name_bytes) > 255:
        raise ValueError(f"Object name too long ({len(name_bytes)} UTF-16LE bytes, max 255)")

    raw_stub = bytes([file_type, len(name_bytes), 0, 0]) + name_bytes + body
    crc = compute_v3_object_crc(cmd, raw_stub)
    return bytes([file_type, len(name_bytes)]) + struct.pack("<H", crc) + name_bytes + body


def encode_f7_object(
    file_type: int,
    name: str,
    body: bytes,
    *,
    compress: bool | None = None,
) -> bytes:
    """Encode any HP Prime object into a complete 0xF7 V3 wire message."""
    raw = _build_raw_object(0xF7, file_type, name, body)
    use_compress = (len(raw) > DEFAULT_COMPRESS_THRESHOLD) if compress is None else compress
    if use_compress:
        payload = struct.pack("<I", len(raw)) + zlib.compress(raw, level=1)
    else:
        payload = raw
    return b"\xf7\x03" + struct.pack(">I", len(payload)) + payload


def encode_ppl_program(
    name: str,
    source: str,
    *,
    compress: bool | None = None,
) -> bytes:
    """Encode a PPL program into a complete 0xF7 V3 wire message."""
    clean_source = source.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    body_bytes = clean_source.encode("utf-16le") + b"\x00\x00"
    return encode_f7_object(TYPE_PROGRAM, name, body_bytes, compress=compress)


def encode_note_text(text: str) -> bytes:
    """Encode UTF-16LE note text with NUL terminator for 0x05 / 0x07 objects."""
    clean = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    return clean.encode("utf-16le") + b"\x00\x00"


def encode_delete_object(name: str, *, file_type: int = TYPE_PROGRAM) -> bytes:
    """Encode an 0xEB delete request for an object on the calculator."""
    raw = _build_raw_object(0xEB, file_type, name)
    return b"\xeb\x03" + struct.pack(">I", len(raw)) + raw


def decode_f7_message(msg: bytes) -> PrimeObject:
    """Decode a reassembled 0xF7 V3 wire message into a PrimeObject."""
    if len(msg) < 10 or msg[0] != 0xF7:
        raise ValueError(f"Not a valid 0xF7 message (len={len(msg)}, cmd=0x{msg[0]:02x})")

    compressed = False
    raw = msg[6:]

    if (
        len(msg) >= 12
        and msg[10] == 0x78
        and msg[11] in (0x01, 0x5E, 0x9C, 0xDA)
    ):
        expected_raw_len = struct.unpack_from("<I", msg, 6)[0]
        if expected_raw_len > 0:
            try:
                decompressed = zlib.decompress(msg[10:])
                if len(decompressed) == expected_raw_len:
                    raw = decompressed
                    compressed = True
            except zlib.error:
                pass

    if len(raw) < 4:
        raise ValueError(f"0xF7 payload too short ({len(raw)} bytes)")

    file_type = raw[0]
    name_len = raw[1]
    if 4 + name_len > len(raw):
        raise ValueError(f"0xF7 name_len={name_len} exceeds raw length {len(raw)}")

    name = raw[4 : 4 + name_len].decode("utf-16le", errors="replace")
    body = raw[4 + name_len :]
    crc_ok = verify_f7_raw(raw)

    return PrimeObject(
        file_type=file_type,
        name=name,
        raw=raw,
        body=body,
        crc_ok=crc_ok,
        compressed=compressed,
    )


def _decode_utf16le_nul(data: bytes) -> str:
    if len(data) % 2 == 1:
        data = data[:-1]
    return data.decode("utf-16le", errors="replace").rstrip("\x00")


def decode_ppl_source(obj: PrimeObject) -> str:
    """Extract UTF-16LE PPL source code from a program PrimeObject."""
    if obj.file_type not in (TYPE_PROGRAM, TYPE_APP_PROGRAM):
        raise ValueError(f"Object {obj.name!r} is type {obj.type_name}, not Program")
    return _decode_utf16le_nul(obj.body)


def decode_note_text(obj: PrimeObject) -> str:
    """Extract UTF-16LE text from a Note (0x05) or AppNote (0x07) PrimeObject."""
    if obj.file_type not in (TYPE_NOTE, TYPE_APP_NOTE):
        raise ValueError(f"Object {obj.name!r} is type {obj.type_name}, not Note")
    return _decode_utf16le_nul(obj.body)


# ------------------------------------------------------------------
# Extended G2 codecs: .hpapp / .hpappdir, matrices, and lists
# Adapted from BeatSkip/PrimeDev (MIT License, Copyright (c) 2022 Oscar Spierings)
# ------------------------------------------------------------------


def parse_hpapp_body(name: str, body: bytes) -> PrimeAppObject:
    """Parse the binary body of an HP Prime 0x02 App object."""
    is_system = name.startswith("&")
    clean_name = name[1:] if is_system else name
    offset = 0
    total = len(body)

    def take_u32be() -> int:
        nonlocal offset
        if offset + 4 > total:
            return 0
        val = struct.unpack_from(">I", body, offset)[0]
        offset += 4
        return val

    header = b""
    base_app = 0
    header_len = take_u32be()
    if header_len > 0 and offset + header_len <= total:
        header = body[offset : offset + header_len]
        base_app = header[20] if len(header) > 20 else 0
        offset += header_len

    note_raw = b""
    note = ""
    note_len = take_u32be()
    if note_len > 0 and offset + note_len <= total:
        note_raw = body[offset : offset + note_len]
        if note_len > 1:
            note = _decode_utf16le_nul(note_raw)
        offset += note_len

    splitter = b""
    splitter_len = take_u32be()
    if splitter_len > 0 and offset + splitter_len <= total:
        splitter = body[offset : offset + splitter_len]
        offset += splitter_len

    files: list[PrimeAppFile] = []
    while offset + 4 <= total:
        sec_len = take_u32be()
        if sec_len == 0 or offset + sec_len > total:
            break
        section = body[offset : offset + sec_len]
        offset += sec_len
        if sec_len <= 2:
            continue
        nul_idx = -1
        for i in range(0, len(section) - 1, 2):
            if section[i] == 0 and section[i + 1] == 0:
                nul_idx = i
                break
        if nul_idx < 0:
            continue
        file_name = section[:nul_idx].decode("utf-16le", errors="replace")
        if not file_name:
            continue
        payload = section[nul_idx + 2 :]
        files.append(PrimeAppFile(name=file_name, data=payload))

    return PrimeAppObject(
        name=clean_name,
        base_app=base_app,
        is_system=is_system,
        note=note.strip(),
        files=files,
        header=header,
        note_raw=note_raw,
        splitter=splitter or b"\x00\x00",
    )


def encode_hpapp_body(app: PrimeAppObject) -> bytes:
    """Serialize a PrimeAppObject into its 0x02 wire body."""
    header = app.header
    if not header:
        buf = bytearray(64)
        buf[0] = 0x7C
        buf[1] = 0x61
        buf[20] = app.base_app & 0xFF
        header = bytes(buf)

    if app.note_raw and _decode_utf16le_nul(app.note_raw).strip() == app.note.strip():
        note_bytes = app.note_raw
    else:
        note_bytes = app.note.encode("utf-16le") if app.note else b""

    splitter = app.splitter if app.splitter else b"\x00\x00"

    out = bytearray()
    for block in (header, note_bytes, splitter):
        out.extend(struct.pack(">I", len(block)))
        out.extend(block)

    for entry in app.files:
        sec = entry.name.encode("utf-16le") + b"\x00\x00" + entry.data
        out.extend(struct.pack(">I", len(sec)))
        out.extend(sec)

    return bytes(out)


def encode_app_object(
    app: PrimeAppObject,
    *,
    compress: bool | None = True,
) -> bytes:
    """Encode a PrimeAppObject into a complete 0xF7 V3 wire message."""
    body = encode_hpapp_body(app)
    return encode_f7_object(TYPE_APP, app.wire_name, body, compress=compress)


def load_hpappdir_for_wire(folder: Path, *, name: str | None = None) -> PrimeAppObject:
    """Load an `.hpappdir` folder on disk into a wire-ready `PrimeAppObject`."""
    if not folder.is_dir():
        raise FileNotFoundError(f"No such .hpappdir folder: {folder}")

    app_name = name or (
        folder.name[: -len(".hpappdir")]
        if folder.name.endswith(".hpappdir")
        else folder.name
    )
    hpapp_path = folder / f"{app_name}.hpapp"
    hpnote_path = folder / f"{app_name}.hpappnote"
    hpprgm_path = folder / f"{app_name}.hpappprgm"

    if not hpapp_path.is_file():
        candidates = sorted(folder.glob("*.hpapp"))
        if candidates:
            hpapp_path = candidates[0]
            stem = hpapp_path.stem
            hpnote_path = folder / f"{stem}.hpappnote"
            hpprgm_path = folder / f"{stem}.hpappprgm"

    header = hpapp_path.read_bytes() if hpapp_path.is_file() else b""
    base_app = header[20] if len(header) > 20 else 0x15
    note_raw = hpnote_path.read_bytes() if hpnote_path.is_file() else b""
    note = _decode_utf16le_nul(note_raw).strip() if len(note_raw) > 1 else ""

    files: list[PrimeAppFile] = []
    if hpprgm_path.is_file():
        files.append(PrimeAppFile(name=hpprgm_path.name, data=hpprgm_path.read_bytes()))

    skip_names = {
        hpapp_path.name,
        hpnote_path.name,
        hpprgm_path.name,
    }
    for item in sorted(folder.iterdir(), key=lambda p: p.name):
        if not item.is_file() or item.name.startswith(".") or item.name in skip_names:
            continue
        files.append(PrimeAppFile(name=item.name, data=item.read_bytes()))

    return PrimeAppObject(
        name=app_name,
        base_app=base_app,
        is_system=app_name.startswith("&"),
        note=note,
        files=files,
        header=header,
        note_raw=note_raw,
        splitter=b"\x00\x00",
    )


def write_hpappdir_from_wire(app: PrimeAppObject, out_dir: Path) -> Path:
    """Materialize a parsed `PrimeAppObject` into `<out_dir>/<name>.hpappdir/`."""
    safe_app = safe_object_name(app.name)
    out_root = out_dir.resolve()
    dest = (out_root / f"{safe_app}.hpappdir").resolve()
    if not dest.is_relative_to(out_root):
        raise ValueError(f"Unsafe app destination outside {out_dir}: {dest}")
    dest.mkdir(parents=True, exist_ok=True)
    if app.header:
        (dest / f"{safe_app}.hpapp").write_bytes(app.header)
    note_bytes = app.note_raw if app.note_raw else (app.note.encode("utf-16le") + b"\x00\x00")
    (dest / f"{safe_app}.hpappnote").write_bytes(note_bytes)
    for entry in app.files:
        safe_rel = safe_object_name(Path(entry.name).name)
        entry_dest = (dest / safe_rel).resolve()
        if not entry_dest.is_relative_to(dest):
            raise ValueError(f"Unsafe app entry path outside {dest}: {entry.name!r}")
        entry_dest.write_bytes(entry.data)
    return dest


def encode_matrix_object(
    name: str,
    hpmat_bytes: bytes,
    *,
    compress: bool | None = None,
) -> bytes:
    """Encode an `.hpmat` matrix payload into a 0xF7 V3 wire message."""
    numbers.read_hpmat(hpmat_bytes)
    return encode_f7_object(TYPE_MATRIX, name, hpmat_bytes, compress=compress)


def decode_matrix_object(obj: PrimeObject) -> list[list[float | None]]:
    """Decode a 0x04 Matrix PrimeObject into a 2D float matrix."""
    if obj.file_type != TYPE_MATRIX:
        raise ValueError(f"Object {obj.name!r} is type {obj.type_name}, not Matrix")
    return numbers.read_hpmat(obj.body)


def encode_real_list(values: Sequence[float]) -> bytes:
    """Encode a list of real floats into an HP Prime `.hplist` binary body."""
    out = bytearray(b"\xfe\xff\x16\x00" + struct.pack("<I", len(values)))
    for v in values:
        out.extend(b"\x00\x00\x00\x00")
        out.extend(numbers.encode(float(v)))
    return bytes(out)


def decode_real_list(data: bytes) -> list[float]:
    """Decode an `.hplist` binary body of 12-byte real entries into Python floats."""
    if len(data) < 8:
        raise ValueError(f".hplist payload too short ({len(data)} bytes)")
    if (data[2] & 0x0F) != 0x06:
        raise ValueError(f"Expected LIST object tag (0x06), got 0x{data[2] & 0x0F:02x}")
    count = struct.unpack_from("<I", data, 4)[0]
    expected_min = 8 + count * 12
    if len(data) < expected_min:
        raise ValueError(f".hplist needs {expected_min} bytes for {count} items, got {len(data)}")
    values: list[float] = []
    offset = 8
    for _ in range(count):
        tag = data[offset + 2] & 0x0F
        if tag != 0x00:
            raise ValueError(f"Unsupported list element tag 0x{tag:02x} (expected Real 0x00)")
        values.append(numbers.decode(data[offset + 4 : offset + 12]))
        offset += 12
    return values


def encode_list_object(
    name: str,
    hplist_bytes: bytes,
    *,
    compress: bool | None = None,
) -> bytes:
    """Encode a raw `.hplist` payload into a 0xF7 V3 wire message."""
    if len(hplist_bytes) < 8:
        raise ValueError(f".hplist payload too short ({len(hplist_bytes)} bytes)")
    return encode_f7_object(TYPE_LIST, name, hplist_bytes, compress=compress)
